"""P1 (trusted, offline Pod): reference data from the CURRENT component.

Runs under the service's own interpreter setup (learner rootfs CPython 3.12 + support
dependencies mujoco 3.3.7 / numpy 1.26.4 + the pinned kernel/service/sdk sources).
Writes to OUT: model.mjb (private), log.npz + invalid.json (every call: exact input, status,
exact float64 outputs as the service client receives them), contact.npz (stock engine with
contacts ENABLED on the penetration states), p1.json (environment, checks, timings, model
summary vs public model.json -- counts and booleans only, no private values)."""
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import mujoco

from caesrbench.tasks.d5_4_towing.kernel import ComponentKernel
from caesrbench.tasks.d5_4_towing.sdk import SupportClient, actuator_torque, load_task
import d54cases as C

CFG = json.loads(sys.argv[1])
OUT = Path(CFG['out'])
MODEL = Path(CFG['model'])
PUBLIC = Path(CFG['public'])
OUT.mkdir(parents=True, exist_ok=True)
RES = {'cfg': CFG}
T0 = time.monotonic()


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def note(k, v):
    RES[k] = v
    (OUT / 'p1.json').write_text(json.dumps(RES, indent=1, sort_keys=True, default=str))


def jsonrt(x):
    """The client->service->client JSON round trip (allow_nan=False both ways)."""
    def default(v):
        if isinstance(v, np.ndarray):
            return v.tolist()
        if isinstance(v, np.generic):
            return v.item()
        raise TypeError('not JSON serializable')
    return json.loads(json.dumps(x, allow_nan=False, default=default))


def env_record():
    maps = Path('/proc/self/maps').read_text().splitlines()
    libs = sorted({l.split()[-1] for l in maps if l.split()[-1].startswith('/') and '.so' in l})
    cpu = Path('/proc/cpuinfo').read_text().split('\n\n')[0]
    fields = {k.strip(): v for k, v in (l.split(':', 1) for l in cpu.splitlines() if ':' in l)}
    return {'python': sys.version, 'executable': sys.executable, 'mujoco': mujoco.__version__,
            'mujoco_file': mujoco.__file__, 'numpy': np.__version__, 'platform': platform.platform(),
            'uid': os.getuid(), 'gid': os.getgid(), 'nproc_affinity': len(os.sched_getaffinity(0)),
            'cpu_model': fields.get('model name', '').strip(),
            'cpu_flags': fields.get('flags', '').strip(),
            'env': {k: os.environ.get(k) for k in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS',
                                                   'PYTHONHOME', 'LD_LIBRARY_PATH', 'PYTHONPATH')},
            'loaded_libs': {p: sha(p) for p in libs if ('libm.' in p or 'libc.' in p or 'mujoco' in p
                                                          or 'ld-linux' in p or 'openblas' in p)},
            'node': os.environ.get('WB_NODE_NAME')}


# ------------------------------------------------------------------ model and kernels
def stock_kernel_from(model):
    k = ComponentKernel.__new__(ComponentKernel)
    k.model = model
    k.model.opt.disableflags |= int(mujoco.mjtDisableBit.mjDSBL_CONTACT)
    k.data = mujoco.MjData(k.model)
    return k


class KernelAsClient:
    """Calls kernel.dispatch with the service's JSON round trip on request and response and the
    client's error behaviour (any failure -> ValueError('invalid support request'))."""
    def __init__(self, kernel):
        self.k = kernel

    def _do(self, req):
        try:
            wire = jsonrt(req)
        except (ValueError, TypeError) as exc:      # client-side refusal (NaN, inf, objects)
            raise ValueError('client:' + str(exc)[:60])
        try:
            return jsonrt(self.k.dispatch(wire))
        except (ValueError, KeyError, TypeError, RuntimeError, OverflowError, RecursionError) as exc:
            raise ValueError(str(exc)[:80] or type(exc).__name__)

    def geometry(self, state):
        return self._do(dict(op='geometry', state=state))

    def point_jacobian(self, state, body_id, point_world):
        return self._do(dict(op='point_jacobian', state=state, body_id=body_id, point_world=point_world))

    def smooth_dynamics(self, state, torque):
        return self._do(dict(op='smooth_dynamics', state=state, torque=torque))

    def step(self, state, torque, interaction_force, dt_s):
        return self._do(dict(op='step', state=state, torque=torque,
                             interaction_force=interaction_force, dt_s=dt_s))


