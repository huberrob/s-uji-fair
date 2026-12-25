# Signatures

All signatures live in `src/s_uji/signatures/` (another folder: `signatures=` argument or `S_UJI_SIGNATURES`).
The signature files of DROID and Tika are not part of the package, they are downloaded on first use.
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

## Rules for custom.xml

* `<comment>` holds the title only; remarks go into XML comments `<!-- ... -->` (no `--` inside).
* Regex in `type="regex"`: write `\\[` for a literal `[` and `\\\\` for a backslash (Tika decoding removes one
  backslash); keep `-` at the end of a class; no look-aheads; prefer `string` with `offset="0:N"` and nested `<match>`.
* After a change: delete the files in `cache/`, run `pytest -q`.

## Extension rule

A text file that no signature recognised is identified by a glob that is marked `weight="100"` in the MIME XML
(`<glob pattern="*.smi" weight="100"/>`) if that glob belongs to exactly one type. Binary files are not touched.
Mark only extensions that are distinctive.

## Where the files are

- Signatures: `s_uji/signatures/` inside the package; another folder via `FileMatcher.cached(signatures=...)` or `S_UJI_SIGNATURES`.
- Cache: `S_UJI_CACHE`, else `cache/` in a source checkout, else the per-user cache folder (`~/.cache/s-uji`,
  `%LOCALAPPDATA%\\s-uji\\Cache`, `~/Library/Caches/s-uji`). Delete the `*.s_uji.cache` files there to rebuild.
