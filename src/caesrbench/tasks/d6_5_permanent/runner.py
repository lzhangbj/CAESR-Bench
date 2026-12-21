"""Run a material submission using only the public case. No truth imports."""
import argparse
import json
import time
from pathlib import Path
import numpy as np
from scipy.sparse import csr_matrix
from .adapter import Environment, load_material
from .mesh import L, FORCE, MU, THICK


def _advance(env, command, stiffness):
    mode = command['mode']
    if mode == 'distributed_displacement':
        ids = np.asarray(command['node_ids'], dtype=int)
        if not np.array_equal(ids, env.bound):
            env.lasttarget = None
        env.bound = ids
        P = np.column_stack([env.X[:, :2], np.ones(len(env.X))])
        values = np.asarray(command['position_m']) / L
        target = P @ np.linalg.lstsq(P[ids], values, rcond=None)[0]
        target[ids] = values
        return env.advance(target=target)
    if mode == 'distributed_force':
        return env.advance(forces=np.asarray(command['force_N'])/FORCE)
    if mode == 'distributed_spring':
        scale = command['stiffness_scale']
        if scale > 0:
            return env.solve(springs=(stiffness*scale, np.asarray(command['anchor_m'])/L))
        return env.solve()
    if mode == 'free':
        return env.solve()
    raise ValueError('Unsupported control mode: '+mode)


def advance(env, command, stiffness):
    checkpoint = env.checkpoint()
    try:
        return _advance(env, command, stiffness)
    except Exception:
        env.restore(checkpoint)
        raise


def run(inputs, material, out, *, stop=None, resume=None):
    out = Path(out); out.mkdir(parents=True, exist_ok=False)
    d = json.loads(Path(inputs).read_text()); env = Environment(load_material(material))
    if not np.array_equal(np.asarray(d['mesh']['triangles']), env.tri) or not np.allclose(d['mesh']['rest'], env.X*L, rtol=0, atol=1e-14):
        raise ValueError('Fixed mesh mismatch')
    if d['initial_thickness_m'] != THICK:
        raise ValueError('Thickness mismatch')
    k = d['spring_stiffness_N_per_m']
    K = csr_matrix((k['data'], k['indices'], k['indptr']), shape=k['shape'])/(MU*THICK)
    start = 0; xs = [env.x*L]; ids = [0]; residuals = [0.]
    if resume:
        cp = json.loads(Path(resume).read_text())
        if cp['case_id'] != d['id']:
            raise ValueError('Checkpoint case mismatch')
        env.restore(cp['environment']); start = cp['frame']; xs = [env.x*L]; ids = [start]; residuals = [0.]
    end = len(d['controls'])-1 if stop is None else stop
    if not start <= end < len(d['controls']):
        raise ValueError('Invalid stop frame')
    begun = time.monotonic(); failure = None
    try:
        for index in range(start+1, end+1):
            row = d['controls'][index]
            if row['frame'] != index:
                raise ValueError('Noncontiguous control frames')
            x, info, log = advance(env, row['control'], K)
            xs.append(x*L); ids.append(index); residuals.append(log['residual'])
            if index % 40 == 0:
                print(d['id'], index, 'seconds', round(time.monotonic()-begun, 1), flush=True)
    except Exception as exc:
        failure = {'frame': len(ids)+start, 'error': type(exc).__name__+': '+str(exc)}
    np.savez_compressed(out/'trajectory.npz', x_m=np.asarray(xs), frame_ids=np.asarray(ids))
    (out/'checkpoint.json').write_text(json.dumps(dict(case_id=d['id'], frame=ids[-1], environment=env.checkpoint())))
    receipt = dict(case_id=d['id'], completed=failure is None and end==len(d['controls'])-1,
        requested_complete=failure is None, failure=failure, frames=len(ids), start=start, end=ids[-1],
        elapsed_seconds=time.monotonic()-begun, max_residual=max(residuals), model_calls=0)
    (out/'run.json').write_text(json.dumps(receipt, indent=2))
    if failure:
        raise RuntimeError(str(failure))
    return receipt


def main():
    p = argparse.ArgumentParser(); p.add_argument('--inputs', required=True); p.add_argument('--material', required=True)
    p.add_argument('--out', required=True); p.add_argument('--stop', type=int); p.add_argument('--resume')
    a=p.parse_args(); print(json.dumps(run(a.inputs,a.material,a.out,stop=a.stop,resume=a.resume)))

if __name__ == '__main__':
    main()
