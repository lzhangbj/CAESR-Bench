"""Run a material submission using only the public case. No truth imports.

Control program v2 (case files with "control_schema": "d6.5-control-program-v2"). A case file prescribes only
designer parameters; the state-dependent controls are computed here, at run time, from the CURRENT solved state of
the material being run:

* displacement round ("displacement_program"): at the round's first frame the current shape is the start shape S;
  with c = mass-weighted centre of S, the round's grip-band targets at fraction u are
  S + u*((S - c) M^T + c - S + warp*w) [+ shear_direction*0.15*shear_strength*sin(pi u)*(S - c) with x and y swapped,
  for path_mode "shear"], w = (Y^2 - 0.1, 0, 0) on the flat initial coordinates (X, Y);
* force release ("reaction_release"): at the first frame of an unloading stage the grip-band reaction R of the
  current equilibrium is taken from the material's own stresses (energy gradient at the band nodes); frame k of n
  applies R*(n-k)/n ("remaining"); the unloaded frame applies zero force;
* spring probe ("spring_program"): at the probe's first frame the current full shape is the start shape C; the final
  anchor shape is G = C M^T + bump_height*sin(pi X) sin(pi Y) e_z; loading frames use C + anchor_fraction*(G - C),
  later frames use G, with the stated stiffness_scale (0 = springs removed);
* "free": equilibrium without loads.
The runtime-derived quantities are saved in checkpoint.json ("control_state") so that --resume continues exactly.
"""
import argparse
import json
import time
from pathlib import Path
import numpy as np
from scipy.sparse import csr_matrix
from .adapter import Environment, load_material
from .mesh import L, FORCE, MU, THICK

CONTROL_SCHEMA = 'd6.5-control-program-v2'
SHEAR_AMPLITUDE = .15


def _array(value):
    return None if value is None else np.asarray(value, dtype=float)


def displacement_targets(env, start, prog, u):
    M = np.asarray(prog['map'], dtype=float)
    center = env.mass @ start
    delta = (start - center) @ M.T + center - start
    delta[:, 0] += float(prog['warp']) * (env.X[:, 1] ** 2 - .1)
    target = start + u * delta
    if prog['path_mode'] == 'shear':
        target[:, :2] += (prog['shear_direction'] * SHEAR_AMPLITUDE * prog['shear_strength'] * np.sin(np.pi * u)
                          * (start - center)[:, [1, 0]])
    elif prog['path_mode'] != 'straight':
        raise ValueError('Unsupported path mode: ' + str(prog['path_mode']))
    return target


def probe_goal(env, common, prog):
    goal = common @ np.asarray(prog['map'], dtype=float).T
    goal[:, 2] += float(prog['bump_height']) * np.sin(np.pi * env.X[:, 0]) * np.sin(np.pi * env.X[:, 1])
    return goal


def band_reaction(env):
    """The current equilibrium's reaction at the grip band, from the material's own stresses."""
    _, g, info = env.energy(env.x)
    if info is None:
        raise RuntimeError('Invalid geometry at the end of loading')
    reaction = np.zeros_like(env.x)
    reaction[env.bound] = g[env.bound]
    return reaction


def enter_stage(env, d, row, live):
    """Runtime controls of a stage, computed from the current state at its first frame."""
    stage, mode = row['stage'], row['control']['mode']
    prog = d['control_programs'].get(stage)
    if mode == 'displacement_program':
        return {'stage': stage, 'start': env.x.copy()}
    if mode == 'reaction_release':
        if stage.startswith('unloading '):
            reaction = band_reaction(env)
            env.lastforces = reaction.copy()
            return {'stage': stage, 'reaction': reaction}
        return {'stage': stage, 'reaction': np.zeros_like(env.x)}
    if mode == 'spring_program':
        if prog is not None and prog.get('kind') == 'spring_probe':
            common = env.x.copy()
            return {'stage': stage, 'common': common, 'goal': probe_goal(env, common, prog)}
        if live.get('goal') is None:
            raise ValueError('Spring stage without a preceding probe load')
        return {'stage': stage, 'common': live['common'], 'goal': live['goal']}
    return {'stage': stage}


