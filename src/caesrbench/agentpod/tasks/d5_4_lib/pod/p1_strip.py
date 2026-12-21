"""Trusted offline Pod, stock runtime as P1: strip visual/naming data.

Loads scene.xml exactly as the service kernel does, zeroes every array that only serves
visualisation or naming (sizes and address arrays kept), saves model_stripped.mjb, resolves the
by-name ids the library needs (hitch sites) for build time, checks the stripped model gives the
same outputs as the service kernel on the original model (all P1 calls), and writes probe data
(windows of the original mesh arrays, original name strings) for the recoverability search.
OUT: model_stripped.mjb, strip.json, probe.npz, probe_names.json  (all private)."""
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np
import mujoco

from caesrbench.tasks.d5_4_towing.kernel import ComponentKernel
import d54cases as C
from p1_reference import KernelAsClient, run_call, stock_kernel_from

CFG = json.loads(sys.argv[1])
OUT = Path(CFG['out']); OUT.mkdir(parents=True, exist_ok=True)
MODEL = Path(CFG['model'])
RES = {}


def note(k, v):
    RES[k] = v
    (OUT / 'strip.json').write_text(json.dumps(RES, indent=1, sort_keys=True, default=str))


PREFIXES = ('mesh_', 'tex_', 'mat_', 'skin_', 'hfield_')
INT_DATA = {'mesh_face', 'mesh_facenormal', 'mesh_facetexcoord', 'mesh_graph', 'mesh_polyvert',
            'mesh_polymap', 'skin_face', 'skin_bonevertid', 'skin_vertadr'}   # index data, not addresses
