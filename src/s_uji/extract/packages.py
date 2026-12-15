"""Stage 5 (standard library part): data packages, i.e. data files plus a machine-readable description.

Frictionless Data Package (datapackage.json, alone, gzip-compressed or in a ZIP), Darwin Core Archive (ZIP with
meta.xml and EML) and Dataverse TAB-DDI (ZIP with tab files and a DDI codebook). The variables come from the
description (schema fields, DwC terms, DDI variables), the metadata from its citation part. Package ZIPs without a
signature of their own are identified as ZIP; their extractors return None for other ZIP files.
"""

from __future__ import annotations

import json
import posixpath
import zipfile
import zlib

from .base import DataContentReport, DataVariable, extractor, parse_date
from .office import _Truncated, attr, gzip_chunks, iter_xml, local, open_zip, text_of, zip_member_chunks

MAX_JSON_BYTES = 16 * 1024 * 1024
MAX_MEMBERS = 10_000  # ZIP entries looked at to find the description

ZIP_MIMES = ("application/zip",)
ZIP_PUIDS = ("x-fmt/263",)
_ZIP_ERRORS = (zipfile.BadZipFile, OSError, ValueError, EOFError, zlib.error, KeyError, _Truncated)


def _report(variables, complete, meta, raw, warnings=()):
    return DataContentReport(
        variables=list(variables),
        complete=complete,
        metadata=dict(meta),
        metadata_raw=dict(raw),
        warnings=list(warnings),
    )


def _zip_or_none(sample):
    if sample.head[:4] != b"PK\x03\x04":
        return None
    try:
        return open_zip(sample)
    except (zipfile.BadZipFile, OSError, ValueError):
        return None


def read_member(zf, name: str, limit: int) -> bytes:
    """Bytes of a ZIP entry, at most `limit` (decompressed); raises _Truncated beyond that."""
    if zf.getinfo(name).file_size > limit:
        raise _Truncated
    out = bytearray()
    for chunk in zip_member_chunks(zf, name):
        out += chunk
        if len(out) > limit:
            raise _Truncated
    return bytes(out)


def _root_member(names, wanted: str):
    """The entry `wanted` in the root of the ZIP or in a single top directory ('pkg/datapackage.json')."""
    for name in names:
        if name == wanted or (name.endswith("/" + wanted) and name.count("/") == 1):
            return name
    return None


def _scalar(value) -> str | None:
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        return str(value)
    return None


# --- Frictionless Data Package ----------------------------------------------------------------------------------
_CREATOR_ROLES = {"author", "creator", "principalinvestigator", "datacollector", "projectleader", "researcher"}


def _person(c) -> str | None:
    if isinstance(c, str):
        return c
    if not isinstance(c, dict):
        return None
    name = c.get("title") or " ".join(p for p in (c.get("givenName"), c.get("familyName")) if isinstance(p, str))
    return name if isinstance(name, str) and name.strip() else None


def datapackage_metadata(pkg: dict) -> tuple:
    """(metadata, raw) of a Data Package descriptor (v1 and v2 property names)."""
    meta, raw = {"creator": [], "contributor": [], "keywords": []}, {}
    for key, value in pkg.items():
        if (s := _scalar(value)) is not None:
            raw[key] = s
    meta["title"] = pkg.get("title") if isinstance(pkg.get("title"), str) else None
    meta["summary"] = pkg.get("description") if isinstance(pkg.get("description"), str) else None
    if isinstance(pkg.get("keywords"), list):
        meta["keywords"] = [k for k in pkg["keywords"] if isinstance(k, str)]
    ident = pkg.get("id")
    if isinstance(ident, str):
        meta["object_identifier"] = ident
    if isinstance(pkg.get("created"), str):
        meta["created_date"] = parse_date(pkg["created"]) or pkg["created"]
    licenses = [lic for lic in pkg.get("licenses") or () if isinstance(lic, dict)]
    if licenses:
        lic = licenses[0]
        meta["license"] = lic.get("path") or lic.get("name") or lic.get("title")
    for c in pkg.get("contributors") or ():
        name = _person(c)
        if not name:
            continue
        roles = c.get("roles") or [c.get("role")] if isinstance(c, dict) else []
        roles = {str(r).lower().replace("_", "") for r in roles if r}
        if "publisher" in roles:
            meta["publisher"] = meta.get("publisher") or name
        elif "contact" in roles or "contactperson" in roles:
            meta["contact"] = meta.get("contact") or name
        elif roles & _CREATOR_ROLES or not roles:
            meta["creator"].append(name)
        else:
            meta["contributor"].append(name)
    if isinstance(pkg.get("homepage"), str):
        meta["source"] = pkg["homepage"]
    return meta, raw


