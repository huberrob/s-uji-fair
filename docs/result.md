# Result record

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
