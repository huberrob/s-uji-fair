"""Data classes, the extractor registry and the dispatch by identified format.

An extractor is a function ``f(sample: FileSample) -> DataContentReport | None`` registered for the MIME types and
PRONOM PUIDs of the formats it reads. Which extractor runs is decided by what s-uji identified (``record["details"]``,
best match first), never by the file extension. ``None`` means "not my format after all / nothing found": the next
candidate is tried, and at the end the plain text extractor if the bytes are text.
"""

from __future__ import annotations

import importlib.util
import re
import threading
from dataclasses import asdict, dataclass, field
from typing import Callable

MAX_VARIABLES = 2000  # more variables are cut off (with a warning)
MAX_TEXT_CHARS = 5_000_000  # longer text is cut off (with a warning)

_WS = re.compile(r"\s+")

# Keys of DataContentReport.metadata. The first ones are those of F-UJI (Mapper.REFERENCE_METADATA_LIST), the
# others are our own for information F-UJI has no key for.
FUJI_METADATA_KEYS = (
    "title",
    "creator",
    "contributor",
    "publisher",
    "publication_date",
    "created_date",
    "modified_date",
    "summary",
    "keywords",
    "license",
    "object_identifier",
    "coverage_spatial",
    "coverage_temporal",
)
OWN_METADATA_KEYS = (
    "creator_affiliation",  # organisation of the creator(s)
    "project",  # project, mission, campaign, study
    "source",  # instrument, platform or model that produced the data
    "software",  # program that wrote the file
    "contact",  # contact address given in the file
)
METADATA_KEYS = FUJI_METADATA_KEYS + OWN_METADATA_KEYS
LIST_METADATA_KEYS = {"creator", "contributor", "keywords", "coverage_spatial"}


@dataclass
class DataVariable:
    """One variable (column, channel, curve, parameter) of a data file."""

    name: str
    long_name: str | None = None
    standard_name: str | None = None
    unit: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class DataContentReport:
    """What an extractor found in a data file.

    variables: variables in file order, names unique.
    text: whitespace-normalised text; for text formats the text of the file (head and tail), for formats without a
          text body the variable names, long names, standard names and units joined by blanks.
    method: name of the extractor that produced the report.
    complete: False if the variables (or the text) may be incomplete because only the head and tail were available.
    warnings: problems that did not stop the extraction.
    metadata: descriptive metadata found in the file, keys as in F-UJI (METADATA_KEYS), strings or (creator,
          contributor, keywords, coverage_spatial) lists of strings; dates as ISO 8601 where the format allows it.
          Only what the file states: dates of creation or revision are not publication dates.
    metadata_raw: the same information with the format's own keys and values (provenance), strings.
    """

    variables: list = field(default_factory=list)
    text: str = ""
    method: str = ""
    complete: bool | None = None  # None: set from the sample by extract_content()
    warnings: list = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    metadata_raw: dict = field(default_factory=dict)

    def variable_names(self) -> list:
        return [v.name for v in self.variables]

    def as_dict(self) -> dict:
        return {
            "variables": [v.as_dict() for v in self.variables],
            "text": self.text,
            "method": self.method,
            "complete": bool(self.complete),
            "warnings": list(self.warnings),
            "metadata": dict(self.metadata),
            "metadata_raw": dict(self.metadata_raw),
        }