KEEP = {'tex_type', 'tex_colorspace', 'tex_height', 'tex_width', 'tex_nchannel', 'hfield_nrow',
        'hfield_ncol', 'mat_texid', 'skin_matid', 'skin_group'}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def main():
    t0 = time.monotonic()
    m = mujoco.MjModel.from_xml_path(str(MODEL))      # as kernel.py does (flag set by the library)
    sites = {n: int(m.site(n).id) for n in ('dog_hitch', 'cart_hitch')}
    names_buf = bytes(np.asarray(m.names).tobytes()) if not isinstance(m.names, (bytes, bytearray)) else bytes(m.names)
    paths_buf = bytes(np.asarray(m.paths).tobytes()) if not isinstance(m.paths, (bytes, bytearray)) else bytes(m.paths)
    # probe data from the ORIGINAL arrays
    rng = np.random.default_rng(7)
    vert = np.asarray(m.mesh_vert, dtype=np.float32).reshape(-1, 3)
    norm = np.asarray(m.mesh_normal, dtype=np.float32).reshape(-1, 3)
    face = np.asarray(m.mesh_face, dtype=np.int32).reshape(-1, 3)
    probes = {}
    for key, arr in (('vert', vert), ('normal', norm)):
        starts = rng.choice(max(1, len(arr) - 4), size=min(2000, max(1, len(arr) - 4)), replace=False)
        w = np.stack([arr[s:s + 4].ravel() for s in starts])            # 4 vertices = 12 floats
        keep = np.array([len(np.unique(x)) >= 6 for x in w])
        probes[f'{key}_f32'] = w[keep].astype(np.float32)
        probes[f'{key}_f64'] = w[keep].astype(np.float64)
    starts = rng.choice(len(face) - 4, size=2000, replace=False)
    probes['face_i32'] = np.stack([face[s:s + 4].ravel() for s in starts]).astype(np.int32)
    np.savez(OUT / 'probe.npz', **probes)
    names = sorted({s for s in names_buf.split(b'\0') if len(s) >= 4} | {s for s in paths_buf.split(b'\0') if len(s) >= 4})
    (OUT / 'probe_names.json').write_text(json.dumps([s.decode('latin-1') for s in names]))

    # zero the visual / naming arrays
    zeroed = {}
    for name in sorted(dir(m)):
        if not name.startswith(PREFIXES) or name in KEEP:
            continue
        try:
            a = getattr(m, name)
        except Exception:      # noqa: BLE001
            continue
        if not isinstance(a, np.ndarray) or a.size == 0:
            continue
        if name.endswith(('adr', 'num')) and name not in INT_DATA:
            continue
        if a.dtype.kind in 'fu' or name in INT_DATA:
            if not a.flags.writeable:
                zeroed[name] = {'error': 'not writeable'}
                continue
            zeroed[name] = {'bytes': int(a.nbytes), 'dtype': str(a.dtype), 'shape': list(a.shape),
                            'nonzero_before': int(np.count_nonzero(a))}
            a[...] = 0
    # mesh-derived bounding volumes (BVH nodes of mesh geoms only)
    bvh_bytes = 0
    for i in range(m.nmesh):
        adr, num = int(m.mesh_bvhadr[i]), int(m.mesh_bvhnum[i])
        if adr >= 0 and num > 0:
            m.bvh_aabb[adr:adr + num] = 0
            bvh_bytes += m.bvh_aabb[adr:adr + num].nbytes
    zeroed['bvh_aabb[mesh ranges]'] = {'bytes': bvh_bytes}
    size = mujoco.mj_sizeModel(m)
    buf = np.zeros(size, np.uint8)
    mujoco.mj_saveModel(m, None, buf)
    raw = bytearray(buf.tobytes())
    for label, b in (('names', names_buf), ('paths', paths_buf)):
        if not b:
            continue
        pos = raw.find(b)
        count = raw.count(b)
        zeroed[label] = {'bytes': len(b), 'occurrences_in_mjb': count}
        if count != 1:
            zeroed[label]['error'] = 'not unique in mjb'
            continue
        raw[pos:pos + len(b)] = bytes(len(b))
    out = OUT / 'model_stripped.mjb'
    out.write_bytes(bytes(raw))
    ms = mujoco.MjModel.from_binary_path(str(out))
    names_left = bytes(np.asarray(ms.names).tobytes()) if not isinstance(ms.names, (bytes, bytearray)) else bytes(ms.names)
    note('zeroed', zeroed)
    note('zeroed_total_bytes', int(sum(v.get('bytes', 0) for v in zeroed.values())))
    note('sites_by_name', sites)
    note('stripped', {'sha256': sha(bytes(raw)), 'bytes': len(raw), 'loads': True,
                      'names_all_zero': names_left.count(0) == len(names_left),
                      'mesh_vert_all_zero': not np.any(ms.mesh_vert),
                      'nq_nv_nu_nbody_ngeom_nsite': [ms.nq, ms.nv, ms.nu, ms.nbody, ms.ngeom, ms.nsite],
                      'original_names_bytes': len(names_buf), 'original_paths_bytes': len(paths_buf)})
    note('probe', {k: list(v.shape) for k, v in probes.items()} | {'names': len(names)})
    # sanity: kernel on ORIGINAL model vs stock engine on STRIPPED model, all P1 calls
    data = Path(CFG['data'])
    calls, statuses, outputs, groups, meta = C.load(data / 'log.npz', data / 'invalid.json')
    ks = KernelAsClient(stock_kernel_from(mujoco.MjModel.from_binary_path(str(out))))
    ko = KernelAsClient(ComponentKernel(str(MODEL)))
    diff = st_mis = 0
    n = 0
    for (op, req, _), st, want in zip(calls, statuses, outputs):
        s1, o1 = run_call(ko, op, req)
        s2, o2 = run_call(ks, op, req)
        n += 1
        st_mis += int(s1 != s2) + int(s1 != st)
        if s1 == 'ok' and s2 == 'ok' and (C.compare(op, o2, o1) or (want is not None and C.compare(op, o1, want))):
            diff += 1
    note('sanity_original_kernel_vs_stripped_stock', {'calls': n, 'outputs_differ': diff, 'status_mismatch': st_mis})
    note('seconds', time.monotonic() - t0)
    note('done', True)


if __name__ == '__main__':
    main()
