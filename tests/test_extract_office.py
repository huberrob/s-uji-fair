"""Content extraction of Excel workbooks (OOXML, BIFF8, BIFF5, SpreadsheetML), GraphPad Prism XML and statistics
files (Stata, SPSS sav/zsav/por, SAS XPORT, SAS7BDAT). The inputs are generated here; with pyreadstat installed the
statistics files are also written by ReadStat."""

import io
import struct
import zipfile

import pytest
from office_writers import (
    compound_file,
    filetime,
    property_set,
    workbook_biff5,
    workbook_biff8,
)

from s_uji import FileMatcher
from s_uji.extract import extract_content, registered_extractors
from s_uji.extract.ole2 import CompoundFile, Missing


@pytest.fixture(scope="module")
def fm():
    return FileMatcher.cached()


def run(fm, data, name=None):
    record = fm.identify(data, name)
    return record, extract_content(record, data)


def mime_of(record):
    return record["identifiers"][0]["value"] if record["identifiers"] else None


def zip_bytes(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in members.items():
            z.writestr(name, content)
    return buf.getvalue()


# --- OOXML ----------------------------------------------------------------------------------------------------------
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def xlsx(sheets, strings, core=True):
    """sheets: [(name, xml of sheetData rows)]."""
    ct = (
        '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        + "".join(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for i in range(1, len(sheets) + 1)
        )
        + "</Types>"
    )
    rels = (
        f'<?xml version="1.0"?><Relationships xmlns="{PKG_REL}">'
        f'<Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/'
        'core-properties" Target="docProps/core.xml"/>'
        f'<Relationship Id="rId3" Type="{REL}/extended-properties" Target="docProps/app.xml"/></Relationships>'
    )
    wb = f'<?xml version="1.0"?><workbook xmlns="{MAIN}" xmlns:r="{REL}"><sheets>' + "".join(
        f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>' for i, (name, _) in enumerate(sheets, 1)
    )
    wb += "</sheets></workbook>"
    wb_rels = f'<?xml version="1.0"?><Relationships xmlns="{PKG_REL}">' + "".join(
        f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, len(sheets) + 1)
    )
    wb_rels += f'<Relationship Id="rIdS" Type="{REL}/sharedStrings" Target="/xl/sharedStrings.xml"/></Relationships>'
    sst = f'<?xml version="1.0"?><sst xmlns="{MAIN}">' + "".join(
        f"<si><t>{s}</t></si>"
        if "|" not in s
        else "<si>" + "".join(f"<r><t>{p}</t></r>" for p in s.split("|")) + "</si>"
        for s in strings
    )
    sst += "</sst>"
    members = {
        "[Content_Types].xml": ct,
        "_rels/.rels": rels,
        "xl/workbook.xml": wb,
        "xl/_rels/workbook.xml.rels": wb_rels,
        "xl/sharedStrings.xml": sst,
    }
    for i, (_, rows) in enumerate(sheets, 1):
        members[f"xl/worksheets/sheet{i}.xml"] = (
            f'<?xml version="1.0"?><worksheet xmlns="{MAIN}"><sheetData>{rows}</sheetData></worksheet>'
        )
    if core:
        members["docProps/core.xml"] = (
            '<?xml version="1.0"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/'
            'metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            "<dc:title>CTD table</dc:title><dc:creator>Jane Doe</dc:creator>"
            "<cp:lastModifiedBy>John Smith</cp:lastModifiedBy><cp:keywords>CTD; temperature</cp:keywords>"
            "<dc:description>Temperature at station A.</dc:description>"
            '<dcterms:created xsi:type="dcterms:W3CDTF">2020-01-15T12:00:00Z</dcterms:created>'
            '<dcterms:modified xsi:type="dcterms:W3CDTF">2020-02-01T10:00:00Z</dcterms:modified>'
            "</cp:coreProperties>"
        )
        members["docProps/app.xml"] = (
            '<?xml version="1.0"?><Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/'
            'extended-properties"><Application>Microsoft Excel</Application><Company>Univ A</Company></Properties>'
        )
    return zip_bytes(members)


