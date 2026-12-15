"""Stage 1: text tables whose header needs a parser of its own."""

from __future__ import annotations

import csv
import json
import re

from .base import DataVariable, extractor, iso_date, parse_date
from .text import is_number, text_report, variables_from_labels


def _csv_rows(lines, delimiter=","):
    return list(csv.reader(lines, delimiter=delimiter, quotechar='"'))


# --- Atmospheric / oceanographic text formats ----------------------------------------------------------------------
def _is_int_line(line: str) -> bool:
    parts = line.split()
    return len(parts) == 1 and parts[0].lstrip("+-").isdigit()


def _numbers(line: str) -> int:
    parts = line.split()
    return len(parts) if parts and all(is_number(p) for p in parts) else 0


def _nasa_ames_comments(hdr: list, at: int, nlhead: int) -> tuple:
    """(special comment lines, normal comment lines): NSCOML, NSCOML lines, NNCOML, NNCOML lines; ([], []) if the
    counts do not add up to the header length."""
    if at >= len(hdr) or not _is_int_line(hdr[at]):
        return [], []
    ns = int(hdr[at])
    k = at + 1 + ns
    if k >= len(hdr) or not _is_int_line(hdr[k]) or k + 1 + int(hdr[k]) != nlhead:
        return [], []
    nn = int(hdr[k])
    return hdr[at + 1 : at + 1 + ns], hdr[k + 1 : k + 1 + nn]


@extractor("nasa-ames", mimes=("text/x-nasa-ames",))
def nasa_ames(sample):
    """NASA Ames (FFI 1001, 1010, 1020, 2010, 2110, 2160, 3010, 4010): independent variable names, primary variable
    names (NV, VSCAL, VMISS, VNAME) and auxiliary variable names (NAUXV, ASCAL, AMISS, ANAME; 2160 also NAUXC, LENA)
    from the header of NLHEAD lines. Metadata: ONAME, ORG, SNAME, MNAME, DATE, RDATE, special comments (summary)."""
    lines = sample.head_lines()
    if not lines:
        return None
    first = lines[0].split()
    if len(first) < 2 or not first[0].isdigit() or not first[1].isdigit():
        return None
    nlhead, ffi = int(first[0]), int(first[1])
    hdr = lines[:nlhead]
    nv_at = None
    for i in range(7, len(hdr) - 2):  # NV, then NV scale factors, then NV missing values
        if _is_int_line(hdr[i]):
            n = int(hdr[i])
            if n >= 1 and _numbers(hdr[i + 1]) == n and _numbers(hdr[i + 2]) == n:
                nv_at = i
                break
    if nv_at is None:
        return None
    n = int(hdr[nv_at])
    xnames = [ln for ln in hdr[7:nv_at] if ln.strip() and not _numbers(ln)]
    vnames = hdr[nv_at + 3 : nv_at + 3 + n]
    j = nv_at + 3 + n  # NAUXV (all FFIs but 1001), then the comment blocks
    anames, comments_at = [], j
    if ffi != 1001 and j < len(hdr) and _is_int_line(hdr[j]):
        m = int(hdr[j])
        comments_at = j + 1
        if m >= 1 and ffi == 2160 and j + 1 < len(hdr) and _is_int_line(hdr[j + 1]):
            # 2160: NAUXC, ASCAL and AMISS of the numeric ones, LENA, AMISS of the character ones (1 line each)
            nauxc = int(hdr[j + 1])
            k = j + 2 + (2 if m > nauxc else 0) + (1 + nauxc if nauxc else 0)
            anames, comments_at = hdr[k : k + m], k + m
        elif m >= 1 and j + 2 < len(hdr) and _numbers(hdr[j + 1]) == m and _numbers(hdr[j + 2]) == m:
            anames, comments_at = hdr[j + 3 : j + 3 + m], j + 3 + m
    variables = variables_from_labels(xnames + vnames + anames, parentheses=True)
    raw = dict(zip(("ONAME", "ORG", "SNAME", "MNAME"), (ln.strip() for ln in hdr[1:5])))
    meta = {
        "creator": [p.strip() for p in raw.get("ONAME", "").split(";")],
        "creator_affiliation": raw.get("ORG"),
        "source": raw.get("SNAME"),
        "project": raw.get("MNAME"),
    }
    dates = hdr[6].split() if len(hdr) > 6 else []
    if len(dates) == 6:  # DATE (first day of the data) and RDATE (revision)
        raw["DATE"], raw["RDATE"] = " ".join(dates[:3]), " ".join(dates[3:])
        meta["coverage_temporal"] = iso_date(*dates[:3])
        meta["modified_date"] = iso_date(*dates[3:])
    scom, ncom = _nasa_ames_comments(hdr, comments_at, nlhead)
    if scom:
        raw["SCOM"] = "\n".join(scom)
        meta["summary"] = " ".join(ln.strip() for ln in scom)
    if ncom:
        raw["NCOM"] = "\n".join(ncom)
    return text_report(sample, variables, complete=len(hdr) == nlhead, metadata=meta, metadata_raw=raw)


