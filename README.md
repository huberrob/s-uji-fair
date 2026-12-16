# s-uji

File type identification and content extraction for FAIR assessment (F-UJI): DROID (PRONOM) and Tika-style signatures in
one matcher (`s_uji.identify`), variables, text and metadata of data files (`s_uji.extract`).
Install: `pip install s-uji-fair` (from a checkout: `pip install -e .`). Distribution `s-uji-fair`, import `s_uji`, commands `s-uji` and `s-uji-api`.

## Layout

Since 2.0 the package has the sub packages `s_uji.identify` and `s_uji.extract`, plus `s_uji.containers` (readers for
ZIP, OLE2, 7z and compressed streams used by both). `from s_uji import FileMatcher` works as before; the old module paths
(`s_uji.matcher`, `s_uji.container`, `s_uji.importers`, ...) are now `s_uji.identify.matcher`,
`s_uji.identify.container`, `s_uji.identify.importers`, ... The dependencies go one way only: `s_uji.extract` uses
`s_uji.identify`, `s_uji.identify` never imports `s_uji.extract`.

```
src/s_uji/        package (pip install -e .)
  identify/              file type identification
    matcher.py             FileMatcher: stages, priority, fallbacks, public API, cache
    index.py               AnchorIndex, TrieNode
    sequence.py            SequenceMatcher
    pattern.py             Pattern (DROID pattern language), Score (bits)
    container.py           ContainerHelper: container signatures (ZIP, OLE2, GZIP, 7z), members of generic archives
    fuji.py                F-UJI file types of the best match (config/fuji_formats.json)
    importers/             base.py, droid.py, tika.py   (one file per signature format)
    updater.py             SignatureUpdater: downloads missing DROID / Tika files
  containers/            readers shared by identify and extract (standard library only)
    sparse.py              SparseFile: head + tail of a large file
    compressed.py          gzip, bzip2, xz: recognise, name, decompress the start
    ziplocal.py            ZIP entries from the local headers (ZIP without central directory)
    compound.py            OLE2 compound file reader (used when olefile is missing, and by extract)
    sevenzip.py            entry names of 7z archives (header, LZMA/LZMA2 via the lzma module)
    members.py             folders and system files in archives (__MACOSX/, .DS_Store, ...)
  extract/               content extraction: variables, text, metadata (see "Content extraction")
  util.py                Util, Mime, Unsupported (used by both)
  cli.py                 python -m s_uji [folder]
  api.py                 REST API (FastAPI): POST /identify, GET /health
  auth.py                HTTP Basic login of the API (users from config/user.txt)
  config/user.txt        default users file (demo / demo)
  config/fuji_formats.json  F-UJI file types (made by tools/update_fuji_formats.py)
  signatures/            data (shipped with the wheel), see "Signatures" below
tools/                   helper scripts
tests/                   pytest -q   (samples, regex safety, extension rule, unit tests)
benchmarks/              droid_benchmark.py, results/
cache/                   pickle cache of a source checkout (not in git)
.github/workflows/       tests (every push) and release to PyPI (GitHub release)
```

## Usage

```python
from s_uji import FileMatcher
fm = FileMatcher.cached()                      # the signatures shipped with the package
for path, rec in fm.identify_files(["a.smi"]):     # also: fm.identify_file(path), fm.identify(data, "name")
    print(rec["identifiers"][0]["value"], rec["category"])
```

Result of one file:

```json
{
  "filename": "document.pdf",
  "filesize": 84231,
  "format_name": "Acrobat PDF 1.4 - Portable Document Format",
  "category": "Page Description",
  "fuji_key": "portable_document_format",
  "level": ["long term format", "archive format"],
  "lifecycle": "active",
  "introduced": "1990s",
  "discipline": ["interdisciplinary"],
  "identifiers": [
    {"value": "application/pdf", "scheme": "MIME",   "uri": null},
    {"value": "fmt/18",          "scheme": "PRONOM", "uri": "https://www.nationalarchives.gov.uk/pronom/fmt/18"}
  ],
  "details": [ {"name": "...", "puid": "fmt/18", "mime": "...", "score": 104.0,
                "sigid": "20", "source": "droid", "method": "signature"}, ... ]
}
```

