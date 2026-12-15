"""Content extraction of spreadsheets in XML (ODS, FODS, SXC, Gnumeric), data packages (Frictionless, Darwin Core
Archive, TAB-DDI) and SQLite / GeoPackage. The inputs are generated here (no sample files)."""

import gzip
import io
import json
import sqlite3
import zipfile

import pytest

from s_uji import FileMatcher
from s_uji.extract import extract_content
from s_uji.extract.databases import create_statements, tables_from_statements


@pytest.fixture(scope="module")
def fm():
    return FileMatcher.cached()


def run(fm, data, name=None):
    record = fm.identify(data, name)
    return record, extract_content(record, data)


def cut(fm, data, head, tail=1024):
    """Report of a file of which only the first `head` and last `tail` bytes are available."""
    record = fm.identify(data)
    return extract_content(record, data[:head] + data[-tail:], size=len(data), head_len=head)


def zip_bytes(members, mimetype=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        if mimetype:
            z.writestr(zipfile.ZipInfo("mimetype"), mimetype, zipfile.ZIP_STORED)
        for name, content in members.items():
            z.writestr(name, content)
    return buf.getvalue()


def mime_of(record):
    return record["identifiers"][0]["value"] if record["identifiers"] else None


# --- OpenDocument / OpenOffice.org / Gnumeric ----------------------------------------------------------------------
ODF_NS = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/"'
)
ODF_META = (
    "<office:meta><dc:title>CTD table</dc:title><dc:description>Temperature at station A.</dc:description>"
    "<meta:initial-creator>Jane Doe</meta:initial-creator><dc:creator>John Smith</dc:creator>"
    "<meta:creation-date>2020-01-15T12:00:00</meta:creation-date><dc:date>2020-02-01T10:00:00.123</dc:date>"
    "<meta:keyword>CTD</meta:keyword><meta:keyword>temperature</meta:keyword>"
    '<meta:user-defined meta:name="Project">Example</meta:user-defined></office:meta>'
)


def cell(value, kind="string"):
    if kind == "float":
        return f'<table:table-cell office:value-type="float" office:value="{value}"><text:p>{value}</text:p></table:table-cell>'
    return f'<table:table-cell office:value-type="string"><text:p>{value}</text:p></table:table-cell>'


def odf_tables(rows_per_sheet=1):
    data_rows = "".join(
        f"<table:table-row>{cell(i, 'float')}{cell(12.5, 'float')}</table:table-row>" for i in range(rows_per_sheet)
    )
    return (
        '<office:spreadsheet><table:table table:name="Data">'
        '<table:table-row><table:table-cell table:number-columns-repeated="2"/></table:table-row>'
        f"<table:table-row>{cell('Depth [m]')}{cell('Temp [°C]')}"
        '<table:table-cell table:number-columns-repeated="1000"/></table:table-row>'
        f"{data_rows}</table:table>"
        f'<table:table table:name="Numbers"><table:table-row>{cell(1, "float")}{cell(2, "float")}</table:table-row>'
        "</table:table>"
        f'<table:table table:name="Stations"><table:table-row>{cell("Station")}{cell("Latitude")}</table:table-row>'
        "</table:table></office:spreadsheet>"
    )


def ods(rows_per_sheet=1, mimetype="application/vnd.oasis.opendocument.spreadsheet"):
    content = f'<?xml version="1.0"?><office:document-content {ODF_NS} office:version="1.2"><office:body>'
    content += odf_tables(rows_per_sheet) + "</office:body></office:document-content>"
    meta = f'<?xml version="1.0"?><office:document-meta {ODF_NS} office:version="1.2">{ODF_META}</office:document-meta>'
    manifest = (
        '<?xml version="1.0"?><manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
        'manifest:version="1.2"><manifest:file-entry manifest:full-path="/" manifest:version="1.2" '
        f'manifest:media-type="{mimetype}"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
        '<manifest:file-entry manifest:full-path="meta.xml" manifest:media-type="text/xml"/></manifest:manifest>'
    )
    return zip_bytes({"meta.xml": meta, "content.xml": content, "META-INF/manifest.xml": manifest}, mimetype)


