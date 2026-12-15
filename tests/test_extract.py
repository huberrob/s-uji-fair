"""Content extraction (s_uji.extract): variables and text of data files, chosen by the identified format."""

import codecs
from pathlib import Path

import pytest

from s_uji import FileMatcher
from s_uji.extract import (
    MAX_VARIABLES,
    METADATA_KEYS,
    DataContentReport,
    DataVariable,
    FileSample,
    extract_content,
    extractor,
    format_keys,
    registered_extractors,
)
from s_uji.extract.base import parse_date
from s_uji.extract.text import decode_text, find_table_header, parse_citation, split_unit

SAMPLES = Path(__file__).parent / "samples" / "extract"


@pytest.fixture(scope="module")
def fm():
    return FileMatcher.cached()


def names(report):
    return report.variable_names()


def run(fm, name):
    data = (SAMPLES / name).read_bytes()
    record = fm.identify(data, name)
    return extract_content(record, data)


def fake_record(mime=None, puid=None, size=None):
    return {"filesize": size, "identifiers": [], "details": [{"puid": puid or mime, "mime": mime or ""}]}


# --- One expectation per sample --------------------------------------------------------------------------------------
CASES = [
    ("plain.csv", "delimited-table", ["Date", "Temperature", "Salinity", "Station name"]),
    ("latin1.csv", "delimited-table", ["Tiefe", "Temperatur"]),
    ("pangaea.tab", "text-table", ["Depth water", "Temp", "Sal"]),
    ("ws.txt", "text-table", ["depth", "temp", "sal"]),
    ("nasa_ames.na", "nasa-ames", ["Time", "Temperature", "Pressure", "Ozone mixing ratio"]),
    ("badc.csv", "badc-csv", ["time", "temp"]),
    (
        "sdn.txt",
        "odv",
        [
            "Cruise",
            "Station",
            "Type",
            "YYYY-MM-DDThh:mm:ss.sss",
            "Longitude",
            "Latitude",
            "LOCAL_CDI_ID",
            "EDMO_code",
            "Bot. Depth",
            "PRESPR01",
            "QV:SEADATANET",
            "TEMPPR01",
        ],
    ),
    ("medatlas.txt", "medatlas", ["PRES", "TEMP"]),
    ("log.las", "log-ascii-standard", ["DEPT", "DT", "RHOB", "GR"]),
    ("site.ags", "ags", ["LOCA_ID", "SAMP_TOP", "SAMP_REF", "SAMP_TYPE"]),
    (
        "proteins.mzTab",
        "mztab",
        [
            "accession",
            "description",
            "taxid",
            "species",
            "database",
            "best_search_engine_score[1]",
            "sequence",
            "PSM_ID",
            "charge",
            "exp_mass_to_charge",
        ],
    ),
    ("expr.gct", "gct", ["Name", "Description", "Sample_A", "Sample_B", "Sample_C"]),
    ("study.mwtab", "mwtab", ["alanine", "glycine"]),
    (
        "variants.vep",
        "delimited-table",
        [
            "Uploaded_variation",
            "Location",
            "Allele",
            "Gene",
            "Feature",
            "Feature_type",
            "Consequence",
            "cDNA_position",
            "Extra",
        ],
    ),
    ("trace.atf", "axon-text", ["Time", "Trace #1", "Trace #2"]),
    ("waves.itx", "igor-text", ["time", "temperature", "salinity"]),
    ("sheet.slk", "sylk", ["Depth", "Temperature", "Salinity"]),
    ("sheet.dif", "dif", ["Depth", "Temperature", "Salinity"]),
    ("records.ndjson", "ndjson", ["time", "temperature", "station", "salinity"]),
    ("obs.rnx", "rinex", ["C1C", "L1C", "D1C", "S1C", "C5Q"]),
    ("obs2.20o", "rinex", ["C1", "L1", "L2", "P2"]),
    ("sol.snx", "sinex", ["STAX", "STAY", "STAZ", "VELX"]),
    ("iono.inx", "ionex", ["TEC", "RMS"]),
    ("orbit.sp3", "sp3", ["x", "y", "z", "clock"]),
    (
        "ant.atx",
        "antex",
        ["G01 NORTH", "G01 EAST", "G01 UP", "G01 NOAZI", "G02 NORTH", "G02 EAST", "G02 UP", "G02 NOAZI"],
    ),
    ("wave.gse2", "gse2", ["STA01.BHZ", "STA01.BHN"]),
    ("obs.crex", "crex", ["D07022", "B12101", "B13003"]),
    ("notes.txt", "text", []),
    ("struct.pdb", "text", []),
]