XLSX_SHEETS = [
    (
        "Data",
        (
            '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c><c r="D1" t="inlineStr">'
            '<is><t>Sal</t></is></c></row><row r="2"><c r="A2"><v>1</v></c><c r="C2"><v>12.5</v></c></row>'
        ),
    ),
    ("Numbers", '<row r="1"><c r="A1"><v>1</v></c><c r="B1"><v>2</v></c></row>'),
    (
        "Stations",
        '<row r="3"><c r="B3" t="s"><v>5</v></c><c r="C3" t="str"><f>"Lat"&amp;"itude"</f><v>Latitude</v></c></row>',
    ),
]
XLSX_STRINGS = ["Depth [m]", "Temp [°C]", "unused", "x", "y", "Station|name"]


def test_xlsx(fm):
    record, report = run(fm, xlsx(XLSX_SHEETS, XLSX_STRINGS))
    assert mime_of(record) == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert report.method == "ooxml-spreadsheet"
    assert [(v.name, v.unit) for v in report.variables] == [
        ("Depth", "m"),
        ("Temp", "°C"),
        ("Sal", None),
        ("Stationname", None),
        ("Latitude", None),
    ]
    assert report.metadata == {
        "title": "CTD table",
        "creator": ["Jane Doe"],
        "contributor": ["John Smith"],
        "created_date": "2020-01-15T12:00:00",
        "modified_date": "2020-02-01T10:00:00",
        "summary": "Temperature at station A.",
        "keywords": ["CTD", "temperature"],
        "creator_affiliation": "Univ A",
        "software": "Microsoft Excel",
    }
    assert report.complete


def test_xlsx_cut_shared_strings_missing(fm):
    rows = "".join(f'<row r="{r}"><c r="A{r}" t="s"><v>{r + 1}</v></c></row>' for r in range(2, 30000))
    strings = ["Depth [m]", "Temp [°C]"] + [f"value {i} with text" for i in range(30000)]
    data = xlsx([("Data", '<row r="1"><c r="A1" t="s"><v>0</v></c></row>' + rows)], strings)
    record = fm.identify(data)
    cut = data[:2000] + data[-3000:]
    report = extract_content(record, cut, size=len(data), head_len=2000)
    assert report.method == "ooxml-spreadsheet"
    assert not report.complete
    assert report.warnings


# --- Excel 97-2003 / 5.0 --------------------------------------------------------------------------------------------
SUMMARY = {2: "CTD table", 4: "Jane Doe", 5: "CTD, temperature", 8: "John Smith", 12: filetime(2020, 1, 15, 12)}


def xls(workbook: bytes, stream="Workbook", summary=SUMMARY):
    streams = {stream: workbook}
    if summary:
        streams["\x05SummaryInformation"] = property_set(summary)
    return compound_file(streams)


BIFF8_STRINGS = ["Depth [m]", "Temp [°C]", "Ψ angle [rad]", "comment " * 40]
BIFF8_SHEETS = {
    "Data": [(0, 0, "Depth [m]"), (0, 1, "Temp [°C]"), (0, 3, "Sal"), (1, 0, 1.0), (1, 1, 12.5), (40, 0, "late")],
    "Later": [(2, 1, ("formula", "Station")), (2, 2, "Ψ angle [rad]"), (3, 1, 5.0)],
    "Numbers": [(0, 0, 1.0), (0, 1, 2.0)],
}


@pytest.mark.parametrize("split_at", [0, 12, 17, 31])  # no CONTINUE, between strings, in a latin-1 / UTF-16 string
def test_xls_biff8(fm, split_at):
    workbook = workbook_biff8(BIFF8_SHEETS, BIFF8_STRINGS, split_at) + b"\x00" * 5000  # > mini stream cutoff
    record, report = run(fm, xls(workbook))
    assert report.method == "excel-biff", record
    assert [(v.name, v.unit) for v in report.variables] == [
        ("Depth", "m"),
        ("Temp", "°C"),
        ("Sal", None),
        ("Station", None),
        ("Ψ angle", "rad"),
    ]
    assert report.metadata == {
        "title": "CTD table",
        "creator": ["Jane Doe"],
        "contributor": ["John Smith"],
        "created_date": "2020-01-15T12:00:00",
        "keywords": ["CTD", "temperature"],
    }
    assert report.complete


def test_xls_biff5_small_stream(fm):
    sheets = {"Tabelle1": [(0, 0, "Tiefe [m]"), (0, 1, "Temperatur"), (1, 0, 1.0)]}
    data = xls(workbook_biff5(sheets), stream="Book", summary=None)
    cf = CompoundFile(data)
    assert cf.streams["Book"][1] < 4096  # read from the mini stream
    _, report = run(fm, data)
    assert report.method == "excel-biff"
    assert [(v.name, v.unit) for v in report.variables] == [("Tiefe", "m"), ("Temperatur", None)]


