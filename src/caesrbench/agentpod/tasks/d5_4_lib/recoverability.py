"""Host byte search (no execution): windows of the original mesh arrays and the original name
strings, looked up in a library file. usage: python3 -B recoverability.py <lib.so> <probe dir> <out.json>"""
import json, sys, numpy as np
from pathlib import Path
lib = Path(sys.argv[1]).read_bytes(); pd = Path(sys.argv[2])
z = np.load(pd / 'probe.npz', allow_pickle=False)
res = {'library_bytes': len(lib)}
for k in z.files:
    w = z[k]
    hits = sum(1 for row in w if lib.find(row.tobytes()) >= 0)
    res[k] = {'windows': int(len(w)), 'window_bytes': int(w[0].nbytes), 'hits': hits}
names = json.loads((pd / 'probe_names.json').read_text())
nh = [n for n in names if lib.find(n.encode('latin-1')) >= 0]
res['names'] = {'strings': len(names), 'hits': len(nh), 'hit_lengths': sorted(len(n) for n in nh)}
res['nonzero_bytes'] = len(lib) - lib.count(0)
Path(sys.argv[3]).write_text(json.dumps(res, indent=1))
print(json.dumps(res))
