"""Content extraction from binary headers (s_uji.extract.binary_headers) and the BrainVision header."""

import json
import struct
from pathlib import Path

import pytest

from s_uji import FileMatcher
from s_uji.extract import extract_content

SAMPLES = Path(__file__).parent / "samples" / "extract"


@pytest.fixture(scope="module")
def fm():
    return FileMatcher.cached()


def run(fm, name, head=None):
    """Extract from a sample; head=N: only the first N bytes plus the last 1000 (as F-UJI reads large files)."""
    data = (SAMPLES / name).read_bytes()
    if head is None or head + 1000 >= len(data):
        record = fm.identify(data, name)
        return extract_content(record, data)
    sample = data[:head] + data[-1000:]
    record = fm.identify(sample, name, size=len(data), head_len=head)
    return extract_content(record, sample, size=len(data), head_len=head)


def fake_record(mime=None, puid=None):
    return {"identifiers": [], "details": [{"puid": puid or mime, "mime": mime or ""}]}


def vars_of(report):
    return [(v.name, v.long_name, v.standard_name, v.unit) for v in report.variables]


CTD_VARS = [
    ("depth", "depth below sea surface", "depth", "m"),
    ("TEMP", "sea water temperature", "sea_water_temperature", "degree_Celsius"),
    ("PSAL", "practical salinity", None, "1"),
    ("station", None, None, None),
]
CTD_META = {
    "title": "Example CTD profile",
    "creator": ["Jane Doe"],
    "created_date": "2020-01-15T12:00:00",
    "modified_date": "2020-02-01",
    "summary": "Temperature and salinity measured with a CTD.",
    "keywords": ["temperature", "salinity", "CTD"],
    "license": "CC-BY-4.0",
    "object_identifier": "doi:10.1594/PANGAEA.999999",
    "coverage_spatial": ["lat 54.0 to 54.5, lon 10.0 to 10.5"],
    "coverage_temporal": "2020-01-01T00:00:00Z/2020-01-02T00:00:00Z",
    "creator_affiliation": "Example Institute",
    "project": "Example Project",
    "source": "CTD SBE 911plus",
    "contact": "jane@example.org",
}


# --- NetCDF classic -------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["ctd_cdf1.nc", "ctd_cdf2.nc", "ctd_cdf5.nc"])
def test_netcdf_classic(fm, name):
    report = run(fm, name)
    assert report.method == "netcdf-classic" and report.complete is True and report.warnings == []
    assert vars_of(report) == CTD_VARS
    assert report.metadata == CTD_META
    assert report.metadata_raw["Conventions"] == "CF-1.8, ACDD-1.3"
    assert report.metadata_raw["geospatial_lat_max"] == "54.5"
    assert "sea_water_temperature" in report.text and "degree_Celsius" in report.text


def test_amber_netcdf(fm):
    report = run(fm, "amber.nc")
    assert report.method == "netcdf-classic"
    assert vars_of(report) == [("time", None, None, "picosecond"), ("coordinates", None, None, "angstrom")]
    assert report.metadata == {"title": "Example trajectory", "software": "sander 20.0"}


def test_netcdf_header_in_head_of_large_file(fm):
    data = (SAMPLES / "ctd_cdf1.nc").read_bytes()
    big = data + bytes(10_000_000)  # data section far beyond the head: the header is still complete
    head, tail = big[:2000], big[-1000:]
    record = {"details": [{"puid": "fmt/282", "mime": "application/x-netcdf"}], "identifiers": []}
    report = extract_content(record, head + tail, size=len(big), head_len=len(head))
    assert report.complete is True and len(report.variables) == 4


def test_netcdf_header_truncated():
    data = (SAMPLES / "ctd_cdf1.nc").read_bytes()
    record = fake_record(puid="fmt/282")
    report = extract_content(record, data[:300] + data[-50:], size=len(data), head_len=300)
    assert report.complete is False and report.variables == []
    assert report.warnings == ["NetCDF header goes beyond the bytes available"]


# --- FITS -----------------------------------------------------------------------------------------------------------
def test_fits(fm):
    report = run(fm, "obs.fits")
    assert report.method == "fits" and report.complete is True
    assert vars_of(report) == [
        ("PRIMARY", "intensity", None, "adu"),
        ("TIME", None, None, "s"),
        ("FLUX", None, None, "Jy"),
        ("FLAG", None, None, None),
    ]
    assert report.metadata == {
        "creator": ["Jane Doe"],
        "contributor": ["John Smith"],
        "created_date": "2020-02-01",
        "coverage_temporal": "2020-01-15T22:00:00",
        "creator_affiliation": "Example Observatory",
        "source": "Example 1m CCD42",
        "software": "astropy",
    }
    assert report.metadata_raw["OBJECT"] == "M31"
    assert "NAXIS" not in report.metadata_raw and "BITPIX" not in report.metadata_raw


def test_fits_second_hdu_beyond_head(fm):
    report = run(fm, "obs.fits", head=2880 * 2)  # primary header and data only
    assert report.complete is False
    assert [v.name for v in report.variables] == ["PRIMARY"]
    assert report.metadata["creator"] == ["Jane Doe"]


# --- dBASE ----------------------------------------------------------------------------------------------------------
def test_dbase(fm):
    report = run(fm, "stations.dbf")
    assert report.method == "dbase" and report.complete is True
    assert [v.name for v in report.variables] == ["STATION", "DEPTH", "TEMP"]
    assert report.metadata == {} and report.text == "STATION DEPTH TEMP"


