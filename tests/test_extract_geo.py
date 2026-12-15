"""Content extraction of geodata: GeoTIFF, shapefile, ESRI ASCII grid and .prj, FlatGeobuf, GeoJSON, TopoJSON, KML,
KMZ, GPX and GML. The inputs are generated here."""

import io
import json
import zipfile

import pytest
from geo_writers import dbf_header, flatgeobuf, geokeys, shp_header, tiff

from s_uji import FileMatcher
from s_uji.extract import extract_content
from s_uji.extract.base import FileSample
from s_uji.extract.geo import geotiff, lonlat_box, projection_of

WKT_WGS84 = 'GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",SPHEROID["WGS_1984",6378137.0,298.257223563]]]'
WKT_UTM32 = 'PROJCS["ETRS_1989_UTM_Zone_32N",GEOGCS["GCS_ETRS_1989",DATUM["D_ETRS_1989"]]]'


@pytest.fixture(scope="module")
def fm():
    return FileMatcher.cached()


def run(fm, data, name=None):
    rec = fm.identify(data, name)
    return rec, extract_content(rec, data)


def zip_bytes(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in members.items():
            z.writestr(name, content)
    return buf.getvalue()


# --- projections ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("crs", "xy", "lonlat"),
    [
        ("EPSG:32632", (500000, 6000000), (9.0, 54.148104103869514)),  # reference values from PROJ
        ("EPSG:32632", (503000, 6000000), (9.045930087126669, 54.14809534424986)),
        ("EPSG:25832", (510000, 6010000), (9.153432511041089, 54.23788272709374)),
        ("ETRS_1989_UTM_Zone_32N", (510000, 6010000), (9.153432511041089, 54.23788272709374)),
        ("EPSG:3857", (1e6, 6e6), (8.983152841195214, 47.353704702433106)),
    ],
)
def test_projections(crs, xy, lonlat):
    lon, lat = projection_of(crs)(*xy)
    assert lon == pytest.approx(lonlat[0], abs=1e-7)
    assert lat == pytest.approx(lonlat[1], abs=1e-7)


def test_unknown_projection():
    assert projection_of("EPSG:3035") is None
    assert lonlat_box((0, 0, 1, 1), "EPSG:3035") is None


# --- GeoTIFF ----------------------------------------------------------------------------------------------------------
GDAL_METADATA = (
    '<GDALMetadata><Item name="project">Example</Item>'
    '<Item name="DESCRIPTION" sample="0" role="description">sea surface temperature</Item>'
    '<Item name="UNITTYPE" sample="0" role="unittype">degC</Item>'
    '<Item name="DESCRIPTION" sample="1" role="description">salinity</Item></GDALMetadata>'
)


def geotiff_bytes(projected=False, **kw):
    tags = {
        277: ("H", [2]),
        270: ("s", "SST and salinity grid"),
        315: ("s", "Jane Doe"),
        306: ("s", "2020:01:15 12:00:00"),
        42112: ("s", GDAL_METADATA),
    }
    if projected:
        tags.update(geokeys({1024: 1, 1025: 1, 3072: 32632, 1026: "WGS 84 / UTM zone 32N"}))
        tags[33550] = ("d", [100.0, 100.0, 0.0])
        tags[33922] = ("d", [0.0, 0.0, 0.0, 500000.0, 6000000.0, 0.0])
    else:
        tags.update(geokeys({1024: 2, 1025: 1, 2048: 4326}))
        tags[33550] = ("d", [0.1, 0.1, 0.0])
        tags[33922] = ("d", [0.0, 0.0, 0.0, 8.0, 55.0, 0.0])
    return tiff(tags, width=30, height=20, **kw)


