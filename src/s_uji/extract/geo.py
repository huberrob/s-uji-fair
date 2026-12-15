"""Stage 5 (standard library part): geodata in binary and grid formats.

GeoTIFF (also BigTIFF and Cloud Optimized GeoTIFF): bands as variables (name and unit from the GDAL_METADATA tag),
coordinate reference system from the GeoKeys, extent from tie point and pixel scale or the model transformation,
TIFF text tags as metadata. ESRI shapefile (.shp header, zipped shapefile with .dbf and .prj), ESRI ASCII grid, ESRI
projection file (.prj) and FlatGeobuf (header with columns, envelope and CRS). No pixel or feature data are decoded.

coverage_spatial is given as "W S E N" in degrees only where the CRS is geographic; for projected or unknown CRS the
extent goes to metadata_raw (bbox, crs).
"""

from __future__ import annotations

import math
import posixpath
import re
import struct
import zipfile
from xml.etree import ElementTree

from .base import DataContentReport, DataVariable, extractor, parse_date

MAX_TIFF_VALUES = 1_000_000  # values of one TIFF tag read at most
MAX_TEXT_TAG = 1024 * 1024


def _report(variables, complete, meta=None, raw=None, warnings=()):
    return DataContentReport(
        variables=list(variables),
        complete=complete,
        metadata=dict(meta or {}),
        metadata_raw={k: str(v) for k, v in (raw or {}).items() if v not in (None, "")},
        warnings=list(warnings),
    )


class Unavailable(Exception):
    """Bytes outside the head and tail of the file (or beyond its end)."""


def reader(sample):
    """read(offset, n) over the head and tail of a FileSample."""
    head, tail, size = sample.head, sample.tail, sample.size
    tail_start = size - len(tail)

    def read(offset: int, n: int) -> bytes:
        if n < 0 or offset < 0 or offset + n > size:
            raise Unavailable("outside the file")
        if offset + n <= len(head):
            return head[offset : offset + n]
        if tail and offset >= tail_start:
            return tail[offset - tail_start : offset - tail_start + n]
        raise Unavailable("outside the bytes available")

    return read


def fmt_num(v: float) -> str:
    return f"{v:.10g}"


def bbox_text(box) -> str:
    return " ".join(fmt_num(v) for v in box)


def is_lonlat(box) -> bool:
    w, s, e, n = box
    return -180.000001 <= w <= e <= 360.000001 and -90.000001 <= s <= n <= 90.000001


# --- projected coordinates to longitude / latitude (UTM and Web Mercator) -----------------------------------------
_A, _F = 6378137.0, 1 / 298.257223563  # WGS 84 (GRS 80 differs by 0.1 mm here)


def _utm_inverse(x: float, y: float, zone: int, south: bool) -> tuple:
    """(lon, lat) in degrees of UTM easting/northing: inverse transverse Mercator with Krueger's series to n^3
    (Karney 2011), accurate to well below a metre within the zone."""
    k0, n = 0.9996, _F / (2 - _F)
    big_a = _A / (1 + n) * (1 + n**2 / 4 + n**4 / 64)
    beta = (n / 2 - 2 * n**2 / 3 + 37 * n**3 / 96, n**2 / 48 + n**3 / 15, 17 * n**3 / 480)
    delta = (2 * n - 2 * n**2 / 3 - 2 * n**3, 7 * n**2 / 3 - 8 * n**3 / 5, 56 * n**3 / 15)
    xi = (y - (10_000_000.0 if south else 0.0)) / (k0 * big_a)
    eta = (x - 500_000.0) / (k0 * big_a)
    xi_p = xi - sum(b * math.sin(2 * j * xi) * math.cosh(2 * j * eta) for j, b in enumerate(beta, 1))
    eta_p = eta - sum(b * math.cos(2 * j * xi) * math.sinh(2 * j * eta) for j, b in enumerate(beta, 1))
    chi = math.asin(max(-1.0, min(1.0, math.sin(xi_p) / math.cosh(eta_p))))
    lat = chi + sum(d * math.sin(2 * j * chi) for j, d in enumerate(delta, 1))
    lon = math.atan2(math.sinh(eta_p), math.cos(xi_p))
    return math.degrees(lon) + zone * 6 - 183, math.degrees(lat)


def _mercator_inverse(x: float, y: float) -> tuple:
    return math.degrees(x / _A), math.degrees(2 * math.atan(math.exp(y / _A)) - math.pi / 2)


