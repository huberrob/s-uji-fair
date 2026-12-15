"""Stage 5 (standard library part): spreadsheets stored as XML in a ZIP or gzip file.

OpenDocument (ODS, flat FODS, template OTS), OpenOffice.org 1.x Calc (SXC) and Gnumeric: the header row of every
sheet (its first non-empty row, if it is mostly text) and the document metadata (meta.xml, office:meta, gnm:Summary).
XML is read incrementally and stops after the header rows; decompressed bytes are limited.
"""

from __future__ import annotations

import io
import re
import zipfile
import zlib
from xml.etree import ElementTree

from .base import DataContentReport, extractor, parse_date
from .text import is_number, variables_from_labels

MAX_XML_BYTES = 64 * 1024 * 1024  # decompressed XML read at most
CHUNK = 64 * 1024
MAX_SHEETS = 100
MAX_REPEAT = 1000  # repeated empty columns (number-columns-repeated) beyond this are not expanded


def local(tag: str) -> str:
    """'{namespace}name' -> 'name' (ODF 1.x and OpenOffice.org 1.x use different namespaces for the same names)."""
    return tag.rsplit("}", 1)[-1]


def attr(elem, name: str, default=None):
    for key, value in elem.attrib.items():
        if local(key) == name:
            return value
    return default


def text_of(elem) -> str:
    """Text of an element and its children; ODF <text:s/> is a blank, <text:tab/> a tab, <text:line-break/> a break."""
    parts = []

    def walk(e):
        name = local(e.tag)
        if name == "s":
            parts.append(" " * int(attr(e, "c", "1") or 1))
        elif name == "tab":
            parts.append("\t")
        elif name == "line-break":
            parts.append("\n")
        elif e.text:
            parts.append(e.text)
        for child in e:
            walk(child)
            if child.tail:
                parts.append(child.tail)

    walk(elem)
    return "".join(parts)


class _Truncated(Exception):
    """The XML stream ended before the wanted part (cut file, or the size limit)."""


def iter_xml(chunks, limit: int = MAX_XML_BYTES):
    """(event, element) of the XML in the byte chunks ('start' and 'end'); raises _Truncated if the stream ends early
    or more than `limit` bytes would be read. ElementTree does not resolve external entities; expat limits entity
    expansion."""
    parser = ElementTree.XMLPullParser(events=("start", "end"))
    total = 0
    chunks = iter(chunks)
    while True:
        try:  # a cut ZIP member or gzip stream raises one of these while it is read
            chunk = next(chunks, None)
        except (zipfile.BadZipFile, OSError, EOFError, zlib.error) as e:
            raise _Truncated from e
        if chunk is None:
            break
        total += len(chunk)
        if total > limit:
            raise _Truncated
        try:
            parser.feed(chunk)
        except (LookupError, ValueError) as e:  # unknown encoding in the XML declaration
            raise _Truncated from e
        yield from _events(parser)
    try:
        parser.close()
    except (ElementTree.ParseError, LookupError, ValueError) as e:
        raise _Truncated from e
    yield from _events(parser)


def _events(parser):
    """Events parsed so far; a syntax error (raised by read_events, not by feed) ends the stream as _Truncated after
    the events before it."""
    events = []
    try:
        for event in parser.read_events():
            events.append(event)  # noqa: PERF402 (keep the events before a ParseError)
    except ElementTree.ParseError as e:
        yield from events
        raise _Truncated from e
    yield from events


def file_chunks(fh):
    while True:
        chunk = fh.read(CHUNK)
        if not chunk:
            return
        yield chunk


