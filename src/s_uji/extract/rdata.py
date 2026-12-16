"""Stage 7: R data files (RData / rda from save(), RDS from saveRDS()), standard library only.

The R serialization format (XDR or native binary; gzip, bzip2 or xz compressed) is read as a stream: vector data are
skipped, names and attributes are kept. Variables: the columns of data frames (with haven's "label" attribute or
foreign's "variable.labels" as long name and a "units" attribute as unit), the names of named lists, the column names
of matrices, otherwise the names of the stored objects. Nothing is evaluated: closures, environments and byte code are
only skipped. R puts the attributes (names, class) after the data, so a cut file usually gives only what lies before
the first large vector.
"""

from __future__ import annotations

import bz2
import lzma
import struct
import zlib

from .base import DataContentReport, DataVariable, extractor

MAX_DECOMPRESSED = 256 * 1024 * 1024  # bytes of the serialization read at most
MAX_KEPT = 10_000  # strings and elements kept per vector (the rest is skipped)
MAX_DEPTH = 200
CHUNK = 1 << 20

NILVALUE, REF, GLOBALENV, UNBOUND, MISSINGARG, BASENAMESPACE = 254, 255, 253, 252, 251, 250
NAMESPACE, PACKAGE, PERSIST, EMPTYENV, BASEENV, ATTRLANG, ATTRLIST, ALTREP = 249, 248, 247, 242, 241, 240, 239, 238
SYM, LIST, CLO, ENV, PROM, LANG, SPECIAL, BUILTIN, CHAR = 1, 2, 3, 4, 5, 6, 7, 8, 9
LGL, INT, REAL, CPLX, STR, DOT, VEC, EXPR = 10, 13, 14, 15, 16, 17, 19, 20
BCODE, EXTPTR, WEAKREF, RAW, S4 = 21, 22, 23, 24, 25
_ITEM_SIZE = {LGL: 4, INT: 4, REAL: 8, CPLX: 16, RAW: 1}
_TYPE_NAMES = {LGL: "logical", INT: "integer", REAL: "double", CPLX: "complex", STR: "character", VEC: "list"}
_TYPE_NAMES.update({RAW: "raw", EXPR: "expression", CLO: "function", ENV: "environment", S4: "S4", LIST: "pairlist"})


class Ended(Exception):
    """The serialization ends early: cut file, size limit, or a broken stream."""


class Unsupported(Exception):
    """A part of the serialization this reader does not handle (byte code, ASCII format)."""


class Stream:
    """Bytes of a (decompressed) stream with read and skip; at most MAX_DECOMPRESSED bytes."""

    def __init__(self, chunks):
        self.chunks, self.buf, self.pos, self.total = chunks, b"", 0, 0

    def _fill(self, n: int) -> None:
        while len(self.buf) - self.pos < n:
            chunk = next(self.chunks, None)
            if chunk is None:
                raise Ended("end of data")
            self.total += len(chunk)
            if self.total > MAX_DECOMPRESSED:
                raise Ended("size limit")
            self.buf = self.buf[self.pos :] + chunk
            self.pos = 0

    def read(self, n: int) -> bytes:
        self._fill(n)
        out = self.buf[self.pos : self.pos + n]
        self.pos += n
        return out

    def skip(self, n: int) -> None:
        while n > 0:
            avail = len(self.buf) - self.pos
            if avail >= n:
                self.pos += n
                return
            n -= avail
            self.buf, self.pos = b"", 0
            self._fill(min(n, CHUNK))


def chunks_of(data: bytes):
    """Decompressed chunks of the bytes (gzip, bzip2, xz or uncompressed)."""
    if data[:2] == b"\x1f\x8b":
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    elif data[:3] == b"BZh":
        d = bz2.BZ2Decompressor()
    elif data[:6] == b"\xfd7zXZ\x00":
        d = lzma.LZMADecompressor()
    else:
        for i in range(0, len(data), CHUNK):
            yield data[i : i + CHUNK]
        return
    try:
        for i in range(0, len(data), CHUNK):
            out = d.decompress(data[i : i + CHUNK])
            if out:
                yield out
            if getattr(d, "eof", False):
                return
    except (zlib.error, OSError, EOFError, lzma.LZMAError, ValueError):
        return


