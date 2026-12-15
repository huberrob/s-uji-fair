"""Stage 4: binary formats with a header at the start of the file, read with the standard library only.

The headers are parsed byte by byte; no data are decoded and no Python objects are unpickled.
"""

from __future__ import annotations

import ast
import io
import re
import struct
import zipfile

from .base import DataContentReport, DataVariable, extractor, iso_date, parse_date
from .text import decode_text


class _Truncated(Exception):
    """The header goes on beyond the bytes available."""


def _report(variables, complete, metadata=None, metadata_raw=None, warnings=None):
    return DataContentReport(
        variables=list(variables),
        complete=complete,
        metadata=dict(metadata or {}),
        metadata_raw=dict(metadata_raw or {}),
        warnings=list(warnings or []),
    )


def _str(b: bytes) -> str:
    return b.split(b"\0", 1)[0].decode("utf-8", errors="replace").strip()


def _ascii(b: bytes) -> str:
    return b.decode("latin-1").strip()


def _split_people(value):
    """Names separated by ';' (a ',' may be part of 'Name, First')."""
    return [p.strip() for p in str(value).split(";")] if value else []


# --- NetCDF classic (CDF-1, CDF-2, CDF-5) ---------------------------------------------------------------------------
_NC_TYPES = {1: ("b", 1), 2: ("c", 1), 3: ("h", 2), 4: ("i", 4), 5: ("f", 4), 6: ("d", 8),
             7: ("B", 1), 8: ("H", 2), 9: ("I", 4), 10: ("q", 8), 11: ("Q", 8)}  # fmt: skip


class _NetCDFHeader:
    """Reader of the classic header (NetCDF format specification, "The NetCDF Classic Format")."""

    def __init__(self, data: bytes):
        self.data, self.pos = data, 0
        self.version = data[3]
        self.count_size = 8 if self.version == 5 else 4

    def take(self, n):
        if self.pos + n > len(self.data):
            raise _Truncated
        b = self.data[self.pos : self.pos + n]
        self.pos += n
        return b

    def int32(self):
        return struct.unpack(">i", self.take(4))[0]

    def count(self):
        return struct.unpack(">q" if self.count_size == 8 else ">i", self.take(self.count_size))[0]

    def name(self):
        n = self.count()
        b = self.take(n)
        self.take(-n % 4)
        return b.decode("utf-8", errors="replace")

    def values(self, nc_type, n):
        code, size = _NC_TYPES.get(nc_type, (None, 1))
        raw = self.take(n * size)
        self.take(-(n * size) % 4)
        if code is None:
            return None
        if code == "c":
            return raw.split(b"\0", 1)[0].decode("utf-8", errors="replace")
        vals = struct.unpack(f">{n}{code}", raw)
        return vals[0] if n == 1 else list(vals)

    def attributes(self):
        tag, n = self.int32(), self.count()
        if tag == 0:
            return {}
        out = {}
        for _ in range(n):
            name = self.name()
            nc_type = self.int32()
            out[name] = self.values(nc_type, self.count())
        return out

    def parse(self):
        self.pos = 4
        self.count()  # numrecs
        tag, ndims = self.int32(), self.count()
        dims = []
        for _ in range(ndims if tag else 0):
            dims.append(self.name())
            self.count()
        glob = self.attributes()
        tag, nvars = self.int32(), self.count()
        variables = []
        for _ in range(nvars if tag else 0):
            name = self.name()
            for _ in range(self.count()):  # dimension ids
                self.take(self.count_size)
            attrs = self.attributes()
            self.int32()  # nc_type
            self.count()  # vsize
            self.take(4 if self.version == 1 else 8)  # begin
            variables.append((name, attrs))
        return dims, glob, variables


def _attr_text(value) -> str:
    if isinstance(value, list):
        return " ".join(str(v) for v in value)
    return str(value)


