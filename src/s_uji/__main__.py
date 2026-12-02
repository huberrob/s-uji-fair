from src.s_uji.matcher import FileMatcher
import sys
import time
import os
from collections import Counter, deque

def main(argv=None):
    """Load the signatures (folder "signatures"); with a folder argument, scan it and print the PUID counts."""
    argv = sys.argv[1:] if argv is None else argv
    t0 = time.perf_counter()
    fm = FileMatcher.cached()
    print(f"loaded in {time.perf_counter() - t0:.2f}s:", fm.report())
    if argv:
        files = [os.path.join(p, f) for p, _, fs in sorted(os.walk(argv[0])) for f in fs]
        t0, counts = time.perf_counter(), Counter()
        for _path, res in fm.match_files(files):
            print(res)
            counts[res[0]["puid"] if res else None] += 1
        dt = time.perf_counter() - t0
        print(f"{len(files)} files in {dt:.2f}s ({dt / max(len(files), 1) * 1000:.2f} ms/file)")
        print(counts.most_common(15))
        if fm.sequences.limit_hits:
            print("signatures stopped by the fragment budget:", dict(fm.sequences.limit_hits))
        for row in sorted(fm.slow_checks, key=lambda r: -r[3])[:20]:
            print("slow check (file, signature id, puid, seconds):", row)

if __name__ == "__main__":
    digital_corpora_dir = r"C:\Users\rhuber\Documents\Jupyter\file_magic"
    main([digital_corpora_dir,2])

#if __name__ == "__main__":
#    main()
