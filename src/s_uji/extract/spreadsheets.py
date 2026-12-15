"""Stage 5 (standard library part): Microsoft Excel and other spreadsheets.

Office Open XML workbooks (xlsx, xlsm, xltx, xltm, xlam, Strict), Excel 97-2003 and 5.0/95 (BIFF8 / BIFF5 in an OLE2
compound file), Excel 2003 XML (SpreadsheetML) and GraphPad Prism XML (pzfx). Variables are the header rows of the
sheets (first non-empty row, if mostly text), metadata come from docProps, the OLE2 property sets or the document
properties. Only the first rows of each sheet are read.
"""

from __future__ import annotations

import posixpath
import re
import struct
import zipfile

from .base import DataContentReport, DataVariable, extractor, parse_date
from .office import _Truncated, attr, header_variables, iter_xml, local, open_zip, text_of, zip_member_chunks
from .ole2 import CompoundFile, Missing, codepage_name, ole_metadata

MAX_SHEETS = 100
MAX_HEADER_CELLS = 5000
ROW_LOOKAHEAD = 64  # rows after the first row with cells that are read (BIFF stores cells in blocks of 32 rows)
_ZIP_ERRORS = (zipfile.BadZipFile, OSError, ValueError, EOFError, KeyError, _Truncated)


def _report(variables, complete, meta=None, raw=None, warnings=()):
    return DataContentReport(
        variables=list(variables),
        complete=complete,
        metadata=dict(meta or {}),
        metadata_raw=dict(raw or {}),
        warnings=list(warnings),
    )


def _col_index(ref: str) -> int:
    """'AB12' -> 27 (zero-based column of an A1 reference); -1 without letters."""
    n = 0
    for ch in ref:
        if "A" <= ch <= "Z":
            n = n * 26 + ord(ch) - 64
        elif "a" <= ch <= "z":
            n = n * 26 + ord(ch) - 96
        else:
            break
    return n - 1


# --- Office Open XML ----------------------------------------------------------------------------------------------
def _rels(zf, path: str) -> dict:
    """Relationship id -> target path (resolved relative to the part `path`)."""
    rels_path = posixpath.join(posixpath.dirname(path), "_rels", posixpath.basename(path) + ".rels")
    out = {}
    try:
        for event, elem in iter_xml(zip_member_chunks(zf, rels_path)):
            if event == "end" and local(elem.tag) == "Relationship":
                target = attr(elem, "Target") or ""
                if attr(elem, "TargetMode") == "External":
                    continue
                if target.startswith("/"):
                    target = target[1:]
                else:
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
                out[attr(elem, "Id")] = (target, attr(elem, "Type") or "")
    except _ZIP_ERRORS:
        pass
    return out


def _ooxml_first_row(zf, path: str) -> tuple:
    """([(column, value, kind)], complete) of the first row with a value; kind 's' = shared string index."""
    cells, row_seen, complete = [], False, True
    cell = None
    try:
        for event, elem in iter_xml(zip_member_chunks(zf, path)):
            name = local(elem.tag)
            if event == "start":
                if name == "c":
                    cell = [_col_index(attr(elem, "r") or ""), None, attr(elem, "t") or "n"]
                continue
            if name == "v" and cell is not None:
                cell[1] = (elem.text or "").strip()
            elif name == "is" and cell is not None:  # inline string: t elements, without phonetic runs
                cell[1] = "".join(text_of(t) for t in elem.iter() if local(t.tag) == "t").strip()
            elif name == "c" and cell is not None:
                if cell[1] and len(cells) < MAX_HEADER_CELLS:
                    cells.append(tuple(cell))
                cell = None
                elem.clear()
            elif name == "row":
                elem.clear()
                if cells:
                    row_seen = True
                    break
            elif name == "sheetData":
                break
    except _ZIP_ERRORS:
        complete = False
    return cells, complete or row_seen


