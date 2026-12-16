"""Content extraction for data files: variable (column, channel, parameter) names and text.

The extractor is chosen by the format s-uji identified (MIME type / PRONOM PUID of the identification record), not by
the file extension. Without a matching extractor, text files (recognised by their content) give their text.

    from s_uji import FileMatcher
    from s_uji.extract import extract_content

    fm = FileMatcher.cached()
    record = fm.identify(data, "file.na", size=size, head_len=head_len)
    report = extract_content(record, data, size=size, head_len=head_len)   # DataContentReport or None
    report.variable_names(), report.text, report.method, report.complete, report.metadata, report.metadata_raw

or in one step (identification record plus ``record["content"] = report.as_dict()``):

    from s_uji.extract import identify_and_extract, identify_and_extract_file

    record = identify_and_extract(data, "file.na", matcher=fm, size=size, head_len=head_len)
    record = identify_and_extract_file("path/file.na", matcher=fm)

s_uji.identify does not use s_uji.extract; the extractors identify embedded files (members of archives) with the
matcher passed here (default: one FileMatcher.cached() per process).
"""

from __future__ import annotations

from . import (  # noqa: F401  (modules register their extractors on import)
    archives,
    binary_headers,
    databases,
    geo,
    geo_markup,
    hdf5,
    matlab,
    office,
    packages,
    rdata,
    spreadsheets,
    statistics,
    tables,
    text,
    text_headers,
)
from .base import (
    EXTRACT_HEAD,
    EXTRACT_TAIL,
    FUJI_METADATA_KEYS,
    MAX_TEXT_CHARS,
    MAX_VARIABLES,
    METADATA_KEYS,
    OWN_METADATA_KEYS,
    DataContentReport,
    DataVariable,
    FileSample,
    default_matcher,
    extract_content,
    extractor,
    format_keys,
    identify_and_extract,
    identify_and_extract_file,
    matcher_of,
    registered_extractors,
)

__all__ = [
    "EXTRACT_HEAD",
    "EXTRACT_TAIL",
    "FUJI_METADATA_KEYS",
    "MAX_TEXT_CHARS",
    "MAX_VARIABLES",
    "METADATA_KEYS",
    "OWN_METADATA_KEYS",
    "DataContentReport",
    "DataVariable",
    "FileSample",
    "default_matcher",
    "extract_content",
    "extractor",
    "format_keys",
    "identify_and_extract",
    "identify_and_extract_file",
    "matcher_of",
    "registered_extractors",
]
