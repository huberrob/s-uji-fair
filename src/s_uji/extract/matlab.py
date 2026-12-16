"""Stage 7: MATLAB MAT-files.

Level 5 (MATLAB 5 to 7.x, also compressed) and Level 4 with the standard library: the names of the stored variables
(for structs also their fields, as "struct.field"), class and size in metadata_raw; the text header (platform,
creation date) as metadata. Version 7.3 files are HDF5 and are read like HDF5 (needs pyfive or h5py). Only the
headers of the variables are read; compressed variables are decompressed just far enough for their name.
"""

from __future__ import annotations

import re
import struct
import zlib

from .base import DataContentReport, DataVariable, extractor
from .statistics import _dmy

MAX_VARS = 10_000
MAX_FIELDS = 1_000
_CLASSES = {1: "cell", 2: "struct", 3: "object", 4: "char", 5: "sparse", 6: "double", 7: "single", 8: "int8"}
_CLASSES.update({9: "uint8", 10: "int16", 11: "uint16", 12: "int32", 13: "uint32", 14: "int64", 15: "uint64"})
_CLASSES.update({16: "function", 17: "opaque"})
MI_INT8, MI_INT32, MI_UINT32, MI_MATRIX, MI_COMPRESSED = 1, 5, 6, 14, 15


def _element(buf: bytes, pos: int, order: str):
    """(type, data, next position) of a data element; small elements pack type and size into one word."""
    word = struct.unpack_from(order + "I", buf, pos)[0]
    if word >> 16:  # small data element: 2-byte size, 2-byte type, up to 4 bytes of data
        typ, size = word & 0xFFFF, word >> 16
        return typ, buf[pos + 4 : pos + 4 + size], pos + 8
    typ, size = struct.unpack_from(order + "II", buf, pos)
    end = pos + 8 + size
    if end > len(buf):
        raise IndexError("element beyond the bytes available")
    return typ, buf[pos + 8 : end], end + (-size % 8 if typ != MI_COMPRESSED else 0)