def test_xls_cut_in_the_middle(fm):
    filler = [(r, 0, float(r)) for r in range(1, 3000)]
    sheets = {"Data": [(0, 0, "Depth [m]"), *filler], "Later": [(0, 0, "Station")]}
    data = xls(workbook_biff8(sheets, ["Depth [m]"]))
    record = fm.identify(data)
    head = 20000
    report = extract_content(record, data[:head] + data[-4096:], size=len(data), head_len=head)
    assert report.method == "excel-biff"
    assert report.variable_names() == ["Depth"]
    assert not report.complete


def test_compound_file_reader_limits():
    with pytest.raises(Missing):
        CompoundFile(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100)
    data = compound_file({"A": b"x" * 5000, "B": b"small"})
    cf = CompoundFile(data)
    assert cf.open("A") == b"x" * 5000
    assert cf.open("B") == b"small"
    cut = CompoundFile(data[:1024], data[-2048:], len(data))
    with pytest.raises(Missing):
        cut.open("A")


# --- SpreadsheetML, GraphPad Prism ----------------------------------------------------------------------------------
SSML = """<?xml version="1.0"?>
<?mso-application progid="Excel.Sheet"?>
<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:o="urn:schemas-microsoft-com:office:office"
 xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">
 <DocumentProperties xmlns="urn:schemas-microsoft-com:office:office"><Title>CTD table</Title><Author>Jane Doe</Author>
  <Created>2020-01-15T12:00:00Z</Created><Company>Univ A</Company></DocumentProperties>
 <Worksheet ss:Name="Data"><Table>
  <Row><Cell><Data ss:Type="String">Depth [m]</Data></Cell><Cell ss:Index="3"><Data ss:Type="String">Temp</Data></Cell></Row>
  <Row><Cell><Data ss:Type="Number">1</Data></Cell></Row></Table></Worksheet>
 <Worksheet ss:Name="Empty"><Table/></Worksheet>
</Workbook>"""


def test_spreadsheetml_2003(fm):
    record, report = run(fm, SSML.encode())
    assert mime_of(record) == "application/vnd.ms-spreadsheetml"
    assert report.method == "spreadsheetml-2003"
    assert [(v.name, v.unit) for v in report.variables] == [("Depth", "m"), ("Temp", None)]
    assert report.metadata == {
        "title": "CTD table",
        "creator": ["Jane Doe"],
        "created_date": "2020-01-15T12:00:00",
        "creator_affiliation": "Univ A",
    }


PZFX = """<?xml version="1.0" encoding="UTF-8"?>
<GraphPadPrismFile xmlns="http://graphpad.com/prism/Prism.htm" PrismXMLVersion="5.00">
<Created><OriginalVersion CreatedByProgram="GraphPad Prism" CreatedByVersion="9.5.1" DateTime="2023-03-01T10:00:00+01:00"/>
</Created><InfoSequence><Ref ID="Info0"/></InfoSequence>
<Info ID="Info0"><Title>Project info 1</Title><Notes>Dose response of compound X.</Notes>
<Constant><Name>Experiment Date</Name><Value>2023-02-28</Value></Constant>
<Constant><Name>Project</Name><Value>Kinase screen</Value></Constant></Info>
<Table ID="Table0" XFormat="numbers" TableType="XY"><Title>Dose response</Title>
<XColumn><Title>log[Dose]</Title><Subcolumn><d>-9</d></Subcolumn></XColumn>
<YColumn Subcolumns="2"><Title>Control</Title><Subcolumn><d>1</d></Subcolumn></YColumn></Table>
<Table ID="Table1" TableType="OneWay"><Title>Groups</Title><YColumn><Title>WT</Title></YColumn></Table>
</GraphPadPrismFile>"""


def test_graphpad_prism_xml(fm):
    record, report = run(fm, PZFX.encode())
    assert mime_of(record) == "application/x-graphpad-prism-pzfx"
    assert report.variable_names() == ["Dose response.log[Dose]", "Dose response.Control", "Groups.WT"]
    assert report.metadata == {
        "title": "Project info 1",
        "created_date": "2023-03-01T10:00:00",
        "summary": "Dose response of compound X.",
        "project": "Kinase screen",
        "software": "GraphPad Prism 9.5.1",
    }
    assert report.metadata_raw["Experiment Date"] == "2023-02-28"


