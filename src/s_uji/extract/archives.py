"""Stage 6: archives and compressed files. Their content is identified and extracted like a file of its own.

gzip, bzip2 and xz (one compressed file, e.g. data.csv.gz, image.fits.gz, bundle.tar.gz), ZIP and tar: the members
(at most MAX_MEMBERS, in archive order, without folders and system files such as __MACOSX/) are identified with s-uji
and extracted; variables, metadata and text of all members are joined. Nested archives are opened up to MAX_DEPTH
levels. Decompressed bytes are limited (MAX_MEMBER_BYTES per member, MAX_TOTAL_BYTES per archive), so an archive bomb
stops early; what was not read makes the report incomplete.

These extractors are fallbacks: they run after the specific ones that share their key (Gnumeric, Data Package, R
data, ZIP-based packages). Members are identified with the matcher of the sample (the one that identified the archive).
The readers (decompression, ZIP local headers, system files) are in s_uji.containers.
"""

from __future__ import annotations

import io
import posixpath
import tarfile
import threading
import zipfile
import zlib

from ..containers import content_name, decompress_head, is_system_member, zip_local_entries
from .base import MAX_TEXT_CHARS, DataContentReport, DataVariable, extractor, matcher_of

MAX_DEPTH = 2  # archive in archive in archive: the innermost is not opened
MAX_MEMBERS = 50
MAX_MEMBER_BYTES = 5_000_000  # like the head F-UJI reads of a file
MAX_TOTAL_BYTES = 64 * 1024 * 1024
CHUNK = 256 * 1024
_LIST_KEYS = ("creator", "contributor", "keywords", "coverage_spatial")

_state = threading.local()  # nesting depth of the current extraction


def _depth() -> int:
    return getattr(_state, "depth", 0)


class _Budget:
    def __init__(self, total: int = MAX_TOTAL_BYTES):
        self.left = total

    def take(self, n: int) -> None:
        self.left -= n


def extract_member(data: bytes, name: str, size: int, matcher):
    """(identification record, report or None) of one member; data is its head (size: its full size)."""
    from .base import extract_content

    complete = len(data) >= size
    kw = {} if complete else {"size": size, "head_len": len(data)}
    record = matcher.identify(data, posixpath.basename(name), **kw)
    _state.depth = _depth() + 1
    try:
        report = extract_content(
            record, data, size=size, head_len=None if complete else len(data), filename=name, matcher=matcher
        )
    finally:
        _state.depth -= 1
    return record, report


def merge(parts, warnings, complete: bool, raw: dict) -> DataContentReport:
    """One report from the member reports [(member name, record, report)]."""
    variables, seen, meta, texts = [], set(), {}, []
    for name, record, report in parts:
        fmt = (record.get("identifiers") or [{}])[0].get("value") or record.get("format_name") or "?"
        raw[f"member {name}"] = f"{fmt} ({report.method})" if report else str(fmt)
        if report is None:
            continue
        for v in report.variables:
            if v.name not in seen:
                seen.add(v.name)
                variables.append(DataVariable(v.name, v.long_name, v.standard_name, v.unit))
        for key, value in report.metadata.items():
            if key in _LIST_KEYS:
                meta.setdefault(key, [])
                meta[key] += [x for x in value if x not in meta[key]]
            else:
                meta.setdefault(key, value)
        for key, value in report.metadata_raw.items():
            raw.setdefault(f"{name}: {key}", value)
        if report.text:
            texts.append(report.text)
        warnings += [f"{name}: {w}" for w in report.warnings]
        complete = complete and report.complete
    text = " ".join(texts)[:MAX_TEXT_CHARS]
    return DataContentReport(
        variables=variables, text=text, complete=complete, metadata=meta, metadata_raw=raw, warnings=warnings
    )


# --- single compressed files ----------------------------------------------------------------------------------
def _compressed(sample, kind: str):
    if _depth() >= MAX_DEPTH:
        return None
    limit = MAX_MEMBER_BYTES
    data, ended = decompress_head(sample.head, kind, limit + 1)
    if not data:
        return None
    if tarfile.is_tarfile(io.BytesIO(data[:10240])) or data[257:262] == b"ustar":
        return _tar_report(data[:MAX_TOTAL_BYTES], ended and len(data) <= limit and sample.is_complete, sample)
    complete = ended and len(data) <= limit and sample.is_complete
    data = data[:limit]
    name = content_name(sample.head, sample.filename)
    size = len(data) if complete else len(data) + 1  # unknown: bigger than what we have
    record, report = extract_member(data, name, size, matcher_of(sample))
    warnings = [] if complete else [f"{kind}: only the first {len(data)} decompressed bytes were read"]
    return merge([(name, record, report)], warnings, complete, {"compression": kind})


