"""Command line: load the signatures and optionally scan a folder."""
from __future__ import annotations

import os
import sys
import time
from collections import Counter
if __package__ in (None, ""):                      # started as a script (IDE "run file"): add src/ to the path
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from s_uji.identify import FileMatcher
else:
    from .identify import FileMatcher


# =============================================================================
def main(argv=None):
    """Load the signatures (folder "signatures"); with a folder argument, scan it and print the counts per preferred MIME type."""
    argv = sys.argv[1:] if argv is None else argv
    t0 = time.perf_counter()
    fm = FileMatcher.cached()
    print(f"loaded in {time.perf_counter() - t0:.2f}s:", fm.report())
    if argv:
        files = [os.path.join(p, f) for p, _, fs in sorted(os.walk(argv[0])) for f in fs]
        t0, counts = time.perf_counter(), Counter()
        for _path, rec in fm.identify_files(files):
            ids = rec["identifiers"] if rec else []
            counts[ids[0]["value"] if ids else None] += 1
        dt = time.perf_counter() - t0
        print(f"{len(files)} files in {dt:.2f}s ({dt / max(len(files), 1) * 1000:.2f} ms/file)")
        print(counts.most_common(15))
        if fm.sequences.limit_hits:
            print("signatures stopped by the fragment budget:", dict(fm.sequences.limit_hits))
        for row in sorted(fm.slow_checks, key=lambda r: -r[3])[:20]:
            print("slow check (file, signature id, puid, seconds):", row)


if __name__ == "__main__":
    main()