def test_dbase_level7():
    hdr = bytearray(68)
    hdr[0] = 0x04
    fields = [b"LONG_FIELD_NAME_LEVEL7", b"X"]
    struct.pack_into("<H", hdr, 8, 68 + 48 * len(fields) + 1)
    for name in fields:
        desc = bytearray(48)
        desc[: len(name)] = name
        desc[32:33] = b"N"
        hdr += desc
    hdr += b"\r"
    report = extract_content(fake_record(puid="x-fmt/271"), bytes(hdr))
    assert [v.name for v in report.variables] == ["LONG_FIELD_NAME_LEVEL7", "X"]


# --- EDF / BDF / GDF ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["eeg.edf", "eeg.bdf"])
def test_edf_bdf(fm, name):
    report = run(fm, name)
    assert report.method == "edf-bdf" and report.complete is True
    assert vars_of(report) == [("EEG Fp1", "AgAgCl electrode", None, "uV"), ("Temp body", "thermistor", None, "degC")]
    assert report.metadata == {
        "contributor": ["Tech Nician"],
        "coverage_temporal": "2020-01-15",
        "project": "STUDY-7",
        "source": "Amp 1000",
    }


@pytest.mark.parametrize("name", ["eeg.edf", "eeg.bdf", "emg.gdf", "cells.fcs"])
def test_no_patient_data(fm, name):
    out = json.dumps(run(fm, name).as_dict())
    assert "Secret" not in out and "P-0001" not in out


def test_gdf(fm):
    report = run(fm, "emg.gdf")
    assert report.method == "gdf"
    assert vars_of(report) == [("EMG left", "surface electrode", None, "mV"), ("ECG", "surface electrode", None, "mV")]
    assert report.metadata_raw == {"version": "GDF 2.20", "recording": "Recording 42"}


# --- FCS ------------------------------------------------------------------------------------------------------------
def test_fcs(fm):
    report = run(fm, "cells.fcs")
    assert report.method == "fcs" and report.complete is True
    assert vars_of(report) == [
        ("FSC-A", None, None, None),
        ("SSC-A", None, None, None),
        ("FL1-A", "CD4 FITC", None, None),
    ]
    assert report.metadata == {
        "creator": ["Jane Doe"],
        "contributor": ["John Smith"],
        "coverage_temporal": "2020-01-15",
        "creator_affiliation": "Example Institute",
        "project": "Example Project",
        "source": "Example Cytometer",
    }
    assert "$P1N" not in report.metadata_raw and report.metadata_raw["$CYT"] == "Example Cytometer"


def test_fcs_doubled_delimiter():
    text = b"/$PAR/1/$P1N/A//B/$P1S/long/$COM/x//y/"
    head = b"FCS3.1    " + b"%8d" % 58 + b"%8d" % (58 + len(text) - 1) + b"       0       0       0       0"
    report = extract_content(fake_record("application/vnd.isac.fcs"), head + text)
    assert [v.name for v in report.variables] == ["A/B"] and report.metadata["summary"] == "x/y"


# --- NumPy ----------------------------------------------------------------------------------------------------------
def test_npy(fm):
    report = run(fm, "records.npy")
    assert report.method == "numpy"
    assert [v.name for v in report.variables] == ["time", "temp", "pos", "meta.station", "meta.depth"]


def test_npy_plain_and_object_arrays_read_no_data():
    for descr in ("'<f8'", "'|O'"):
        header = f"{{'descr': {descr}, 'fortran_order': False, 'shape': (3,), }}".encode()
        header += b" " * (-(10 + len(header) + 1) % 64) + b"\n"
        data = b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header + b"\x80\x04 not read"
        report = extract_content(fake_record(puid="fmt/2112"), data)
        assert report.method == "numpy" and report.variables == []
    code = b"__import__('os').system('x')  "  # literal_eval refuses code: header ignored, nothing is run
    bad = b"\x93NUMPY\x01\x00" + struct.pack("<H", len(code)) + code
    assert extract_content(fake_record(puid="fmt/2112"), bad) is None


def test_npz(fm):
    report = run(fm, "arrays.npz")
    assert report.method == "numpy-npz"
    assert [v.name for v in report.variables] == [
        "temperature",
        "salinity",
        "records.time",
        "records.temp",
        "records.pos",
        "records.meta.station",
        "records.meta.depth",
    ]


def test_other_zip_is_not_npz(fm, tmp_path):
    import zipfile

    p = tmp_path / "a.zip"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("readme.txt", "hello")
    data = p.read_bytes()
    report = extract_content(fm.identify(data, "a.zip"), data)
    assert report is None or report.method != "numpy-npz"


# --- BrainVision ----------------------------------------------------------------------------------------------------
def test_brainvision_header(fm):
    report = run(fm, "eeg.vhdr")
    assert report.method == "brainvision"
    assert [(v.name, v.unit) for v in report.variables] == [("Fp1", "µV"), ("Fp2", "µV"), ("EOG,", "mV")]
    assert report.metadata_raw["DataFile"] == "eeg.eeg"
    assert report.text.startswith("Brain Vision Data Exchange Header File Version 1.0")


def test_brainvision_marker_file_is_text():
    data = b"Brain Vision Data Exchange Marker File, Version 1.0\r\n[Marker Infos]\r\nMk1=New Segment,,1,1,0\r\n"
    report = extract_content(fake_record("biosig/brainvision"), data)
    assert report.method == "text" and report.variables == []


def test_binary_garbage_does_not_raise():
    for mime in ("application/x-netcdf", "application/fits", "biosig/edf", "biosig/gdf", "application/vnd.isac.fcs"):
        assert extract_content(fake_record(mime), b"\x00\x01garbage" * 10) is None