def gzip_chunks(data: bytes):
    """Chunks of a gzip stream; a cut stream ends without error (the caller notices the missing end)."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    for i in range(0, len(data), CHUNK):
        try:
            out = d.decompress(data[i : i + CHUNK])
        except zlib.error:
            return
        if out:
            yield out
        if d.eof:
            return


def open_zip(sample):
    """ZipFile over the whole file or, for a large file, over head and tail (central directory at the end)."""
    if sample.is_complete:
        return zipfile.ZipFile(io.BytesIO(sample.data))
    from ..identify.container import SparseFile

    return zipfile.ZipFile(SparseFile(sample.head, sample.tail, sample.size))


def zip_member_chunks(zf, name: str):
    with zf.open(name) as fh:
        yield from file_chunks(fh)


# --- Header rows of OpenDocument / OpenOffice.org tables -----------------------------------------------------------
def odf_header_rows(events) -> tuple:
    """([(sheet name, [(cell text, value type)])], complete): first non-empty row of every table:table. A cut XML
    stream gives the header rows read so far and complete=False."""
    sheets = []
    try:
        return _odf_header_rows(events, sheets)
    except _Truncated:
        return sheets, False


def _odf_header_rows(events, sheets) -> tuple:
    current, row, done = None, None, set()
    for event, elem in events:
        name = local(elem.tag)
        if event == "start":
            if name == "table" and attr(elem, "name") is not None:
                current = attr(elem, "name")
                if len(sheets) >= MAX_SHEETS:
                    return sheets, False
            elif name == "table-row" and current is not None and current not in done:
                row = []
            continue
        # end events; rows after the header row are only skipped (and cleared to keep the memory small)
        if name == "table-cell":
            if row is not None:
                repeat = int(attr(elem, "number-columns-repeated", "1") or 1)
                value = text_of(elem).strip()
                kind = attr(elem, "value-type", "string" if value else None)
                row.extend([(value, kind)] * min(repeat, MAX_REPEAT if value else 1))
            elem.clear()
        elif name == "covered-table-cell" and row is not None:
            row.append(("", None))
        elif name == "table-row":
            if row is not None and any(v for v, _ in row):
                sheets.append((current, row))
                done.add(current)
            row = None
            elem.clear()
        elif name == "table":
            current = None
            elem.clear()
        elif name in ("spreadsheet", "body"):
            return sheets, True
    return sheets, True


def header_variables(sheets) -> list:
    """Variables of the header rows: rows whose filled cells are mostly text (not numbers)."""
    variables = []
    for _sheet, row in sheets:
        while row and not row[-1][0]:
            row = row[:-1]
        filled = [(v, k) for v, k in row if v]
        texts = [v for v, k in filled if k in (None, "string") and not is_number(v)]
        if filled and len(texts) * 2 >= len(filled):
            variables.extend(variables_from_labels(texts))
    return variables


# --- Document metadata ------------------------------------------------------------------------------------------
_ODF_META = {
    "title": "title",
    "description": "summary",
    "initial-creator": "creator",
    "creator": "contributor",  # dc:creator is the last person who saved the document
    "creation-date": "created_date",
    "date": "modified_date",
    "generator": "software",
    "keyword": "keywords",
}


def odf_meta(elem) -> tuple:
    """(metadata, raw) of an office:meta element (ODF 1.x and OpenOffice.org 1.x)."""
    meta, raw = {"keywords": []}, {}
    for child in elem:
        name = local(child.tag)
        if name == "user-defined":
            key, value = attr(child, "name"), text_of(child).strip()
            if key and value:
                raw["user-defined " + key] = value
            continue
        if name == "keywords":  # OpenOffice.org 1.x: <meta:keywords><meta:keyword/>...
            words = [text_of(k).strip() for k in child]
            meta["keywords"].extend(words)
            raw["keywords"] = "\n".join(w for w in words if w)
            continue
        value = text_of(child).strip()
        if not value:
            continue
        raw[name] = (raw[name] + "\n" + value) if name in raw else value
        target = _ODF_META.get(name)
        if target in ("creator", "contributor", "keywords"):
            meta.setdefault(target, []).append(value)
        elif target in ("created_date", "modified_date"):
            meta[target] = parse_date(value)
        elif target:
            meta[target] = value
    return meta, raw


def read_meta_xml(chunks) -> tuple:
    for event, elem in iter_xml(chunks):
        if event == "end" and local(elem.tag) == "meta":
            return odf_meta(elem)
    return {}, {}


def _report(variables, complete, meta=None, raw=None, warnings=()):
    return DataContentReport(
        variables=list(variables),
        complete=complete,
        metadata=dict(meta or {}),
        metadata_raw=dict(raw or {}),
        warnings=list(warnings),
    )


# --- Extractors -------------------------------------------------------------------------------------------------
@extractor(
    "opendocument-spreadsheet",
    mimes=(
        "application/vnd.oasis.opendocument.spreadsheet",
        "application/vnd.oasis.opendocument.spreadsheet-template",
        "application/vnd.sun.xml.calc",
        "application/vnd.sun.xml.calc.template",
    ),
    puids=("fmt/137", "fmt/294", "fmt/295", "fmt/1755", "fmt/2045"),
)
def opendocument_spreadsheet(sample):
    """ODS / OTS (ZIP) and SXC / STC (OpenOffice.org 1.x; DROID names them fmt/137): header rows from content.xml,
    metadata from meta.xml."""
    if sample.head[:2] != b"PK":
        return flat_opendocument(sample)
    try:
        zf = open_zip(sample)
    except (zipfile.BadZipFile, OSError, ValueError):
        return None
    names = set(zf.namelist())
    if "content.xml" not in names:
        return None
    warnings, complete = [], True
    meta, raw = {}, {}
    if "meta.xml" in names:
        try:
            meta, raw = read_meta_xml(zip_member_chunks(zf, "meta.xml"))
        except (_Truncated, zipfile.BadZipFile, OSError):
            warnings.append("meta.xml could not be read (outside the bytes available)")
    try:
        sheets, complete = odf_header_rows(iter_xml(zip_member_chunks(zf, "content.xml")))
    except (zipfile.BadZipFile, OSError):
        sheets, complete = [], False
    if not complete:
        warnings.append("content.xml could not be read to the end (outside the bytes available or too large)")
    return _report(header_variables(sheets), complete, meta, raw, warnings)


@extractor(
    "flat-opendocument-spreadsheet",
    mimes=(
        "application/vnd.oasis.opendocument.flat.spreadsheet",
        "application/vnd.oasis.opendocument.tika.flat.document",
    ),
)
def flat_opendocument(sample):
    """Flat ODF spreadsheet (FODS): one XML file with office:meta and office:body. Tika names every flat ODF file
    application/vnd.oasis.opendocument.tika.flat.document; the office:mimetype of the root tells a spreadsheet."""
    if sample.head[:2] == b"PK":
        return None
    meta, raw, sheets, complete = {}, {}, [], True
    try:
        stream = iter_xml([sample.head])
        for event, elem in stream:
            if event == "start" and local(elem.tag) == "document":
                if "spreadsheet" not in (attr(elem, "mimetype") or ""):
                    return None
            elif event == "end" and local(elem.tag) == "meta":
                meta, raw = odf_meta(elem)
            elif event == "start" and local(elem.tag) == "body":
                sheets, complete = odf_header_rows(stream)
                break
    except _Truncated:
        complete = False
    if not sheets and not meta:
        return None
    return _report(header_variables(sheets), complete, meta, raw)


def _gnumeric_sheets(events) -> tuple:
    """Header rows (lowest row with cells) of every gnm:Sheet, metadata of office:meta or gnm:Summary."""
    sheets, meta, raw, sheet, cells = [], {}, {}, None, None
    for event, elem in events:
        name = local(elem.tag)
        if event == "start":
            if name == "Sheet":
                sheet, cells = None, {}
            continue
        if name == "meta" and not meta:
            meta, raw = odf_meta(elem)
        elif name == "Summary":  # older Gnumeric files: gnm:Item with gnm:name and gnm:val-string
            for item in elem:
                key = next((text_of(c).strip() for c in item if local(c.tag) == "name"), "")
                value = next((text_of(c).strip() for c in item if local(c.tag).startswith("val")), "")
                if key and value:
                    raw[key] = value
            meta.update(
                {
                    "title": raw.get("title"),
                    "creator": [raw.get("author")],
                    "summary": raw.get("comments"),
                    "keywords": [k.strip() for k in (raw.get("keywords") or "").split(",")],
                }
            )
        elif name == "Name" and cells is not None and sheet is None:
            sheet = text_of(elem).strip()
        elif name == "Cell" and cells is not None:
            row, col = int(attr(elem, "Row", "-1")), int(attr(elem, "Col", "-1"))
            value = (elem.text or "").strip()
            if row >= 0 and col >= 0 and value:
                kind = "string" if attr(elem, "ValueType") == "60" else "float"
                cells.setdefault(row, {})[col] = (value, kind)
            elem.clear()
        elif name == "Sheet" and cells is not None:
            if cells:
                first = min(cells)
                sheets.append((sheet, [cells[first][c] for c in sorted(cells[first])]))
            cells = None
            elem.clear()
            if len(sheets) >= MAX_SHEETS:
                return sheets, meta, raw, False
    return sheets, meta, raw, True


_GNUMERIC_ROOT = re.compile(rb"^\s*(<\?xml[^>]*\?>\s*)?<(gnm|gmr):Workbook\b")


@extractor("gnumeric", mimes=("application/x-gnumeric", "application/gzip"), puids=("fmt/1219", "x-fmt/266"))
def gnumeric(sample):
    """Gnumeric (usually gzip-compressed XML, which is identified as gzip only): header rows of the sheets,
    metadata."""
    data = sample.head
    if data[:2] == b"\x1f\x8b":
        start = next(gzip_chunks(data[:CHUNK]), b"")
        if not _GNUMERIC_ROOT.match(start[:4096]):
            return None
        chunks = gzip_chunks(data)
    elif _GNUMERIC_ROOT.match(data[:4096]):
        chunks = iter([data])
    else:
        return None
    try:
        sheets, meta, raw, complete = _gnumeric_sheets(iter_xml(chunks))
    except _Truncated:
        return _report([], False, warnings=["Gnumeric XML ends before the sheets (file cut or too large)"])
    if not sheets and not meta:
        return None
    return _report(header_variables(sheets), complete, meta, raw)