EXPECTED_ODF_META = {
    "title": "CTD table",
    "creator": ["Jane Doe"],
    "contributor": ["John Smith"],
    "created_date": "2020-01-15T12:00:00",
    "modified_date": "2020-02-01T10:00:00",
    "summary": "Temperature at station A.",
    "keywords": ["CTD", "temperature"],
}


def test_ods(fm):
    record, report = run(fm, ods())
    assert mime_of(record) == "application/vnd.oasis.opendocument.spreadsheet"
    assert report.method == "opendocument-spreadsheet"
    assert [(v.name, v.unit) for v in report.variables] == [
        ("Depth", "m"),
        ("Temp", "°C"),
        ("Station", None),
        ("Latitude", None),
    ]
    for key, value in EXPECTED_ODF_META.items():
        assert report.metadata[key] == value, key
    assert report.metadata_raw["user-defined Project"] == "Example"
    assert report.complete


def test_ods_cut_keeps_what_it_has(fm):
    data = ods(rows_per_sheet=20000)
    assert len(data) > 20000
    report = cut(fm, data, head=2000)
    assert report.method == "opendocument-spreadsheet"
    assert not report.complete
    assert any("content.xml" in w for w in report.warnings)


def test_flat_ods(fm):
    data = (
        f'<?xml version="1.0" encoding="UTF-8"?>\n<office:document {ODF_NS} office:version="1.2" '
        f'office:mimetype="application/vnd.oasis.opendocument.spreadsheet">{ODF_META}<office:body>'
        f"{odf_tables()}</office:body></office:document>"
    ).encode()
    record, report = run(fm, data)
    assert report.method == "flat-opendocument-spreadsheet", record
    assert report.variable_names() == ["Depth", "Temp", "Station", "Latitude"]
    assert report.metadata["title"] == "CTD table"
    text_doc = data.replace(b"opendocument.spreadsheet", b"opendocument.text")
    _, report = run(fm, text_doc)
    assert report.method != "flat-opendocument-spreadsheet"


def test_sxc(fm):
    ns = (
        'xmlns:office="http://openoffice.org/2000/office" xmlns:table="http://openoffice.org/2000/table" '
        'xmlns:text="http://openoffice.org/2000/text" xmlns:meta="http://openoffice.org/2000/meta" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/"'
    )
    content = (
        f'<?xml version="1.0"?><office:document-content {ns} office:version="1.0"><office:body><table:table table:name="Sheet1">'
        "<table:table-row><table:table-cell><text:p>Station</text:p></table:table-cell>"
        "<table:table-cell><text:p>Depth [m]</text:p></table:table-cell></table:table-row>"
        "</table:table></office:body></office:document-content>"
    )
    meta = (
        f'<?xml version="1.0"?><office:document-meta {ns}><office:meta><dc:title>Old calc</dc:title>'
        "<meta:keywords><meta:keyword>ocean</meta:keyword><meta:keyword>depth</meta:keyword></meta:keywords>"
        "</office:meta></office:document-meta>"
    )
    manifest = (
        '<?xml version="1.0"?><manifest:manifest xmlns:manifest="http://openoffice.org/2001/manifest">'
        '<manifest:file-entry manifest:media-type="application/vnd.sun.xml.calc" manifest:full-path="/"/>'
        "</manifest:manifest>"
    )
    data = zip_bytes(
        {"content.xml": content, "meta.xml": meta, "META-INF/manifest.xml": manifest}, "application/vnd.sun.xml.calc"
    )
    _, report = run(fm, data)
    assert report.method == "opendocument-spreadsheet"
    assert [(v.name, v.unit) for v in report.variables] == [("Station", None), ("Depth", "m")]
    assert report.metadata == {"title": "Old calc", "keywords": ["ocean", "depth"]}


