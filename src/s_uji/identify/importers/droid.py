"""DROID signature file + container signature file -> signatures, formats and container index."""
from __future__ import annotations

import copy
import os
import re
import xml.etree.ElementTree as ET
from .base import SignatureImporter
from ..pattern import Pattern, Score
from ...util import Unsupported, Util


class DroidImporter(SignatureImporter):
    source = "droid"

    @staticmethod
    def _block_hint(ss):
        """Literal beginning of the block of a <SubSequence>: the first bytes of its outermost left fragment (the
        highest Position), which is where the block starts. Several fragments with that Position are alternatives:
        a tuple with one beginning each. None if there is no left fragment or an alternative does not begin with a
        literal (set, gap, parenthesis, top-level '|')."""
        fragments = ss.findall("./{*}LeftFragment")
        if not fragments:
            return None
        top = max(int(f.get("Position", 0)) for f in fragments)
        begins = []
        for f in fragments:
            if int(f.get("Position", 0)) != top:
                continue
            tokens = Pattern.parse(f.text)
            depth = 0
            for t in tokens:
                depth += (t[0] == "open") - (t[0] == "close")
                if t[0] == "alt" and depth == 0:
                    return None
            if not tokens or tokens[0][0] != "lit" or not tokens[0][1]:
                return None
            begins.append(tokens[0][1])
        return begins[0] if len(begins) == 1 else tuple(begins)

    def load_file_signatures(self):
        path = self.path or Util.droid_files()[0]
        root = ET.parse(path).getroot()
        signatures = {s.get("ID"): s for s in root.findall(".//{*}InternalSignature")}
        for ff in root.findall(".//{*}FileFormat"):
            puid = ff.get("PUID")
            if not puid:
                continue
            mime = ff.get("MIMEType")
            mimes = [m.strip() for m in mime.split(",")] if isinstance(mime, str) else []
            self._register_format(puid, ff.get("Name"), mimes, ff.get("Version"),
                                  [e.text for e in ff.findall(".//{*}Extension") if e.text])
            # formats with an entry in the binary signature file (even if we cannot represent it)
            self.formats[puid]["has_signature"] = ff.find("{*}InternalSignatureID") is not None
            for sid in ff.findall(".//{*}InternalSignatureID"):
                sig = signatures.get(sid.text)
                if sig is None:
                    continue
                if sig.get("ID") in self.file_signatures:                # one signature, several formats (ID 78:
                    sig = copy.deepcopy(sig)                              # fmt/61 and fmt/62): one record per format
                    sig.set("ID", f"{sig.get('ID')}@{puid}")
                record = self.build_signature(sig, puid)
                if record is not None:
                    self.file_signatures[sig.get("ID")] = record
        # HasPriorityOverFileFormatID: DROID discards superseded formats when both match
        # (see FileMatcher.APPLY_DROID_PRIORITY)
        ids = {ff.get("ID"): ff.get("PUID") for ff in root.findall(".//{*}FileFormat")}
        for ff in root.findall(".//{*}FileFormat"):
            puid = ff.get("PUID")
            if puid in self.formats:
                self.formats[puid]["overrides"] = {ids[e.text] for e in ff.findall("{*}HasPriorityOverFileFormatID")
                                                   if e.text in ids}
        return True

    def load_container_signatures(self):
        """Container signature = list of <File> entries (path inside the container, optional binary signature of
        the stream). It only matches if ALL entries match. A binary signature that cannot be represented means
        the whole container signature is skipped."""
        paths = self.container_path or (None if self.path else Util.droid_files()[1])   # explicit signature file: no container file unless given
        if paths is None:
            return True                          # no container file: only file signatures
        for path in ([paths] if isinstance(paths, (str, os.PathLike)) else paths):
            self._load_container_file(path)
        return True

    def _load_container_file(self, path):
        root = ET.parse(path).getroot()
        stem = os.path.splitext(os.path.basename(path))[0]
        signatures = {s.get("Id"): s for s in root.findall(".//{*}ContainerSignature")}
        for ff in root.findall(".//{*}FileFormatMapping"):
            puid, cid = ff.get("Puid"), ff.get("signatureId")
            sig = signatures.get(cid)
            if sig is None:
                continue
            if puid not in self.formats:                              # container-only format that is not in the signature file
                self._register_format(puid, (sig.findtext("{*}Description") or puid).strip(), [], None, [], [], [])
            if cid in self.container_signatures and puid not in self.container_signatures[cid]["puids"] \
                    and self.container_signatures[cid].get("origin", stem) != stem:
                cid = f"{stem}:{cid}"                                 # same Id in another container file: keep both
            entry = self.container_signatures.get(cid)
            if entry is not None:                                     # one signature for several PUIDs
                entry["puids"].append(puid)
                continue
            entry = {"puid": puid, "puids": [puid], "source": self.source, "specific": False,
                     "type": (sig.get("ContainerType") or "").lower(), "files": [], "sequences": [], "indexed": False,
                     "score": 0.0, "origin": stem}
            n_skipped = len(self.skipped)
            for fi, f in enumerate(sig.findall(".//{*}File")):
                fpath = f.findtext("{*}Path")
                recs = []
                for k, isig in enumerate(f.findall(".//{*}InternalSignature")):
                    # not into the file index: container signatures are only used via ContainerHelper.identify
                    rec = self.build_signature(isig, puid, sig_id=f"{cid}:{fi}:{k}", add_to_file_index=False)
                    if rec is not None:
                        recs.append(rec)
                entry["files"].append({"path": fpath, "signatures": recs})
            if len(self.skipped) > n_skipped:                         # partial signature not representable: skip
                continue
            self.container_signatures[cid] = entry
            for fe in entry["files"]:
                self.container_index.setdefault(fe["path"], set()).add(cid)
        return True

    def build_signature(self, signature, puid, sig_id=None, add_to_file_index=True):
        """signature: <InternalSignature> element."""
        sig_id = sig_id or signature.get("ID")
        record = self._new_record(puid, specific=signature.get("Specificity") == "Specific")
        options = []
        try:
            for bsn, bs in enumerate(signature.findall(".//{*}ByteSequence"), start=1):
                reference = bs.get("Reference", "bof").lower()[:3]
                if reference not in ("bof", "eof"):
                    reference = "bof"
                # sort by position: offsets from position 2 on are relative to the previous subsequence
                for ss in sorted(bs.findall(".//{*}SubSequence"), key=lambda e: int(e.get("Position", 1))):
                    pos = int(ss.get("Position", 1))
                    min_off = int(ss.get("SubSeqMinOffset", 0))
                    max_raw = ss.get("SubSeqMaxOffset")
                    max_off = int(max_raw) if max_raw is not None else None      # None = unbounded
                    if max_off is not None and max_off < min_off:                # e.g. container Quattro Pro: min 4, max 0
                        max_off = min_off                                        # = exactly at the minimum offset

                    tokens = Pattern.parse(ss.findtext("{*}Sequence"))
                    if not tokens:
                        raise ValueError("empty sequence")
                    if len(tokens) == 1 and tokens[0][0] == "lit":
                        anchor = tokens[0][1]
                    else:                                                        # wildcards/alternatives in the anchor
                        w = Pattern.width(tokens)
                        anchor = ("regex", Pattern.render(tokens),
                                  w[1] if w[1] is not None else self.DEFAULT_ANCHOR_EXTENT, re.DOTALL)
                    lrx, lw, lchain = Pattern.fragments(ss, "LeftFragment")
                    rrx, rw, rchain = Pattern.fragments(ss, "RightFragment")
                    left = (lrx, lw[0], lw[1], Score.regex_bits(lrx), lchain) if lrx else None
                    right = (rrx, rw[0], rw[1], Score.regex_bits(rrx), rchain) if rrx else None
                    seq = self._make_sequence(sig_id, f"{bsn}_{pos}_{reference}", pos, reference,
                                              min_off, max_off, anchor, left, right,
                                              block_hint=self._block_hint(ss) if reference == "bof" else None)
                    record["sequences"].append(seq)
                    options.extend(self._index_options(seq))
        except (ValueError, UnicodeError, Unsupported) as e:
            self.skipped.append((sig_id, e))
            return None
        return self._finalize(sig_id, record, options, add_to_file_index)