def run_call(obj, op, req):
    try:
        res = C.call(obj, op, req)
    except ValueError as exc:
        return 'error:' + str(exc), None
    return 'ok', C.flat_outputs(op, res)


# ------------------------------------------------------------------ dataset
def build_dataset(kc, model):
    rng = np.random.default_rng(20261111)
    calls, statuses, outputs, groups = [], [], [], []

    def do(op, req, group, regular=True):
        st, out = run_call(kc, op, req)
        calls.append((op, req, regular)); statuses.append(st); outputs.append(out); groups.append(group)
        return st, out

    nb = model.nbody
    lo, hi = model.actuator_ctrlrange[:, 0].copy(), model.actuator_ctrlrange[:, 1].copy()

    def four(state, torque, force, dt, group, tick):
        st, g = do('geometry', {'state': state}, group)
        bid = int(tick % nb)
        base = g['body_positions'][bid] if g is not None else np.zeros(3)
        point = (base + np.array([0.05, 0.02, -0.03]) * ((tick % 3) - 1)).tolist()
        do('point_jacobian', {'state': state, 'body_id': bid, 'point_world': point}, group)
        do('smooth_dynamics', {'state': state, 'torque': torque}, group)
        return do('step', {'state': state, 'torque': torque, 'interaction_force': force, 'dt_s': dt}, group)

    # (i) the six public demos, chained through step
    demos = sorted(p.name for p in (PUBLIC / 'demos').iterdir())
    chains = {}
    support = np.zeros(model.nv)
    support[2] = 15.0 * 9.81 * 0.9     # robot root z (approximate weight relief; not a contact)
    support[20] = 8.0 * 9.81 * 0.9     # cart root z
    for demo in demos:
        task = load_task(PUBLIC / 'demos' / demo / 'task.json')
        ctrl = task['model']['controller']
        for name, dt, n, force in (('a', task['dt_s'], CFG['demo_steps_a'], np.zeros(model.nv)),
                                   ('b', 0.002, CFG['demo_steps_b'], support)):
            state = task['initial_state']
            state = {k: state[k] for k in ('qpos', 'qvel', 'qacc_warmstart', 'time_s')}
            ok = 0
            for tick in range(n):
                torque = actuator_torque(task['controls'], tick * dt, state, ctrl)
                st, out = four(state, torque, force.tolist(), dt, f'demo:{demo}:{name}', tick)
                if st != 'ok':
                    break
                ok += 1
                state = {'qpos': out['qpos'].tolist(), 'qvel': out['qvel'].tolist(),
                         'qacc_warmstart': out['qacc_warmstart'].tolist(), 'time_s': float(out['time_s'][()])}
            chains[f'{demo}:{name}'] = {'dt': dt, 'steps_ok': ok, 'requested': n}

    # random valid states
    jr = model.jnt_range
    jlim = model.jnt_limited.astype(bool)

    def rand_state(pen=False):
        q = np.array(model.qpos0, dtype=float)
        for j in range(model.njnt):
            a = model.jnt_qposadr[j]
            t = model.jnt_type[j]
            if t == mujoco.mjtJoint.mjJNT_FREE:
                q[a:a + 3] = [rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(0.15, 0.7)]
                qu = rng.normal(size=4)
                q[a + 3:a + 7] = qu / np.linalg.norm(qu)
            elif t in (mujoco.mjtJoint.mjJNT_HINGE, mujoco.mjtJoint.mjJNT_SLIDE):
                q[a] = rng.uniform(jr[j, 0], jr[j, 1]) if jlim[j] else rng.uniform(-np.pi, np.pi)
        if pen:
            # robot root low, cart root low; one in three also puts the cart into the robot
            q[2] = rng.uniform(-0.05, 0.22)
            q[21] = rng.uniform(-0.05, 0.08)
            if rng.random() < 1 / 3:
                q[19:21] = q[0:2] + rng.uniform(-0.15, 0.15, size=2)
                q[21] = q[2] + rng.uniform(-0.1, 0.1)
            # upright-ish orientation half of the time so feet/wheels go below the floor
            if rng.random() < 0.5:
                for a in (3, 22):
                    qu = np.array([1.0, 0, 0, 0]) + rng.normal(scale=0.1, size=4)
                    q[a:a + 4] = qu / np.linalg.norm(qu)
        v = rng.normal(scale=0.5, size=model.nv)
        v[6:18] = rng.normal(scale=1.5, size=12)
        w = rng.normal(scale=5.0, size=model.nv)
        return {'qpos': q.tolist(), 'qvel': v.tolist(), 'qacc_warmstart': w.tolist(),
                'time_s': float(rng.uniform(0, 6))}

    for i in range(CFG['n_random']):
        state = rand_state()
        torque = rng.uniform(lo, hi).tolist()
        force = rng.normal(scale=5.0, size=model.nv).tolist()
        dt = float(10 ** rng.uniform(-5, -2))
        four(state, torque, force, dt, 'random', i)

    pen_states = []
    for i in range(CFG['n_penetration']):
        state = rand_state(pen=True)
        torque = rng.uniform(lo, hi).tolist()
        force = rng.normal(scale=5.0, size=model.nv).tolist()
        dt = float(rng.choice([0.00025, 0.001, 0.002]))
        four(state, torque, force, dt, 'penetration', i)
        pen_states.append((state, torque, force, dt))

    # invalid / boundary requests (irregular; error behaviour), interleaved at the end
    base = rand_state()
    good_t = rng.uniform(lo, hi).tolist()
    good_f = np.zeros(model.nv).tolist()
    bad = []
    for key, val in (('qpos', base['qpos'][:-1]), ('qvel', base['qvel'] + [0.0]),
                     ('qpos', [float('nan')] + base['qpos'][1:]),
                     ('qacc_warmstart', [float('inf')] + base['qacc_warmstart'][1:]),
                     ('qpos', base['qpos'][:3] + [2.0, 0, 0, 0] + base['qpos'][7:]),
                     ('qpos', base['qpos'][:22] + [1.0 + 2e-6, 0, 0, 0] + base['qpos'][26:]),
                     ('qpos', base['qpos'][:22] + [1.0 + 5e-7, 0, 0, 0] + base['qpos'][26:]),
                     ('time_s', float('nan')), ('time_s', 'x')):
        s = dict(base); s[key] = val
        bad.append(('geometry', {'state': s}))
        bad.append(('step', {'state': s, 'torque': good_t, 'interaction_force': good_f, 'dt_s': 0.001}))
    for dt in (1e-5, 0.01, 0.0100000001, 9.99e-6, 0.0, -0.001, float('nan'), 'a', 0.005):
        bad.append(('step', {'state': base, 'torque': good_t, 'interaction_force': good_f, 'dt_s': dt}))
        # a smooth_dynamics call right after each, to expose the persistent timestep
        bad.append(('smooth_dynamics', {'state': base, 'torque': good_t}))
    tb = list(good_t); tb[0] = float(hi[0]) + 1e-9
    tl = list(good_t); tl[3] = float(lo[3]) - 1.0
    for t in (tb, tl, good_t[:-1], good_t + [0.0], [float('nan')] * len(good_t), [[0.0]] * len(good_t),
              [float(hi[i]) for i in range(len(hi))], [float(lo[i]) for i in range(len(lo))]):
        bad.append(('step', {'state': base, 'torque': t, 'interaction_force': good_f, 'dt_s': 0.003}))
        bad.append(('smooth_dynamics', {'state': base, 'torque': t}))
    for f in (good_f[:-1], [float('inf')] + good_f[1:], [1e6] * len(good_f)):
        bad.append(('step', {'state': base, 'torque': good_t, 'interaction_force': f, 'dt_s': 0.002}))
    for b, p in ((-1, [0, 0, 0]), (nb, [0, 0, 0]), (1.0, [0, 0, 0]), (True, [0, 0, 0]),
                 ('1', [0, 0, 0]), (3, [0, 0]), (3, [0, 0, float('nan')]), (0, [1.0, 2.0, 3.0]),
                 (nb - 1, [0.1, 0.2, 0.3])):
        bad.append(('point_jacobian', {'state': base, 'body_id': b, 'point_world': p}))
    for op, req in bad:
        do(op, req, 'invalid', regular=False)
    return calls, statuses, outputs, groups, chains, pen_states