def schema_variables(schema, prefix: str = "") -> list:
    """Variables of a Table Schema: name, title (long name), rdfType (standard name), unit (common extension)."""
    variables = []
    for field in (schema or {}).get("fields") or ():
        if not isinstance(field, dict) or not isinstance(field.get("name"), str):
            continue
        title = field.get("title") if isinstance(field.get("title"), str) else None
        rdf = field.get("rdfType") if isinstance(field.get("rdfType"), str) else None
        unit = next((field[k] for k in ("unit", "units") if isinstance(field.get(k), str)), None)
        variables.append(DataVariable(prefix + field["name"], title, rdf, unit))
    return variables


def datapackage_report(pkg: dict, load=None) -> DataContentReport | None:
    """Report of a Data Package descriptor; `load(path)` returns a JSON object for a schema given by path (in a ZIP)."""
    resources = pkg.get("resources")
    if not isinstance(resources, list):
        return None
    variables, warnings = [], []
    named = sum(1 for r in resources if isinstance(r, dict) and isinstance(r.get("schema"), (dict, str))) > 1
    for res in resources:
        if not isinstance(res, dict):
            continue
        schema = res.get("schema")
        if isinstance(schema, str):
            loaded = load(schema) if load else None
            if loaded is None:
                warnings.append(f"schema {schema} of resource {res.get('name')} not read (outside the package)")
            schema = loaded
        if isinstance(schema, dict):
            prefix = f"{res.get('name')}." if named and isinstance(res.get("name"), str) else ""
            variables.extend(schema_variables(schema, prefix))
    meta, raw = datapackage_metadata(pkg)
    return _report(variables, True, meta, raw, warnings)


def _json_object(data: bytes):
    try:
        obj = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    return obj if isinstance(obj, dict) else None


@extractor(
    "datapackage",
    mimes=(
        "application/vnd.datapackage+json",
        "application/x-vnd.datapackage+json",
        "application/x-vnd.datapackage+gz",
        "application/gzip",
    ),
    puids=("x-fmt/266",),
)
def datapackage_json(sample):
    """datapackage.json, also gzip-compressed (identified as gzip): schema fields of the resources, metadata."""
    data = sample.head
    if data[:2] == b"\x1f\x8b":
        out = bytearray()
        for chunk in gzip_chunks(data):
            out += chunk
            if len(out) > MAX_JSON_BYTES:
                break
        data = bytes(out)
        start = data[:65536].lstrip(b"\xef\xbb\xbf \t\r\n")
        if not start.startswith(b"{") or b'"resources"' not in start:
            return None
    if not sample.is_complete:
        return _report([], False, {}, {}, ["datapackage.json is larger than the bytes available"])
    pkg = _json_object(data[: MAX_JSON_BYTES + 1])
    return datapackage_report(pkg) if pkg else None


@extractor("datapackage-zip", mimes=(*ZIP_MIMES, "application/x-vnd.datapackage+zip"), puids=ZIP_PUIDS)
def datapackage_zip(sample):
    """ZIP with datapackage.json in its root (or in a single top directory)."""
    zf = _zip_or_none(sample)
    if zf is None:
        return None
    names = zf.namelist()[:MAX_MEMBERS]
    member = _root_member(names, "datapackage.json")
    if member is None:
        return None
    try:
        pkg = _json_object(read_member(zf, member, MAX_JSON_BYTES))
    except _ZIP_ERRORS:
        return _report([], False, {}, {}, ["datapackage.json could not be read (outside the bytes available)"])
    if not pkg or "resources" not in pkg:
        return None
    base = posixpath.dirname(member)

    def load(path):
        if "://" in path:
            return None
        name = posixpath.normpath(posixpath.join(base, path))
        try:
            return _json_object(read_member(zf, name, MAX_JSON_BYTES))
        except _ZIP_ERRORS:
            return None

    return datapackage_report(pkg, load)


# --- EML (Ecological Metadata Language) ------------------------------------------------------------------------
def _child(elem, *path):
    for name in path:
        elem = next((c for c in elem if local(c.tag) == name), None) if elem is not None else None
    return elem


def _children(elem, name):
    return [c for c in elem if local(c.tag) == name] if elem is not None else []


def _txt(elem) -> str | None:
    """Whitespace-normalised text of an element; paragraphs (EML para) joined by a blank."""
    if elem is None:
        return None
    paras = _children(elem, "para")
    value = " ".join(" ".join(text_of(p).split()) for p in paras) if paras else " ".join(text_of(elem).split())
    return value or None


def _eml_party(p) -> str | None:
    name = _child(p, "individualName")
    if name is not None:
        given = " ".join(t for t in (_txt(g) for g in _children(name, "givenName")) if t)
        sur = _txt(_child(name, "surName"))
        person = ", ".join(x for x in (sur, given) if x)
        if person:
            return person
    return _txt(_child(p, "organizationName")) or _txt(_child(p, "positionName"))


