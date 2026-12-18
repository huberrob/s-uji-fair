"""Compound File Binary (OLE2) reader, standard library only.

Reads the directory and single streams of a compound file (Excel 97-2003, Word 97-2003, ArcGIS toolbox, ...) given as
bytes, as head and tail of a large file or through a read function; a sector that is not available raises Missing.
Used by the container signatures when olefile is not installed, and by the content extraction (s_uji.extract.ole2).
"""

from __future__ import annotations

import struct

MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ENDOFCHAIN, FREESECT, NOSTREAM = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFF
MAX_STREAM = 64 * 1024 * 1024
MAX_DIR_ENTRIES = 100_000


class Missing(Exception):
    """A part of the compound file is outside the bytes available or broken."""


class CompoundFile:
    """Streams of a compound file. ``streams`` maps the path ('Workbook', '\\x05SummaryInformation', 'Storage/Name')
    to (start sector, size)."""

    def __init__(self, head: bytes = b"", tail: bytes = b"", size: int | None = None, reader=None):
        """Bytes: `head` (and `tail` of a file of `size` bytes), or `reader(offset, n)` that returns n bytes (raises
        OSError or returns fewer bytes where it has none)."""
        self.head, self.tail, self.reader = head, tail, reader
        self.size = size if size is not None else len(head) + len(tail)
        self.tail_start = self.size - len(tail)
        hdr = self.read(0, 512)
        if hdr[:8] != MAGIC:
            raise Missing("not a compound file")
        shift, mini_shift = struct.unpack_from("<HH", hdr, 0x1E)
        if shift not in (9, 12) or mini_shift != 6:
            raise Missing("unexpected sector size")
        self.sector_size = 1 << shift
        n_fat, first_dir = struct.unpack_from("<II", hdr, 0x2C)
        self.mini_cutoff, first_minifat, n_minifat, first_difat, n_difat = struct.unpack_from("<IIIII", hdr, 0x38)
        self.fat_sectors = [s for s in struct.unpack_from("<109I", hdr, 0x4C) if s < ENDOFCHAIN][:n_fat]
        sect, seen = first_difat, set()
        while len(self.fat_sectors) < n_fat and sect < ENDOFCHAIN and sect not in seen and len(seen) <= n_difat:
            seen.add(sect)
            values = struct.unpack(f"<{self.sector_size // 4}I", self.sector(sect))
            self.fat_sectors.extend(v for v in values[:-1] if v < ENDOFCHAIN)
            sect = values[-1]
        self._fat = {}
        self.streams, self.root_start, self.root_size = {}, ENDOFCHAIN, 0
        self._read_directory(first_dir)
        self.first_minifat, self.n_minifat = first_minifat, n_minifat
        self._minifat = self._ministream = None

    # --- bytes and sectors --------------------------------------------------------------------------------------
    def read(self, offset: int, n: int) -> bytes:
        if self.reader is not None:
            if offset + n > self.size:
                raise Missing("outside the file")
            try:
                data = self.reader(offset, n)
            except OSError as e:
                raise Missing(str(e)) from e
            if len(data) < n:
                raise Missing("outside the bytes available")
            return data
        if offset + n <= len(self.head):
            return self.head[offset : offset + n]
        if offset >= self.tail_start and offset + n <= self.size:
            return self.tail[offset - self.tail_start : offset - self.tail_start + n]
        raise Missing("outside the bytes available")

    def sector(self, n: int) -> bytes:
        return self.read((n + 1) * self.sector_size, self.sector_size)

    def fat(self, n: int) -> int:
        per = self.sector_size // 4
        index = n // per
        if index >= len(self.fat_sectors):
            raise Missing("FAT entry outside the FAT")
        if index not in self._fat:
            self._fat[index] = struct.unpack(f"<{per}I", self.sector(self.fat_sectors[index]))
        return self._fat[index][n % per]

    def chain(self, start: int, limit: int, next_of=None, block: int | None = None):
        """Sector numbers of a chain, at most `limit` bytes; stops at a loop."""
        next_of, block = next_of or self.fat, block or self.sector_size
        seen, sect = set(), start
        while sect < ENDOFCHAIN and len(seen) * block < limit:
            if sect in seen:
                raise Missing("sector chain loops")
            seen.add(sect)
            yield sect
            sect = next_of(sect)

    def _read_chain(self, start: int, size: int) -> bytes:
        out = bytearray()
        for sect in self.chain(start, size):
            out += self.sector(sect)
        return bytes(out[:size])

    # --- directory ------------------------------------------------------------------------------------------------
    def _read_directory(self, first_dir: int) -> None:
        entries = []
        for sect in self.chain(first_dir, MAX_DIR_ENTRIES * 128):
            data = self.sector(sect)
            for off in range(0, len(data), 128):
                entries.append(data[off : off + 128])
        if not entries:
            raise Missing("empty directory")

        def entry(i):
            e = entries[i]
            name_len = min(struct.unpack_from("<H", e, 64)[0], 64)
            name = e[: max(0, name_len - 2)].decode("utf-16-le", "replace")
            kind = e[66]
            left, right, child = struct.unpack_from("<III", e, 68)
            start, size_lo, size_hi = struct.unpack_from("<III", e, 116)
            size = size_lo if self.sector_size == 512 else size_lo | (size_hi << 32)
            return name, kind, left, right, child, start, size

        root = entry(0)
        self.root_start, self.root_size = root[5], root[6]
        stack, seen = [(root[4], "")], set()
        while stack:
            i, prefix = stack.pop()
            if i == NOSTREAM or i >= len(entries) or i in seen:
                continue
            seen.add(i)
            name, kind, left, right, child, start, size = entry(i)
            stack += [(left, prefix), (right, prefix)]
            if kind == 1:  # storage
                stack.append((child, prefix + name + "/"))
            elif kind == 2:  # stream
                self.streams[prefix + name] = (start, size)

    # --- streams --------------------------------------------------------------------------------------------------
    def _mini(self, n: int) -> int:
        per = self.sector_size // 4
        if self._minifat is None:
            values = []
            for sect in self.chain(self.first_minifat, self.n_minifat * self.sector_size):
                values.extend(struct.unpack(f"<{per}I", self.sector(sect)))
            self._minifat = values
        if n >= len(self._minifat):
            raise Missing("mini FAT entry outside the mini FAT")
        return self._minifat[n]

    def open(self, name: str, limit: int = MAX_STREAM) -> bytes:
        """Bytes of a stream (at most `limit`). Raises KeyError for an unknown name, Missing for unavailable bytes."""
        start, size = self.streams[name]
        size = min(size, limit)
        if size < self.mini_cutoff:
            if self._ministream is None:
                self._ministream = self._read_chain(self.root_start, self.root_size)
            out = bytearray()
            for sect in self.chain(start, size, self._mini, 64):
                if (sect + 1) * 64 > len(self._ministream):
                    raise Missing("mini sector outside the mini stream")
                out += self._ministream[sect * 64 : (sect + 1) * 64]
            return bytes(out[:size])
        return self._read_chain(start, size)

    def open_prefix(self, name: str, limit: int = MAX_STREAM) -> tuple:
        """(bytes, complete): the stream up to the first sector that is not available."""
        start, size = self.streams[name]
        if size < self.mini_cutoff:
            return self.open(name, limit), True
        out, size = bytearray(), min(size, limit)
        try:
            for sect in self.chain(start, size):
                out += self.sector(sect)
        except Missing:
            return bytes(out[:size]), False
        return bytes(out[:size]), True

    def find(self, *names: str) -> str | None:
        """First of the names that is a stream (case-insensitive, also inside one storage)."""
        lower = {k.lower(): k for k in self.streams}
        for name in names:
            if name.lower() in lower:
                return lower[name.lower()]
        return None