@extractor("gzip", mimes=("application/gzip", "application/x-gzip"), puids=("x-fmt/266",), fallback=True)
def gzip_file(sample):
    """gzip: the decompressed file (or tar archive) is extracted."""
    return _compressed(sample, "gzip") if sample.head[:2] == b"\x1f\x8b" else None


@extractor("bzip2", mimes=("application/x-bzip2", "application/x-bzip"), puids=("x-fmt/268",), fallback=True)
def bzip2_file(sample):
    return _compressed(sample, "bzip2") if sample.head[:3] == b"BZh" else None


@extractor("xz", mimes=("application/x-xz",), puids=("fmt/1098",), fallback=True)
def xz_file(sample):
    return _compressed(sample, "xz") if sample.head[:6] == b"\xfd7zXZ\x00" else None


# --- tar ----------------------------------------------------------------------------------------------------------
def _tar_report(data: bytes, complete: bool, sample):
    parts, warnings, raw, budget = [], [], {"archive": "tar"}, _Budget()
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
            for info in tf:
                if not info.isfile() or is_system_member(info.name):
                    continue
                if len(parts) >= MAX_MEMBERS or budget.left <= 0:
                    complete = False
                    warnings.append(f"tar: only the first {len(parts)} members were read")
                    break
                fh = tf.extractfile(info)
                head = fh.read(min(info.size, MAX_MEMBER_BYTES)) if fh else b""
                budget.take(len(head))
                if len(head) < min(info.size, MAX_MEMBER_BYTES):  # member cut by the end of the bytes available
                    complete = False
                    if not head:
                        break
                record, report = extract_member(head, info.name, info.size, matcher_of(sample))
                parts.append((info.name, record, report))
    except (tarfile.TarError, OSError, EOFError, ValueError):
        complete = False
        warnings.append("tar: the archive ends early (cut file)")
    if not parts:
        return None
    return merge(parts, warnings, complete, raw)


@extractor("tar", mimes=("application/x-tar",), puids=("x-fmt/265",), fallback=True)
def tar_file(sample):
    """tar: the first members are identified and extracted (members in the missing middle of a cut file not)."""
    if _depth() >= MAX_DEPTH:
        return None
    return _tar_report(sample.head[:MAX_TOTAL_BYTES], sample.is_complete, sample)


# --- ZIP ----------------------------------------------------------------------------------------------------------
@extractor("zip", mimes=("application/zip", "application/x-zip-compressed"), puids=("x-fmt/263",), fallback=True)
def zip_file(sample):
    """ZIP: the first members are identified and extracted; a member in the missing middle of a cut file is skipped."""
    if _depth() >= MAX_DEPTH or sample.head[:2] != b"PK":
        return None
    from .office import open_zip

    try:
        zf = open_zip(sample)
        infos = zf.infolist()
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
        return _zip_without_directory(sample)
    parts, warnings, raw, budget, complete = [], [], {"archive": "zip", "members": str(len(infos))}, _Budget(), True
    files = [i for i in infos if not i.is_dir() and not is_system_member(i.filename)]
    for info in files:
        if len(parts) >= MAX_MEMBERS or budget.left <= 0:
            complete = False
            warnings.append(f"zip: only the first {len(parts)} of {len(files)} members were read")
            break
        if info.flag_bits & 0x1:
            warnings.append(f"{info.filename}: encrypted")
            continue
        try:
            with zf.open(info) as fh:
                head = fh.read(min(info.file_size, MAX_MEMBER_BYTES))
        except (zipfile.BadZipFile, OSError, EOFError, zlib.error, NotImplementedError, ValueError) as e:
            complete = False
            warnings.append(f"{info.filename}: not readable ({type(e).__name__})")
            continue
        budget.take(len(head))
        record, report = extract_member(head, info.filename, info.file_size, matcher_of(sample))
        parts.append((info.filename, record, report))
    if not parts:
        return None
    return merge(parts, warnings, complete, raw)


def _zip_without_directory(sample):
    """A ZIP whose central directory is missing (download cut off before the end): the members are read through
    their local headers, as far as the data goes. Never complete."""
    parts, budget = [], _Budget()
    warnings = ["zip: central directory missing (cut file?), members read from the local headers"]
    for name, head, ended in zip_local_entries(sample.head, lambda n: not is_system_member(n), MAX_MEMBER_BYTES):
        if is_system_member(name) or not head:
            continue
        if len(parts) >= MAX_MEMBERS or budget.left <= 0:
            warnings.append(f"zip: only the first {len(parts)} members were read")
            break
        budget.take(len(head))
        size = len(head) if ended else len(head) + 1  # unknown: bigger than what we have
        record, report = extract_member(head, name, size, matcher_of(sample))
        parts.append((name, record, report))
    if not parts:
        return None
    return merge(parts, warnings, False, {"archive": "zip"})
