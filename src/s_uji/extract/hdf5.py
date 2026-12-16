"""Stage 7 (optional extra): HDF5 and the formats built on it (NetCDF-4, MATLAB 7.3, NeXus, AnnData, Loom, ...).

Needs pyfive (pure Python, preferred: no C code parses the file) or h5py: pip install s-uji-fair[extract]. Without
either, HDF5 files give no report, as before. Datasets are the variables (path without the leading "/", long name,
standard name and unit from their attributes); the attributes of the root group are the metadata (ACDD/CF names as
for netCDF classic, all of them in metadata_raw). Only metadata are read, no data. A cut file (head and tail) is read
as far as its metadata lie in the bytes available.
"""

from __future__ import annotations

import io

from .base import DataContentReport, DataVariable, extractor

HDF5_MAGIC = b"\x89HDF\r\n\x1a\n"
MAX_OBJECTS = 10_000  # groups and datasets visited
MAX_ATTR_TEXT = 10_000
_UNIT_KEYS = ("units", "unit", "UNITS", "Units", "UNIT")
_LONG_KEYS = ("long_name", "description", "longname", "LongName", "title", "Description")
_NETCDF_DIMENSION = "This is a netCDF dimension but not a netCDF variable"


def hdf5_offset(data: bytes):
    """Offset of the HDF5 superblock (0, 512, 1024, ...: after a user block), or None."""
    offset = 0
    while offset + 8 <= len(data) and offset <= 1 << 20:
        if data[offset : offset + 8] == HDF5_MAGIC:
            return offset
        offset = 512 if offset == 0 else offset * 2
    return None


def backend():
    """(name, open function) of the HDF5 library to use, or (None, None)."""
    try:
        import pyfive

        return "pyfive", lambda fh: pyfive.File(fh)
    except ImportError:
        pass
    try:
        import h5py

        return "h5py", lambda fh: h5py.File(fh, "r")
    except ImportError:
        return None, None


def attr_text(value):
    """Text of an attribute value (bytes, numpy scalars and arrays), None for references and the like."""
    try:
        if hasattr(value, "tolist"):
            value = value.tolist()
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace").rstrip("\x00").strip()
        if isinstance(value, (list, tuple)):
            parts = [attr_text(v) for v in value[:100]]
            if any(p is None for p in parts):
                return None
            return ", ".join(parts)
        if isinstance(value, (str, int, float, bool)):
            return str(value).strip()
    except (UnicodeDecodeError, ValueError, TypeError):
        return None
    return None


def attributes(obj) -> dict:
    out = {}
    try:
        names = list(obj.attrs.keys())
    except Exception:  # noqa: BLE001  (attribute table not readable: cut file or unsupported feature)
        return out
    for key in names[:500]:
        try:
            text = attr_text(obj.attrs[key])
        except Exception:  # noqa: BLE001, S112  (one unreadable attribute does not stop the others)
            continue
        if text is not None:
            out[str(key)] = text[:MAX_ATTR_TEXT]
    return out


def walk(root, skip=()) -> tuple:
    """([(path, attributes)] of the datasets, complete): breadth first, at most MAX_OBJECTS objects."""
    datasets, queue, seen, complete = [], [("", root)], 0, True
    while queue:
        prefix, group = queue.pop(0)
        try:
            names = list(group.keys())
        except Exception:  # noqa: BLE001
            complete = False
            continue
        for name in names:
            if prefix == "" and name in skip:
                continue
            seen += 1
            if seen > MAX_OBJECTS:
                return datasets, False
            path = f"{prefix}{name}"
            try:
                obj = group[name]
            except Exception:  # noqa: BLE001  (object header outside the bytes available, external link, ...)
                complete = False
                continue
            if hasattr(obj, "keys") and not hasattr(obj, "shape"):
                queue.append((path + "/", obj))
            else:
                datasets.append((path, attributes(obj)))
    return datasets, complete


def _first(attrs: dict, keys):
    return next((attrs[k] for k in keys if attrs.get(k)), None)


def hdf5_report(sample, skip=(), dataset_filter=None):
    """Report of the HDF5 file in the sample, or None (no library, no HDF5)."""
    from .binary_headers import acdd_metadata

    name, opener = backend()
    if opener is None or hdf5_offset(sample.head) is None:
        return None
    warnings = []
    if sample.is_complete:
        fh = io.BytesIO(sample.head)
    else:
        from ..containers import SparseFile

        fh = SparseFile(sample.head, sample.tail, sample.size)
        warnings.append("HDF5 file cut: objects outside the bytes available are missing")
    try:
        f = opener(fh)
    except Exception as e:  # noqa: BLE001  (superblock or root group not readable)
        return DataContentReport(complete=False, warnings=[f"HDF5 ({name}) could not be opened: {e}"])
    try:
        datasets, complete = walk(f, skip)
        root = attributes(f)
    finally:
        close = getattr(f, "close", None)
        if close:
            close()
    variables = []
    for path, attrs in datasets:
        if attrs.get("NAME", "").startswith(_NETCDF_DIMENSION):
            continue  # NetCDF-4 dimension without a variable
        if dataset_filter and not dataset_filter(path, attrs):
            continue
        variables.append(
            DataVariable(path, _first(attrs, _LONG_KEYS), attrs.get("standard_name"), _first(attrs, _UNIT_KEYS))
        )
    meta = acdd_metadata(root)
    raw = {k: v for k, v in root.items() if not k.startswith("_") and k not in ("DIMENSION_LIST", "REFERENCE_LIST")}
    raw["hdf5_library"] = name
    if "_NCProperties" in root:
        raw["netcdf"] = root["_NCProperties"]
    return DataContentReport(
        variables=variables,
        complete=complete and sample.is_complete,
        metadata=meta,
        metadata_raw=raw,
        warnings=warnings,
    )


@extractor(
    "hdf5",
    mimes=(
        "application/x-hdf5",
        "application/x-hdf",
        "application/vnd.hdfgroup.hdf5",
        "application/x-netcdf",
        "application/netcdf",
        "application/x-nexus",
        "application/hdf5",
        "application/x-h5",
        "text/x-hdf5",
        "application/nc",
    ),
    puids=("fmt/807", "fmt/286", "fmt/287", "fmt/282", "fmt/283"),
)
def hdf5(sample):
    """HDF5 / NetCDF-4 / NeXus and other HDF5-based files: datasets with their attributes, root attributes."""
    return hdf5_report(sample)
