"""FileMatcher: loads all importers into one index; stages, priority, fallbacks, public API."""
from __future__ import annotations

import copy
import io
import lzma
import os
import pickle
import json
import re
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
import zlib
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from ..containers import compression_of, content_name, open_stream
from .container import ContainerHelper, SparseFile
from .importers.droid import DroidImporter
from .importers.tika import TikaImporter
from .index import AnchorIndex
from .sequence import SequenceMatcher
from .updater import SignatureUpdater
from ..util import Mime, Util

def code_stamp():
    """Size and modification time of all modules of the package (s_uji and its sub packages): part of the cache key."""
    folder = Path(__file__).parent.parent
    return tuple((p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in sorted(folder.rglob("*.py")))


# Taken once, when the package is imported: it describes the code that is running. Taken later, a file edited in the
# meantime would give the stamp of code that is not loaded, and a cache written under it would be trusted wrongly.
CODE_STAMP = code_stamp()

# FileMatcher.cached(): matchers loaded in this process, {argument key: (cache key, matcher)}
_LOADED = {}
_LOADED_LOCK = threading.Lock()


def _path_key(p):
    """Hashable form of a path argument (None, str, PathLike or a list/tuple of them)."""
    if p is None:
        return None
    if isinstance(p, (list, tuple)):
        return tuple(_path_key(x) for x in p)
    return os.path.abspath(os.fspath(p))


class FileMatcher:
    # DROID PUIDs and the Tika types of the same container formats: the DROID ZIP signature needs the directory at
    # the end of the file, so for a truncated ZIP (download limit, head only) only Tika's application/zip matches
    CONTAINER_PUIDS = {"x-fmt/263": "zip", "x-fmt/266": "gzip", "x-fmt/265": "tar", "fmt/111": "ole2",
                       "fmt/189": "zip",
                       "application/zip": "zip", "application/gzip": "gzip", "application/x-gzip": "gzip",
                       "application/x-tar": "tar", "application/x-gtar": "tar", "application/x-ustar": "tar",
                       "application/x-tika-msoffice": "ole2",
                       "fmt/484": "7z", "application/x-7z-compressed": "7z",
                       "x-fmt/268": "bzip2", "application/x-bzip2": "bzip2", "application/x-bzip": "bzip2",
                       "fmt/1098": "xz", "application/x-xz": "xz"}
    APPLY_DROID_PRIORITY = True       # False: only the score decides (ignore HasPriorityOverFileFormatID)
    SUPERSEDE_PARENTS = frozenset({"application/pdf", "image/jp2"})        # GeoPDF / Illustrator supersede the plain PDF match
    READ_CAP = 256 * 1024             # identify_file: at most this much of the head / tail is read
    SKIP_STAGE2_ON_SPECIFIC = False   # True: skip the "always" stage once a DROID "Specific" match exists
    PRUNE_STAGE2 = True              # True: "always" signatures are checked best score first and the stage stops as soon
                                      # as the rest cannot reach the best score found so far: the top-1 stays the same,
                                      # but weaker matches (ranks 2..n) of that stage are no longer reported
    SLOW_CHECK_SECONDS = 0.5          # a signature check slower than this is recorded in self.slow_checks
    XML_ROOT_SCAN = 64 * 1024         # this many bytes are searched for the root element
    XML_ROOT_CHECK_NAMESPACE = True   # True: check the namespace like Tika; False: only the element name counts

    # Root element of an XML file without a parser: skips BOM, whitespace, <?...?>, <!--...-->, <!DOCTYPE ...>
    XML_ROOT = re.compile(rb"""\A(?:\xef\xbb\xbf)?\s*
        (?:<\?(?:(?!\?>).)*\?>\s* | <!--(?:(?!-->).)*-->\s*
           | <!DOCTYPE(?:[^\[>"']|"[^"]*"|'[^']*'|\[(?:[^\]"']|"[^"]*"|'[^']*')*\])*>\s*)*
        <(?:(?P<prefix>[A-Za-z_][\w.\-]*):)?(?P<local>[A-Za-z_][\w.\-]*)
        (?P<attrs>(?:[^>"']|"[^"]*"|'[^']*')*)""", re.S | re.X)
    BINARY_BYTE = re.compile(rb"[\x00-\x08\x0b\x0e-\x1a\x1c-\x1f]")      # WHATWG MIME Sniffing: binary bytes
    LEADING_WS = re.compile(rb"[\t\n\r ]*")
    BOMS = (b"\xef\xbb\xbf", b"\xfe\xff", b"\xff\xfe")

    @staticmethod
    def resolve_paths(droid_path=None, container_path=None, tika_path=None, sources=None, signatures=None):
        """Explicit paths win; missing ones come from the signature folder (see Util.signature_root).
        sources: None = everything found ("droid" + one source per sub folder), else a list of names.
        Returns (sources tuple, droid file, container file, {source: [XML files]})."""
        folders = {}
        if sources is None or "droid" in sources or "tika" in sources:        # fetch missing DROID / Tika files (see updater.py)
            SignatureUpdater.ensure(signatures, droid=not droid_path and (sources is None or "droid" in sources),
                                    tika=not tika_path and (sources is None or "tika" in sources))
        try:
            folders = Util.mime_folders(signatures)
        except FileNotFoundError:
            if sources is None and not (droid_path or tika_path):
                raise
        if tika_path:                                     # explicit files = the source "tika"
            folders = {"tika": Util.xml_files(tika_path), **{k: v for k, v in folders.items() if k != "tika"}}
        if sources is None:
            sources = (("droid",) if droid_path or Util.droid_available(signatures) else ()) + tuple(folders)
        sources = tuple(sources)
        unknown = [x for x in sources if x != "droid" and x not in folders]
        if unknown:
            raise ValueError(f"unknown source {unknown}; available: droid, {', '.join(folders) or '-'}")
        if "droid" in sources:
            if not droid_path:
                droid_path, found_container = Util.droid_files(signatures)
                container_path = container_path or found_container
                if not isinstance(container_path, (list, tuple)):
                    container_path = ([container_path] if container_path else []) + Util.droid_extra_containers(signatures)
                container_path = container_path or None
            elif not container_path and signatures:
                container_path = Util.droid_files(signatures)[1]
        return sources, droid_path, container_path, {k: v for k, v in folders.items() if k in sources}

    def __init__(self, droid_path=None, container_path=None, tika_path=None, sources=None, signatures=None):
        """signatures: signature folder (default: ./signatures or next to this file) with the sub folders
        droid/ and any number of folders with MIME XML files in Tika format (tika/, chemical/, qgis/, ...).
        Every sub folder is a source of its own (result["source"], sources=[...] selects them); sources=None loads all.
        droid_path / container_path / tika_path (file, folder or list; = source "tika") override single parts."""
        sources, droid_path, container_path, mime_sets = self.resolve_paths(droid_path, container_path, tika_path,
                                                                            sources, signatures)
        self.sources = sources
        self.index = AnchorIndex()                       # ONE index for all sources
        self.file_signatures, self.container_signatures = {}, {}
        self.formats, self.container_index, self.mime_index = {}, {}, {}
        self.importers, self.ext_index, self.xml_roots = {}, {}, {}
        self.glob_exts, self.glob_names = {}, {}              # extension/file name globs of the Tika-style sources
        self.slow_checks = []                            # (file, signature id, puid, seconds) of slow checks
        self.sequences = SequenceMatcher()               # sequence checking, shared by files and containers
        self.container_helper = ContainerHelper(self.sequences, self.container_signatures, self.container_index)
        for src in sources:
            if src == "droid":
                self._attach(DroidImporter(index=self.index, path=droid_path, container_path=container_path))
            else:
                self._attach(TikaImporter(index=self.index, path=mime_sets[src], source=src))
        self._assign_categories(droid_path if "droid" in sources else None)

    # PRONOM "formatTypes" (Dataset, Image (Raster), Text (Mark-up) ...): file pronom_format_types.json (PUID -> type,
    # generated from github.com/nationalarchives/pronom) next to the DROID signature file; for the other sources the
    # top level of the MIME type (image/..., text/..., chemical/...) or the category of a DROID format with the same MIME.
    MIME_CATEGORY = {"image": "Image", "audio": "Audio", "video": "Video", "model": "Model", "font": "Font",
                     "text": "Text", "chemical": "Dataset"}

    def _assign_categories(self, droid_path):
        """f["category"]: list of types, e.g. ["Image"] or ["Image", "Dataset"] (None if unknown)."""
        types = {}
        try:
            if droid_path:
                with open(Path(str(droid_path)).parent / "pronom_format_types.json", encoding="utf-8") as fh:
                    types = json.load(fh)
        except (OSError, ValueError):
            types = {}
        by_mime = {}
        for fid, f in self.formats.items():
            cat = types.get(fid)
            cat = [cat] if isinstance(cat, str) else cat
            f["category"] = cat or None
            if cat:
                for m in f.get("mime") or ():
                    by_mime.setdefault(m.split(";")[0].lower(), cat)
        for fid, f in self.formats.items():
            if f.get("category"):
                continue
            for m in (f.get("mime") or []) + [fid]:
                m = m.split(";")[0].lower()
                if m in by_mime:
                    f["category"] = list(by_mime[m])
                    break
                top = self.MIME_CATEGORY.get(m.split("/")[0]) if "/" in m else None
                if top:
                    f["category"] = [top]
                    break

    CACHE_VERSION = 4                 # raise when the pickled state changes without a change of this file

    @classmethod
    def cached(cls, droid_path=None, container_path=None, tika_path=None, sources=None, cache_path=None,
               signatures=None, recheck=False):
        """Like FileMatcher(...), but loaded only once per process and kept in a pickle file between processes.

        In this process: the first call with given arguments loads the matcher, every further call with the same
        arguments returns a copy of it at once (microseconds). Each call gets a matcher of its own: settings
        (MAX_SCAN, ...), slow_checks and the state of the sequence checking are not shared; signatures and index are
        shared and only read. recheck=True looks at the signature files again and reloads if they changed (for a long
        running process whose signature folder is updated).
        Between processes: the parsed signatures and the index are kept in a pickle file; loading drops from parsing
        the XML (about 0.5 - 1.8 s) to unpickling (about 0.1 s; signature regexes are compiled on first use). The
        cache is used only if the signature files and the program files are unchanged (size + modification time) and
        the Python version is the same; otherwise it is rebuilt. A cache that cannot be read or written is ignored.
        Only open caches you wrote yourself (pickle). Settings made on the instance are NOT cached; set them after
        loading.
        cache_path: default = "<repository>/cache/<sources>.s_uji.cache (see Util.cache_dir)" (all.s_uji.cache for sources=None,
        else the names joined with _); with explicit file paths: next to the first signature file."""
        try:
            root = Util.signature_root(signatures)        # also follows Util.SIGNATURES_DIR / S_UJI_SIGNATURES
        except FileNotFoundError:
            root = None
        args = (cls, _path_key(droid_path), _path_key(container_path), _path_key(tika_path),
                None if sources is None else tuple(sources), _path_key(cache_path), root)
        with _LOADED_LOCK:                                 # threads that start together load only once
            loaded = _LOADED.get(args)
            if loaded is None or recheck:
                loaded = _LOADED[args] = cls._load_cached(droid_path, container_path, tika_path, sources, cache_path,
                                                          signatures, loaded)
        return loaded[1]._clone()

    @classmethod
    def _load_cached(cls, droid_path, container_path, tika_path, sources, cache_path, signatures, loaded=None):
        """(cache key, matcher) from the pickle file, or built and written to it. loaded: what this process has
        already; it is kept if its key is still valid."""
        all_sources = sources is None
        default_layout = signatures is not None or not (droid_path or container_path or tika_path)
        sources, droid_path, container_path, mime_sets = cls.resolve_paths(droid_path, container_path, tika_path,
                                                                           sources, signatures)
        cont_files = [container_path] if isinstance(container_path, (str, os.PathLike)) else list(container_path or [])
        paths = ([str(droid_path)] + [str(c) for c in cont_files]) if "droid" in sources else []
        for files in mime_sets.values():
            paths.extend(files)
        if "droid" in sources and droid_path:
            side = Path(str(droid_path)).parent / "pronom_format_types.json"
            if side.exists():
                paths.append(str(side))
        tag = "all" if all_sources else "_".join(sources)

        def stamp(f):
            st = os.stat(f)
            return (os.path.abspath(f), st.st_size, st.st_mtime_ns)

        try:
            key = (cls.CACHE_VERSION, sys.version_info[:3], sources, CODE_STAMP, *map(stamp, paths))
        except OSError:
            return None, cls(droid_path, container_path, tika_path, sources, signatures)._warm()
        if loaded is not None and loaded[0] == key:
            return loaded
        if not cache_path:
            cache_path = (os.path.join(Util.cache_dir(signatures), tag + ".s_uji.cache")
                          if default_layout else f"{paths[0]}.{tag}.s_uji.cache")
        try:
            with open(cache_path, "rb") as f:
                if pickle.load(f) == key:
                    state = pickle.load(f)
                    fm = cls.__new__(cls)
                    fm.__dict__.update(state)
                    return key, fm._warm()
        except Exception:                                  # missing, older, damaged or incompatible cache
            pass
        fm = cls(droid_path, container_path, tika_path, sources, signatures)
        try:
            tmp = f"{cache_path}.{os.getpid()}.tmp"
            limit = sys.getrecursionlimit()
            sys.setrecursionlimit(max(limit, 20000))        # deep tries
            try:
                with open(tmp, "wb") as f:
                    pickle.dump(key, f, protocol=5)
                    pickle.dump(fm.__dict__, f, protocol=5)
            finally:
                sys.setrecursionlimit(limit)
            os.replace(tmp, cache_path)                     # atomic: parallel starts never see half a file
        except Exception:
            pass
        return key, fm._warm()

    def _warm(self):
        """Fill the lazy caches once on the matcher that cached() keeps, so that its copies share them instead of
        each building its own (not pickled: done after loading)."""
        self._extents = self.extents()
        self._always_by_score()
        self.__dict__.setdefault("_ext_sets", {})
        self.container_helper.content_extents()
        return self

    def _clone(self):
        """A matcher of its own over the same signatures, formats and index (shared; only read once loaded): what
        changes while files are checked, or what a caller may set, is new."""
        fm = copy.copy(self)
        s, ch = self.sequences, self.container_helper
        fm.sequences = SequenceMatcher(s.max_scan, s.max_anchor_tries, s.max_left_window, s.max_fragment_scan)
        fm.container_helper = ContainerHelper(fm.sequences, self.container_signatures, self.container_index,
                                              ch.ole2_strict)
        fm.container_helper._extents, fm.container_helper._extents_for = ch._extents, ch._extents_for
        fm.slow_checks, fm.read_errors = [], {}
        return fm

    # Settings of the sequence checking (accessible through the matcher)
    @property
    def MAX_SCAN(self):
        return self.sequences.max_scan

    @MAX_SCAN.setter
    def MAX_SCAN(self, v):
        self.sequences.max_scan = v

    @property
    def MAX_ANCHOR_TRIES(self):
        return self.sequences.max_anchor_tries

    @MAX_ANCHOR_TRIES.setter
    def MAX_ANCHOR_TRIES(self, v):
        self.sequences.max_anchor_tries = v

    def _attach(self, imp):
        """Take over signatures, formats and container index of an importer (the index is already shared)."""
        self.importers[imp.source] = imp
        self.file_signatures.update(imp.file_signatures)
        self.container_signatures.update(imp.container_signatures)
        for fid, f in imp.formats.items():            # same MIME type in several sources: merge, first name/source wins
            old = self.formats.get(fid)
            if old is None:
                self.formats[fid] = f
                continue
            if old.get("name") == fid and f.get("name") not in (None, fid):
                old["name"] = f["name"]               # earlier source only knew the bare MIME type: take the real name
            for key in ("extensions", "aliases", "parents", "files"):
                old[key] = list(old.get(key, ())) + [x for x in f.get(key, ()) if x not in old.get(key, ())]
            old["all_mimes"] = sorted(set(old["all_mimes"]) | set(f["all_mimes"]))
            old.setdefault("sources", [old["source"]]).append(f["source"])
        for k, v in imp.container_index.items():
            self.container_index.setdefault(k, set()).update(v)
        for k, v in imp.mime_index.items():
            self.mime_index.setdefault(k, set()).update(v)
        for k, v in imp.xml_roots.items():
            self.xml_roots.setdefault(k, []).extend(v)
        for k, v in getattr(imp, "glob_exts", {}).items():
            self.glob_exts.setdefault(k, []).extend(v)
        for k, v in getattr(imp, "glob_names", {}).items():
            self.glob_names.setdefault(k, []).extend(v)
        if imp.source == "droid":
            # Like DROID: identification by file extension alone only for formats WITHOUT an entry in the binary
            # signature file (txt, csv, log; also container-only formats such as x-fmt/45). If a format has a binary
            # signature (xml, html, exe ...) and it does not match, the file stays unknown.
            for puid, f in imp.formats.items():
                if f.get("has_signature"):
                    continue
                for e in f["extensions"]:
                    self.ext_index.setdefault(e.lower(), []).append(puid)

    def canonical(self, mime):
        """MIME spelling/alias -> format ids across all sources (PUIDs and Tika types)."""
        key = mime.strip().lower()
        for v in [key] + sorted(Mime.variants(key)):
            if v in self.mime_index:
                return sorted(self.mime_index[v])
        return []

    def report(self):
        return {"index": self.index.stats(), **{k: v.report() for k, v in self.importers.items()}}

    # --- Helpers ----------------------------------------------------------
    @staticmethod
    def _looks_like_text(data, sniff_len=512):
        if not data:
            return False
        if bytes(data[:3]).startswith(FileMatcher.BOMS):   # UTF-16 contains null bytes and would count as binary
            return True
        start = FileMatcher.LEADING_WS.match(data).end()
        return FileMatcher.BINARY_BYTE.search(data[start:start + sniff_len]) is None

    def _handle_container(self, main_puid, data, filename=None, path=None, partial=None):
        """Open the container and check the container signatures. path: if known, the handler reads from the file
        itself (data may be head+tail only). partial=(head_len, size): data is head + tail of a file of `size` bytes
        (no path): the container is read through a SparseFile. Returns (container matches, contents)."""
        ctype = self.CONTAINER_PUIDS.get(main_puid)
        if not ctype:
            return [], []
        if path:
            source = path
        elif partial and partial[1] > len(data) >= partial[0]:
            source = SparseFile(data[:partial[0]], data[partial[0]:], partial[1])
        else:
            source = io.BytesIO(data)
        packed = self.container_helper.unpack(source, ctype, wanted=self.container_index)
        matches = [self._result(filename, puid, bits, cid, "droid", "container")
                   for cid, puid, bits in self.container_helper.identify(packed, ctype)]
        if self.container_helper.issues:                          # container damaged but readable
            for m in matches:
                m["note"] = "Container damaged: " + "; ".join(self.container_helper.issues[:3])
        content = []
        if not matches and ctype in ("zip", "gzip", "tar", "bzip2", "xz"):   # generic container: identify each entry
            src = source
            kids = self.container_helper.zip_children(src, skip=self.container_index) if ctype == "zip" \
                else self.container_helper.stream_children(src, ctype, filename)
            for name, cdata, *entry_size in kids:
                if cdata is None:                                 # not read (unknown part of the file): by extension
                    child = self._extension_matches(name, Path(name).name) or [
                        {"file": Path(name).name, "name": "UNKNOWN", "puid": None, "mime": "application/octet-stream",
                         "category": None, "score": 0, "sigid": None, "source": None, "method": "none"}]
                    for c in child:
                        c["note"] = "not read (only the beginning and the end of the file are known)"
                else:
                    child = self._match_list(cdata, name, None, target="file")
                if child:
                    if entry_size and entry_size[0] is not None:
                        child[0]["entry_size"] = entry_size[0]     # uncompressed size given by the container
                    content.append(child[0])
        return matches, content

    def _xml_root_matches(self, data, result_name):
        """Tika root-XML without an XML parser: element name (+ namespace) -> MIME types. Score: 8 bits per character of the element name (+ of the namespace, if the entry names one)."""
        m = self.XML_ROOT.match(data, 0, self.XML_ROOT_SCAN)
        if not m:
            return []
        local = m.group("local").decode("ascii", "replace")
        ns = None
        if self.XML_ROOT_CHECK_NAMESPACE:                         # xmlns / xmlns:prefix in the start tag of the root
            prefix = m.group("prefix")
            decl = (b"xmlns:" + re.escape(prefix)) if prefix else b"xmlns"
            nm = re.search(rb"\s" + decl + rb"""\s*=\s*(?:"([^"]*)"|'([^']*)')""", m.group("attrs"))
            ns = (nm.group(1) if nm.group(1) is not None else nm.group(2)).decode("utf-8", "replace") if nm else ""
        seen, out = set(), []
        for mime, want in self.xml_roots.get(local, ()):
            if self.XML_ROOT_CHECK_NAMESPACE and want is not None and want != ns:
                continue                                          # Tika: if a namespace is given, it must match
            if mime not in seen and mime in self.formats:
                seen.add(mime)
                bits = 8.0 * len(local) + (8.0 * len(want) if want else 0.0)    # a matching namespace is evidence too
                out.append(self._result(result_name, mime, bits, None, self.formats[mime]["source"], "xml-root"))
        return out

    def _result(self, result_name, puid, score, sig_id, source, method):
        fmt = self.formats[puid]
        mime_version = ""
        if fmt.get("mime"):
            mime_version = fmt["mime"][0]
            if fmt.get("version"):
                mime_version += "; version=" + fmt["version"]
        return {"file": result_name, "name": fmt.get("name"), "puid": puid, "mime": mime_version,
                "category": fmt.get("category"), "score": score, "sigid": sig_id, "source": source, "method": method}

    def _check(self, data, sig_id, lookup, result_name, cache, matches):
        signature = lookup.get(sig_id)
        if not signature or not signature["sequences"]:
            return
        score = self.sequences.signature_bits(data, signature, cache)
        if score is not None:
            matches.append(self._result(result_name, signature["puid"], score, sig_id,
                                        signature.get("source"), "signature"))

    # --- Partial reading: head and tail only -----------------------------------
    def extents(self):
        """(head, tail): how many bytes from the start / before the end of a file can be checked at all.
        Computed from all signatures; anything beyond READ_CAP (also unbounded windows) is cut off."""
        cap = self.READ_CAP
        head = tail = 512                                  # 512: text heuristic
        for sig in self.file_signatures.values():
            tot = {"bof": 0, "eof": 0}
            for q in sig["sequences"]:
                a, ref = q["anchor"], q["reference"]
                mx = a["max_offset"]
                frag = a["left_max"] + a["right_max"] if None not in (a["left_max"], a["right_max"]) else None
                if mx is None or frag is None or tot[ref] is None:
                    tot[ref] = None
                else:
                    tot[ref] += mx + frag + a["length"]
                t = tot[ref] if tot[ref] is not None else cap
                if cap is not None:
                    t = min(t, cap)
                if ref == "bof":
                    head = max(head, t)
                else:
                    tail = max(tail, t)
        return head, tail

    def read_file(self, path, head=None, tail=None):
        """Read only the head and tail of a file and join them (small files: complete).
        BOF offsets stay correct (head in front), EOF distances too (tail at the back)."""
        return self.read_file_sized(path, head, tail)[0]

    def read_file_sized(self, path, head=None, tail=None):
        """Like read_file(), returns (data, size of the whole file in bytes)."""
        if head is None or tail is None:
            head, tail = self._extents = getattr(self, "_extents", None) or self.extents()
        # buffering=0: no Python buffer (it would read 8 KiB+ extra per access); the size comes from fstat on the
        # open handle (no seek, no second path access -> expensive on Windows/antivirus).
        with open(path, "rb", buffering=0) as fh:
            size = os.fstat(fh.fileno()).st_size
            if size <= head + tail:
                return fh.read(), size                     # small file: a single read
            h = fh.read(head)
            fh.seek(size - tail)
            return h + fh.read(tail), size

    def _list_file(self, path, **kw):
        """_match_list() based on read_file(). The container handler opens containers itself via `path`."""
        data, size = self.read_file_sized(path)
        return self._match_list(data, path, path=path, size=size, **kw)

    def _list_files(self, paths, workers=16, ahead=None, **kw):
        """Generator (path, matches) in the order of `paths`. Head and tail are prefetched in threads (file I/O
        releases the GIL; the latency of each open() - antivirus, cold cache - overlaps this way); matching runs in
        the main thread (the matcher is not thread-safe).
        ahead: at most this many files are held in memory at once (about head+tail bytes each).
        Unreadable file: matches = None, reason in self.read_errors[path]."""
        head, tail = self._extents = getattr(self, "_extents", None) or self.extents()   # once, before the threads
        ahead = ahead or workers * 4
        self.read_errors = {}
        paths = iter(paths)
        pending = deque()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            def fill():
                while len(pending) < ahead:
                    p = next(paths, None)
                    if p is None:
                        return
                    pending.append((p, pool.submit(self.read_file_sized, p, head, tail)))
            fill()
            while pending:
                path, fut = pending.popleft()
                fill()                                    # refill immediately while we match
                try:
                    data, size = fut.result()
                except OSError as e:
                    self.read_errors[path] = e
                    yield path, None
                    continue
                yield path, self._match_list(data, path, path=path, size=size, **kw)

    # --- Result record: filename, filesize, identifiers, details ---------------------
    PRONOM_URI = "https://www.nationalarchives.gov.uk/pronom/"
    # Legacy or unregistered MIME types (Tika, DROID, older custom names) -> the type registered at IANA.
    # identifiers[0] carries the registered type, the legacy name follows as second MIME identifier.
    # plain application/x-hdf is ambiguous (HDF4 and HDF5), so the PRONOM entry decides
    MIME_PREFERRED_BY_PUID = {"fmt/807": "application/vnd.hdfgroup.hdf5"}
    MIME_PREFERRED = {
        "application/x-sqlite3": "application/vnd.sqlite3",          # registered 2018, x-sqlite3 "must not be used"
        "application/x-hdf;version=5": "application/vnd.hdfgroup.hdf5",   # registered 2026-03-17
        "application/x-hdf5": "application/vnd.hdfgroup.hdf5",
        "application/x-parquet": "application/vnd.apache.parquet",   # registered 2024-02-14
        "application/x-grib": "application/grib",
        "application/wmo-grib2": "application/grib",
        "application/x-dbf": "application/vnd.dbf",
        "application/dbase": "application/vnd.dbf",
        "application/dbf": "application/vnd.dbf",
        "application/shx": "application/vnd.shx",
        "application/x-geopackage": "application/geopackage+sqlite3",
    }
    _PRONOM_RE = re.compile(r"^(?:x-)?fmt/\d+$")

    @classmethod
    def identifiers_of(cls, match):
        """Identifiers of one match as [{"value", "scheme", "uri"}]. identifiers[0] is the preferred MIME type
        (without parameters); a PRONOM PUID follows if the match has one."""
        if not match:
            return []
        out, puid, raw = [], match.get("puid"), (match.get("mime") or "").strip()
        if not raw and puid and "/" in puid and not cls._PRONOM_RE.match(puid) and not puid.startswith("custom/"):
            raw = puid                                         # custom container mappings name a MIME type as Puid
        mime = raw.split(";")[0].strip()
        preferred = (cls.MIME_PREFERRED_BY_PUID.get(puid) or cls.MIME_PREFERRED.get(re.sub(r"\s+", "", raw))
                     or cls.MIME_PREFERRED.get(mime) or mime)
        if preferred:
            out.append({"value": preferred, "scheme": "MIME", "uri": None})
        if mime and mime != preferred:                         # the legacy name stays available as second MIME identifier
            out.append({"value": mime, "scheme": "MIME", "uri": None})
        if puid and cls._PRONOM_RE.match(puid):
            out.append({"value": puid, "scheme": "PRONOM", "uri": cls.PRONOM_URI + puid})
        return out

    @classmethod
    def record(cls, matches, filename=None, size=None):
        """Result record of one file from the list returned by _match_list():
        {"filename", "filesize", "identifiers": [...], "details": [individual matches]}.
        identifiers[0] is the preferred MIME type of the best match; "format_name" is its name and "category" is the first (main) category of the best match, a string or None;
        "details" holds all matches without the "file"/"size"/"category" keys that moved to the top level."""
        matches = matches or []
        if matches:
            filename = matches[0].get("file", filename)
            size = matches[0].get("size", size)
        details = [{k: v for k, v in m.items() if k not in ("file", "size", "category")} for m in matches]
        return {"filename": (Path(filename).name if filename else None) or None, "filesize": size,
                "format_name": matches[0].get("name") if matches else None,
                "category": (matches[0].get("category") or [None])[0] if matches else None,
                "identifiers": cls.identifiers_of(matches[0] if matches else None), "details": details}

    def _with_fuji(self, rec):
        """Add the F-UJI file type of the best match after "category": fuji_key, level (the reasons it is listed),
        lifecycle, introduced, discipline (all None if not listed). Looked up by PUID, then the preferred MIME type,
        then the other MIME types of the format; never by extension."""
        from .fuji import fuji_fields

        best = rec["details"][0] if rec.get("details") else {}
        ids = [best.get("puid")] + [i["value"] for i in rec.get("identifiers", [])] + [best.get("mime")]
        for fid in list(ids):
            fmt = self.formats.get(fid) if fid else None
            if fmt:
                ids += list(fmt.get("all_mimes") or [])
        fields = fuji_fields([i for i in ids if i])
        out = {}
        for key, value in rec.items():
            out[key] = value
            if key == "category":
                out.update(fields)
        return out

    def identify(self, data, filename=None, **kw):
        """Identify `data` (bytes): result record {"filename", "filesize", "format_name", "category", "fuji_key", "level",
        "lifecycle", "introduced", "discipline", "identifiers", "details"}.
        size=N and head_len=H: `data` is the first H bytes of a file of N bytes joined with its last bytes (an upload
        cut to head + tail); containers (ZIP, OLE2) are then read through their directory at the end.
        Variables and text of the file: s_uji.extract (identify_and_extract, extract_content)."""
        return self._with_fuji(self.record(self._match_list(data, filename, **kw), filename, kw.get("size", len(data))))

    def identify_file(self, path, **kw):
        """Identify a file (head and tail are read, see read_file()): result record.
        Variables and text of the file: s_uji.extract (identify_and_extract_file)."""
        return self._with_fuji(self.record(self._list_file(path, **kw), path, None))

    def identify_files(self, paths, **kw):
        """Identify many files: generator (path, record), in the order of `paths`. Head and tail are prefetched in threads.
        Unreadable file: record None (reason in self.read_errors)."""
        for path, res in self._list_files(paths, **kw):
            yield path, (None if res is None else self._with_fuji(self.record(res, path, None)))

    # --- Contents of archives ---------------------------------------------------
    def identify_inner(self, path, max_entries=500, max_entry_bytes=64 << 20, depth=1, **kw):
        """Identify what is INSIDE an archive (ZIP, TAR incl. .tar.gz/.tgz/.tar.bz2/.tar.xz, and single-stream
        GZIP/BZIP2/XZ). Every member is unpacked into a temporary folder and run through identify_file(), so the
        results are the same as for a normal file. Returns a list of
            {"container": path, "entry": name inside the archive, "size": bytes or None, "truncated": bool,
             "result": record or None, "inner": [...] nested results (only when depth > 1)}.
        Members larger than max_entry_bytes are cut (head only, formats with a tail signature may be missed).
        Non-archives return []. The container itself is NOT identified here (use identify_file for that)."""
        out = []
        with tempfile.TemporaryDirectory(prefix="fm_inner_") as tmp:
            def emit(name, src_path, size, truncated):
                try:
                    result = self.identify_file(src_path, **kw)
                except OSError:
                    result = None
                rec = {"container": path, "entry": name, "size": size, "truncated": truncated, "result": result}
                if depth > 1 and result is not None:
                    rec["inner"] = self.identify_inner(src_path, max_entries, max_entry_bytes, depth - 1, **kw)
                    rec["inner"] = [dict(r, entry=name + "!/" + r["entry"]) for r in rec["inner"]]
                out.append(rec)
                try:
                    os.remove(src_path)
                except OSError:
                    pass

            def copy_limited(src, dst):
                n = 0
                with open(dst, "wb") as fh:
                    while n < max_entry_bytes:
                        chunk = src.read(min(1 << 20, max_entry_bytes - n))
                        if not chunk:
                            return n, False
                        fh.write(chunk)
                        n += len(chunk)
                    return n, bool(src.read(1))

            def safe(name, i):
                base = os.path.basename(name.replace("\\", "/").rstrip("/")) or f"entry{i}"
                return os.path.join(tmp, f"{i:05d}_{base}")

            try:
                if zipfile.is_zipfile(path):
                    with zipfile.ZipFile(path) as zf:
                        for i, zi in enumerate(zf.infolist()):
                            if zi.is_dir():
                                continue
                            if len(out) >= max_entries:
                                break
                            dst = safe(zi.filename, i)
                            try:
                                with zf.open(zi) as src:
                                    n, cut = copy_limited(src, dst)
                            except (RuntimeError, NotImplementedError, zipfile.BadZipFile, zlib.error, OSError):
                                out.append({"container": path, "entry": zi.filename, "size": zi.file_size,
                                            "truncated": False, "matches": None})   # encrypted / unsupported method
                                continue
                            emit(zi.filename, dst, zi.file_size, cut)
                    return out
                if tarfile.is_tarfile(path):
                    with tarfile.open(path, "r:*") as tf:
                        for i, ti in enumerate(tf):
                            if not ti.isfile():
                                continue
                            if len(out) >= max_entries:
                                break
                            dst = safe(ti.name, i)
                            src = tf.extractfile(ti)
                            n, cut = copy_limited(src, dst)
                            emit(ti.name, dst, ti.size, cut)
                    return out
                with open(path, "rb") as fh:
                    magic = fh.read(1024)
                kind = compression_of(magic)
                if kind:
                    base = os.path.basename(path)
                    name = content_name(magic, base, base + ".out")    # gzip FNAME, else without .gz/.bz2/.xz
                    dst = os.path.join(tmp, name)
                    try:
                        with open(path, "rb") as raw, open_stream(raw, kind) as src:
                            n, cut = copy_limited(src, dst)
                    except (OSError, EOFError, lzma.LZMAError, zlib.error):
                        return out
                    emit(name, dst, n if not cut else None, cut)
            except (OSError, tarfile.TarError, zipfile.BadZipFile, EOFError):
                pass
        return out

    # --- Public API -------------------------------------------------------------
    def _extension_matches(self, filename, result_name):
        """Formats without a binary signature that match the file extension (case-insensitive)."""
        ext = Path(filename).suffix.lower().lstrip(".") if filename else ""
        out = []
        for puid in self.ext_index.get(ext, ()):
            fmt = self.formats[puid]
            out.append({"file": result_name, "name": fmt.get("name"), "puid": puid,
                        "mime": (fmt.get("mime") or [""])[0], "category": fmt.get("category"), "score": 0, "sigid": None,
                        "source": "droid", "method": "extension"})
        return out

    EXT_BONUS_BITS = 24.0      # weak signature + matching file extension: this many bits are added to the score
    EXT_BONUS_MAX_SCORE = 200.0  # only signatures below this score count as weak (strong ones need no confirmation)

    @staticmethod
    def _file_ext(filename):
        return Path(filename).suffix.lower().lstrip(".") if filename else ""

    def _ext_bonus(self, puid, ext, score):
        """EXT_BONUS_BITS if the extension belongs to the format and the signature is weak, else 0."""
        if not ext or score >= self.EXT_BONUS_MAX_SCORE:
            return 0.0
        return self.EXT_BONUS_BITS if ext in self._exts_of(puid) else 0.0

    def _exts_of(self, puid):
        """Lower-case extensions of a format (cached)."""
        cache = self.__dict__.setdefault("_ext_sets", {})
        got = cache.get(puid)
        if got is None:
            got = cache[puid] = frozenset(e.lower() for e in (self.formats.get(puid, {}).get("extensions") or ()))
        return got

    def _has_specific_subformat(self, matches, container):
        """Another match descends (via "parents", transitively) from the container format, e.g. a DOCX or the Tika
        type application/x-tika-ooxml (parent application/zip) next to the ZIP match."""
        ancestors = {container["puid"], (container.get("mime") or "").split(";")[0]} - {"", None}
        for m in matches:
            if m is container:
                continue
            seen, todo = set(), list(self.formats.get(m["puid"], {}).get("parents") or ())
            while todo:
                parent = todo.pop()
                if parent in ancestors:
                    return True
                if parent not in seen:
                    seen.add(parent)
                    todo.extend(self.formats.get(parent, {}).get("parents") or ())
        return False

    def _drop_superseded_parents(self, matches):
        """A format that names a parent (<sub-class-of>, a MIME type or a PUID) and was found by its own signature or
        root element supersedes the parent: RDF/XML next to SBOL, mzML next to imzML. Generic types do not supersede."""
        parents = set()
        for m in matches:
            if m.get("method") in ("signature", "xml-root") and m["puid"] not in self.GENERIC_MIMES:
                parents.update(self.formats.get(m["puid"], {}).get("parents") or ())
        # only for XML formats (a MIME type ending in +xml) and for PUIDs: for binary formats the parent is often
        # the better answer (tar / gtar, FITS, BMP, DXF) and stays
        parents = {p for p in parents if p.endswith("+xml") or re.match(r"(?:x-)?fmt/\d+$", p)
                   or p in self.SUPERSEDE_PARENTS}
        parents.discard("application/xml")
        parents -= set(self.EXT_REFINE)                        # these are refined by extension later (HDF5 + .hal)
        if not parents:
            return matches
        return [m for m in matches
                if m["puid"] not in parents and (m.get("mime") or "").split(";")[0] not in parents]

    def _apply_extension_evidence(self, filename, matches):
        """Signature matches are checked against the file extension: a matching extension confirms a weak signature
        (score + EXT_BONUS_BITS, "ext": "match"); an extension the format does not list is marked "ext": "mismatch"
        (the score stays). Formats without any known extension and files without extension get no key."""
        ext = self._file_ext(filename)
        if not ext:
            return
        parents = {p for m in matches for p in (self.formats.get(m["puid"], {}).get("parents") or ())}
        for m in matches:
            if not m.get("sigid"):
                continue
            exts = self._exts_of(m["puid"])
            if not exts:
                continue
            bonus = self._ext_bonus(m["puid"], ext, m["score"])
            if m["puid"] in parents or m["puid"] in self.GENERIC_MIMES:
                bonus = 0.0                                    # a generic type / the parent of another match is not
                                                               # lifted over the more specific type by its extension
            if ext in exts:
                m["score"] += bonus
                m["ext"] = "match"
            else:
                m["ext"] = "mismatch"

    GLOB_RULE = True       # text file without any signature match: take the type from a unique extension / file name glob

    def _glob_matches(self, filename, data, result_name):
        """Fallback for text files that no signature recognised: a file name or extension that belongs to exactly one
        non-generic MIME type of the Tika-style sources (custom.xml, Tika, ...) identifies the type. Only for text
        (a binary file with a text extension stays unknown) and only if the glob is unambiguous."""
        if not self.GLOB_RULE or not filename or not self._looks_like_text(data):
            return []
        name = Path(filename).name.lower()
        cands = list(self.glob_names.get(name, ()))
        if not cands:
            cands = list(self.glob_exts.get(Path(name).suffix.lstrip("."), ())) if Path(name).suffix else []
        cands = sorted({m for m in cands if m in self.formats and m not in self.GENERIC_MIMES})
        if len(cands) != 1:
            return []
        mime = cands[0]
        fmt = self.formats[mime]
        return [{"file": result_name, "name": fmt.get("name"), "puid": mime, "mime": mime, "category": fmt.get("category"),
                 "score": 0, "sigid": None, "source": fmt.get("source"), "method": "extension-glob"}]

    # a generic container match plus a characteristic extension identifies the specific format
    # (HDF5 + *.hal = HAL: HAL has no byte-level specification, only the HDF5 layer is certain)
    EXT_REFINE = {"application/x-hdf": {"hal": "application/x-hal"},
                  "application/vnd.shp": {"shx": "application/vnd.shx"}}   # .shx has the same magic number as .shp

    def _refine_by_extension(self, filename, matches, result_name):
        if not filename or not matches:
            return matches
        table = self.EXT_REFINE.get(matches[0].get("mime"))
        mime = table.get(Path(filename).suffix.lstrip(".").lower()) if table else None
        if not mime or mime not in self.formats or any(m.get("mime") == mime for m in matches):
            return matches
        fmt = self.formats[mime]
        hit = {"file": result_name, "name": fmt.get("name"), "puid": mime, "mime": mime, "category": fmt.get("category"),
               "score": 0, "sigid": None, "source": fmt.get("source"), "method": "extension-refine"}
        return [hit] + matches

    def _always_by_score(self):
        """Signature ids of the "always" stage, highest score first (cached)."""
        cache = getattr(self, "_always_sorted", None)
        if cache is None or cache[0] != len(self.index.always):
            order = sorted((i for i in self.index.always if i in self.file_signatures),
                           key=lambda i: -self.file_signatures[i]["score"])
            cache = self._always_sorted = (len(self.index.always), order)
        return cache[1]

    @staticmethod
    def _rank(d):
        """Sort key: more bits first; on a tie DROID before Tika, then by PUID and signature id (deterministic, whatever
        the hash seed: several Tika signatures of one type can score the same)."""
        return (-d["score"], d.get("source") != "droid", str(d["puid"]), str(d.get("sigid")))

    MIME_FROM_OTHER_SOURCE = True                                # DROID format without MIME: take it from the best Tika match
    GENERIC_MIMES = frozenset({"application/octet-stream", "text/plain", "application/xml", "text/xml",
                               "application/zip", "application/x-tika-ooxml", "application/x-tika-msoffice"})

    def _fill_missing_mime(self, matches):
        """Many PRONOM formats have no MIME type. The first DROID match without one gets the MIME of the
        best-scoring Tika match of the same file - but only one that shares a file extension with the DROID format
        (Tika's magic can fire on related formats: a FoxPro project matches the dBase signature) and is not a generic
        type such as text/plain or application/xml. The
        entry is marked with "mime_from": the Tika type it was taken from, so it stays visible that it is borrowed."""
        target = next((m for m in matches if m.get("source") == "droid" and not m.get("mime")), None)
        if target is None:
            return
        exts = set(self.formats.get(target["puid"], {}).get("extensions", ()))
        donor = next((m for m in matches if m.get("source") not in (None, "droid") and m.get("mime")
                      and m["mime"].split(";")[0] not in self.GENERIC_MIMES
                      and exts & set(self.formats.get(m["puid"], {}).get("extensions", ()))), None)
        if donor:                                                # matches are sorted, so the first one scores best
            target["mime"] = donor["mime"].split(";")[0]
            target["mime_from"] = donor["puid"]

    def _match_list(self, data, filename=None, candidates=None, target="file", parent=None, text_fallback=True, path=None,
              size=None, head_len=None):
        """target: "file" or "container". Returns matches, best first (highest bits). Every match has "file" (name)
        and directly after it "size" (bytes of the whole file; size=None: from `path`, else len(data)).
        An empty file without extension match gives one record (method "empty") instead of an empty list."""
        partial = (head_len, size) if head_len is not None and size else None
        matches = self._match(data, filename, candidates, target, parent, text_fallback, path, partial)
        if size is None:
            size = len(data) if not path else self._file_size(path, len(data))
        return [self._with_size(m, size) for m in matches]

    @staticmethod
    def _file_size(path, default):
        try:
            return os.path.getsize(path)
        except (OSError, TypeError, ValueError):
            return default

    @staticmethod
    def _with_size(match, size):
        """Insert "size" right after "file" (keeps the order of all other keys)."""
        if "size" in match:
            return match
        out = {}
        for k, v in match.items():
            out[k] = v
            if k == "file":
                out["size"] = size
        if "size" not in out:
            out["size"] = size
        return out

    def _match(self, data, filename=None, candidates=None, target="file", parent=None, text_fallback=True, path=None,
               partial=None):
        name_src = parent or filename
        result_name = Path(name_src).name if name_src else ""
        explicit = isinstance(candidates, list)
        if not data:                                              # empty file: like DROID, by file extension only
            if explicit or target != "file" or not text_fallback:
                return []
            matches = self._extension_matches(filename, result_name)
            if not matches:
                matches.append({"file": result_name, "name": "Empty file", "puid": None, "mime": "application/x-zerosize",
                                "category": None, "score": 0, "sigid": None, "source": None, "method": "empty"})
            return matches
        lookup = self.file_signatures
        self.sequences.reset()
        cache = {}                                                # valid for this data only
        matches = []

        if explicit:
            stages = [candidates]
        else:
            stages = [self.index.candidates(data), self.index.always]    # stage 1: trie, stage 2: always
            if not self.PRUNE_STAGE2:
                stages[1] = self.index.always | self.index.strip_candidates(data)
        prune = self.PRUNE_STAGE2 and not explicit
        ext = self._file_ext(filename)
        best = 0.0
        for stage_no, stage in enumerate(stages):
            if prune and stage_no == 1:                                  # best signatures first, see PRUNE_STAGE2
                stage = self._always_by_score()
                extra = self.index.strip_candidates(data)                # start after BOM / white space
                if extra:
                    sc = lambda i: -lookup[i]["score"]
                    stage = sorted(set(stage) | {i for i in extra if i in lookup}, key=sc)
                best = max((m["score"] for m in matches), default=0.0)
            for sig_id in stage:
                if prune and stage_no == 1 and lookup[sig_id]["score"] + self._ext_bonus(
                        lookup[sig_id]["puid"], ext, lookup[sig_id]["score"]) < best:
                    if not ext:
                        break                                            # sorted: nothing that follows can reach `best`
                    continue                                             # may still gain the extension bonus: keep looking
                t0 = time.perf_counter()
                n_before = len(matches)
                self._check(data, sig_id, lookup, result_name, cache, matches)
                if prune and stage_no == 1 and len(matches) > n_before:
                    best = max(best, matches[-1]["score"])
                dt = time.perf_counter() - t0
                if dt > self.SLOW_CHECK_SECONDS:
                    self.slow_checks.append((result_name, sig_id, lookup[sig_id]["puid"], round(dt, 2)))
            if self.SKIP_STAGE2_ON_SPECIFIC and any(lookup[m["sigid"]].get("specific") for m in matches):
                break

        if not explicit and self.xml_roots and target == "file":
            xm = self._xml_root_matches(data, result_name)
            if xm:                                                # the root element refines the generic application/xml
                drop = {"application/xml", "text/xml"}
                if not any(m["mime"].split(";")[0] == "application/rdf+xml" for m in xm):
                    drop.add("application/rdf+xml")           # RDF metadata embedded in another XML (CellML 1.1 ...)
                matches = [m for m in matches if m["puid"] != "application/xml"
                           and (m.get("mime") or "").split(";")[0] not in drop] + xm
        if matches and target == "file" and not explicit:
            matches = self._drop_superseded_parents(matches)
        if matches:
            if target == "file" and not explicit:
                self._apply_extension_evidence(filename, matches)
            matches.sort(key=self._rank)
            if target == "file":
                main = next((m for m in matches if m["puid"] in self.CONTAINER_PUIDS), None)
                if main:
                    cm, cc = self._handle_container(main["puid"], data, result_name, path, partial)
                    # the files of a generic container, unless another match is a format built on the container
                    # (DOCX = OOXML = ZIP): its parts are not files of their own
                    if cc and not self._has_specific_subformat(matches, main):
                        main["contains"] = cc
                        # a signature found inside a stored (uncompressed) member, e.g. %PDF- of a PDF in a ZIP or
                        # TAR, identifies that member, not the file: such matches give way to the container
                        members = {c.get("puid") for c in cc} | {(c.get("mime") or "").split(";")[0] for c in cc}
                        members.discard(None)
                        members.discard("")
                        matches = [m for m in matches
                                   if m is main or not (m["puid"] in members
                                                        or (m.get("mime") or "").split(";")[0] in members)]
                    # a container match is more specific than the generic container format (ZIP, OLE2): put it first
                    matches = sorted(cm, key=self._rank) + matches
            seen, unique = set(), []                             # only the best match per format
            for m in matches:
                if m["puid"] not in seen:
                    seen.add(m["puid"])
                    unique.append(m)
            matches = unique
            if self.APPLY_DROID_PRIORITY and len(matches) > 1:
                ov = {m["puid"]: self.formats.get(m["puid"], {}).get("overrides", ()) for m in matches}
                drop = {m["puid"] for m in matches for o in matches
                        if o is not m and m["puid"] in ov[o["puid"]] and o["puid"] not in ov[m["puid"]]}
                matches = [m for m in matches if m["puid"] not in drop]
            if self.MIME_FROM_OTHER_SOURCE:
                self._fill_missing_mime(matches)
            matches = self._refine_by_extension(filename, matches, result_name)
        elif text_fallback and target == "file" and not explicit:
            matches.extend(self._extension_matches(filename, result_name))   # like DROID: extension if no signature fits
            if not matches:
                matches.extend(self._glob_matches(filename, data, result_name))
            if not matches:
                if self._looks_like_text(data):
                    matches.append({"file": result_name, "name": "Plain Text File", "puid": "x-fmt/111",
                                    "mime": "text/plain", "category": ["Text"], "score": 0, "sigid": None, "source": None, "method": "text"})
                else:
                    matches.append({"file": result_name, "name": "UNKNOWN", "puid": None,
                                    "mime": "application/octet-stream", "category": None, "score": 0, "sigid": None, "source": None,
                                    "method": "none"})
        return matches