class RObj:
    """What is kept of an R object: type, attributes, and for character vectors, lists and symbols their content."""

    __slots__ = ("attrs", "length", "type", "value")

    def __init__(self, typ, value=None, attrs=None, length=0):
        self.type, self.value, self.attrs, self.length = typ, value, attrs or {}, length

    def cls(self) -> list:
        c = self.attrs.get("class")
        return [x for x in c.value if x] if isinstance(c, RObj) and c.type == STR else []

    def strings(self, name: str) -> list:
        a = self.attrs.get(name)
        return list(a.value) if isinstance(a, RObj) and a.type == STR else []


class Reader:
    def __init__(self, stream: Stream, order: str):
        self.s, self.order, self.refs, self.encoding = stream, order, [], "utf-8"

    def int(self) -> int:
        return struct.unpack(self.order + "i", self.s.read(4))[0]

    def length(self) -> int:
        n = self.int()
        if n == -1:
            upper, lower = self.int(), self.int()
            n = (upper << 32) + (lower & 0xFFFFFFFF)
        if n < 0:
            raise Ended("negative length")
        return n

    def header(self) -> dict:
        version, writer, _reader = self.int(), self.int(), self.int()
        info = {"format_version": str(version), "R_version": f"{writer >> 16}.{(writer >> 8) & 0xFF}.{writer & 0xFF}"}
        if version == 3:
            self.encoding = self.s.read(self.int()).decode("ascii", "replace") or "utf-8"
            info["native_encoding"] = self.encoding
        return info

    def _string_vec(self) -> list:
        if self.int() != 0:
            raise Ended("bad string vector")
        return [self.item(1) for _ in range(self.int())]

    def _decode(self, raw: bytes, levels: int) -> str:
        if levels & (1 << 3) or levels & (1 << 6):
            return raw.decode("utf-8", "replace")
        if levels & (1 << 2):
            return raw.decode("latin-1")
        try:  # not flagged: native encoding of the writer (UTF-8 nearly always, latin-1 on old Windows)
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            pass
        try:
            enc = self.encoding.lower().replace("utf8", "utf-8")
            return raw.decode("cp1252" if enc in ("utf-8", "latin1") else enc, "replace")
        except LookupError:
            return raw.decode("cp1252", "replace")

    def attributes(self, depth: int) -> dict:
        pl = self.item(depth + 1)
        return dict(pl.value) if isinstance(pl, RObj) and pl.type == LIST else {}

    def item(self, depth: int = 0):
        return self._item(self.int(), depth)

    def _item(self, flags: int, depth: int):
        if depth > MAX_DEPTH:
            raise Unsupported("nesting too deep")
        typ, levels = flags & 0xFF, flags >> 12
        has_attr = bool(flags & (1 << 9))
        if typ in (NILVALUE, GLOBALENV, UNBOUND, MISSINGARG, BASENAMESPACE, EMPTYENV, BASEENV):
            return None
        if typ == REF:
            index = flags >> 8 or self.int()
            return self.refs[index - 1] if 0 < index <= len(self.refs) else None
        if typ in (PERSIST, NAMESPACE, PACKAGE):
            obj = RObj(typ, self._string_vec())
            self.refs.append(obj)
            return obj
        if typ == SYM:
            obj = RObj(SYM, self.item(depth + 1))
            self.refs.append(obj)
            return obj
        if typ == CHAR:
            n = self.int()
            return None if n == -1 else self._decode(self.s.read(n), levels)
        if typ in (LIST, LANG, CLO, PROM, DOT, ATTRLANG, ATTRLIST):
            return self._pairlist(flags, depth)
        if typ == ENV:
            self.int()  # locked
            env = RObj(ENV)
            self.refs.append(env)
            self.item(depth + 1)  # enclosure
            frame = self.item(depth + 1)
            self.item(depth + 1)  # hash table
            env.attrs = self.attributes(depth)  # always present for environments
            if isinstance(frame, RObj) and frame.type == LIST:
                env.value = frame.value
            return env
        if typ in (SPECIAL, BUILTIN):
            self.s.skip(self.int())
            return RObj(typ)
        if typ in _ITEM_SIZE:
            n = self.length()
            self.s.skip(n * _ITEM_SIZE[typ])
            return RObj(typ, None, self.attributes(depth) if has_attr else None, n)
        if typ == STR:
            n = self.length()
            values = []
            for i in range(n):
                v = self.item(depth + 1)
                if i < MAX_KEPT:
                    values.append(v)
            return RObj(STR, values, self.attributes(depth) if has_attr else None, n)
        if typ in (VEC, EXPR):
            n = self.length()
            values = []
            for i in range(n):
                v = self.item(depth + 1)
                if i < MAX_KEPT:
                    values.append(v)
            return RObj(typ, values, self.attributes(depth) if has_attr else None, n)
        if typ == S4:
            return RObj(S4, None, self.attributes(depth) if has_attr else None)
        if typ == EXTPTR:
            obj = RObj(EXTPTR)
            self.refs.append(obj)
            self.item(depth + 1)
            self.item(depth + 1)
            obj.attrs = self.attributes(depth) if has_attr else {}
            return obj
        if typ == WEAKREF:
            obj = RObj(WEAKREF)
            self.refs.append(obj)
            obj.attrs = self.attributes(depth) if has_attr else {}
            return obj
        if typ == ALTREP:
            info = self.item(depth + 1)
            state = self.item(depth + 1)
            attrs = self.item(depth + 1)
            attrs = dict(attrs.value) if isinstance(attrs, RObj) and attrs.type == LIST else {}
            return _altrep(info, state, attrs)
        if typ == BCODE:
            raise Unsupported("byte code")
        raise Unsupported(f"SEXP type {typ}")

    def _pairlist(self, flags: int, depth: int):
        """Pairlist (and language objects, closures, promises): [(tag name, value)], read iteratively."""
        out, first_type = [], flags & 0xFF
        while True:
            has_attr, has_tag = bool(flags & (1 << 9)), bool(flags & (1 << 10))
            if has_attr:
                self.item(depth + 1)
            tag = self.item(depth + 1) if has_tag else None
            name = tag.value if isinstance(tag, RObj) and tag.type == SYM else None
            value = self.item(depth + 1)
            if len(out) < MAX_KEPT:
                out.append((name, value))
            flags = self.int()
            typ = flags & 0xFF
            if typ in (LIST, ATTRLIST) and first_type in (LIST, ATTRLIST):
                continue  # next cell of the pairlist
            if typ != NILVALUE:  # the cdr of a language object, closure or dotted pair: read and drop
                self._item(flags, depth + 1)
            break
        return RObj(LIST if first_type in (LIST, ATTRLIST) else first_type, out)


