"""ContainerHelper: opens containers (ZIP, OLE2, GZIP, 7z, ...) and checks container signatures."""
from __future__ import annotations

import gzip
import io
import os
import struct
import tarfile
import zipfile
import zlib


class SparseFile(io.RawIOBase):
    """Read-only file of `size` bytes of which only the first len(head) and the last len(tail) bytes are known
    (a large upload that was cut to head + tail). Reading inside the gap raises OSError, so zipfile / olefile can
    still read the directory at the end of the file and every entry that lies in the head or the tail."""

    def __init__(self, head: bytes, tail: bytes, size: int):
        self.head, self.tail, self.size, self.pos = head, tail, size, 0
        self.tail_start = size - len(tail)

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos

    def seek(self, offset, whence=io.SEEK_SET):
        self.pos = offset if whence == io.SEEK_SET else self.pos + offset if whence == io.SEEK_CUR else self.size + offset
        self.pos = max(0, self.pos)
        return self.pos

    def readinto(self, b):
        n = min(len(b), max(0, self.size - self.pos))
        if n <= 0:
            return 0
        end = self.pos + n
        if end <= len(self.head):
            chunk = self.head[self.pos:end]
        elif self.pos >= self.tail_start:
            chunk = self.tail[self.pos - self.tail_start:end - self.tail_start]
        else:
            raise OSError("this part of the file was not uploaded (only head and tail are known)")
        b[:len(chunk)] = chunk
        self.pos += len(chunk)
        return len(chunk)