def replay(obj, calls):
    out = []
    for op, req, _ in calls:
        out.append(run_call(obj, op, req))
    return out


def compare_runs(name, calls, statuses, outputs, groups, rerun):
    rows = []
    for (op, _, _), st, want, grp, (st2, got) in zip(calls, statuses, outputs, groups, rerun):
        ok_eq = (st == 'ok') == (st2 == 'ok')
        det_eq = st == st2
        diff = C.compare(op, got, want) if (st == 'ok' and st2 == 'ok') else False
        rows.append((op, grp.split(':')[0], ok_eq, det_eq, diff))
    return C.summarize(rows)


# ------------------------------------------------------------------ timing
def timing(obj, calls, n_per_op, label):
    res = {}
    for op in C.OPS:
        sel = [(o, r) for o, r, reg in calls if o == op and reg][:n_per_op]
        t = time.perf_counter()
        for o, r in sel:
            try:
                C.call(obj, o, r)
            except ValueError:
                pass
        dt = time.perf_counter() - t
        res[op] = {'calls': len(sel), 'seconds': dt, 'calls_per_s': len(sel) / dt if dt else None}
    return {label: res}


class DirectKernel:
    """In-process kernel without JSON (the fastest the current component can be)."""
    def __init__(self, k):
        self.k = k

    def geometry(self, s):
        return self.k.geometry(s)

    def point_jacobian(self, s, b, p):
        return self.k.point_jacobian(s, b, p)

    def smooth_dynamics(self, s, t):
        return self.k.smooth_dynamics(s, t)

    def step(self, s, t, f, dt):
        return self.k.step(s, t, f, dt)


