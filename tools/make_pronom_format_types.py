"""Creates pronom_format_types.json (PUID -> PRONOM formatTypes, e.g. "Image (Raster)", "Dataset") from a clone of
https://github.com/nationalarchives/pronom (folder signatures/). The DROID signature XML does not contain this field.
Usage: python make_pronom_format_types.py <path to pronom clone> <output folder, the one with the DROID signature file>"""
import glob, json, re, sys
repo, out = sys.argv[1], sys.argv[2]
types = {}


def normalize(value):
    """"Image (Raster), Dataset" -> ["Image", "Dataset"]: text in brackets removed, comma separated types as a list."""
    out = []
    for part in value.split(","):
        part = re.sub(r"\s*\([^)]*\)", "", part).strip()
        if part and part not in out:
            out.append(part)
    return out


for f in glob.glob(f"{repo}/signatures/*/*.json"):
    with open(f, encoding="utf-8") as fh:
        d = json.load(fh)
    puid = next((i["identifierText"] for i in (d.get("identifiers") or []) if i["identifierType"] == "PUID"), None)
    if puid and d.get("formatTypes"):
        types[puid] = normalize(d["formatTypes"])
with open(f"{out}/pronom_format_types.json", "w", encoding="utf-8") as fh:
    json.dump(types, fh, ensure_ascii=False, indent=0, sort_keys=True)
print(len(types), "formats with a type")