def cf_variable(name: str, attrs: dict) -> DataVariable:
    def text(key):
        v = attrs.get(key)
        return _attr_text(v).strip() or None if v is not None else None

    return DataVariable(name, text("long_name"), text("standard_name"), text("units"))


def acdd_metadata(glob: dict) -> dict:
    """Global attributes after ACDD 1.3 and CF (title, creator_name, institution, date_created, ...)."""

    def g(key):
        v = glob.get(key)
        return _attr_text(v).strip() if v is not None else None

    ident = g("doi") or g("id")
    if ident and g("naming_authority") == "org.doi" and not ident.lower().startswith(("doi:", "http")):
        ident = "doi:" + ident
    spatial = g("geospatial_bounds")
    if not spatial and g("geospatial_lat_min") is not None and g("geospatial_lon_min") is not None:
        spatial = (f"lat {g('geospatial_lat_min')} to {g('geospatial_lat_max')}, "
                   f"lon {g('geospatial_lon_min')} to {g('geospatial_lon_max')}")  # fmt: skip
    start, end = g("time_coverage_start"), g("time_coverage_end")
    software = " ".join(p for p in (g("program"), g("programVersion")) if p) or None  # AMBER
    return {
        "title": g("title"),
        "creator": _split_people(g("creator_name")),
        "contributor": _split_people(g("contributor_name")),
        "publisher": g("publisher_name"),
        "publication_date": parse_date(g("date_issued")),
        "created_date": parse_date(g("date_created")),
        "modified_date": parse_date(g("date_modified")),
        "summary": g("summary"),
        "keywords": [k.strip() for k in re.split(r"[,;]", g("keywords") or "")],
        "license": g("license"),
        "object_identifier": ident,
        "coverage_spatial": [spatial],
        "coverage_temporal": (start + ("/" + end if end else "")) if start else None,
        "creator_affiliation": g("creator_institution") or g("institution"),
        "project": g("project"),
        "source": g("source") or g("platform"),
        "software": software,
        "contact": g("creator_email") or g("contact"),
    }


@extractor(
    "netcdf-classic",
    mimes=("application/x-netcdf", "application/netcdf", "application/x-amber-netcdf-trajectory",
           "application/x-amber-netcdf-restart"),
    puids=("fmt/282", "fmt/283"),
)  # fmt: skip
def netcdf_classic(sample):
    """NetCDF classic (CDF-1, 64-bit offset CDF-2, 64-bit data CDF-5) and AMBER NetCDF: variables with long_name,
    standard_name and units; global attributes as metadata. NetCDF-4 (HDF5) is not read here."""
    data = sample.head
    if len(data) < 8 or data[:3] != b"CDF" or data[3] not in (1, 2, 5):
        return None
    reader = _NetCDFHeader(data)
    try:
        _dims, glob, variables = reader.parse()
        complete = True
    except _Truncated:  # header larger than the head: what was read so far
        return _report([], False, warnings=["NetCDF header goes beyond the bytes available"])
    raw = {k: _attr_text(v) for k, v in glob.items()}
    return _report([cf_variable(n, a) for n, a in variables], complete, acdd_metadata(glob), raw)


# --- FITS ------------------------------------------------------------------------------------------------------------
_FITS_STRUCTURE = re.compile(r"^(SIMPLE|BITPIX|NAXIS\d*|EXTEND|XTENSION|PCOUNT|GCOUNT|TFIELDS|TFORM\d+|TBCOL\d+|"
                             r"TDIM\d+|THEAP|END|COMMENT|HISTORY|CHECKSUM|DATASUM)$")  # fmt: skip


def _fits_cards(data: bytes, pos: int):
    """(header dict, position after the header) of the HDU starting at pos; raises _Truncated."""
    header = {}
    while True:
        if pos + 2880 > len(data):
            raise _Truncated
        block = data[pos : pos + 2880]
        pos += 2880
        for i in range(0, 2880, 80):
            card = block[i : i + 80].decode("latin-1")
            key = card[:8].strip()
            if key == "END":
                return header, pos
            if card[8:10] == "= " and key not in header:
                header[key] = _fits_value(card[10:])


