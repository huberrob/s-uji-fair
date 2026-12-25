# Development

## Layout

The package has the sub packages `s_uji.identify` and `s_uji.extract`, plus `s_uji.containers` (readers for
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
  extract/               content extraction: variables, text, metadata (see extraction.md)
  util.py                Util, Mime, Unsupported (used by both)
  cli.py                 command s-uji [folder]
  api.py                 REST API (FastAPI): POST /identify, GET /health
  auth.py                HTTP Basic login of the API (users from config/user.txt)
  config/user.txt        default users file (demo / demo)
  config/fuji_formats.json  F-UJI file types (made by tools/update_fuji_formats.py)
  signatures/            data, see signatures.md
tools/                   helper scripts
tests/                   pytest -q   (samples, regex safety, extension rule, unit tests)
benchmarks/              droid_benchmark.py, results/
cache/                   pickle cache of a source checkout (not in git)
.github/workflows/       tests (every push) and release to PyPI (GitHub release)
```

## Release

`python -m build && twine check dist/*`; the GitHub workflow `publish.yml` uploads to PyPI when a GitHub release is
published (PyPI "trusted publishing": project `s-uji-fair`, repository `huberrob/suji`, workflow `publish.yml`, environment `pypi`).