@pytest.mark.parametrize("name,method,expected", CASES, ids=[c[0] for c in CASES])
def test_sample_variables(fm, name, method, expected):
    report = run(fm, name)
    assert report is not None
    assert report.method == method
    assert names(report) == expected
    assert report.complete is True
    assert report.warnings == []
    if name not in COMPOSED:  # the old substring test of F-UJI keeps working on the text
        for v in expected:
            assert v in report.text


COMPOSED = {"orbit.sp3", "ant.atx", "wave.gse2"}  # names composed by the extractor, not written in the file


def test_units_and_long_names(fm):
    by = {v.name: v for v in run(fm, "badc.csv").variables}
    assert by["temp"] == DataVariable("temp", "air temperature", None, "K")
    by = {v.name: v for v in run(fm, "log.las").variables}
    assert by["RHOB"].unit == "K/M3" and by["RHOB"].long_name == "BULK DENSITY"
    by = {v.name: v for v in run(fm, "pangaea.tab").variables}
    assert by["Temp"].unit == "°C"
    by = {v.name: v for v in run(fm, "nasa_ames.na").variables}
    assert by["Ozone mixing ratio"].unit == "ppb"
    by = {v.name: v for v in run(fm, "medatlas.txt").variables}
    assert by["TEMP"].long_name == "SEA TEMPERATURE" and by["TEMP"].unit == "Celsius degree"
    by = {v.name: v for v in run(fm, "waves.itx").variables}
    assert by["time"].unit == "s" and by["temperature"].unit is None
    by = {v.name: v for v in run(fm, "iono.inx").variables}
    assert by["TEC"].unit == "TECU" and by["TEC"].standard_name is None
    by = {v.name: v for v in run(fm, "site.ags").variables}
    assert by["SAMP_TOP"].unit == "m"
    assert "PROJ_ID" not in by  # administrative group


def test_binary_text_is_variable_names(fm):
    report = run(fm, "badc.csv")
    d = report.as_dict()
    assert set(d) == {"variables", "text", "method", "complete", "warnings", "metadata", "metadata_raw"}
    assert d["variables"][1] == {"name": "temp", "long_name": "air temperature", "standard_name": None, "unit": "K"}


# --- Descriptive metadata -------------------------------------------------------------------------------------------
META_CASES = {
    "pangaea.tab": {
        "title": "Temperature profiles at station A. Version 2",
        "creator": ["Smith, John", "Doe, Jane"],
        "publisher": "PANGAEA",
        "publication_date": "2020",
        "license": "Creative Commons Attribution 4.0 International (CC-BY-4.0)",
        "object_identifier": "https://doi.org/10.1594/PANGAEA.123456",
        "coverage_spatial": ["LATITUDE: 54.000000 * LONGITUDE: 10.000000"],
        "coverage_temporal": "2001-01-01T00:00:00/2001-01-02T00:00:00",
        "project": "Example Project (EXP)",
    },
    "badc.csv": {
        "title": "Example BADC-CSV file",
        "creator": ["Jane Doe"],
        "contributor": ["John Smith"],
        "modified_date": "2020-02-01",
        "coverage_spatial": ["Station A"],
        "coverage_temporal": "2020-01-01",
        "creator_affiliation": "Example University",
        "source": "Automatic weather station",
    },
    "nasa_ames.na": {
        "creator": ["Doe, John"],
        "modified_date": "2020-01-02",
        "coverage_temporal": "2020-01-01",
        "creator_affiliation": "Example Institute",
        "project": "Test mission",
        "source": "Ozone sonde",
    },
    "log.las": {
        "creator": ["ANY OIL COMPANY INC."],
        "contributor": ["ANY LOGGING COMPANY LTD."],
        "created_date": "1986-12-13",
        "coverage_spatial": ["ANY WELL", "WILDCAT"],
    },
    "site.ags": {
        "title": "ACME Gas Works",
        "creator": ["Example Drilling Ltd"],
        "created_date": "2020-03-01",
        "coverage_spatial": ["Anytown"],
    },
    "proteins.mzTab": {
        "title": "Example proteome",
        "creator": ["Jane Doe"],
        "summary": "Example",
        "object_identifier": "PXD000001",
        "creator_affiliation": "Example Institute",
        "software": "Mascot 2.3",
        "contact": "jane@example.org",
    },
    "study.mwtab": {
        "title": "Example metabolomics study",
        "creator": ["Doe, Jane"],
        "created_date": "2020-01-01",
        "summary": "First part of the summary. Second part.",
        "object_identifier": "ST000001",
        "creator_affiliation": "Example University",
        "project": "Test project",
        "contact": "jane@example.org",
    },
    "obs.rnx": {
        "creator": ["TEST"],
        "contributor": ["Jane Doe"],
        "created_date": "2020-01-01T00:00:00",
        "coverage_spatial": ["TEST"],
        "creator_affiliation": "Example Agency",
        "software": "sbf2rin-13.4.3",
    },
    "obs2.20o": {"created_date": "2020-01-01T00:00:00", "coverage_spatial": ["TEST"], "software": "teqc 2019Feb25"},
    "sol.snx": {
        "creator": ["IGS"],
        "created_date": "2020-01-01T00:00:00",
        "coverage_temporal": "2020-01-01T00:00:00/2020-01-01T23:59:30",
        "creator_affiliation": "Test",
    },
    "iono.inx": {"creator": ["TEST"], "created_date": "2020-01-01", "software": "TEST"},
    "orbit.sp3": {"creator": ["IGS"], "coverage_temporal": "2020-01-01T00:00:00"},
    "trace.atf": {"summary": "Patch clamp test"},
    "sheet.dif": {"title": "Station data"},
    "plain.csv": {},
    "notes.txt": {},
}