def _shared_strings(zf, path: str, wanted: set) -> dict:
    """Shared strings with the wanted indices (the file is read up to the highest one)."""
    out, index, last = {}, 0, max(wanted, default=-1)
    if last < 0:
        return out
    try:
        for event, elem in iter_xml(zip_member_chunks(zf, path)):
            if event != "end" or local(elem.tag) != "si":
                continue
            if index in wanted:  # text of the t elements, without those of phonetic runs (rPh)
                phonetic = {id(t) for p in elem if local(p.tag) == "rPh" for t in p.iter()}
                out[index] = "".join(text_of(t) for t in elem.iter() if local(t.tag) == "t" and id(t) not in phonetic)
            elem.clear()
            index += 1
            if index > last:
                break
    except _ZIP_ERRORS:
        pass
    return out


_OOXML_CORE = {
    "title": "title",
    "creator": "creator",
    "lastModifiedBy": "contributor",
    "created": "created_date",
    "modified": "modified_date",
    "description": "summary",
    "keywords": "keywords",
}
_OOXML_APP = {"Application": "software", "Company": "creator_affiliation", "Manager": "contact"}


def _xml_fields(zf, path: str) -> dict:
    """Text of the child elements of the root of a small XML part (docProps)."""
    out, depth = {}, 0
    try:
        for event, elem in iter_xml(zip_member_chunks(zf, path), 4 * 1024 * 1024):
            if event == "start":
                depth += 1
                continue
            depth -= 1
            if depth == 1:
                value = " ".join(text_of(elem).split())
                if value:
                    out[local(elem.tag)] = value
                elem.clear()
    except _ZIP_ERRORS:
        pass
    return out


def ooxml_metadata(zf, parts: dict) -> tuple:
    """(metadata, raw) of docProps/core.xml and docProps/app.xml (paths found via the package relationships)."""
    raw, meta = {}, {"creator": [], "contributor": [], "keywords": []}
    for kind, path in parts.items():
        fields = _xml_fields(zf, path)
        mapping = _OOXML_CORE if kind == "core" else _OOXML_APP
        for key, value in fields.items():
            raw[key] = value
            target = mapping.get(key)
            if target in ("creator", "contributor"):
                meta[target].append(value)
            elif target == "keywords":
                meta["keywords"] += [k.strip() for k in re.split(r"[;,]", value)]
            elif target in ("created_date", "modified_date"):
                meta[target] = parse_date(value) or value
            elif target:
                meta[target] = value
    if meta["contributor"] == meta["creator"]:
        meta["contributor"] = []
    return meta, raw


@extractor(
    "ooxml-spreadsheet",
    mimes=(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.template",
        "application/vnd.ms-excel.sheet.macroenabled.12",
        "application/vnd.ms-excel.template.macroenabled.12",
        "application/vnd.ms-excel.addin.macroenabled.12",
    ),
    puids=("fmt/214", "fmt/445", "fmt/598", "fmt/627", "fmt/628", "fmt/1828"),
)
def ooxml_spreadsheet(sample):
    """Excel 2007+ workbook (OOXML, also Strict): header row of each sheet, document properties."""
    if sample.head[:2] != b"PK":
        return None
    try:
        zf = open_zip(sample)
    except (zipfile.BadZipFile, OSError, ValueError):
        return None
    package = _rels(zf, "")  # _rels/.rels
    workbook = next((t for t, kind in package.values() if kind.endswith("/officeDocument")), "xl/workbook.xml")
    props = {
        ("core" if kind.endswith("/core-properties") else "app"): t
        for t, kind in package.values()
        if kind.endswith(("/core-properties", "/extended-properties"))
    }
    wb_rels = _rels(zf, workbook)
    sheets, warnings, complete = [], [], True
    try:
        for event, elem in iter_xml(zip_member_chunks(zf, workbook)):
            if event == "end" and local(elem.tag) == "sheet":
                rid = next((v for k, v in elem.attrib.items() if local(k) == "id"), None)
                target = wb_rels.get(rid, (None, ""))[0]
                if target:
                    sheets.append((attr(elem, "name"), target))
            elif event == "end" and local(elem.tag) == "sheets":
                break
    except _ZIP_ERRORS:
        return _report([], False, warnings=["workbook.xml could not be read (outside the bytes available)"])
    shared = next((t for t, kind in wb_rels.values() if kind.endswith("/sharedStrings")), None)
    rows = []
    for name, target in sheets[:MAX_SHEETS]:
        cells, ok = _ooxml_first_row(zf, target)
        if not ok:
            complete = False
            warnings.append(f"sheet {name} could not be read (outside the bytes available)")
        rows.append((name, sorted(cells)))
    wanted = {int(v) for _, cells in rows for _, v, kind in cells if kind == "s" and v.isdigit()}
    strings = _shared_strings(zf, shared, wanted) if shared and wanted else {}
    if wanted - set(strings):
        complete = False
        warnings.append("shared strings could not be read (outside the bytes available)")
    header_rows = []
    for name, cells in rows:
        row = []
        for _, value, kind in cells:
            if kind == "s":
                row.append((strings.get(int(value), "") if value.isdigit() else "", "string"))
            elif kind in ("str", "inlineStr"):
                row.append((value, "string"))
            else:
                row.append((value, "float"))
        header_rows.append((name, row))
    meta, raw = ooxml_metadata(zf, props)
    if len(sheets) > MAX_SHEETS:
        complete = False
    return _report(header_variables(header_rows), complete, meta, raw, warnings)


