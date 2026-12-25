# s-uji

Identifies the format of data files from their content and extracts variables, text and metadata from them.
Made for the FAIR assessment service [F-UJI](https://github.com/pangaea-data-publisher/fuji). Pure Python, no required
dependencies.

- **Identification:** signatures of PRONOM (DROID), Apache Tika and own ones for scientific formats. Archives (ZIP, TAR, gzip,
  7z, ...) are recognised together with the files in them.
- **Extraction:** names and units of variables, text and descriptive metadata, e.g. from CSV, Excel, NetCDF, HDF5, FITS,
  SPSS, Stata, R, MATLAB, GeoTIFF and shapefiles.

## Installation

```
pip install s-uji-fair
```

| Extra | For |
|---|---|
| `s-uji-fair[extract]` | variables of HDF5, NetCDF-4, MATLAB 7.3 and SAS7BDAT files |
| `s-uji-fair[api]` | REST API |

The signature files of PRONOM (DROID) and Apache Tika are not part of the package, they are downloaded on first use. This
needs internet access. `S_UJI_NO_DOWNLOAD=1` switches the download off.

## Usage

```python
from s_uji import FileMatcher

fm = FileMatcher.cached()                  # loads the signatures once per process
rec = fm.identify_file("document.pdf")     # or: fm.identify(data, "document.pdf")
print(rec["identifiers"][0]["value"])      # application/pdf
```

The record holds the format name, a category, MIME type and PRONOM PUID of the best match, and all matches in `details`
([all fields](https://github.com/huberrob/suji/blob/master/docs/result.md)).

Variables, text and metadata:

```python
from s_uji.extract import identify_and_extract_file

rec = identify_and_extract_file("data.csv", matcher=fm)
print(rec["content"]["variables"])
```

`FileMatcher` is not thread-safe: use a lock or one matcher per thread.

Command line, for all files of a folder:

```
s-uji path/to/folder
```

REST API:

```
s-uji-api --port 8000
curl -u demo:demo -F "file=@document.pdf" http://127.0.0.1:8000/identify
```

The login `demo` / `demo` is for testing only. Set up your own users before the API can be reached from outside
([how to](https://github.com/huberrob/suji/blob/master/docs/api.md)).

## Documentation

- [Result record](https://github.com/huberrob/suji/blob/master/docs/result.md): fields and F-UJI file types
- [Content extraction](https://github.com/huberrob/suji/blob/master/docs/extraction.md): supported formats, own extractors
- [REST API](https://github.com/huberrob/suji/blob/master/docs/api.md): login, large files, settings
- [Signatures](https://github.com/huberrob/suji/blob/master/docs/signatures.md): sources, updates, own signatures
- [Development](https://github.com/huberrob/suji/blob/master/docs/development.md): code layout, release
