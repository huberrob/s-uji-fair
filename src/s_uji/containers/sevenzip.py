"""7z archives: names (and sizes) of the entries, read from the header at the end of the archive.

Standard library only. An encoded header (the usual case: the header is itself LZMA-compressed) is unpacked with the
lzma module; LZMA, LZMA2 and an uncompressed header are supported, encrypted headers are not. Nothing of the packed
entries is decompressed: container signatures on 7z can test entry names (paths) only.
"""

from __future__ import annotations

import lzma
import struct
import zlib

MAGIC = b"7z\xbc\xaf\x27\x1c"
MAX_HEADER = 16 * 1024 * 1024  # packed and unpacked header bytes at most
MAX_ENTRIES = 1_000_000

K_END, K_HEADER, K_ARCHIVE_PROPERTIES, K_ADDITIONAL_STREAMS, K_MAIN_STREAMS, K_FILES_INFO = 0, 1, 2, 3, 4, 5
K_PACK_INFO, K_UNPACK_INFO, K_SUBSTREAMS_INFO, K_SIZE, K_CRC, K_FOLDER = 6, 7, 8, 9, 10, 11
K_CODERS_UNPACK_SIZE, K_NUM_UNPACK_STREAM, K_EMPTY_STREAM, K_NAME, K_DUMMY, K_ENCODED_HEADER = 12, 13, 14, 17, 25, 23


class SevenZipError(Exception):
    """Not a 7z archive, a header that cannot be read (cut file, encryption, unknown coder) or a broken header."""


class _Reader:
    def __init__(self, data: bytes):
        self.data, self.pos = data, 0

    def byte(self) -> int:
        if self.pos >= len(self.data):
            raise SevenZipError("header ends early")
        b = self.data[self.pos]
        self.pos += 1
        return b

    def take(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.data):
            raise SevenZipError("header ends early")
        out = self.data[self.pos : self.pos + n]
        self.pos += n
        return out

    def number(self) -> int:
        """7z NUMBER: the leading one bits of the first byte give the count of following little-endian bytes."""
        first, mask, value = self.byte(), 0x80, 0
        for i in range(8):
            if not first & mask:
                return value | ((first & (mask - 1)) << (8 * i))
            value |= self.byte() << (8 * i)
            mask >>= 1
        return value

    def bits(self, n: int) -> list:
        out, mask, b = [], 0, 0
        for _ in range(n):
            if not mask:
                b, mask = self.byte(), 0x80
            out.append(bool(b & mask))
            mask >>= 1
        return out

    def defined(self, n: int) -> list:
        all_defined = self.byte()
        return [True] * n if all_defined else self.bits(n)


def _skip_digests(r: _Reader, n: int) -> None:
    r.take(4 * sum(r.defined(n)))


def _pack_info(r: _Reader) -> dict:
    info = {"pos": r.number(), "count": r.number(), "sizes": []}
    _limit(info["count"])
    while True:
        prop = r.byte()
        if prop == K_END:
            return info
        if prop == K_SIZE:
            info["sizes"] = [r.number() for _ in range(info["count"])]
        elif prop == K_CRC:
            _skip_digests(r, info["count"])
        else:
            raise SevenZipError(f"unexpected property {prop} in PackInfo")


def _folder(r: _Reader) -> dict:
    coders, out_total, in_total = [], 0, 0
    for _ in range(_limit(r.number(), 64)):
        flags = r.byte()
        coder_id = r.take(flags & 0x0F)
        n_in, n_out = (r.number(), r.number()) if flags & 0x10 else (1, 1)
        props = r.take(r.number()) if flags & 0x20 else b""
        if flags & 0x80:
            raise SevenZipError("alternative coder methods are not supported")
        coders.append((coder_id, props))
        in_total += n_in
        out_total += n_out
    for _ in range(out_total - 1):  # bind pairs
        r.number(), r.number()
    packed = in_total - (out_total - 1)
    if packed > 1:
        for _ in range(packed):
            r.number()
    return {"coders": coders, "outs": out_total}


def _streams_info(r: _Reader) -> dict:
    info = {"pack": None, "folders": [], "unpack_sizes": [], "folder_crc": [], "substreams": None}
    while True:
        prop = r.byte()
        if prop == K_END:
            return info
        if prop == K_PACK_INFO:
            info["pack"] = _pack_info(r)
        elif prop == K_UNPACK_INFO:
            if r.byte() != K_FOLDER:
                raise SevenZipError("UnpackInfo without folders")
            n = _limit(r.number())
            if r.byte():  # external
                raise SevenZipError("external folders are not supported")
            info["folders"] = [_folder(r) for _ in range(n)]
            if r.byte() != K_CODERS_UNPACK_SIZE:
                raise SevenZipError("UnpackInfo without sizes")
            info["unpack_sizes"] = [[r.number() for _ in range(f["outs"])] for f in info["folders"]]
            while (prop := r.byte()) != K_END:
                if prop == K_CRC:
                    info["folder_crc"] = r.defined(len(info["folders"]))
                    r.take(4 * sum(info["folder_crc"]))
                else:
                    raise SevenZipError(f"unexpected property {prop} in UnpackInfo")
        elif prop == K_SUBSTREAMS_INFO:
            info["substreams"] = _substreams_info(r, info)
        else:
            raise SevenZipError(f"unexpected property {prop} in StreamsInfo")


