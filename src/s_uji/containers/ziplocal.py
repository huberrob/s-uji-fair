"""Sequential reading of a ZIP through its local file headers, for ZIPs without a readable central directory (a
download cut off before the end). Standard library only."""

from __future__ import annotations

import struct
import zlib

LOCAL_HEADER = b"PK\x03\x04"
MAX_ENTRIES = 1000


def zip_local_entries(data: bytes, want_content=lambda name: True, cap: int = 1024 * 1024, max_entries=MAX_ENTRIES):
    """Yields (path, bytes, ended) for the entries found by their local headers: at most `cap` decompressed bytes of
    each entry for which want_content(path) is true (stored and deflated entries; other methods and encrypted
    entries give b""), else b"". ended: the entry was read to its end (False: cut by `cap` or by the end of the data,
    or not read)."""
    pos, count = 0, 0
    while count < max_entries:
        pos = data.find(LOCAL_HEADER, pos)
        if pos < 0 or pos + 30 > len(data):
            return
        _, _, flags, method, _, _, _, comp_size, _, name_len, extra_len = struct.unpack(
            "<4sHHHHHIIIHH", data[pos : pos + 30]
        )
        start = pos + 30 + name_len + extra_len
        if start > len(data):
            return
        name = data[pos + 30 : pos + 30 + name_len].decode("utf-8" if flags & 0x800 else "cp437", "replace")
        sized = not flags & 0x08 and comp_size  # bit 3: sizes follow in a data descriptor
        chunk = data[start : start + comp_size] if sized else data[start:]
        content, consumed, ended = b"", None, False
        if want_content(name) and not name.endswith("/") and not flags & 0x01:
            try:
                if method == 0:
                    content = chunk[:cap]
                    ended = bool(sized) and len(chunk) == comp_size and comp_size <= cap
                elif method == 8:
                    dec = zlib.decompressobj(-zlib.MAX_WBITS)
                    content = dec.decompress(chunk, cap)
                    ended = dec.eof
                    if not sized and dec.eof:
                        consumed = len(chunk) - len(dec.unused_data)
            except zlib.error:
                content = b""
        count += 1
        yield name, content, ended
        # next header: after the entry if its size is known, else search on
        pos = start + comp_size if sized else start + (consumed or 1)
