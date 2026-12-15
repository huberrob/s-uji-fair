"""Stage 5 (standard library part): SQLite databases and GeoPackages.

Variables are the columns of the tables (not of views, indexes or the internal sqlite_/gpkg_/rtree_ tables), named
"table.column" when there is more than one table. A complete file is opened read-only in memory with the sqlite3
module; only the schema and the GeoPackage tables gpkg_contents are read, no triggers or views are run (query_only,
trusted_schema off). Of a cut file (head and tail only) the CREATE TABLE statements found in the head are used.
"""

from __future__ import annotations

import contextlib
import os
import re
import sqlite3
import tempfile

from .base import DataContentReport, DataVariable, extractor, parse_date

MAX_DB_BYTES = 256 * 1024 * 1024
MAX_TABLES = 500
_INTERNAL = re.compile(r"^(sqlite_|gpkg_|rtree_|gpkgext_)", re.IGNORECASE)
_NOT_PLAIN = re.compile(r"^CREATE\s+VIRTUAL|\bSELECT\b|;", re.IGNORECASE)
_CREATE_TABLE = re.compile(rb"CREATE\s+(?:VIRTUAL\s+)?TABLE\s", re.IGNORECASE)


@contextlib.contextmanager
def open_sqlite(data: bytes):
    """Read-only connection to a database given as bytes."""
    conn = sqlite3.connect(":memory:")
    path = None
    try:
        if hasattr(conn, "deserialize"):  # Python 3.11+
            conn.deserialize(data)
        else:
            conn.close()
            fd, path = tempfile.mkstemp(suffix=".sqlite")
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        conn.execute("PRAGMA query_only = 1")
        conn.execute("PRAGMA trusted_schema = 0")
        limit_work(conn)
        yield conn
    finally:
        conn.close()
        if path:
            with contextlib.suppress(OSError):
                os.remove(path)


MAX_VM_STEPS = 50_000_000  # SQLite virtual machine instructions per connection, then the query is interrupted


def limit_work(conn) -> None:
    steps = [0]

    def handler():
        steps[0] += 10_000
        return steps[0] > MAX_VM_STEPS

    conn.set_progress_handler(handler, 10_000)


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def table_columns(conn) -> list:
    """[(table, [column names])] of the user tables, in schema order."""
    tables = [
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY rowid")
        if row[0] and not _INTERNAL.match(row[0])
    ][:MAX_TABLES]
    out = []
    for table in tables:
        try:
            columns = [row[1] for row in conn.execute(f"PRAGMA table_info({_quote(table)})")]
        except sqlite3.Error:
            continue  # virtual table of a module that is not available
        out.append((table, columns))
    return out


def variables_of(tables) -> list:
    prefix = len(tables) > 1
    return [DataVariable(f"{table}.{col}" if prefix else col) for table, columns in tables for col in columns]


def geopackage_metadata(conn) -> tuple:
    """(metadata, raw) of gpkg_contents: identifier and description of the layers, last change, bounding box."""
    try:
        rows = conn.execute(
            "SELECT c.table_name, c.identifier, c.description, c.last_change, c.min_x, c.min_y, c.max_x, c.max_y, "
            "c.srs_id, s.organization, s.organization_coordsys_id FROM gpkg_contents c "
            "LEFT JOIN gpkg_spatial_ref_sys s ON s.srs_id = c.srs_id ORDER BY c.rowid"
        ).fetchall()
    except sqlite3.Error:
        return {}, {}
    meta, raw = {"coverage_spatial": []}, {}
    changes = []
    for table, ident, description, last_change, *box, srs_id, org, org_id in rows[:MAX_TABLES]:
        raw[f"{table} identifier"] = ident
        raw[f"{table} description"] = description
        raw[f"{table} last_change"] = last_change
        if all(isinstance(v, (int, float)) for v in box):
            crs = f"{org}:{org_id}" if org and org_id is not None else f"srs_id {srs_id}"
            raw[f"{table} bbox"] = " ".join(f"{v:g}" for v in box) + f" ({crs})"
            if (str(org).upper(), org_id) == ("EPSG", 4326):
                meta["coverage_spatial"].append(" ".join(f"{v:g}" for v in box))
        if last_change:
            changes.append(parse_date(str(last_change)) or str(last_change))
    raw = {k: str(v) for k, v in raw.items() if v not in (None, "")}
    if len(rows) == 1:
        meta["title"] = rows[0][1]
        meta["summary"] = rows[0][2]
    if changes:
        meta["modified_date"] = max(changes)
    return meta, raw


def create_statements(data: bytes) -> list:
    """CREATE TABLE statements in raw database pages: text up to the closing parenthesis of the column list. SQLite
    fills a page from its end, so the statements of a page are returned in reverse order (= order of creation)."""
    page_size = int.from_bytes(data[16:18], "big")
    page_size = 65536 if page_size == 1 else page_size or 4096
    out = []
    for m in _CREATE_TABLE.finditer(data):
        depth, end = 0, None
        for i in range(m.start(), min(len(data), m.start() + 65536)):
            c = data[i]
            if c == 0x28:  # (
                depth += 1
            elif c == 0x29:  # )
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
            elif c == 0:
                break
        if end:
            try:
                out.append((m.start() // page_size, -m.start(), data[m.start() : end].decode("utf-8")))
            except UnicodeDecodeError:
                continue
    return [sql for _page, _pos, sql in sorted(out)]


def tables_from_statements(statements) -> list:
    """Columns of CREATE TABLE statements, by creating the (empty) tables in a new in-memory database."""
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("PRAGMA trusted_schema = 0")
        limit_work(conn)
        for sql in statements:
            # column lists only: no virtual tables (modules), no CREATE TABLE ... AS SELECT, one statement
            if _NOT_PLAIN.search(sql):
                continue
            try:
                conn.execute(sql)
            except (sqlite3.Error, sqlite3.Warning):
                continue
        return table_columns(conn)
    finally:
        conn.close()


def _report(variables, complete, meta=None, raw=None, warnings=()):
    return DataContentReport(
        variables=list(variables),
        complete=complete,
        metadata=dict(meta or {}),
        metadata_raw=dict(raw or {}),
        warnings=list(warnings),
    )


@extractor(
    "sqlite",
    mimes=(
        "application/geopackage+sqlite3",
        "application/x-geopackage",
        "application/vnd.sqlite3",
        "application/x-sqlite3",
    ),
    puids=("fmt/729", "fmt/1700"),
)
def sqlite_database(sample):
    """SQLite 3 database, GeoPackage: table columns; GeoPackage layer metadata."""
    if not sample.head.startswith(b"SQLite format 3\x00"):
        return None
    if not sample.is_complete:
        tables = tables_from_statements(create_statements(sample.head))
        return _report(
            variables_of(tables), False, warnings=["database not complete: tables from the schema found in the head"]
        )
    if sample.size > MAX_DB_BYTES:
        return _report([], False, warnings=[f"database larger than {MAX_DB_BYTES} bytes not opened"])
    try:
        with open_sqlite(sample.head) as conn:
            tables = table_columns(conn)
            meta, raw = geopackage_metadata(conn)
    except sqlite3.Error as e:
        return _report([], False, warnings=[f"database could not be read: {e}"])
    return _report(variables_of(tables), True, meta, raw)