@pytest.mark.parametrize("big", [False, True])
def test_geotiff_geographic(fm, big):
    rec, report = run(fm, geotiff_bytes(big=big))
    if not big:
        assert "fmt/155" in [i["value"] for i in rec["identifiers"]]
    assert report.method == "geotiff"
    assert [(v.name, v.unit) for v in report.variables] == [("sea surface temperature", "degC"), ("salinity", None)]
    assert report.metadata == {
        "summary": "SST and salinity grid",
        "creator": ["Jane Doe"],
        "modified_date": "2020-01-15T12:00:00",
        "project": "Example",
        "coverage_spatial": ["8 53 11 55"],
    }
    assert report.metadata_raw["crs"] == "EPSG:4326"
    assert report.complete


def test_geotiff_projected(fm):
    _, report = run(fm, geotiff_bytes(projected=True))
    assert report.metadata_raw["crs"] == "EPSG:32632"
    assert report.metadata_raw["bbox"] == "500000 5998000 503000 6000000"
    w, s, e, n = (float(v) for v in report.metadata["coverage_spatial"][0].split())
    # PROJ: (500000, 5998000) -> 54.130129 N; the south edge reaches 54.13012 N at its east end
    assert (w, s, e, n) == pytest.approx((9.0, 54.13012, 9.04593, 54.148104), abs=2e-6)


def test_geotiff_ifd_at_the_end_of_a_cut_file():
    data = geotiff_bytes(ifd_at_end=True, pixel_bytes=b"\x00" * 200_000)
    report = geotiff(FileSample(data[:4096] + data[-8192:], size=len(data), head_len=4096))
    assert report.variable_names() == ["sea surface temperature", "salinity"]
    report = geotiff(FileSample(data[:4096] + data[-100:], size=len(data), head_len=4096))
    assert report is None  # IFD in the missing middle


def test_plain_tiff_gives_nothing():
    assert geotiff(FileSample(tiff({}))) is None


# --- Shapefile, ASCII grid, .prj, FlatGeobuf -------------------------------------------------------------------------
def test_zipped_shapefile(fm):
    data = zip_bytes(
        {
            "stations.shp": shp_header(1, (8, 54, 9, 55)),
            "stations.shx": shp_header(1, (8, 54, 9, 55)),
            "stations.dbf": dbf_header(["name", "depth_m"]),
            "stations.prj": WKT_WGS84,
            "tracks/tracks.shp": shp_header(3, (500000, 6000000, 510000, 6010000)),
            "tracks/tracks.dbf": dbf_header(["id"]),
            "tracks/tracks.prj": WKT_UTM32,
        }
    )
    _, report = run(fm, data)
    assert report.method == "zipped-shapefile"
    assert report.variable_names() == ["stations.name", "stations.depth_m", "tracks.id"]
    assert report.metadata["coverage_spatial"] == ["8 54 9 55", "9 54.148007 9.153433 54.23798"]
    assert report.metadata_raw["tracks crs"] == "ETRS_1989_UTM_Zone_32N"


def test_shp_and_prj(fm):
    _, report = run(fm, shp_header(5, (8, 54, 9, 55)))
    assert report.method == "esri-shapefile"
    assert report.metadata_raw == {"shape_type": "Polygon", "bbox": "8 54 9 55"}
    _, report = run(fm, WKT_UTM32.encode())
    assert report.metadata_raw["crs"] == "ETRS_1989_UTM_Zone_32N"


def test_ascii_grid(fm):
    text = "ncols 30\nnrows 20\nxllcenter 8.05\nyllcenter 53.05\ncellsize 0.1\nNODATA_value -9999\n"
    rec, report = run(fm, (text + " ".join(["1.5"] * 30) + "\n").encode())
    assert report.method == "esri-ascii-grid", rec
    assert report.metadata_raw["bbox"] == "8 53 11 55"


def test_flatgeobuf(fm):
    data = flatgeobuf([("name", "Station name"), ("depth_m", None)], (500000, 6000000, 510000, 6010000), epsg=25832,
                      title="Stations")  # fmt: skip
    _, report = run(fm, data)
    assert report.method == "flatgeobuf"
    assert [(v.name, v.long_name) for v in report.variables] == [("name", "Station name"), ("depth_m", None)]
    assert report.metadata == {"title": "Stations", "coverage_spatial": ["9 54.148007 9.153433 54.23798"]}
    data = flatgeobuf([("a", None)], (8, 54, 9, 55), epsg=4326)
    _, report = run(fm, data)
    assert report.metadata["coverage_spatial"] == ["8 54 9 55"]


