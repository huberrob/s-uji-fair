"""BADC-CSV: real files from CEDA/BADC ($S_UJI_EXTRACT_SAMPLES/badc)."""

import pytest
from external_samples import sample

from s_uji import FileMatcher
from s_uji.extract import extract_content

SUBDIR = "badc"  # in the folder of $S_UJI_EXTRACT_SAMPLES (see external_samples.py)
MIDAS = "midas-open_uk-hourly-rain-obs_dv-202007_dumfriesshire_01023_eskdalemuir_qcv-1_2018.csv"
METDB = ["ukmo-metdb_lndsyn_20240202.csv", "ukmo-metdb_lndsyn_20240202_1.csv"]


@pytest.fixture(scope="module")
def fm():
    return FileMatcher.cached()


def run(fm, name):
    data = sample(SUBDIR, name).read_bytes()
    return extract_content(fm.identify(data, name), data)


def test_midas_open(fm):
    report = run(fm, MIDAS)
    assert report.method == "badc-csv" and report.complete is True and report.warnings == []
    assert report.variable_names() == [
        "ob_end_time", "id", "id_type", "ob_hour_count", "version_num", "met_domain_name", "src_id", "rec_st_ind",
        "prcp_amt", "prcp_dur", "prcp_amt_q", "prcp_dur_q", "prcp_amt_j", "meto_stmp_time", "midas_stmp_etime",
    ]  # fmt: skip
    by = {v.name: v for v in report.variables}
    assert (by["prcp_amt"].long_name, by["prcp_amt"].unit) == ("Precipitation amount", "mm")
    assert by["prcp_dur"].long_name == "Precipitation duration"  # trailing blank in the file
    assert report.metadata == {
        "title": "uk-hourly-rain-obs",
        "creator": ["Met Office"],
        "modified_date": "2020-07-15",
        "coverage_spatial": ["eskdalemuir", "55.312, -3.207"],
        "coverage_temporal": "2018-01-01T00:00:00/2018-12-31T23:59:59",
        "project": "Met Office MIDAS Open: UK Land Surface Stations Data",
        "source": "Met Office MIDAS database",
    }
    raw = report.metadata_raw
    assert raw["midas_station_id"] == "01023" and raw["height"] == "236, m"
    assert len(raw["comments"].splitlines()) == 3


@pytest.mark.parametrize("name", METDB)
def test_metdb_land_synop(fm, name):
    report = run(fm, name)
    assert report.method == "badc-csv" and report.complete is True and report.warnings == []
    assert report.variable_names() == [str(i) for i in range(1, 147)]  # columns are numbered
    by = {v.name: v for v in report.variables}
    assert (by["28"].long_name, by["28"].standard_name, by["28"].unit) == ("Air temperature", "air_temperature", "K")
    assert (by["65"].long_name, by["65"].standard_name) == ("Pressure at mean sea level", "air_pressure_at_sea_level")
    assert by["137"].standard_name == "cloud_base_altitude"  # with and without vocabulary cell
    assert by["146"].standard_name is None
    assert "air_pressure_at_sea_level" in report.text and "Pressure at mean sea level" in report.text
    assert report.metadata == {
        "title": "UK Met Office MetDB Land SYNOP message",
        "creator": ["G A Parton"],
        "modified_date": "2024-02-03T23:05:53",
        "coverage_spatial": ["Global Synoptic station network", "global"],
        "coverage_temporal": "2024-02-02",
        "creator_affiliation": "British Atmospheric Data Centre",
        "project": "Met Office forcasting system",
        "source": "UK Met Office MetDB",
    }
    # an unquoted comma splits the reference over several cells; the raw value joins them again
    assert report.metadata_raw["reference"].startswith("UK Meteorological Office. MetDB Land SYNOP data, [Internet].")
    assert len(report.metadata_raw["history"].splitlines()) == 5
