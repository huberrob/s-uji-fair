"""F-UJI file types (config/fuji_formats.json, made from F-UJI's YAML by tools/update_fuji_formats.py).

Adds to an identification record the F-UJI entry of the best match: its key, the reasons it is listed ("level":
scientific format, open format, ...), lifecycle, decade introduced and disciplines. The entry is found by PRONOM PUID
first, then by MIME type (preferred one, then the aliases of the format), never by file extension.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

FUJI_FORMATS = Path(__file__).resolve().parent.parent / "config" / "fuji_formats.json"
FUJI_FIELDS = ("fuji_key", "level", "lifecycle", "introduced", "discipline")


@lru_cache(maxsize=4)
def fuji_index(path: str = str(FUJI_FORMATS)) -> tuple:
    """(formats, index): index maps a lower-case PUID or MIME type to [(position in the entry's list, number of
    identifiers of the entry, key)], best candidate first."""
    try:
        with open(path, encoding="utf-8") as fh:
            formats = json.load(fh).get("formats", {})
    except (OSError, ValueError):
        formats = {}
    index = {}
    for key, entry in formats.items():
        ids = [list(entry.get("puid") or []), list(entry.get("mime") or [])]
        count = len(ids[0]) + len(ids[1])
        for values in ids:
            for pos, value in enumerate(values):
                index.setdefault(value.lower(), []).append((pos, count, key))
    for candidates in index.values():
        candidates.sort()
    return formats, index


def fuji_entry(identifiers, path: str = str(FUJI_FORMATS)):
    """(key, entry) of the first identifier that is in the list. Of several entries with the same identifier the one
    that names it first in its list wins, then the one with fewer identifiers (the more specific one)."""
    formats, index = fuji_index(path)
    for value in identifiers:
        if not value:
            continue
        hits = index.get(value.split(";")[0].strip().lower())
        if hits:
            key = hits[0][2]
            return key, formats[key]
    return None, None


def fuji_fields(identifiers, path: str = str(FUJI_FORMATS)) -> dict:
    """{"fuji_key", "level", "lifecycle", "introduced", "discipline"} (all None if the format is not in the list)."""
    key, entry = fuji_entry(identifiers, path)
    if entry is None:
        return dict.fromkeys(FUJI_FIELDS)
    return {
        "fuji_key": key,
        "level": list(entry.get("reason") or []),
        "lifecycle": entry.get("lifecycle"),
        "introduced": entry.get("introduced"),
        "discipline": list(entry.get("discipline") or []),
    }
