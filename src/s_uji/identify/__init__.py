"""File type identification: DROID (PRONOM) and Tika-style signatures in one matcher.

from s_uji.identify import FileMatcher        # also: from s_uji import FileMatcher
record = FileMatcher.cached().identify(data, "file.nc")
"""

from ..containers import SparseFile
from .container import ContainerHelper
from .importers import DroidImporter, SignatureImporter, TikaDecoder, TikaImporter
from .index import AnchorIndex, TrieNode
from .matcher import FileMatcher
from .pattern import Pattern, Score
from .sequence import SequenceMatcher
from .updater import SignatureUpdater

__all__ = [
    "AnchorIndex",
    "ContainerHelper",
    "DroidImporter",
    "FileMatcher",
    "Pattern",
    "Score",
    "SequenceMatcher",
    "SignatureImporter",
    "SignatureUpdater",
    "SparseFile",
    "TikaDecoder",
    "TikaImporter",
    "TrieNode",
]
