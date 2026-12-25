"""s_uji: file type identification (s_uji.identify) and content extraction (s_uji.extract) for FAIR assessment.

The names of s_uji.identify and the helpers of s_uji.util are also available here (from s_uji import FileMatcher).
s_uji.extract is imported on first use.
"""

from .identify import (
    AnchorIndex,
    ContainerHelper,
    DroidImporter,
    FileMatcher,
    Pattern,
    Score,
    SequenceMatcher,
    SignatureImporter,
    SignatureUpdater,
    SparseFile,
    TikaDecoder,
    TikaImporter,
    TrieNode,
)
from .util import Mime, Unsupported, Util

__version__ = "1.1.0"

__all__ = [
    "AnchorIndex",
    "ContainerHelper",
    "DroidImporter",
    "FileMatcher",
    "Mime",
    "Pattern",
    "Score",
    "SequenceMatcher",
    "SignatureImporter",
    "SignatureUpdater",
    "SparseFile",
    "TikaDecoder",
    "TikaImporter",
    "TrieNode",
    "Unsupported",
    "Util",
]