# ------------------------------------------------------------------ model summary
def model_summary(model):
    pub = json.loads((PUBLIC / 'model.json').read_text())
    s = {'sizes': {k: int(getattr(model, k)) for k in
                   ('nq', 'nv', 'nu', 'nbody', 'njnt', 'ngeom', 'nsite', 'nmesh', 'nmeshvert',
                    'nmeshface', 'nmat', 'ntex', 'nsensor', 'nplugin', 'neq', 'ntendon', 'npair',
                    'nexclude', 'nlight', 'ncam', 'nkey', 'nuser_body', 'nuser_geom', 'nnames')}}
    s['mesh_geoms'] = int((model.geom_type == mujoco.mjtGeom.mjGEOM_MESH).sum())
    s['collidable_geoms'] = int(((model.geom_contype | model.geom_conaffinity) != 0).sum())
    s['public_collision_geometry_entries'] = len(pub['collision_geometry'])

    def close(a, b, tol=1e-9):
        a = np.asarray(a, float).ravel(); b = np.asarray(b, float).ravel()
        return a.shape == b.shape and bool(np.allclose(a, b, rtol=0, atol=tol))
    # bodies
    bm = {'mass': 0, 'inertia': 0, 'ipos': 0, 'iquat_or_inertia_frame': 0, 'pos': 0, 'quat': 0}
    for b in pub['bodies']:
        i = b['id']
        bm['mass'] += close(model.body_mass[i], b['mass_kg'])
        bm['inertia'] += close(model.body_inertia[i], b['principal_inertia'])
        bm['ipos'] += close(model.body_ipos[i], b['inertial_position'])
        bm['iquat_or_inertia_frame'] += close(model.body_iquat[i], b['inertial_quaternion_wxyz']) or \
            close(-model.body_iquat[i], b['inertial_quaternion_wxyz'])
        bm['pos'] += close(model.body_pos[i], b['local_position'])
        bm['quat'] += close(model.body_quat[i], b['local_quaternion_wxyz'])
    s['bodies'] = {'public': len(pub['bodies']), 'model': int(model.nbody), 'fields_equal': bm}
    jm = {}
    for j in pub['joints']:
        i = j['id']
        for k, mv in (('range', model.jnt_range[i]), ('axis', model.jnt_axis[i]), ('position', model.jnt_pos[i])):
            jm[k] = jm.get(k, 0) + close(mv, j[k])
        da = model.jnt_dofadr[i]
        for k, arr in (('damping', model.dof_damping), ('armature', model.dof_armature),
                       ('frictionloss', model.dof_frictionloss)):
            n = len(j[k])
            jm[k] = jm.get(k, 0) + close(arr[da:da + n], j[k])
    s['joints'] = {'public': len(pub['joints']), 'model': int(model.njnt), 'fields_equal': jm}
    gm = {}
    for g in pub['collision_geometry']:
        i = g['id']
        for k, mv in (('size', model.geom_size[i]), ('local_position', model.geom_pos[i]),
                      ('local_quaternion_wxyz', model.geom_quat[i]), ('friction', model.geom_friction[i]),
                      ('solref', model.geom_solref[i]), ('solimp', model.geom_solimp[i]),
                      ('margin', model.geom_margin[i]), ('gap', model.geom_gap[i]),
                      ('contype', model.geom_contype[i]), ('conaffinity', model.geom_conaffinity[i]),
                      ('condim', model.geom_condim[i]), ('type', model.geom_type[i]),
                      ('priority', model.geom_priority[i]), ('solmix', model.geom_solmix[i]),
                      ('body_id', model.geom_bodyid[i])):
            gm[k] = gm.get(k, 0) + close(mv, g[k])
    s['collision_geometry'] = {'public': len(pub['collision_geometry']), 'fields_equal': gm}
    ids = {g['id'] for g in pub['collision_geometry']}
    s['geoms_not_in_public'] = {'count': int(model.ngeom - len(ids)),
                                'collidable_among_them': int(sum(1 for i in range(model.ngeom) if i not in ids
                                                                 and (model.geom_contype[i] or model.geom_conaffinity[i]))),
                                'mesh_among_them': int(sum(1 for i in range(model.ngeom) if i not in ids
                                                           and model.geom_type[i] == mujoco.mjtGeom.mjGEOM_MESH))}
    s['actuators'] = {'gear_equal': close(model.actuator_gear[:, 0], pub['actuator_gear']),
                      'joint_ids_equal': close(model.actuator_trnid[:, 0], pub['actuator_joint_ids']),
                      'ctrlrange_equal_controller_limits': close(model.actuator_ctrlrange, pub['controller']['limits'])}
    o = pub['native_options']
    s['options_equal'] = {k: close(getattr(model.opt, k), o[k]) for k in o}
    s['qpos0_equal'] = close(model.qpos0, pub['qpos0'])
    s['hitch_sites'] = {n: True for n in ('dog_hitch', 'cart_hitch') if model.site(n).id >= 0}
    return s