# --- GeoJSON, TopoJSON --------------------------------------------------------------------------------------------
def feature_collection(n=2, crs=None):
    fc = {"type": "FeatureCollection", "name": "stations", "features": []}
    if crs:
        fc["crs"] = {"type": "name", "properties": {"name": crs}}
    for i in range(n):
        props = {"name": f"S{i}", "depth_m": i}
        if i == 1:
            props["temp"] = 10.5
        geom = {"type": "Point", "coordinates": [8 + i, 54 + i]}
        if crs:
            geom["coordinates"] = [500000 + 10000 * i, 6000000 + 10000 * i]
        fc["features"].append({"type": "Feature", "properties": props, "geometry": geom})
    return fc


def test_geojson(fm):
    rec, report = run(fm, json.dumps(feature_collection()).encode())
    assert rec["identifiers"][0]["value"] == "application/geo+json"
    assert report.variable_names() == ["name", "depth_m", "temp"]
    assert report.metadata["title"] == "stations"
    assert report.metadata["coverage_spatial"] == ["8 54 9 55"]


def test_geojson_projected_crs(fm):
    _, report = run(fm, json.dumps(feature_collection(crs="urn:ogc:def:crs:EPSG::25832")).encode())
    assert report.metadata["coverage_spatial"] == ["9 54.148007 9.153433 54.23798"]


def test_geojson_cut(fm):
    data = json.dumps(feature_collection(5000)).encode()
    rec = fm.identify(data)
    report = extract_content(rec, data[:2000] + data[-1000:], size=len(data), head_len=2000)
    assert report.variable_names() == ["name", "depth_m", "temp"]
    assert not report.complete


def test_topojson(fm):
    topo = {
        "type": "Topology",
        "bbox": [8, 54, 9, 55],
        "objects": {
            "stations": {"type": "GeometryCollection", "geometries": [{"type": "Point", "properties": {"id": 1}}]}
        },
        "arcs": [],
    }
    rec, report = run(fm, json.dumps(topo).encode())
    assert report.method == "topojson", rec
    assert report.variable_names() == ["id"]
    assert report.metadata["coverage_spatial"] == ["8 54 9 55"]


# --- KML, KMZ, GPX, GML ----------------------------------------------------------------------------------------------
KML = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:atom="http://www.w3.org/2005/Atom">
<Document><name>Stations 2020</name><description>CTD stations.</description>
<atom:author><atom:name>Jane Doe</atom:name></atom:author>
<Schema name="st" id="st"><SimpleField name="depth_m" type="float"><displayName>Depth [m]</displayName></SimpleField></Schema>
<Placemark><name>A</name><TimeStamp><when>2020-05-01</when></TimeStamp>
<ExtendedData><SchemaData schemaUrl="#st"><SimpleData name="depth_m">5</SimpleData></SchemaData>
<Data name="ship"><value>Polarstern</value></Data></ExtendedData><Point><coordinates>8,54,0</coordinates></Point></Placemark>
<Placemark><TimeSpan><begin>2020-05-03</begin></TimeSpan><LineString><coordinates>8.5,54.5 9,55</coordinates></LineString></Placemark>
</Document></kml>"""


def test_kml(fm):
    rec, report = run(fm, KML.encode())
    assert report.method == "kml", rec
    assert [(v.name, v.long_name) for v in report.variables] == [("depth_m", "Depth [m]"), ("ship", None)]
    assert report.metadata == {
        "title": "Stations 2020",
        "summary": "CTD stations.",
        "creator": ["Jane Doe"],
        "coverage_spatial": ["8 54 9 55"],
        "coverage_temporal": "2020-05-01/2020-05-03",
    }


def test_kmz_with_layer_files(fm):
    doc = (
        '<kml xmlns="http://www.opengis.net/kml/2.2"><Document><NetworkLink><Link><href>layers/st.kml</href></Link>'
        "</NetworkLink></Document></kml>"
    )
    data = zip_bytes({"doc.kml": doc, "layers/st.kml": KML})
    rec, report = run(fm, data, "stations.kmz")
    assert report.method == "kmz", rec
    assert report.variable_names() == ["depth_m", "ship"]
    assert report.metadata["coverage_spatial"] == ["8 54 9 55"]


GPX = """<?xml version="1.0"?>
<gpx version="1.1" creator="Garmin" xmlns="http://www.topografix.com/GPX/1/1"
 xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">
