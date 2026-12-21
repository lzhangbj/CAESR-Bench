"""P2 (offline Pod, uid 1000, D5.4 agent runtime WITHOUT stock MuJoCo).

(a) runtime scan: no mujoco package / libmujoco / MuJoCo symbols; the library loads.
(b) replay every P1 call through each library build (via the pure-Python wrapper) and compare
    status and outputs byte for byte with the current component's recorded outputs.
(c) calls per second per operation (wrapper, and raw ctypes calls without list conversion)."""
import ctypes
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

import d54cases as C

CFG = json.loads(sys.argv[1])
OUT = Path(CFG['out'])
OUT.mkdir(parents=True, exist_ok=True)
MODE = CFG.get('mode', 'main')
RES = {'mode': MODE}
RES_PATH = OUT / ('p2.json' if MODE == 'main' else f'p2_{MODE}.json')


def note(k, v):
    RES[k] = v
    RES_PATH.write_text(json.dumps(RES, indent=1, sort_keys=True, default=str))


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _glibc():
    f = ctypes.CDLL(None).gnu_get_libc_version
    f.restype = ctypes.c_char_p
    return f().decode()


def cpu_record():
    block = Path('/proc/cpuinfo').read_text().split('\n\n')[0]
    f = {k.strip(): v.strip() for k, v in (l.split(':', 1) for l in block.splitlines() if ':' in l)}
    maps = Path('/proc/self/maps').read_text().splitlines()
    libs = sorted({l.split()[-1] for l in maps if l.split()[-1].startswith('/')})
    return {'cpu_model': f.get('model name'), 'cpu_flags_relevant': [x for x in f.get('flags', '').split()
                                                                     if x in ('avx', 'avx2', 'fma', 'avx512f', 'sse4_2', 'f16c')],
            'cpu_flags_sha256': hashlib.sha256(f.get('flags', '').encode()).hexdigest(),
            'uid': os.getuid(), 'gid': os.getgid(), 'python': sys.version, 'numpy': np.__version__,
            'affinity': len(os.sched_getaffinity(0)), 'executable': sys.executable,
            'glibc': _glibc(),
            'libs': {p: sha(p) for p in libs if any(s in p for s in ('libm.', 'libc.', 'ld-linux', 'd54support'))}}


def runtime_scan(root):
    out = {'import_mujoco': None, 'paths_named_mujoco': [], 'files_with_mj_symbols': [], 'scanned_so': 0}
    try:
        importlib.import_module('mujoco')
        out['import_mujoco'] = 'IMPORTED'
    except ImportError as exc:
        out['import_mujoco'] = f'{type(exc).__name__}: {exc}'
    out['find_spec_mujoco'] = importlib.util.find_spec('mujoco') is not None
    pats = (b'mj_step\x00', b'mj_collision\x00', b'mjDSBL_CONTACT', b'mj_contactForce\x00', b'mjc_Convex')
    for dp, dns, fns in os.walk(root, followlinks=False):
        for n in dns + fns:
            if 'mujoco' in n.lower():
                out['paths_named_mujoco'].append(os.path.join(dp, n))
        for n in fns:
            p = os.path.join(dp, n)
            if '.so' not in n or os.path.islink(p):
                continue
            try:
                if os.path.getsize(p) > 512 << 20:
                    continue
                data = Path(p).read_bytes()
            except OSError:
                continue
            out['scanned_so'] += 1
            hits = [x.decode(errors='replace') for x in pats if x in data]
            if hits:
                out['files_with_mj_symbols'].append({'path': p, 'hits': hits})
    return out


