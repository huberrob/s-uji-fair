"""Stage 2: text formats whose header names the observed quantities (GNSS, seismology, WMO)."""

from __future__ import annotations

import re

from .base import DataVariable, extractor, iso_date, parse_date
from .text import text_report


def _label(line: str) -> str:
    """Header label of RINEX-style lines (columns 61-80)."""
    return line[60:].strip() if len(line) > 60 else ""


def rinex_style_metadata(lines: list) -> tuple:
    """(metadata, metadata_raw) of a header with labels in columns 61-80 (RINEX, IONEX, ANTEX):
    PGM / RUN BY / DATE, OBSERVER / AGENCY, MARKER NAME, DESCRIPTION, COMMENT."""
    raw = {}
    for ln in lines:
        label = _label(ln)
        if label == "END OF HEADER":
            break
        if label in (
            "PGM / RUN BY / DATE",
            "OBSERVER / AGENCY",
            "MARKER NAME",
            "MARKER NUMBER",
            "DESCRIPTION",
            "COMMENT",
            "REC # / TYPE / VERS",
            "ANT # / TYPE",
        ):
            value = ln[:60].rstrip()
            raw[label] = (raw[label] + "\n" if label in raw else "") + value.strip()
    meta = {}
    pgm = raw.get("PGM / RUN BY / DATE", "").split("\n")[0]
    if pgm:
        line = next(ln for ln in lines if _label(ln) == "PGM / RUN BY / DATE")
        meta["software"] = line[0:20].strip()
        meta["creator"] = [line[20:40].strip()]
        meta["created_date"] = parse_date(line[40:60])
    if "OBSERVER / AGENCY" in raw:
        line = next(ln for ln in lines if _label(ln) == "OBSERVER / AGENCY")
        meta["contributor"] = [line[0:20].strip()]
        meta["creator_affiliation"] = line[20:60].strip()
    if "MARKER NAME" in raw:
        meta["coverage_spatial"] = [raw["MARKER NAME"].split("\n")[0]]
    if "DESCRIPTION" in raw:
        meta["summary"] = raw["DESCRIPTION"].replace("\n", " ")
    return meta, raw


@extractor("rinex", mimes=("application/x-rinex", "application/x-crinex"), puids=("fmt/2109", "fmt/2110"))
def rinex(sample):
    """RINEX 2/3/4 and Compact RINEX: observation codes of '# / TYPES OF OBSERV' (v2 observation and meteorological
    files), 'SYS / # / OBS TYPES' (v3/v4) and '# / TYPES OF DATA' (clock files)."""
    lines = sample.head_lines()
    if not lines:
        return None
    variables, end = [], False
    for ln in lines:
        label = _label(ln)
        if label == "END OF HEADER":
            end = True
            break
        if label in ("# / TYPES OF OBSERV", "# / TYPES OF DATA"):
            codes = [t for t in ln[:60].split() if not t.isdigit()]
        elif label == "SYS / # / OBS TYPES":
            codes = [t for t in ln[7:60].split() if not t.isdigit()]
        else:
            continue
        variables.extend(DataVariable(c) for c in codes)
    meta, raw = rinex_style_metadata(lines)
    if not variables and not raw:
        return None
    return text_report(sample, variables, complete=end, metadata=meta, metadata_raw=raw)


def _sinex_fields(header: str) -> list:
    """(name, start, end) of the columns of a SINEX block from its '*' header line."""
    starts = [m.start() for m in re.finditer(r"\S+", header)]
    names = header.split()
    out = []
    for k, (name, a) in enumerate(zip(names, starts)):
        b = starts[k + 1] if k + 1 < len(starts) else None
        out.append((name.strip("*_").upper(), a, b))
    return out


def _sinex_cols(line: str, fields: list) -> dict:
    return {name: line[a:b].strip() for name, a, b in fields}


