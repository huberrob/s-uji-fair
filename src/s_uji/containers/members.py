"""Archive members that are not part of the data: folders, version control and operating system files."""

from __future__ import annotations

import posixpath

SKIP_DIRS = ("__MACOSX/", ".git/", ".svn/")
SKIP_FILES = (".DS_Store", "Thumbs.db", "desktop.ini")
SKIP_PREFIXES = ("._", "~$")  # AppleDouble resource forks, Office lock files


def is_system_member(name: str) -> bool:
    """True for folders and for files that operating systems, Office or version control put into archives."""
    name = name.replace("\\", "/")
    base = posixpath.basename(name.rstrip("/"))
    return (
        not base
        or name.endswith("/")
        or base.startswith(SKIP_PREFIXES)
        or base in SKIP_FILES
        or any(name.startswith(d) or f"/{d}" in name for d in SKIP_DIRS)
    )
