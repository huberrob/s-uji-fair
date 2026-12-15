"""Stage 5 (standard library part): geodata in JSON and XML.

GeoJSON and TopoJSON (feature properties), KML and KMZ (schema fields and extended data), GPX (point fields and
extension elements), GML feature collections (feature properties). Metadata: names, descriptions, authors, times;
coverage_spatial "W S E N" in degrees (bbox member, bounds or envelope, otherwise computed from the coordinates read),
coverage_temporal from the times. XML is read incrementally; coordinates are read for at most MAX_POINTS points.
"""

from __future__ import annotations

import json
import re
import zipfile

from .base import DataContentReport, DataVariable, extractor, parse_date
from .geo import bbox_text, is_lonlat, lonlat_box
from .office import _Truncated, attr, iter_xml, local, open_zip, text_of, zip_member_chunks

MAX_FEATURES = 10_000  # features whose properties are collected
MAX_POINTS = 1_000_000  # coordinates used for a computed extent
MAX_JSON_BYTES = 64 * 1024 * 1024


def _report(variables, complete, meta=None, raw=None, warnings=()):
    return DataContentReport(
        variables=list(variables),
        complete=complete,
        metadata=dict(meta or {}),
        metadata_raw={k: str(v) for k, v in (raw or {}).items() if v not in (None, "")},
        warnings=list(warnings),
    )


class Extent:
    """Extent of lon/lat points; stops counting after MAX_POINTS."""

    def __init__(self):
        self.box, self.n = None, 0

    def add(self, x, y) -> None:
        if self.n >= MAX_POINTS or not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
            return
        self.n += 1
        if self.box is None:
            self.box = [x, y, x, y]
        else:
            b = self.box
            b[0], b[1], b[2], b[3] = min(b[0], x), min(b[1], y), max(b[2], x), max(b[3], y)

    def coverage(self) -> list:
        return [bbox_text(self.box)] if self.box and is_lonlat(self.box) else []


class TimeRange:
    def __init__(self):
        self.first = self.last = None

    def add(self, text) -> None:
        iso = parse_date(text or "")
        if iso:
            self.first = min(self.first or iso, iso)
            self.last = max(self.last or iso, iso)

    def coverage(self):
        if not self.first:
            return None
        return self.first if self.first == self.last else f"{self.first}/{self.last}"


def _unique(names) -> list:
    seen, out = set(), []
    for n in names:
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


# --- GeoJSON / TopoJSON -----------------------------------------------------------------------------------------
def _walk_coords(coords, extent, depth=0) -> None:
    if depth > 10 or extent.n >= MAX_POINTS or not isinstance(coords, list) or not coords:
        return
    if isinstance(coords[0], (int, float)):
        if len(coords) >= 2:
            extent.add(coords[0], coords[1])
        return
    for c in coords:
        _walk_coords(c, extent, depth + 1)


def _geometry(geom, extent) -> None:
    if not isinstance(geom, dict):
        return
    if geom.get("type") == "GeometryCollection":
        for g in geom.get("geometries") or ():
            _geometry(g, extent)
    else:
        _walk_coords(geom.get("coordinates"), extent)


_PROPS = re.compile(rb'"properties"\s*:\s*\{')


def _properties_in_prefix(data: bytes) -> list:
    """Property names of the features whose "properties" object lies completely in a cut file."""
    names, decoder = [], json.JSONDecoder()
    text = data.decode("utf-8", "replace")
    for m in re.finditer(r'"properties"\s*:\s*\{', text):
        try:
            obj, _ = decoder.raw_decode(text, m.end() - 1)
        except ValueError:
            break
        if isinstance(obj, dict):
            names += list(obj)
        if len(names) > 100_000:
            break
    return _unique(names)


