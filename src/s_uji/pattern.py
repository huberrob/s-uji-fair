"""DROID pattern language -> Python regex (bytes), width calculation, and the information content (score) in bits."""
from __future__ import annotations

import math
import re

try:
    import re._parser as _sp          # Python >= 3.11
except ImportError:                   # pragma: no cover
    import sre_parse as _sp
try:
    import regex as _regex            # optional: variable-width lookbehind (e.g. application/x-dbf)
except ImportError:                   # pragma: no cover
    _regex = None


class Pattern:
    """DROID pattern language -> tokens -> Python regex (bytes)."""

    TOKEN = re.compile(r"""
        (?P<ws>\s+)
      | (?P<hex>[0-9A-Fa-f]{2})
      | (?P<any>\?\?)
      | (?P<star>\*)
      | \{(?P<lo>\d+)(?:-(?P<hi>\d+|\*))?\}
      | \[(?P<neg>!)?(?P<set>[^\]]*)\]
      | '(?P<lit>[^']*)'
      | (?P<open>\()
      | (?P<close>\))
      | (?P<alt>\|)
    """, re.X)
    SET_ITEM = re.compile(r"(?:([0-9A-Fa-f]{2})|'(.)')(?:[:-](?:([0-9A-Fa-f]{2})|'(.)'))?")

    @staticmethod
    def ranges(values):
        """Sorted byte values -> tuple of contiguous (from, to) ranges."""
        out = []
        for v in sorted(set(values)):
            if out and out[-1][1] == v - 1:
                out[-1] = (out[-1][0], v)
            else:
                out.append((v, v))
        return tuple(out)

    @staticmethod
    def parse(pattern: str):
        """DROID pattern -> tokens: ("lit", bytes) | ("gap", lo, hi|None) | ("set", negated, ((a,b),...))
        | ("open",) | ("close",) | ("alt",). Raises ValueError on anything unknown."""
        tokens, pos, pattern = [], 0, (pattern or "").strip()
        while pos < len(pattern):
            m = Pattern.TOKEN.match(pattern, pos)
            if not m or m.end() == pos:
                raise ValueError(f"pattern cannot be parsed at {pattern[pos:pos + 20]!r}")
            pos = m.end()
            if m["ws"] is not None:
                continue
            if m["hex"] is not None or m["lit"] is not None:
                b = bytes.fromhex(m["hex"]) if m["hex"] is not None else m["lit"].encode("latin-1")
                if tokens and tokens[-1][0] == "lit":
                    tokens[-1] = ("lit", tokens[-1][1] + b)
                else:
                    tokens.append(("lit", b))
            elif m["any"] is not None:
                tokens.append(("gap", 1, 1))
            elif m["star"] is not None:
                tokens.append(("gap", 0, None))
            elif m["lo"] is not None:
                lo, hi = int(m["lo"]), m["hi"]
                tokens.append(("gap", lo, lo if hi is None else None if hi == "*" else int(hi)))
            elif m["set"] is not None:
                body = m["set"].strip()
                if body.startswith("&"):                              # bit mask: all bits of the mask must be set
                    try:
                        mask = int(body[1:], 16)
                    except ValueError:
                        raise ValueError(f"unknown bit mask [{body}]")
                    ranges = Pattern.ranges(v for v in range(256) if v & mask == mask)
                else:
                    if Pattern.SET_ITEM.sub("", body).strip():
                        raise ValueError(f"unknown content in [{body}]")
                    ranges = []
                    for h1, c1, h2, c2 in Pattern.SET_ITEM.findall(body):
                        a = int(h1, 16) if h1 else ord(c1)
                        b = (int(h2, 16) if h2 else ord(c2)) if (h2 or c2) else a
                        ranges.append((a, b))
                    ranges = tuple(ranges)
                tokens.append(("set", m["neg"] is not None, ranges))
            elif m["open"] is not None:
                tokens.append(("open",))
            elif m["close"] is not None:
                tokens.append(("close",))
            else:
                tokens.append(("alt",))
        return tokens

    @staticmethod
    def reverse(tokens):
        """The same pattern read backwards (literals reversed, sequence order reversed, groups kept). Matching it
        against reversed data walks leftwards from an anchor with one anchored match instead of a search."""
        def read(i):                                          # -> (alternatives, next index)
            alts, cur = [], []
            while i < len(tokens):
                t = tokens[i]
                if t[0] == "open":
                    sub, i = read(i + 1)
                    cur.append(("group", sub))
                elif t[0] == "close":
                    alts.append(cur)
                    return alts, i + 1
                elif t[0] == "alt":
                    alts.append(cur)
                    cur, i = [], i + 1
                else:
                    cur.append(t)
                    i += 1
            alts.append(cur)
            return alts, i

        def emit(alts):
            out = []
            for n, items in enumerate(alts):
                if n:
                    out.append(("alt",))
                for it in reversed(items):
                    if it[0] == "group":
                        out.append(("open",))
                        out.extend(emit(it[1]))
                        out.append(("close",))
                    elif it[0] == "lit":
                        out.append(("lit", it[1][::-1]))
                    else:
                        out.append(it)
            return out
        return emit(read(0)[0])

    @staticmethod
    def esc(v: int) -> bytes:
        return b"\\x%02x" % v

    @staticmethod
    def render_gap(lo: int, hi) -> bytes:
        """Gap of arbitrary bytes; variable gaps are lazy (shortest match first)."""
        if hi is None:
            return b".*?" if lo == 0 else b".{%d,}?" % lo
        if lo == hi:
            return b"" if lo == 0 else b"." if lo == 1 else b".{%d}" % lo
        return b".{%d,%d}?" % (lo, hi)

    @staticmethod
    def render(tokens) -> bytes:
        out, depth, top_alt = [], 0, False
        for t in tokens:
            k = t[0]
            if k == "lit":
                out.append(re.escape(t[1]))
            elif k == "gap":
                out.append(Pattern.render_gap(t[1], t[2]))
            elif k == "set":
                body = b"".join(Pattern.esc(a) + (b"-" + Pattern.esc(b) if b != a else b"") for a, b in t[2])
                out.append(b"[" + (b"^" if t[1] else b"") + body + b"]")
            elif k == "open":
                depth += 1
                out.append(b"(?:")
            elif k == "close":
                depth -= 1
                if depth < 0:
                    raise ValueError("unbalanced parenthesis ')'")
                out.append(b")")
            else:
                top_alt |= depth == 0
                out.append(b"|")
        if depth:
            raise ValueError("unbalanced parenthesis '('")
        rx = b"".join(out)
        return b"(?:" + rx + b")" if top_alt else rx

    @staticmethod
    def _wadd(a, b):
        return (a[0] + b[0], None if a[1] is None or b[1] is None else a[1] + b[1])

    @staticmethod
    def _wjoin(alts):
        return (min(a for a, _ in alts), None if any(b is None for _, b in alts) else max(b for _, b in alts))

    @staticmethod
    def width(tokens):
        """(min_bytes, max_bytes|None) of a pattern, alternatives taken into account."""
        wadd, wjoin = Pattern._wadd, Pattern._wjoin
        stack = [[[], (0, 0)]]
        for t in tokens:
            k, f = t[0], stack[-1]
            if k == "lit":
                f[1] = wadd(f[1], (len(t[1]), len(t[1])))
            elif k == "gap":
                f[1] = wadd(f[1], (t[1], t[2]))
            elif k == "set":
                f[1] = wadd(f[1], (1, 1))
            elif k == "open":
                stack.append([[], (0, 0)])
            elif k == "alt":
                f[0].append(f[1])
                f[1] = (0, 0)
            else:
                if len(stack) == 1:
                    raise ValueError("unbalanced parenthesis ')'")
                f[0].append(f[1])
                stack.pop()
                stack[-1][1] = wadd(stack[-1][1], wjoin(f[0]))
        if len(stack) != 1:
            raise ValueError("unbalanced parenthesis '('")
        f = stack[0]
        if f[0]:
            f[0].append(f[1])
            return wjoin(f[0])
        return f[1]

    @staticmethod
    def fragments(ss, element_name):
        """Left/right fragments of a <SubSequence> -> (regex_bytes, (wmin, wmax), groups).
        Left: highest position outermost, gap AFTER the fragment (towards the anchor). Right: lowest position
        innermost, gap BEFORE the fragment. Several entries with the same position are alternatives, each with
        its own gap.
        groups: the same fragments as a chain, in the order they are met when walking away from the anchor:
        [[(lo, hi, body_regex, body_max_width|None), ...alternatives], ...one list per position].
        For left fragments the bodies are reversed (to be matched against reversed data)."""
        left = element_name == "LeftFragment"
        groups_by_pos = {}
        for fr in ss.findall(f"./{{*}}{element_name}"):
            lo = int(fr.get("MinOffset", 0))
            hi = int(fr.get("MaxOffset", lo))
            groups_by_pos.setdefault(int(fr.get("Position", 0)), []).append((lo, hi, fr.text))
        parts, chain, w = [], [], (0, 0)
        for pos in sorted(groups_by_pos, reverse=left):
            alts, widths, chain_alts = [], [], []
            for lo, hi, text in groups_by_pos[pos]:
                toks = Pattern.parse(text)
                body, gap = Pattern.render(toks), Pattern.render_gap(lo, hi)
                alts.append(body + gap if left else gap + body)
                bw = Pattern.width(toks)
                widths.append(Pattern._wadd(bw, (lo, hi)))
                chain_alts.append((lo, hi, Pattern.render(Pattern.reverse(toks)) if left else body, bw[1]))
            parts.append(alts[0] if len(alts) == 1 else b"(?:" + b"|".join(alts) + b")")
            chain.append(chain_alts)
            w = Pattern._wadd(w, Pattern._wjoin(widths))
        if left:
            chain.reverse()                                   # innermost (next to the anchor) first
        return b"".join(parts), w, chain


