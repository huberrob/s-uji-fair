"""Stage 5: data files of statistics packages.

Standard library: Stata .dta (releases 105-121), SPSS .sav and .zsav (dictionary records), SPSS portable .por and SAS
transport (XPORT version 5 and 8/9). Variables are the variable names with their labels as long names; metadata are
the data set label, the time stamps and notes. Only the header (dictionary) is read, never the data. With the optional
pyreadstat (s-uji[extract]): SAS7BDAT, from its metadata only.
"""

from __future__ import annotations

import contextlib
import os
import re
import struct
import tempfile

from .base import DataContentReport, DataVariable, extractor, iso_date

MAX_VARS = 100_000
_MONTHS = {
    m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)
}


def _report(variables, complete, meta=None, raw=None, warnings=()):
    return DataContentReport(
        variables=list(variables),
        complete=complete,
        metadata=dict(meta or {}),
        metadata_raw=dict(raw or {}),
        warnings=list(warnings),
    )


def _cstr(raw: bytes, encoding: str) -> str:
    """Text of a NUL-terminated, blank-padded field."""
    return raw.split(b"\x00", 1)[0].decode(encoding, "replace").strip()


def _dmy(text: str) -> str | None:
    """'15 Jan 2020 10:30', '15 Jan 20', '15DEC26:11:50:58' -> ISO 8601."""
    m = re.match(r"\s*(\d{1,2})[ -]?([A-Za-z]{3})[ -]?(\d{2,4})(?:[ :]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?", text or "")
    if not m or m.group(2).lower() not in _MONTHS:
        return None
    day, mon, year, hh, mm, ss = m.groups()
    return iso_date(year, _MONTHS[mon.lower()], day, hh, mm, ss if hh else None)


def _variables(names, labels) -> list:
    return [DataVariable(n, lbl or None) for n, lbl in zip(names, labels) if n]


# --- Stata ------------------------------------------------------------------------------------------------------
_OLD_DTA = {105, 108, 110, 111, 113, 114, 115}


def _dta_old(data: bytes) -> tuple:
    version, order = data[0], data[1]
    if version not in _OLD_DTA or order not in (1, 2) or data[2] != 1:
        return None
    end = ">" if order == 1 else "<"
    nvar = struct.unpack_from(end + "H", data, 4)[0]
    label_len = 81 if version >= 108 else 32
    name_len = 33 if version >= 110 else 9
    fmt_len = 49 if version >= 114 else 12
    vlabel_len = 81 if version >= 108 else 32
    pos = 10
    label = _cstr(data[pos : pos + label_len], "cp1252")
    pos += label_len
    stamp = _cstr(data[pos : pos + 18], "cp1252")
    pos += 18 + nvar  # typlist
    names = [_cstr(data[pos + i * name_len : pos + (i + 1) * name_len], "cp1252") for i in range(nvar)]
    pos += nvar * name_len + 2 * (nvar + 1) + nvar * fmt_len + nvar * name_len
    labels = [_cstr(data[pos + i * vlabel_len : pos + (i + 1) * vlabel_len], "cp1252") for i in range(nvar)]
    complete = pos + nvar * vlabel_len <= len(data)
    return str(version), names, labels, label, stamp, {}, complete


def _tag(data: bytes, name: bytes, start: int) -> int:
    pos = data.find(b"<" + name + b">", start)
    if pos < 0:
        raise ValueError(name.decode())
    return pos + len(name) + 2


