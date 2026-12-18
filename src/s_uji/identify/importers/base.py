"""Common base class of all signature importers: same methods, same calls, same data structure."""
from __future__ import annotations

import re
from collections import Counter
from ..index import AnchorIndex
from ..pattern import Score
from ...util import LazyRegex, Mime, Util


class SignatureImporter:
    """Both importers share the same interface:

        imp = Importer(index=None, path=None, container_path=None)   # loads immediately
        imp.load() / load_file_signatures() / load_container_signatures()
        imp.build_signature(definition, fid, sig_id=None, add_to_file_index=True) -> signature dict | None
        imp.canonical(mime) / imp.report()
        imp.file_signatures, container_signatures, formats, container_index, mime_index, index, skipped
    """
    source = "base"
    DEFAULT_ANCHOR_EXTENT = 1024        # how far behind the window a regex anchor may end

    def __init__(self, index=None, path=None, container_path=None):
        self.index = index if index is not None else AnchorIndex()
        self.path, self.container_path = path, container_path
        self.file_signatures, self.container_signatures = {}, {}
        self.formats, self.container_index = {}, {}
        self.mime_index = {}              # any spelling/alias -> {format ids}
        self.stats = Counter()
        self.skipped = []                 # (id, reason)
        self.xml_roots = {}               # root element (localName) -> [(mime, namespace)]; Tika only (root-XML)
        self.glob_exts, self.glob_names = {}, {}   # glob *.ext -> [mime]; glob without wildcard (Snakefile) -> [mime]
        self.load()

    GLOB_RULE_WEIGHT = 100            # <glob pattern="*.smi" weight="100"/>: reliable enough to identify a text file by name

    # --- Loading ----------------------------------------------------------
    def load(self):
        self.load_file_signatures()
        self.load_container_signatures()

    def load_file_signatures(self):
        raise NotImplementedError

    def load_container_signatures(self):
        return True                       # only DROID has container signatures

    def build_signature(self, definition, fid, sig_id=None, add_to_file_index=True):
        raise NotImplementedError

    # --- Format directory (identical schema for both sources) ---------------
    def _register_format(self, fid, name, mimes, version=None, extensions=(), aliases=(), parents=()):
        variants = set()
        for m in list(mimes) + list(aliases):
            if m:
                variants |= Mime.variants(m)
        self.formats[fid] = {"name": name, "mime": list(mimes), "version": version,
                             "extensions": list(extensions), "aliases": list(aliases),
                             "all_mimes": sorted(variants), "parents": list(parents), "source": self.source,
                             "overrides": set()}
        for v in variants:
            self.mime_index.setdefault(v, set()).add(fid)

    def canonical(self, mime):
        """Any MIME spelling or alias -> format ids (PUIDs or canonical Tika types)."""
        key = mime.strip().lower()
        if key in self.formats:
            return [key]
        for v in [key] + sorted(Mime.variants(key)):
            if v in self.mime_index:
                return sorted(self.mime_index[v])
        return []

    # --- Signature construction (shared) ------------------------------------
    def _new_record(self, fid, specific=False):
        return {"puid": fid, "source": self.source, "specific": specific,
                "sequences": [], "indexed": False, "score": 0.0}

    def _make_sequence(self, sig_id, key, pos, reference, min_off, max_off, anchor,
                       left=None, right=None, anchor_bits=None, hint=None, block_hint=None):
        """One sequence in the common format.
        block_hint: literal beginning(s) of the whole block (= of its outermost left fragment) or None.
        anchor: bytes (literal) or ("regex", regex_bytes, extent, flags)
        left/right: None or (regex_bytes, wmin, wmax|None, bits[, groups])"""
        if isinstance(anchor, bytes):
            a_type, pattern, rx, extent = "string", anchor, None, len(anchor)
            bits = 8.0 * len(anchor) if anchor_bits is None else anchor_bits
            hint = anchor if hint is None else hint
        else:
            _, pattern, extent, flags = anchor
            a_type, rx = "regex", Util.compile_lazy(pattern, flags)
            bits = Score.regex_bits(pattern) if anchor_bits is None else anchor_bits
            hint = b"" if hint is None else hint
            if len(hint) < 2:                                  # no usable prefix: first byte (set)
                first = Score.first_bytes(pattern if not flags & re.IGNORECASE else b"(?i)" + pattern)
                hint = first if first else b""
        lmin, lmax = (left[1], left[2]) if left else (0, 0)
        rmin, rmax = (right[1], right[2]) if right else (0, 0)
        fragments = []
        if left:
            fragments.append({"source": "left", "pattern": left[0], "min": left[1], "max": left[2],
                              "rx": LazyRegex(b"(?:" + left[0] + b")\\Z", re.DOTALL), "score": left[3],
                              "groups": self._compile_groups(left[4]) if len(left) > 4 else None})
        if right:
            fragments.append({"source": "right", "pattern": right[0], "min": right[1], "max": right[2],
                              "rx": LazyRegex(right[0], re.DOTALL), "score": right[3],
                              "groups": self._compile_groups(right[4]) if len(right) > 4 else None})
        return {"id": f"{sig_id}_{key}", "pos": pos, "signature_id": sig_id, "reference": reference,
                "block_hint": block_hint,
                "length": (lmax or lmin) + extent + (rmax or rmin),
                "anchor": {"pattern": pattern, "type": a_type, "rx": rx, "extent": extent, "hint": hint,
                           "min_offset": min_off, "max_offset": max_off,
                           "left_min": lmin, "left_max": lmax, "right_min": rmin, "right_max": rmax,
                           "length": extent, "reference": reference, "score": bits, "source": "anchor"},
                "fragments": fragments}

    @staticmethod
    def _compile_groups(groups):
        """Fragment chain for SequenceMatcher._chain: each body becomes a zero-width lookahead that captures it, so
        finditer() reports every position where the body matches (overlapping matches included)."""
        return [[(lo, hi, Util.compile_lazy(b"(?=(" + body + b"))", re.DOTALL), bmax)
                 for lo, hi, body, bmax in alts] for alts in groups]

    @staticmethod
    def _sequence_bits(seq):
        return seq["anchor"]["score"] + sum(f["score"] for f in seq["fragments"])

    @staticmethod
    def _index_options(seq):
        """Index candidates of a sequence: [(ref, literal, lo, hi)]. Only position 1 has absolute offsets.
        Two kinds: the anchor literal (its start lies in [lo, hi]) and, for a BOF block with left fragments, the
        literal beginning of the block itself, which must start inside SubSeqMin/MaxOffset - this keeps signatures
        whose anchor floats far into the file (left fragment up to 32 KiB wide) out of the "always" set."""
        if seq["pos"] != 1:
            return []
        a, out = seq["anchor"], []
        if seq["reference"] == "bof":
            if seq.get("block_hint") and a["max_offset"] is not None:
                out.append(("bof", seq["block_hint"], a["min_offset"], a["max_offset"]))
            hint = a["hint"]                    # bytes or tuple of possible (short) beginnings
            if hint:
                hi = None if a["max_offset"] is None or a["left_max"] is None else a["max_offset"] + a["left_max"]
                out.append(("bof", hint, a["min_offset"] + a["left_min"], hi))
            if a["type"] == "regex" and a["min_offset"] == a["max_offset"] == 0 and not a["left_max"]:
                strip = Score.strip_hint(a["pattern"])         # BOM / white space in front: start after them
                if strip:
                    out.append(("strip", strip, 0, 0))
        elif a["hint"] and a["max_offset"] is not None and a["right_max"] is not None:
            out.append(("eof", a["hint"], a["min_offset"] + a["right_min"], a["max_offset"] + a["right_max"]))
        return out

    def _finalize(self, sig_id, record, options, add_to_file_index):
        """Enter a signature into the shared index: one entry per signature (the index is only a filter, the
        full check follows). Picks the most selective anchor that can be indexed."""
        record["score"] = sum(self._sequence_bits(s) for s in record["sequences"])
        if not add_to_file_index:
            return record
        plen = lambda h: min(len(x) for x in h) if isinstance(h, tuple) else len(h)
        for ref, pat, lo, hi in sorted(options, key=lambda o: (o[0] == "strip", -plen(o[1]), o[2] != o[3])):
            pats = pat if isinstance(pat, tuple) else (pat,)
            # whether it can be indexed depends only on (ref, lo, hi): the first attempt decides
            if self.index.add(ref, pats[0], sig_id, lo, hi):
                for extra in pats[1:]:
                    self.index.add(ref, extra, sig_id, lo, hi)
                record["indexed"] = True
                break
        else:
            self.index.always.add(sig_id)
            self._prefilter(record)
        return record

    PREFILTER_WINDOW = 256                  # regexes with a window up to this width are cheap enough without it
    PREFILTER_ALTERNATIVES = 6

    @staticmethod
    def _prefilter(record):
        """Unindexed signatures: for each expensive regex sequence, the literals of which one must occur in the data
        for the sequence to match at all (see Score.required_literal). Checked per sequence, in sequence order,
        by SequenceMatcher with one bytes.find before the regex runs."""
        for seq in record["sequences"]:
            a = seq["anchor"]
            if a["type"] != "regex" or seq["pos"] != 1:
                continue
            width = None if a["max_offset"] is None else a["max_offset"] - a["min_offset"]
            if width is not None and width <= SignatureImporter.PREFILTER_WINDOW and b"}?" not in a["pattern"]:
                continue
            lits = Score.required_literal(a["pattern"])
            if lits and len(lits) <= SignatureImporter.PREFILTER_ALTERNATIVES:
                seq["prefilter"] = (lits, a["min_offset"] if seq["reference"] == "bof" else 0)

    def report(self):
        c = Counter(str(r).split(":")[0][:50] for _, r in self.skipped)
        return {"source": self.source, "signatures": len(self.file_signatures),
                "container_signatures": len(self.container_signatures), "formats": len(self.formats),
                "skipped": len(self.skipped), "reasons": c.most_common(6)}