@extractor("badc-csv", mimes=("text/x-badc-csv",))
def badc_csv(sample):
    """BADC-CSV: column names from the row after 'data', long names, units and standard names from the metadata rows
    (long_name,<col>,<long name>,<units>; standard_name,<col>,<name>,<vocabulary>; units,<col>,<units>)."""
    lines = sample.head_lines()
    if not lines:
        return None
    rows = _csv_rows(lines)
    meta, header, glob, raw = {}, None, {}, {}
    for i, row in enumerate(rows):
        if not row:
            continue
        label = row[0].strip().lower()
        if label == "data":
            header = next((r for r in rows[i + 1 :] if r), None)
            break
        if len(row) >= 3 and row[1].strip().upper() == "G":
            values = [c.strip() for c in row[2:] if c.strip()]
            glob.setdefault(label, []).append(values)
            raw[row[0].strip()] = (raw[row[0].strip()] + "\n" if row[0].strip() in raw else "") + ", ".join(values)
        elif len(row) >= 3:
            info = meta.setdefault(row[1].strip(), {})
            if label == "long_name":
                info["long_name"] = row[2].strip()
                if len(row) > 3 and row[3].strip():
                    info["unit"] = row[3].strip()
            elif label == "standard_name":
                info["standard_name"] = row[2].strip()
            elif label in ("units", "unit"):
                info["unit"] = row[2].strip()
    if not header:
        return None
    variables = []
    for idx, name in enumerate(header, 1):
        name = name.strip()
        if name:
            info = meta.get(name) or meta.get(str(idx)) or {}
            variables.append(DataVariable(name, info.get("long_name"), info.get("standard_name"), info.get("unit")))
    return text_report(sample, variables, complete=True, metadata=_badc_metadata(glob), metadata_raw=raw)


def _badc_metadata(glob: dict) -> dict:
    """Global (G) rows of BADC-CSV: title, creator / contributor (name, institute), last_revised_date, date_valid,
    source, activity, observation_station, location."""

    def first(label):
        return next((v[0] for v in glob.get(label, []) if v), None)

    valid = next((v for v in glob.get("date_valid", []) if v), None)  # start[,end]

    meta = {
        "title": first("title"),
        "creator": [v[0] for v in glob.get("creator", []) if v],
        "creator_affiliation": "; ".join(dict.fromkeys(v[1] for v in glob.get("creator", []) if len(v) > 1)),
        "contributor": [v[0] for v in glob.get("contributor", []) if v],
        "modified_date": parse_date(first("last_revised_date")),
        "coverage_temporal": "/".join(parse_date(d) for d in valid[:2]) if valid else None,
        "source": first("source"),
        "project": first("activity"),
        # observation_station: one name per row; location: a name or "lat,lon" split over the cells of the row
        "coverage_spatial": [v[0] for v in glob.get("observation_station", []) if v]
        + [", ".join(v) for v in glob.get("location", []) if v],
    }
    return meta


# SeaDataNet: parameter mapping and references, written alike in ODV ('//' prefix) and MEDATLAS ('*' prefix)
_SDN_MAPPING = re.compile(r"<subject>SDN:LOCAL:(.*?)</subject>\s*<object>(.*?)</object>(.*)$")
_SDN_TAG = re.compile(r"<(\w+)>(.*?)</\1>")
_SDN_REFERENCE = re.compile(r'<sdn_reference\s[^>]*?xlink:href="([^"]*)"[^>]*?xlink:role="([^"]*)"')