def _dta_new(data: bytes) -> tuple:
    release = int(data[data.index(b"<release>") + 9 : data.index(b"</release>")])
    order = data[data.index(b"<byteorder>") + 11 : data.index(b"</byteorder>")]
    end = ">" if order == b"MSF" else "<"
    encoding = "cp1252" if release < 118 else "utf-8"
    pos = _tag(data, b"K", 0)
    nvar = struct.unpack_from(end + ("I" if release in (119, 121) else "H"), data, pos)[0]
    nvar = min(nvar, MAX_VARS)
    pos = _tag(data, b"label", pos)
    n = data[pos] if release < 118 else struct.unpack_from(end + "H", data, pos)[0]
    width = 1 if release < 118 else 2
    label = data[pos + width : pos + width + n].decode(encoding, "replace").strip()
    pos = _tag(data, b"timestamp", pos)
    stamp = data[pos + 1 : pos + 1 + data[pos]].decode(encoding, "replace").strip()
    name_len, vlabel_len = (33, 81) if release < 118 else (129, 321)
    pos = _tag(data, b"varnames", pos)
    names = [_cstr(data[pos + i * name_len : pos + (i + 1) * name_len], encoding) for i in range(nvar)]
    pos = _tag(data, b"variable_labels", pos)
    labels = [_cstr(data[pos + i * vlabel_len : pos + (i + 1) * vlabel_len], encoding) for i in range(nvar)]
    complete = pos + nvar * vlabel_len <= len(data)
    raw = {}
    with contextlib.suppress(ValueError, struct.error):
        pos = _tag(data, b"characteristics", pos)
        stop = data.find(b"</characteristics>", pos)
        while 0 <= pos < stop and data.startswith(b"<ch>", pos) and len(raw) < 1000:
            (size,) = struct.unpack_from(end + "I", data, pos + 4)
            body = data[pos + 8 : pos + 8 + size]
            var, char = _cstr(body[:name_len], encoding), _cstr(body[name_len : 2 * name_len], encoding)
            if var == "_dta" and char.startswith("note") and char != "note0":
                raw[char] = _cstr(body[2 * name_len :], encoding)
            pos += 8 + size + 5  # </ch>
    return str(release), names, labels, label, stamp, raw, complete


@extractor(
    "stata-dta",
    mimes=(
        "application/x-stata-dta",
        "application/x-stata",
        "application/x-stata-13",
        "application/x-stata-14",
        "application/x-stata-15",
    ),
    puids=("fmt/1029", "fmt/1030", "fmt/1031", "fmt/1032", "fmt/1033", "fmt/1034", "fmt/1035", "fmt/1036", "fmt/1037"),
)
def stata_dta(sample):
    """Stata data file: variable names and labels, data label, time stamp, dataset notes."""
    data = sample.head
    try:
        parsed = _dta_new(data) if data.startswith(b"<stata_dta>") else _dta_old(data)
    except (ValueError, struct.error, IndexError):
        return _report([], False, warnings=["Stata header ends before the variable labels"])
    if parsed is None:
        return None
    release, names, labels, label, stamp, raw, complete = parsed
    raw.update({"release": release, "data_label": label, "time_stamp": stamp})
    notes = [raw[k] for k in sorted((k for k in raw if k.startswith("note")), key=lambda k: int(k[4:] or 0))]
    meta = {"title": label, "modified_date": _dmy(stamp), "summary": " ".join(notes) or None}
    return _report(_variables(names, labels), complete, meta, {k: v for k, v in raw.items() if v})


# --- SPSS system file -----------------------------------------------------------------------------------------
def _sav_dictionary(data: bytes) -> dict:
    """Dictionary records of a .sav / .zsav file (the data or compressed blocks that follow are not read)."""
    layout = struct.unpack_from("<i", data, 64)[0]
    end = "<" if layout in (2, 3) else ">"
    info = {
        "product": data[4:64],
        "date": data[92:101],
        "time": data[101:109],
        "label": data[109:173],
        "vars": [],  # [short name, label bytes]
        "documents": [],
        "ext": {},
        "complete": False,
    }

    def i32(at):
        return struct.unpack_from(end + "i", data, at)[0]

    pos = 176
    with contextlib.suppress(struct.error, IndexError):  # dictionary cut: keep the records read so far
        _sav_records(data, pos, i32, info)
    info["end"] = end
    return info