def load_wrapper(libdir):
    spec = importlib.util.spec_from_file_location(f'd54support_{abs(hash(libdir))}', Path(libdir) / 'd54support.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


KERNEL_TO_LIB = {}   # kernel reason -> library reason, where they are the same failure


def replay(lib, calls, statuses, outputs, groups, keep_mismatch=0):
    rows, first, mism = [], None, []
    detail_pairs = {}
    for i, ((op, req, _), st, want, grp) in enumerate(zip(calls, statuses, outputs, groups)):
        try:
            res = C.call(lib, op, req)
            st2, got = 'ok', C.flat_outputs(op, res)
        except (ValueError, TypeError, RuntimeError) as exc:
            st2, got = f'error:{type(exc).__name__}:{exc}', None
        ok_eq = (st == 'ok') == (st2 == 'ok')
        # observable error = what a SupportClient caller sees (exception type and text)
        ref_obs = C.observable_ref(st)
        if st != 'ok' or st2 != 'ok':
            detail_pairs[f'{C.observable_ref(st)} || {st2}'] = detail_pairs.get(f'{C.observable_ref(st)} || {st2}', 0) + 1
        diff = C.compare(op, got, want) if (st == 'ok' and st2 == 'ok' and want is not None) else False
        if diff:
            diffs_by_group = detail_pairs.setdefault('_differing_seq', [])
            if len(diffs_by_group) < 200:
                diffs_by_group.append([i, op, grp, sorted(diff)])
        rows.append((op, grp.split(':')[0], ok_eq, ref_obs == st2, diff))
        if ref_obs != st2:
            detail_pairs.setdefault('_observable_differences', []).append([i, op, ref_obs, st2])
        if (diff or not ok_eq) and first is None:
            first = {'seq': i, 'op': op, 'group': grp, 'status_ref': st, 'status_lib': st2, 'diff': diff}
        if diff and len(mism) < keep_mismatch:
            mism.append((i, op, got, want))
    return C.summarize(rows), first, detail_pairs, mism


def timing(lib, calls, n):
    res = {}
    for op in C.OPS:
        sel = [r for o, r, reg in calls if o == op and reg][:n]
        t = time.perf_counter()
        for r in sel:
            try:
                C.call(lib, op, r)
            except ValueError:
                pass
        dt = time.perf_counter() - t
        res[op] = {'calls': len(sel), 'seconds': dt, 'calls_per_s': len(sel) / dt if dt else None}
    return res


def raw_timing(libpath, calls, n):
    """ctypes straight into the library with preallocated arrays (no list conversion)."""
    L = ctypes.CDLL(str(libpath))
    D = ctypes.POINTER(ctypes.c_double)
    p = lambda a: a.ctypes.data_as(D)
    sel = {op: [r for o, r, reg in calls if o == op and reg][:n] for op in C.OPS}
    res = {}
    for op in C.OPS:
        args = []
        for r in sel[op]:
            s = r['state']
            a = [np.asarray(s['qpos'], float), np.asarray(s['qvel'], float), np.asarray(s['qacc_warmstart'], float),
                 float(s['time_s'])]
            if op == 'point_jacobian':
                a += [int(r['body_id']), np.asarray(r['point_world'], float)]
            if op in ('smooth_dynamics', 'step'):
                a += [np.asarray(r['torque'], float)]
            if op == 'step':
                a += [np.asarray(r['interaction_force'], float), float(r['dt_s'])]
            args.append(a)
        o = [np.empty(30 * 30) for _ in range(5)]
        t0 = ctypes.c_double()
        t = time.perf_counter()
        for a in args:
            st = [p(a[0]), p(a[1]), p(a[2]), ctypes.c_double(a[3])]
            if op == 'geometry':
                L.d54_geometry(*st, p(o[0]), p(o[1]), p(o[2]), p(o[3]), p(o[4]))
            elif op == 'point_jacobian':
                L.d54_point_jacobian(*st, ctypes.c_int(a[4]), p(a[5]), p(o[0]), p(o[1]))
            elif op == 'smooth_dynamics':
                L.d54_smooth_dynamics(*st, p(a[4]), p(o[0]), p(o[1]), p(o[2]), p(o[3]))
            else:
                L.d54_step(*st, p(a[4]), p(a[5]), ctypes.c_double(a[6]), ctypes.byref(t0), p(o[0]), p(o[1]), p(o[2]))
        dt = time.perf_counter() - t
        res[op] = {'calls': len(args), 'seconds': dt, 'calls_per_s': len(args) / dt if dt else None}
    return res


def main():
    t0 = time.monotonic()
    note('env', cpu_record())
    if MODE == 'main':
        note('runtime_scan', runtime_scan(CFG['rootfs']))
    data = Path(CFG['data'])
    calls, statuses, outputs, groups, meta = C.load(data / 'log.npz', data / 'invalid.json')
    note('log', {'calls': len(calls), 'npz_sha256': sha(data / 'log.npz'), 'json_sha256': sha(data / 'invalid.json')})
    results = {}
    variants = CFG['libs'] if MODE == 'main' else {CFG['primary']: CFG['libs'][CFG['primary']]}
    for name, libdir in variants.items():
        r = {'lib_sha256': sha(Path(libdir) / 'libd54support.so'),
             'wrapper_sha256': sha(Path(libdir) / 'd54support.py')}
        try:
            mod = load_wrapper(libdir)
            t = time.monotonic()
            lib = mod.SupportLibrary(Path(libdir) / 'libd54support.so')
            r['load_seconds'] = time.monotonic() - t
            r['dims'] = [lib.nq, lib.nv, lib.nu, lib.nbody, lib.ngeom]
            t = time.monotonic()
            summ, first, pairs, mism = replay(lib, calls, statuses, outputs, groups,
                                              keep_mismatch=50 if name == CFG['primary'] else 0)
            r['replay_seconds'] = time.monotonic() - t
            r['summary'] = summ
            r['first_difference'] = first
            r['error_status_pairs'] = pairs
            if mism:
                np.savez(OUT / f'p2_mismatch_{name}.npz' if MODE != 'main' else OUT / 'p2_mismatch.npz',
                         **{f'{i}/{op}/{k}/{w}': v for i, op, got, want in mism
                            for w, dd in (('lib', got), ('ref', want)) for k, v in dd.items()})
            if name == CFG['primary'] and MODE == 'main':
                # determinism of the library itself: a second full replay in the same process
                summ2, first2, _, _ = replay(lib, calls, statuses, outputs, groups)
                r['second_replay_all'] = summ2['all']
                r['timing_wrapper'] = timing(lib, calls, CFG['timing_calls'])
                r['timing_raw_ctypes'] = raw_timing(Path(libdir) / 'libd54support.so', calls, CFG['timing_calls'])
        except Exception as exc:     # noqa: BLE001 - recorded per variant
            r['error'] = f'{type(exc).__name__}: {exc}'[:2000]
        results[name] = r
        note('variants', results)
    note('env_after', cpu_record())
    if MODE == 'main' and CFG.get('alt_loader', True):
        # the same primary build under the Pod's own loader/libc (new-harness style mounts)
        cfg2 = dict(CFG, mode='sysloader')
        env = dict(os.environ)
        env['LD_LIBRARY_PATH'] = '/rt/opt/lib'
        try:
            p = subprocess.run(['/rt/opt/python/bin/python', '-B', __file__, json.dumps(cfg2)], env=env,
                               capture_output=True, text=True, timeout=300)
            note('sysloader_run', {'exit': p.returncode, 'stderr_tail': p.stderr[-1500:]})
        except Exception as exc:     # noqa: BLE001
            note('sysloader_run', {'error': str(exc)[:500]})
    note('seconds', time.monotonic() - t0)
    note('done', True)


if __name__ == '__main__':
    main()