def sdn_header(lines: list) -> tuple:
    """(mapping, raw) of the SeaDataNet header lines: mapping {local name: {"object": "SDN:P01::...", "units": ...,
    "instrument": ...}} from SDN_parameter_mapping, raw with the sdn_reference links by role, EDMO code(s) and
    LOCAL_CDI_ID(s) (several separated by line breaks)."""
    mapping, refs, raw = {}, {}, {}
    for ln in lines:
        m = _SDN_MAPPING.search(ln)
        if m:
            entry = {"object": m.group(2).strip()}
            entry.update((k, v.strip()) for k, v in _SDN_TAG.findall(m.group(3)))
            mapping.setdefault(m.group(1).strip(), entry)
            continue
        m = _SDN_REFERENCE.search(ln)
        if m:
            refs.setdefault(m.group(2), []).append(m.group(1))
            continue
        for key in ("EDMO_CODE", "LOCAL_CDI_ID"):
            if ln.startswith("*" + key + "="):
                value = ln.split("=", 1)[1].strip()
                if value and value not in raw.get(key, "").split("\n"):
                    raw[key] = (raw[key] + "\n" if key in raw else "") + value
    for role, hrefs in refs.items():
        raw["sdn_reference " + role] = "\n".join(dict.fromkeys(hrefs))
    for local, entry in mapping.items():
        raw["SDN_parameter_mapping " + local] = " ".join(f"{k}={v}" for k, v in entry.items())
    return mapping, raw


def _sdn_standard_names(variables: list, mapping: dict) -> None:
    """standard_name = P01 term of the SDN_parameter_mapping (e.g. 'SDN:P01::TEMPPR01')."""
    for v in variables:
        entry = mapping.get(v.name)
        if entry and entry.get("object"):
            v.standard_name = entry["object"]


@extractor("odv", mimes=("text/x-seadatanet-odv",))
def odv(sample):
    """ODV spreadsheet (SeaDataNet ODV4): '//' comment lines, then the tab-separated column header 'name [unit]'.
    P01 terms of the SDN_parameter_mapping become standard_name; references and mapping go to metadata_raw."""
    lines = sample.head_lines()
    if not lines:
        return None
    at = next((i for i, ln in enumerate(lines) if ln.strip() and not ln.startswith("//")), None)
    if at is None:
        return None
    variables = variables_from_labels(lines[at].split("\t"))
    mapping, raw = sdn_header(lines[:at])
    _sdn_standard_names(variables, mapping)
    return text_report(sample, variables, complete=True, metadata_raw=raw)


_MEDATLAS_PARAM = re.compile(r"^\*(\S{2,8})\s+(.*?)\s*(?:\(([^()]*)\))?\s*def\.=")
_MEDATLAS_CRUISE = re.compile(r"^\*(\S+)\s+(.*?)\s{2,}(\S{4})\s+(.*?)\s*$")  # *id name  platform-code platform
_MEDATLAS_PERIOD = re.compile(r"^(\d{2})/(\d{2})/(\d{4})-(\d{2})/(\d{2})/(\d{4})\s*(.*?)\s*$")


def _medatlas_cruise_header(lines: list) -> dict:
    """Raw values of the cruise header (the lines before the first station header '*<id> Data Type=')."""
    raw = {}
    for i, ln in enumerate(lines[:12]):
        s = ln.rstrip()
        if i > 0 and s.startswith("*"):
            break  # first station
        m = _MEDATLAS_CRUISE.match(s) if i == 0 else None
        if m:
            raw.update(cruise_id=m.group(1), cruise_name=m.group(2), platform_code=m.group(3), platform=m.group(4))
            continue
        m = _MEDATLAS_PERIOD.match(s)
        if m:
            raw["period"] = f"{m.group(3)}-{m.group(2)}-{m.group(1)}/{m.group(6)}-{m.group(5)}-{m.group(4)}"
            if m.group(7):
                raw["region"] = m.group(7)
        elif "Project=" in s:
            pi, _, project = s.partition("Project=")
            raw["chief_scientist"], raw["project"] = pi.strip(), project.strip()
        elif s.startswith("Regional Archiving="):
            for key, value in re.findall(r"(Regional Archiving|Availability)=\s*(\S*)", s):
                raw[key] = value
        elif s.startswith("Data Type="):
            raw["data_types"] = (raw["data_types"] + "\n" if "data_types" in raw else "") + s
        elif re.match(r"^\S{2,4} \S", s) and "institute" not in raw:
            raw["institute"] = s.split(None, 1)[1].strip()  # "35 IFREMER Toulon": code and name
    return {k: v for k, v in raw.items() if v}


