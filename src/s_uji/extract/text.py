"""Stage 0 and generic stage 1: text detection by content, plain text, delimited tables with a header row."""

from __future__ import annotations

import codecs
import csv
import re
from collections import Counter

from .base import DataContentReport, DataVariable, FileSample, extractor

SNIFF_BYTES = 65536  # bytes checked for binary content
MAX_CONTROL_RATIO = 0.01  # more C0 control characters than this (besides tab, CR, LF, FF, SUB): not text
SNIFF_LINES = 200  # lines looked at to find a table header
DELIMITERS = ("\t", ";", ",", "|")

_CONTROL = re.compile(rb"[\x00-\x08\x0b\x0e-\x19\x1b-\x1f]")
_NUMBER = re.compile(r"^[-+]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eEdD][-+]?\d+)?$")
_MISSING = {"", "nan", "na", "n/a", "null", "none", "-", "--", "?"}
_BRACKET_UNIT = re.compile(r"^(.*?\S)\s*\[([^\[\]]*)\]$")
_PAREN_UNIT = re.compile(r"^(.*?\S)\s*\(([^()]*)\)$")


def decode_text(data: bytes, cut_start: bool = False, cut_end: bool = False) -> str | None:
    """Text of `data` if it is text (judged by content, not by MIME type), else None.

    UTF-8 (with or without BOM) and UTF-16 with BOM; anything else without NUL bytes and with few control characters is
    read as Windows-1252. cut_start / cut_end: the bytes are a slice of a larger file, so a multi-byte character may be
    cut at that end.
    """
    if not data:
        return ""
    for bom, enc in (
        (codecs.BOM_UTF8, "utf-8"),
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
    ):
        if data.startswith(bom):
            body = data[len(bom) :]
            if enc.startswith("utf-16"):
                body = body[: len(body) // 2 * 2]
                return body.decode(enc, errors="replace").replace("\r\n", "\n")
            data = body
            break
    probe = data[:SNIFF_BYTES]
    if b"\x00" in probe or len(_CONTROL.findall(probe)) > MAX_CONTROL_RATIO * len(probe):
        return None
    text = _decode_utf8(data, cut_start, cut_end)
    if text is None:
        text = data.decode("cp1252", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _decode_utf8(data: bytes, cut_start: bool, cut_end: bool) -> str | None:
    start = 0
    if cut_start:  # skip continuation bytes of a character cut at the start
        while start < min(3, len(data)) and 0x80 <= data[start] <= 0xBF:
            start += 1
    for end_cut in range(4 if cut_end else 1):
        try:
            return data[start : len(data) - end_cut].decode("utf-8")
        except UnicodeDecodeError:
            continue
    return None


def is_number(cell: str) -> bool:
    return bool(_NUMBER.match(cell.strip()))


def split_unit(label: str, parentheses: bool = False) -> DataVariable:
    """'Temp [°C]' -> DataVariable('Temp', unit='°C'); with parentheses=True also 'Temp (K)'."""
    label = label.strip()
    m = _BRACKET_UNIT.match(label) or (_PAREN_UNIT.match(label) if parentheses else None)
    if m and m.group(2).strip():
        return DataVariable(m.group(1).strip(), unit=m.group(2).strip())
    return DataVariable(label)


def variables_from_labels(labels, parentheses: bool = False, units: bool = True) -> list:
    out = []
    for label in labels:
        label = (label or "").strip()
        if label:
            out.append(split_unit(label, parentheses) if units else DataVariable(label))
    return out


def text_report(
    sample: FileSample, variables=(), method: str = "", complete=None, metadata=None, metadata_raw=None
) -> DataContentReport | None:
    """Report with the text of the sample (head and tail), the given variables and metadata."""
    text = sample.all_text()
    if text is None:
        return None
    return DataContentReport(
        variables=list(variables),
        text=text,
        method=method,
        complete=complete,
        metadata=dict(metadata or {}),
        metadata_raw=dict(metadata_raw or {}),
    )


# --- PANGAEA text export: "/* DATA DESCRIPTION:" block with "Key:<TAB>value" lines --------------------------------
_CITATION = re.compile(r"^(?P<authors>.+?) \((?P<year>\d{4})[^)]*\): (?P<rest>.+)$")
_IDENTIFIER = re.compile(r"(?:,\s*|\s+)((?:https?://(?:dx\.)?doi\.org/|doi:)\S+|https?://\S+)\s*$")


def parse_citation(citation: str) -> dict:
    """'Smith, John; Doe, Jane (2020): Title. PANGAEA, https://doi.org/...' -> creator, publication_date, title,
    publisher, object_identifier (what can be found)."""
    meta = {}
    m = _CITATION.match(citation.strip())
    if not m:
        return meta
    meta["creator"] = [a.strip() for a in m.group("authors").split(";") if a.strip()]
    meta["publication_date"] = m.group("year")
    rest = m.group("rest").strip()
    ident = _IDENTIFIER.search(rest)
    if ident:
        meta["object_identifier"] = ident.group(1)
        rest = rest[: ident.start()].strip()
    title, sep, publisher = rest.rpartition(". ")
    if sep and publisher and len(publisher) <= 100:
        meta["title"], meta["publisher"] = title.strip(), publisher.strip().rstrip(".")
    else:
        meta["title"] = rest.rstrip(".")
    return meta


_PANGAEA_KEYS = {
    "Abstract": "summary",
    "Keyword(s)": "keywords",
    "License": "license",
    "Project(s)": "project",
}


def pangaea_metadata(lines: list) -> tuple:
    """(metadata, metadata_raw) of a leading PANGAEA '/* DATA DESCRIPTION:' block; ({}, {}) if there is none."""
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i >= len(lines) or not lines[i].lstrip().startswith("/* DATA DESCRIPTION:"):
        return {}, {}
    raw, key = {}, None
    for ln in lines[i + 1 :]:
        if ln.strip().startswith("*/"):
            break
        if ln.startswith("\t") and key:
            raw[key] += "\n" + ln.strip()
        elif ":\t" in ln:
            key, _, value = ln.partition(":\t")
            key = key.strip()
            raw[key] = (raw[key] + "\n" if key in raw else "") + value.strip()
    meta = parse_citation(raw.get("Citation", ""))
    for k, target in _PANGAEA_KEYS.items():
        if k in raw:
            if target == "keywords":
                meta[target] = [w.strip() for w in re.split(r"[;\n]", raw[k]) if w.strip()]
            else:
                meta[target] = raw[k].replace("\n", " ")
    coverage = raw.get("Coverage", "")
    start = re.search(r"DATE/TIME START:\s*(\S+)", coverage)
    end = re.search(r"DATE/TIME END:\s*(\S+)", coverage)
    if start:
        meta["coverage_temporal"] = start.group(1) + ("/" + end.group(1) if end else "")
    spatial = [p.strip() for p in coverage.replace("\n", " * ").split(" * ") if p.strip().startswith(("LAT", "LON"))]
    if spatial:
        meta["coverage_spatial"] = [" * ".join(spatial)]
    return meta, raw


def _skip_block_comment(lines: list) -> list:
    """Drop a leading /* ... */ block (PANGAEA text export) and leading empty lines."""
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines) and lines[i].lstrip().startswith("/*"):
        for j in range(i, len(lines)):
            if "*/" in lines[j]:
                return lines[j + 1 :]
        return []
    return lines[i:]


def _split(line: str, delimiter: str) -> list:
    try:
        return next(csv.reader([line], delimiter=delimiter, quotechar='"', skipinitialspace=delimiter != "\t"))
    except (csv.Error, StopIteration):
        return line.split(delimiter)


def find_table_header(lines: list, min_rows: int = 1, comment_prefixes=("#", "//", "%", "!")):
    """Header cells of a delimited table in `lines`, or None.

    The delimiter is the one most lines share with the same count (the table width); the header is the first line of
    that width. Lines before it with another width (titles, comments) are skipped. The header needs at least two
    non-empty cells, at most half of them numbers, and `min_rows` following rows of the same width.
    A comment prefix at the start of the header line ('#CHROM', '#Uploaded_variation') is removed.
    """
    lines = [ln for ln in _skip_block_comment(lines)[: SNIFF_LINES * 2] if ln.strip()][:SNIFF_LINES]
    best = None
    for delim in DELIMITERS:
        widths = [len(_split(ln, delim)) if delim in ln else 1 for ln in lines]
        counts = Counter(w for w in widths if w >= 2)
        if not counts:
            continue
        width, n = counts.most_common(1)[0]
        if best is None or n > best[2]:
            best = (delim, width, n, widths)
    if best is None:
        return None
    delim, width, n, widths = best
    start = widths.index(width)
    rest = widths[start + 1 :]
    if len(rest) < min_rows or (rest and sum(w == width for w in rest) < 0.8 * len(rest)):
        return None
    line = lines[start]
    for p in comment_prefixes:
        if line.startswith(p):
            line = line[len(p) :]
            break
    cells = [c.strip() for c in _split(line, delim)]
    filled = [c for c in cells if c]
    if len(filled) < 2 or sum(is_number(c) for c in filled) * 2 > len(filled):
        return None
    if max(len(c) for c in filled) > 200:  # sentences, not a header
        return None
    return cells


def find_whitespace_header(lines: list, min_rows: int = 2):
    """Header of a table separated by blanks: a line of words followed by rows of numbers of the same length."""
    lines = [
        ln for ln in _skip_block_comment(lines) if ln.strip() and not ln.lstrip().startswith(("#", "%", "!", "//"))
    ]
    for i, ln in enumerate(lines[:20]):
        cells = ln.split()
        if len(cells) < 2 or any(is_number(c) for c in cells):
            continue
        rows = [r.split() for r in lines[i + 1 : i + 1 + max(min_rows, 5)]]
        if len(rows) < min_rows:
            return None
        if all(len(r) == len(cells) and all(is_number(c) or c.lower() in _MISSING for c in r) for r in rows):
            return cells
        return None
    return None


def table_variables(sample: FileSample, min_rows: int, whitespace: bool = False):
    lines = sample.head_lines()
    if lines is None:
        return None
    cells = find_table_header(lines, min_rows=min_rows)
    if cells is None and whitespace:
        cells = find_whitespace_header(lines, min_rows=max(min_rows, 2))
    return None if cells is None else variables_from_labels(cells)


def plain_text(sample: FileSample, sniff_table: bool = True) -> DataContentReport | None:
    """Stage 0: any text; with sniff_table, a header row of a delimited or blank-separated table gives variables."""
    if sample.head_text() is None:
        return None
    variables = []
    if sniff_table:
        variables = table_variables(sample, min_rows=2, whitespace=True) or []
    meta, raw = pangaea_metadata(sample.head_lines()[:2000])
    return text_report(sample, variables, method="text-table" if variables else "text", metadata=meta, metadata_raw=raw)


@extractor(
    "text", mimes=("text/plain",), puids=("x-fmt/111", "x-fmt/16", "x-fmt/21", "x-fmt/22", "x-fmt/282", "x-fmt/283")
)
def _plain(sample):
    return plain_text(sample, sniff_table=True)


@extractor(
    "delimited-table",
    mimes=(
        "text/csv",
        "text/tab-separated-values",
        "text/comma-separated-values",
        "text/x-comma-separated-values",
        "text/tsv",
        "text/x-sdrf-proteomics",
        "text/x-ensembl-vep",
        "text/x-airr-rearrangement",
    ),
    puids=("x-fmt/18", "x-fmt/13"),
)
def delimited_table(sample):
    """CSV, TSV and tab-separated formats with one header row (SDRF, VEP, AIRR)."""
    variables = table_variables(sample, min_rows=0)
    meta, raw = pangaea_metadata((sample.head_lines() or [])[:2000])
    return text_report(sample, variables or [], metadata=meta, metadata_raw=raw)
