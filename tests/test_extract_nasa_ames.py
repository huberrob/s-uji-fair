"""NASA Ames: the BADC example files for every file format index ($S_UJI_EXTRACT_SAMPLES/nasa_ames)."""

import pytest
from external_samples import sample

from s_uji import FileMatcher
from s_uji.extract import extract_content

SUBDIR = "nasa_ames"  # in the folder of $S_UJI_EXTRACT_SAMPLES (see external_samples.py)
OXYGEN = ["Molecular oxygen concentration", "Ozone concentration", "O(3P) concentration", "O(1D) concentration"]
CASES = {
    "FFI-1001-a.na": ["Pressure", "Total concentration", "Temperature"],
    "FFI-1001-b.na": ["Altitude", "Total concentration", "Temperature"],
    "FFI-1010.na": ["Altitude", *OXYGEN, "Pressure", "Air concentration"],
    "FFI-1020-a.na": ["Altitude", *OXYGEN, "Pressure", "Air concentration"],
    "FFI-1020-b.na": ["Altitude", *OXYGEN],
    "FFI-2010-a.na": ["Latitude", "Altitude", "Mean zonal wind", "Pressure"],
    "FFI-2010-b.na": ["Latitude", "Altitude", "Mean zonal wind", "Pressure"],
    "FFI-2010-c.na": ["Latitude", "Altitude", "Mean zonal wind"],
    "FFI-2110.na": ["Latitude", "Altitude", "Mean zonal wind", "Number of latitude points", "Pressure"],
    "FFI-2160.na": ["Time", "Site name", "NOX volume mixing ratio", "Ozone volume mixing ratio",
                    "Number of measurements", "Longitude", "Latitude", "Date", "Local time at t = 0"],
    "FFI-3010.na": ["Latitude", "Altitude", "Day number", "Temperature"],
    "FFI-4010.na": ["Longitude", "Latitude", "Altitude", "Universal time", "Temperature"],
}  # fmt: skip


@pytest.fixture(scope="module")
def fm():
    return FileMatcher.cached()


def run(fm, name, filename=None):
    data = sample(SUBDIR, name).read_bytes()
    return extract_content(fm.identify(data, filename or name), data)


@pytest.mark.parametrize("name", sorted(CASES))
def test_nasa_ames_ffi(fm, name):
    report = run(fm, name)
    assert report.method == "nasa-ames" and report.complete is True and report.warnings == []
    assert report.variable_names() == CASES[name]
    meta = report.metadata
    assert meta["creator"] == ["De Rudder, Anne"]
    assert meta["creator_affiliation"].startswith("Rutherford Appleton Laboratory")
    assert meta["project"] == "NERC Data Grid (NDG) project"
    assert meta["summary"].startswith(f"Example of FFI {name[4:8]}")
    assert report.metadata_raw["NCOM"].startswith("The files in")  # "included" / "incuded" (typo in FFI 2110)


def test_units_and_dates(fm):
    by = {v.name: v.unit for v in run(fm, "FFI-2160.na").variables}
    assert by["NOX volume mixing ratio"] == "ppbv" and by["Longitude"] == "degrees from Greenwich meridian"
    assert by["Site name"] is None and by["Local time at t = 0"] is None
    report = run(fm, "FFI-1001-a.na")
    assert {v.name: v.unit for v in report.variables}["Temperature"] == "degrees K"
    assert (report.metadata["coverage_temporal"], report.metadata["modified_date"]) == ("1976-01-01", "2002-10-30")
    assert report.metadata["source"] == "US Standard Atmosphere 1976"


def test_identified_by_content_not_extension(fm):
    report = run(fm, "FFI-4010.na", filename="FFI-4010.prn_")  # extension of the original files
    assert report.method == "nasa-ames" and report.variable_names() == CASES["FFI-4010.na"]