def matrix_header(body: bytes, order: str) -> dict:
    """Class, dimensions, name (and struct field names) of a miMATRIX element body."""
    _, flags, pos = _element(body, 0, order)
    cls = _CLASSES.get(struct.unpack_from(order + "I", flags, 0)[0] & 0xFF, "?") if len(flags) >= 4 else "?"
    _, dims, pos = _element(body, pos, order)
    shape = struct.unpack(order + f"{len(dims) // 4}i", dims[: len(dims) // 4 * 4])
    _, name, pos = _element(body, pos, order)
    info = {"class": cls, "dims": "x".join(str(d) for d in shape), "name": name.decode("latin-1", "replace")}
    if cls in ("struct", "object"):
        if cls == "object":
            _, _classname, pos = _element(body, pos, order)
        _, length, pos = _element(body, pos, order)
        flen = struct.unpack_from(order + "i", length, 0)[0] if len(length) >= 4 else 0
        _, names, pos = _element(body, pos, order)
        if 0 < flen <= 64:
            fields = [names[i : i + flen].split(b"\x00", 1)[0].decode("latin-1") for i in range(0, len(names), flen)]
            info["fields"] = [f for f in fields if f][:MAX_FIELDS]
    return info


def _compressed_matrix(data: bytes, order: str) -> dict:
    """Header of a compressed variable: decompress only the first part (name and field names come first)."""
    d = zlib.decompressobj()
    out = d.decompress(data, 64 * 1024)
    typ, size = struct.unpack_from(order + "II", out, 0)
    if typ != MI_MATRIX:
        return {}
    return matrix_header(out[8 : 8 + size], order)


def mat5_variables(data: bytes, order: str) -> tuple:
    """([variable info], complete) of a Level 5 file (data after the 128-byte header)."""
    out, pos = [], 128
    while pos + 8 <= len(data) and len(out) < MAX_VARS:
        typ, size = struct.unpack_from(order + "II", data, pos)
        end = pos + 8 + size
        body = data[pos + 8 : min(end, len(data))]
        try:
            if typ == MI_COMPRESSED:
                info = _compressed_matrix(body, order)
            elif typ == MI_MATRIX:
                if end > len(data):
                    return out, False
                info = matrix_header(body, order)
            else:
                info = {}
        except (struct.error, IndexError, zlib.error):
            return out, False
        if info:
            out.append(info)
        if end > len(data):
            return out, False
        pos = end + (-size % 8 if typ != MI_COMPRESSED else 0)
    return out, pos >= len(data)


def mat4_variables(data: bytes) -> tuple:
    """([variable info], complete) of a Level 4 file: matrices with a 20-byte header (MOPT, rows, cols, imagf,
    name length)."""
    out, pos = [], 0
    while pos + 20 <= len(data) and len(out) < MAX_VARS:
        for order in ("<", ">"):
            mopt, rows, cols, imagf, namelen = struct.unpack_from(order + "5i", data, pos)
            m, o, p, t = mopt // 1000, mopt // 100 % 10, mopt // 10 % 10, mopt % 10
            if 0 <= m <= 4 and o == 0 and 0 <= p <= 5 and 0 <= t <= 2 and rows >= 0 and cols >= 0 and 0 < namelen < 64:
                break
        else:
            return out, False
        name = data[pos + 20 : pos + 20 + namelen].split(b"\x00", 1)[0].decode("latin-1", "replace")
        item = (8, 4, 4, 2, 2, 1)[p]
        size = rows * cols * item * (2 if imagf else 1)
        out.append({"name": name, "class": ("double", "single", "int32", "int16", "uint16", "uint8")[p],
                    "dims": f"{rows}x{cols}"})  # fmt: skip
        pos += 20 + namelen + size
    return out, pos == len(data)


def _report(infos, complete, meta=None, raw=None, warnings=()):
    variables = []
    raw = dict(raw or {})
    for info in infos:
        variables.append(DataVariable(info["name"]))
        raw[f"{info['name']} class"] = f"{info.get('class', '?')} {info.get('dims', '')}".strip()
        for field in info.get("fields", []):
            variables.append(DataVariable(f"{info['name']}.{field}"))
    return DataContentReport(
        variables=variables, complete=complete, metadata=dict(meta or {}), metadata_raw=raw, warnings=list(warnings)
    )


_CREATED = re.compile(r"Created on:\s*(?:\w{3}\s+)?(\w{3})\s+(\d{1,2})\s+(\d{2}:\d{2}:\d{2})\s+(\d{4})")


def header_metadata(text: str) -> tuple:
    meta, raw = {}, {"header": text}
    m = re.search(r"Platform:\s*([^,]+)", text)
    if m:
        raw["platform"] = m.group(1).strip()
    m = _CREATED.search(text)
    if m:
        mon, day, hms, year = m.groups()
        meta["created_date"] = _dmy(f"{day} {mon} {year} {hms}")
    m = re.match(r"MATLAB ([\d.]+) MAT-file", text)
    if m:
        raw["version"] = m.group(1)
    return meta, raw


@extractor(
    "matlab",
    mimes=(
        "application/x-matlab-data",
        "application/matlab-mat",
        "application/x-mat",
        "application/x-matlab-workspace",
    ),
    puids=("fmt/806", "fmt/828", "x-fmt/317"),
)
def matlab(sample):
    """MAT-file Level 4, Level 5 (also compressed), 7.3 (HDF5)."""
    data = sample.head
    if data[:6] == b"MATLAB" and len(data) >= 128:
        text = data[:116].split(b"\x00", 1)[0].decode("latin-1", "replace").strip()
        meta, raw = header_metadata(text)
        if b"7.3 MAT-file" in data[:116] or data[512:520] == b"\x89HDF\r\n\x1a\n":
            from .hdf5 import hdf5_report

            report = hdf5_report(sample, skip=("#refs#", "#subsystem#"))
            if report is None:
                return None
            report.metadata.update({k: v for k, v in meta.items() if v})
            report.metadata_raw.update(raw)
            report.variables = [v for v in report.variables if "/" not in v.name] + [
                DataVariable(v.name.replace("/", ".")) for v in report.variables if "/" in v.name
            ]
            return report
        order = "<" if data[126:128] == b"IM" else ">"
        infos, complete = mat5_variables(data, order)
        warnings = [] if complete or not infos else ["MAT-file cut: variables after the head are missing"]
        return _report(infos, complete and sample.is_complete, meta, raw, warnings)
    infos, complete = mat4_variables(data)
    if not infos:
        return None
    return _report(infos, complete and sample.is_complete, {}, {"version": "4"})
