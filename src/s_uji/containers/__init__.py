"""Reading containers and compressed files, shared by s_uji.identify (container signatures, members of archives)
and s_uji.extract (content of archives and of formats built on ZIP, OLE2 or HDF5). Standard library only.

sparse      SparseFile: a file of which only head and tail are known (an upload cut to head + tail)
compressed  gzip, bzip2, xz: recognise, name and decompress the start of a stream
ziplocal    ZIP entries from the local headers (ZIP without central directory, e.g. a cut download)
compound    OLE2 / Compound File Binary reader
sevenzip    7z header reader (entry names and sizes)
members     folders and system files in archives (__MACOSX/, .DS_Store, ...)
"""

from .compressed import compression_of, content_name, decompress_head, gzip_member_name, open_stream
from .members import is_system_member
from .sparse import SparseFile, head_tail_file
from .ziplocal import zip_local_entries

__all__ = [
    "SparseFile",
    "compression_of",
    "content_name",
    "decompress_head",
    "gzip_member_name",
    "head_tail_file",
    "is_system_member",
    "open_stream",
    "zip_local_entries",
]
