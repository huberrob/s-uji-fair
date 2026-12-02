import time
import os
from collections import Counter
from src.s_uji import FileMatcher

dir_to_test = r"C:\Users\rhuber\Documents\Jupyter\file_magic"
dir_to_test = r"C:\Users\rhuber\Documents\fuji-3.1.0"
print('### starting .. ###')
t0 = time.perf_counter()
fm = FileMatcher.cached()
print(f"loaded in {time.perf_counter() - t0:.2f}s:", fm.report())
files = [os.path.join(p, f) for p, _, fs in sorted(os.walk(dir_to_test)) for f in fs]
t0, counts = time.perf_counter(), Counter()
for _path, res in fm.identify_files(files):
    #print(res)
    counts[res["filename"] if res else None] += 1
dt = time.perf_counter() - t0
print(f"{len(files)} files in {dt:.2f}s ({dt / max(len(files), 1) * 1000:.2f} ms/file)")
#print(counts.most_common(15))
if fm.sequences.limit_hits:
    print("signatures stopped by the fragment budget:", dict(fm.sequences.limit_hits))
for row in sorted(fm.slow_checks, key=lambda r: -r[3])[:20]:
    print("slow check (file, signature id, puid, seconds):", row)