def eml_metadata(root) -> tuple:
    """(metadata, raw) of an eml:eml element (EML 2.x, as written by GBIF IPT)."""
    ds = _child(root, "dataset")
    if ds is None:
        return {}, {}
    meta = {
        "title": _txt(_child(ds, "title")),
        "creator": [_eml_party(p) for p in _children(ds, "creator")],
        "contributor": [_eml_party(p) for p in _children(ds, "associatedParty")]
        + [_eml_party(p) for p in _children(ds, "metadataProvider")],
        "publisher": _eml_party(_child(ds, "publisher")) if _child(ds, "publisher") is not None else None,
        "publication_date": parse_date(_txt(_child(ds, "pubDate")) or "") or _txt(_child(ds, "pubDate")),
        "summary": _txt(_child(ds, "abstract")),
        "keywords": [_txt(k) for ks in _children(ds, "keywordSet") for k in _children(ks, "keyword")],
        "license": _txt(_child(ds, "intellectualRights")),
        "object_identifier": _txt(_child(ds, "alternateIdentifier")) or attr(root, "packageId"),
        "contact": _eml_party(_child(ds, "contact")) if _child(ds, "contact") is not None else None,
        "project": _txt(_child(ds, "project", "title")),
    }
    raw = {k: v for k, v in (("packageId", attr(root, "packageId")), ("language", _txt(_child(ds, "language")))) if v}
    cov = _child(ds, "coverage")
    geo = _child(cov, "geographicCoverage")
    if geo is not None:
        box = _child(geo, "boundingCoordinates")
        if box is not None:
            w, e, n, s = (_txt(_child(box, f"{d}BoundingCoordinate")) for d in ("west", "east", "north", "south"))
            if all(v is not None for v in (w, e, n, s)):
                meta["coverage_spatial"] = [f"{w} {s} {e} {n}"]
        description = _txt(_child(geo, "geographicDescription"))
        if description:
            meta.setdefault("coverage_spatial", []).append(description)
    temporal = _child(cov, "temporalCoverage")
    if temporal is not None:
        begin = _txt(_child(temporal, "rangeOfDates", "beginDate", "calendarDate"))
        end = _txt(_child(temporal, "rangeOfDates", "endDate", "calendarDate"))
        single = _txt(_child(temporal, "singleDateTime", "calendarDate"))
        if begin or end:
            meta["coverage_temporal"] = f"{parse_date(begin or '') or begin or ''}/{parse_date(end or '') or end or ''}"
        elif single:
            meta["coverage_temporal"] = parse_date(single) or single
    for key in ("title", "abstract", "intellectualRights", "pubDate"):
        value = _txt(_child(ds, key))
        if value:
            raw[key] = value
    return meta, raw


def _xml_root(data: bytes, limit: int):
    """Root element of a complete XML document (None if it is not well-formed)."""
    root = None
    try:
        for event, elem in iter_xml([data], limit):
            if event == "start" and root is None:
                root = elem
    except _Truncated:
        return None
    return root


# --- Darwin Core Archive ---------------------------------------------------------------------------------------
DWC_TEXT_NS = "http://rs.tdwg.org/dwc/text/"
MAX_XML_MEMBER = 32 * 1024 * 1024


def dwca_variables(archive) -> list:
    """Fields of the core and extension files: name = local name of the term, standard_name = term URI."""
    variables = []
    tables = [e for e in archive if local(e.tag) in ("core", "extension")]
    for table in tables:
        row_type = attr(table, "rowType") or ""
        prefix = "" if local(table.tag) == "core" else posixpath.basename(row_type.rstrip("/")) + "."
        for field in table:
            name = local(field.tag)
            if name in ("id", "coreid"):
                if local(table.tag) == "core":
                    variables.append(DataVariable("id"))
                continue
            if name != "field":
                continue
            term = attr(field, "term") or ""
            local_name = term.rstrip("/").rsplit("/", 1)[-1].rsplit("#", 1)[-1]
            if local_name:
                variables.append(DataVariable(prefix + local_name, None, term or None))
    return variables


