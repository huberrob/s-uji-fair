"""Identify a file and extract its variables and metadata.

Usage: python demo/extract_demo.py path/to/file
"""

import os
import sys


def main(path):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))  # run from a checkout
    from s_uji import FileMatcher

    rec = FileMatcher.cached().identify_file(path, extract=True)
    ids = ", ".join(i["value"] for i in rec["identifiers"])
    print(f"File:     {rec['filename']} ({rec['filesize']} bytes)")
    print(f"Format:   {rec['format_name']} [{ids}]")
    content = rec.get("content")
    if not content:
        print("Content:  nothing extracted (no extractor for this format and not text)")
        return rec
    print(f"Method:   {content['method']} (complete: {content['complete']})")
    print(f"Variables ({len(content['variables'])}):")
    for v in content["variables"]:
        extra = ", ".join(f"{k}={v[k]}" for k in ("long_name", "standard_name", "unit") if v[k])
        print(f"  - {v['name']}" + (f"  ({extra})" if extra else ""))
    if content["metadata"]:
        print("Metadata:")
        for key, value in content["metadata"].items():
            print(f"  {key}: {'; '.join(value) if isinstance(value, list) else value}")
    text = content["text"]
    print(f"Text:     {text[:200]}{' ...' if len(text) > 200 else ''}")
    for w in content["warnings"]:
        print(f"Warning:  {w}")
    return rec


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else r"C:\Users\rhuber\Documents\Jupyter\file_magic\science_files\ctd_dy052_001_2db.nc")
