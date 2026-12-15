"""7z container support (entry names from the header) and the ArcGIS container signatures: project (aprx), toolbox
(tbx, atbx) and map package (mpk). Inputs are generated here; the Esri sample files are optional external samples."""

import io
import json
import lzma
import struct
import zipfile
import zlib

import pytest
from external_samples import sample
from office_writers import compound_file

from s_uji import FileMatcher
from s_uji.identify.sevenzip import SevenZipError, entries


@pytest.fixture(scope="module")
def fm():
    return FileMatcher.cached()


def mime_of(rec):
    return rec["identifiers"][0]["value"] if rec["identifiers"] else None


# --- a small 7z writer: empty entries only, header plain or LZMA2-encoded ----------------------------------------
def number(n: int) -> bytes:
    """7z NUMBER (only the forms needed here)."""
    if n < 0x80:
        return bytes([n])
    if n < 0x4000:
        return bytes([0x80 | (n >> 8), n & 0xFF])
    return b"\xff" + struct.pack("<Q", n)


def files_header(names) -> bytes:
    n = len(names)
    empty = bytearray((n + 7) // 8)
    for i in range(n):
        empty[i // 8] |= 0x80 >> (i % 8)
    name_data = b"\x00" + b"".join(name.encode("utf-16-le") + b"\x00\x00" for name in names)
    out = b"\x01\x05" + number(n)  # kHeader, kFilesInfo
    out += b"\x0e" + number(len(empty)) + bytes(empty)  # kEmptyStream
    out += b"\x11" + number(len(name_data)) + name_data  # kName
    return out + b"\x00\x00"  # end of FilesInfo, end of Header


def seven_zip(names, encode=True, gap=0) -> bytes:
    """7z archive; `gap` bytes of (other) packed data lie before the header data."""
    header = files_header(names)
    packed = b""
    if encode:
        dict_byte = 16  # 2 << (16 // 2 + 11) = 1 MiB
        packed = lzma.compress(
            header, format=lzma.FORMAT_RAW, filters=[{"id": lzma.FILTER_LZMA2, "dict_size": 1 << 20}]
        )
        header = b"\x17"  # kEncodedHeader
        header += b"\x06" + number(gap) + number(1) + b"\x09" + number(len(packed)) + b"\x00"  # PackInfo
        header += b"\x07\x0b" + number(1) + b"\x00"  # UnpackInfo, one folder, not external
        header += number(1) + b"\x21\x21" + number(1) + bytes([dict_byte])  # 1 coder: LZMA2 with 1 property byte
        header += b"\x0c" + number(len(files_header(names))) + b"\x00"  # unpack size, end of UnpackInfo
        header += b"\x00"  # end of StreamsInfo
    start = struct.pack("<QQI", gap + len(packed), len(header), zlib.crc32(header))
    signature = b"7z\xbc\xaf\x27\x1c\x00\x04" + struct.pack("<I", zlib.crc32(start)) + start
    return signature + b"\x00" * gap + packed + header


MPK_NAMES = ["esriinfo/item.pkinfo", "esriinfo/iteminfo.xml", "v101/Water.mxd", "v101/Water.msd"]


@pytest.mark.parametrize("encode", [True, False])
def test_7z_entries(encode):
    data = seven_zip(["a/b.txt", "Ä/ü.bin"], encode)
    assert entries(lambda o, n: data[o : o + n], len(data)) == [("a/b.txt", True), ("Ä/ü.bin", True)]


def test_7z_broken_headers():
    data = seven_zip(["a.txt"])
    with pytest.raises(SevenZipError):
        entries(lambda o, n: data[o : o + n], len(data) - 1)  # header outside the archive
    bad = bytearray(data)
    bad[-3] ^= 0xFF
    with pytest.raises(SevenZipError):
        entries(lambda o, n: bytes(bad[o : o + n]), len(bad))  # CRC mismatch
    with pytest.raises(SevenZipError):
        entries(lambda o, n: b"PK\x03\x04" + b"\x00" * 28, 32)


def test_7z_written_by_py7zr():
    py7zr = pytest.importorskip("py7zr")
    for filters in (None, [{"id": py7zr.FILTER_COPY}], [{"id": py7zr.FILTER_LZMA}]):
        buf = io.BytesIO()
        with py7zr.SevenZipFile(buf, "w", filters=filters) as z:
            z.writestr(b"hello" * 100, "a/b.txt")
            z.writestr(b"x" * 3000, "dir/ü.bin")
        data = buf.getvalue()
        assert [n for n, _ in entries(lambda o, n, d=data: d[o : o + n], len(data))] == ["a/b.txt", "dir/ü.bin"]


def test_map_package(fm):
    rec = fm.identify(seven_zip(MPK_NAMES), "water.mpk")
    assert mime_of(rec) == "application/x-esri-map-package"
    assert rec["format_name"] == "ArcGIS Map Package (MPK)"
    assert rec["fuji_key"] == "esri_map_package"
    # same entries without a map document: a layer or tile package, stays 7z
    rec = fm.identify(seven_zip(MPK_NAMES[:2] + ["v101/Water.lyr"]), "water.lpk")
    assert mime_of(rec) == "application/x-7z-compressed"


def test_map_package_cut_to_head_and_tail(fm):
    names = MPK_NAMES + [f"v101/data.gdb/a{i:08x}.gdbtable" for i in range(2000)]
    data = seven_zip(names, gap=300_000)
    rec = fm.identify(data[:1000] + data[-100_000:], "water.mpk", size=len(data), head_len=1000)
    assert mime_of(rec) == "application/x-esri-map-package"


def test_arcgis_pro_project(fm):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("DocumentInfo.xml", "<CIMDocumentInfo xsi:type='typens:CIMDocumentInfo'/>")
        z.writestr("GISProject.json", json.dumps({"type": "CIMGISProject", "views": []}))
        z.writestr("Map/Map.json", "{}")
    rec = fm.identify(buf.getvalue(), "project.aprx")
    assert mime_of(rec) == "application/x-esri-arcgis-pro-project"
    assert rec["fuji_key"] == "arcgis_pro_project"


def test_arcgis_toolbox_tbx(fm):
    version = struct.pack("<HH", 6, 8) + b"\x00" * 10 + struct.pack("<I", 5) + "Tools".encode("utf-16-le")
    contents = struct.pack("<I", 4) + "tool".encode("utf-16-le") + b"\x00\x00" + b'<?xml version="1.0"?><metadata/>'
    data = compound_file({"Version": version, "Contents": contents, "Tool0": b"\x00" * 100})
    rec = fm.identify(data, "tools.tbx")
    assert mime_of(rec) == "application/x-esri-toolbox"
    assert rec["fuji_key"] == "esri_toolbox"
    other = compound_file({"Version": b"\x01\x00" + b"\x00" * 20, "Contents": contents})
    assert mime_of(fm.identify(other, "tools.tbx")) != "application/x-esri-toolbox"


EXPECTED = {
    "KestrelHabitatSuitability.aprx": ("application/x-esri-arcgis-pro-project", "arcgis_pro_project"),
    "water-distribution-network.mpk": ("application/x-esri-map-package", "esri_map_package"),
    "Incident_Analysis_Tools_pro.tbx": ("application/x-esri-toolbox", "esri_toolbox"),
    "Adjust_Sample_Data_Dates_Tools_pro.tbx": ("application/x-esri-toolbox", "esri_toolbox"),
    "Sample_Tools.tbx": ("application/x-esri-toolbox", "esri_toolbox"),
}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_esri_samples(fm, name):
    rec = fm.identify_file(sample("esri", name))
    assert (mime_of(rec), rec["fuji_key"]) == EXPECTED[name]