_ALTREP_TYPES = {"compact_intseq": INT, "compact_realseq": REAL, "deferred_string": STR}


def _altrep(info, state, attrs: dict):
    """ALTREP object (compact sequences, deferred strings, wrappers): its vector type, wrapped content, attributes."""
    name = None
    if isinstance(info, RObj) and info.type == LIST and info.value:
        sym = info.value[0][1]
        name = sym.value if isinstance(sym, RObj) and sym.type == SYM else None
    if name and name.startswith("wrap_") and isinstance(state, RObj) and state.type == LIST and state.value:
        inner = state.value[0][1]
        if isinstance(inner, RObj):
            return RObj(inner.type, inner.value, {**inner.attrs, **attrs}, inner.length)
    return RObj(_ALTREP_TYPES.get(name or "", INT), None, attrs)


# --- interpretation -------------------------------------------------------------------------------------------
def _labels(df: RObj) -> dict:
    names = df.strings("names")
    labels = {}
    var_labels = df.attrs.get("variable.labels")
    if isinstance(var_labels, RObj) and var_labels.type == STR:
        for n, lab in zip(var_labels.strings("names"), var_labels.value):
            if n and lab:
                labels[n] = lab
    for n, col in zip(names, df.value or []):
        if isinstance(col, RObj):
            lab = col.strings("label")
            if lab and lab[0]:
                labels.setdefault(n, lab[0])
    return labels


def _units(df: RObj) -> dict:
    out = {}
    for n, col in zip(df.strings("names"), df.value or []):
        if isinstance(col, RObj):
            u = col.strings("units")
            if u and u[0]:
                out[n] = u[0]
    return out