# --- Stata ------------------------------------------------------------------------------------------------------------
VARS = [("hhid", "Household ID"), ("income", "Monthly income (EUR)"), ("region", "Region name")]


def dta_114(order="<"):
    n = len(VARS)
    out = struct.pack(order + "BBBBHi", 114, 2 if order == "<" else 1, 1, 0, n, 3)
    out += b"Household survey 2019".ljust(81, b"\x00") + b"15 Jan 2020 10:30\x00"
    out += bytes([0xFD, 0xFF, 5])
    out += b"".join(name.encode().ljust(33, b"\x00") for name, _ in VARS)
    out += b"\x00" * 2 * (n + 1) + b"%9.0g".ljust(49, b"\x00") * n + b"\x00" * 33 * n
    out += b"".join(label.encode().ljust(81, b"\x00") for _, label in VARS)
    return out + b"\x00" * 5


def dta_118(notes=("Collected by Univ A",)):
    def tag(name, body=b""):
        return b"<" + name + b">" + body + b"</" + name + b">"

    label = "Haushaltsumfrage 2019 – Süd".encode()
    header = tag(b"release", b"118") + tag(b"byteorder", b"LSF") + tag(b"K", struct.pack("<H", len(VARS)))
    header += tag(b"N", struct.pack("<Q", 3)) + tag(b"label", struct.pack("<H", len(label)) + label)
    header += tag(b"timestamp", b"\x1115 Jan 2020 10:30")
    out = b"<stata_dta>" + tag(b"header", header) + tag(b"map", b"\x00" * 112)
    out += tag(b"variable_types", b"\x00" * 2 * len(VARS))
    out += tag(b"varnames", b"".join(n.encode().ljust(129, b"\x00") for n, _ in VARS))
    out += tag(b"sortlist", b"\x00" * 2 * (len(VARS) + 1))
    out += tag(b"formats", b"".join(b"%9.0g".ljust(57, b"\x00") for _ in VARS))
    out += tag(b"value_label_names", b"\x00" * 129 * len(VARS))
    out += tag(b"variable_labels", b"".join(lbl.encode().ljust(321, b"\x00") for _, lbl in VARS))
    chars = b""
    for i, note in enumerate(("1", *notes)):
        body = b"_dta".ljust(129, b"\x00") + f"note{i}".encode().ljust(129, b"\x00") + note.encode() + b"\x00"
        chars += b"<ch>" + struct.pack("<I", len(body)) + body + b"</ch>"
    out += tag(b"characteristics", chars) + tag(b"data", b"") + b"</stata_dta>"
    return out


@pytest.mark.parametrize("order", ["<", ">"])
def test_stata_114(fm, order):
    _, report = run(fm, dta_114(order))
    assert report.method == "stata-dta"
    assert [(v.name, v.long_name) for v in report.variables] == VARS
    assert report.metadata == {"title": "Household survey 2019", "modified_date": "2020-01-15T10:30:00"}


def test_stata_118(fm):
    record, report = run(fm, dta_118())
    assert mime_of(record) == "application/x-stata-dta"
    assert [(v.name, v.long_name) for v in report.variables] == VARS
    assert report.metadata == {
        "title": "Haushaltsumfrage 2019 – Süd",
        "modified_date": "2020-01-15T10:30:00",
        "summary": "Collected by Univ A",
    }
    assert report.metadata_raw["release"] == "118"
    assert report.complete


def test_stata_cut_before_labels(fm):
    data = dta_118()
    record = fm.identify(data)
    cut = data[: data.index(b"<variable_labels>") + 30]
    report = extract_content(record, cut + b"x" * 10, size=len(data) + 1000, head_len=len(cut))
    assert not report.complete