def _fits_value(text: str):
    text = text.strip()
    if text.startswith("'"):
        m = re.match(r"'((?:[^']|'')*)'", text)
        return m.group(1).replace("''", "'").rstrip() if m else text
    return text.split("/", 1)[0].strip()


def _fits_data_size(h: dict) -> int:
    try:
        naxis = int(h.get("NAXIS", 0))
        n = 1 if naxis else 0
        for i in range(1, naxis + 1):
            n *= int(h.get(f"NAXIS{i}", 0))
        n = abs(int(h.get("BITPIX", 8))) // 8 * int(h.get("GCOUNT", 1)) * (int(h.get("PCOUNT", 0)) + n)
    except ValueError:
        return -1
    return (n + 2879) // 2880 * 2880


@extractor("fits", mimes=("application/fits", "image/fits"), puids=("x-fmt/383",))
def fits(sample):
    """FITS: columns of (binary) tables (TTYPEn, TUNITn), images with BUNIT, BTYPE; metadata from the primary header
    (AUTHOR, OBSERVER, ORIGIN, TELESCOP, INSTRUME, DATE, DATE-OBS, OBJECT, CREATOR)."""
    data = sample.head
    if not data.startswith(b"SIMPLE  ="):
        return None
    variables, headers, pos, complete = [], [], 0, False
    while True:
        try:
            h, pos = _fits_cards(data, pos)
        except _Truncated:  # further HDUs lie beyond the head
            break
        headers.append(h)
        name = h.get("EXTNAME") or ("PRIMARY" if len(headers) == 1 else f"HDU{len(headers) - 1}")
        if h.get("XTENSION") in ("BINTABLE", "TABLE"):
            for i in range(1, int(h.get("TFIELDS", 0) or 0) + 1):
                if h.get(f"TTYPE{i}"):
                    variables.append(DataVariable(h[f"TTYPE{i}"], unit=h.get(f"TUNIT{i}") or None))
        elif int(h.get("NAXIS", 0) or 0) > 0:
            variables.append(DataVariable(name, h.get("BTYPE") or None, unit=h.get("BUNIT") or None))
        size = _fits_data_size(h)
        if size < 0:
            break
        pos += size
        if pos >= sample.size:  # all headers read
            complete = True
            break
        if pos >= len(data):
            break
    if not headers:
        return None
    p = headers[0]
    raw = {k: str(v) for k, v in p.items() if not _FITS_STRUCTURE.match(k) and str(v)}
    meta = {
        "title": p.get("TITLE"),
        "creator": [p.get("AUTHOR")],
        "contributor": [p.get("OBSERVER")],
        "created_date": parse_date(p.get("DATE", "")),
        "coverage_temporal": parse_date(p.get("DATE-OBS", "")),
        "creator_affiliation": p.get("ORIGIN"),
        "source": " ".join(x for x in (p.get("TELESCOP"), p.get("INSTRUME")) if x) or None,
        "software": p.get("CREATOR") or p.get("PROGRAM"),
    }
    return _report(variables, complete, meta, raw)


# --- dBASE -----------------------------------------------------------------------------------------------------------
@extractor(
    "dbase",
    mimes=("application/vnd.dbf", "application/dbase", "application/dbf", "application/x-dbf"),
    puids=("x-fmt/8", "x-fmt/9", "x-fmt/10", "x-fmt/271", "x-fmt/272", "x-fmt/380"),
)
def dbase(sample):
    """dBASE III-5, FoxPro, Visual FoxPro (32-byte field descriptors), dBASE 7 (48-byte descriptors): field names."""
    data = sample.head
    if len(data) < 33:
        return None
    hdr_len = struct.unpack_from("<H", data, 8)[0]
    variables = [DataVariable(name) for name in dbf_field_names(data)]
    complete = len(data) >= hdr_len
    return _report(variables, complete) if variables else None