class FileSample:
    """The bytes F-UJI (or the API) has of a file: the whole file, or its head and tail.

    data/size/head_len follow FileMatcher.identify(): with head_len, ``data`` is the first head_len bytes joined with
    the last bytes of a file of ``size`` bytes. matcher: the FileMatcher that identified the file; extractors that
    identify embedded files (members of archives) use it (see matcher_of()).
    """

    def __init__(self, data: bytes, size: int | None = None, head_len: int | None = None, filename=None, matcher=None):
        data = bytes(data or b"")
        self.filename = filename
        self.matcher = matcher
        if head_len is not None and 0 <= head_len <= len(data):
            self.head, self.tail = data[:head_len], data[head_len:]
        else:
            self.head, self.tail = data, b""
        self.size = size if size is not None else len(data)
        self.is_complete = self.size <= len(data)
        if self.is_complete:  # a complete file split into head and tail: join it again
            self.head, self.tail = data, b""
        self._text = {}

    @property
    def data(self) -> bytes:
        """Head and tail joined (the whole file if complete)."""
        return self.head + self.tail

    def head_text(self) -> str | None:
        """Decoded head (last, possibly cut line removed if the file is not complete), None if not text."""
        if "head" not in self._text:
            from .text import decode_text

            t = decode_text(self.head, cut_end=not self.is_complete)
            if t is not None and not self.is_complete:
                t = t.rpartition("\n")[0] if "\n" in t else t
            self._text["head"] = t
        return self._text["head"]

    def tail_text(self) -> str | None:
        """Decoded tail (first, possibly cut line removed), "" if there is no tail, None if not text."""
        if "tail" not in self._text:
            from .text import decode_text

            if not self.tail:
                t = ""
            else:
                t = decode_text(self.tail, cut_start=True)
                if t is not None:
                    t = t.partition("\n")[2]
            self._text["tail"] = t
        return self._text["tail"]

    def head_lines(self) -> list | None:
        t = self.head_text()
        return None if t is None else t.splitlines()

    def all_text(self) -> str | None:
        """Head text and tail text, joined by a line break (None if the head is not text)."""
        h, t = self.head_text(), self.tail_text()
        if h is None:
            return None
        return h + ("\n" + t if t else "")


@dataclass(eq=False)
class Extractor:
    name: str
    func: Callable
    mimes: tuple = ()
    puids: tuple = ()
    requires: tuple = ()
    fallback: bool = False

    @property
    def available(self) -> bool:
        """True if all modules in `requires` can be imported (optional dependencies, extra s-uji[extract])."""
        return all(importlib.util.find_spec(m) is not None for m in self.requires)


_REGISTRY: dict = {}  # lower-case MIME type or PUID -> [Extractor], in registration order, fallbacks last
_EXTRACTORS: list = []


def extractor(name: str, mimes=(), puids=(), requires=(), fallback=False):
    """Decorator: register ``func(sample) -> DataContentReport | None`` for the given MIME types and PUIDs.

    A fallback extractor (e.g. generic ZIP or gzip) is tried after all others of the same key, whatever the order in
    which the modules are imported."""

    def deco(func):
        ex = Extractor(name, func, tuple(mimes), tuple(puids), tuple(requires), fallback)
        _EXTRACTORS.append(ex)
        for key in (*mimes, *puids):
            chain = _REGISTRY.setdefault(key.lower(), [])
            pos = len(chain) if fallback else next((i for i, e in enumerate(chain) if e.fallback), len(chain))
            chain.insert(pos, ex)
        return func

    return deco


def registered_extractors() -> list:
    """All registered extractors (also those whose optional dependencies are missing)."""
    return list(_EXTRACTORS)


def format_keys(record: dict) -> list:
    """MIME types and PUIDs of an identification record, best match first, without duplicates."""
    keys = []

    def add(v):
        if v:
            v = str(v).split(";")[0].strip().lower()
            if v and v not in keys:
                keys.append(v)

    details = record.get("details") or []
    if details:  # the preferred (registered) MIME type of the best match first
        for ident in record.get("identifiers") or []:
            if ident.get("scheme") == "MIME":
                add(ident.get("value"))
    for d in details:
        add(d.get("puid"))
        add(d.get("mime"))
    return keys