def _sav_records(data: bytes, pos: int, i32, info: dict) -> None:
    while pos + 4 <= len(data) and len(info["vars"]) <= MAX_VARS:
        rec = i32(pos)
        if rec == 2:
            vtype, has_label, n_missing = i32(pos + 4), i32(pos + 8), i32(pos + 12)
            name = data[pos + 24 : pos + 32]
            pos += 32
            label = b""
            if has_label:
                n = i32(pos)
                label = data[pos + 4 : pos + 4 + n]
                pos += 4 + (n + 3) // 4 * 4
            pos += abs(n_missing) * 8
            if pos > len(data):
                return
            if vtype != -1:
                info["vars"].append([name, label])
        elif rec == 3:
            count = i32(pos + 4)
            pos += 8
            for _ in range(count):
                n = data[pos + 8]
                pos += 8 + (n + 8) // 8 * 8
            if i32(pos) != 4:
                break
            pos += 8 + 4 * i32(pos + 4)
        elif rec == 6:
            lines = max(0, min(i32(pos + 4), (len(data) - pos) // 80))
            info["documents"] += [data[pos + 8 + 80 * i : pos + 88 + 80 * i] for i in range(lines)]
            pos += 8 + 80 * lines
        elif rec == 7:
            subtype, size, count = i32(pos + 4), i32(pos + 8), i32(pos + 12)
            body = data[pos + 16 : pos + 16 + size * count]
            if subtype in (3, 13, 14, 20):
                info["ext"][subtype] = body
            pos += 16 + size * count
        elif rec == 999:
            info["complete"] = pos + 8 <= len(data)
            return
        else:
            return


def _sav_encoding(info: dict) -> str:
    name = info["ext"].get(20, b"").decode("ascii", "replace").strip().lower()
    if not name and len(info["ext"].get(3, b"")) >= 32:
        code = struct.unpack_from(info["end"] + "i", info["ext"][3], 28)[0]
        name = {65001: "utf-8", 1200: "utf-16", 2: "cp1252", 3: "cp1252"}.get(code, f"cp{code}" if code > 3 else "")
    try:
        "".encode(name or "cp1252")
    except LookupError:
        name = "cp1252"
    return name or "cp1252"


@extractor("spss-sav", mimes=("application/x-spss-sav",), puids=("fmt/638",))
def spss_sav(sample):
    """SPSS system file (.sav, compressed .zsav): variable names (long names) and labels, file label, creation date,
    documents."""
    data = sample.head
    if data[:4] not in (b"$FL2", b"$FL3") or len(data) < 176:
        return None
    info = _sav_dictionary(data)
    enc = _sav_encoding(info)
    names = [_cstr(n, enc) for n, _ in info["vars"]]
    labels = [lbl.decode(enc, "replace").strip() for _, lbl in info["vars"]]
    long_names = {}
    for item in info["ext"].get(13, b"").decode(enc, "replace").split("\t"):
        short, _, long = item.partition("=")
        if long:
            long_names[short.strip().upper()] = long.strip()
    drop = set()
    for item in info["ext"].get(14, b"").decode(enc, "replace").split("\x00"):
        short, _, width = item.strip("\t").partition("=")
        if width.strip().isdigit() and short.strip().upper() in [n.upper() for n in names]:
            i = [n.upper() for n in names].index(short.strip().upper())
            drop.update(range(i + 1, i + (int(width) + 251) // 252))
    variables = [
        DataVariable(long_names.get(n.upper(), n), labels[i] or None) for i, n in enumerate(names) if i not in drop
    ]
    product = _cstr(info["product"], "latin-1")
    raw = {
        "product": product,
        "creation_date": _cstr(info["date"], "latin-1"),
        "creation_time": _cstr(info["time"], "latin-1"),
        "file_label": _cstr(info["label"], enc),
        "encoding": enc,
    }
    documents = " ".join(_cstr(line, enc) for line in info["documents"]).strip()
    if documents:
        raw["documents"] = documents
    meta = {
        "title": raw["file_label"],
        "created_date": _dmy(f"{raw['creation_date']} {raw['creation_time']}"),
        "software": product.replace("@(#)", "").strip(),
    }
    warnings = [] if info["complete"] else ["SPSS dictionary ends outside the bytes available"]
    return _report(variables, info["complete"], meta, {k: v for k, v in raw.items() if v}, warnings)


# --- SPSS portable file ----------------------------------------------------------------------------------------
# characters of the portable character set at positions 64-155 (the translation table maps them to file bytes)
_PORTABLE = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz .<(+|&[]!$*);^-/|,%_>?`:#@'=\""
_BASE30 = "0123456789ABCDEFGHIJKLMNOPQRST"


class _Por:
    def __init__(self, text: str):
        self.text, self.pos = text, 0

    def char(self) -> str:
        c = self.text[self.pos]
        self.pos += 1
        return c

    def number(self) -> float | None:
        while self.text[self.pos] == " ":
            self.pos += 1
        if self.text.startswith("*.", self.pos):
            self.pos += 2
            return None
        end = self.text.index("/", self.pos)
        token = self.text[self.pos : end]
        self.pos = end + 1
        sign = -1 if token.startswith("-") else 1
        token = token.lstrip("-")
        exp = 0
        m = re.search(r"[+-]", token)
        if m:
            exp = int(token[m.start() + 1 :] or "0", 30) * (-1 if token[m.start()] == "-" else 1)
            token = token[: m.start()]
        whole, _, frac = token.partition(".")
        value = float(int(whole or "0", 30))
        for i, c in enumerate(frac, 1):
            value += _BASE30.index(c) / 30**i
        return sign * value * 30**exp

    def string(self) -> str:
        n = int(self.number() or 0)
        s = self.text[self.pos : self.pos + n]
        self.pos += n
        return s


def _por_text(data: bytes) -> str | None:
    """Lines joined (each padded to 80 columns) and translated to the portable character set."""
    lines = re.split(rb"\r?\n", data)
    joined = b"".join(line.ljust(80) if len(line) < 80 else line for line in lines)
    table = joined[200:456]
    if joined[456:464] == b"SPSSPORT" or len(table) < 256:
        return joined.decode("latin-1")
    mapping = {}
    for i, ch in enumerate(_PORTABLE):
        b = table[64 + i]
        mapping.setdefault(b, ch)
    return "".join(mapping.get(b, "?") for b in joined)


@extractor("spss-por", mimes=("application/x-spss-por",), puids=("fmt/997",))
def spss_por(sample):
    """SPSS portable file: variable names and labels, creation date, product, author, documents."""
    text = _por_text(sample.head)
    if text is None or text[456:464] != "SPSSPORT":
        return None
    p, raw, variables, widths, complete = _Por(text), {}, [], [], False
    labels = {}
    try:
        p.pos = 464
        raw["version"] = p.char()
        raw["creation_date"], raw["creation_time"] = p.string(), p.string()
        while True:
            tag = p.char()
            if tag == "1":
                raw["product"] = p.string().strip()
            elif tag == "2":
                raw["author"] = p.string().strip()
            elif tag == "3":
                raw["subproduct"] = p.string().strip()
            elif tag in "45":  # variable count, precision
                p.number()
            elif tag == "6":
                p.string()
            elif tag == "7":
                width = int(p.number() or 0)
                variables.append(p.string().strip())
                widths.append(width)
                for _ in range(6):
                    p.number()
            elif tag in "89A":
                p.string() if widths and widths[-1] else p.number()
            elif tag == "B":
                for _ in range(2):
                    p.string() if widths and widths[-1] else p.number()
            elif tag == "C":
                labels[len(variables) - 1] = p.string().strip()
            elif tag == "D":
                names = [p.string() for _ in range(int(p.number() or 0))]
                is_string = bool(names) and names[0].strip() in variables and widths[variables.index(names[0].strip())]
                for _ in range(int(p.number() or 0)):
                    p.string() if is_string else p.number()
                    p.string()
            elif tag == "E":
                raw["documents"] = " ".join(p.string().strip() for _ in range(int(p.number() or 0)))
            elif tag == "F":
                complete = True
                break
            else:
                break
    except (ValueError, IndexError, OverflowError):
        pass
    d, t = raw.get("creation_date", ""), raw.get("creation_time", "")
    created = iso_date(d[:4], d[4:6], d[6:8], *(t[:2], t[2:4], t[4:6]) if len(t) == 6 else ()) if len(d) == 8 else None
    meta = {"created_date": created, "creator": [raw.get("author")], "software": raw.get("product")}
    vars_out = [DataVariable(n, labels.get(i) or None) for i, n in enumerate(variables)]
    warnings = [] if complete else ["SPSS portable dictionary ends outside the bytes available"]
    return _report(vars_out, complete, meta, {k: v for k, v in raw.items() if v}, warnings)


# --- SAS transport (XPORT) ---------------------------------------------------------------------------------------
_XPT_LIB = (b"HEADER RECORD*******LIBRARY HEADER RECORD!!!!!!!", b"HEADER RECORD*******LIBV8   HEADER RECORD!!!!!!!")


def _xpt_count(record: bytes) -> int:
    digits = re.findall(rb"\d+", record[48:])
    return int(digits[0]) if digits else 0


def _xpt_members(data: bytes, v8: bool, members: list) -> bool:
    """Members (name, label, [name, label] of each variable) of an XPORT file; True if an OBS header was reached."""
    pos, complete, nlen = 240, False, 140
    while pos + 80 <= len(data):
        record = data[pos : pos + 80]
        if record.startswith((b"HEADER RECORD*******MEMBER  HEADER", b"HEADER RECORD*******MEMBV8  HEADER")):
            nlen = int(record[74:78] or b"140") if record[74:78].strip().isdigit() else 140
            desc = data[pos + 160 : pos + 320]
            name = desc[8:40].decode("latin-1").strip() if v8 else desc[8:16].decode("latin-1").strip()
            members.append({"name": name, "label": desc[112:152].decode("latin-1").strip(), "vars": []})
            pos += 320
            continue
        if record.startswith((b"HEADER RECORD*******NAMESTR HEADER", b"HEADER RECORD*******NAMSTV8 HEADER")):
            digits = record[54:58]
            count = min(int(digits) if digits.isdigit() else 0, MAX_VARS)
            pos += 80
            for i in range(count):
                ns = data[pos + i * nlen : pos + (i + 1) * nlen]
                if len(ns) < 88:
                    break
                name = ns[8:16].decode("latin-1").strip()
                if v8 and len(ns) >= 120:
                    name = ns[88:120].decode("latin-1").strip() or name
                members[-1]["vars"].append([name, ns[16:56].decode("latin-1").strip()])
            pos += (count * nlen + 79) // 80 * 80
            continue
        if record.startswith((b"HEADER RECORD*******LABELV8 HEADER", b"HEADER RECORD*******LABELV9 HEADER")):
            v9 = b"LABELV9" in record
            count, pos = _xpt_count(record), pos + 80
            for _ in range(min(count, MAX_VARS)):
                if v9:
                    num, nlen_, llen, flen, ilen = struct.unpack_from(">5H", data, pos)
                    pos += 10
                else:
                    num, nlen_, llen = struct.unpack_from(">3H", data, pos)
                    flen = ilen = 0
                    pos += 6
                label = data[pos + nlen_ : pos + nlen_ + llen].decode("latin-1").strip()
                pos += nlen_ + llen + flen + ilen
                if members and 0 < num <= len(members[-1]["vars"]):
                    members[-1]["vars"][num - 1][1] = label
            pos = (pos + 79) // 80 * 80
            continue
        if record.startswith((b"HEADER RECORD*******OBS     HEADER", b"HEADER RECORD*******OBSV8   HEADER")):
            complete = True
            # the data follow; a further member starts with a MEMBER header record at an 80-byte boundary
            nxt = re.compile(rb"HEADER RECORD\*{7}(?:MEMBER  |MEMBV8  )HEADER RECORD")
            m = nxt.search(data, pos + 80)
            if not m:
                break
            pos = m.start() - (m.start() % 80)
            continue
        pos += 80
    return complete


@extractor("sas-xport", mimes=("application/x-sas-xport", "application/x-sas-transport"), puids=("fmt/603", "fmt/604"))
def sas_xport(sample):
    """SAS transport file (XPORT 5 and 8/9): variable names and labels of every member, data set labels, dates."""
    data = sample.head
    if not data.startswith(_XPT_LIB):
        return None
    v8 = data.startswith(_XPT_LIB[1])
    raw = {"sas_version": data[104:112].decode("latin-1").strip(), "created": data[144:160].decode("latin-1")}
    raw["modified"] = data[160:176].decode("latin-1")
    members, complete = [], False
    try:
        complete = _xpt_members(data, v8, members)
    except (struct.error, ValueError, IndexError):
        pass
    named = len(members) > 1
    variables = [DataVariable(f"{m['name']}.{n}" if named else n, lbl or None) for m in members for n, lbl in m["vars"]]
    for m in members:
        raw[f"{m['name']} label"] = m["label"]
    meta = {
        "title": members[0]["label"] if len(members) == 1 else None,
        "created_date": _dmy(raw["created"]),
        "modified_date": _dmy(raw["modified"]),
        "software": f"SAS {raw['sas_version']}".strip(),
    }
    return _report(variables, complete, meta, {k: v for k, v in raw.items() if v})


# --- SAS7BDAT (optional pyreadstat) ------------------------------------------------------------------------------
SAS7BDAT_MAGIC = bytes.fromhex("000000000000000000000000c2ea8160b31411cfbd92080009c7318c181f1011")
MAX_SAS_BYTES = 512 * 1024 * 1024


@extractor(
    "sas7bdat",
    mimes=("application/x-sas-data", "application/x-sas-system"),
    puids=(
        "fmt/607",
        "fmt/608",
        "fmt/1015",
        "fmt/1016",
        "fmt/1017",
        "fmt/1018",
        "fmt/1019",
        "fmt/1020",
        "fmt/1021",
        "fmt/1022",
    ),
    requires=("pyreadstat",),
)
def sas7bdat(sample):
    """SAS data set (sas7bdat), with pyreadstat (metadata only, the data are not read)."""
    if not sample.head.startswith(SAS7BDAT_MAGIC):
        return None
    if not sample.is_complete:
        return _report([], False, warnings=["sas7bdat: the whole file is needed (only head and tail available)"])
    import pyreadstat

    fd, path = tempfile.mkstemp(suffix=".sas7bdat")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(sample.head)
        _df, meta = pyreadstat.read_sas7bdat(path, metadataonly=True)
    except Exception as e:  # noqa: BLE001  (ReadStat errors of a broken file)
        return _report([], False, warnings=[f"sas7bdat could not be read: {e}"])
    finally:
        with contextlib.suppress(OSError):
            os.remove(path)
    labels = list(meta.column_labels or [None] * len(meta.column_names))
    variables = _variables(meta.column_names, labels)

    def stamp(value):
        return value.strftime("%Y-%m-%dT%H:%M:%S") if value else None

    raw = {
        "table_name": meta.table_name,
        "file_label": meta.file_label,
        "file_encoding": meta.file_encoding,
        "creation_time": stamp(meta.creation_time),
        "modification_time": stamp(meta.modification_time),
    }
    out_meta = {
        "title": meta.file_label if meta.file_label not in (None, "", "Written by SAS") else None,  # SAS default label
        "created_date": raw["creation_time"],
        "modified_date": raw["modification_time"],
    }
    return _report(variables, True, out_meta, {k: v for k, v in raw.items() if v})