GNUMERIC = """<?xml version="1.0" encoding="UTF-8"?>
<gnm:Workbook xmlns:gnm="http://www.gnumeric.org/v10.dtd"
  xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:dc="http://purl.org/dc/elements/1.1/"
  xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0">
<office:document-meta office:version="1.2"><office:meta><dc:title>Soil data</dc:title>
<meta:initial-creator>Jane Doe</meta:initial-creator><meta:keyword>soil</meta:keyword></office:meta></office:document-meta>
<gnm:Sheets><gnm:Sheet><gnm:Name>Sheet1</gnm:Name><gnm:Cells>
<gnm:Cell Row="0" Col="0" ValueType="60">Sample</gnm:Cell><gnm:Cell Row="0" Col="1" ValueType="60">pH</gnm:Cell>
<gnm:Cell Row="1" Col="0" ValueType="60">S1</gnm:Cell><gnm:Cell Row="1" Col="1" ValueType="40">6.5</gnm:Cell>
</gnm:Cells></gnm:Sheet></gnm:Sheets></gnm:Workbook>"""


@pytest.mark.parametrize("compress", [True, False])
def test_gnumeric(fm, compress):
    data = gzip.compress(GNUMERIC.encode()) if compress else GNUMERIC.encode()
    record, report = run(fm, data)
    assert mime_of(record) == ("application/gzip" if compress else "application/x-gnumeric")
    assert report.method == "gnumeric"
    assert report.variable_names() == ["Sample", "pH"]
    assert report.metadata == {"title": "Soil data", "creator": ["Jane Doe"], "keywords": ["soil"]}


def test_other_gzip_and_zip_are_not_claimed(fm):
    _, report = run(fm, gzip.compress(b"just some text\n" * 10))
    assert report is None or report.method not in ("gnumeric", "datapackage")
    _, report = run(fm, zip_bytes({"a.txt": "hello", "b.xml": "<x/>"}))
    assert report is None


# --- Data packages --------------------------------------------------------------------------------------------------
PACKAGE = {
    "name": "ctd-example",
    "title": "CTD example package",
    "description": "Temperature profiles.",
    "id": "https://doi.org/10.1594/PANGAEA.000000",
    "licenses": [{"name": "CC-BY-4.0", "path": "https://creativecommons.org/licenses/by/4.0/"}],
    "keywords": ["CTD", "ocean"],
    "created": "2021-03-04T10:00:00Z",
    "contributors": [
        {"title": "Jane Doe", "role": "author"},
        {"title": "PANGAEA", "role": "publisher"},
        {"title": "John Smith", "roles": ["dataCurator"]},
    ],
    "resources": [
        {
            "name": "profiles",
            "path": "data/profiles.csv",
            "schema": {
                "fields": [
                    {"name": "depth", "title": "Depth water", "type": "number", "unit": "m"},
                    {"name": "temp", "rdfType": "http://vocab.nerc.ac.uk/collection/P01/current/TEMPPR01/"},
                ]
            },
        },
        {"name": "stations", "path": "data/stations.csv", "schema": "stations-schema.json"},
    ],
}
PACKAGE_META = {
    "title": "CTD example package",
    "creator": ["Jane Doe"],
    "contributor": ["John Smith"],
    "publisher": "PANGAEA",
    "created_date": "2021-03-04T10:00:00",
    "summary": "Temperature profiles.",
    "keywords": ["CTD", "ocean"],
    "license": "https://creativecommons.org/licenses/by/4.0/",
    "object_identifier": "https://doi.org/10.1594/PANGAEA.000000",
}


@pytest.mark.parametrize("compress", [False, True])
def test_datapackage_json(fm, compress):
    data = json.dumps(PACKAGE, indent=2).encode()
    _, report = run(fm, gzip.compress(data) if compress else data)
    assert report.method == "datapackage"
    assert [v.as_dict() for v in report.variables] == [
        {"name": "profiles.depth", "long_name": "Depth water", "standard_name": None, "unit": "m"},
        {
            "name": "profiles.temp",
            "long_name": None,
            "standard_name": "http://vocab.nerc.ac.uk/collection/P01/current/TEMPPR01/",
            "unit": None,
        },
    ]
    assert report.metadata == PACKAGE_META
    assert report.metadata_raw["name"] == "ctd-example"
    assert any("stations-schema.json" in w for w in report.warnings)