def projection_of(crs: str):
    """Inverse function (x, y) -> (lon, lat) for UTM (WGS 84 EPSG:326xx/327xx, ETRS89 EPSG:258xx, or a WKT name
    with "UTM zone NN[N|S]") and Web Mercator (EPSG:3857); None for other CRS."""
    text = str(crs or "")
    m = re.search(r"EPSG:+(\d+)$", text) or re.search(r"EPSG/0/(\d+)$", text)
    code = int(m.group(1)) if m else None
    if code and (32601 <= code <= 32660 or 32701 <= code <= 32760):
        zone, south = code % 100, code >= 32701
        return lambda x, y: _utm_inverse(x, y, zone, south)
    if code and 25828 <= code <= 25838:
        zone = code - 25800
        return lambda x, y: _utm_inverse(x, y, zone, False)
    if code in (3857, 900913, 3785):
        return _mercator_inverse
    m = re.search(r"UTM[ _]zone[ _](\d{1,2})\s*([NS])", text, re.IGNORECASE)
    if m and 1 <= int(m.group(1)) <= 60:
        zone, south = int(m.group(1)), m.group(2).upper() == "S"
        return lambda x, y: _utm_inverse(x, y, zone, south)
    return None


def lonlat_box(box, crs):
    """(W, S, E, N) in degrees of a projected extent (edges sampled at 9 points), or None."""
    inverse = projection_of(crs)
    if inverse is None or box is None:
        return None
    x1, y1, x2, y2 = box
    pts = [inverse(x1 + (x2 - x1) * i / 8, y) for i in range(9) for y in (y1, y2)]
    pts += [inverse(x, y1 + (y2 - y1) * i / 8) for i in range(9) for x in (x1, x2)]
    lons, lats = [p[0] for p in pts], [p[1] for p in pts]
    out = (min(lons), min(lats), max(lons), max(lats))
    return tuple(round(v, 6) for v in out) if is_lonlat(out) else None


# --- TIFF / GeoTIFF ---------------------------------------------------------------------------------------------
_TIFF_TYPES = {1: "B", 2: "s", 3: "H", 4: "I", 5: "II", 6: "b", 7: "B", 8: "h", 9: "i", 10: "ii", 11: "f", 12: "d"}
_TIFF_TYPES.update({16: "Q", 17: "q", 18: "Q"})
_TEXT_TAGS = {269: "DocumentName", 270: "ImageDescription", 305: "Software", 306: "DateTime", 315: "Artist"}
_TEXT_TAGS.update({316: "HostComputer", 33432: "Copyright", 42113: "GDAL_NODATA"})
_GEO_TAGS = {33550, 33922, 34264, 34735}
GEOKEY_NAMES = {
    1024: "GTModelType",
    1025: "GTRasterType",
    1026: "GTCitation",
    2048: "GeographicType",
    2049: "GeogCitation",
    2050: "GeogGeodeticDatum",
    2051: "GeogPrimeMeridian",
    2052: "GeogLinearUnits",
    2054: "GeogAngularUnits",
    2056: "GeogEllipsoid",
    2057: "GeogSemiMajorAxis",
    2058: "GeogSemiMinorAxis",
    2059: "GeogInvFlattening",
    3072: "ProjectedCSType",
    3073: "PCSCitation",
    3074: "Projection",
    3075: "ProjCoordTrans",
    3076: "ProjLinearUnits",
    4096: "VerticalCSType",
}


def tiff_ifd(read, size: int) -> tuple:
    """(byte order, {tag: (type, count, inline bytes, inline size)}, bigtiff) of the first IFD of a TIFF/BigTIFF."""
    head = read(0, 16 if size >= 16 else 8)
    order = {b"II": "<", b"MM": ">"}.get(head[:2])
    if order is None:
        raise Unavailable("not a TIFF")
    magic = struct.unpack_from(order + "H", head, 2)[0]
    if magic == 42:
        big, offset = False, struct.unpack_from(order + "I", head, 4)[0]
        n = struct.unpack(order + "H", read(offset, 2))[0]
        entries, entry_size = read(offset + 2, 12 * n), 12
    elif magic == 43:
        big, offset = True, struct.unpack_from(order + "Q", head, 8)[0]
        n = struct.unpack(order + "Q", read(offset, 8))[0]
        if n > 100_000:
            raise Unavailable("too many TIFF tags")
        entries, entry_size = read(offset + 8, 20 * n), 20
    else:
        raise Unavailable("not a TIFF")
    tags = {}
    for i in range(n):
        e = entries[i * entry_size : (i + 1) * entry_size]
        if big:
            tag, typ, count = struct.unpack_from(order + "HHQ", e)
            inline, value = e[12:20], 8
        else:
            tag, typ, count = struct.unpack_from(order + "HHI", e)
            inline, value = e[8:12], 4
        tags[tag] = (typ, count, inline, value)
    return order, tags, big