def dbf_field_names(data: bytes, encoding: str | None = None) -> list:
    """Field names of a dBASE header (32-byte descriptors; dBASE 7: 48-byte descriptors)."""
    if len(data) < 33:
        return []
    hdr_len = struct.unpack_from("<H", data, 8)[0]
    level7 = data[0] & 0x07 == 4
    start, size, name_len = (68, 48, 32) if level7 else (32, 32, 11)
    names, pos = [], start
    while pos + size <= min(hdr_len, len(data)) and data[pos] != 0x0D:
        raw = data[pos : pos + name_len]
        if encoding:
            try:
                names.append(raw.split(b"\x00", 1)[0].decode(encoding, "replace").strip())
            except LookupError:
                names.append(_str(raw))
        else:
            names.append(_str(raw))
        pos += size
    return [n for n in names if n]


# --- EDF / BDF / GDF -------------------------------------------------------------------------------------------------
def _edf_field(value: str):
    """EDF+ subfield: 'X' means unknown, '_' stands for a blank."""
    return None if value == "X" else value.replace("_", " ")


def _edf_date(date: str):
    """EDF dd.mm.yy: years 85-99 are 19xx, 00-84 are 20xx (EDF specification)."""
    m = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{2})", date.strip())
    if not m:
        return None
    yy = int(m.group(3))
    return iso_date(1900 + yy if yy >= 85 else 2000 + yy, m.group(2), m.group(1))


@extractor("edf-bdf", mimes=("biosig/edf", "biosig/bdf"), puids=("fmt/2102",))
def edf_bdf(sample):
    """EDF, EDF+, BDF, BDF+: signal labels with transducer and physical dimension; annotation signals are left out.
    Metadata from the recording field (EDF+: start date, admin code, technician, equipment). The patient field is
    never read."""
    d = sample.head
    if len(d) < 256 or not (d[:8] == b"0       " or d[:8] == b"\xffBIOSEMI"):
        return None
    ns = int(_ascii(d[252:256]) or 0)
    if len(d) < 256 + ns * 256:
        return _report([], False, warnings=["EDF signal header goes beyond the bytes available"])
    o = 256
    labels = [_ascii(d[o + 16 * i : o + 16 * i + 16]) for i in range(ns)]
    o += 16 * ns
    transducers = [_ascii(d[o + 80 * i : o + 80 * i + 80]) for i in range(ns)]
    o += 80 * ns
    units = [_ascii(d[o + 8 * i : o + 8 * i + 8]) for i in range(ns)]
    variables = [DataVariable(lab, tr or None, unit=u or None)
                 for lab, tr, u in zip(labels, transducers, units)
                 if lab and lab not in ("EDF Annotations", "BDF Annotations")]  # fmt: skip
    recording = _ascii(d[88:168])
    raw = {"recording": recording, "startdate": _ascii(d[168:176]), "starttime": _ascii(d[176:184]),
           "reserved": _ascii(d[192:236])}  # fmt: skip
    meta = {"coverage_temporal": _edf_date(raw["startdate"])}
    parts = recording.split()
    if parts[:1] == ["Startdate"] and len(parts) >= 5:  # EDF+: Startdate dd-MMM-yyyy admincode technician equipment
        if parts[1] != "X":  # start of the recording (the full date of EDF+)
            meta["coverage_temporal"] = parse_date(parts[1])
        meta.update({"project": _edf_field(parts[2]), "contributor": [_edf_field(parts[3])],
                     "source": _edf_field(" ".join(parts[4:]))})  # fmt: skip
    return _report(variables, True, meta, raw)