@extractor("medatlas", mimes=("text/x-medatlas",))
def medatlas(sample):
    """SeaDataNet MEDATLAS: parameter lines '*CODE LONG NAME (unit) def.=...' after '*NB PARAMETERS=', P01 terms of
    the SDN_parameter_mapping as standard_name; metadata from the cruise header (chief scientist, institute, project,
    platform, period, region)."""
    lines = sample.head_lines()
    if not lines:
        return None
    variables = []
    for ln in lines:
        m = _MEDATLAS_PARAM.match(ln)
        if m:
            unit = (m.group(3) or "").strip() or None
            variables.append(DataVariable(m.group(1), m.group(2).strip() or None, unit=unit))
    if not variables:
        return None
    mapping, raw = sdn_header(lines)
    _sdn_standard_names(variables, mapping)
    cruise = _medatlas_cruise_header(lines)
    meta = {
        "creator": [cruise.get("chief_scientist")],
        "creator_affiliation": cruise.get("institute"),
        "project": cruise.get("project"),
        "source": cruise.get("platform"),
        "coverage_temporal": cruise.get("period"),
        "coverage_spatial": [cruise.get("region")],
    }
    return text_report(sample, variables, metadata=meta, metadata_raw={**cruise, **raw})


# --- Well logs and geotechnics ---------------------------------------------------------------------------------------
_LAS_LINE = re.compile(r"^\s*([^.\s][^.]*?)\s*\.(\S*)\s*(.*)$")


_LAS_WELL_PLACE = ("WELL", "FLD", "LOC", "PROV", "STAT", "CNTY", "CTRY")


@extractor("log-ascii-standard", puids=("fmt/389", "fmt/390", "fmt/391"))
def log_ascii(sample):
    """Log ASCII Standard (LAS 1.2, 2.0, 3.0): curves of the ~C (~Curve) section, LAS 3 also ~..._Definition sections.
    Line: MNEM.UNIT  value : description. Metadata from ~W (~Well): COMP, SRVC, DATE, WELL, FLD, LOC, ..."""
    lines = sample.head_lines()
    if not lines:
        return None
    variables, section, raw, las12 = [], "", {}, False
    for ln in lines:
        s = ln.strip()
        if s.startswith("~"):
            section = s[1:].split()[0].upper() if len(s) > 1 else ""
            if section.startswith("A"):
                break
            continue
        if not s or s.startswith("#"):
            continue
        m = _LAS_LINE.match(ln)
        if not m:
            continue
        mnem, rest = m.group(1).strip(), m.group(3)
        value, _, desc = rest.rpartition(":") if ":" in rest else (rest, "", "")
        value, desc = value.strip(), desc.strip()
        if section.startswith("V") and mnem.upper() == "VERS":
            las12 = value.startswith("1.")
        elif section.startswith("W"):
            # LAS 1.2 keeps the value of some well lines in the description ("COMP. : ANY OIL COMPANY")
            raw[mnem.upper()] = desc if las12 and not value else value
        elif section.startswith("C") or section.endswith("_DEFINITION"):
            desc = re.sub(r"^\d+\s+", "", desc)  # curve number in front of the description (LAS 2 examples)
            variables.append(DataVariable(mnem, desc or None, unit=m.group(2) or None))
    if not variables:
        return None
    meta = {
        "creator": [raw.get("COMP")],
        "contributor": [raw.get("SRVC")],
        "created_date": parse_date(raw.get("DATE")),
        "coverage_spatial": [raw.get(k) for k in _LAS_WELL_PLACE],
    }
    return text_report(sample, variables, complete=True, metadata=meta, metadata_raw=raw)


_AGS_ADMIN_GROUPS = {"PROJ", "TRAN", "ABBR", "DICT", "FILE", "TYPE", "UNIT"}


