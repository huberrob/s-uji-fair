"""s_uji: file type identification with DROID (PRONOM) and Tika-style signatures in ONE matcher."""
from .matcher import FileMatcher
from .pattern import Pattern, Score
from .util import Mime, Unsupported, Util
from .index import AnchorIndex, TrieNode
from .sequence import SequenceMatcher
from .container import ContainerHelper
from .updater import SignatureUpdater
from .importers import DroidImporter, SignatureImporter, TikaDecoder, TikaImporter

__all__ = ["FileMatcher", "Pattern", "Score", "Mime", "Unsupported", "Util", "AnchorIndex", "TrieNode",
           "SequenceMatcher", "ContainerHelper", "SignatureUpdater", "DroidImporter", "SignatureImporter", "TikaDecoder", "TikaImporter"]
