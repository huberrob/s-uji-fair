"""OLE2 property sets SummaryInformation and DocumentSummaryInformation (title, author, dates, ...), which every OLE2
office file carries. The compound file reader itself is s_uji.containers.compound (re-exported here)."""

from __future__ import annotations

import struct
from datetime import datetime, timedelta, timezone

from ..containers.compound import ENDOFCHAIN, FREESECT, MAGIC, NOSTREAM, CompoundFile, Missing

__all__ = ["ENDOFCHAIN", "FREESECT", "MAGIC", "NOSTREAM", "CompoundFile", "Missing", "ole_metadata", "property_set"]

# --- Property sets ------------------------------------------------------------------------------------------------
_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)
SUMMARY_PIDS = {2: "title", 3: "subject", 4: "author", 5: "keywords", 6: "comments", 8: "last_author"}
SUMMARY_PIDS.update({9: "revision", 12: "created", 13: "last_saved", 18: "application"})
DOC_SUMMARY_PIDS = {2: "category", 14: "manager", 15: "company"}


def _filetime(value: int) -> str | None:
    if not value or value > 0x7FFFFFFFFFFFFFFF:
        return None
    try:
        return (_EPOCH + timedelta(microseconds=value // 10)).strftime("%Y-%m-%dT%H:%M:%S")
    except OverflowError:
        return None


_CODEPAGES = {
    65001: "utf-8",
    1200: "utf-16-le",
    10000: "mac_roman",
    0x8000: "mac_roman",
    0x8001: "cp1252",
    367: "ascii",
}


def codepage_name(cp: int) -> str:
    """Python codec of a Windows code page number (cp1252 if unknown)."""
    name = _CODEPAGES.get(cp, f"cp{cp}")
    try:
        "".encode(name)
    except LookupError:
        return "cp1252"
    return name


def property_set(data: bytes, pids: dict) -> dict:
    """Named string and date properties of the first section of a property set stream."""
    out = {}
    try:
        if data[:2] != b"\xfe\xff":
            return out
        (offset,) = struct.unpack_from("<I", data, 44)
        _size, count = struct.unpack_from("<II", data, offset)
        props = [struct.unpack_from("<II", data, offset + 8 + 8 * i) for i in range(min(count, 1000))]
        codepage = "cp1252"
        for pid, poff in props:
            if pid == 1:
                codepage = codepage_name(struct.unpack_from("<H", data, offset + poff + 4)[0])
        for pid, poff in props:
            name = pids.get(pid)
            if not name:
                continue
            pos = offset + poff
            (vt,) = struct.unpack_from("<I", data, pos)
            if vt == 0x1E:  # VT_LPSTR
                (n,) = struct.unpack_from("<I", data, pos + 4)
                raw = data[pos + 8 : pos + 8 + min(n, 65536)]
                try:
                    value = raw.decode(codepage, "replace")
                except LookupError:
                    value = raw.decode("cp1252", "replace")
            elif vt == 0x1F:  # VT_LPWSTR
                (n,) = struct.unpack_from("<I", data, pos + 4)
                value = data[pos + 8 : pos + 8 + 2 * min(n, 32768)].decode("utf-16-le", "replace")
            elif vt == 0x40:  # VT_FILETIME
                value = _filetime(struct.unpack_from("<Q", data, pos + 4)[0])
            else:
                continue
            value = (value or "").split("\x00", 1)[0].strip()
            if value:
                out[name] = value
    except struct.error:
        pass
    return out


def ole_metadata(cf: CompoundFile) -> tuple:
    """(metadata, raw) of SummaryInformation and DocumentSummaryInformation."""
    raw = {}
    for stream, pids in (
        ("\x05SummaryInformation", SUMMARY_PIDS),
        ("\x05DocumentSummaryInformation", DOC_SUMMARY_PIDS),
    ):
        if stream in cf.streams:
            try:
                raw.update(property_set(cf.open(stream, 1024 * 1024), pids))
            except Missing:
                continue
    keywords = [k.strip() for k in raw.get("keywords", "").replace(";", ",").split(",")]
    meta = {
        "title": raw.get("title"),
        "creator": [raw.get("author")],
        "contributor": [raw.get("last_author")] if raw.get("last_author") != raw.get("author") else [],
        "created_date": raw.get("created"),
        "modified_date": raw.get("last_saved"),
        "summary": raw.get("comments"),
        "keywords": keywords,
        "software": raw.get("application"),
        "creator_affiliation": raw.get("company"),
    }
    return meta, raw