@extractor("ags", puids=("fmt/1649",))
def ags(sample):
    """AGS 4 (and AGS 3): HEADING rows of the data groups with the units of the UNIT row; administrative groups
    (PROJ, TRAN, ABBR, DICT, FILE, TYPE, UNIT) are left out. Metadata from the first data row of PROJ and TRAN."""
    lines = sample.head_lines()
    if not lines:
        return None
    variables, group, added, headings, raw = [], None, [], [], {}
    for row in _csv_rows(lines):
        if not row:
            continue
        tag = row[0].strip()
        if tag == "GROUP" and len(row) > 1:  # AGS 4: "GROUP","SAMP"
            group, added, headings = row[1].strip(), [], []
        elif tag.startswith("**"):  # AGS 3: "**SAMP"
            group, added, headings = tag[2:], [], []
        elif tag == "HEADING" or tag.startswith("*"):  # AGS 4: "HEADING",...; AGS 3: "*LOCA_ID",...
            cells = row[1:] if tag == "HEADING" else row
            headings = [h.strip().lstrip("*") for h in cells]
            added = []
            if group not in _AGS_ADMIN_GROUPS:
                added = [DataVariable(h) for h in headings if h]
                variables.extend(added)
        elif tag in ("UNIT", "<UNITS>"):  # units of the headings just read
            units = row[1:] if tag == "UNIT" else ["", *row[1:]]  # AGS 3: <UNITS> stands in the first column
            for v, u in zip(added, units):
                v.unit = u.strip() or None
            added = []
        elif group in ("PROJ", "TRAN") and headings and tag not in ("TYPE", "<CONT>"):
            values = row[1:] if tag == "DATA" else row
            for h, v in zip(headings, values):
                if h and h not in raw:
                    raw[h] = v.strip()
    if not variables and not raw:
        return None
    meta = {
        "title": raw.get("PROJ_NAME"),
        "coverage_spatial": [raw.get("PROJ_LOC")],
        "creator": [raw.get("TRAN_PROD")],
        "contributor": [raw.get("PROJ_CONT"), raw.get("PROJ_ENG")],
        "created_date": parse_date(raw.get("TRAN_DATE")),
    }
    return text_report(sample, variables, metadata=meta, metadata_raw=raw)


# --- Omics tables --------------------------------------------------------------------------------------------------
@extractor("mztab", mimes=("text/x-mztab", "text/x-mztab-m"))
def mztab(sample):
    """mzTab 1.0 and mzTab-M 2.0: columns of the section header lines (PRH, PEH, PSH, SMH, SFH, SEH).
    Brackets are indices here ('best_search_engine_score[1]'), not units."""
    lines = sample.head_lines()
    if not lines:
        return None
    labels, raw = [], {}
    for ln in lines:
        prefix, _, rest = ln.partition("\t")
        if len(prefix) == 3 and prefix.endswith("H") and prefix != "MTH":
            labels.extend(rest.split("\t"))
        elif prefix == "MTD":
            key, _, value = rest.partition("\t")
            raw.setdefault(key.strip(), value.strip())
    if not labels:
        return None
    meta = {
        "title": raw.get("title"),
        "summary": raw.get("description"),
        "object_identifier": raw.get("mzTab-ID"),
        "creator": [v for k, v in raw.items() if re.fullmatch(r"contact\[\d+\]-name", k)],
        "creator_affiliation": "; ".join(
            dict.fromkeys(v for k, v in raw.items() if re.fullmatch(r"contact\[\d+\]-affiliation", k))
        ),
        "contact": "; ".join(v for k, v in raw.items() if re.fullmatch(r"contact\[\d+\]-email", k)),
        "software": "; ".join(_cv_name(v) for k, v in raw.items() if re.fullmatch(r"software\[\d+\]", k)),
    }
    return text_report(sample, variables_from_labels(labels, units=False), metadata=meta, metadata_raw=raw)


def _cv_name(value: str) -> str:
    """'[MS, MS:1001207, Mascot, 2.3]' -> 'Mascot 2.3' (name and value of a controlled vocabulary parameter)."""
    v = value.strip()
    if v.startswith("[") and v.endswith("]"):
        parts = [p.strip() for p in v[1:-1].split(",")]
        if len(parts) >= 3:
            return " ".join(p for p in parts[2:] if p)
    return v


