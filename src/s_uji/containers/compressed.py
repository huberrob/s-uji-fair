"""Single compressed streams (gzip, bzip2, xz): recognise, name and decompress the start, standard library only."""

from __future__ import annotations

import bz2
import lzma
import posixpath
import zlib

KINDS = ("gzip", "bzip2", "xz")
_EXTENSIONS = {".gz": "", ".gzip": "", ".bz2": "", ".xz": "", ".tgz": ".tar", ".tbz2": ".tar", ".txz": ".tar"}


def compression_of(head: bytes) -> str | None:
    """ "gzip", "bzip2" or "xz" by the magic bytes, else None."""
    if head[:2] == b"\x1f\x8b":
        return "gzip"
    if head[:3] == b"BZh":
        return "bzip2"
    if head[:6] == b"\xfd7zXZ\x00":
        return "xz"
    return None


def decompressor(kind: str):
    if kind == "gzip":
        return zlib.decompressobj(16 + zlib.MAX_WBITS)
    if kind == "bzip2":
        return bz2.BZ2Decompressor()
    if kind == "xz":
        return lzma.LZMADecompressor()
    raise ValueError(f"unknown compression {kind!r}")


def open_stream(fileobj, kind: str):
    """Decompressing file object over `fileobj` (whole stream, also concatenated gzip members)."""
    import gzip

    if kind == "gzip":
        return gzip.GzipFile(fileobj=fileobj)
    if kind == "bzip2":
        return bz2.BZ2File(fileobj)
    return lzma.LZMAFile(fileobj)


def decompress_head(data: bytes, kind: str, limit: int) -> tuple:
    """(first `limit` decompressed bytes, ended): ended is True if the whole stream was read (for gzip: all
    concatenated members). A cut or damaged stream gives what could be decompressed and ended False."""
    out, d, buf = bytearray(), decompressor(kind), data
    try:
        while len(out) < limit:
            out += d.decompress(buf, limit - len(out))
            if kind == "gzip":
                buf = d.unconsumed_tail
                if d.eof:
                    if d.unused_data[:2] != b"\x1f\x8b":
                        return bytes(out), True
                    d, buf = decompressor(kind), d.unused_data  # next gzip member
                elif not buf:
                    return bytes(out), False  # input used up: the file is cut
            else:
                buf = b""
                if d.eof:
                    return bytes(out), True
                if d.needs_input:
                    return bytes(out), False
    except (zlib.error, OSError, EOFError, lzma.LZMAError, ValueError):
        return bytes(out), False
    return bytes(out[:limit]), False


def gzip_member_name(head: bytes) -> str | None:
    """Original file name from the FNAME field of a gzip header, or None."""
    if len(head) <= 10 or head[:2] != b"\x1f\x8b" or not head[3] & 0x08:
        return None
    pos = 10
    if head[3] & 0x04:  # FEXTRA
        if len(head) < 12:
            return None
        pos += 2 + int.from_bytes(head[10:12], "little")
    end = head.find(b"\x00", pos, pos + 1024)
    if end <= pos:
        return None
    return posixpath.basename(head[pos:end].decode("latin-1").replace("\\", "/")) or None


def strip_compression_extension(name: str) -> str | None:
    """File name of the content: data.csv.gz -> data.csv, data.tgz -> data.tar; None without such an extension."""
    base = posixpath.basename((name or "").replace("\\", "/"))
    for ext, replacement in _EXTENSIONS.items():
        if base.lower().endswith(ext) and len(base) > len(ext):
            return base[: -len(ext)] + replacement
    return None


def content_name(head: bytes, filename: str | None, default: str = "content") -> str:
    """Name of the compressed content: gzip FNAME field, else the file name without .gz/.bz2/.xz/.tgz/..."""
    return gzip_member_name(head) or strip_compression_extension(filename or "") or default