@pytest.mark.parametrize("name", sorted(META_CASES))
def test_sample_metadata(fm, name):
    report = run(fm, name)
    assert report.metadata == META_CASES[name]
    assert list(report.metadata) == [k for k in METADATA_KEYS if k in report.metadata]  # fixed key order
    assert bool(report.metadata_raw) == bool(report.metadata)


def test_metadata_raw(fm):
    raw = run(fm, "nasa_ames.na").metadata_raw
    assert raw == {
        "ONAME": "Doe, John",
        "ORG": "Example Institute",
        "SNAME": "Ozone sonde",
        "MNAME": "Test mission",
        "DATE": "2020 01 01",
        "RDATE": "2020 01 02",
    }
    raw = run(fm, "pangaea.tab").metadata_raw
    assert raw["Parameter(s)"].splitlines()[1] == "Temperature, water [°C] (Temp)"
    assert raw["Coverage"].endswith("DATE/TIME END: 2001-01-02T00:00:00")
    raw = run(fm, "log.las").metadata_raw
    assert raw["COMP"] == "ANY OIL COMPANY INC." and raw["NULL"] == "-999.25"
    raw = run(fm, "obs.rnx").metadata_raw
    assert raw["PGM / RUN BY / DATE"].startswith("sbf2rin-13.4.3")
    assert run(fm, "study.mwtab").metadata_raw["ANALYSIS_ID"] == "AN000001"


def test_metadata_in_dict_and_text(fm):
    report = run(fm, "badc.csv")
    assert report.as_dict()["metadata"]["title"] == "Example BADC-CSV file"


def test_parse_citation():
    meta = parse_citation("Doe, J; Roe, R (2019): A title: with colon. Earth Data Publisher, doi:10.1234/abc")
    assert meta == {
        "creator": ["Doe, J", "Roe, R"],
        "publication_date": "2019",
        "object_identifier": "doi:10.1234/abc",
        "title": "A title: with colon",
        "publisher": "Earth Data Publisher",
    }
    assert parse_citation("Doe, J (2019): Only a title") == {
        "creator": ["Doe, J"],
        "publication_date": "2019",
        "title": "Only a title",
    }
    assert parse_citation("no citation here") == {}


def test_parse_date():
    assert parse_date("20200101 000000 UTC") == "2020-01-01T00:00:00"
    assert parse_date("20200101 00:00:00UTC") == "2020-01-01T00:00:00"
    assert parse_date("13-DEC-86") == "1986-12-13"
    assert parse_date("2001-01-01T12:30") == "2001-01-01T12:30:00"
    assert parse_date("2020-13-45") == "2020-13-45"  # not a date: kept as written
    assert parse_date("  ") is None