@extractor("gct", mimes=("text/x-gct",))
def gct(sample):
    """GCT 1.2 / 1.3: version line, dimension line, then the column header (Name, Description, samples)."""
    lines = sample.head_lines()
    if not lines or len(lines) < 3 or not lines[0].startswith("#1."):
        return None
    return text_report(sample, variables_from_labels(lines[2].split("\t"), units=False), complete=True)


@extractor("mwtab", mimes=("text/x-mwtab",))
def mwtab(sample):
    """mwTab (text): metabolite names of the *_METABOLITE_DATA / NMR_BINNED_DATA blocks with their unit, else the
    names of the METABOLITES block."""
    lines = sample.head_lines()
    if not lines or lines[0].lstrip().startswith("{"):
        return None  # JSON variant: plain text
    variables, units, block = [], {}, None
    names_block, raw = [], {}
    if lines[0].startswith("#METABOLOMICS WORKBENCH"):
        raw.update(re.findall(r"(\w+_ID):(\S+)", lines[0]))
    for ln in lines:
        key, _, value = ln.partition("\t")
        key = key.strip()
        if block is None and (key.startswith(("PR:", "ST:")) or key == "CREATED_ON") and value.strip():
            raw[key] = (raw[key] + " " if key in raw else "") + value.strip()  # long texts span several lines
        if key.endswith(":UNITS"):
            units[key[: -len(":UNITS")]] = value.strip()
        elif key.endswith("_START"):
            block = key[: -len("_START")]
        elif key.endswith("_END"):
            block = None
        elif block and key and key not in ("Samples", "Factors", "metabolite_name", "Bin range(ppm)"):
            if block.endswith("_DATA"):
                variables.append(DataVariable(key, unit=units.get(block) or None))
            elif block == "METABOLITES":
                names_block.append(DataVariable(key))
    variables = variables or names_block
    if not variables and not raw:
        return None

    def person(prefix):
        last, first = raw.get(prefix + "LAST_NAME"), raw.get(prefix + "FIRST_NAME")
        return ", ".join(p for p in (last, first) if p) or None

    meta = {
        "title": raw.get("ST:STUDY_TITLE") or raw.get("PR:PROJECT_TITLE"),
        "summary": raw.get("ST:STUDY_SUMMARY") or raw.get("PR:PROJECT_SUMMARY"),
        "creator": [person("ST:") or person("PR:")],
        "creator_affiliation": raw.get("ST:INSTITUTE") or raw.get("PR:INSTITUTE"),
        "contact": raw.get("ST:EMAIL") or raw.get("PR:EMAIL"),
        "project": raw.get("PR:PROJECT_TITLE"),
        "object_identifier": raw.get("STUDY_ID"),
        "created_date": parse_date(raw.get("CREATED_ON")),
    }
    return text_report(sample, variables, metadata=meta, metadata_raw=raw)


# --- Instrument / analysis software text ---------------------------------------------------------------------------
@extractor("axon-text", mimes=("biosig/atf",))
def axon_text(sample):
    """Axon Text Format: 'ATF<TAB>version', '<n optional records><TAB><n columns>', n records, then the quoted
    column titles 'Name (unit)'."""
    lines = sample.head_lines()
    if not lines or len(lines) < 3 or not lines[0].startswith("ATF"):
        return None
    parts = lines[1].split()
    if not parts or not parts[0].isdigit():
        return None
    at = 2 + int(parts[0])
    if at >= len(lines):
        return None
    labels = _csv_rows([lines[at]], "\t")[0]
    raw = {}
    for rec in lines[2:at]:  # optional records "Key=Value"
        key, sep, value = rec.strip().strip('"').partition("=")
        if sep and key.strip():
            raw[key.strip()] = value.strip()
    meta = {"summary": raw.get("Comment")}
    return text_report(
        sample, variables_from_labels(labels, parentheses=True), complete=True, metadata=meta, metadata_raw=raw
    )


_ITX_WAVES = re.compile(r"^WAVES(\S*)\s+(.+)$")
_ITX_NAME = re.compile(r"'[^']*'|[^\s,']+")
_ITX_SCALE = re.compile(r'^X\s+SetScale\s+d\s+[^,]+,[^,]+,\s*"([^"]*)"\s*,\s*(\S+)')


