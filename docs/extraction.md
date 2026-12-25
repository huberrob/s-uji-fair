# Content extraction

`s_uji.extract` reads the variable (column, channel, parameter) names and the text of a data file. The extractor is
chosen by the format s-uji identified (MIME type or PUID of the record), never by the extension, so `.las` (Log ASCII
or lidar), `.bed`, `.cdf` and other shared extensions go to the right parser. Without a matching extractor a file that is
text by its content (UTF-8 / UTF-16 with BOM / Windows-1252, no NUL bytes) gives its text; anything else gives `None`.

```python
from s_uji.extract import extract_content, identify_and_extract, identify_and_extract_file

fm = FileMatcher.cached()
rec = fm.identify(data, "file.na", size=size, head_len=head_len)
report = extract_content(rec, data, size=size, head_len=head_len, matcher=fm)   # DataContentReport (or None)
report.variable_names()

# or in one step: the record plus "content"
rec = identify_and_extract(data, "file.na", matcher=fm, size=size, head_len=head_len)
rec = identify_and_extract_file(path, matcher=fm)      # reads the first 5 MB and the last 256 KiB
rec["content"]   # {"variables": [{"name", "long_name", "standard_name", "unit"}], "text", "method", "complete",
                 #  "warnings", "metadata", "metadata_raw"}
```

`matcher` is the FileMatcher that identified the file; the archive extractors identify their members with it (without
it: one `FileMatcher.cached()` per process).

`text` is the whitespace-normalised text of head and tail for text formats, the joined names, long names and units
otherwise. `complete` is False if only head and tail were available and the variables may be incomplete (header formats
stay complete). REST API: `POST /identify?extract=true`. Formats so far (no extra dependencies): any text, CSV/TSV and
tab tables with a header row (PANGAEA, SDRF, VEP, AIRR, ISA-Tab), NASA Ames (FFI 1001-4010), BADC-CSV, SeaDataNet ODV and MEDATLAS,
Log ASCII (LAS 1.2-3.0), AGS 3/4, mzTab, GCT, mwTab, ATF, Igor text, SYLK, DIF, NDJSON, RINEX/CRINEX, SINEX
(also Bias and Troposphere; parameter and bias types with long names), IONEX, SP3, ANTEX, GSE2, CREX; binary headers: NetCDF classic (CDF-1/2/5, also AMBER),
FITS, dBASE, EDF/BDF, GDF, FCS, NumPy .npy/.npz, and the BrainVision header (.vhdr). Binary headers are parsed byte by
byte: no data are decoded and nothing is unpickled; patient and specimen fields (EDF/BDF/GDF patient, FCS $SRC/$SMNO)
are never read. Spreadsheets in XML: OpenDocument (ODS, OTS, flat FODS), OpenOffice.org Calc (SXC) and Gnumeric give
the header row of each sheet (first non-empty row, if mostly text). Data packages: Frictionless Data Package
(datapackage.json, also gzip-compressed or in a ZIP; schema fields, `rdfType` as `standard_name`), Darwin Core Archive
(meta.xml terms: local name, term URI as `standard_name`; EML metadata) and Dataverse TAB-DDI (DDI Codebook
variables and citation). SQLite and GeoPackage: the columns of the tables (opened read-only in memory, schema only, no
views or triggers run; of a cut file the CREATE TABLE statements in the head). Compressed XML and JSON is read
incrementally with size limits; ZIP packages also from head and tail of a large file. Excel: Office Open XML
(xlsx, xlsm, xltx, xltm, xlam, Strict), Excel 97-2003 and 5.0/95 (BIFF8/BIFF5, own OLE2 reader, no olefile needed)
and Excel 2003 XML give the header row of each sheet; GraphPad Prism XML (pzfx) the X/Y column titles of its tables.
Statistics packages: Stata .dta (releases 105-121), SPSS .sav/.zsav and portable .por, SAS transport (XPORT 5 and
8/9) give variable names with their labels as `long_name`; only the header or dictionary is read. SAS7BDAT needs the
optional pyreadstat (`pip install s-uji-fair[extract]`); without it a .sas7bdat gives `None` as before. R data
(RDS and RData; XDR or native binary, uncompressed or gzip/bzip2/xz) is read by an own reader of R's serialization
format that evaluates nothing and skips the data: data frame columns (with the haven `label` or foreign
`variable.labels` as `long_name` and the `units` attribute as `unit`), the names of named lists, the column names of
matrices, otherwise the object names; a single data set label becomes the `title`. R writes the attributes after the
data, so a cut R file usually gives no variables. MATLAB MAT-files: Level 4 and Level 5 (also compressed; only the
array headers are read: variable names, class and size, struct field names as `s.field`, the creation date of the
header) and 7.3 (HDF5, see below). HDF5, NetCDF-4 and MATLAB 7.3 need the optional pyfive (in the `extract` extra; h5py
is used if installed instead): the datasets become variables (path, `long_name`/`description`, `standard_name`,
`units`), NetCDF-4 dimensions without a variable are left out, the root attributes are mapped like NetCDF (ACDD/CF);
without either library these files give `None` as before. Compressed files and archives: gzip, bzip2, xz, tar (also
compressed) and ZIP are unpacked in memory, each member is identified and extracted, and the results are merged (members
in `metadata_raw`); limits: 2 nesting levels, 50 members, 5 MB per member, 64 MB in all; folders and system files
(`__MACOSX/`, `.DS_Store`, ...) are skipped. A ZIP without central directory (cut download) is read through its local
headers (never complete). They are fallbacks: a format inside a ZIP or gzip with an extractor of its
own (Data Package, npz, zipped shapefile, RDS, ...) is tried first. Not yet: xlsb, Apple Numbers, Lotus/Quattro, Minitab,
JMP. Geodata (standard library only, no
GDAL): GeoTIFF (also BigTIFF and COG; bands with name and unit from the GDAL_METADATA tag, CRS from the GeoKeys,
extent, TIFF text tags), zipped shapefiles (attribute fields from the .dbf, CRS from the .prj, extent from the .shp),
.shp, .prj and ESRI ASCII grid headers, FlatGeobuf (columns, envelope, CRS), GeoJSON and TopoJSON (feature
properties), KML and KMZ (schema fields, extended data, also layer files of a KMZ), GPX (point fields and extension
elements) and GML feature collections (feature properties). `coverage_spatial` is "W S E N" in degrees; projected
extents are converted for UTM (WGS 84 and ETRS89) and Web Mercator, other projected extents stay in
`metadata_raw` (`bbox`, `crs`).

