"""F-UJI file types in the identification record (config/fuji_formats.json)."""

import importlib.util
import json
from pathlib import Path

import pytest

from s_uji import FileMatcher
from s_uji.identify.fuji import FUJI_FIELDS, FUJI_FORMATS, fuji_entry, fuji_fields

SAMPLES = Path(__file__).parent / "samples" / "extract"


@pytest.fixture(scope="module")
def fm():
    return FileMatcher.cached()


def test_list_is_shipped():
    data = json.loads(FUJI_FORMATS.read_text(encoding="utf-8"))
    assert len(data["formats"]) > 700
    assert any("CC BY 4.0" in line for line in data["about"])
    csv = data["formats"]["comma_separated_value"]
    assert "x-fmt/18" in csv["puid"]
    assert "text/csv" in csv["mime"]


def test_record_has_fuji_fields_after_category(fm):
    rec = fm.identify_file(SAMPLES / "plain.csv")
    keys = list(rec)
    assert keys[keys.index("category") + 1 : keys.index("category") + 6] == list(FUJI_FIELDS)
    assert rec["fuji_key"] == "comma_separated_value"
    assert rec["level"] == ["scientific format", "archive format"]
    assert rec["lifecycle"] == "active"
    assert rec["introduced"] == "1970s"
    assert rec["discipline"] == ["interdisciplinary"]


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("nasa_ames.na", "nasa_ames"),
        ("badc.csv", "badc_csv"),
        ("sdn.txt", "seadatanet_odv_ascii"),
        ("ctd_cdf1.nc", "network_common_data_form"),
        ("stations.dbf", "dbase_table_for_esri_shapefile"),
        ("eeg.vhdr", "brainvision_data_exchange_format"),
    ],
)
def test_samples(fm, name, key):
    assert fm.identify_file(SAMPLES / name)["fuji_key"] == key


def test_same_fields_for_bytes_and_file_lists(fm):
    path = SAMPLES / "nasa_ames.na"
    by_bytes = fm.identify(path.read_bytes(), path.name)
    ((_, by_list),) = fm.identify_files([str(path)])
    for field in FUJI_FIELDS:
        assert by_bytes[field] == by_list[field] == fm.identify_file(path)[field]


def test_not_listed_gives_none(fm):
    rec = fm.identify(b"\x00\x01\x02\x03" * 10, "x.bin")
    for field in FUJI_FIELDS:
        assert field in rec
        assert rec[field] is None


@pytest.fixture
def small_list(tmp_path):
    formats = {
        "excel": {"name": "Excel", "puid": ["fmt/61", "fmt/214"], "mime": ["application/vnd.ms-excel", "x/b"]},
        "ooxml": {"name": "OOXML", "puid": ["fmt/214"], "mime": ["x/a"], "reason": ["open format"]},
        "xml": {"name": "XML", "puid": ["fmt/101"], "mime": ["application/xml", "text/xml"]},
        "xsd": {"name": "XSD", "mime": ["application/xml"]},
    }
    path = tmp_path / "list.json"
    path.write_text(json.dumps({"about": [], "formats": formats}), encoding="utf-8")
    return str(path)


def test_lookup_rules(small_list):
    # an identifier listed first in an entry wins; then the entry with fewer identifiers (more specific)
    assert fuji_entry(["fmt/214"], small_list)[0] == "ooxml"
    assert fuji_entry(["application/xml"], small_list)[0] == "xsd"
    # the order of the identifiers given decides: PUID before MIME type
    assert fuji_entry(["fmt/101", "application/xml"], small_list)[0] == "xml"
    # MIME parameters and case are ignored; unknown identifiers are skipped
    assert fuji_entry([None, "x/unknown", "Application/VND.ms-excel; version=8"], small_list)[0] == "excel"
    assert fuji_fields(["fmt/214"], small_list) == {
        "fuji_key": "ooxml",
        "level": ["open format"],
        "lifecycle": None,
        "introduced": None,
        "discipline": [],
    }


def test_missing_list_gives_none(tmp_path):
    assert fuji_fields(["text/csv"], str(tmp_path / "missing.json")) == dict.fromkeys(FUJI_FIELDS)


def test_converter(tmp_path):
    pytest.importorskip("yaml")
    spec = importlib.util.spec_from_file_location(
        "update_fuji_formats", Path(__file__).parent.parent / "tools" / "update_fuji_formats.py"
    )
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    source = tmp_path / "types.yaml"
    source.write_text(
        "# F-UJI file types\n# Licence: CC BY 4.0\nb_format:\n  name: B\n  puid: []\n  mime:\n  - x/b\n"
        "  discipline: &d\n  - interdisciplinary\n  comment: not copied\na_format:\n  name: A\n  discipline: *d\n",
        encoding="utf-8",
    )
    target = tmp_path / "out.json"
    assert tool.convert(source, target) == 2
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["about"] == ["F-UJI file types", "Licence: CC BY 4.0"]
    assert list(data["formats"]) == ["a_format", "b_format"]
    assert data["formats"]["b_format"] == {"name": "B", "mime": ["x/b"], "discipline": ["interdisciplinary"]}