# --- Excel 97-2003 / 5.0 (BIFF in OLE2) -------------------------------------------------------------------------
class _Records:
    """BIFF records of a workbook stream: (type, data, offset)."""

    def __init__(self, data: bytes):
        self.data = data

    def iter_from(self, pos: int):
        data = self.data
        while pos + 4 <= len(data):
            rtype, size = struct.unpack_from("<HH", data, pos)
            yield rtype, data[pos + 4 : pos + 4 + size], pos
            pos += 4 + size


def _biff8_string(data: bytes, pos: int, len_size: int = 2) -> tuple:
    """(text, next position) of an XLUnicodeString (len_size 2) or ShortXLUnicodeString (len_size 1)."""
    n = data[pos] if len_size == 1 else struct.unpack_from("<H", data, pos)[0]
    flags = data[pos + len_size]
    pos += len_size + 1
    runs = ext = 0
    if flags & 0x08:
        runs = struct.unpack_from("<H", data, pos)[0]
        pos += 2
    if flags & 0x04:
        ext = struct.unpack_from("<I", data, pos)[0]
        pos += 4
    if flags & 0x01:
        text = data[pos : pos + 2 * n].decode("utf-16-le", "replace")
        pos += 2 * n
    else:
        text = data[pos : pos + n].decode("latin-1")
        pos += n
    return text, pos + 4 * runs + ext


