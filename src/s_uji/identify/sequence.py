"""SequenceMatcher: checks sequences/signatures against bytes (window, anchor, fragments); no index, no file access."""
from __future__ import annotations

from collections import Counter


class SequenceMatcher:
    """Checks sequences/signatures against bytes. Knows neither the index nor the formats.
    State: `failed` (signatures that failed during the current check; clear with reset())."""

    def __init__(self, max_scan=4 * 1024 * 1024, max_anchor_tries=20000, max_left_window=64 * 1024,
                 max_fragment_scan=8 * 1024 * 1024):
        self.max_scan = max_scan                  # upper bound for unbounded windows; None = no limit (DROID-faithful)
        self.max_anchor_tries = max_anchor_tries  # at most this many occurrences of an anchor are tried per window
        self.max_left_window = max_left_window    # how far back an unbounded left fragment is searched
        self.max_fragment_scan = max_fragment_scan  # fragment bytes examined per sequence before it gives up
        self.failed = set()
        self.limit_hits = Counter()               # signature id -> times the fragment budget stopped the search
        self._spent = 0

    def reset(self):
        self.failed = set()

    def signature_bits(self, data, signature, cache):
        """Check all sequences of a signature. Returns the sum of the bits or None."""
        prev, score = None, 0.0
        for sequence in signature["sequences"]:
            res = self.match_sequence(data, sequence, prev, cache)
            if res is None:
                return None
            prev, bits = res
            score += bits
        return score

    NARROW_RX_STARTS = 8                                          # regex anchors with at most this many start positions use match()

    def match_sequence(self, data, sequence, prev=None, cache=None):
        """One sequence (DROID or Tika). prev = (start, end) of the previous subsequence or None.
        Returns ((start, end), bits) on success, otherwise None.
        If the anchor occurs several times in the window, every occurrence is checked (fragments) until one
        fits (with several subsequences and no backtracking, the first fitting one counts).
        For EOF regex anchors the window is only approximately exact."""
        sig_id = sequence["signature_id"]
        if sig_id in self.failed:
            return None
        self._spent = 0
        pf = sequence.get("prefilter")
        if pf is not None:                                        # required literal: one find() instead of the regex
            key = ("pf", pf)
            found = cache.get(key) if cache is not None else None
            if found is None:
                found = any(data.find(x, pf[1]) >= 0 for x in pf[0])
                if cache is not None:
                    cache[key] = found
            if not found:
                return None
        memo = {}                                                 # fragment-chain results, shared by all anchor tries
        a = sequence["anchor"]
        n = len(data)
        lo_off, hi_off = a["min_offset"], a["max_offset"]
        first = prev is None or sequence["pos"] == 1
        plen = a["length"]
        scan = self.max_scan

        if a["reference"] == "bof":
            base = 0 if first else prev[1]                        # end of the previous subsequence
            lo = base + lo_off + a["left_min"]
            last = None if hi_off is None or a["left_max"] is None else base + hi_off + a["left_max"]  # last anchor start
            hi = min(n, (lo + scan) if (last is None and scan) else n if last is None else last + plen)
        else:
            base = n if first else prev[0]                        # start of the previous subsequence
            hi = base - lo_off - a["right_min"]                   # latest anchor end
            lo = (0 if scan is None else max(0, hi - scan)) if (hi_off is None or a["right_max"] is None) \
                else max(0, base - hi_off - a["right_max"] - plen)
            last = None
        if hi < 0 or hi - lo < (plen if a["type"] == "string" else 1):
            self.failed.add(sig_id)
            return None

        pat = a["pattern"]
        string = a["type"] == "string"
        pos, tries = lo, 0
        while True:                                               # the anchor may occur several times: check each
            if string:
                if pos == lo and cache is not None:               # find() once per (pattern, window) and file
                    key = (pat, lo, hi)
                    start = cache.get(key)
                    if start is None:
                        start = cache[key] = data.find(pat, lo, hi)
                else:
                    start = data.find(pat, pos, hi)
                if start == -1:
                    break
                end = start + plen
            else:
                rx = a["rx"]
                if last is not None and last - pos < self.NARROW_RX_STARTS:
                    # the anchor may only START in [pos, last]: try those starts with match() instead of letting
                    # search() run over the whole window (anchor length) - same leftmost result, far fewer attempts
                    m = None
                    for p in range(pos, min(last, hi - 1) + 1):
                        m = rx.match(data, p, hi)
                        if m:
                            break
                else:
                    m = rx.search(data, pos, hi)
                if not m or (last is not None and m.start() > last):
                    break
                start, end = m.start(), m.end()
            parts = self._fragments_ok(data, a, sequence["fragments"], start, end,
                                       base + lo_off if a["reference"] == "bof" else 0, memo)
            if self._spent > self.max_fragment_scan:          # pathological data: stop instead of running for minutes
                self.limit_hits[sig_id] += 1
                break
            if parts is not None:
                b_start, b_end = min(p[0] for p in parts), max(p[1] for p in parts)
                # SubSeqMin/MaxOffset apply to the whole block (left fragments + anchor + right fragments)
                if a["reference"] == "bof":
                    inside = b_start >= base + lo_off and (hi_off is None or b_start <= base + hi_off)
                else:
                    inside = base - b_end >= lo_off and (hi_off is None or base - b_end <= hi_off)
                if inside:
                    return (b_start, b_end), sum(p[2] for p in parts)
            tries += 1
            if tries >= self.max_anchor_tries:
                break
            pos = start + 1
        self.failed.add(sig_id)
        return None

    def _chain(self, data, p, groups, i, memo):
        """Walk a fragment chain starting at position p (just after the anchor, or just before it in reversed
        data). Returns the end position of the whole chain or None. Each group allows a gap of lo..hi bytes and
        then one of its alternatives; all candidate positions are tried shortest gap first, like a lazy regex,
        but every (group, position) state is evaluated only once - so no exponential backtracking."""
        if i == len(groups):
            return p
        key = (i, p)
        if key in memo:
            return memo[key]
        if self._spent > self.max_fragment_scan:                  # over budget: give up (caller reports it)
            return None
        res, n = None, len(data)
        for lo, hi, rx, bmax in groups[i]:
            first, last = p + lo, p + hi
            if first > n:
                continue
            stop = n if bmax is None else min(n, last + bmax)
            self._spent += max(stop - first, 0)
            for m in rx.finditer(data, first, stop):
                if m.start() > last:
                    break
                res = self._chain(data, m.end(1), groups, i + 1, memo)
                if res is not None:
                    break
            if res is not None:
                break
        memo[key] = res
        return res

    def _fragments_ok(self, data, a, fragments, start, end, floor=0, memo=None):
        """Check the fragments for one anchor occurrence. Returns [(from, to, bits)] or None.
        floor: earliest allowed block start (BOF: base + SubSeqMinOffset); left fragments must not start before it.
        Every fragment adds the bytes it may examine to self._spent (see max_fragment_scan).
        memo: chain results of right fragments, valid for the same data (shared across anchor occurrences)."""
        parts = [(start, end, a["score"])]
        if memo is None:
            memo = {}
        for f in fragments:
            if f["source"] == "right":
                if f["groups"] is not None:
                    e = self._chain(data, end, f["groups"], 0, memo.setdefault(id(f), {}))
                    if e is None:
                        return None
                    parts.append((end, e, f["score"]))
                    continue
                m = f["rx"].match(data, end)
                if not m:
                    return None
                parts.append((end, m.end(), f["score"]))
            else:
                if f["max"] == f["min"]:                          # fixed width: exact position
                    p = start - f["max"]
                    m = f["rx"].match(data, p, start) if p >= max(floor, 0) else None
                    s0 = p
                    if not m:
                        return None
                elif f["groups"] is not None:                     # variable width: walk leftwards from the anchor
                    w0 = max(floor, 0 if f["max"] is None else start - f["max"], start - self.max_left_window)
                    self._spent += max(start - w0, 0)
                    e = self._chain(data[w0:start][::-1], 0, f["groups"], 0, {})
                    if e is None:
                        return None
                    s0 = start - e
                else:
                    w0 = max(floor, 0 if f["max"] is None else start - f["max"])
                    m = f["rx"].search(data, w0, start)           # \\Z acts at endpos
                    if not m:
                        return None
                    s0 = m.start()
                parts.append((s0, start, f["score"]))
        return parts