def test_datapackage_zip(fm):
    data = zip_bytes(
        {
            "ctd/datapackage.json": json.dumps(PACKAGE),
            "ctd/stations-schema.json": json.dumps(
                {"fields": [{"name": "station"}, {"name": "lat", "title": "Latitude"}]}
            ),
            "ctd/data/profiles.csv": "depth,temp\n1,12\n",
            "ctd/data/stations.csv": "station,lat\nA,54\n",
        }
    )
    _, report = run(fm, data)
    assert report.method == "datapackage-zip"
    assert report.variable_names() == ["profiles.depth", "profiles.temp", "stations.station", "stations.lat"]
    assert report.metadata == PACKAGE_META
    assert report.warnings == []


DWC_META = """<?xml version="1.0" encoding="UTF-8"?>
<archive xmlns="http://rs.tdwg.org/dwc/text/" metadata="eml.xml">
  <core encoding="UTF-8" fieldsTerminatedBy="\\t" ignoreHeaderLines="1" rowType="http://rs.tdwg.org/dwc/terms/Occurrence">
    <files><location>occurrence.txt</location></files>
    <id index="0"/>
    <field index="1" term="http://rs.tdwg.org/dwc/terms/scientificName"/>
    <field index="2" term="http://rs.tdwg.org/dwc/terms/decimalLatitude"/>
    <field term="http://rs.tdwg.org/dwc/terms/country" default="Germany"/>
  </core>
  <extension encoding="UTF-8" rowType="http://rs.tdwg.org/dwc/terms/MeasurementOrFact">
    <files><location>measurementorfact.txt</location></files>
    <coreid index="0"/>
    <field index="1" term="http://rs.tdwg.org/dwc/terms/measurementType"/>
  </extension>
</archive>"""
EML = """<?xml version="1.0" encoding="UTF-8"?>
<eml:eml xmlns:eml="eml://ecoinformatics.org/eml-2.1.1" packageId="10.15468/abcd12" system="http://gbif.org">
<dataset><alternateIdentifier>https://doi.org/10.15468/abcd12</alternateIdentifier><title>Bird occurrences 2020</title>
<creator><individualName><givenName>Jane</givenName><surName>Doe</surName></individualName></creator>
<metadataProvider><organizationName>Museum X</organizationName></metadataProvider>
<pubDate>2021-05-01</pubDate><abstract><para>Occurrences of birds.</para><para>Second paragraph.</para></abstract>
<keywordSet><keyword>Occurrence</keyword><keyword>Birds</keyword></keywordSet>
<intellectualRights><para>CC-BY 4.0</para></intellectualRights>
<coverage><geographicCoverage><geographicDescription>Northern Germany</geographicDescription><boundingCoordinates>
<westBoundingCoordinate>8</westBoundingCoordinate><eastBoundingCoordinate>12</eastBoundingCoordinate>
<northBoundingCoordinate>55</northBoundingCoordinate><southBoundingCoordinate>53</southBoundingCoordinate>
</boundingCoordinates></geographicCoverage><temporalCoverage><rangeOfDates><beginDate><calendarDate>2020-01-01</calendarDate>
</beginDate><endDate><calendarDate>2020-12-31</calendarDate></endDate></rangeOfDates></temporalCoverage></coverage>
<contact><individualName><surName>Smith</surName></individualName></contact><project><title>Bird Atlas</title></project>
</dataset></eml:eml>"""


