"""Helper functions (signature folder, file lists), MIME spelling and the exception for patterns that cannot be represented."""
from __future__ import annotations

import os
import re

try:
    import regex as _regex            # optional: variable-width lookbehind (e.g. application/x-dbf)
except ImportError:                   # pragma: no cover
    _regex = None


class Unsupported(Exception):
    """Signature/pattern cannot be represented; it is skipped and counted in the report."""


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

    SIGNATURES_DIR = None             # set once to use another folder than "signatures" next to this file

    @staticmethod
    def signature_root(given=None):
        """The signature folder: given > Util.SIGNATURES_DIR > env FILE_MATCHER_SIGNATURES > ./signatures >
        <folder of this file>/signatures. Layout:  <root>/droid/*.xml (signature + container file),
        <root>/tika/tika-mimetypes.xml, <root>/<any other folder>/*.xml (extra MIME files in Tika format)."""
        here = os.path.dirname(os.path.abspath(__file__))
        for cand in (given, Util.SIGNATURES_DIR, os.environ.get("FILE_MATCHER_SIGNATURES"),
                     os.path.join(os.getcwd(), "signatures"), os.path.join(here, "signatures"),
                     os.path.join(here, os.pardir, os.pardir, "signatures")):          # repository: src/s_uji/ -> signatures/
            if cand and os.path.isdir(cand):
                return os.path.abspath(os.fspath(cand))
        raise FileNotFoundError(f'signature folder "signatures" not found (looked next to {here} and in the '
                                f"current folder); pass signatures=... or set Util.SIGNATURES_DIR")

    @staticmethod
    def cache_dir(signatures=None):
        """Folder of the pickle cache: env FILE_MATCHER_CACHE > <repository>/.cache (next to the signature folder) >
        the signature folder itself if the first cannot be created."""
        root = Util.signature_root(signatures)
        for cand in (os.environ.get("FILE_MATCHER_CACHE"), os.path.join(os.path.dirname(root), ".cache")):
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