class _SSTReader:
    """Shared string table spread over SST and CONTINUE records (a CONTINUE inside the characters of a string starts
    with a new flags byte)."""

    def __init__(self, segments):
        self.segments, self.seg, self.pos = segments, 0, 8

    def _byte(self) -> int:
        self._advance()
        b = self.segments[self.seg][self.pos]
        self.pos += 1
        return b

    def _advance(self) -> None:
        while self.pos >= len(self.segments[self.seg]):
            self.seg += 1
            self.pos = 0
            if self.seg >= len(self.segments):
                raise IndexError

    def _take(self, n: int) -> bytes:
        out = bytearray()
        while n:
            self._advance()
            chunk = self.segments[self.seg][self.pos : self.pos + n]
            out += chunk
            self.pos += len(chunk)
            n -= len(chunk)
        return bytes(out)

    def strings(self, count: int, wanted_max: int):
        for _ in range(min(count, wanted_max + 1)):
            n = struct.unpack("<H", self._take(2))[0]
            flags = self._byte()
            runs = struct.unpack("<H", self._take(2))[0] if flags & 0x08 else 0
            ext = struct.unpack("<I", self._take(4))[0] if flags & 0x04 else 0
            chars, high = [], flags & 0x01
            while n:
                seg = self.segments[self.seg]
                avail = len(seg) - self.pos
                take = min(n, avail // 2 if high else avail)
                if take == 0:  # characters continue in the next record, which starts with a new flags byte
                    self.seg, self.pos = self.seg + 1, 0
                    if self.seg >= len(self.segments):
                        raise IndexError
                    high = self._byte() & 0x01
                    continue
                size = take * 2 if high else take
                raw = seg[self.pos : self.pos + size]
                self.pos += size
                chars.append(raw.decode("utf-16-le", "replace") if high else raw.decode("latin-1"))
                n -= take
            self._take(4 * runs + ext)
            yield "".join(chars)


def _rk(value: int) -> float:
    if value & 0x02:
        number = float(value >> 2 if not value & 0x80000000 else (value >> 2) - (1 << 30))
    else:
        number = struct.unpack("<d", struct.pack("<Q", (value & 0xFFFFFFFC) << 32))[0]
    return number / 100 if value & 0x01 else number


def biff_header_rows(stream: bytes) -> tuple:
    """([(sheet, [(value, kind)])], complete, codepage name) of a BIFF5/BIFF8 workbook stream."""
    records = _Records(stream)
    biff8, codepage, sheets, sst_segments, in_sst = True, "cp1252", [], [], False
    sst_count = 0
    for rtype, data, _pos in records.iter_from(0):
        if rtype == 0x0809 and len(data) >= 4:
            biff8 = struct.unpack_from("<H", data, 0)[0] >= 0x0600
        elif rtype == 0x0042 and len(data) >= 2:
            codepage = codepage_name(struct.unpack_from("<H", data, 0)[0])
        elif rtype == 0x0085 and len(data) >= 8:
            pos = struct.unpack_from("<I", data, 0)[0]
            if data[5] == 0:  # worksheet
                if biff8:
                    name = _biff8_string(data, 6, 1)[0]
                else:
                    name = _decode(data[7 : 7 + data[6]], codepage)
                sheets.append((name, pos))
        elif rtype == 0x00FC:
            sst_segments, in_sst = [data], True
            sst_count = struct.unpack_from("<I", data, 4)[0] if len(data) >= 8 else 0
            continue
        elif rtype == 0x003C and in_sst:
            sst_segments.append(data)
            continue
        elif rtype == 0x000A:  # end of the globals
            break
        in_sst = False
    rows, complete, wanted = [], True, set()
    for name, pos in sheets[:MAX_SHEETS]:
        if pos >= len(stream):
            complete = False
            continue
        cells = _biff_sheet_first_row(records, pos, biff8, codepage)
        if cells is None:
            complete = False
            continue
        wanted |= {v for _, v, kind in cells if kind == "sst"}
        rows.append((name, cells))
    strings = {}
    if wanted and sst_segments:
        try:
            for i, s in enumerate(_SSTReader(sst_segments).strings(sst_count, max(wanted))):
                if i in wanted:
                    strings[i] = s
        except (IndexError, struct.error, UnicodeDecodeError):
            complete = False
    header_rows = []
    for name, cells in rows:
        row = []
        for _, value, kind in sorted(cells, key=lambda c: c[0]):
            if kind == "sst":
                row.append((strings.get(value, ""), "string"))
            else:
                row.append((value, kind))
        header_rows.append((name, row))
    return header_rows, complete and len(sheets) <= MAX_SHEETS


def _decode(raw: bytes, codepage: str) -> str:
    try:
        return raw.decode(codepage, "replace")
    except LookupError:
        return raw.decode("cp1252", "replace")


def _biff_sheet_first_row(records, pos: int, biff8: bool, codepage: str):
    """[(column, value, kind)] of the first row with cells of a worksheet substream (kind 'sst': index), or None
    if the substream ends before its EOF record."""
    first, cells, pending = None, [], None

    def add(row, col, value, kind):
        nonlocal first, cells
        if first is None or row < first:
            first, cells = row, []
        if row == first and len(cells) < MAX_HEADER_CELLS:
            cells.append((col, value, kind))

    def label(data, at):
        if biff8:
            return _biff8_string(data, at, 2)[0]
        n = struct.unpack_from("<H", data, at)[0]
        return _decode(data[at + 2 : at + 2 + n], codepage)

    for rtype, data, _p in records.iter_from(pos):
        try:
            if rtype == 0x000A:
                return cells
            if rtype in (0x0809, 0x0EF) or len(data) < 6:
                continue
            row, col = struct.unpack_from("<HH", data, 0)
            if first is not None and row > first + ROW_LOOKAHEAD:
                return cells
            if rtype == 0x00FD:  # LABELSST
                add(row, col, struct.unpack_from("<I", data, 6)[0], "sst")
            elif rtype in (0x0204, 0x00D6):  # LABEL, RSTRING
                text = label(data, 6).strip()
                if text:
                    add(row, col, text, "string")
            elif rtype in (0x0203, 0x027E, 0x0205):  # NUMBER, RK, BOOLERR
                add(row, col, "0", "float")
            elif rtype == 0x00BD:  # MULRK
                last = struct.unpack_from("<H", data, len(data) - 2)[0]
                for c in range(col, last + 1):
                    add(row, c, "0", "float")
            elif rtype == 0x0006:  # FORMULA: string result follows in STRING
                is_string = data[6] == 0 and data[12:14] == b"\xff\xff"
                if is_string:
                    pending = (row, col)
                else:
                    add(row, col, "0", "float")
            elif rtype == 0x0207 and pending:  # STRING
                text = label(data, 0).strip()
                if text:
                    add(*pending, text, "string")
                pending = None
        except (struct.error, IndexError):
            continue
    return None


@extractor(
    "excel-biff",
    mimes=("application/vnd.ms-excel", "application/msexcel", "application/x-tika-msoffice"),
    puids=("fmt/59", "fmt/60", "fmt/61", "fmt/62", "fmt/174", "fmt/175", "fmt/176", "fmt/177", "fmt/178", "x-fmt/17"),
)
def excel_biff(sample):
    """Excel 5.0/95 and 97-2003 workbook: header row of each sheet, document properties."""
    if not sample.head.startswith(b"\xd0\xcf\x11\xe0"):
        return None
    try:
        cf = CompoundFile(sample.head, sample.tail, sample.size)
    except (Missing, struct.error):
        return None
    name = cf.find("Workbook", "Book")
    if name is None:
        return None
    meta, raw = ole_metadata(cf)
    try:
        stream, complete = cf.open_prefix(name)
    except Missing:
        return _report([], False, meta, raw, ["workbook stream could not be read (outside the bytes available)"])
    rows, ok = biff_header_rows(stream)
    warnings = [] if ok and complete else ["workbook stream not complete (outside the bytes available)"]
    return _report(header_variables(rows), ok and complete, meta, raw, warnings)


# --- Excel 2003 XML (SpreadsheetML) -----------------------------------------------------------------------------
_SSML_PROPS = {
    "Title": "title",
    "Author": "creator",
    "LastAuthor": "contributor",
    "Created": "created_date",
    "LastSaved": "modified_date",
    "Description": "summary",
    "Keywords": "keywords",
    "Company": "creator_affiliation",
}


@extractor("spreadsheetml-2003", mimes=("application/vnd.ms-spreadsheetml",))
def spreadsheetml(sample):
    """Excel 2003 XML: header row of each Worksheet, DocumentProperties."""
    sheets, meta, raw = [], {"creator": [], "contributor": [], "keywords": []}, {}
    sheet, row, cells, done = None, None, None, False
    complete = True
    try:
        for event, elem in iter_xml([sample.head]):
            name = local(elem.tag)
            if event == "start":
                if name == "Worksheet":
                    sheet, done = attr(elem, "Name"), False
                elif name == "Row" and sheet is not None and not done:
                    cells, row = [], -1
                elif name == "Cell" and cells is not None:
                    index = attr(elem, "Index")
                    row = int(index) - 1 if index and index.isdigit() else row + 1
                continue
            if name == "DocumentProperties":
                for child in elem:
                    key, value = local(child.tag), " ".join(text_of(child).split())
                    if not value:
                        continue
                    raw[key] = value
                    target = _SSML_PROPS.get(key)
                    if target in ("creator", "contributor"):
                        meta[target].append(value)
                    elif target == "keywords":
                        meta["keywords"] += [k.strip() for k in re.split(r"[;,]", value)]
                    elif target in ("created_date", "modified_date"):
                        meta[target] = parse_date(value) or value
                    elif target:
                        meta[target] = value
                elem.clear()
            elif name == "Cell" and cells is not None:
                data = next((c for c in elem if local(c.tag) == "Data"), None)
                if data is not None:
                    value = " ".join(text_of(data).split())
                    kind = "string" if (attr(data, "Type") or "String") == "String" else "float"
                    if value:
                        cells.append((row, value, kind))
                elem.clear()
            elif name == "Row" and cells is not None:
                if cells:
                    sheets.append((sheet, [(v, k) for _, v, k in sorted(cells)]))
                    done = True
                cells = None
                elem.clear()
            elif name == "Worksheet":
                sheet = None
                elem.clear()
                if len(sheets) >= MAX_SHEETS:
                    break
    except _Truncated:
        complete = False
    if not sheets and not raw:
        return None
    return _report(header_variables(sheets), complete and sample.is_complete, meta, raw)


# --- GraphPad Prism XML ----------------------------------------------------------------------------------------
def _title(elem) -> str | None:
    t = next((c for c in elem if local(c.tag) == "Title"), None)
    value = " ".join(text_of(t).split()) if t is not None else ""
    return value or None


@extractor("graphpad-prism-xml", mimes=("application/x-graphpad-prism-pzfx",), puids=("fmt/2017",))
def graphpad_prism_xml(sample):
    """GraphPad Prism XML (pzfx): X and Y column titles of every data table, project info."""
    if b"GraphPadPrismFile" not in sample.head[:4096]:
        return None
    variables, meta, raw, complete = [], {}, {}, True
    tables = []
    try:
        for event, elem in iter_xml([sample.head]):
            if event != "end":
                continue
            name = local(elem.tag)
            if name in ("Table", "HugeTable"):
                columns = []
                for col in elem:
                    if local(col.tag) in ("XColumn", "YColumn", "XAdvancedColumn", "RowTitlesColumn"):
                        title = _title(col)
                        if title:
                            columns.append(title)
                tables.append((_title(elem) or attr(elem, "ID"), columns))
                elem.clear()
            elif name == "Info":
                info_title = _title(elem)
                if info_title:
                    raw.setdefault("Info title", info_title)
                for const in elem:
                    if local(const.tag) == "Constant":
                        key = " ".join(text_of(next((c for c in const if local(c.tag) == "Name"), const)).split())
                        value = " ".join(text_of(next((c for c in const if local(c.tag) == "Value"), const)).split())
                        if key and value and key != value:
                            raw[key] = value
                    elif local(const.tag) == "Notes":
                        notes = " ".join(text_of(const).split())
                        if notes:
                            raw.setdefault("Notes", notes)
                elem.clear()
            elif name == "OriginalVersion":
                program = " ".join(p for p in (attr(elem, "CreatedByProgram"), attr(elem, "CreatedByVersion")) if p)
                if program:
                    raw["CreatedByProgram"] = program
                if attr(elem, "DateTime"):
                    raw["DateTime"] = attr(elem, "DateTime")
    except _Truncated:
        complete = False
    named = len(tables) > 1
    for table, columns in tables:
        variables += [DataVariable(f"{table}.{c}" if named else c) for c in columns]
    meta = {
        "title": raw.get("Info title"),
        "summary": raw.get("Notes"),
        "project": raw.get("Project"),
        "created_date": parse_date(raw.get("DateTime") or ""),
        "software": raw.get("CreatedByProgram"),
    }
    return _report(variables, complete and sample.is_complete, meta, raw)
