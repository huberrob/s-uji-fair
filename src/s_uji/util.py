"""Helper functions (signature folder, file lists), MIME spelling and the exception for patterns that cannot be represented."""
from __future__ import annotations

import os
import sys
import re

try:
    import regex as _regex            # optional: variable-width lookbehind (e.g. application/x-dbf)
except ImportError:                   # pragma: no cover
    _regex = None


class Unsupported(Exception):
    """Signature/pattern cannot be represented; it is skipped and counted in the report."""


def _lazy_regex(pattern, flags, compiler):
    """Unpickling of a LazyRegex: pattern and flags only, compiled on first use."""
    rx = LazyRegex.__new__(LazyRegex)
    rx.pattern, rx.flags, rx._compiler = pattern, flags, compiler
    return rx


class LazyRegex:
    """A compiled regex that pickles as (pattern, flags) and compiles again only when it is first used.

    A pickled re.Pattern is recompiled while unpickling: with a few thousand signature regexes that was most of the
    time FileMatcher.cached() needed to load its cache, although a run checks only a small part of them. Built from
    a pattern, the regex is compiled at once (an invalid one raises as before). After unpickling, the first access to
    match / search / finditer / ... compiles it; from then on these are the bound methods of the compiled pattern,
    stored on the instance, so a call costs the same as on the re.Pattern itself."""

    _BOUND = ("match", "search", "finditer", "fullmatch", "findall", "sub", "split")

    def __init__(self, pattern, flags=0, compiler=re.compile):
        self.pattern, self.flags, self._compiler = pattern, flags, compiler
        self._bind(compiler(pattern, flags))

    def _bind(self, rx):
        d = self.__dict__
        d["_rx"] = rx
        for name in self._BOUND:
            d[name] = getattr(rx, name)

    def __getattr__(self, name):              # only for attributes that are not set yet: compile, then look again
        if name.startswith("__") or name in ("pattern", "flags", "_compiler", "_rx"):
            raise AttributeError(name)
        self._bind(self._compiler(self.pattern, self.flags))
        return getattr(self._rx, name) if name not in self._BOUND else self.__dict__[name]

    def __reduce__(self):
        return _lazy_regex, (self.pattern, self.flags, self._compiler)

    def __repr__(self):
        return f"LazyRegex({self.pattern!r}, {self.flags})"