# =============================================================================
# 2. Score: information content in bits
# =============================================================================


class Score:
    """Information content of patterns in bits, plus helpers derived from the parsed regex."""

    DIGITS = set(range(48, 58))
    SPACE = set(b" \t\n\r\x0b\x0c")
    WORD = DIGITS | set(range(65, 91)) | set(range(97, 123)) | {95}
    CAT_SETS = {"CATEGORY_DIGIT": DIGITS, "CATEGORY_SPACE": SPACE, "CATEGORY_WORD": WORD,
                "CATEGORY_NOT_DIGIT": set(range(256)) - DIGITS, "CATEGORY_NOT_SPACE": set(range(256)) - SPACE,
                "CATEGORY_NOT_WORD": set(range(256)) - WORD}
    CATS = {getattr(_sp, k): v for k, v in CAT_SETS.items() if hasattr(_sp, k)}

    @staticmethod
    def _seq_bits(seq):
        return sum(Score._node_bits(op, av) for op, av in seq)

    @staticmethod
    def _node_bits(op, av):
        if op == _sp.LITERAL:
            return 8.0
        if op == _sp.NOT_LITERAL:
            return -math.log2(255 / 256)
        if op == _sp.IN:
            allowed, neg = set(), False
            for iop, iav in av:
                if iop == _sp.NEGATE:
                    neg = True
                elif iop == _sp.LITERAL:
                    allowed.add(iav)
                elif iop == _sp.RANGE:
                    allowed.update(range(iav[0], iav[1] + 1))
                elif iop == _sp.CATEGORY:
                    allowed |= Score.CATS.get(iav, set())
            n = 256 - len(allowed) if neg else len(allowed)
            return -math.log2(max(n, 1) / 256)
        if op == _sp.BRANCH:
            bs = [Score._seq_bits(b) for b in av[1]]
            m = min(bs)
            return m - math.log2(sum(2.0 ** -(b - m) for b in bs))
        if op == _sp.SUBPATTERN:
            return Score._seq_bits(av[3])
        if op in (_sp.MAX_REPEAT, _sp.MIN_REPEAT):
            return av[0] * Score._seq_bits(av[2])      # as many repetitions as the minimum requires
        return 0.0                                      # ANY, anchors, lookarounds ...

    @staticmethod
    def regex_bits(rx: bytes) -> float:
        """Information content of a regex in bits (0 for patterns we cannot read)."""
        try:
            return Score._seq_bits(_sp.parse(rx))
        except Exception:
            return 0.0

    @staticmethod
    def first_bytes(rx: bytes, limit: int = 16):
        """Set of possible first bytes of a regex as a tuple of 1-byte strings, else None
        (unknown, too large, or the pattern can match empty). Case folding (?i) is taken into account."""
        try:
            parsed = _sp.parse(rx)
        except Exception:
            return None
        icase = bool(parsed.state.flags & re.IGNORECASE)

        def first(seq):
            for op, av in seq:
                if op == _sp.LITERAL:
                    out = {av}
                    if icase and chr(av).isalpha():
                        out |= {ord(chr(av).swapcase())}
                    return out
                if op == _sp.IN:
                    if icase:
                        return None
                    out = set()
                    for iop, iav in av:
                        if iop == _sp.LITERAL:
                            out.add(iav)
                        elif iop == _sp.RANGE:
                            out.update(range(iav[0], iav[1] + 1))
                        else:
                            return None                  # NEGATE, CATEGORY ...
                    return out
                if op == _sp.BRANCH:
                    out = set()
                    for b in av[1]:
                        f = first(b)
                        if f is None:
                            return None
                        out |= f
                    return out
                if op == _sp.SUBPATTERN:
                    return first(av[3])
                if op in (_sp.MAX_REPEAT, _sp.MIN_REPEAT) and av[0] >= 1:
                    return first(av[2])
                return None                               # ANY, optional parts, anchors ...
            return None

        f = first(parsed)
        if not f or len(f) > limit or any(b > 255 for b in f):
            return None
        return tuple(bytes([b]) for b in sorted(f))