@extractor("test-bad-metadata", mimes=("application/x-s-uji-test-metadata",))
def _bad_metadata(sample):
    return DataContentReport(
        variables=[DataVariable("a")],
        metadata={"title": "  T  ", "creator": ["X", "X", "", None], "colour": "red", "summary": ""},
        metadata_raw={"k": " v ", "empty": " "},
    )


def test_metadata_cleaning():
    report = extract_content(fake_record("application/x-s-uji-test-metadata"), bytes(8))
    assert report.metadata == {"title": "T", "creator": ["X"]}
    assert report.metadata_raw == {"k": "v"}
    assert report.warnings == ["unknown metadata keys dropped: colour"]
    assert report.text == "a"  # without a text body the text is the variables only, not the metadata


# --- Choice by identified format, not by extension -----------------------------------------------------------------
def test_chosen_by_format_not_extension(fm):
    las_ascii = (SAMPLES / "log.las").read_bytes()
    record = fm.identify(las_ascii, "renamed.txt")
    assert extract_content(record, las_ascii).method == "log-ascii-standard"
    lidar = b"LASF" + bytes(4) + b"\x01\x02" + bytes(300)  # binary LAS (lidar), same extension .las
    record = fm.identify(lidar, "points.las")
    assert extract_content(record, lidar) is None  # not text, no extractor: as without extraction


def test_format_keys_order():
    record = {
        "identifiers": [{"value": "text/csv", "scheme": "MIME"}, {"value": "x-fmt/18", "scheme": "PRONOM"}],
        "details": [
            {"puid": "x-fmt/18", "mime": "text/csv; charset=utf-8"},
            {"puid": "x-fmt/111", "mime": "text/plain"},
        ],
    }
    assert format_keys(record) == ["text/csv", "x-fmt/18", "x-fmt/111", "text/plain"]
    assert format_keys({"details": []}) == []


def test_unknown_text_format_gives_text_only():
    data = b"a,b,c\n1,2,3\n4,5,6\n"
    report = extract_content(fake_record("chemical/x-something"), data)
    assert report.method == "text" and report.variables == []
    assert report.text == "a,b,c 1,2,3 4,5,6"


def test_binary_without_extractor_is_none():
    assert extract_content(fake_record("application/octet-stream"), bytes(range(256)) * 4) is None


def test_specific_extractor_declines_then_text():
    report = extract_content(fake_record("text/x-nasa-ames"), b"this is not a NASA Ames header\n")
    assert report.method == "text" and report.variables == []


# --- Head and tail of large files ------------------------------------------------------------------------------------
def test_partial_file_head_and_tail(fm):
    rows = "".join(f"{i},{i * 0.5},station {i}\n" for i in range(20000))
    data = ("depth,temp,name\n" + rows).encode()
    head, tail = data[:4000], data[-3000:]
    sample = head + tail
    record = fm.identify(sample, "big.csv", size=len(data), head_len=len(head))
    report = extract_content(record, sample, size=len(data), head_len=len(head))
    assert names(report) == ["depth", "temp", "name"]
    assert report.complete is False
    head_lines = head.decode().split("\n")[:-1]  # the cut last line of the head is dropped
    tail_lines = tail.decode().split("\n")[1:]  # and the cut first line of the tail
    assert report.text == " ".join(ln for ln in head_lines + tail_lines if ln)


def test_header_formats_complete_even_if_truncated(fm):
    data = (SAMPLES / "log.las").read_bytes() + b"1669.750   123.450 2550.000   55.0\n" * 50000
    head, tail = data[:100000], data[-1000:]
    record = fm.identify(head + tail, "big.las", size=len(data), head_len=len(head))
    report = extract_content(record, head + tail, size=len(data), head_len=len(head))
    assert names(report) == ["DEPT", "DT", "RHOB", "GR"] and report.complete is True


def test_file_sample():
    s = FileSample(b"abcdef", size=100, head_len=4)
    assert (s.head, s.tail, s.is_complete) == (b"abcd", b"ef", False)
    s = FileSample(b"abcdef", size=6, head_len=4)  # complete file sent as head + tail
    assert (s.head, s.tail, s.is_complete) == (b"abcdef", b"", True)
    s = FileSample(b"abc")
    assert s.is_complete and s.size == 3