@extractor("igor-text", mimes=("biosig/igorpro",))
def igor_text(sample):
    """Igor Pro text (ITX): wave names of the WAVES lines, units from 'X SetScale d min,max,"unit", wave'."""
    text = sample.all_text()
    if text is None:
        return None
    variables, by_name = [], {}
    for ln in text.splitlines():
        s = ln.strip()
        m = _ITX_WAVES.match(s)
        if m:
            for nm in _ITX_NAME.findall(m.group(2)):
                v = DataVariable(nm.strip("'"))
                variables.append(v)
                by_name.setdefault(v.name, v)
            continue
        m = _ITX_SCALE.match(s)
        if m and m.group(2).strip("'") in by_name and m.group(1):
            by_name[m.group(2).strip("'")].unit = m.group(1)
    return text_report(sample, variables) if variables else None


def _sylk_fields(line: str) -> list:
    return line.replace(";;", "\0").split(";")


@extractor("sylk", puids=("x-fmt/106",))
def sylk(sample):
    """SYLK: the text cells (K"...") of the first row that has any."""
    lines = sample.head_lines()
    if not lines or not lines[0].startswith("ID;"):
        return None
    y = x = 0
    rows = {}
    for ln in lines:
        fields = _sylk_fields(ln)
        if fields[0] not in ("C", "F"):
            continue
        value = None
        for f in fields[1:]:
            if f[:1] == "Y" and f[1:].isdigit():
                y = int(f[1:])
            elif f[:1] == "X" and f[1:].isdigit():
                x = int(f[1:])
            elif f[:1] == "K" and fields[0] == "C":
                value = f[1:].replace("\0", ";")
        if value is not None:
            rows.setdefault(y, {})[x] = value
    for y in sorted(rows):
        cells = [rows[y][x] for x in sorted(rows[y])]
        texts = [c[1:-1] if c.startswith('"') and c.endswith('"') else None for c in cells]
        if any(texts):
            return text_report(sample, variables_from_labels(t for t in texts if t))
    return None


def _dif_string(s: str) -> str:
    s = s.strip()
    return s[1:-1].replace('""', '"') if len(s) >= 2 and s[0] == s[-1] == '"' else s


@extractor("dif", puids=("x-fmt/41", "x-fmt/368"))
def dif(sample):
    """Data Interchange Format: LABEL items of the header if present, else the string cells of the first tuple."""
    lines = [ln.strip() for ln in (sample.head_lines() or [])]
    if not lines or lines[0] != "TABLE":
        return None
    labels, i, raw = [], 0, {}
    while i + 2 < len(lines) and lines[i] != "DATA":  # header items: TOPIC / "vector,value" / "string"
        if lines[i] == "LABEL":
            labels.append(_dif_string(lines[i + 2]))
        elif lines[i] == "TABLE" and _dif_string(lines[i + 2]):
            raw["TABLE"] = _dif_string(lines[i + 2])  # title of the table
        i += 3
    if not labels:
        i += 3  # skip DATA 0,0 ""
        while i + 1 < len(lines) and lines[i] != "-1,0":
            i += 1
        if i + 1 < len(lines) and lines[i + 1] == "BOT":
            i += 2
            while i + 1 < len(lines) and not lines[i].startswith("-1,"):
                if lines[i].startswith("1,"):
                    labels.append(_dif_string(lines[i + 1]))
                elif lines[i].startswith("0,"):
                    labels = []  # a number in the first row: no header row
                    break
                i += 2
    if not labels and not raw:
        return None
    meta = {"title": raw.get("TABLE")}
    return text_report(sample, variables_from_labels(labels), metadata=meta, metadata_raw=raw)


@extractor("ndjson", mimes=("application/x-ndjson",))
def ndjson(sample):
    """Newline-delimited JSON: top-level keys of the objects in the head, in order of appearance."""
    lines = sample.head_lines()
    if lines is None:
        return None
    keys = []
    for ln in lines[:1000]:
        ln = ln.strip()
        if not ln:
            continue
        try:
            obj = json.loads(ln)
        except ValueError:
            continue
        if isinstance(obj, dict):
            keys.extend(k for k in obj if k not in keys)
    return text_report(sample, variables_from_labels(keys, units=False)) if keys else None