<metadata><name>Field trip</name><desc>Walk along the dike.</desc><author><name>Jane Doe</name></author>
<copyright author="Univ A"><license>https://creativecommons.org/licenses/by/4.0/</license></copyright>
<time>2020-05-01T08:00:00Z</time><keywords>dike, walk</keywords></metadata>
<trk><trkseg>
<trkpt lat="54.0" lon="8.0"><ele>2</ele><time>2020-05-01T08:00:00Z</time>
<extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>90</gpxtpx:hr></gpxtpx:TrackPointExtension></extensions></trkpt>
<trkpt lat="55.0" lon="9.0"><ele>3</ele><time>2020-05-01T09:30:00Z</time></trkpt>
</trkseg></trk></gpx>"""


def test_gpx(fm):
    rec, report = run(fm, GPX.encode())
    assert report.method == "gpx", rec
    assert report.variable_names() == ["lat", "lon", "ele", "time", "TrackPointExtension", "hr"]
    assert report.metadata == {
        "title": "Field trip",
        "summary": "Walk along the dike.",
        "creator": ["Jane Doe"],
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "keywords": ["dike", "walk"],
        "created_date": "2020-05-01T08:00:00",
        "coverage_spatial": ["8 54 9 55"],
        "coverage_temporal": "2020-05-01T08:00:00/2020-05-01T09:30:00",
        "software": "Garmin",
    }


def gml(srs, lower, upper):
    return f"""<?xml version="1.0" encoding="utf-8" ?>
<ogr:FeatureCollection gml:id="c" xmlns:ogr="http://ogr.maptools.org/" xmlns:gml="http://www.opengis.net/gml/3.2">
  <gml:boundedBy><gml:Envelope srsName="{srs}"><gml:lowerCorner>{lower}</gml:lowerCorner>
  <gml:upperCorner>{upper}</gml:upperCorner></gml:Envelope></gml:boundedBy>
  <ogr:featureMember><ogr:st gml:id="st.0">
    <ogr:geometryProperty><gml:Point srsName="{srs}"><gml:pos>{lower}</gml:pos></gml:Point></ogr:geometryProperty>
    <ogr:name>A</ogr:name><ogr:depth_m>5</ogr:depth_m></ogr:st></ogr:featureMember>
  <ogr:featureMember><ogr:st gml:id="st.1"><ogr:name>B</ogr:name><ogr:temp>10.1</ogr:temp></ogr:st></ogr:featureMember>
</ogr:FeatureCollection>"""


@pytest.mark.parametrize(
    ("srs", "lower", "upper", "coverage"),
    [
        ("urn:ogc:def:crs:EPSG::4326", "54 8", "55 9", "8 54 9 55"),  # latitude first
        ("http://www.opengis.net/def/crs/OGC/1.3/CRS84", "8 54", "9 55", "8 54 9 55"),
        ("urn:ogc:def:crs:EPSG::25832", "500000 6000000", "510000 6010000", "9 54.148007 9.153433 54.23798"),
    ],
)
def test_gml(fm, srs, lower, upper, coverage):
    rec, report = run(fm, gml(srs, lower, upper).encode())
    assert report.method == "gml", rec
    assert report.variable_names() == ["name", "depth_m", "temp"]
    assert report.metadata["coverage_spatial"] == [coverage]
    assert report.metadata_raw["features"] == "2"