`format_name` and `category` are those of the best match. `identifiers[0]` is the preferred MIME type (best match, without parameters); a PRONOM PUID follows if the best
match has one. `details` holds all matches, best first. Empty file: `application/x-zerosize`; no match:
`application/octet-stream`. `identify_inner(path)` identifies the entries of an archive the same way.

`category` is the main PRONOM format type of the best match (`"Image"`; if there are several, the first one:
`["Image", "Dataset"]` -> `"Image"`); for formats without a PRONOM type
it comes from the MIME type (image/ -> Image, text/ -> Text, chemical/ -> Dataset).

`fuji_key`, `level`, `lifecycle`, `introduced` and `discipline` come from the F-UJI file type list (Robert Huber,
F-UJI file types, CC BY 4.0), shipped as `config/fuji_formats.json`: the key of the entry, its `reason` list as
`level` (scientific format, open format, archive format, long term format), whether the format is active or legacy,
the decade it appeared and its disciplines. The entry of the best match is looked up by PUID, then by its MIME types,
never by file extension; if several entries name the identifier, the one that lists it first wins, then the more
specific one (fewer identifiers). Formats not in the list give `null` in all five fields. After a change of the YAML
in F-UJI: `python tools/update_fuji_formats.py path/to/file_types.yaml` (needs PyYAML).

## REST API

```
pip install -e .[api]
python -m s_uji.api --port 8000          # or: uvicorn s_uji.api:app;  docs: http://127.0.0.1:8000/docs
```

### Login (HTTP Basic)

All endpoints need a login. The users are read from a text file, one per line (`user = password`, `#` = comment).
The package ships `config/user.txt` with the user `demo` / `demo` (the API prints a warning while that login is active):

```
# user = password (hash from  s-uji-api --hash-password, or plain text)
demo  = demo
alice = pbkdf2_sha256$600000$<salt>$<hash>
```

```
s-uji-api --hash-password                          # asks for the password, prints the hash
s-uji-api --users /etc/s-uji/user.txt --port 8000  # or: S_UJI_USERS=/etc/s-uji/user.txt (also for uvicorn s_uji.api:app)
curl -u alice:secret -F "file=@document.pdf" https://example.org/identify
```

Without `--users` / `S_UJI_USERS` the file inside the package is used (`site-packages/s_uji/config/user.txt`): edit it there
or, better, keep your own file outside the package (it would be overwritten by an update). Put your own users in and
remove `demo` before the API can be reached from outside.

`--no-auth` switches the login off (only if a proxy in front does it). Notes: Basic authentication sends the password with
every request, so use HTTPS (Apache/nginx as proxy). A client with more than 10 failed logins per minute gets 429. Users
are read once at start (restart after changing the file). Browser pages on another origin send the header
`Authorization` (CORS allows it, see `S_UJI_CORS_ORIGINS`).

`POST /identify` identifies by value (file name + bytes) and returns the record shown above:

```
curl -F "file=@document.pdf" http://127.0.0.1:8000/identify                                  # multipart upload
curl --data-binary @document.pdf -H "Content-Type: application/octet-stream" \
     "http://127.0.0.1:8000/identify?filename=document.pdf"                                 # raw body + file name
```

Large files need not be uploaded completely: a client may send only the first 256 KiB (`head`) and the last 256 KiB (`tail`) plus the real size:

```
curl -F filename=big.pdf -F filesize=3000016 -F head=@head.bin -F tail=@tail.bin http://127.0.0.1:8000/identify
```

Those defaults are enough: the signatures look at most 256 KiB from the start and about 128 KiB from the end
(`FileMatcher.extents()`). A ZIP central directory (roughly 70 bytes per entry) must fit into the tail: 256 KiB are
enough for about 3 500 entries; archives with more entries need a larger tail. The server knows where the head ends, so ZIP/OOXML (docx, xlsx, pptx, ...) are read through
their directory at the end of the file (`SparseFile`); only entries that lie in the gap are not readable. Send `head` and
`tail` as two parts (one joined blob would hide the split point). In Python: `fm.identify(head + tail, name, size=N, head_len=len(head))`.

The file name is only used for extension rules and may be left out. Larger uploads than `S_UJI_MAX_BYTES`
(default 32 MB) give 413. `GET /health` reports the loaded signatures. A browser page on another origin may call the API if its origin is listed in `S_UJI_CORS_ORIGINS`
(comma separated, default `http://localhost:3000,https://localhost:3000`; `*` = any). The matcher is not thread-safe, so
identifications run one after the other.