def tiff_values(read, order: str, entry, big: bool):
    """Values of one tag (tuple; str for ASCII). Raises Unavailable if they lie outside the bytes available."""
    typ, count, inline, inline_size = entry
    code = _TIFF_TYPES.get(typ)
    if code is None or count > MAX_TIFF_VALUES:
        return None
    item = struct.calcsize(order + code)
    nbytes = item * count
    if nbytes <= inline_size:
        raw = inline[:nbytes]
    else:
        offset = struct.unpack(order + ("Q" if big else "I"), inline)[0]
        if typ == 2:
            nbytes = min(nbytes, MAX_TEXT_TAG)
        raw = read(offset, nbytes)
    if typ == 2:
        return raw.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
    values = struct.unpack(order + code * (len(raw) // item), raw[: len(raw) // item * item])
    if typ in (5, 10):  # rationals
        values = tuple(values[i] / values[i + 1] if values[i + 1] else 0.0 for i in range(0, len(values), 2))
    return values


def geokeys(directory, doubles, ascii_params) -> dict:
    """GeoKey id -> value (int, float tuple or text) from the GeoKeyDirectory."""
    keys = {}
    if not directory or len(directory) < 4:
        return keys
    n = directory[3]
    for i in range(min(n, (len(directory) - 4) // 4)):
        key, location, count, value = directory[4 + 4 * i : 8 + 4 * i]
        if location == 0:
            keys[key] = value
        elif location == 34736 and doubles:
            keys[key] = tuple(doubles[value : value + count])
        elif location == 34737 and ascii_params:
            keys[key] = ascii_params[value : value + count].rstrip("|").strip()
    return keys


def tiff_extent(width, height, scale, tiepoint, transform, pixel_is_point):
    """(xmin, ymin, xmax, ymax) of the raster in model coordinates, or None."""
    shift = 0.5 if pixel_is_point else 0.0
    corners = [(-shift, -shift), (width - shift, -shift), (-shift, height - shift), (width - shift, height - shift)]
    if transform and len(transform) >= 8:
        a, b, _c, d, e, f, _g, h = transform[:8]
        pts = [(a * i + b * j + d, e * i + f * j + h) for i, j in corners]
    elif scale and tiepoint and len(scale) >= 2 and len(tiepoint) >= 6:
        sx, sy = scale[0], scale[1]
        ti, tj, _tk, x, y, _z = tiepoint[:6]
        pts = [(x + (i - ti) * sx, y - (j - tj) * sy) for i, j in corners]
    else:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def gdal_metadata(xml: str) -> tuple:
    """({band index: {role: value}}, {dataset item: value}) of the GDAL_METADATA tag."""
    bands, items = {}, {}
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        return bands, items
    for item in root.iter("Item"):
        name, value = item.get("name") or "", (item.text or "").strip()
        sample, role = item.get("sample"), item.get("role")
        if sample is not None and sample.isdigit():
            bands.setdefault(int(sample), {})[role or name.lower()] = value
        elif name and value:
            items[name] = value
    return bands, items


def _first(values: dict, tag: int):
    return (values.get(tag) or (None,))[0]


@extractor(
    "geotiff",
    mimes=("image/geotiff", "image/tiff", "image/x-tiff"),
    puids=("fmt/155", "fmt/353", "fmt/1917", "fmt/7", "fmt/8", "fmt/9", "fmt/10"),
)
def geotiff(sample):
    """GeoTIFF / COG / BigTIFF with GeoKeys: bands, CRS, extent, text tags. Plain TIFF images return None."""
    read = reader(sample)
    try:
        order, tags, big = tiff_ifd(read, sample.size)
    except (Unavailable, struct.error):
        return None
    if not _GEO_TAGS & set(tags):
        return None
    warnings, values = [], {}
    for tag in (256, 257, 277, 33550, 33922, 34264, 34735, 34736, 34737, 42112, *_TEXT_TAGS):
        if tag in tags:
            try:
                values[tag] = tiff_values(read, order, tags[tag], big)
            except (Unavailable, struct.error):
                warnings.append(f"TIFF tag {tag} outside the bytes available")
    width, height, bands = (_first(values, tag) for tag in (256, 257, 277))
    bands = bands or 1
    keys = geokeys(values.get(34735), values.get(34736), values.get(34737) or "")
    raw = {GEOKEY_NAMES.get(k, f"GeoKey{k}"): (fmt_num(v[0]) if isinstance(v, tuple) and len(v) == 1 else v)
           for k, v in keys.items()}  # fmt: skip
    raw.update({name: values.get(tag) for tag, name in _TEXT_TAGS.items()})
    projected, geographic = keys.get(3072), keys.get(2048)
    crs = None
    if projected and projected != 32767:
        crs = f"EPSG:{projected}"
    elif geographic and geographic != 32767:
        crs = f"EPSG:{geographic}"
    raw["crs"] = crs or keys.get(3073) or keys.get(2049) or keys.get(1026)
    meta = {}
    extent = None
    if width and height:
        extent = tiff_extent(
            width, height, values.get(33550), values.get(33922), values.get(34264), keys.get(1025) == 2
        )
    if extent:
        raw["bbox"] = bbox_text(extent)
        geographic_crs = keys.get(1024) == 2 or (geographic and not projected)
        if geographic_crs and is_lonlat(extent):
            meta["coverage_spatial"] = [bbox_text(extent)]
        elif (box := lonlat_box(extent, raw["crs"])) is not None:
            meta["coverage_spatial"] = [bbox_text(box)]
    band_meta, items = gdal_metadata(values.get(42112) or "") if values.get(42112) else ({}, {})
    raw.update(items)
    variables = []
    for i in range(min(int(bands), 10_000)):
        b = band_meta.get(i, {})
        name = b.get("description") or f"band_{i + 1}"
        variables.append(DataVariable(name, unit=b.get("unittype") or b.get("units") or None))
    meta.update(
        {
            "title": raw.get("DocumentName"),
            "summary": raw.get("ImageDescription"),
            "creator": [raw.get("Artist")],
            "license": raw.get("Copyright"),
            "modified_date": parse_date((raw.get("DateTime") or "").replace(":", "-", 2)),
            "software": raw.get("Software"),
            "project": items.get("project") or items.get("PROJECT"),
        }
    )
    return _report(variables, not warnings, meta, raw, warnings)


# --- ESRI shapefile ---------------------------------------------------------------------------------------------
SHAPE_TYPES = {0: "Null", 1: "Point", 3: "PolyLine", 5: "Polygon", 8: "MultiPoint", 11: "PointZ", 13: "PolyLineZ"}
SHAPE_TYPES.update({15: "PolygonZ", 18: "MultiPointZ", 21: "PointM", 23: "PolyLineM", 25: "PolygonM"})
SHAPE_TYPES.update({28: "MultiPointM", 31: "MultiPatch"})


def shp_header(data: bytes):
    """(shape type name, (xmin, ymin, xmax, ymax)) of a .shp/.shx header, or None."""
    if len(data) < 100 or struct.unpack_from(">i", data, 0)[0] != 9994 or struct.unpack_from("<i", data, 28)[0] != 1000:
        return None
    shape = struct.unpack_from("<i", data, 32)[0]
    box = struct.unpack_from("<4d", data, 36)
    return SHAPE_TYPES.get(shape, str(shape)), box


def wkt_info(wkt: str) -> dict:
    """{"crs": name, "geographic": bool} of a WKT 1/2 CRS (name of the outermost CRS element)."""
    m = re.match(r"\s*([A-Z_]+)\s*\[\s*\"([^\"]*)\"", wkt or "")
    if not m:
        return {}
    kind, name = m.groups()
    return {"crs": name, "geographic": kind in ("GEOGCS", "GEOGCRS", "GEODCRS", "GEOGRAPHICCRS")}


@extractor("esri-shapefile", mimes=("application/vnd.shp", "application/x-esri-shape"), puids=("x-fmt/235",))
def esri_shapefile(sample):
    """.shp main file: shape type and extent (its attributes are in the .dbf, its CRS in the .prj)."""
    header = shp_header(sample.head)
    if header is None:
        return None
    shape, box = header
    raw = {"shape_type": shape, "bbox": bbox_text(box)}
    return _report([], True, {}, raw, ["attributes (.dbf) and CRS (.prj) are separate files"])


@extractor("esri-projection", mimes=("application/x-esri-crs", "application/prj"), puids=("fmt/320",))
def esri_projection(sample):
    """ESRI projection file (.prj): name of the CRS in WKT."""
    text = sample.head.decode("utf-8", "replace")
    info = wkt_info(text)
    if not info:
        return None
    return _report([], sample.is_complete, {}, {"crs": info["crs"], "wkt": text.strip()[:4000]})


def _dbf_fields(data: bytes, encoding: str = "latin-1") -> list:
    from .binary_headers import dbf_field_names

    return dbf_field_names(data, encoding)


@extractor("zipped-shapefile", mimes=("application/zip", "application/zipped-shapefile"), puids=("x-fmt/263",))
def zipped_shapefile(sample):
    """ZIP with one or more shapefiles (.shp with .dbf and .prj, in the root or one folder): attribute fields as
    variables, extent and CRS."""
    if sample.head[:4] != b"PK\x03\x04":
        return None
    from .office import open_zip

    try:
        zf = open_zip(sample)
        names = zf.namelist()[:10_000]
    except (zipfile.BadZipFile, OSError, ValueError):
        return None
    shps = [n for n in names if n.lower().endswith(".shp") and n.count("/") <= 1]
    if not shps:
        return None
    lower = {n.lower(): n for n in names}
    variables, raw, boxes, warnings, complete = [], {}, [], [], True
    for shp in shps[:100]:
        base, layer = shp[:-4], posixpath.basename(shp[:-4])

        def member(ext, limit=1024 * 1024, base=base):
            name = lower.get((base + ext).lower())
            if name is None:
                return None
            with zf.open(name) as fh:
                return fh.read(limit)

        try:
            header = shp_header(member(".shp", 100) or b"")
            prj = (member(".prj", 64 * 1024) or b"").decode("utf-8", "replace")
            cpg = (member(".cpg", 100) or b"").decode("ascii", "replace").strip() or "latin-1"
            dbf = member(".dbf", 1024 * 1024)
        except (zipfile.BadZipFile, OSError, EOFError, KeyError, ValueError):
            warnings.append(f"{layer}: members outside the bytes available")
            complete = False
            continue
        info = wkt_info(prj)
        if dbf:
            fields = _dbf_fields(dbf, cpg)
            prefix = f"{layer}." if len(shps) > 1 else ""
            variables += [DataVariable(prefix + f) for f in fields]
        if header:
            raw[f"{layer} shape_type"], raw[f"{layer} bbox"] = header[0], bbox_text(header[1])
            if info.get("geographic") and is_lonlat(header[1]):
                boxes.append(header[1])
            elif info and (box := lonlat_box(header[1], info["crs"])) is not None:
                boxes.append(box)
        if info:
            raw[f"{layer} crs"] = info["crs"]
    meta = {"coverage_spatial": [bbox_text(b) for b in boxes]}
    return _report(variables, complete, meta, raw, warnings)


# --- ESRI ASCII grid --------------------------------------------------------------------------------------------
_GRID_KEYS = ("ncols", "nrows", "xllcorner", "yllcorner", "xllcenter", "yllcenter", "cellsize", "dx", "dy")


@extractor("esri-ascii-grid", mimes=("text/x-ascii-grid", "application/x-vnd.esri-asciigrid"))
def esri_ascii_grid(sample):
    """ESRI ASCII raster: grid size, cell size and extent from the header (the CRS is in a separate .prj)."""
    head = sample.head[:4096].decode("ascii", "replace")
    hdr = {}
    for line in head.splitlines()[:10]:
        parts = line.split()
        if len(parts) == 2 and parts[0].lower() in (*_GRID_KEYS, "nodata_value"):
            hdr[parts[0].lower()] = parts[1]
        elif parts:
            break
    try:
        ncols, nrows = int(hdr["ncols"]), int(hdr["nrows"])
        dx = float(hdr.get("cellsize") or hdr["dx"])
        dy = float(hdr.get("cellsize") or hdr["dy"])
        if "xllcorner" in hdr:
            x0, y0 = float(hdr["xllcorner"]), float(hdr["yllcorner"])
        else:
            x0, y0 = float(hdr["xllcenter"]) - dx / 2, float(hdr["yllcenter"]) - dy / 2
    except (KeyError, ValueError):
        return None
    raw = dict(hdr)
    raw["bbox"] = bbox_text((x0, y0, x0 + ncols * dx, y0 + nrows * dy))
    return _report([], True, {}, raw, ["the CRS is in a separate .prj file"])


# --- FlatGeobuf -------------------------------------------------------------------------------------------------
FGB_MAGIC = b"fgb\x03fgb"


class _Table:
    """Minimal FlatBuffers table reader (little endian)."""

    def __init__(self, buf: bytes, pos: int):
        self.buf, self.pos = buf, pos
        vt = pos - struct.unpack_from("<i", buf, pos)[0]
        self.vt_size = struct.unpack_from("<H", buf, vt)[0]
        self.vt = vt

    def _field(self, index: int):
        off = 4 + 2 * index
        if off >= self.vt_size:
            return None
        rel = struct.unpack_from("<H", self.buf, self.vt + off)[0]
        return self.pos + rel if rel else None

    def string(self, index: int):
        p = self._field(index)
        if p is None:
            return None
        start = p + struct.unpack_from("<I", self.buf, p)[0]
        n = struct.unpack_from("<I", self.buf, start)[0]
        return self.buf[start + 4 : start + 4 + n].decode("utf-8", "replace")

    def scalar(self, index: int, fmt: str, default=None):
        p = self._field(index)
        return default if p is None else struct.unpack_from("<" + fmt, self.buf, p)[0]

    def vector(self, index: int):
        p = self._field(index)
        if p is None:
            return None, 0
        start = p + struct.unpack_from("<I", self.buf, p)[0]
        return start + 4, struct.unpack_from("<I", self.buf, start)[0]

    def doubles(self, index: int) -> list:
        start, n = self.vector(index)
        return list(struct.unpack_from(f"<{min(n, 64)}d", self.buf, start)) if start else []

    def tables(self, index: int) -> list:
        start, n = self.vector(index)
        out = []
        for i in range(min(n, 100_000) if start else 0):
            p = start + 4 * i
            out.append(_Table(self.buf, p + struct.unpack_from("<I", self.buf, p)[0]))
        return out

    def table(self, index: int):
        p = self._field(index)
        return None if p is None else _Table(self.buf, p + struct.unpack_from("<I", self.buf, p)[0])


@extractor("flatgeobuf", mimes=("application/vnd.fgb", "application/x-flatgeobuf"))
def flatgeobuf(sample):
    """FlatGeobuf header: columns (name, title, description), envelope, CRS, title, description, feature count."""
    data = sample.head
    if not data.startswith(FGB_MAGIC) or len(data) < 12:
        return None
    size = struct.unpack_from("<I", data, 8)[0]
    if 12 + size > len(data):
        return _report([], False, warnings=["FlatGeobuf header outside the bytes available"])
    buf = data[12 : 12 + size]
    try:
        root = _Table(buf, struct.unpack_from("<I", buf, 0)[0])
        variables = [
            DataVariable(c.string(0) or "", c.string(2) or c.string(3) or None) for c in root.tables(7) if c.string(0)
        ]
        envelope = root.doubles(1)
        crs = root.table(10)
        raw = {
            "name": root.string(0),
            "features_count": root.scalar(8, "Q"),
            "geometry_type": root.scalar(2, "B"),
            "metadata": root.string(13),
        }
        org, code = (crs.string(0), crs.scalar(1, "i")) if crs else (None, None)
        if crs:
            raw["crs"] = f"{org or 'EPSG'}:{code}" if code else crs.string(2) or crs.string(5)
            raw["crs_wkt"] = (crs.string(4) or "")[:4000]
        meta = {"title": root.string(11) or root.string(0), "summary": root.string(12)}
    except (struct.error, IndexError, UnicodeDecodeError):
        return _report([], False, warnings=["FlatGeobuf header could not be read"])
    if len(envelope) >= 4:
        box = envelope[:4]
        raw["bbox"] = bbox_text(box)
        geographic = (org in (None, "EPSG") and code == 4326) or wkt_info(raw.get("crs_wkt", "")).get("geographic")
        if geographic and is_lonlat(box):
            meta["coverage_spatial"] = [bbox_text(box)]
        elif (ll := lonlat_box(box, raw.get("crs") or wkt_info(raw.get("crs_wkt", "")).get("crs"))) is not None:
            meta["coverage_spatial"] = [bbox_text(ll)]
    return _report(variables, True, meta, raw)