class ContainerHelper:
    """Opens containers (ZIP, OLE2) and checks container signatures.
    signatures/index are the dicts of the FileMatcher (filled there)."""

    def __init__(self, sequences, signatures, index, ole2_strict=False):
        self.sequences, self.signatures, self.index = sequences, signatures, index
        # False: olefile reads damaged OLE2 files (truncated, broken FAT/directory) tolerantly and the type is
        # still recognised. True: like DROID/Siegfried - such files count as unreadable (generic fmt/111 only).
        self.ole2_strict = ole2_strict
        self.issues = []                  # defects of the container opened last
        self._extents, self._extents_for = {}, -1

    OLE2_MEMORY_LIMIT = 2 * 1024 * 1024   # OLE2 files up to this size are read at once (olefile reads sector by sector)
    OLE2_MIN_READ = 4096                  # at least this much of a stream is read when only its beginning is needed

    def content_extents(self):
        """{path: (head, tail)} for every container path that has a binary signature: how many bytes from the start
        and from the end of that stream/entry the signatures can look at (None = unbounded). Paths that are not
        listed only have to exist (WordDocument, Workbook, ... can be many MB and are never read)."""
        if self._extents_for != len(self.signatures):             # the signatures dict is filled after construction
            ext = {}
            for sig in self.signatures.values():
                for fe in sig["files"]:
                    for rec in fe["signatures"]:
                        tot = {"bof": 0, "eof": 0}
                        for q in rec["sequences"]:
                            a, ref = q["anchor"], q["reference"]
                            frag = a["left_max"] + a["right_max"] if None not in (a["left_max"], a["right_max"]) else None
                            if a["max_offset"] is None or frag is None or tot[ref] is None:
                                tot[ref] = None
                            else:
                                tot[ref] += a["max_offset"] + frag + a["length"]
                        old = ext.get(fe["path"], (0, 0))
                        ext[fe["path"]] = tuple(None if (o is None or t is None) else max(o, t)
                                                for o, t in zip(old, (tot["bof"], tot["eof"])))
            self._extents, self._extents_for = ext, len(self.signatures)
        return self._extents

    def identify(self, packed, ctype):
        """A container signature matches if all of its <File> entries match: path present and (if given) the
        binary signature on the stream. Returns [(signature_id, puid, bits)]."""
        candidates = set()
        for p in packed:
            candidates |= self.index.get(p, set())
        self.sequences.reset()
        caches, out = {}, []
        for cid in candidates:
            sig = self.signatures[cid]
            if sig["type"] and sig["type"] != ctype:
                continue
            total = 0.0
            for fe in sig["files"]:
                entry = packed.get(fe["path"])
                if entry is None:
                    break
                if fe["signatures"]:
                    cache = caches.setdefault(fe["path"], {})
                    bits = [b for b in (self.sequences.signature_bits(entry["bytes"], r, cache)
                                        for r in fe["signatures"]) if b is not None]
                    if not bits:
                        break
                    total += max(bits)
            else:
                out.extend((cid, puid, total) for puid in sig["puids"])
        return out

    def unpack(self, source, ctype="zip", wanted=None):
        """Entries of a container: {path: {"path", "name", "bytes", "puid"}}.
        source: file path or file-like. wanted: set of paths relevant for container signatures.
        Entries are listed with their paths; bytes are read only where a binary signature needs them (and only as much
        as it needs), the others have empty bytes: presence is all that is checked. ole2: only streams from `wanted`."""
        self.issues = []
        if ctype == "zip":
            return self._unpack_zip(source)
        if ctype == "ole2":
            return self._unpack_ole2(source, wanted)
        if ctype == "gzip":
            return self._unpack_gzip(source)
        if ctype == "7z":
            return self._unpack_7z(source)
        return {}

    def _unpack_7z(self, source):
        """7z: the entry names from the archive header (at the end; usually LZMA-compressed, unpacked with the
        standard lzma module). Entries are never decompressed, so 7z container signatures can only test paths.
        Besides the full paths, every file extension is offered as a pseudo path "*.ext" (lower case, any folder):
        <Path>*.mxd</Path> means "some entry ends with .mxd"."""
        from .sevenzip import SevenZipError, entries

        def read_from(fh, size):
            def read(offset, n):
                if offset + n > size:
                    raise OSError("outside the archive")
                fh.seek(offset)
                return fh.read(n)

            return read

        try:
            if isinstance(source, (str, os.PathLike)):
                with open(source, "rb") as fh:
                    size = fh.seek(0, os.SEEK_END)
                    names = entries(read_from(fh, size), size)
            else:
                size = source.seek(0, os.SEEK_END)
                names = entries(read_from(source, size), size)
        except (SevenZipError, OSError, ValueError) as e:
            self.issues.append(f"7z: {e}")
            return {}
        packed = {}
        for name, _empty in names:
            packed[name] = {"path": name, "name": name.split("/")[-1], "bytes": b"", "puid": None}
            base = name.rsplit("/", 1)[-1]
            if "." in base.strip("."):
                ext = "*." + base.rsplit(".", 1)[-1].lower()
                packed.setdefault(ext, {"path": ext, "name": ext, "bytes": b"", "puid": None})
        return packed

    GZIP_HEAD = 4096                      # decompressed bytes that gzip container signatures can look at (at least)
    GZIP_READ = 256 * 1024                # compressed bytes read for that

    def _unpack_gzip(self, source):
        """GZIP: one virtual entry "." = the first decompressed bytes of the stream (BGZF: first block). Container
        signatures with ContainerType="GZIP" and <Path>.</Path> check their byte sequences on it (e.g. BAM = BGZF with
        "BAM\\1" after decompression, R serialisation). Only the head is decompressed; a truncated or damaged stream
        yields what could be read (issues records it)."""
        ext = self.content_extents().get(".", (0, 0))
        want = max(self.GZIP_HEAD, ext[0] or 0)                   # bof only: an eof signature needs the whole stream
        try:
            if isinstance(source, (str, os.PathLike)):
                with open(source, "rb") as f:
                    raw = f.read(self.GZIP_READ)
            else:
                raw = source.read(self.GZIP_READ)
            d = zlib.decompressobj(16 + zlib.MAX_WBITS)
            head = d.decompress(raw, want)
        except (OSError, zlib.error) as e:
            self.issues.append(f"gzip: {e}")
            head = b""
        return {".": {"path": ".", "name": ".", "bytes": head, "puid": None}} if head else {}

    def _unpack_zip(self, source):
        """ZIP entries. Only entries that have a binary container signature are read, and of those only as much as
        the signatures can look at (head; the tail needs the whole entry, a ZIP stream cannot seek). All other
        entries are listed with empty bytes: presence is all that is checked (docx: [Content_Types].xml and the
        word/ folder are mostly just checked for existence)."""
        packed, need = {}, self.content_extents()
        try:
            with zipfile.ZipFile(source) as zipf:
                for info in zipf.infolist():
                    zf = info.filename
                    content = b""
                    if zf in need and not info.is_dir():
                        head, tail = need[zf]
                        try:
                            with zipf.open(info) as ucf:
                                content = ucf.read() if (head is None or tail) else ucf.read(max(head, 1))
                        except Exception:
                            continue
                    packed[zf] = {"path": zf, "name": zf.split("/")[-1], "bytes": content, "puid": None}
        except Exception:
            # no readable central directory (download cut off before the end): read the local headers
            for zf, content in self.zip_local_entries(source, lambda name: name in need):
                if zf not in packed:
                    packed[zf] = {"path": zf, "name": zf.split("/")[-1], "bytes": content, "puid": None}
            if packed:
                self.issues.append("ZIP directory missing (truncated file?), entries read from the local headers")
        return packed

    CHILD_READ_CAP = 1024 * 1024          # generic ZIP: at most this much of each entry is read to identify it

    def zip_children(self, source, skip=()):
        """Generic ZIP (no container signature matched): yields (name, head bytes[, size]) of every file entry not in
        `skip`, reading at most CHILD_READ_CAP bytes of each. Without a readable central directory (a download cut
        off before the end) the entries are read from their local headers, as far as the data goes (like Tika's
        streaming ZIP parser)."""
        try:
            zipf = zipfile.ZipFile(source)
        except Exception:
            for name, content in self.zip_local_entries(source, lambda name: True):
                if not name.endswith("/") and name not in skip:
                    yield name.split("/")[-1], content
            return
        with zipf:
            for info in zipf.infolist():
                if info.is_dir() or info.filename in skip:
                    continue
                try:
                    with zipf.open(info) as ucf:
                        content = ucf.read(self.CHILD_READ_CAP)
                except OSError:
                    # the entry lies in the unknown part of a head + tail file (SparseFile): listed by its name
                    # only (None: not read), identified by its extension
                    content = None
                except Exception:
                    continue
                yield info.filename.split("/")[-1], content, info.file_size   # size from the directory

    ZIP_LOCAL_HEADER = b"PK\x03\x04"
    ZIP_MAX_LOCAL_ENTRIES = 1000

    @staticmethod
    def _all_bytes(source):
        """The (known) bytes of a source: path, bytes or file-like (a SparseFile: its head)."""
        if isinstance(source, (bytes, bytearray)):
            return bytes(source)
        if isinstance(source, (str, os.PathLike)):
            with open(source, "rb") as fh:
                return fh.read()
        if isinstance(source, SparseFile):
            return source.head
        source.seek(0)
        return source.read()

    def zip_local_entries(self, source, want_content):
        """Sequential reading of a ZIP through its local file headers, for ZIPs without a readable central
        directory (truncated). Yields (path, bytes): at most CHILD_READ_CAP decompressed bytes of each entry for
        which want_content(path) is true (stored and deflated entries), else b"". An entry cut off by the end of
        the data yields what could be decompressed."""
        try:
            data = self._all_bytes(source)
        except (OSError, ValueError):
            return
        pos, count = 0, 0
        while count < self.ZIP_MAX_LOCAL_ENTRIES:
            pos = data.find(self.ZIP_LOCAL_HEADER, pos)
            if pos < 0 or pos + 30 > len(data):
                return
            _, _, flags, method, _, _, _, comp_size, _, name_len, extra_len = struct.unpack(
                "<4sHHHHHIIIHH", data[pos:pos + 30])
            start = pos + 30 + name_len + extra_len
            if start > len(data):
                return
            name = data[pos + 30:pos + 30 + name_len].decode("utf-8" if flags & 0x800 else "cp437", "replace")
            sized = not flags & 0x08 and comp_size                 # bit 3: sizes follow in a data descriptor
            chunk = data[start:start + comp_size] if sized else data[start:]
            content, consumed = b"", None
            if want_content(name) and not name.endswith("/"):
                try:
                    if method == 0:
                        content = chunk[:self.CHILD_READ_CAP]
                    elif method == 8:
                        dec = zlib.decompressobj(-zlib.MAX_WBITS)
                        content = dec.decompress(chunk, self.CHILD_READ_CAP)
                        if not sized and dec.eof:
                            consumed = len(chunk) - len(dec.unused_data)
                except zlib.error:
                    content = b""
            count += 1
            yield name, content
            # next header: after the entry if its size is known, else search on
            pos = start + comp_size if sized else start + (consumed or 1)

    CHILD_MAX_ENTRIES = 200                                      # TAR / TAR.GZ: members identified at most

    def stream_children(self, source, ctype):
        """Generic GZIP / TAR (no container signature matched): yields (name, head bytes[, size]). TAR, TAR.GZ/BZ2/XZ: every
        file member; single-stream GZIP: the decompressed stream (name from the gzip header or without ".gz").
        Reads at most CHILD_READ_CAP bytes of each."""
        opener = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
        try:
            fobj = open(opener, "rb") if isinstance(opener, (str, os.PathLike)) else opener
        except OSError:
            return
        try:
            try:
                fobj.seek(0)
                with tarfile.open(fileobj=fobj, mode="r:*") as tf:
                    n = 0
                    for ti in tf:
                        if not ti.isfile():
                            continue
                        n += 1
                        if n > self.CHILD_MAX_ENTRIES:
                            break
                        try:
                            yield ti.name.split("/")[-1], tf.extractfile(ti).read(self.CHILD_READ_CAP), ti.size
                        except Exception:
                            continue
                    if n:
                        return
            except (tarfile.TarError, EOFError, OSError, zlib.error):
                pass
            if ctype != "gzip":
                return
            fobj.seek(0)
            head = fobj.read(10)
            if head[:2] != b"\x1f\x8b":
                return
            name = ""
            if head[3] & 0x08:                                    # FNAME flag: original file name in the header
                fobj.seek(10)
                if head[3] & 0x04:
                    xlen = int.from_bytes(fobj.read(2), "little")
                    fobj.seek(xlen, 1)
                raw = bytearray()
                while True:
                    b = fobj.read(1)
                    if not b or b == b"\0" or len(raw) > 255:
                        break
                    raw += b
                name = raw.decode("latin-1")
            if not name and isinstance(opener, (str, os.PathLike)):
                base = os.path.basename(str(opener))
                name = base[:-3] if base.lower().endswith(".gz") and len(base) > 3 else base
            fobj.seek(0)
            try:
                with gzip.GzipFile(fileobj=fobj) as gz:
                    data = gz.read(self.CHILD_READ_CAP)
            except (OSError, EOFError, zlib.error):
                return
            if data:
                yield name or "stream", data
        finally:
            if fobj is not opener:
                fobj.close()

    def _unpack_ole2_stdlib(self, source, wanted=None):
        """OLE2 streams without olefile: s_uji's own compound file reader (standard library). Same paths and content
        as _unpack_ole2; a damaged or cut file whose directory cannot be read gives no entries (issues says why)."""
        from .compound import CompoundFile, Missing

        def reader_of(fh):
            def read(offset, n):
                fh.seek(offset)
                return fh.read(n)

            return read

        need, packed = self.content_extents(), {}
        fh = None
        try:
            if isinstance(source, (str, os.PathLike)):
                fh = open(source, "rb")  # noqa: SIM115  (closed in finally, read by the reader below)
                size = os.fstat(fh.fileno()).st_size
                cf = CompoundFile(size=size, reader=reader_of(fh))
            else:
                size = source.seek(0, os.SEEK_END)
                cf = CompoundFile(size=size, reader=reader_of(source))
            for name in cf.streams:
                path = "/".join(e.lstrip("\x00\x01\x02\x03\x04\x05\x06") for e in name.split("/"))
                if wanted is not None and path not in wanted:
                    continue
                content = b""
                if path in need:
                    head, tail = need[path]
                    limit = max(head, self.OLE2_MIN_READ) if head is not None and not tail else cf.streams[name][1]
                    try:
                        content = cf.open(name, limit)
                    except Missing:
                        continue
                packed[path] = {"path": path, "name": path.split("/")[-1], "bytes": content, "puid": None}
        except (Missing, OSError, ValueError, struct.error) as e:
            self.issues = [f"OLE2: {e}"]
            return {}
        finally:
            if fh is not None:
                fh.close()
        return packed

    def _read_ole_stream(self, ole, entry, head, tail):
        """Bytes of one OLE2 stream. If only the beginning is needed from a large stream, just its first sectors are
        loaded (olefile's openstream would read all of it: tens of ms for a 20 MB WordDocument)."""
        if head is not None and not tail and ole.get_size(entry) > max(head, self.OLE2_MIN_READ) \
                and ole.get_size(entry) >= ole.minisectorcutoff:
            try:                                                  # uses olefile internals; falls back below
                first = ole.direntries[ole._find(entry)].isectStart
                return ole._open(first, max(head, self.OLE2_MIN_READ), force_FAT=True).read()
            except Exception:
                pass
        return ole.openstream(entry).read()

    def _unpack_ole2(self, source, wanted=None):
        """OLE2 streams. Path = names joined with '/'; control characters at the start of a name (\\x01CompObj,
        \\x05SummaryInformation) are dropped, as the container signatures write them."""
        try:
            import olefile
        except ImportError:
            return self._unpack_ole2_stdlib(source, wanted)
        packed = {}
        if isinstance(source, (str, os.PathLike)):                # one sequential read instead of many small ones
            try:
                if os.path.getsize(source) <= self.OLE2_MEMORY_LIMIT:
                    with open(source, "rb") as fh:
                        source = io.BytesIO(fh.read())
            except OSError:
                pass
        need = self.content_extents()
        try:
            ole = olefile.OleFileIO(source, raise_defects=olefile.DEFECT_INCORRECT) if self.ole2_strict \
                else olefile.OleFileIO(source)
        except Exception as e:
            self.issues = [str(e)]
            return {}
        self.issues = [str(msg) for _cls, msg in ole.parsing_issues]
        try:
            for entry in ole.listdir(streams=True, storages=False):
                path = "/".join(e.lstrip("\x00\x01\x02\x03\x04\x05\x06") for e in entry)
                if wanted is not None and path not in wanted:
                    continue
                content = b""
                if path in need:
                    try:
                        content = self._read_ole_stream(ole, entry, *need[path])
                    except Exception:
                        continue
                packed[path] = {"path": path, "name": path.split("/")[-1], "bytes": content, "puid": None}
        finally:
            ole.close()
        return packed