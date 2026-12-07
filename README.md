# s-uji

File type identification for FAIR assessment (F-UJI): DROID (PRONOM) and Tika-style signatures in one matcher.
Install: `pip install -e .` (distribution `s-uji`, import `s_uji`, commands `s-uji` and `s-uji-api`).

## Layout

```
src/s_uji/        package (pip install -e .)
  matcher.py             FileMatcher: stages, priority, fallbacks, public API, cache
  index.py               AnchorIndex, TrieNode
  sequence.py            SequenceMatcher
  pattern.py             Pattern (DROID pattern language), Score (bits)
  container.py           ContainerHelper (ZIP, OLE2, GZIP)
  util.py                Util, Mime, Unsupported
  cli.py                 python -m s_uji [folder]
  api.py                 REST API (FastAPI): POST /identify, GET /health
  importers/             base.py, droid.py, tika.py   (one file per signature format)
  updater.py             SignatureUpdater: downloads missing DROID / Tika files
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

## REST API

```
pip install -e .[api]
python -m s_uji.api --port 8000          # or: uvicorn s_uji.api:app;  docs: http://127.0.0.1:8000/docs
```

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
`droid/custom_container.xml` in DROID container format. Further `*.xml` files in `custom/` or a new sub folder with Tika-format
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
