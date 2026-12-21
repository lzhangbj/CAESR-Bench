"""call log of the D5.4 component (shared by P1 and P2; NumPy and stdlib only).

A log is an ordered list of calls. Each call is (op, request, status, outputs):
  request  dict exactly as SupportClient sends it (lists of floats, ints)
  status   'ok' or 'error:<kernel reason>'
  outputs  dict of float64 arrays (valid calls only)
Storage: log.npz (per-op columns, raw float64) + invalid.json (irregular requests, floats as hex)."""
import json
import math

import numpy as np

OPS = ('geometry', 'point_jacobian', 'smooth_dynamics', 'step')
OUT_FIELDS = {
    'geometry': ('body_positions', 'body_rotations', 'geom_positions', 'geom_rotations',
                 'dog_hitch', 'cart_hitch'),
    'point_jacobian': ('translation', 'rotation'),
    'smooth_dynamics': ('mass', 'bias', 'smooth_passive', 'actuator'),
    'step': ('time_s', 'qpos', 'qvel', 'qacc_warmstart'),
}


def flat_outputs(op, result):
    """Result dict (lists, as decoded from JSON) -> {field: float64 array}."""
    if op == 'geometry':
        r = dict(result)
        h = r.pop('hitches')
        r['dog_hitch'] = h['dog_hitch']
        r['cart_hitch'] = h['cart_hitch']
        result = r
    return {k: np.asarray(result[k], dtype=np.float64) for k in OUT_FIELDS[op]}