def _advance(env, d, row, live, stiffness):
    command = row['control']; mode = command['mode']
    if mode == 'displacement_program':
        prog = d['control_programs'][row['stage']]
        ids = np.asarray(prog['node_ids'], dtype=int)
        if not np.array_equal(ids, env.bound):
            env.lasttarget = None
        env.bound = ids
        P = np.column_stack([env.X[:, :2], np.ones(len(env.X))])
        values = displacement_targets(env, live['start'], prog, float(command['fraction']))[ids]
        target = P @ np.linalg.lstsq(P[ids], values, rcond=None)[0]
        target[ids] = values
        return env.advance(target=target)
    if mode == 'reaction_release':
        return env.advance(forces=live['reaction'] * float(command['remaining']))
    if mode == 'spring_program':
        scale = command['stiffness_scale']
        if scale > 0:
            u = float(command['anchor_fraction'])
            anchors = live['goal'] if u == 1. else live['common'] + u * (live['goal'] - live['common'])
            return env.solve(springs=(stiffness * scale, anchors))
        return env.solve()
    if mode == 'free':
        return env.solve()
    raise ValueError('Unsupported control mode: ' + mode)


def advance(env, d, row, live, stiffness):
    checkpoint = env.checkpoint()
    try:
        if live.get('stage') != row['stage']:
            live = enter_stage(env, d, row, live)
        return _advance(env, d, row, live, stiffness), live
    except Exception:
        env.restore(checkpoint)
        raise


def encode_live(live):
    return {k: (v.tolist() if isinstance(v, np.ndarray) else v) for k, v in live.items()}


def decode_live(data):
    return {k: (v if k == 'stage' else _array(v)) for k, v in (data or {}).items()}


def run(inputs, material, out, *, stop=None, resume=None):
    out = Path(out); out.mkdir(parents=True, exist_ok=False)
    d = json.loads(Path(inputs).read_text()); env = Environment(load_material(material))
    if d.get('control_schema') != CONTROL_SCHEMA:
        raise ValueError('Unsupported control schema')
    if not np.array_equal(np.asarray(d['mesh']['triangles']), env.tri) or not np.allclose(d['mesh']['rest'], env.X*L, rtol=0, atol=1e-14):
        raise ValueError('Fixed mesh mismatch')
    if d['initial_thickness_m'] != THICK:
        raise ValueError('Thickness mismatch')
    k = d['spring_stiffness_N_per_m']
    K = csr_matrix((k['data'], k['indices'], k['indptr']), shape=k['shape'])/(MU*THICK)
    start = 0; xs = [env.x*L]; ids = [0]; residuals = [0.]; live = {}
    if resume:
        cp = json.loads(Path(resume).read_text())
        if cp['case_id'] != d['id']:
            raise ValueError('Checkpoint case mismatch')
        env.restore(cp['environment']); start = cp['frame']; xs = [env.x*L]; ids = [start]; residuals = [0.]
        live = decode_live(cp.get('control_state'))
    end = len(d['controls'])-1 if stop is None else stop
    if not start <= end < len(d['controls']):
        raise ValueError('Invalid stop frame')
    begun = time.monotonic(); failure = None
    try:
        for index in range(start+1, end+1):
            row = d['controls'][index]
            if row['frame'] != index:
                raise ValueError('Noncontiguous control frames')
            (x, info, log), live = advance(env, d, row, live, K)
            xs.append(x*L); ids.append(index); residuals.append(log['residual'])
            if index % 40 == 0:
                print(d['id'], index, 'seconds', round(time.monotonic()-begun, 1), flush=True)
    except Exception as exc:
        failure = {'frame': len(ids)+start, 'error': type(exc).__name__+': '+str(exc)}
    np.savez_compressed(out/'trajectory.npz', x_m=np.asarray(xs), frame_ids=np.asarray(ids))
    (out/'checkpoint.json').write_text(json.dumps(dict(case_id=d['id'], frame=ids[-1], environment=env.checkpoint(),
                                                       control_state=encode_live(live))))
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
