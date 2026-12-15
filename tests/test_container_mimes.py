"""Own container signatures report MIME types (no placeholder PUIDs), and OLE2 containers work without olefile."""

import builtins
import io
import struct
import zipfile
from pathlib import Path

import pytest
from office_writers import compound_file, workbook_biff8

from s_uji import FileMatcher

CUSTOM_CONTAINER = Path(__file__).parent.parent / "src" / "s_uji" / "signatures" / "droid" / "custom_container.xml"


@pytest.fixture(scope="module")
def fm():
    return FileMatcher.cached()


def zip_bytes(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in members.items():
            z.writestr(name, content)
    return buf.getvalue()


def test_no_placeholder_puids():
    assert 'Puid="custom/' not in CUSTOM_CONTAINER.read_text(encoding="utf-8")


PACKAGES = {
    "bagit": (
        {"bagit.txt": "BagIt-Version: 1.0\nTag-File-Character-Encoding: UTF-8\n", "data/a.txt": "x"},
        "application/x-bagit+zip",
        "bagit",
    ),
    "qdpx": (
        {"project.qde": '<?xml version="1.0"?><Project xmlns="urn:QDA-XML:project:1.0" name="p"/>'},
        "application/x-refi-qda-project+zip",
        "rotterdam_exchange_format_initiative_qualitative_data_analysis",
    ),
    "atlasti": (
        {
            "project.aprx": '﻿<?xml version="1.0"?><storedHU xmlns="http://www.atlasti.com/hu/desktop/ns2015"/>',
            "contents/x.txt": "x",
        },
        "application/x-atlasti-bundle+zip",
        "atlas_ti_copy_bundle",
    ),
    "dcp-interop": (
        {
            "ASSETMAP": '<AssetMap xmlns="http://www.digicine.com/PROTO-ASDCP-AM-20040311#"/>',
            "VOLINDEX": '<VolumeIndex xmlns="http://www.digicine.com/PROTO-ASDCP-VL-20040311#"/>',
        },
        "application/x-digital-cinema-package+zip",
        "digital_cinema_package",
    ),
    "dcp-smpte": (
        {
            "ASSETMAP.xml": '<AssetMap xmlns="http://www.smpte-ra.org/schemas/429-9/2007/AM"/>',
            "VOLINDEX.xml": '<VolumeIndex xmlns="http://www.smpte-ra.org/schemas/429-9/2007/AM"/>',
        },
        "application/x-digital-cinema-package+zip",
        "digital_cinema_package",
    ),
}


@pytest.mark.parametrize("kind", sorted(PACKAGES))
def test_packages_have_mime_and_fuji_key(fm, kind):
    members, mime, key = PACKAGES[kind]
    rec = fm.identify(zip_bytes(members), "package.zip")
    assert rec["identifiers"][0]["value"] == mime
    assert rec["fuji_key"] == key


@pytest.fixture
def without_olefile(monkeypatch):
    real = builtins.__import__

    def fake(name, *args, **kw):
        if name == "olefile":
            raise ImportError(name)
        return real(name, *args, **kw)

    monkeypatch.setattr(builtins, "__import__", fake)


TOOLBOX = {
    "Version": struct.pack("<HH", 6, 8) + b"\x00" * 10 + struct.pack("<I", 5) + "Tools".encode("utf-16-le"),
    "Contents": struct.pack("<I", 4) + "tool".encode("utf-16-le") + b"\x00\x00<metadata/>",
    "Tool0": b"\x00" * 100,
}


def xls_bytes():
    workbook = workbook_biff8({"Data": [(0, 0, "Depth [m]")]}, ["Depth [m]"]) + b"\x00" * 5000
    return compound_file({"Workbook": workbook, "\x05SummaryInformation": b"\xfe\xff" + b"\x00" * 100})


@pytest.mark.parametrize(
    ("make", "expected"),
    [(lambda: compound_file(TOOLBOX), "application/x-esri-toolbox"), (xls_bytes, "fmt/61")],
)
def test_ole2_containers_without_olefile(fm, without_olefile, tmp_path, make, expected):
    data = make()
    rec = fm.identify(data, "x.bin")
    assert expected in [i["value"] for i in rec["identifiers"]]
    path = tmp_path / "x.bin"
    path.write_bytes(data)
    assert expected in [i["value"] for i in fm.identify_file(path)["identifiers"]]


def test_broken_ole2_without_olefile(fm, without_olefile):
    data = compound_file(TOOLBOX)[:600]  # header and a bit: directory missing
    rec = fm.identify(data, "x.tbx")
    assert rec["identifiers"][0]["value"] == "fmt/111"