`metadata` holds descriptive metadata stated in the file, with the keys of F-UJI where it has one (`title`, `creator`,
`contributor`, `publisher`, `publication_date`, `created_date`, `modified_date`, `summary`, `keywords`, `license`,
`object_identifier`, `coverage_spatial`, `coverage_temporal`) and our own otherwise (`creator_affiliation`, `project`,
`source`, `software`, `contact`); `creator`, `contributor`, `keywords` and `coverage_spatial` are lists, dates are ISO 8601
where the notation is known. Dates of creation or revision are never reported as `publication_date` (only a citation in
the file gives one, e.g. PANGAEA). `metadata_raw` has the same information with the format's own keys (provenance).
Sources so far: PANGAEA text export (citation, licence, project, coverage), BADC-CSV, NASA Ames, LAS (~Well), AGS
(PROJ, TRAN), mzTab (MTD), mwTab, NASA Ames special comments (summary), ATF, DIF, RINEX, IONEX, ANTEX, SINEX, SP3, NetCDF global attributes (ACDD/CF),
FITS primary header, EDF+ recording field, FCS keywords, ODF meta.xml / Gnumeric summary, Data Package descriptor,
EML, DDI citation, GeoPackage gpkg_contents, OOXML docProps, OLE2 SummaryInformation (xls), Stata data label, notes
and time stamp, SPSS file label and documents, SAS data set labels, MEDATLAS cruise header (chief scientist, institute, project,
platform, period, region). For SeaDataNet ODV and MEDATLAS the P01 term of the `SDN_parameter_mapping` becomes the
`standard_name` of a variable (e.g. `SDN:P01::TEMPPR01`); the mapping (P06 unit, L22 instrument) and the
`sdn_reference` links are in `metadata_raw`.

The binary sample files in `tests/samples/extract` are written by `tools/make_extract_samples.py` (needs netCDF4,
astropy, pyedflib, flowio, numpy; s-uji itself does not). Real example files (SeaDataNet, NASA Ames, BADC-CSV,
SINEX, Excel and statistics files of the pandas test suite, ESRI files, R files of the pyreadr test suite) are not
kept in the repository: point `S_UJI_EXTRACT_SAMPLES` to a local folder with them (sub folders `sdn/`, `nasa_ames/`,
`badc/`, `sinex/`, `office/`, `esri/`, `r/`),
otherwise their tests are skipped; `python tests/external_samples.py` lists the
expected files.

An extractor is a function registered for MIME types and PUIDs; it returns a `DataContentReport` or `None`
(not its format after all, the next candidate is tried):

```python
from s_uji.extract import DataContentReport, DataVariable, extractor

@extractor("my-format", mimes=("application/x-my-format",), puids=("fmt/9999",), requires=("h5py",))
def my_format(sample):            # sample: FileSample with head, tail, size, is_complete, head_text(), ...
    return DataContentReport(variables=[DataVariable("temp", unit="K")])
```

`requires` names optional modules; if one is missing the extractor is skipped with a warning. `fallback=True` puts an
extractor after all others of the same MIME type or PUID (used by the generic archive extractors).