def _enc(x):
    if isinstance(x, float):
        return {'$f': x.hex()}
    if isinstance(x, dict):
        return {k: _enc(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_enc(v) for v in x]
    return x


def _dec(x):
    if isinstance(x, dict):
        if set(x) == {'$f'}:
            return float.fromhex(x['$f'])
        return {k: _dec(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_dec(v) for v in x]
    return x


class Log:
    def __init__(self):
        self.calls = []          # (op, request, regular)

    def add(self, op, request, regular=True):
        self.calls.append((op, request, regular))
        return len(self.calls) - 1


def _state_cols(reqs):
    return dict(qpos=np.array([r['state']['qpos'] for r in reqs], dtype=np.float64).reshape(len(reqs), -1),
                qvel=np.array([r['state']['qvel'] for r in reqs], dtype=np.float64).reshape(len(reqs), -1),
                qacc_warmstart=np.array([r['state']['qacc_warmstart'] for r in reqs],
                                        dtype=np.float64).reshape(len(reqs), -1),
                time_s=np.array([r['state']['time_s'] for r in reqs], dtype=np.float64))


def save(path_npz, path_json, calls, statuses, outputs, groups, meta):
    """calls: list of (op, request, regular); statuses: list of str; outputs: list of dict|None;
    groups: list of str (dataset part of each call)."""
    cols = {'seq_op': np.array([OPS.index(op) for op, _, _ in calls], dtype=np.int8),
            'seq_regular': np.array([reg for _, _, reg in calls], dtype=bool),
            'seq_status': np.array(statuses, dtype='<U96'),
            'seq_group': np.array(groups, dtype='<U32')}
    irregular = []
    for op in OPS:
        idx = [i for i, (o, _, reg) in enumerate(calls) if o == op and reg]
        cols[f'{op}/seq'] = np.array(idx, dtype=np.int64)
        reqs = [calls[i][1] for i in idx]
        if reqs:
            for k, v in _state_cols(reqs).items():
                cols[f'{op}/in/{k}'] = v
        if op == 'point_jacobian':
            cols[f'{op}/in/body_id'] = np.array([r['body_id'] for r in reqs], dtype=np.int64)
            cols[f'{op}/in/point_world'] = np.array([r['point_world'] for r in reqs], dtype=np.float64).reshape(len(reqs), 3)
        if op in ('smooth_dynamics', 'step'):
            cols[f'{op}/in/torque'] = np.array([r['torque'] for r in reqs], dtype=np.float64).reshape(len(reqs), -1)
        if op == 'step':
            cols[f'{op}/in/interaction_force'] = np.array([r['interaction_force'] for r in reqs],
                                                          dtype=np.float64).reshape(len(reqs), -1)
            cols[f'{op}/in/dt_s'] = np.array([r['dt_s'] for r in reqs], dtype=np.float64)
        for f in OUT_FIELDS[op]:
            shape = None
            for i in idx:
                if outputs[i] is not None:
                    shape = outputs[i][f].shape
                    break
            if shape is None:
                continue
            arr = np.zeros((len(idx),) + shape, dtype=np.float64)
            for j, i in enumerate(idx):
                if outputs[i] is not None:
                    arr[j] = outputs[i][f]
            cols[f'{op}/out/{f}'] = arr
    for i, (op, req, reg) in enumerate(calls):
        if not reg:
            out = outputs[i]
            irregular.append({'seq': i, 'op': op, 'request': _enc(req),
                              'outputs': None if out is None else
                              {k: {'shape': list(v.shape), 'hex': [float(x).hex() for x in np.ravel(v)]}
                               for k, v in out.items()}})
    np.savez(path_npz, **cols)
    with open(path_json, 'w') as fh:
        json.dump({'meta': meta, 'irregular': irregular}, fh)


def load(path_npz, path_json):
    """-> (calls, statuses, expected outputs (list of dict|None), groups, meta)"""
    z = np.load(path_npz, allow_pickle=False)
    n = len(z['seq_op'])
    calls = [None] * n
    outputs = [None] * n
    statuses = [str(s) for s in z['seq_status']]
    groups = [str(s) for s in z['seq_group']]
    for op in OPS:
        idx = z[f'{op}/seq']
        if not len(idx):
            continue
        q, v, w, t = (z[f'{op}/in/qpos'], z[f'{op}/in/qvel'], z[f'{op}/in/qacc_warmstart'],
                      z[f'{op}/in/time_s'])
        extra = {}
        if op == 'point_jacobian':
            extra['body_id'] = z[f'{op}/in/body_id']
            extra['point_world'] = z[f'{op}/in/point_world']
        if op in ('smooth_dynamics', 'step'):
            extra['torque'] = z[f'{op}/in/torque']
        if op == 'step':
            extra['interaction_force'] = z[f'{op}/in/interaction_force']
            extra['dt_s'] = z[f'{op}/in/dt_s']
        outs = {f: z[f'{op}/out/{f}'] for f in OUT_FIELDS[op] if f'{op}/out/{f}' in z.files}
        for j, i in enumerate(idx):
            req = {'state': {'qpos': q[j].tolist(), 'qvel': v[j].tolist(),
                             'qacc_warmstart': w[j].tolist(), 'time_s': float(t[j])}}
            for k, a in extra.items():
                if k == 'body_id':
                    req[k] = int(a[j])
                elif k == 'dt_s':
                    req[k] = float(a[j])
                else:
                    req[k] = a[j].tolist()
            calls[i] = (op, req, True)
            if statuses[i] == 'ok':
                outputs[i] = {f: outs[f][j] for f in outs}
    with open(path_json) as fh:
        js = json.load(fh)
    for row in js['irregular']:
        calls[row['seq']] = (row['op'], _dec(row['request']), False)
        if row.get('outputs') is not None and statuses[row['seq']] == 'ok':
            outputs[row['seq']] = {k: np.array([float.fromhex(h) for h in v['hex']], dtype=np.float64).reshape(v['shape'])
                                   for k, v in row['outputs'].items()}
    assert all(c is not None for c in calls)
    return calls, statuses, outputs, groups, js['meta']


def call(obj, op, req):
    """Invoke op on an object with the four SupportClient methods."""
    if op == 'geometry':
        return obj.geometry(req['state'])
    if op == 'point_jacobian':
        return obj.point_jacobian(req['state'], req['body_id'], req['point_world'])
    if op == 'smooth_dynamics':
        return obj.smooth_dynamics(req['state'], req['torque'])
    return obj.step(req['state'], req['torque'], req['interaction_force'], req['dt_s'])


def compare(op, got, want):
    """Byte comparison of two output dicts -> None when identical, else a summary."""
    diff = {}
    for f in OUT_FIELDS[op]:
        a = np.ascontiguousarray(got[f], dtype=np.float64)
        b = np.ascontiguousarray(want[f], dtype=np.float64)
        if a.shape != b.shape:
            diff[f] = {'shape': [list(a.shape), list(b.shape)]}
            continue
        if a.tobytes() != b.tobytes():
            ne = a.view(np.uint64) != b.view(np.uint64)
            absd = np.abs(a - b)
            with np.errstate(divide='ignore', invalid='ignore'):
                rel = np.where(b != 0, absd / np.abs(b), np.where(absd == 0, 0, np.inf))
            ulp = np.abs(a.view(np.int64).astype(np.float64) - b.view(np.int64).astype(np.float64))
            diff[f] = {'n_differ': int(ne.sum()), 'n': int(a.size), 'max_abs': float(np.nanmax(absd)),
                       'max_rel': float(np.nanmax(rel)), 'max_ulp_approx': float(ulp.max())}
    return diff or None


def summarize(results):
    """results: list of (op, group, status_ok_equal, detail_equal, diff|None)."""
    out = {}
    for op, group, st_eq, det_eq, diff in results:
        for key in (op, f'{op}@{group}', 'all'):
            r = out.setdefault(key, {'calls': 0, 'status_mismatch': 0, 'reason_mismatch': 0,
                                     'outputs_compared': 0, 'outputs_differ': 0, 'fields': {}})
            r['calls'] += 1
            r['status_mismatch'] += int(not st_eq)
            r['reason_mismatch'] += int(not det_eq)
            if diff is not False:
                r['outputs_compared'] += 1
            if diff:
                r['outputs_differ'] += 1
                for f, d in diff.items():
                    fr = r['fields'].setdefault(f, {'calls': 0, 'max_abs': 0.0, 'max_rel': 0.0})
                    fr['calls'] += 1
                    if 'max_abs' in d:
                        fr['max_abs'] = max(fr['max_abs'], d['max_abs'])
                        fr['max_rel'] = max(fr['max_rel'], d['max_rel'] if math.isfinite(d['max_rel']) else 1e300)
    return out


def observable_ref(status):
    """Reference status -> what a SupportClient caller observed: 'ok' or 'error:<Type>:<text>'.
    P1 recorded client-side refusals as 'error:client:<json text>' (all ValueError in the dataset)
    and service-side refusals as 'error:<kernel reason>'; the client turns the latter into
    ValueError('invalid support request')."""
    if status == 'ok':
        return 'ok'
    if status.startswith('error:client:'):
        return 'error:ValueError:' + status[len('error:client:'):]
    return 'error:ValueError:invalid support request'