@extractor("sinex", mimes=("text/x-sinex", "text/x-sinex-bias", "text/x-sinex-troposphere"))
def sinex(sample):
    """SINEX, Bias-SINEX and Troposphere SINEX: parameter types (with unit) of SOLUTION/ESTIMATE and
    SOLUTION/APRIORI, bias types and observation codes of BIAS/SOLUTION, the columns of TROP/SOLUTION."""
    text = sample.all_text()
    if text is None:
        return None
    variables, block, fields = [], None, None
    lines = text.splitlines()
    meta, raw = _sinex_metadata(lines)
    for ln in lines:
        if ln.startswith("+"):
            block, fields = ln[1:].strip().upper(), None
            continue
        if ln.startswith("-"):
            block = fields = None
            continue
        if block is None:
            continue
        if ln.startswith("*"):
            if fields is None:
                fields = _sinex_fields(ln)
                if block == "TROP/SOLUTION":
                    skip = {"SITE", "EPOCH", "STDDEV", "STDEV"}
                    variables.extend(DataVariable(n, SINEX_TYPES.get(n)) for n, _, _ in fields if n and n not in skip)
            continue
        if fields is None or not ln.strip():
            continue
        cols = _sinex_cols(ln, fields)
        if block in ("SOLUTION/ESTIMATE", "SOLUTION/APRIORI") and cols.get("TYPE"):
            variables.append(
                DataVariable(cols["TYPE"], SINEX_TYPES.get(cols["TYPE"]), unit=_sinex_unit(cols.get("UNIT")))
            )
        elif block == "BIAS/SOLUTION" and cols.get("BIAS"):
            obs = "-".join(o for o in (cols.get("OBS1"), cols.get("OBS2")) if o)
            bias = cols["BIAS"]
            long_name = f"{_BIAS_TYPES[bias]} {obs}" if bias in _BIAS_TYPES and obs else None
            variables.append(DataVariable(f"{bias} {obs}".strip(), long_name, unit=_sinex_unit(cols.get("UNIT"))))
    if not variables and not raw:
        return None
    return text_report(sample, variables, metadata=meta, metadata_raw=raw)


def _sinex_epoch(value: str):
    """SINEX epoch YY:DOY:SSSSS (or YYYY:DOY:SSSSS) -> ISO 8601 date and time."""
    import datetime

    m = re.fullmatch(r"(\d{2}|\d{4}):(\d{3}):(\d{5})", value.strip())
    if not m or m.group(2) == "000":
        return None
    year = int(iso_date(m.group(1)))
    start = datetime.datetime(year, 1, 1, tzinfo=datetime.timezone.utc)
    t = start + datetime.timedelta(days=int(m.group(2)) - 1, seconds=int(m.group(3)))
    return t.strftime("%Y-%m-%dT%H:%M:%S")


# FILE/REFERENCE (SINEX 2.02): DESCRIPTION = organisation(s) gathering/altering the file, OUTPUT = description of
# the file contents, CONTACT, SOFTWARE, HARDWARE, INPUT = brief description of the input
_SINEX_REF = {"DESCRIPTION": "creator_affiliation", "OUTPUT": "summary", "SOFTWARE": "software", "CONTACT": "contact"}

# Parameter types of SOLUTION/ESTIMATE (SINEX 2.02 and Troposphere SINEX) with a long name
SINEX_TYPES = {
    "STAX": "station X coordinate", "STAY": "station Y coordinate", "STAZ": "station Z coordinate",
    "VELX": "station X velocity", "VELY": "station Y velocity", "VELZ": "station Z velocity",
    "XGC": "geocenter X coordinate", "YGC": "geocenter Y coordinate", "ZGC": "geocenter Z coordinate",
    "LOD": "length of day", "UT": "delta time UT1-UTC", "XPO": "X polar motion", "YPO": "Y polar motion",
    "XPOR": "X polar motion rate", "YPOR": "Y polar motion rate", "NUT_LN": "nutation correction in longitude",
    "NUT_OB": "nutation correction in obliquity", "NUT_X": "nutation correction X", "NUT_Y": "nutation correction Y",
    "CN": "spherical harmonic cosine coefficient", "SN": "spherical harmonic sine coefficient",
    "TROTOT": "total zenith path delay", "TROWET": "wet zenith path delay", "TRODRY": "dry zenith path delay",
    "TGNTOT": "total north gradient", "TGETOT": "total east gradient",
}  # fmt: skip