def _substreams_info(r: _Reader, info: dict) -> list:
    folders = info["folders"]
    known = info["folder_crc"] or [False] * len(folders)
    counts = [1] * len(folders)
    prop = r.byte()
    if prop == K_NUM_UNPACK_STREAM:
        counts = [_limit(r.number()) for _ in folders]
        prop = r.byte()
    if prop == K_SIZE:
        for c in counts:
            for _ in range(max(c - 1, 0)):
                r.number()
        prop = r.byte()
    while prop != K_END:
        if prop == K_CRC:  # digests of the streams whose CRC is not known from their folder already
            _skip_digests(r, sum(c for c, k in zip(counts, known) if not (c == 1 and k)))
        else:
            raise SevenZipError(f"unexpected property {prop} in SubStreamsInfo")
        prop = r.byte()
    return counts


def _limit(n: int, top: int = MAX_ENTRIES) -> int:
    if n > top:
        raise SevenZipError("count too large")
    return n


def _decode(packed: bytes, folder: dict, size: int) -> bytes:
    """Unpack the encoded header: one coder, LZMA (03 01 01), LZMA2 (21) or Copy (00)."""
    if len(folder["coders"]) != 1:
        raise SevenZipError("header with more than one coder")
    coder_id, props = folder["coders"][0]
    if size > MAX_HEADER:
        raise SevenZipError("header too large")
    if coder_id == b"\x00":
        return packed[:size]
    if coder_id == b"\x03\x01\x01" and len(props) == 5:
        lclppb, dict_size = props[0], struct.unpack("<I", props[1:5])[0]
        flt = {"id": lzma.FILTER_LZMA1, "dict_size": dict_size, "lc": lclppb % 9, "lp": (lclppb // 9) % 5,
               "pb": lclppb // 45}  # fmt: skip
    elif coder_id == b"\x21" and len(props) == 1:
        bits = props[0]
        dict_size = 0xFFFFFFFF if bits == 40 else (2 | (bits & 1)) << (bits // 2 + 11)
        flt = {"id": lzma.FILTER_LZMA2, "dict_size": dict_size}
    elif coder_id == b"\x06\xf1\x07\x01":
        raise SevenZipError("encrypted header")
    else:
        raise SevenZipError(f"header coder {coder_id.hex()} not supported")
    try:
        out = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=[flt]).decompress(packed, max_length=size)
    except (lzma.LZMAError, ValueError) as e:
        raise SevenZipError(f"header not decodable: {e}") from e
    if len(out) < size:
        raise SevenZipError("header ends early")
    return out


def _files_info(r: _Reader) -> list:
    n = _limit(r.number())
    names, empty = [""] * n, [False] * n
    while True:
        prop = r.byte()
        if prop == K_END:
            break
        size = r.number()
        body = r.take(size)
        if prop == K_NAME:
            if not body or body[0]:
                raise SevenZipError("external names are not supported")
            parts = body[1:].decode("utf-16-le", "replace").split("\x00")
            names = (parts + [""] * n)[:n]
        elif prop == K_EMPTY_STREAM:
            empty = _Reader(body).bits(n)
    return [(name.replace("\\", "/"), is_empty) for name, is_empty in zip(names, empty)]


def entries(read, size: int) -> list:
    """[(path, empty_stream)] of the entries of a 7z archive. `read(offset, n)` returns n bytes at offset (raises
    OSError or returns less outside the bytes available); size is the archive size."""
    start = read(0, 32)
    if len(start) < 32 or start[:6] != MAGIC:
        raise SevenZipError("not a 7z archive")
    next_offset, next_size, next_crc = struct.unpack_from("<QQI", start, 12)
    if next_size == 0:
        return []
    if next_size > MAX_HEADER or 32 + next_offset + next_size > size:
        raise SevenZipError("header outside the archive")
    try:
        header = read(32 + next_offset, next_size)
    except OSError as e:
        raise SevenZipError("header outside the bytes available") from e
    if len(header) < next_size or zlib.crc32(header) != next_crc:
        raise SevenZipError("header CRC mismatch")
    for _ in range(4):  # an encoded header may (in theory) encode another encoded header
        r = _Reader(header)
        kind = r.byte()
        if kind == K_HEADER:
            return _header(r)
        if kind != K_ENCODED_HEADER:
            raise SevenZipError("unknown header type")
        info = _streams_info(r)
        if not info["pack"] or not info["folders"]:
            raise SevenZipError("encoded header without streams")
        packed_size = info["pack"]["sizes"][0] if info["pack"]["sizes"] else 0
        if packed_size > MAX_HEADER:
            raise SevenZipError("header too large")
        try:
            packed = read(32 + info["pack"]["pos"], packed_size)
        except OSError as e:
            raise SevenZipError("header outside the bytes available") from e
        header = _decode(packed, info["folders"][0], info["unpack_sizes"][0][-1])
    raise SevenZipError("too many nested headers")


def _header(r: _Reader) -> list:
    while True:
        prop = r.byte()
        if prop == K_END:
            return []
        if prop == K_ARCHIVE_PROPERTIES:
            while r.byte() != K_END:
                r.take(r.number())
        elif prop in (K_ADDITIONAL_STREAMS, K_MAIN_STREAMS):
            _streams_info(r)
        elif prop == K_FILES_INFO:
            return _files_info(r)
        else:
            raise SevenZipError(f"unexpected property {prop} in Header")