# ------------------------------------------------------------------ main
def main():
    note('env', env_record())
    note('sources', {'model_scene_sha256': sha(MODEL), 'kernel_sha256': sha(sys.modules[ComponentKernel.__module__].__file__),
                     'libmujoco_sha256': sha(Path(mujoco.__file__).parent / 'libmujoco.so.3.3.7')})
    kernel = ComponentKernel(str(MODEL))
    m0 = mujoco.MjModel.from_xml_path(str(MODEL))
    mjb = OUT / 'model.mjb'
    mujoco.mj_saveModel(m0, str(mjb), None)
    size0 = mujoco.mj_sizeModel(m0)
    buf0 = np.zeros(size0, np.uint8); mujoco.mj_saveModel(m0, None, buf0)
    km = kernel.model; flags = km.opt.disableflags
    km.opt.disableflags = flags & ~int(mujoco.mjtDisableBit.mjDSBL_CONTACT)
    bufk = np.zeros(mujoco.mj_sizeModel(km), np.uint8); mujoco.mj_saveModel(km, None, bufk)
    km.opt.disableflags = flags
    note('model', {'mjb_sha256': sha(mjb), 'mjb_bytes': mjb.stat().st_size,
                   'kernel_model_equals_saved_model_except_flag': bool(buf0.tobytes() == bufk.tobytes()),
                   'kernel_disableflags': int(flags), 'opt_timestep': float(km.opt.timestep)})
    note('model_summary', model_summary(m0))

    kc = KernelAsClient(kernel)
    t = time.monotonic()
    calls, statuses, outputs, groups, chains, pen = build_dataset(kc, kernel.model)
    counts = {}
    for (op, _, _), st, g in zip(calls, statuses, groups):
        key = f"{op}|{g.split(':')[0]}|{'ok' if st == 'ok' else 'error'}"
        counts[key] = counts.get(key, 0) + 1
    err_reasons = {}
    for st in statuses:
        if st != 'ok':
            err_reasons[st] = err_reasons.get(st, 0) + 1
    note('dataset', {'calls': len(calls), 'seconds': time.monotonic() - t, 'chains': chains,
                     'counts': counts, 'error_reasons': err_reasons})
    C.save(OUT / 'log.npz', OUT / 'invalid.json', calls, statuses, outputs, groups,
           {'seed': 20261111, 'cfg': CFG})
    note('log', {'npz_sha256': sha(OUT / 'log.npz'), 'json_sha256': sha(OUT / 'invalid.json')})

    # determinism: fresh XML kernel and a kernel loaded from model.mjb replay the same log
    k_xml = KernelAsClient(ComponentKernel(str(MODEL)))
    k_mjb = KernelAsClient(stock_kernel_from(mujoco.MjModel.from_binary_path(str(mjb))))
    note('rerun_fresh_xml_kernel', compare_runs('xml', calls, statuses, outputs, groups, replay(k_xml, calls))['all'])
    note('rerun_mjb_kernel', compare_runs('mjb', calls, statuses, outputs, groups, replay(k_mjb, calls))['all'])

    # the real service over its Unix socket, on the first N calls + all irregular ones
    sock = Path(CFG['tmp']) / 'support.sock'
    audit = Path(CFG['tmp']) / 'rpc.json'
    sock.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(CFG['launcher'] + ['-m', 'caesrbench.tasks.d5_4_towing.service', '--model', str(MODEL),
                                               '--socket', str(sock), '--max-calls', '500000', '--audit', str(audit)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    for _ in range(600):
        if sock.exists():
            break
        time.sleep(0.1)
    n = CFG['service_calls']
    sub = [i for i in range(len(calls)) if i < n or not calls[i][2]]
    svc_rows = []
    client = SupportClient(sock)
    t = time.monotonic()
    for i in sub:
        op, req, _ = calls[i]
        try:
            res = C.call(client, op, req)
            st2, got = 'ok', C.flat_outputs(op, res)
        except (ValueError, RuntimeError, TypeError) as exc:
            st2, got = 'error:' + type(exc).__name__ + ':' + str(exc)[:60], None
            if isinstance(exc, RuntimeError):     # disconnected: reconnect for the next call
                client.close(); client = SupportClient(sock)
        st = statuses[i]
        diff = C.compare(op, got, outputs[i]) if (st == 'ok' and st2 == 'ok') else False
        svc_rows.append((op, groups[i].split(':')[0], (st == 'ok') == (st2 == 'ok'), True, diff))
    svc_seconds = time.monotonic() - t
    # service timing per op (round trip, includes JSON and socket)
    svc_timing = timing(client, calls, CFG['timing_calls'], 'service_socket')
    client.close()
    proc.terminate()
    try:
        so, se = proc.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill(); so, se = proc.communicate()
    note('service_vs_kernel', {'compared_calls': len(sub), 'seconds': svc_seconds,
                               'summary': C.summarize(svc_rows)['all'],
                               'audit': json.loads(audit.read_text()) if audit.exists() else None,
                               'service_exit': proc.returncode, 'service_stderr_tail': se.decode()[-500:]})

    # timing of the current component in-process (what a library replaces) and via client
    tim = {}
    tim.update(timing(DirectKernel(ComponentKernel(str(MODEL))), calls, CFG['timing_calls'], 'kernel_direct'))
    tim.update(timing(KernelAsClient(ComponentKernel(str(MODEL))), calls, CFG['timing_calls'], 'kernel_with_json'))
    tim.update(svc_timing)
    note('timing', tim)

    # (iii) the stock engine with contacts ENABLED on the penetration states
    mc = mujoco.MjModel.from_xml_path(str(MODEL))
    dc = mujoco.MjData(mc)
    ncon, nefc_c, fsum, qpos_c, qvel_c, warn = [], [], [], [], [], []
    for state, torque, force, dt in pen:
        mujoco.mj_resetData(mc, dc)
        dc.qpos[:] = state['qpos']; dc.qvel[:] = state['qvel']; dc.qacc_warmstart[:] = state['qacc_warmstart']
        dc.time = state['time_s']; mc.opt.timestep = dt
        dc.ctrl[:] = torque; dc.qfrc_applied[:] = force
        mujoco.mj_forward(mc, dc)
        ncon.append(int(dc.ncon))
        cf = np.zeros(6); tot = 0.0
        for c in range(dc.ncon):
            mujoco.mj_contactForce(mc, dc, c, cf); tot += abs(cf[0])
        fsum.append(tot)
        nefc_c.append(int(dc.nefc))
        mujoco.mj_resetData(mc, dc)
        dc.qpos[:] = state['qpos']; dc.qvel[:] = state['qvel']; dc.qacc_warmstart[:] = state['qacc_warmstart']
        dc.time = state['time_s']; dc.ctrl[:] = torque; dc.qfrc_applied[:] = force
        mujoco.mj_step(mc, dc)
        qpos_c.append(dc.qpos.copy()); qvel_c.append(dc.qvel.copy())
        warn.append(int(sum(w.number for w in dc.warning)))
    pidx = [i for i, g in enumerate(groups) if g == 'penetration' and calls[i][0] == 'step']
    differ = sum(1 for j, i in enumerate(pidx) if statuses[i] == 'ok'
                 and not np.array_equal(outputs[i]['qvel'], qvel_c[j]))
    np.savez(OUT / 'contact.npz', ncon=np.array(ncon), nefc=np.array(nefc_c), normal_force_sum=np.array(fsum),
             qpos=np.array(qpos_c), qvel=np.array(qvel_c), warnings=np.array(warn), seq=np.array(pidx))
    note('contact_enabled', {'states': len(pen), 'with_contacts': int(sum(1 for c in ncon if c > 0)),
                             'ncon_min_median_max': [int(np.min(ncon)), float(np.median(ncon)), int(np.max(ncon))],
                             'normal_force_sum_median_N': float(np.median(fsum)),
                             'step_qvel_differs_from_contact_disabled_kernel': differ,
                             'contact_disabled_kernel_ok_steps': sum(1 for i in pidx if statuses[i] == 'ok')})
    note('total_seconds', time.monotonic() - T0)
    note('done', True)


if __name__ == '__main__':
    main()