# --- Text detection by content -------------------------------------------------------------------------------------
def test_decode_text():
    assert decode_text("Temp °C\n".encode()) == "Temp °C\n"
    assert decode_text("Temp °C\r\n".encode("cp1252")) == "Temp °C\n"
    assert decode_text(codecs.BOM_UTF8 + b"a\r\nb") == "a\nb"
    assert decode_text(codecs.BOM_UTF16_LE + "Tiefe [m]\r\n".encode("utf-16-le")) == "Tiefe [m]\n"
    assert decode_text(b"abc\x00def") is None
    assert decode_text(b"abc" + b"\x01\x02\x03\x04" * 10) is None
    cut = "Grad °".encode()[:-1]  # multi-byte character cut at the end of the head
    assert decode_text(cut, cut_end=True) == "Grad "
    assert decode_text("°abc".encode()[1:], cut_start=True) == "abc"


def test_find_table_header():
    assert find_table_header(["a;b;c", "1;2,5;3", "4;5,5;6"]) == ["a", "b", "c"]  # decimal comma
    assert find_table_header(["1,2,3", "4,5,6"]) is None  # no header row
    assert find_table_header(["Title of the file", "x\ty", "1\t2", "3\t4"]) == ["x", "y"]
    assert find_table_header(["##meta", "#CHROM\tPOS\tID", "1\t100\trs1"]) == ["CHROM", "POS", "ID"]
    assert find_table_header(["just one line of prose, with a comma"], min_rows=2) is None


def test_split_unit():
    assert split_unit("Temp [°C]") == DataVariable("Temp", unit="°C")
    assert split_unit("Temperature (K)") == DataVariable("Temperature (K)")
    assert split_unit("Temperature (K)", parentheses=True) == DataVariable("Temperature", unit="K")
    assert split_unit("score[]") == DataVariable("score[]")


# --- Further formats (records without identification) --------------------------------------------------------------
def test_bias_and_troposphere_sinex():
    bias = (
        b"%=BIA 1.00 COD 20:001:00000 COD 20:001:00000 20:002:00000 R 00000002\n"
        b"+BIAS/SOLUTION\n"
        b"*BIAS SVN_ PRN STATION__ OBS1 OBS2 BIAS_START____ BIAS_END______ UNIT __ESTIMATED_VALUE____ _STD_DEV___\n"
        b" DSB  G063 G01           C1C  C1W  2020:001:00000 2020:002:00000 ns   -0.123456789012345E+00 0.1000E-02\n"
        b" OSB  G063 G01           C1C       2020:001:00000 2020:002:00000 ns    0.123456789012345E+00 0.1000E-02\n"
        b"-BIAS/SOLUTION\n%=ENDBIA\n"
    )
    report = extract_content(fake_record("text/x-sinex-bias"), bias)
    assert names(report) == ["DSB C1C-C1W", "OSB C1C"]
    assert report.variables[0].unit == "ns"
    tro = (
        b"%=TRO 2.00 COD 20:001:00000 COD 20:001:00000 20:002:00000 P MIX\n+TROP/SOLUTION\n"
        b"*SITE ____EPOCH___ TROTOT STDDEV TGNTOT STDDEV TGETOT STDDEV\n"
        b" ABMF 20:001:00000 2400.1    1.2  -0.10   0.02  0.20   0.02\n-TROP/SOLUTION\n"
    )
    assert names(extract_content(fake_record("text/x-sinex-troposphere"), tro)) == ["TROTOT", "TGNTOT", "TGETOT"]


def test_las3_and_ags3():
    las3 = (
        b"~Version\nVERS. 3.0 : CWLS LOG ASCII STANDARD - VERSION 3.0\n~Well\nSTRT.M 100 : START\n"
        b"~Log_Definition\nDEPT .M : Depth {F}\nGR .API : Gamma ray {F}\n~Log_Data | Log_Definition\n100,50\n"
    )
    report = extract_content(fake_record(puid="fmt/391"), las3)
    assert [(v.name, v.unit) for v in report.variables] == [("DEPT", "M"), ("GR", "API")]
    ags3 = b'"**SAMP"\r\n"*HOLE_ID","*SAMP_TOP","*SAMP_TYPE"\r\n"<UNITS>","m",""\r\n"BH1","1.50","U"\r\n'
    report = extract_content(fake_record(puid="fmt/1649"), ags3)
    assert [(v.name, v.unit) for v in report.variables] == [("HOLE_ID", None), ("SAMP_TOP", "m"), ("SAMP_TYPE", None)]