## Content extraction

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
it: one `FileMatcher.cached()` per process). `FileMatcher.identify(..., extract=True)` of 2.0 is gone: the matcher
does not extract.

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

## Signatures

All signatures live in `src/s_uji/signatures/` (shipped with the wheel; another folder: `signatures=` argument or `S_UJI_SIGNATURES`).
Every sub folder is a source of its own (`result["source"]`):

```
signatures/
  droid/      PRONOM: DROID_SignatureFile_V<N>.xml, container-signature-<date>.xml (the newest of each is used),
              pronom_format_types.json (PUID -> types, made by tools/make_pronom_format_types.py),
              custom_container.xml (container signatures maintained here, DROID format)
  tika/       tika-mimetypes.xml (Apache Tika)
  qgis/ chemical/ biosig/   further MIME XML files in Tika format, taken over from their projects
  custom/     custom.xml: our own signatures (Tika format)
```

`droid/`, `tika/`, `qgis/`, `chemical/` and `biosig/` are taken over from upstream: replace them as a whole, do not edit them.

**Missing files are downloaded.** Whenever the index is built, `SignatureUpdater` checks that `droid/` holds a DROID signature
file and a container signature file and that `tika/` holds `tika-mimetypes.xml`. Anything missing is fetched (PRONOM
`binary-signature.xml` / `container-signature.xml`, Tika from GitHub) and stored with a version in its name. Files that are
present are never replaced; to update, put the newer file next to the old one (the highest version wins). If the download
fails you get a warning and the matcher continues with what it has. Switch off with `S_UJI_NO_DOWNLOAD=1` or `SignatureUpdater.ENABLED = False`.

## Own signatures

Own signatures go into the `custom/` folder (`signatures/custom/custom.xml`) and **must be written in Tika MIME XML format**
(`<mime-type>` with `<magic>`/`<match>`, `<glob>`, `<sub-class-of>`), not as DROID XML. Never change the upstream folders:
the next update would overwrite it. Only container signatures (ZIP/OLE2 contents) are an exception: they go to
`droid/custom_container.xml` in DROID container format (OLE2 files are read with olefile if it is installed, otherwise
with s_uji's own reader). Besides ZIP and OLE2 it knows two container types of its own:
`GZIP` (the first decompressed bytes as the single entry `.`) and `7Z` (the entry names from the 7z header; entries are
not decompressed, so only paths can be tested, and `*.ext` stands for "some entry ends with .ext"). A container format
whose mapping names a MIME type instead of a PUID gets that MIME type as identifier; formats without a PUID are always
mapped to a MIME type this way (BagIt, REFI-QDA, ATLAS.ti, DCP, Darwin Core Archive, ArcGIS, ...). Further `*.xml` files in `custom/` or a new sub folder with Tika-format
XML are loaded as additional sources. The rules are under "Rules for custom.xml" below.

## Where the files are

- Signatures: `s_uji/signatures/` inside the package; another folder via `FileMatcher.cached(signatures=...)` or `S_UJI_SIGNATURES`.
- Cache: `S_UJI_CACHE`, else `cache/` in a source checkout, else the per-user cache folder (`~/.cache/s-uji`,
  `%LOCALAPPDATA%\\s-uji\\Cache`, `~/Library/Caches/s-uji`). Delete the `*.s_uji.cache` files there to rebuild.

## Release

`python -m build && twine check dist/*`; the GitHub workflow `publish.yml` uploads to PyPI when a GitHub release is
published (PyPI "trusted publishing": project `s-uji-fair`, repository `huberrob/suji`, workflow `publish.yml`, environment `pypi`).

## Extension rule

A text file that no signature recognised is identified by a glob that is marked `weight="100"` in the MIME XML
(`<glob pattern="*.smi" weight="100"/>`) if that glob belongs to exactly one type. Binary files are not touched.
Mark only extensions that are distinctive.

## Rules for custom.xml

* `<comment>` holds the title only; remarks go into XML comments `<!-- ... -->` (no `--` inside).
* Regex in `type="regex"`: write `\\[` for a literal `[` and `\\\\` for a backslash (Tika decoding removes one
  backslash); keep `-` at the end of a class; no look-aheads; prefer `string` with `offset="0:N"` and nested `<match>`.
* After a change: delete the files in `cache/`, run `pytest -q`.
