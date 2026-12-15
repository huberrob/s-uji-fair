"""Excel and statistics files written by the real programs: test files of pandas ($S_UJI_EXTRACT_SAMPLES/office,
see external_samples.py). Variable names were checked against xlrd and pyreadstat."""

import pytest
from external_samples import sample

from s_uji import FileMatcher
from s_uji.extract import extract_content

SUBDIR = "office"
EXCEL_HEADER = ["A", "B", "C", "D", "E", "F", "col1", "col2"]  # header rows of the 4 sheets, names made unique
CASES = {
    "test1.xls": ("excel-biff", EXCEL_HEADER, {"creator": ["Wes McKinney"], "contributor": ["Beano"]}),
    "test1.xlsx": ("ooxml-spreadsheet", EXCEL_HEADER, {"creator": ["Will Ayd"], "created_date": "2019-06-28T14:41:34"}),
    "test1.xlsm": ("ooxml-spreadsheet", EXCEL_HEADER, {"software": "Microsoft Macintosh Excel"}),
    "test_multisheet.xls": ("excel-biff", ["date", "H1", "H2", "H3"], {"contributor": ["Sébastien Celles"]}),
    "DEMO_G.xpt": ("sas-xport", ["SEQN", "SDDSRVYR", "RIDSTATR"], {"software": "SAS 9.3"}),
    "paxraw_d_short.xpt": ("sas-xport", ["SEQN", "PAXSTAT", "PAXCAL"], {"created_date": "2015-11-27T01:20:24"}),
    "labelled-num.sav": ("spss-sav", ["VAR00002"], {"software": "IBM SPSS STATISTICS MS Windows 22.0.0.0"}),
    "umlauts.sav": ("spss-sav", ["var1"], {"created_date": "2015-02-23T12:43:46"}),
    "stata1_114.dta": (
        "stata-dta",
        ["float_miss", "double_miss", "byte_miss"],
        {"modified_date": "2012-10-09T11:02:00"},
    ),
    "stata4_113.dta": ("stata-dta", ["fully_labeled", "fully_labeled2"], {"modified_date": "2014-03-01T09:44:00"}),
    "stata5_117.dta": ("stata-dta", ["byte_", "int_", "long_"], {"modified_date": "2014-06-13T10:07:00"}),
    "stata7_111.dta": ("stata-dta", ["y", "x", "w", "z"], {}),
    "stata-dta-partially-labeled.dta": ("stata-dta", ["cats"], {}),
}
LONG_NAMES = {
    "DEMO_G.xpt": "Respondent sequence number",
    "umlauts.sav": "This is an ä-umlaut",
    "stata4_113.dta": "A fully labeled variable.",
}


@pytest.fixture(scope="module")
def fm():
    return FileMatcher.cached()


def run(fm, name):
    data = sample(SUBDIR, name).read_bytes()
    return extract_content(fm.identify(data, name), data)


@pytest.mark.parametrize("name", sorted(CASES))
def test_office_and_statistics_files(fm, name):
    method, names, meta = CASES[name]
    report = run(fm, name)
    assert report.method == method
    assert report.variable_names()[: len(names)] == names
    for key, value in meta.items():
        assert report.metadata[key] == value, key
    if name in LONG_NAMES:
        assert report.variables[0].long_name == LONG_NAMES[name]
    assert report.complete


@pytest.mark.parametrize("name", ["airline.sas7bdat", "test1.sas7bdat"])
def test_sas7bdat(fm, name):
    pytest.importorskip("pyreadstat")
    report = run(fm, name)
    assert report.method == "sas7bdat"
    if name == "airline.sas7bdat":
        assert [(v.name, v.long_name) for v in report.variables][:2] == [("YEAR", "year"), ("Y", "level of output")]
        assert report.metadata == {"created_date": "2008-05-13T15:25:11", "modified_date": "2008-05-13T15:25:11"}
    else:
        assert len(report.variables) == 100


def test_sas7bdat_without_pyreadstat(fm, monkeypatch):
    from s_uji.extract import base

    ex = next(e for e in base.registered_extractors() if e.name == "sas7bdat")
    monkeypatch.setattr(type(ex), "available", property(lambda self: False))
    assert run(fm, "airline.sas7bdat") is None  # binary file, no extractor available: as without extraction