def clean_metadata(meta: dict) -> dict:
    """Known keys only, in METADATA_KEYS order; strings stripped, empty values dropped, lists without duplicates."""
    out = {}
    for key in METADATA_KEYS:
        value = meta.get(key)
        if key in LIST_METADATA_KEYS:
            items = value if isinstance(value, (list, tuple)) else [value]
            clean = []
            for item in items:
                item = normalise_space(str(item)) if item is not None else ""
                if item and item not in clean:
                    clean.append(item)
            if clean:
                out[key] = clean
        elif value is not None and normalise_space(str(value)):
            out[key] = normalise_space(str(value))
    return out


def iso_date(year, month=None, day=None, hour=None, minute=None, second=None) -> str | None:
    """ISO 8601 from numbers or digit strings ('2020', '1', '1' -> '2020-01-01'); None if not a valid date.
    Two-digit years: 80-99 -> 19xx, else 20xx (RINEX, SINEX convention)."""
    try:
        y = int(year)
        if y < 100:
            y += 1900 if y >= 80 else 2000
        parts = [f"{y:04d}"]
        if month is not None:
            m = int(month)
            if not 1 <= m <= 12:
                return None
            parts.append(f"{m:02d}")
            if day is not None:
                d = int(day)
                if not 1 <= d <= 31:
                    return None
                parts.append(f"{d:02d}")
        out = "-".join(parts)
        if hour is not None and day is not None:
            out += f"T{int(hour):02d}:{int(minute or 0):02d}:{int(float(second or 0)):02d}"
        return out
    except (TypeError, ValueError):
        return None


