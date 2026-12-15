"""Content extraction for data files: variable (column, channel, parameter) names and text.

The extractor is chosen by the format s-uji identified (MIME type / PRONOM PUID of the identification record), not by
the file extension. Without a matching extractor, text files (recognised by their content) give their text.

    from s_uji import FileMatcher
    from s_uji.extract import extract_content

    fm = FileMatcher.cached()
    record = fm.identify(data, "file.na", size=size, head_len=head_len)
    report = extract_content(record, data, size=size, head_len=head_len)   # DataContentReport or None
    report.variable_names(), report.text, report.method, report.complete, report.metadata, report.metadata_raw

or in one step: ``fm.identify(data, name, extract=True)`` adds ``record["content"] = report.as_dict()``.
"""

from __future__ import annotations

from . import (  # noqa: F401  (modules register their extractors on import)
    binary_headers,
    databases,
    geo,
    geo_markup,
    office,
    packages,
    spreadsheets,
    statistics,
    tables,
    text,
    text_headers,
)
from .base import (
    FUJI_METADATA_KEYS,
    MAX_TEXT_CHARS,
    MAX_VARIABLES,
    METADATA_KEYS,
    OWN_METADATA_KEYS,
    DataContentReport,
    DataVariable,
    FileSample,
    extract_content,
    extractor,
    format_keys,
    registered_extractors,
)

__all__ = [
    "FUJI_METADATA_KEYS",
    "MAX_TEXT_CHARS",
    "MAX_VARIABLES",
    "METADATA_KEYS",
    "OWN_METADATA_KEYS",
    "DataContentReport",
    "DataVariable",
    "FileSample",
    "extract_content",
    "extractor",
    "format_keys",
    "registered_extractors",
]