_SINEX_META_BLOCKS = (
    "FILE/REFERENCE",
    "FILE/COMMENT",
    "INPUT/ACKNOWLEDGMENTS",
    "SOLUTION/STATISTICS",
    "BIAS/DESCRIPTION",
)
_BIAS_TYPES = {"OSB": "observable-specific signal bias", "DSB": "differential signal bias"}


def _sinex_unit(value):
    """SINEX units; '-', '--', '----' are placeholders for 'none'."""
    value = (value or "").strip()
    return None if not value or set(value) == {"-"} else value


def _sinex_metadata(lines: list) -> tuple:
    """First line '%=SNX 2.02 AGY YY:DOY:SSSSS DAT YY:DOY:SSSSS YY:DOY:SSSSS ...' (also %=BIA, %=TRO) and the
    +FILE/REFERENCE block (DESCRIPTION, OUTPUT, CONTACT, SOFTWARE, HARDWARE, INPUT); +FILE/COMMENT,
    +INPUT/ACKNOWLEDGMENTS, +SOLUTION/STATISTICS and +BIAS/DESCRIPTION go to metadata_raw."""
    meta, raw = {}, {}
    if lines and lines[0].startswith("%="):
        parts = lines[0].split()
        names = ("format", "version", "agency", "creation_time", "data_agency", "start", "end")
        raw.update({k: v for k, v in zip(names, parts) if k != "format"})
        meta["creator"] = [raw.get("agency")]
        meta["created_date"] = _sinex_epoch(raw.get("creation_time", ""))
        start, end = _sinex_epoch(raw.get("start", "")), _sinex_epoch(raw.get("end", ""))
        if start:
            meta["coverage_temporal"] = start + ("/" + end if end else "")
    block = None
    for ln in lines:
        if ln.startswith("+"):
            block = ln[1:].strip().upper()
            if block not in _SINEX_META_BLOCKS:
                if block.startswith(("SOLUTION/", "BIAS/SOLUTION", "TROP/SOLUTION")):
                    break  # the large data blocks follow
                block = None
            continue
        if ln.startswith("-"):
            block = None
            continue
        if block is None or not ln.startswith(" "):
            continue
        if block == "FILE/REFERENCE":
            key, value = ln[1:19].strip(), ln[19:].strip()
            if key:
                raw[key] = (raw[key] + "\n" if key in raw else "") + value
        elif block in ("FILE/COMMENT", "INPUT/ACKNOWLEDGMENTS"):
            raw[block] = (raw[block] + "\n" if block in raw else "") + ln[1:].rstrip()
        elif block == "BIAS/DESCRIPTION":  # KEYWORD (columns 2-40) VALUE(S)
            key, value = ln[1:40].strip(), ln[40:].strip()
            if key:
                raw[key] = (raw[key] + "\n" if key in raw else "") + value
        elif block == "SOLUTION/STATISTICS":
            key, value = ln[1:31].strip(), ln[31:].strip()
            if key:
                raw[key] = value
    for key, target in _SINEX_REF.items():
        if target and key in raw:
            meta[target] = raw[key].replace("\n", " ")
    return meta, raw


_IONEX_MAPS = {"TEC": ("total electron content", "TECU"), "RMS": ("RMS of TEC", "TECU"), "HEIGHT": ("height", "km")}


@extractor("ionex", mimes=("application/x-ionex",))
def ionex(sample):
    """IONEX: the kinds of maps in the file (START OF TEC / RMS / HEIGHT MAP), in head and tail."""
    text = sample.all_text()
    if text is None:
        return None
    found = []
    for ln in text.splitlines():
        label = _label(ln)
        if label.startswith("START OF ") and label.endswith(" MAP"):
            kind = label[len("START OF ") : -len(" MAP")]
            if kind not in found:
                found.append(kind)
    variables = []
    for k in found:
        long_name, unit = _IONEX_MAPS.get(k, (None, None))
        variables.append(DataVariable(k, long_name, unit=unit))
    meta, raw = rinex_style_metadata(text.splitlines())
    if not variables and not raw:
        return None
    return text_report(sample, variables, metadata=meta, metadata_raw=raw)