# --- SPSS -----------------------------------------------------------------------------------------------------------
def sav(magic=b"$FL2", long_names=True, cut=None):
    def var(name, label, vtype=0):
        out = struct.pack("<iiiiii", 2, vtype, 1 if label else 0, 0, 0x050800, 0x050800) + name.ljust(8).encode()
        if label:
            raw = label.encode()
            out += struct.pack("<i", len(raw)) + raw.ljust(-(-len(raw) // 4) * 4)
        return out

    header = (
        magic + b"@(#) IBM SPSS STATISTICS 64-bit MS Windows 29.0.0.0".ljust(60) + struct.pack("<iiiii", 2, 4, 1, 0, 3)
    )
    header += struct.pack("<d", 100.0) + b"15 Jan 20" + b"10:30:00" + b"Household survey 2019".ljust(64) + b"\x00" * 3
    body = var("HHID", "Household ID") + var("INCOME", "Monthly income (EUR)") + var("REGION", "Region name", 8)
    body += var("V4", "Very long text", 255) + var("V40", None, 255) + var("V41", None, 255)  # one 600-byte string
    body += struct.pack("<ii", 6, 1) + b"Collected by Univ A".ljust(80)
    ext = b"UTF-8"
    body += struct.pack("<iiii", 7, 20, 1, len(ext)) + ext
    if long_names:
        names = b"HHID=hhid\tINCOME=monthly_income\tREGION=region\tV4=comment"
        body += struct.pack("<iiii", 7, 13, 1, len(names)) + names
    vls = b"V4=00600\x00\t"
    body += struct.pack("<iiii", 7, 14, 1, len(vls)) + vls
    data = header + body + struct.pack("<ii", 999, 0) + b"\x00" * 64
    return data if cut is None else data[:cut]


SAV_VARS = [
    ("hhid", "Household ID"),
    ("monthly_income", "Monthly income (EUR)"),
    ("region", "Region name"),
    ("comment", "Very long text"),
]


@pytest.mark.parametrize("magic", [b"$FL2", b"$FL3"])
def test_spss_sav(fm, magic):
    record, report = run(fm, sav(magic))
    assert mime_of(record) == "application/x-spss-sav"
    assert report.method == "spss-sav"
    assert [(v.name, v.long_name) for v in report.variables] == SAV_VARS
    assert report.metadata == {
        "title": "Household survey 2019",
        "created_date": "2020-01-15T10:30:00",
        "software": "IBM SPSS STATISTICS 64-bit MS Windows 29.0.0.0",
    }
    assert report.metadata_raw["documents"] == "Collected by Univ A"
    assert report.complete


def test_spss_sav_cut_dictionary(fm):
    full = sav()
    record = fm.identify(full)
    cut = sav(cut=300)
    report = extract_content(record, cut + b"\x00" * 10, size=len(full) + 5000, head_len=len(cut))
    assert report.variable_names()[:1] == ["HHID"]
    assert not report.complete


def por(lines_end=b"\r\n"):
    def num(n):
        digits = "0123456789ABCDEFGHIJKLMNOPQRST"
        out = ""
        while True:
            out = digits[n % 30] + out
            n //= 30
            if not n:
                return out + "/"

    def st(s):
        return num(len(s)) + s

    vanity = ("ASCII SPSS PORT FILE".ljust(40) * 5).encode()
    table = bytes(48 for _ in range(64)) + (
        b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz .<(+|&[]!$*);^-/|,%_>?`:#@'=\""
    ).ljust(192, b"0")
    body = "SPSSPORTA" + st("20200115") + st("103000") + "1" + st("SPSS for Windows") + "2" + st("Jane Doe")
    body += "4" + num(3) + "5" + num(11)
    for name, label, width in (("HHID", "Household ID", 0), ("INCOME", "Monthly income", 0), ("REGION", None, 8)):
        body += "7" + num(width) + st(name) + num(5) + num(8) + num(2) + num(5) + num(8) + num(2)
        if label:
            body += "C" + st(label)
    body += "8" + st("x" * 8)  # missing value of the string variable REGION
    body += "D" + num(1) + st("HHID") + num(1) + num(1) + st("first")
    body += "E" + num(1) + st("Collected by Univ A")
    body += "F1/2/" + st("north") + "Z" * 20
    text = vanity + table + body.encode()
    return lines_end.join(text[i : i + 80] for i in range(0, len(text), 80)) + lines_end


@pytest.mark.parametrize("lines_end", [b"\r\n", b"\n"])
def test_spss_portable(fm, lines_end):
    record, report = run(fm, por(lines_end))
    assert mime_of(record) == "application/x-spss-por"
    assert report.method == "spss-por"
    assert [(v.name, v.long_name) for v in report.variables] == [
        ("HHID", "Household ID"),
        ("INCOME", "Monthly income"),
        ("REGION", None),
    ]
    assert report.metadata == {
        "creator": ["Jane Doe"],
        "created_date": "2020-01-15T10:30:00",
        "software": "SPSS for Windows",
    }
    assert report.metadata_raw["documents"] == "Collected by Univ A"
    assert report.complete


# --- SAS XPORT --------------------------------------------------------------------------------------------------------
def xpt_v5(members=(("SURVEY", "Household survey 2019"),)):
    def rec(s):
        return s.encode().ljust(80)

    out = rec("HEADER RECORD*******LIBRARY HEADER RECORD!!!!!!!000000000000000000000000000000  ")
    out += rec("SAS     SAS     SASLIB  9.4     X64_10PR" + " " * 24 + "15JAN20:10:30:00")
    out += rec("15JAN20:11:00:00")
    for name, label in members:
        out += rec("HEADER RECORD*******MEMBER  HEADER RECORD!!!!!!!000000000000000001600000000140  ")
        out += rec("HEADER RECORD*******DSCRPTR HEADER RECORD!!!!!!!000000000000000000000000000000  ")
        out += rec(f"SAS     {name:8}SASDATA 9.4     X64_10PR" + " " * 24 + "15JAN20:10:30:00")
        out += rec("15JAN20:11:00:00" + " " * 16 + f"{label:40}")
        out += rec(f"HEADER RECORD*******NAMESTR HEADER RECORD!!!!!!!000000{len(VARS):04d}00000000000000000000  ")
        namestrs = b""
        for i, (var, lbl) in enumerate(VARS, 1):
            ns = struct.pack(">hhhh", 1, 0, 8, i) + var.encode().ljust(8) + lbl.encode().ljust(40)
            namestrs += ns + b"\x00" * (140 - len(ns))
        out += namestrs.ljust(-(-len(namestrs) // 80) * 80, b" ")
        out += rec("HEADER RECORD*******OBS     HEADER RECORD!!!!!!!000000000000000000000000000000  ")
        out += b"\x41\x10" + b"\x00" * 158
    return out


def test_sas_xport(fm):
    record, report = run(fm, xpt_v5())
    assert mime_of(record) == "application/x-sas-xport"
    assert [(v.name, v.long_name) for v in report.variables] == VARS
    assert report.metadata == {
        "title": "Household survey 2019",
        "created_date": "2020-01-15T10:30:00",
        "modified_date": "2020-01-15T11:00:00",
        "software": "SAS 9.4",
    }
    _, report = run(fm, xpt_v5((("A", "First"), ("B", "Second"))))
    assert report.variable_names()[:2] == ["A.hhid", "A.income"]
    assert len(report.variables) == 6


def test_sas7bdat_needs_pyreadstat():
    ex = next(e for e in registered_extractors() if e.name == "sas7bdat")
    assert ex.requires == ("pyreadstat",)


# --- Round trip with ReadStat (optional) ------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["sav", "zsav", "por", "dta", "xpt5", "xpt8"])
def test_readstat_written_files(fm, tmp_path, kind):
    pyreadstat = pytest.importorskip("pyreadstat")
    pd = pytest.importorskip("pandas")
    df = pd.DataFrame({"hhid": [1, 2], "income": [100.5, None], "region": ["north", "east"]})
    labels = {"hhid": "Household ID", "income": "Monthly income (EUR)", "region": "Region name"}
    path = tmp_path / f"survey.{kind}"
    kw = {"file_label": "Household survey 2019"}
    if kind == "por":
        pyreadstat.write_por(df, path, **kw)  # ReadStat writes no variable labels to .por
        labels = dict.fromkeys(labels)
    elif kind in ("sav", "zsav"):
        pyreadstat.write_sav(df, path, column_labels=labels, compress=kind == "zsav", **kw)
    elif kind == "dta":
        pyreadstat.write_dta(df, path, column_labels=labels, **kw)
    else:
        pyreadstat.write_xport(
            df, path, column_labels=labels, table_name="SURVEY", file_format_version=int(kind[-1]), **kw
        )
    _, report = run(fm, path.read_bytes())
    names = [n.lower() for n in report.variable_names()]
    assert names == list(labels)
    assert [v.long_name for v in report.variables] == list(labels.values())
    if kind != "por":
        assert report.metadata["title"] == "Household survey 2019"
