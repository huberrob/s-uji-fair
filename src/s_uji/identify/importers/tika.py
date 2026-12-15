"""Tika-style MIME XML (tika, custom, chemical, qgis, biosig ...) -> signatures and formats; TikaDecoder ports Tika's MagicDetector."""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET

try:
    import re._parser as _sp          # Python >= 3.11
except ImportError:                   # pragma: no cover
    import sre_parse as _sp
try:
    import regex as _regex            # optional: variable-width lookbehind (e.g. application/x-dbf)
except ImportError:                   # pragma: no cover
    _regex = None
from .base import SignatureImporter
from ...util import Unsupported, Util


class TikaDecoder:
    """Decoding of Tika magic values (ports of MagicDetector.decodeString/decodeValue) and regex helpers."""

    FLAGS_CARET = re.compile(rb"\A((?:\(\?[a-zA-Z]+\))*)\^")
    UESC = re.compile(rb"\\(u[0-9a-fA-F]{4}|.)", re.S)

    @staticmethod
    def decode_string(value: str, kind: str) -> bytes:
        """Port of MagicDetector.decodeString (Tika)."""
        if value.startswith("0x"):
            h = value[2:]
            return bytes.fromhex(h[: len(h) // 2 * 2])
        chars, i, n = [], 0, len(value)
        while i < n:
            c = value[i]
            if c == "\\" and i + 1 < n:
                nx = value[i + 1]
                if nx == "\\":
                    chars.append(92)
                    i += 2
                elif nx == "x":
                    chars.append(int(value[i + 2:i + 4], 16))
                    i += 4
                elif nx == "r":
                    chars.append(13)
                    i += 2
                elif nx == "n":
                    chars.append(10)
                    i += 2
                elif nx == "t":
                    chars.append(9)
                    i += 2
                elif not nx.isdigit():
                    chars.append(ord(nx))
                    i += 2
                else:
                    j = i + 1
                    while j < i + 4 and j < n and value[j].isdigit():
                        j += 1
                    chars.append(int(value[i + 1:j], 8) & 0xFF)          # octal
                    i = j
            else:
                chars.append(ord(c))
                i += 1
        if kind == "unicodeLE":
            return b"".join((c & 0xFFFF).to_bytes(2, "little") for c in chars)
        if kind == "unicodeBE":
            return b"".join((c & 0xFFFF).to_bytes(2, "big") for c in chars)
        return bytes(c & 0xFF for c in chars)

    @staticmethod
    def decode_value(value, typ):
        """Port of MagicDetector.decodeValue (Tika). Numbers without '0x' are OCTAL, host16/32 = little endian."""
        if value is None or typ is None:
            return None
        tmp, radix = (value[2:], 16) if value.startswith("0x") else (value, 8)
        if typ in ("string", "regex", "unicodeLE", "unicodeBE"):
            return TikaDecoder.decode_string(value, typ)
        if typ == "stringignorecase":
            return TikaDecoder.decode_string(value.lower(), typ)
        if typ == "byte":
            # freedesktop/QGIS/chemical semantics: one byte, decimal (or 0x..), not the ASCII text of the number
            try:
                return bytes([int(value, 16 if value.startswith("0x") else 10) & 0xFF])
            except ValueError:
                return tmp.encode("utf-8")
        if typ in ("host16", "little16"):
            return (int(tmp, radix) & 0xFFFF).to_bytes(2, "little")
        if typ == "big16":
            return (int(tmp, radix) & 0xFFFF).to_bytes(2, "big")
        if typ in ("host32", "little32"):
            return (int(tmp, radix) & 0xFFFFFFFF).to_bytes(4, "little")
        if typ == "big32":
            return (int(tmp, radix) & 0xFFFFFFFF).to_bytes(4, "big")
        raise Unsupported(f"type {typ}")

    @staticmethod
    def parse_offset(s):
        if s is None:
            return 0, 0
        if ":" in s:
            a, b = s.split(":", 1)
            return int(a), int(b)
        return int(s), int(s)

    @staticmethod
    def java_to_py(rx: bytes) -> bytes:
        """Java regex -> Python: drop a leading '^' (Tika anchors at every start position), \\uXXXX -> \\xXX."""
        rx = TikaDecoder.FLAGS_CARET.sub(rb"\1", rx, count=1)

        def sub(m):
            t = m.group(1)
            if t[:1] == b"u" and len(t) == 5:
                v = int(t[1:], 16)
                if v > 0xFF:
                    raise Unsupported("\\u>00FF never matches ISO-8859-1 data")
                return b"\\x%02x" % v
            return m.group(0)
        return TikaDecoder.UESC.sub(sub, rx)

    @staticmethod
    def leading_literal(rx: bytes) -> bytes:
        """Fixed prefix of a regex (feed for the trie)."""
        try:
            parsed = _sp.parse(rx)
        except Exception:
            return b""
        if parsed.state.flags & re.IGNORECASE:
            return b""
        out = bytearray()
        for op, av in parsed:
            if op != _sp.LITERAL:
                break
            out.append(av)
        return bytes(out)

    @staticmethod
    def char_class(allowed):
        neg = len(allowed) > 128
        vals = sorted(set(range(256)) - set(allowed)) if neg else sorted(allowed)
        parts, i = [], 0
        while i < len(vals):
            j = i
            while j + 1 < len(vals) and vals[j + 1] == vals[j] + 1:
                j += 1
            parts.append(b"\\x%02x" % vals[i] if i == j else b"\\x%02x-\\x%02x" % (vals[i], vals[j]))
            i = j + 1
        return b"[" + (b"^" if neg else b"") + b"".join(parts) + b"]"

    @staticmethod
    def byte_regex(lit: bytes, mask: bytes, a: int, b: int) -> bytes:
        """Bytes [a:b) with a mask as regex: mask 0 = anything, 0xFF = exact, otherwise a character class."""
        out, run = [], 0
        for i in range(a, b):
            m = mask[i]
            if m == 0:
                run += 1
                continue
            if run:
                out.append(b"." if run == 1 else b".{%d}" % run)
                run = 0
            out.append(re.escape(bytes([lit[i]])) if m == 0xFF
                       else TikaDecoder.char_class([x for x in range(256) if (x & m) == lit[i]]))
        if run:
            out.append(b"." if run == 1 else b".{%d}" % run)
        return b"".join(out)

    @staticmethod
    def longest_exact(mask: bytes):
        """(start, end) of the longest run of fully-set (0xFF) mask bytes."""
        best, i = (0, 0), 0
        while i < len(mask):
            if mask[i] == 0xFF:
                j = i
                while j < len(mask) and mask[j] == 0xFF:
                    j += 1
                if j - i > best[1] - best[0]:
                    best = (i, j)
                i = j
            else:
                i += 1
        return best


class TikaImporter(SignatureImporter):
    """Tika magic. Every AND path through the <match> tree becomes one signature (OR = several signatures);
    every leaf becomes a sequence with pos=1 (absolute offsets from the start of the file).
    Not supported: minShouldMatch (2 types)."""
    source = "tika"
    REGEX_EXTENT = 8192       # Tika checks regexes in a window of 8 KiB per start position
    MAX_PATHS = 500           # protection against combinatorial explosion per <magic>

    def __init__(self, index=None, path=None, container_path=None, prefix=None, source=None):
        if source:
            self.source = source                      # instance attribute: one importer per folder = one source
        self.prefix = prefix or f"{self.source}:"
        self._counter = 0
        super().__init__(index, path, container_path)

    # --- Loading ----------------------------------------------------------
    def load_file_signatures(self):
        local = Util.local_name
        files = Util.xml_files(self.path) if self.path else Util.mime_folders().get(self.source, [])
        if not files:
            raise FileNotFoundError("no Tika MIME XML file found in " + str(self.path))
        base_prefix = self.prefix
        for k, fname in enumerate(files):
            # first file keeps the plain prefix; further files: "tika:<file>:<mime>#n" shows where a hit comes from
            same = os.path.dirname(os.path.abspath(fname)) == os.path.dirname(os.path.abspath(files[0]))
            label = os.path.splitext(os.path.basename(fname))[0] if same else \
                os.path.basename(os.path.dirname(os.path.abspath(fname)))
            self.prefix = base_prefix if k == 0 else f"{base_prefix}{label}:"
            self._load_mime_xml(fname)
        self.prefix = base_prefix

    def _load_mime_xml(self, fname):
        local = Util.local_name
        origin = os.path.join(os.path.basename(os.path.dirname(os.path.abspath(fname))), os.path.basename(fname))
        root = ET.parse(fname).getroot()
        for mt in (e for e in root.iter() if local(e.tag) == "mime-type"):
            mime = (mt.get("type") or "").strip()
            if not mime:
                continue
            comment = next((c.text.strip() for c in mt if local(c.tag) in ("_comment", "comment") and c.text), mime)
            globs = [c.get("pattern") for c in mt if local(c.tag) == "glob" and c.get("pattern")]
            exts = [g[2:].lower() for g in globs if g.startswith("*.") and not any(ch in g[2:] for ch in "*?[]")]
            for c in (c for c in mt if local(c.tag) == "glob" and c.get("pattern")):
                try:
                    preferred = int(c.get("weight") or 0) >= self.GLOB_RULE_WEIGHT     # only explicitly marked globs
                except ValueError:
                    preferred = False
                g = c.get("pattern")
                if not preferred:
                    continue
                if g.startswith("*.") and not any(ch in g[2:] for ch in "*?[]"):
                    self.glob_exts.setdefault(g[2:].lower(), []).append(mime)
                elif not any(ch in g for ch in "*?[]"):
                    self.glob_names.setdefault(g.lower(), []).append(mime)
            aliases = [c.get("type").strip() for c in mt if local(c.tag) == "alias" and c.get("type")]
            earlier = self.formats.get(mime)            # same MIME type in several files: merge, don't overwrite
            self._register_format(mime, comment, [mime], None, exts, aliases,
                                  [c.get("type") for c in mt if local(c.tag) == "sub-class-of"])
            fmt = self.formats[mime]
            fmt["files"] = (earlier or {}).get("files", []) + [origin]
            if earlier:
                if comment == mime:
                    fmt["name"] = earlier["name"]
                for key in ("extensions", "aliases", "all_mimes", "parents"):
                    fmt[key] = sorted(set(earlier[key]) | set(fmt[key])) if key == "all_mimes" else \
                        earlier[key] + [x for x in fmt[key] if x not in earlier[key]]
            for c in (c for c in mt if local(c.tag) == "root-XML"):
                self.stats["root_xml_types"] += 1
                if c.get("localName"):
                    self.xml_roots.setdefault(c.get("localName"), []).append((mime, c.get("namespaceURI")))
                else:
                    self.stats["root_xml_namespace_only"] += 1      # cannot be checked without an element name
            for mg in (c for c in mt if local(c.tag) == "magic"):
                paths = []
                for top in (c for c in mg if local(c.tag) == "match"):
                    try:
                        paths.extend(self._paths(top))
                    except Unsupported as e:
                        self.skipped.append((mime, e))
                if len(paths) > self.MAX_PATHS:
                    self.skipped.append((mime, f"{len(paths)} paths"))
                    continue
                for p in paths:
                    record = self.build_signature(p, mime)
                    if record is not None:
                        self.file_signatures[record["sig_id"]] = record
        return True

    # --- Tree -> paths --------------------------------------------------------
    def _leaf(self, m):
        typ = m.get("type") or "string"
        lo, hi = TikaDecoder.parse_offset(m.get("offset"))
        value = m.get("value")
        try:
            pat = TikaDecoder.decode_value(value, typ)
            msk = TikaDecoder.decode_value(m.get("mask"), typ) if m.get("mask") is not None else None
        except (ValueError, IndexError) as e:
            raise Unsupported(f"{typ} {value!r}: {e}")
        if pat is None:
            raise Unsupported("no value")
        if typ == "regex":
            return {"kind": "regex", "regex": TikaDecoder.java_to_py(pat), "lo": lo, "hi": hi}
        L = max(len(pat), len(msk or b""))
        if L == 0:
            raise Unsupported("empty pattern")
        mask = bytes((msk[i] if msk and i < len(msk) else 0xFF) for i in range(L))
        lit = bytes(((pat[i] if i < len(pat) else 0) & mask[i]) for i in range(L))
        return {"kind": "ic" if typ == "stringignorecase" else "lit", "lit": lit, "mask": mask, "lo": lo, "hi": hi}

    def _paths(self, m):
        """<match> tree -> list of AND paths (each path = list of leaves)."""
        if m.get("minShouldMatch") is not None:
            raise Unsupported("minShouldMatch")
        leaf = self._leaf(m)
        kids = [c for c in m if Util.local_name(c.tag) == "match"]
        if not kids:
            return [[leaf]]
        out, last = [], None
        for k in kids:
            try:
                out.extend([leaf] + p for p in self._paths(k))
            except Unsupported as e:               # OR: an alternative that cannot be represented is dropped
                last = e
                self.stats["alternatives_skipped"] += 1
        if not out:
            raise Unsupported(str(last))
        return out

    # --- Path -> signature ------------------------------------------------------
    def _sequence(self, leaf, sig_id, key):
        lo, hi = leaf["lo"], leaf["hi"]
        ref = "bof"
        if lo < 0 or hi < 0:                       # extension: negative offsets count back from the end of the file
            if not (lo <= hi < 0 or (lo < 0 and hi == -1)):
                raise Unsupported(f"offset {lo}:{hi}")
            ref = "eof"
            alen = 1 if leaf["kind"] == "regex" else len(leaf["lit"])
            lo, hi = (max(0, -hi - alen) if leaf["kind"] != "regex" else 0), -lo - (alen if leaf["kind"] != "regex" else 0)
            if hi < lo:
                raise Unsupported("window smaller than the pattern")
        if leaf["kind"] == "regex":
            rx = leaf["regex"]
            return self._make_sequence(sig_id, key, 1, ref, lo, hi, ("regex", rx, self.REGEX_EXTENT, 0),
                                       hint=TikaDecoder.leading_literal(rx))
        lit, mask = leaf["lit"], leaf["mask"]
        L = len(lit)
        if leaf["kind"] == "ic":                   # case-insensitive: can only be checked as a regex
            rx = b"".join(b"[%s%s]" % (bytes([c]), bytes([c - 32])) if 97 <= c <= 122 else re.escape(bytes([c]))
                          for c in lit)
            bits = 8.0 * L - sum(1 for c in lit if 97 <= c <= 122)
            return self._make_sequence(sig_id, key, 1, ref, lo, hi, ("regex", rx, L, 0), anchor_bits=bits)
        s, e = TikaDecoder.longest_exact(mask)
        popcount = lambda a, b: float(sum(bin(x).count("1") for x in mask[a:b]))
        if e == s:                                 # no exact bytes (e.g. partial masks only)
            return self._make_sequence(sig_id, key, 1, ref, lo, hi,
                                       ("regex", TikaDecoder.byte_regex(lit, mask, 0, L), L, 0),
                                       anchor_bits=popcount(0, L))
        left = (TikaDecoder.byte_regex(lit, mask, 0, s), s, s, popcount(0, s)) if s > 0 else None
        right = (TikaDecoder.byte_regex(lit, mask, e, L), L - e, L - e, popcount(e, L)) if e < L else None
        return self._make_sequence(sig_id, key, 1, ref, lo, hi, lit[s:e], left, right,
                                   anchor_bits=popcount(s, e))

    def build_signature(self, path, mime, sig_id=None, add_to_file_index=True):
        """path: list of leaves (one AND path from _paths)."""
        if sig_id is None:
            self._counter += 1
            sig_id = f"{self.prefix}{mime}#{self._counter}"
        record = self._new_record(mime)
        record["sig_id"] = sig_id
        options = []
        try:
            for k, leaf in enumerate(path, 1):
                seq = self._sequence(leaf, sig_id, k)
                record["sequences"].append(seq)
                options.extend(self._index_options(seq))
        except (ValueError, Unsupported) as e:
            self.skipped.append((mime, e))
            return None
        return self._finalize(sig_id, record, options, add_to_file_index)

    def report(self):
        r = super().report()
        r.update({"root_xml_entries": self.stats["root_xml_types"],
                  "root_xml_namespace_only": self.stats["root_xml_namespace_only"],
                  "aliases": sum(len(f["aliases"]) for f in self.formats.values()),
                  "ambiguous_variants": sum(1 for v in self.mime_index.values() if len(v) > 1)})
        return r