@extractor("geojson", mimes=("application/geo+json", "application/vnd.geo+json"), puids=("fmt/1367",))
def geojson(sample):
    """GeoJSON: property names of the features (all features up to MAX_FEATURES), name/title/description,
    extent from bbox or the coordinates, CRS (old "crs" member)."""
    if not sample.is_complete or len(sample.head) > MAX_JSON_BYTES:
        names = _properties_in_prefix(sample.head)
        return _report([DataVariable(n) for n in names], False, warnings=["GeoJSON cut: properties of the head only"])
    try:
        obj = json.loads(sample.head.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    if not isinstance(obj, dict):
        return None
    features = obj.get("features") if obj.get("type") == "FeatureCollection" else [obj]
    features = [f for f in (features or []) if isinstance(f, dict)]
    names, extent = [], Extent()
    for f in features[:MAX_FEATURES]:
        if isinstance(f.get("properties"), dict):
            names += list(f["properties"])
    for f in features:
        _geometry(f.get("geometry") if f.get("type") == "Feature" else f, extent)
    raw = {"type": obj.get("type"), "features": len(features)}
    for key in ("name", "title", "description"):
        if isinstance(obj.get(key), str):
            raw[key] = obj[key]
    crs = obj.get("crs")
    if isinstance(crs, dict) and isinstance(crs.get("properties"), dict):
        raw["crs"] = crs["properties"].get("name")
    box = obj.get("bbox")
    coverage = extent.coverage()
    if isinstance(box, list) and len(box) in (4, 6) and all(isinstance(v, (int, float)) for v in box):
        box = box[:2] + box[3:5] if len(box) == 6 else box
        raw["bbox"] = bbox_text(box)
        coverage = [bbox_text(box)] if is_lonlat(box) else coverage
    elif extent.box:
        raw["bbox"] = bbox_text(extent.box)
    crs_name = str(raw.get("crs") or "")
    if crs_name and not re.search(r"CRS84|4326|4979|EPSG::?4258", crs_name):  # old GeoJSON with a projected CRS
        box = extent.box if not isinstance(obj.get("bbox"), list) else [float(v) for v in raw["bbox"].split()]
        ll = lonlat_box(box, re.sub(r"^urn:ogc:def:crs:EPSG::", "EPSG:", crs_name)) if box else None
        coverage = [bbox_text(ll)] if ll else []
    meta = {"title": raw.get("title") or raw.get("name"), "summary": raw.get("description")}
    meta["coverage_spatial"] = coverage
    return _report([DataVariable(n) for n in _unique(names)], True, meta, raw)


@extractor("topojson", mimes=("application/topo+json",))
def topojson(sample):
    """TopoJSON: property names of the geometries of all objects, bbox."""
    if not sample.is_complete:
        names = _properties_in_prefix(sample.head)
        return _report([DataVariable(n) for n in names], False, warnings=["TopoJSON cut: properties of the head only"])
    try:
        obj = json.loads(sample.head.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    if not isinstance(obj, dict) or obj.get("type") != "Topology":
        return None
    names, layers = [], []
    for layer, o in (obj.get("objects") or {}).items():
        layers.append(layer)
        for g in (o or {}).get("geometries") or ()[:MAX_FEATURES]:
            if isinstance(g, dict) and isinstance(g.get("properties"), dict):
                names += list(g["properties"])
    raw, meta = {"objects": ", ".join(layers)}, {}
    box = obj.get("bbox")
    if isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box):
        raw["bbox"] = bbox_text(box)
        if is_lonlat(box):
            meta["coverage_spatial"] = [bbox_text(box)]
    return _report([DataVariable(n) for n in _unique(names)], True, meta, raw)


# --- KML / KMZ --------------------------------------------------------------------------------------------------
def _kml(events, links=None) -> tuple:
    """(variables, complete, metadata, raw); `links` (a list) receives the hrefs of NetworkLinks."""
    names, labels, meta, raw = [], {}, {"creator": []}, {}
    extent, times, complete = Extent(), TimeRange(), True
    depth_doc = None
    try:
        for event, elem in events:
            name = local(elem.tag)
            if event == "start":
                if name == "Document" and depth_doc is None:
                    depth_doc = elem
                continue
            if name == "SimpleField":
                field = attr(elem, "name")
                names.append(field)
                display = next((text_of(c).strip() for c in elem if local(c.tag) == "displayName"), None)
                if field and display:
                    labels[field] = display
            elif name in ("Data", "SimpleData"):
                names.append(attr(elem, "name"))
                display = next((text_of(c).strip() for c in elem if local(c.tag) == "displayName"), None)
                if attr(elem, "name") and display:
                    labels[attr(elem, "name")] = display
            elif name == "coordinates":
                for tup in (elem.text or "").split():
                    parts = tup.split(",")
                    try:
                        extent.add(float(parts[0]), float(parts[1]))
                    except (ValueError, IndexError):
                        continue
            elif name in ("when", "begin", "end"):
                times.add(elem.text)
            elif name == "href" and links is not None:
                links.append((elem.text or "").strip())
            elif name in ("name", "description") and depth_doc is not None and elem in list(depth_doc):
                raw[f"Document {name}"] = " ".join(text_of(elem).split())
            elif name == "author" and depth_doc is not None and elem in list(depth_doc):
                person = " ".join(text_of(elem).split())
                meta["creator"].append(person)
            if name in ("Placemark", "Schema", "ExtendedData"):
                elem.clear()
    except _Truncated:
        complete = False
    variables = [DataVariable(n, labels.get(n)) for n in _unique(names)]
    meta.update(
        {
            "title": raw.get("Document name"),
            "summary": raw.get("Document description"),
            "coverage_spatial": extent.coverage(),
            "coverage_temporal": times.coverage(),
        }
    )
    if extent.box:
        raw["bbox"] = bbox_text(extent.box)
    return variables, complete, meta, raw


@extractor("kml", mimes=("application/vnd.google-earth.kml+xml",), puids=("fmt/244",))
def kml(sample):
    """KML: schema fields and extended data names, document name/description/author, extent, time span."""
    variables, complete, meta, raw = _kml(iter_xml([sample.head]))
    return _report(variables, complete and sample.is_complete, meta, raw)


@extractor("kmz", mimes=("application/vnd.google-earth.kmz",), puids=("fmt/724",))
def kmz(sample):
    """KMZ: the KML in the root of the ZIP (doc.kml or the first .kml)."""
    try:
        zf = open_zip(sample)
        names = zf.namelist()
    except (zipfile.BadZipFile, OSError, ValueError):
        return None
    root = [n for n in names if n.lower().endswith(".kml") and "/" not in n]
    if not root:
        return None
    member = "doc.kml" if "doc.kml" in root else root[0]
    links = []
    variables, complete, meta, raw = _kml(iter_xml(zip_member_chunks(zf, member)), links)
    raw["kml"] = member
    # layers written as separate KML files in the KMZ (NetworkLink with a relative href, as GDAL's LIBKML driver does)
    members = set(names)
    extent, times = Extent(), TimeRange()
    for box in [raw.get("bbox")]:
        if box:
            w, s_, e, n = (float(v) for v in box.split())
            extent.add(w, s_)
            extent.add(e, n)
    for href in _unique(links)[:100]:
        if "://" in href or href not in members or not href.lower().endswith(".kml"):
            continue
        sub_vars, sub_complete, sub_meta, sub_raw = _kml(iter_xml(zip_member_chunks(zf, href)))
        variables += sub_vars
        complete = complete and sub_complete
        if sub_raw.get("bbox"):
            w, s_, e, n = (float(v) for v in sub_raw["bbox"].split())
            extent.add(w, s_)
            extent.add(e, n)
        if sub_meta.get("coverage_temporal"):
            for t in sub_meta["coverage_temporal"].split("/"):
                times.add(t)
        raw["layers"] = ", ".join(x for x in (raw.get("layers"), href) if x)
    if extent.box:
        raw["bbox"] = bbox_text(extent.box)
        meta["coverage_spatial"] = extent.coverage()
    if times.first and not meta.get("coverage_temporal"):
        meta["coverage_temporal"] = times.coverage()
    seen, unique_vars = set(), []
    for v in variables:
        if v.name not in seen:
            seen.add(v.name)
            unique_vars.append(v)
    return _report(unique_vars, complete, meta, raw)


# --- GPX --------------------------------------------------------------------------------------------------------
@extractor("gpx", mimes=("application/gpx+xml",), puids=("fmt/1134",))
def gpx(sample):
    """GPX: the fields of the points (lat, lon, ele, time, ... and extension elements), metadata (name, desc,
    author, time, keywords, copyright), bounds or the extent of the points, time range of the points."""
    fields, meta, raw = [], {"creator": [], "keywords": []}, {}
    extent, times, bounds, complete = Extent(), TimeRange(), None, True
    in_point = 0
    try:
        for event, elem in iter_xml([sample.head]):
            name = local(elem.tag)
            if event == "start":
                if name in ("wpt", "trkpt", "rtept"):
                    in_point += 1
                    fields += ["lat", "lon"]
                    try:
                        extent.add(float(attr(elem, "lon")), float(attr(elem, "lat")))
                    except (TypeError, ValueError):
                        pass
                elif in_point and name not in ("extensions",):
                    fields.append(name)
                continue
            if name in ("wpt", "trkpt", "rtept"):
                in_point -= 1
                for child in elem:
                    if local(child.tag) == "time":
                        times.add(child.text)
                elem.clear()
            elif name == "bounds":
                try:
                    b = [float(attr(elem, k)) for k in ("minlon", "minlat", "maxlon", "maxlat")]
                    bounds = b
                except (TypeError, ValueError):
                    pass
            elif name == "metadata":
                for child in elem:
                    key = local(child.tag)
                    value = " ".join(text_of(child).split())
                    if key == "author":
                        person = next((text_of(c).strip() for c in child if local(c.tag) == "name"), value)
                        meta["creator"].append(person)
                    elif key == "copyright":
                        raw["copyright"] = " ".join(p for p in (attr(child, "author"), value) if p)
                        lic = next((text_of(c).strip() for c in child if local(c.tag) == "license"), None)
                        meta["license"] = lic
                    elif key == "keywords":
                        meta["keywords"] += [k.strip() for k in value.split(",")]
                    elif value:
                        raw[key] = value
                elem.clear()
            elif name == "gpx":
                raw["creator"] = attr(elem, "creator")
    except _Truncated:
        complete = False
    fields = [f for f in _unique(fields) if f not in ("link", "text", "type")]
    box = bounds or extent.box
    if box:
        raw["bbox"] = bbox_text(box)
    meta.update(
        {
            "title": raw.get("name"),
            "summary": raw.get("desc"),
            "created_date": parse_date(raw.get("time") or ""),
            "coverage_spatial": [bbox_text(box)] if box and is_lonlat(box) else [],
            "coverage_temporal": times.coverage(),
            "software": raw.get("creator"),
        }
    )
    return _report([DataVariable(f) for f in fields], complete and sample.is_complete, meta, raw)


# --- GML --------------------------------------------------------------------------------------------------------
_GML_NS = re.compile(r"^\{http://www\.opengis\.net/gml")
_LATLON_CRS = re.compile(r"(urn:ogc:def:crs:EPSG::?(4326|4258|4979))|(opengis\.net/def/crs/EPSG/0/(4326|4258|4979))")
_LONLAT_CRS = re.compile(r"CRS84|^EPSG:(4326|4258)$")


def _envelope(elem):
    """((x1, y1, x2, y2), srsName) of a gml:Envelope."""
    corners = {}
    for child in elem:
        if local(child.tag) in ("lowerCorner", "upperCorner"):
            corners[local(child.tag)] = [float(v) for v in (child.text or "").split()[:2]]
        elif local(child.tag) == "coordinates":  # GML 2
            pts = [[float(v) for v in p.split(",")[:2]] for p in (child.text or "").split()]
            if len(pts) == 2:
                corners = {"lowerCorner": pts[0], "upperCorner": pts[1]}
    if len(corners) != 2 or any(len(c) != 2 for c in corners.values()):
        return None, None
    lo, hi = corners["lowerCorner"], corners["upperCorner"]
    return (lo[0], lo[1], hi[0], hi[1]), attr(elem, "srsName") or ""


@extractor("gml", mimes=("application/gml+xml",), puids=("fmt/1047", "fmt/1048", "fmt/1049"))
def gml(sample):
    """GML feature collections: the property elements of the features (not the geometry), the envelope of the
    collection (axis order from the srsName), name and description."""
    names, raw, complete, envelope = [], {}, True, None
    depth, member_depth, feature_depth, features = 0, None, None, 0
    try:
        for event, elem in iter_xml([sample.head]):
            name = local(elem.tag)
            if event == "start":
                depth += 1
                if name in ("featureMember", "featureMembers", "member") and member_depth is None:
                    member_depth = depth
                elif member_depth is not None and depth == member_depth + 1:
                    feature_depth = depth
                elif feature_depth is not None and depth == feature_depth + 1 and features < MAX_FEATURES:
                    is_geometry = bool(_GML_NS.match(elem.tag))
                    if not is_geometry:
                        names.append(elem.tag)
                continue
            if name == "Envelope" and envelope is None and depth <= 3:
                try:
                    envelope = _envelope(elem)
                except ValueError:
                    envelope = None
            elif name in ("name", "description") and depth == 2 and _GML_NS.match(elem.tag):
                raw[name] = " ".join(text_of(elem).split())
            if feature_depth is not None and depth == feature_depth:
                features += 1
                feature_depth = None
                elem.clear()
            if member_depth is not None and depth == member_depth:
                member_depth = None
            depth -= 1
    except _Truncated:
        complete = False
    # property elements that only hold geometry (their child is a gml element) are left out
    variables = [DataVariable(local(n)) for n in _unique(names) if not n.endswith(("}boundedBy", "}geometryProperty"))]
    meta = {"title": raw.get("name"), "summary": raw.get("description")}
    if envelope and envelope[0]:
        box, srs = envelope
        raw["crs"] = srs
        if _LATLON_CRS.search(srs):
            box = (box[1], box[0], box[3], box[2])
        raw["bbox"] = bbox_text(box)
        if (_LATLON_CRS.search(srs) or _LONLAT_CRS.search(srs)) and is_lonlat(box):
            meta["coverage_spatial"] = [bbox_text(box)]
        elif ll := lonlat_box(
            box, re.sub(r"^urn:ogc:def:crs:EPSG::|^http://www.opengis.net/def/crs/EPSG/0/", "EPSG:", srs)
        ):
            meta["coverage_spatial"] = [bbox_text(ll)]
    if not variables and not envelope:
        return None
    raw["features"] = features
    return _report(variables, complete and sample.is_complete, meta, raw)
