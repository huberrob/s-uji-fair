"""SparseFile: a file of which only the head and the tail are known (an upload cut to head + tail)."""

from __future__ import annotations

import io


class SparseFile(io.RawIOBase):
    """Read-only file of `size` bytes of which only the first len(head) and the last len(tail) bytes are known
    (a large upload that was cut to head + tail). Reading inside the gap raises OSError, so zipfile / olefile can
    still read the directory at the end of the file and every entry that lies in the head or the tail."""

    def __init__(self, head: bytes, tail: bytes, size: int):
        self.head, self.tail, self.size, self.pos = head, tail, size, 0
        self.tail_start = size - len(tail)

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=io.SEEK_SET):
        if whence == io.SEEK_SET:
            self.pos = offset
        elif whence == io.SEEK_CUR:
            self.pos += offset
        else:
            self.pos = self.size + offset
        self.pos = max(0, self.pos)
        return self.pos

    def readinto(self, b):
        n = min(len(b), max(0, self.size - self.pos))
        if n <= 0:
            return 0
        end = self.pos + n
        if end <= len(self.head):
            chunk = self.head[self.pos : end]
        elif self.pos >= self.tail_start:
            chunk = self.tail[self.pos - self.tail_start : end - self.tail_start]
        else:
            raise OSError("this part of the file was not uploaded (only head and tail are known)")
        b[: len(chunk)] = chunk
        self.pos += len(chunk)
        return len(chunk)


def head_tail_file(head: bytes, tail: bytes, size: int):
    """File object over a whole file (no tail, size reached) or over head and tail of a large one."""
    if not tail and len(head) >= size:
        return io.BytesIO(head)
    return SparseFile(head, tail, size)
