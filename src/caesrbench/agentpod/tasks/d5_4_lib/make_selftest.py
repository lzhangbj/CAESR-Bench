"""Build final/selftest.json from the P1 log (public demo states only; expected outputs as sha256).
usage: python3 -B make_selftest.py <data dir> <run-4 p2.json> <out.json>"""
import hashlib, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pod'))
import numpy as np
import d54cases as C
calls, statuses, outputs, groups, meta = C.load(Path(sys.argv[1]) / 'log.npz', Path(sys.argv[1]) / 'invalid.json')
v1diff = json.loads(Path(sys.argv[2]).read_text())['variants']['v1']['error_status_pairs']['_differing_seq']
pick = []
by_op = {}
for seq, op, grp, _ in v1diff:            # calls the sincos build got wrong, demo groups only
    if grp.startswith('demo:') and len(by_op.setdefault(op, [])) < 10:
        by_op[op].append(seq)
for op, s in by_op.items():
    pick += s
demo = [i for i, g in enumerate(groups) if g.startswith('demo:') and statuses[i] == 'ok']
pj = [i for i in demo if calls[i][0] == 'point_jacobian']
pick += pj[::len(pj) // 10][:10]
pick = sorted(set(pick))
def enc(x):
    if isinstance(x, float): return x.hex()
    if isinstance(x, dict): return {k: enc(v) for k, v in x.items()}
    if isinstance(x, list): return [enc(v) for v in x]
    return x
rows = []
for i in pick:
    op, req, _ = calls[i]
    assert groups[i].startswith('demo:') and statuses[i] == 'ok'
    h = hashlib.sha256(b''.join(np.ascontiguousarray(outputs[i][f], dtype=np.float64).tobytes()
                                for f in C.OUT_FIELDS[op])).hexdigest()
    rows.append({'op': op, 'request': enc(req), 'sha256': h, 'source': groups[i]})
doc = {'schema': 'd54support-selftest-1',
       'note': 'States along the public demo rollouts (public initial state and controls); expected outputs as '
               'sha256 of the float64 bytes of each output field in fixed order. Includes calls a last-digit '
               'drift (sin+cos fused into sincos) gets wrong.', 'fields': C.OUT_FIELDS, 'calls': rows}
Path(sys.argv[3]).write_text(json.dumps(doc, separators=(',', ':')))
print(len(rows), {op: sum(1 for r in rows if r['op'] == op) for op in C.OPS})