def test_darwin_core_archive(fm):
    data = zip_bytes({"meta.xml": DWC_META, "eml.xml": EML, "occurrence.txt": "id\n", "measurementorfact.txt": "id\n"})
    record, report = run(fm, data)
    assert mime_of(record) == "application/x-darwin-core-archive"
    assert report.method == "darwin-core-archive"
    assert [(v.name, v.standard_name) for v in report.variables] == [
        ("id", None),
        ("scientificName", "http://rs.tdwg.org/dwc/terms/scientificName"),
        ("decimalLatitude", "http://rs.tdwg.org/dwc/terms/decimalLatitude"),
        ("country", "http://rs.tdwg.org/dwc/terms/country"),
        ("MeasurementOrFact.measurementType", "http://rs.tdwg.org/dwc/terms/measurementType"),
    ]
    assert report.metadata == {
        "title": "Bird occurrences 2020",
        "creator": ["Doe, Jane"],
        "contributor": ["Museum X"],
        "publication_date": "2021-05-01",
        "summary": "Occurrences of birds. Second paragraph.",
        "keywords": ["Occurrence", "Birds"],
        "license": "CC-BY 4.0",
        "object_identifier": "https://doi.org/10.15468/abcd12",
        "coverage_spatial": ["8 53 12 55", "Northern Germany"],
        "coverage_temporal": "2020-01-01/2020-12-31",
        "project": "Bird Atlas",
        "contact": "Smith",
    }


DDI = """<?xml version="1.0" encoding="UTF-8"?>
<codeBook xmlns="ddi:codebook:2_5" version="2.5"><stdyDscr><citation>
<titlStmt><titl>Household survey 2019</titl><IDNo agency="DOI">doi:10.7910/DVN/ABCDEF</IDNo></titlStmt>
<rspStmt><AuthEnty affiliation="Univ A">Doe, Jane</AuthEnty><AuthEnty>Smith, John</AuthEnty></rspStmt>
<prodStmt><producer>Univ A</producer><prodDate date="2019-06-01">2019-06-01</prodDate></prodStmt>
<distStmt><distrbtr>Harvard Dataverse</distrbtr><distDate date="2020-01-15">2020-01-15</distDate></distStmt></citation>
<stdyInfo><subject><keyword>income</keyword></subject><abstract>A survey.</abstract>
<sumDscr><timePrd event="start" date="2019-01-01"/><timePrd event="end" date="2019-03-31"/><nation>Kenya</nation></sumDscr>
</stdyInfo><dataAccs><useStmt><restrctn>CC0 1.0</restrctn></useStmt></dataAccs></stdyDscr>
<dataDscr><var ID="v1" name="hhid"><labl level="variable">Household ID</labl></var>
<var ID="v2" name="income"><labl level="variable">Monthly income</labl></var></dataDscr></codeBook>"""


def test_tab_ddi_zip(fm):
    data = zip_bytes({"survey.tab": "hhid\tincome\n1\t100\n", "survey-ddi.xml": DDI})
    _, report = run(fm, data)
    assert report.method == "tab-ddi-zip"
    assert [(v.name, v.long_name) for v in report.variables] == [
        ("hhid", "Household ID"),
        ("income", "Monthly income"),
    ]
    assert report.metadata == {
        "title": "Household survey 2019",
        "creator": ["Doe, Jane", "Smith, John"],
        "publisher": "Harvard Dataverse",
        "publication_date": "2020-01-15",
        "created_date": "2019-06-01",
        "summary": "A survey.",
        "keywords": ["income"],
        "license": "CC0 1.0",
        "object_identifier": "doi:10.7910/DVN/ABCDEF",
        "coverage_spatial": ["Kenya"],
        "coverage_temporal": "2019-01-01/2019-03-31",
    }


# --- SQLite / GeoPackage --------------------------------------------------------------------------------------------
def sqlite_bytes(tmp_path, statements, rows=0, application_id=None):
    path = tmp_path / "db.sqlite"
    conn = sqlite3.connect(path)
    if application_id:
        conn.execute(f"PRAGMA application_id = {application_id}")
    for sql in statements:
        conn.execute(sql)
    conn.executemany('INSERT INTO "obs data" VALUES (?, ?, ?)', [(1, i * 0.5, 10.0) for i in range(rows)])
    conn.commit()
    conn.close()
    return path.read_bytes()