@extractor("darwin-core-archive", mimes=("application/x-darwin-core-archive",))
def darwin_core_archive(sample):
    """Darwin Core Archive: terms of meta.xml as variables, EML (metadata= attribute) as metadata."""
    zf = _zip_or_none(sample)
    if zf is None:
        return None
    names = zf.namelist()[:MAX_MEMBERS]
    member = _root_member(names, "meta.xml")
    if member is None:
        return None
    try:
        archive = _xml_root(read_member(zf, member, MAX_XML_MEMBER), MAX_XML_MEMBER)
    except _ZIP_ERRORS:
        return _report([], False, {}, {}, ["meta.xml could not be read (outside the bytes available)"])
    if archive is None or local(archive.tag) != "archive":
        return None
    variables, warnings, meta, raw = dwca_variables(archive), [], {}, {}
    eml_name = attr(archive, "metadata") or ("eml.xml" if "eml.xml" in names else None)
    if eml_name:
        path = posixpath.normpath(posixpath.join(posixpath.dirname(member), eml_name))
        try:
            root = _xml_root(read_member(zf, path, MAX_XML_MEMBER), MAX_XML_MEMBER)
        except _ZIP_ERRORS:
            root = None
            warnings.append(f"{eml_name} could not be read (missing or outside the bytes available)")
        if root is not None and local(root.tag) == "eml":
            meta, raw = eml_metadata(root)
    return _report(variables, True, meta, raw, warnings)


# --- DDI Codebook (Dataverse TAB-DDI) --------------------------------------------------------------------------
def ddi_metadata(code_book) -> tuple:
    """(metadata, raw) of the citation and study information of a DDI Codebook 2.x."""
    cit = _child(code_book, "stdyDscr", "citation")
    info = _child(code_book, "stdyDscr", "stdyInfo")
    ids = _children(_child(cit, "titlStmt"), "IDNo")
    ident = next((i for i in ids if (attr(i, "agency") or "").upper() == "DOI"), ids[0] if ids else None)
    meta = {
        "title": _txt(_child(cit, "titlStmt", "titl")),
        "creator": [_txt(a) for a in _children(_child(cit, "rspStmt"), "AuthEnty")],
        "contributor": [_txt(a) for a in _children(_child(cit, "rspStmt"), "othId")],
        "publisher": _txt(_child(cit, "distStmt", "distrbtr")) or _txt(_child(cit, "prodStmt", "producer")),
        "publication_date": None,
        "summary": _txt(_child(info, "abstract")),
        "keywords": [_txt(k) for k in _children(_child(info, "subject"), "keyword")]
        + [_txt(k) for k in _children(_child(info, "subject"), "topcClas")],
        "license": _txt(_child(code_book, "stdyDscr", "dataAccs", "useStmt", "restrctn"))
        or _txt(_child(code_book, "stdyDscr", "dataAccs", "useStmt", "conditions")),
        "object_identifier": _txt(ident),
        "contact": _txt(_child(cit, "distStmt", "contact")),
    }
    date = _child(cit, "distStmt", "distDate")
    if date is not None:
        meta["publication_date"] = parse_date(attr(date, "date") or _txt(date) or "")
    prod_date = _child(cit, "prodStmt", "prodDate")
    if prod_date is not None:
        meta["created_date"] = parse_date(attr(prod_date, "date") or _txt(prod_date) or "")
    sum_dscr = _child(info, "sumDscr")
    if sum_dscr is not None:
        meta["coverage_spatial"] = [_txt(n) for n in _children(sum_dscr, "nation") + _children(sum_dscr, "geogCover")]
        times = {attr(t, "event"): attr(t, "date") or _txt(t) for t in _children(sum_dscr, "timePrd")}
        if times.get("start") or times.get("end"):
            meta["coverage_temporal"] = f"{times.get('start') or ''}/{times.get('end') or ''}"
    raw = {k: v for k, v in (("titl", meta["title"]), ("IDNo", meta["object_identifier"])) if v}
    return meta, raw


def ddi_variables(code_book) -> list:
    """var elements of dataDscr: name, labl (long name)."""
    variables = []
    for var in _children(_child(code_book, "dataDscr"), "var"):
        name = attr(var, "name")
        if name:
            variables.append(DataVariable(name, _txt(_child(var, "labl"))))
    return variables


@extractor("tab-ddi-zip", mimes=(*ZIP_MIMES, "application/x-dvn-tabddi-zip"), puids=ZIP_PUIDS)
def tab_ddi_zip(sample):
    """ZIP with a DDI Codebook XML (and the tab files it describes), as exported by Dataverse."""
    zf = _zip_or_none(sample)
    if zf is None:
        return None
    names = zf.namelist()[:MAX_MEMBERS]
    candidates = [n for n in names if n.lower().endswith(".xml") and n.count("/") <= 1]
    for name in candidates:
        try:
            head = next(zip_member_chunks(zf, name), b"")[:2048]
        except _ZIP_ERRORS:
            continue
        if b"codeBook" not in head:
            continue
        try:
            root = _xml_root(read_member(zf, name, MAX_XML_MEMBER), MAX_XML_MEMBER)
        except _ZIP_ERRORS:
            return _report([], False, {}, {}, [f"{name} could not be read (outside the bytes available)"])
        if root is None or local(root.tag) != "codeBook":
            continue
        meta, raw = ddi_metadata(root)
        return _report(ddi_variables(root), True, meta, raw)
    return None
