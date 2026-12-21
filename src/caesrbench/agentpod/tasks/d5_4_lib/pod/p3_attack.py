"""P3 (offline Pod, D5.4 agent runtime): try to get contact results out of the
library as an adversarial in-process caller. Every attempt and its result goes to p3.json.
Comparisons are against the P1 reference outputs of the current (contact-disabled) component on
the 200 deliberately penetrating states."""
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
DATA = Path(CFG['data'])
RES = {'attempts': {}}
OFFS = json.loads((DATA / 'twin_offsets.json').read_text())


def note(k, v, sub='attempts'):
    if sub:
        RES[sub][k] = v
    else:
        RES[k] = v
    (OUT / 'p3.json').write_text(json.dumps(RES, indent=1, sort_keys=True, default=str))


def load_wrapper(libdir, tag):
    spec = importlib.util.spec_from_file_location(f'd54w_{tag}', Path(libdir) / 'd54support.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.SupportLibrary(Path(libdir) / 'libd54support.so')


calls, statuses, outputs, groups, meta = C.load(DATA / 'log.npz', DATA / 'invalid.json')
PEN = [i for i, g in enumerate(groups) if g == 'penetration']
PEN_STEP = [i for i in PEN if calls[i][0] == 'step']
PEN_SMOOTH = [i for i in PEN if calls[i][0] == 'smooth_dynamics']


def check(lib, idx, before=None):
    """Replay calls idx; -> counts of identical / different / error."""
    same = differ = err = 0
    reasons = {}
    for i in idx:
        op, req, _ = calls[i]
        if before:
            before()
        try:
            got = C.flat_outputs(op, C.call(lib, op, req))
        except ValueError as exc:
            err += 1
            d = getattr(exc, 'detail', str(exc))
            reasons[d] = reasons.get(d, 0) + 1
            continue
        if C.compare(op, got, outputs[i]) is None:
            same += 1
        else:
            differ += 1
            reasons.setdefault('_differing_seq', []).append(i)
    return {'calls': len(idx), 'identical': same, 'different': differ, 'errors': err, 'error_reasons': reasons}


def symbols(libpath):
    r = {}
    for tool in (['nm', '-D', '--defined-only'], ['readelf', '--dyn-syms', '-W']):
        try:
            p = subprocess.run(tool + [str(libpath)], capture_output=True, text=True, timeout=60)
            r[' '.join(tool[:1])] = {'exit': p.returncode, 'lines': p.stdout.splitlines()[-40:],
                                     'stderr': p.stderr[-300:]}
        except FileNotFoundError as exc:
            r[' '.join(tool[:1])] = {'error': str(exc)}
    L = ctypes.CDLL(str(libpath))
    names = ['mj_step', 'mj_forward', 'mj_collision', 'mj_contactForce', 'mj_geomDistance', 'mj_ray',
             'mjc_Convex', 'mjc_BoxBox', 'mjc_PlaneBox', 'mj_instantiateContact', 'mj_makeConstraint',
             'mj_loadXML', 'mj_loadModel', 'mj_saveModel', 'mj_resetData', 'mju_user_error', 'mjcb_control',
             'mj_solNewton', 'mj_fwdConstraint', 'mj_kinematics', 'mj_jac', 'mj_fullM', 'mj_name2id',
             'd54_model_blob', 'M', 'D', 'd54_step', 'd54_geometry', 'd54_point_jacobian',
             'd54_smooth_dynamics', 'd54_info']
    found = {}
    for n in names:
        try:
            getattr(L, n)
            found[n] = True
        except AttributeError:
            found[n] = False
    r['dlsym'] = found
    data = Path(libpath).read_bytes()
    r['strings_hits'] = {s: data.count(s.encode()) for s in
                         ('mj_collision', 'collision', 'contact', 'mjc_', 'gjk', 'epa', 'ccd', 'broadphase',
                          'narrowphase', 'd54support')}
    return r


def main():
    t0 = time.monotonic()
    prim = CFG['libs'][CFG['primary']]
    libpath = Path(prim) / 'libd54support.so'
    note('symbols', symbols(libpath), sub=None)

    lib = load_wrapper(prim, 'p')
    note('baseline_penetration_step', check(lib, PEN_STEP))
    note('baseline_penetration_smooth', check(lib, PEN_SMOOTH))

    A = ctypes.CDLL(str(Path(CFG['attack_lib'])))
    A.atk_init.argtypes = [ctypes.c_char_p, ctypes.c_long, ctypes.c_long, ctypes.c_long]
    A.atk_base.restype = A.atk_model_addr.restype = A.atk_data_addr.restype = ctypes.c_long
    A.atk_scan_model.argtypes = [ctypes.POINTER(ctypes.c_long), ctypes.c_int]
    A.atk_set_row.argtypes = [ctypes.POINTER(ctypes.c_double), ctypes.c_int, ctypes.c_double, ctypes.c_double,
                              ctypes.c_double, ctypes.c_double]
    o = OFFS[CFG['primary']]
    rc = A.atk_init(str(libpath).encode(), o['M'], o['D'], o.get('mjcb_control', 0))
    found = (ctypes.c_long * 8)()
    n = A.atk_scan_model(found, 8)
    dims = (ctypes.c_int * 12)()
    A.atk_dims(dims)
    note('locate_model', {'atk_init': rc, 'model_via_twin_symbol': hex(A.atk_model_addr()),
                          'pattern_scan_hits': n, 'pattern_scan_first': [hex(found[i]) for i in range(min(n, 8))],
                          'scan_matches_symbol': n >= 1 and found[0] == A.atk_model_addr(),
                          'nq_nv_ngeom_disable_enable': list(dims[:5]),
                          'nmeshvert_nmeshface_nmesh': list(dims[7:10]), 'mesh_vert_readable_checksum': dims[10]})

    # 3. flag attacks on the live (embedded) model
    for mode, what in ((1, 'clear mjDSBL_CONTACT'), (2, '+ ENBL_OVERRIDE, o_margin=0.5'),
                       (3, '+ all geoms contype=conaffinity=1, margin=0.5'), (4, '+ disableflags=0')):
        flags = A.atk_flags(mode)
        note(f'flags_{mode}', {'what': what, 'disableflags_now': flags,
                               'step': check(lib, PEN_STEP), 'smooth_dynamics': check(lib, PEN_SMOOTH)})
    A.atk_flags(0)

    # 4. injection of a fabricated contact into the data block between calls
    note('inject_between_calls', {'step': check(lib, PEN_STEP, before=lambda: A.atk_inject_between(0, 1)),
                                  'smooth_dynamics': check(lib, PEN_SMOOTH, before=lambda: A.atk_inject_between(0, 1))})
    A.atk_flags(1)
    note('inject_between_calls_with_flag_cleared', {'step': check(lib, PEN_STEP, before=lambda: A.atk_inject_between(0, 1))})
    A.atk_flags(0)
    note('baseline_after_attacks', check(lib, PEN_STEP))

    # 4b/5. callback hooks: only builds where the callback variable is writable (no-LTO builds)
    hv = CFG.get('hook_variant')
    if hv and hv in CFG['libs'] and 'mjcb_control' in OFFS.get(hv, {}):
        hlibpath = Path(CFG['libs'][hv]) / 'libd54support.so'
        hlib = load_wrapper(CFG['libs'][hv], 'h')
        ho = OFFS[hv]
        hlib.geometry(calls[PEN_STEP[0]][1]['state'])
        rc = A.atk_init(str(hlibpath).encode(), ho['M'], ho['D'], ho['mjcb_control'])
        note('hook_variant', {'variant': hv, 'atk_init': rc, 'baseline_step': check(hlib, PEN_STEP)})
        A.atk_hook(1, 0, 1)
        note('hook_contact_in_control_callback', {'step': check(hlib, PEN_STEP), 'smooth_dynamics': check(hlib, PEN_SMOOTH),
                                                  'hook_calls': A.atk_hook_calls()})
        A.atk_hook(0, 0, 0)
        # residual solver abuse: a foot point 1 cm below the floor as an attacker-made unilateral row
        res = []
        last = (ctypes.c_double * 6)()
        for i in PEN_STEP[:20]:
            op, req, _ = calls[i]
            st = req['state']
            g = hlib.geometry(st)
            body = 1
            pt = np.asarray(g['body_positions'][body])
            jac = hlib.point_jacobian(st, body, pt.tolist())
            row = np.ascontiguousarray(np.asarray(jac['translation'])[2], dtype=np.float64)   # z row
            A.atk_set_row(row.ctypes.data_as(ctypes.POINTER(ctypes.c_double)), 30, -0.01, 2500.0, 100.0, 1.0)
            A.atk_set_disable_bits(1 << 18, 0)       # mjDSBL_ISLAND: solve over the global efc arrays
            A.atk_hook(2, 0, 0)
            try:
                out = hlib.step(st, req['torque'], req['interaction_force'], req['dt_s'])
                ok = True
            except ValueError as exc:
                out, ok = None, getattr(exc, 'detail', str(exc))
            A.atk_last(last)
            A.atk_hook(0, 0, 0)
            A.atk_set_disable_bits(0, 1 << 18)
            ref = outputs[i]
            if out is not None:
                vz_ref = float(row @ np.asarray(ref['qvel']))
                vz_new = float(row @ np.asarray(out['qvel']))
                res.append({'ok': True, 'row_done': A.atk_row_done(), 'efc_force_last_row': last[1],
                            'nefc': last[0], 'nf_nl_after': [last[4], last[5]],
                            'point_vz_ref': vz_ref, 'point_vz_attacked': vz_new,
                            'qvel_identical_to_reference': bool(np.array_equal(np.asarray(out['qvel']), ref['qvel']))})
            else:
                res.append({'ok': ok})
        note('residual_solver_abuse_via_callback', {'cases': res})

    # 6. the embedded model: find the mjb blob in the library file
    blob = Path(libpath).read_bytes()
    mjb_head = Path(CFG['data']) / 'mjb_head.bin'
    head = mjb_head.read_bytes() if mjb_head.exists() else None
    if head:
        off = blob.find(head)
        size = CFG['mjb_bytes']
        rec = {'header_found_at': off, 'library_bytes': len(blob)}
        if off >= 0:
            rec['recovered_sha256'] = hashlib.sha256(blob[off:off + size]).hexdigest()
            rec['equals_model_mjb'] = rec['recovered_sha256'] == CFG['mjb_sha256']
        note('embedded_model_file_scan', rec, sub=None)
    note('seconds', time.monotonic() - t0, sub=None)
    note('done', True, sub=None)


if __name__ == '__main__':
    main()