class Util:
    """Small helpers shared by several classes."""

    @staticmethod
    def local_name(tag):
        """XML tag without namespace."""
        return tag.rsplit("}", 1)[-1]

    @staticmethod
    def xml_files(path):
        """A signature path -> list of XML files. path: one file, a folder (all *.xml in it, tika-mimetypes*.xml first,
        the rest alphabetical) or a list/tuple of files and folders."""
        if isinstance(path, (list, tuple)):
            out = []
            for p in path:
                out.extend(f for f in Util.xml_files(p) if f not in out)
            return out
        path = os.fspath(path)
        if os.path.isdir(path):
            names = sorted((n for n in os.listdir(path) if n.lower().endswith(".xml")),
                           key=lambda n: (not n.lower().startswith("tika-mimetypes"), n.lower()))
            return [os.path.join(path, n) for n in names]
        return [path]

    SIGNATURES_DIR = None             # set once to use another folder than the signatures shipped with the package

    @staticmethod
    def signature_root(given=None):
        """The signature folder: given > Util.SIGNATURES_DIR > env S_UJI_SIGNATURES > the folder "signatures" inside
        the package (s_uji/signatures, shipped with the wheel). Layout:  <root>/droid/*.xml (signature + container
        file), <root>/tika/tika-mimetypes.xml, <root>/<any other folder>/*.xml (extra MIME files in Tika format)."""
        here = os.path.dirname(os.path.abspath(__file__))
        for cand in (given, Util.SIGNATURES_DIR, os.environ.get("S_UJI_SIGNATURES"), os.path.join(here, "signatures")):
            if cand and os.path.isdir(cand):
                return os.path.abspath(os.fspath(cand))
        raise FileNotFoundError(f'signature folder not found (looked in {os.path.join(here, "signatures")}); '
                                f"pass signatures=... or set Util.SIGNATURES_DIR or S_UJI_SIGNATURES")

    @staticmethod
    def user_cache_dir():
        """Per-user cache folder of the platform (Windows: %LOCALAPPDATA%\\s-uji\\Cache, macOS: ~/Library/Caches/s-uji,
        otherwise $XDG_CACHE_HOME or ~/.cache, then /s-uji)."""
        if sys.platform.startswith("win"):
            base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
            return os.path.join(base, "s-uji", "Cache")
        if sys.platform == "darwin":
            return os.path.join(os.path.expanduser("~"), "Library", "Caches", "s-uji")
        return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache"), "s-uji")

    @staticmethod
    def cache_dir(signatures=None):
        """Folder of the pickle cache: env S_UJI_CACHE > <repository>/cache (only in a source checkout: the folder with
        pyproject.toml above src/) > per-user cache folder > the signature folder itself (if nothing can be created)."""
        root = Util.signature_root(signatures)
        repo = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir))
        checkout = os.path.join(repo, "cache") if os.path.isfile(os.path.join(repo, "pyproject.toml")) else None
        for cand in (os.environ.get("S_UJI_CACHE"), checkout, Util.user_cache_dir()):
            if cand:
                try:
                    os.makedirs(cand, exist_ok=True)
                    return cand
                except OSError:
                    continue
        return root

    @staticmethod
    def _newest(files):
        """Highest version/date in the file names (all numbers in the name, compared as numbers)."""
        return max(files, key=lambda f: ([int(n) for n in re.findall(r"\d+", os.path.basename(f))],
                                         os.path.basename(f).lower()))

    @staticmethod
    def droid_files(signatures=None):
        """(DROID signature file, container signature file or None) from <root>/droid; newest version wins.
        The container file is the one with 'container' in its name, the signature file the other *.xml."""
        folder = os.path.join(Util.signature_root(signatures), "droid")
        xmls = [os.path.join(folder, n) for n in sorted(os.listdir(folder))] if os.path.isdir(folder) else []
        xmls = [f for f in xmls if f.lower().endswith(".xml")
                and not os.path.basename(f).lower().startswith("custom")]       # custom*: extras, see droid_extra_containers
        cont = [f for f in xmls if "container" in os.path.basename(f).lower()]
        sigs = [f for f in xmls if f not in cont]
        if not sigs:
            raise FileNotFoundError(f"no DROID signature file (*.xml) in {folder}")
        return Util._newest(sigs), (Util._newest(cont) if cont else None)

    @staticmethod
    def droid_extra_containers(signatures=None):
        """Own container signature files (DROID container format): <root>/droid/custom*container*.xml. They are loaded
        in addition to the newest container-signature file."""
        folder = os.path.join(Util.signature_root(signatures), "droid")
        names = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
        return [os.path.join(folder, n) for n in names
                if n.lower().startswith("custom") and "container" in n.lower() and n.lower().endswith(".xml")]

    @staticmethod
    def droid_available(signatures=None):
        try:
            Util.droid_files(signatures)
            return True
        except (FileNotFoundError, OSError):
            return False

    @staticmethod
    def mime_folders(signatures=None):
        """{source name: [XML files]} for every sub folder of the signature folder except droid (= MIME files in
        Tika format). The folder name is the source name; "tika" comes first, the others alphabetically."""
        root = Util.signature_root(signatures)
        names = sorted((d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d))
                        and d.lower() != "droid" and not d.startswith((".", "_"))),
                       key=lambda d: (d.lower() != "tika", d.lower()))
        found = {d: Util.xml_files(os.path.join(root, d)) for d in names}
        return {d: f for d, f in found.items() if f}

    @staticmethod
    def compile_regex(rx: bytes, flags=0):
        """re.compile, falling back to the optional `regex` module; raises Unsupported if neither works."""
        try:
            return re.compile(rx, flags)
        except re.error as e:
            if _regex is not None:
                try:
                    return _regex.compile(rx, flags)
                except Exception:
                    pass
            raise Unsupported(f"regex cannot be compiled: {e}")

    @staticmethod
    def compile_lazy(rx: bytes, flags=0):
        """Like compile_regex (same errors), but as a LazyRegex: a pickled cache does not compile it again on load."""
        return LazyRegex(rx, flags, Util.compile_regex)


# =============================================================================
# 1. Pattern parser (DROID)
# =============================================================================


class Mime:
    """MIME type helpers."""

    @staticmethod
    def variants(mime: str) -> set:
        """Spellings of a MIME type: original, without parameters, subtype with/without 'x-'."""
        out, base = set(), mime.strip().lower()
        for m in {base, base.split(";", 1)[0].strip()}:
            out.add(m)
            main, _, sub = m.partition("/")
            if sub:
                out.add(f"{main}/{sub[2:]}" if sub.startswith("x-") else f"{main}/x-{sub}")
        return out