SQLITE_SCHEMA = [
    "CREATE TABLE stations (id INTEGER PRIMARY KEY, name TEXT, lat REAL, lon REAL)",
    'CREATE TABLE "obs data" (station_id INTEGER REFERENCES stations(id), depth REAL, temp REAL)',
    'CREATE INDEX i1 ON "obs data"(station_id)',
    "CREATE VIEW v AS SELECT * FROM stations",
    "CREATE TRIGGER t AFTER INSERT ON stations BEGIN DELETE FROM stations; END",
]
SQLITE_NAMES = [
    "stations.id",
    "stations.name",
    "stations.lat",
    "stations.lon",
    "obs data.station_id",
    "obs data.depth",
    "obs data.temp",
]


def test_sqlite(fm, tmp_path):
    record, report = run(fm, sqlite_bytes(tmp_path, SQLITE_SCHEMA))
    assert mime_of(record) == "application/vnd.sqlite3"
    assert report.method == "sqlite"
    assert report.variable_names() == SQLITE_NAMES
    assert report.complete


def test_sqlite_cut_uses_schema_in_head(fm, tmp_path):
    data = sqlite_bytes(tmp_path, SQLITE_SCHEMA, rows=50000)
    report = cut(fm, data, head=8192)
    assert report.variable_names() == SQLITE_NAMES
    assert not report.complete


def test_schema_statements_are_not_run_beyond_column_lists():
    statements = [
        "CREATE TABLE a (x)",
        "CREATE TABLE b AS SELECT 1",
        "CREATE VIRTUAL TABLE c USING fts5(y)",
        "CREATE TABLE d (z); DROP TABLE a",
    ]
    assert tables_from_statements(statements) == [("a", ["x"])]
    raw = b"\x00\x00CREATE TABLE t (a INTEGER, b TEXT CHECK (length(b) > 0))\x00CREATE TABLE u (c"
    assert create_statements(raw) == ["CREATE TABLE t (a INTEGER, b TEXT CHECK (length(b) > 0))"]


GPKG_SCHEMA = [
    (
        "CREATE TABLE gpkg_spatial_ref_sys (srs_name TEXT NOT NULL, srs_id INTEGER PRIMARY KEY, organization TEXT NOT NULL, "
        "organization_coordsys_id INTEGER NOT NULL, definition TEXT NOT NULL, description TEXT)"
    ),
    (
        "CREATE TABLE gpkg_contents (table_name TEXT PRIMARY KEY, data_type TEXT NOT NULL, identifier TEXT UNIQUE, "
        "description TEXT DEFAULT '', last_change DATETIME, min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE, "
        "srs_id INTEGER)"
    ),
    (
        "CREATE TABLE gpkg_geometry_columns (table_name TEXT, column_name TEXT, geometry_type_name TEXT, srs_id INTEGER, "
        "z TINYINT, m TINYINT)"
    ),
    "CREATE TABLE stations (fid INTEGER PRIMARY KEY, geom POINT, name TEXT, depth_m REAL)",
    "INSERT INTO gpkg_spatial_ref_sys VALUES ('WGS 84', 4326, 'EPSG', 4326, 'GEOGCS[...]', NULL)",
    (
        "INSERT INTO gpkg_contents VALUES ('stations', 'features', 'Stations 2020', 'CTD stations.', "
        "'2021-03-04T10:00:00.000Z', 8, 54, 9, 55, 4326)"
    ),
    'CREATE TABLE "obs data" (a, b, c)',
]


def test_geopackage(fm, tmp_path):
    record, report = run(fm, sqlite_bytes(tmp_path, GPKG_SCHEMA, application_id=0x47504B47))
    assert mime_of(record) == "application/geopackage+sqlite3"
    assert report.method == "sqlite"
    assert report.variable_names()[:4] == ["stations.fid", "stations.geom", "stations.name", "stations.depth_m"]
    assert report.metadata == {
        "title": "Stations 2020",
        "modified_date": "2021-03-04T10:00:00",
        "summary": "CTD stations.",
        "coverage_spatial": ["8 54 9 55"],
    }
    assert report.metadata_raw["stations bbox"] == "8 54 9 55 (EPSG:4326)"