def describe(name, obj) -> tuple:
    """(variables, raw entries) of one stored object."""
    if not isinstance(obj, RObj):
        return [DataVariable(name)] if name else [], {}
    cls = obj.cls()
    raw = {f"{name or 'object'} class": ", ".join(cls) or _TYPE_NAMES.get(obj.type, str(obj.type))}
    if obj.type == VEC and "data.frame" in cls:
        labels, units = _labels(obj), _units(obj)
        raw[f"{name or 'object'} columns"] = str(obj.length)
        dataset_label = obj.strings("label")
        if dataset_label:
            raw[f"{name or 'object'} label"] = dataset_label[0]
        return [DataVariable(n, labels.get(n), None, units.get(n)) for n in obj.strings("names") if n], raw
    if obj.type in (VEC, EXPR) and obj.strings("names"):
        return [DataVariable(n) for n in obj.strings("names") if n], raw
    dimnames = obj.attrs.get("dimnames")
    if isinstance(dimnames, RObj) and dimnames.type == VEC and len(dimnames.value or []) >= 2:
        cols = dimnames.value[1]
        if isinstance(cols, RObj) and cols.type == STR:
            return [DataVariable(c) for c in cols.value if c], raw
    return ([DataVariable(name)] if name else []), raw


_FORMATS = {b"X\n": ">", b"B\n": "<", b"A\n": None}


def read_r(data: bytes) -> tuple:
    """(kind, header, [(name, object)], complete, warning) of RData or RDS bytes (compressed or not)."""
    stream = Stream(chunks_of(data))
    try:
        start = stream.read(5)
        fmt = stream.read(2) if start[:4] in _R_MAGIC_4 and start[4:5] == b"\n" else None
    except Ended:
        return None
    if fmt is not None:
        kind = "RData"
    elif start[:2] in _FORMATS:
        kind, fmt = "RDS", start[:2]
        stream.pos -= 3
    else:
        return None
    order = _FORMATS.get(fmt)
    if order is None:
        return kind, {}, [], False, "ASCII serialization is not read"
    reader = Reader(stream, order)
    objects, complete, warning, header = [], False, None, {}
    try:
        header = reader.header()
        top = reader.item()
        if kind == "RData":
            objects = list(top.value) if isinstance(top, RObj) and top.type == LIST else []
        else:
            objects = [(None, top)]
        complete = True
    except (Ended, struct.error) as e:
        warning = f"R data end early ({e}): cut or too large"
    except Unsupported as e:
        warning = f"R data: {e} not read"
    return kind, header, objects, complete, warning


_R_MAGIC_4 = (b"RDX2", b"RDX3", b"RDB2", b"RDB3", b"RDA2", b"RDA3")
_R_MAGIC = (b"RDX2\n", b"RDX3\n", b"RDB2\n", b"RDB3\n", b"RDA2\n", b"RDA3\n")


def _looks_like_r(data: bytes) -> bool:
    start = next(chunks_of(data[:65536]), b"")[:16]
    if start[:5] in _R_MAGIC:
        return True
    if start[:4] in (b"A\n2\n", b"A\n3\n"):
        return True
    return start[:2] in (b"X\n", b"B\n") and len(start) >= 6 and start[2:6] in (b"\x00\x00\x00\x02", b"\x00\x00\x00\x03",
                                                                                 b"\x02\x00\x00\x00", b"\x03\x00\x00\x00")  # fmt: skip


@extractor(
    "r-data",
    mimes=(
        "application/x-rlang-transport",
        "application/x-rlang-rds",
        "application/x-r-data",
        "application/gzip",
        "application/x-gzip",
        "application/x-bzip2",
        "application/x-xz",
    ),
    puids=("fmt/1198", "fmt/1197", "x-fmt/266", "x-fmt/268", "fmt/1098"),
)
def r_data(sample):
    """RData (save) and RDS (saveRDS): data frame columns with labels, list names, object names and classes."""
    if not _looks_like_r(sample.head):
        return None
    parsed = read_r(sample.head)
    if parsed is None:
        return None
    kind, header, objects, complete, warning = parsed
    variables, raw = [], {"kind": kind, **header}
    for name, obj in objects:
        v, r = describe(name, obj)
        variables += v
        raw.update(r)
    meta = {}
    labels = [v for k, v in raw.items() if k.endswith(" label")]
    if len(labels) == 1:
        meta["title"] = labels[0]
    warnings = [warning] if warning else []
    return DataContentReport(
        variables=variables,
        complete=complete and sample.is_complete,
        metadata=meta,
        metadata_raw=raw,
        warnings=warnings,
    )