@extractor("gdf", mimes=("biosig/gdf",))
def gdf(sample):
    """GDF 1.x and 2.x: signal labels, transducers and physical dimensions. The patient fields are never read."""
    d = sample.head
    if len(d) < 256 or not d.startswith(b"GDF "):
        return None
    v2 = d[4:5] in (b"2", b"3")
    ns = struct.unpack_from("<H" if v2 else "<I", d, 252)[0]
    if len(d) < 256 + ns * 256:
        return _report([], False, warnings=["GDF signal header goes beyond the bytes available"])
    o = 256
    labels = [_str(d[o + 16 * i : o + 16 * i + 16]) for i in range(ns)]
    o += 16 * ns
    transducers = [_str(d[o + 80 * i : o + 80 * i + 80]) for i in range(ns)]
    o += 80 * ns
    width = 6 if v2 else 8
    units = [_str(d[o + width * i : o + width * i + width]) for i in range(ns)]
    variables = [DataVariable(lab, tr or None, unit=u or None) for lab, tr, u in zip(labels, transducers, units) if lab]
    raw = {"version": _ascii(d[0:8]), "recording": _str(d[88:168])}
    return _report(variables, True, {}, raw)


# --- FCS -------------------------------------------------------------------------------------------------------------
_FCS_PRIVATE = {"$SRC", "$SMNO"}  # specimen source (may name the patient), specimen number


def _fcs_text(segment: bytes) -> dict:
    """Key/value pairs of an FCS TEXT segment; the first byte is the delimiter, a doubled delimiter is a literal."""
    if not segment:
        return {}
    delim = segment[:1]
    body = segment[1:].replace(delim + delim, b"\0")
    parts = [p.replace(b"\0", delim).decode("utf-8", errors="replace") for p in body.split(delim)]
    return {parts[i].strip().upper(): parts[i + 1].strip() for i in range(0, len(parts) - 1, 2)}


@extractor("fcs", mimes=("application/vnd.isac.fcs",), puids=("fmt/1737",))
def fcs(sample):
    """Flow Cytometry Standard 2.0-3.2: parameters $PnN (short name) with $PnS (long name); metadata from $DATE
    (acquisition), $EXP, $OP, $INST, $CYT, $PROJ, $COM. $SRC and $SMNO (specimen) are never read."""
    d = sample.head
    if len(d) < 58 or not d.startswith(b"FCS"):
        return None
    try:
        start, end = int(d[10:18]), int(d[18:26])
    except ValueError:
        return None
    if end + 1 > len(d):
        return _report([], False, warnings=["FCS TEXT segment goes beyond the bytes available"])
    text = {k: v for k, v in _fcs_text(d[start : end + 1]).items() if k not in _FCS_PRIVATE}
    try:
        n = int(text.get("$PAR", "0"))
    except ValueError:
        n = 0
    variables = [
        DataVariable(text[f"$P{i}N"], text.get(f"$P{i}S") or None) for i in range(1, n + 1) if text.get(f"$P{i}N")
    ]
    raw = {k: v for k, v in text.items() if not re.fullmatch(r"\$P\d+[A-Z]+|\$(BEGIN|END)(DATA|ANALYSIS|STEXT)", k)}
    meta = {
        "coverage_temporal": parse_date(text.get("$DATE", "")),  # date of the acquisition
        "creator": [text.get("$EXP")],
        "contributor": [text.get("$OP")],
        "creator_affiliation": text.get("$INST"),
        "source": text.get("$CYT"),
        "project": text.get("$PROJ"),
        "summary": text.get("$COM"),
    }
    return _report(variables, True, meta, raw)


