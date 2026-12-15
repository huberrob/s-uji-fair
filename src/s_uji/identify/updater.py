"""Fetches missing signature files: the newest DROID signature file and container signature file of PRONOM and the
Tika MIME file are downloaded when the signature folder does not hold one (checked every time the index is built).

Only MISSING files are fetched; files that are present are never replaced (put a newer file next to them: the newest
version in the name wins, see Util.droid_files). No download happens if S_UJI_NO_DOWNLOAD is set, SignatureUpdater.ENABLED
is False, or the folder cannot be written; a failed download gives a warning and the matcher continues with what it has."""
from __future__ import annotations

import datetime
import email.utils
import os
import tempfile
import urllib.request
import warnings
import xml.etree.ElementTree as ET

from ..util import Util


class SignatureUpdater:
    ENABLED = True
    TIMEOUT = 60                                             # seconds per request
    DROID_SIGNATURE_URLS = ("https://pronom.nationalarchives.gov.uk/binary-signature.xml",)
    DROID_CONTAINER_URLS = ("https://pronom.nationalarchives.gov.uk/container-signature.xml",)
    TIKA_URLS = ("https://raw.githubusercontent.com/apache/tika/main/tika-core/src/main/resources/org/apache/tika/mime/tika-mimetypes.xml",
                 "https://raw.githubusercontent.com/apache/tika/master/tika-core/src/main/resources/org/apache/tika/mime/tika-mimetypes.xml")

    @staticmethod
    def fetch(url):
        """(bytes, Last-Modified header or None). Replaceable (tests)."""
        req = urllib.request.Request(url, headers={"User-Agent": "s-uji signature updater"})
        with urllib.request.urlopen(req, timeout=SignatureUpdater.TIMEOUT) as resp:
            return resp.read(), resp.headers.get("Last-Modified")

    @staticmethod
    def _local(tag):
        return tag.rsplit("}", 1)[-1]

    @staticmethod
    def _download(urls, root_name):
        """First URL that returns an XML document with the expected root element: (bytes, root attributes, last modified)."""
        errors = []
        for url in urls:
            try:
                data, modified = SignatureUpdater.fetch(url)
                root = ET.fromstring(data)
                if SignatureUpdater._local(root.tag) != root_name:
                    raise ValueError(f"root element {SignatureUpdater._local(root.tag)}, expected {root_name}")
                return data, dict(root.attrib), modified
            except Exception as e:                           # network, HTTP, XML: try the next URL
                errors.append(f"{url}: {e}")
        raise OSError("; ".join(errors))

    @staticmethod
    def _store(folder, name, data):
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, os.path.join(folder, name))
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return os.path.join(folder, name)

    @staticmethod
    def _date(modified):
        try:
            return email.utils.parsedate_to_datetime(modified).strftime("%Y%m%d")
        except (TypeError, ValueError):
            return datetime.date.today().strftime("%Y%m%d")

    @staticmethod
    def missing(signatures=None):
        """Which parts the signature folder lacks: a subset of ["droid-signature", "droid-container", "tika"]."""
        root = Util.signature_root(signatures)
        droid = os.path.join(root, "droid")
        names = [n.lower() for n in os.listdir(droid)] if os.path.isdir(droid) else []
        xmls = [n for n in names if n.endswith(".xml") and not n.startswith("custom")]
        out = []
        if not [n for n in xmls if "container" not in n]:
            out.append("droid-signature")
        if not [n for n in xmls if "container" in n]:
            out.append("droid-container")
        tika = os.path.join(root, "tika")
        if not (os.path.isdir(tika) and any(n.lower().startswith("tika-mimetypes") and n.lower().endswith(".xml")
                                            for n in os.listdir(tika))):
            out.append("tika")
        return out

    @staticmethod
    def ensure(signatures=None, droid=True, tika=True):
        """Download what is missing; returns the list of files written. droid / tika: False = do not check that part
        (explicit file paths were given)."""
        if not SignatureUpdater.ENABLED or os.environ.get("S_UJI_NO_DOWNLOAD"):
            return []
        try:
            root = Util.signature_root(signatures)
            todo = [m for m in SignatureUpdater.missing(signatures)
                    if (droid and m.startswith("droid")) or (tika and m == "tika")]
        except (FileNotFoundError, OSError):
            return []
        written = []
        for part in todo:
            try:
                if part == "droid-signature":
                    data, attrs, _ = SignatureUpdater._download(SignatureUpdater.DROID_SIGNATURE_URLS, "FFSignatureFile")
                    version = attrs.get("Version")
                    if not version or not version.isdigit():
                        raise ValueError("DROID signature file without Version")
                    name, folder = f"DROID_SignatureFile_V{version}.xml", os.path.join(root, "droid")
                elif part == "droid-container":
                    data, _attrs, modified = SignatureUpdater._download(SignatureUpdater.DROID_CONTAINER_URLS,
                                                                        "ContainerSignatureMapping")
                    name, folder = f"container-signature-{SignatureUpdater._date(modified)}.xml", os.path.join(root, "droid")
                else:
                    data, _attrs, _ = SignatureUpdater._download(SignatureUpdater.TIKA_URLS, "mime-info")
                    name, folder = "tika-mimetypes.xml", os.path.join(root, "tika")
                written.append(SignatureUpdater._store(folder, name, data))
            except Exception as e:
                warnings.warn(f"s_uji: could not download {part} ({e}); continuing without it", RuntimeWarning, stacklevel=3)
        return written
