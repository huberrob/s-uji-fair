"""One trie index over the anchor literals of all sources (+ an "always" set for signatures that cannot be indexed)."""
from __future__ import annotations

import re



class TrieNode:
    __slots__ = ("kids", "ids")

    def __init__(self):
        self.kids = {}
        self.ids = []


class AnchorIndex:
    """Filter over anchor literals. Returns candidates that are then checked completely.
      bof_fixed   fixed anchor start            -> one trie per offset
      bof_window  anchor start in [lo, hi]      -> one trie, window bounds at the terminal node
      eof_fixed   distance anchor end -> end of file (one entry per distance of a narrow window), reversed patterns
      always      not indexable (unbounded, window too wide, regex without literal)"""
    MAX_WINDOW_END = 4096          # BOF windows that end further back are not indexed
    STRIP = re.compile(rb"(?:\xef\xbb\xbf)?[ \t\r\n]*")
    MAX_EOF_WINDOW = 64            # EOF windows up to this width are indexed (one entry per distance from the end)

    def __init__(self):
        self.bof_fixed, self.eof_fixed = {}, {}
        self.bof_window, self.bof_window_max = TrieNode(), 0
        self.strip = TrieNode()                      # beginnings after BOM and white space (see candidates)
        self.always = set()
        self._wfilter, self._wcount = None, 0       # see _window_filter

    @staticmethod
    def _insert(root, pattern, payload):
        node = root
        for b in pattern:
            node = node.kids.setdefault(b, TrieNode())
        node.ids.append(payload)

    def add(self, ref, pattern, sig_id, lo, hi):
        """True if indexed. Otherwise the caller has to put the signature into `always`."""
        if not pattern or hi is None:
            return False
        if ref == "strip":
            self._insert(self.strip, pattern, sig_id)
        elif ref == "bof":
            if lo == hi:
                self._insert(self.bof_fixed.setdefault(lo, TrieNode()), pattern, sig_id)
            elif hi <= self.MAX_WINDOW_END:
                self._insert(self.bof_window, pattern, (sig_id, lo, hi))
                self.bof_window_max = max(self.bof_window_max, hi)
                self._wcount += 1
            else:
                return False
        else:
            if hi - lo > self.MAX_EOF_WINDOW:
                return False
            for dist in range(lo, hi + 1):                # distance of the anchor end from the end of the file
                self._insert(self.eof_fixed.setdefault(dist, TrieNode()), pattern[::-1], sig_id)
        return True

    @staticmethod
    def _max_hi(node):
        """Largest window end of all patterns at or below `node`."""
        best = max((hi for _sid, _lo, hi in node.ids), default=-1)
        for kid in node.kids.values():
            best = max(best, AnchorIndex._max_hi(kid))
        return best

    HEAVY_HITS = 24                # a single-byte window pattern with this many occurrences switches to two-byte search

    def _window_prefixes(self):
        """(singles, prefixes, mixed) of the window patterns, searched with bytes.find (C speed) instead of one trie
        lookup per position of the first 4 KiB in Python. Rebuilt when patterns were added.
        singles:  [(byte, sig_id, lo, hi)]  one-byte patterns without longer ones: found if the byte occurs in [lo, hi].
        prefixes: [(two bytes, last start position, trie node after both)]  start of every longer pattern whose first
                  byte is not a pattern itself; searched only up to the largest window end of the patterns below it.
        mixed:    [(byte, last, node, [prefixes of its children])]  first bytes that are a pattern AND start longer
                  ones (such as "<"). Every occurrence is walked in the trie, but a byte that occurs very often (markup)
                  switches after HEAVY_HITS occurrences to the two-byte search of its children."""
        if self._wfilter is None or self._wfilter[0] != self._wcount:
            singles, prefixes, mixed = [], [], []
            for b, node in sorted(self.bof_window.kids.items()):
                subs = [(bytes([b, k]), self._max_hi(kid), kid) for k, kid in sorted(node.kids.items())]
                if not node.ids:
                    prefixes.extend(subs)
                elif not node.kids:
                    singles.extend((bytes([b]), sid, lo, hi) for sid, lo, hi in node.ids)
                else:
                    mixed.append((bytes([b]), self._max_hi(node), node, subs))
            self._wfilter = (self._wcount, (singles, prefixes, mixed))
        return self._wfilter[1]

    @staticmethod
    def _walk_prefix(data, n, prefix, end, kid, start, out):
        """All occurrences of a two-byte prefix from `start` on: walk the trie below it, collect sig ids."""
        pos = data.find(prefix, start, end)
        while pos >= 0:
            node, i = kid, pos + 2
            while True:
                for sid, lo, hi in node.ids:
                    if lo <= pos <= hi:
                        out.add(sid)
                if i >= n:
                    break
                node = node.kids.get(data[i])
                if node is None:
                    break
                i += 1
            pos = data.find(prefix, pos + 1, end)

    def candidates(self, data, include_always=False):
        n, out = len(data), (set(self.always) if include_always else set())
        for off, root in self.bof_fixed.items():
            node, i = root, off
            while i < n:
                node = node.kids.get(data[i])
                if node is None:
                    break
                if node.ids:
                    out.update(node.ids)
                i += 1
        for dist, root in self.eof_fixed.items():
            node, i = root, n - dist - 1
            while i >= 0:
                node = node.kids.get(data[i])
                if node is None:
                    break
                if node.ids:
                    out.update(node.ids)
                i -= 1
        singles, prefixes, mixed = self._window_prefixes()
        for byte, sid, lo, hi in singles:
            if data.find(byte, lo, min(n, hi + 1)) >= 0:
                out.add(sid)
        for prefix, last, kid in prefixes:
            end = min(n, last + 2)                                 # the prefix must START at <= last
            pos = data.find(prefix, 0, end)
            while pos >= 0:
                node, i = kid, pos + 2
                while True:
                    for sid, lo, hi in node.ids:
                        if lo <= pos <= hi:
                            out.add(sid)
                    if i >= n:
                        break
                    node = node.kids.get(data[i])
                    if node is None:
                        break
                    i += 1
                pos = data.find(prefix, pos + 1, end)
        for byte, last, root, subs in mixed:
            end, hits = min(n, last + 1), 0
            pos = data.find(byte, 0, end)
            while pos >= 0:
                node, i = root, pos + 1
                while True:
                    for sid, lo, hi in node.ids:
                        if lo <= pos <= hi:
                            out.add(sid)
                    if i >= n:
                        break
                    node = node.kids.get(data[i])
                    if node is None:
                        break
                    i += 1
                hits += 1
                if hits >= self.HEAVY_HITS:                        # frequent byte: the rest through its children
                    for sid, lo, hi in root.ids:
                        if data.find(byte, max(lo, pos + 1), min(n, hi + 1)) >= 0:
                            out.add(sid)
                    for prefix, last2, kid in subs:
                        self._walk_prefix(data, n, prefix, min(n, last2 + 2), kid, pos + 1, out)
                    break
                pos = data.find(byte, pos + 1, end)
        return out

    def strip_candidates(self, data):
        """Signatures that start after an optional BOM and white space (JSON, XML, text formats). Kept apart from
        candidates(): the matcher checks them in the "always" stage (best score first, pruned), as before."""
        out, n = set(), len(data)
        if self.strip.kids and n:
            node, i = self.strip, self.STRIP.match(data).end()      # once per file: offset after BOM and white space
            while i < n:
                node = node.kids.get(data[i])
                if node is None:
                    break
                if node.ids:
                    out.update(node.ids)
                i += 1
        return out

    @staticmethod
    def _count(node):
        return len(node.ids) + sum(AnchorIndex._count(k) for k in node.kids.values())

    def stats(self):
        return {"bof_fixed_offsets": len(self.bof_fixed), "eof_fixed_offsets": len(self.eof_fixed),
                "bof_window_max": self.bof_window_max, "strip": self._count(self.strip), "always": len(self.always)}