_SP3_POS = [
    ("x", "satellite position x", "km"),
    ("y", "satellite position y", "km"),
    ("z", "satellite position z", "km"),
]
_SP3_POS += [("clock", "satellite clock correction", "microsecond")]
_SP3_VEL = [
    ("vx", "satellite velocity x", "dm/s"),
    ("vy", "satellite velocity y", "dm/s"),
    ("vz", "satellite velocity z", "dm/s"),
]
_SP3_VEL += [("clock-rate", "satellite clock rate of change", "10**-4 microsecond/s")]


@extractor("sp3", mimes=("application/x-sp3",))
def sp3(sample):
    """SP3 a-d: positions and clocks ('P'), with velocities and clock rates ('V' in the first line)."""
    lines = sample.head_lines()
    if not lines or not lines[0].startswith("#") or len(lines[0]) < 3:
        return None
    flag = lines[0][2]
    if flag not in "PV":
        return None
    items = _SP3_POS + (_SP3_VEL if flag == "V" else [])
    first = lines[0]
    raw = {
        "version": first[1],
        "start": first[3:31].strip(),
        "data_used": first[40:46].strip(),
        "coordinate_system": first[46:52].strip(),
        "orbit_type": first[52:56].strip(),
        "agency": first[56:60].strip(),
    }
    comments = [ln[3:].strip() for ln in lines[:40] if ln.startswith("/*") and ln[3:].strip()]
    if comments:
        raw["comment"] = "\n".join(comments)
    start = raw["start"].split()
    meta = {"creator": [raw["agency"]], "coverage_temporal": iso_date(*start[:6]) if len(start) >= 6 else None}
    return text_report(
        sample, [DataVariable(n, ln, unit=u) for n, ln, u in items], complete=True, metadata=meta, metadata_raw=raw
    )


@extractor("antex", mimes=("application/x-antex",))
def antex(sample):
    """ANTEX: phase centre offsets (NORTH / EAST / UP) and variations (NOAZI, azimuth dependent) per frequency."""
    text = sample.all_text()
    if text is None:
        return None
    variables, freq = [], None
    for ln in text.splitlines():
        label = _label(ln)
        if label == "START OF FREQUENCY":
            freq = ln[3:6].strip()
        elif label == "END OF FREQUENCY":
            freq = None
        elif freq and label == "NORTH / EAST / UP":
            variables += [
                DataVariable(f"{freq} {c}", f"phase centre offset {c.lower()}", unit="mm")
                for c in ("NORTH", "EAST", "UP")
            ]
        elif freq and ln[3:8] == "NOAZI":
            variables.append(DataVariable(f"{freq} NOAZI", "phase centre variation, not azimuth dependent", unit="mm"))
    meta, raw = rinex_style_metadata(text.splitlines())
    return text_report(sample, variables, metadata=meta, metadata_raw=raw) if variables else None


@extractor("gse2", mimes=("application/x-gse2",))
def gse2(sample):
    """GSE2 waveforms: station.channel of every WID2 line (station columns 30-34, channel 36-38)."""
    text = sample.all_text()
    if text is None:
        return None
    variables = []
    for ln in text.splitlines():
        if ln.startswith("WID2") and len(ln) >= 38:
            sta, cha = ln[29:34].strip(), ln[35:38].strip()
            if sta and cha:
                variables.append(DataVariable(f"{sta}.{cha}", f"station {sta} channel {cha}"))
    return text_report(sample, variables) if variables else None


_CREX_DESCRIPTOR = re.compile(r"^[BD]\d{5}$")


@extractor("crex", mimes=("application/x-crex",))
def crex(sample):
    """WMO CREX: element (B) and sequence (D) descriptors of section 1. Their names need the WMO tables, which are
    not shipped, so the codes are the variable names."""
    text = sample.head_text()
    if text is None or not text.lstrip().startswith("CREX++"):
        return None
    section1 = text.lstrip()[len("CREX++") :].split("++", 1)[0]
    codes = [t for t in section1.split() if _CREX_DESCRIPTOR.match(t)]
    return text_report(sample, [DataVariable(c) for c in codes], complete=True) if codes else None