_DATE_COMPACT = re.compile(r"(\d{4})(\d{2})(\d{2})\s+(\d{2}):?(\d{2}):?(\d{2})")  # 20200101 000000 / 00:00:00
_DATE_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?")
_DATE_MON = re.compile(r"(\d{1,2})[- ]([A-Za-z]{3})[- ](\d{2,4})")  # 01-JAN-20, 13-DEC-1986
_MONTHS = {
    m: i for i, m in enumerate(("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), 1)
}


def parse_date(text: str) -> str | None:
    """ISO 8601 for the date notations of the supported headers; the stripped text if none fits (None if empty)."""
    text = (text or "").strip()
    for rx in (_DATE_ISO, _DATE_COMPACT):
        m = rx.search(text)
        if m:
            parsed = iso_date(*(g for g in m.groups() if g is not None))
            if parsed:
                return parsed
    m = _DATE_MON.search(text)
    if m and m.group(2).upper() in _MONTHS:
        return iso_date(m.group(3), _MONTHS[m.group(2).upper()], m.group(1)) or text
    return text or None


def normalise_space(text: str) -> str:
    return _WS.sub(" ", text or "").strip()


def variables_text(variables) -> str:
    parts = []
    for v in variables:
        parts.extend(p for p in (v.name, v.long_name, v.standard_name, v.unit) if p)
    return " ".join(parts)


def _finish(report: DataContentReport, ex_name: str, sample: FileSample) -> DataContentReport:
    report.method = report.method or ex_name
    if report.complete is None:
        report.complete = sample.is_complete
    seen, unique = set(), []
    for v in report.variables:
        v.name = normalise_space(v.name)
        if v.name and v.name not in seen:
            seen.add(v.name)
            unique.append(v)
    if len(unique) > MAX_VARIABLES:
        report.warnings.append(f"{len(unique)} variables, only the first {MAX_VARIABLES} are kept")
        unique = unique[:MAX_VARIABLES]
    report.variables = unique
    unknown = sorted(set(report.metadata) - set(METADATA_KEYS))
    if unknown:
        report.warnings.append(f"unknown metadata keys dropped: {', '.join(unknown)}")
    report.metadata = clean_metadata(report.metadata)
    report.metadata_raw = {str(k).strip(): str(v).strip() for k, v in report.metadata_raw.items() if str(v).strip()}
    report.text = normalise_space(report.text) if report.text else variables_text(unique)
    if len(report.text) > MAX_TEXT_CHARS:
        report.warnings.append(f"text cut to {MAX_TEXT_CHARS} characters")
        report.text = report.text[:MAX_TEXT_CHARS]
    return report


def _run(ex: Extractor, sample: FileSample, warnings: list) -> DataContentReport | None:
    try:
        return ex.func(sample)
    except Exception as e:  # noqa: BLE001 - a broken or unexpected file must not stop the assessment
        warnings.append(f"{ex.name}: {type(e).__name__}: {e}")
        return None


def extract_content(
    record: dict, data: bytes, size=None, head_len=None, filename=None, matcher=None
) -> DataContentReport | None:
    """Variables and text of a data file whose format s-uji identified.

    record: identification record of FileMatcher.identify() for the same bytes.
    data, size, head_len: as for FileMatcher.identify() (head + tail of a large file, or the whole file).
    matcher: the FileMatcher that made the record; used to identify the members of archives (default: one
    FileMatcher.cached() per process).
    Returns None if no extractor applies and the file is not text (the behaviour without extraction).
    """
    if size is None:
        size = record.get("filesize")
    sample = FileSample(
        data, size=size, head_len=head_len, filename=filename or record.get("filename"), matcher=matcher
    )
    warnings, tried = [], set()
    for key in format_keys(record):
        for ex in _REGISTRY.get(key, ()):
            if ex.name in tried:
                continue
            tried.add(ex.name)
            if not ex.available:
                warnings.append(f"{ex.name}: needs {', '.join(ex.requires)} (pip install s-uji-fair[extract])")
                continue
            report = _run(ex, sample, warnings)
            if report is not None:
                report.warnings[:0] = warnings
                return _finish(report, ex.name, sample)
    from .text import plain_text

    report = plain_text(sample, sniff_table=False)
    if report is None:
        return None
    report.warnings[:0] = warnings
    return _finish(report, "text", sample)


# --- Identification and extraction in one step ---------------------------------------------------------------------
# bytes read by identify_and_extract_file(): F-UJI's default content size and a tail as large as for containers
EXTRACT_HEAD = 5_000_000
EXTRACT_TAIL = 256 * 1024

_default = {}
_default_lock = threading.Lock()


def default_matcher():
    """The FileMatcher used when none is given: FileMatcher.cached(), loaded once per process."""
    with _default_lock:
        if "fm" not in _default:
            from ..identify import FileMatcher

            _default["fm"] = FileMatcher.cached()
        return _default["fm"]


def matcher_of(sample: FileSample):
    """The matcher of a sample (the one that identified the file), else default_matcher()."""
    return sample.matcher if sample.matcher is not None else default_matcher()


def identify_and_extract(data: bytes, filename=None, matcher=None, size=None, head_len=None) -> dict:
    """Identification record of `data` (FileMatcher.identify) plus "content": the report as a dict (as_dict()), or
    None. size/head_len: as for FileMatcher.identify() (head + tail of a large file)."""
    fm = matcher if matcher is not None else default_matcher()
    kw = {k: v for k, v in (("size", size), ("head_len", head_len)) if v is not None}
    record = fm.identify(data, filename, **kw)
    report = extract_content(record, data, size=size, head_len=head_len, filename=filename, matcher=fm)
    record["content"] = report.as_dict() if report is not None else None
    return record


def identify_and_extract_file(path, matcher=None, head: int = EXTRACT_HEAD, tail: int = EXTRACT_TAIL) -> dict:
    """Identification record of a file (FileMatcher.identify_file) plus "content", extracted from its first `head`
    and last `tail` bytes."""
    fm = matcher if matcher is not None else default_matcher()
    record = fm.identify_file(path)
    data, size = fm.read_file_sized(path, head, tail)
    head_len = head if size > len(data) else None
    report = extract_content(record, data, size=size, head_len=head_len, filename=str(path), matcher=fm)
    record["content"] = report.as_dict() if report is not None else None
    return record