# --- NumPy -----------------------------------------------------------------------------------------------------------
def _npy_header(data: bytes):
    """Header dict of a .npy file (format 1.0-3.0) read with ast.literal_eval (literals only), or None."""
    if not data.startswith(b"\x93NUMPY") or len(data) < 10:
        return None
    major = data[6]
    if major == 1:
        (hlen,), start = struct.unpack_from("<H", data, 8), 10
    elif len(data) >= 12:
        (hlen,), start = struct.unpack_from("<I", data, 8), 12
    else:
        return None
    if start + hlen > len(data):
        raise _Truncated
    text = data[start : start + hlen].decode("utf-8" if major == 3 else "latin-1")
    try:
        header = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return None
    return header if isinstance(header, dict) else None


def _npy_fields(descr, prefix=""):
    """Field names of a structured dtype description; nested fields as 'outer.inner'."""
    if not isinstance(descr, list):
        return []
    names = []
    for field in descr:
        if not isinstance(field, tuple) or len(field) < 2:
            continue
        name = field[0][1] if isinstance(field[0], tuple) else field[0]  # (title, name)
        if not name:
            continue
        full = prefix + str(name)
        sub = _npy_fields(field[1], full + ".")
        names.extend(sub or [full])
    return names


@extractor("numpy", puids=("fmt/2112",), mimes=("application/x-npy",))
def numpy_npy(sample):
    """NumPy .npy: field names of a structured array (no data, no pickles)."""
    try:
        header = _npy_header(sample.head)
    except _Truncated:
        return _report([], False, warnings=["NPY header goes beyond the bytes available"])
    if header is None:
        return None
    fields = _npy_fields(header.get("descr"))
    raw = {k: str(header.get(k)) for k in ("descr", "shape", "fortran_order") if k in header}
    return _report([DataVariable(f) for f in fields], True, {}, raw)


@extractor("numpy-npz", mimes=("application/zip",), puids=("x-fmt/263",))
def numpy_npz(sample):
    """NumPy .npz (a ZIP of .npy files): array names, for structured arrays 'array.field'. Other ZIPs: None."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(sample.data) if sample.is_complete else _sparse(sample))
    except (zipfile.BadZipFile, OSError, ValueError):
        return None
    names = zf.namelist()
    if not names or not all(n.endswith(".npy") for n in names):
        return None
    variables, complete = [], True
    for name in names:
        array = name[: -len(".npy")]
        try:
            with zf.open(name) as fh:
                head = fh.read(65536)
            fields = _npy_fields((_npy_header(head) or {}).get("descr"))
        except (zipfile.BadZipFile, OSError, ValueError, EOFError, _Truncated):
            complete, fields = False, []  # entry in the missing middle of a large file
        if fields:
            variables.extend(DataVariable(f"{array}.{f}") for f in fields)
        else:
            variables.append(DataVariable(array))
    return _report(variables, complete, {}, {})


def _sparse(sample):
    from ..identify.container import SparseFile

    return SparseFile(sample.head, sample.tail, sample.size)


# --- BrainVision -----------------------------------------------------------------------------------------------------
@extractor("brainvision", mimes=("biosig/brainvision",))
def brainvision(sample):
    """BrainVision header (.vhdr): channels of [Channel Infos] 'Chn=<name>,<ref>,<resolution>,<unit>' (unit default µV;
    '\\1' in a name is a comma). Marker files (.vmrk) give their text only."""
    text = decode_text(sample.head)
    if not text or "Header File" not in text.split("\n", 1)[0]:
        return None
    variables, section, raw = [], "", {}
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1]
        elif not s or s.startswith(";") or "=" not in s:
            continue
        elif section == "Channel Infos" and re.match(r"Ch\d+=", s):
            fields = s.split("=", 1)[1].split(",")
            name = fields[0].replace("\\1", ",").strip()
            unit = fields[3].strip() if len(fields) > 3 and fields[3].strip() else "µV"
            variables.append(DataVariable(name, unit=unit))
        elif section == "Common Infos":
            key, _, value = s.partition("=")
            raw[key.strip()] = value.strip()
    raw["header"] = text.split("\n", 1)[0].strip()
    report = _report(variables, True, {}, raw)
    report.text = text
    return report