def test_sp3_velocities_and_mwtab_json():
    report = extract_content(fake_record("application/x-sp3"), b"#cV2020  1  1  0  0  0.00000000      96 ORBIT\n")
    assert names(report) == ["x", "y", "z", "clock", "vx", "vy", "vz", "clock-rate"]
    report = extract_content(fake_record("text/x-mwtab"), b'{"METABOLOMICS WORKBENCH": {"STUDY_ID": "ST1"}}\n')
    assert report.method == "text"


# --- Registry ------------------------------------------------------------------------------------------------
@extractor("test-broken", mimes=("application/x-s-uji-test-broken",))
def _broken(sample):
    raise ValueError("bad header")


@extractor("test-missing-dependency", mimes=("application/x-s-uji-test-optional",), requires=("no_such_module_s_uji",))
def _optional(sample):  # pragma: no cover - never called
    return DataContentReport()


@extractor("test-many", mimes=("application/x-s-uji-test-many",))
def _many(sample):
    return DataContentReport(variables=[DataVariable(f"v{i}") for i in range(MAX_VARIABLES + 5)] + [DataVariable("v0")])


def test_broken_extractor_falls_back_with_warning():
    report = extract_content(fake_record("application/x-s-uji-test-broken"), b"some text\n")
    assert report.method == "text"
    assert report.warnings == ["test-broken: ValueError: bad header"]
    assert extract_content(fake_record("application/x-s-uji-test-broken"), bytes(64)) is None


def test_missing_optional_dependency():
    report = extract_content(fake_record("application/x-s-uji-test-optional"), b"some text\n")
    assert report.method == "text"
    assert "needs no_such_module_s_uji" in report.warnings[0]
    ex = next(e for e in registered_extractors() if e.name == "test-missing-dependency")
    assert ex.available is False


def test_variable_limit_and_duplicates():
    report = extract_content(fake_record("application/x-s-uji-test-many"), bytes(8))
    assert len(report.variables) == MAX_VARIABLES
    assert "only the first" in report.warnings[0]
    assert report.method == "test-many" and report.complete is True


def test_all_extractors_have_keys():
    for ex in registered_extractors():
        assert ex.mimes or ex.puids, ex.name


# --- FileMatcher and API ---------------------------------------------------------------------------------------------
def test_identify_with_extract(fm, tmp_path):
    data = (SAMPLES / "nasa_ames.na").read_bytes()
    rec = fm.identify(data, "nasa_ames.na", extract=True)
    assert rec["content"]["method"] == "nasa-ames"
    assert "content" not in fm.identify(data, "nasa_ames.na")
    rec = fm.identify_file(str(SAMPLES / "plain.csv"), extract=True)
    assert [v["name"] for v in rec["content"]["variables"]][:2] == ["Date", "Temperature"]
    p = tmp_path / "blob.bin"
    p.write_bytes(bytes(range(256)) * 10)
    assert fm.identify_file(str(p), extract=True)["content"] is None


def test_identify_file_extract_large(fm, tmp_path, monkeypatch):
    monkeypatch.setattr(FileMatcher, "EXTRACT_HEAD", 1000)
    monkeypatch.setattr(FileMatcher, "EXTRACT_TAIL", 500)
    p = tmp_path / "big.csv"
    p.write_text("a,b\n" + "".join(f"{i},{i}\n" for i in range(5000)))
    content = fm.identify_file(str(p), extract=True)["content"]
    assert content["complete"] is False and [v["name"] for v in content["variables"]] == ["a", "b"]
    assert content["text"].endswith("4999,4999")


def test_api_extract(fm):
    pytest.importorskip("fastapi")
    pytest.importorskip("multipart")
    from fastapi.testclient import TestClient

    from s_uji.api import create_app

    client = TestClient(create_app(matcher=fm, auth=False))
    data = (SAMPLES / "badc.csv").read_bytes()
    r = client.post(
        "/identify?filename=badc.csv&extract=true", content=data, headers={"Content-Type": "application/octet-stream"}
    )
    assert r.status_code == 200
    assert [v["name"] for v in r.json()["content"]["variables"]] == ["time", "temp"]
    r = client.post("/identify?filename=badc.csv", content=data, headers={"Content-Type": "application/octet-stream"})
    assert "content" not in r.json()
    r = client.post(
        "/identify?extract=true",
        files={"head": ("h", data[:40]), "tail": ("t", data[-30:])},
        data={"filesize": str(len(data) + 1000), "filename": "badc.csv"},
    )
    assert r.status_code == 200 and r.json()["content"]["complete"] is False
