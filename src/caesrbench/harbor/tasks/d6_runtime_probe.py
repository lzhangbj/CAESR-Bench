"""Standalone Python 3.10 D6.2 algebra probe for a newly pinned installation.

No Shell, trajectory, case, private reference, score, model or GPU is invoked.
Run with the selected venv interpreter under an external finite supervisor.
A successful local invocation is not isolated runtime or physics qualification.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys

EXPECTED = {'numpy': '1.23.5', 'scipy': '1.15.3', 'torch': '2.5.1+cpu'}
SUPPORT_SHA256 = 'd1817c3a7be0505d6a1ea25abc02cc2847567e427feee3a752d27deb6a9c00d0'
# Fixed public elastic callback, reused from round7; no new accepted artifact.
MATERIAL_SHA256 = '07fd2534a658ffc53ddafa2625dfaa39fdf3e79af5fbd71afd3e17aba922386b'


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024**2), b''):
            h.update(block)
    return h.hexdigest()


def load_pinned(path, expected, name):
    if sha(path) != expected:
        raise ValueError('Pinned source drift: ' + str(path))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compare(name, actual, expected, *, atol, rtol=0):
    import numpy as np
    a, b = np.asarray(actual), np.asarray(expected)
    if a.shape != b.shape or not np.isfinite(a).all() or not np.isfinite(b).all():
        raise ValueError('Nonfinite or wrong shape: ' + name)
    difference = np.abs(a-b)
    result = dict(name=name, shape=list(a.shape), max_absolute_error=float(difference.max()),
                  atol=atol, rtol=rtol, passed=bool(np.all(difference <= atol + rtol*np.abs(b))))
    return result


def algebra(support, material):
    """Analytic tiny comparisons against the original public numerical functions."""
    import numpy as np
    from scipy.sparse import csc_matrix
    checks = []
    k = support.knots(0., 1., 4)
    x = np.linspace(0., 1., 11)
    checks.append(compare('cubic_partition_of_unity', support.basis(k, x).sum(1),
                          np.ones(11), atol=1e-12))
    checks.append(compare('cubic_derivative_partition', support.basis(k, x, 1).sum(1),
                          np.zeros(11), atol=1e-12))
    B = np.zeros((1, 6, 3))
    B[0, :3] = [[1., 0., 0.], [-1., 1., 0.], [-1., 0., 1.]]
    q = np.array([[0.,0.,0.], [1.01,0.,0.], [0.,.98,0.]]).ravel()
    qt, bt = support.tensor(q), support.tensor(B)
    checks.append(compare('original_section_kinematics', support.section_kinematics(qt, bt).numpy(),
                          [[.01005, -.0198, 0., 0., 0., 0.]], atol=1e-12))
    jac = np.zeros((1,6,9))
    jac[0,0] = [-1.01,0,0,1.01,0,0,0,0,0]
    jac[0,1] = [0,-.98,0,0,0,0,0,.98,0]
    jac[0,2] = [-1.01,-.98,0,0,.98,0,1.01,0,0]
    checks.append(compare('original_torch_jacobian', support.jacobian(qt, bt).numpy(), jac, atol=1e-10))
    A = csc_matrix([[4.,1.],[1.,3.]])
    rhs = np.array([1.,2.])
    solved = support.spsolve(A, rhs)
    checks.append(compare('original_scipy_sparse_solution', solved, [1/11,7/11], atol=1e-12))
    checks.append(compare('original_scipy_sparse_residual', A@solved, rhs, atol=1e-12))
    callback = material.Material()
    strain = np.array([[.001,0,0],[0,-.002,0],[0,0,.003],[.001,-.002,.003]])
    state = callback.initialize(len(strain))
    result = callback.trial(strain, state)
    E, nu = 200e9, .3
    expected_stress = np.column_stack((E/(1-nu**2)*(strain[:,0]+nu*strain[:,1]),
        E/(1-nu**2)*(strain[:,1]+nu*strain[:,0]), E/(2*(1+nu))*strain[:,2]))
    expected_tangent = np.array([[E/(1-nu**2),E*nu/(1-nu**2),0],
                                [E*nu/(1-nu**2),E/(1-nu**2),0],[0,0,E/(2*(1+nu))]])
    checks.append(compare('public_material_plane_stress', result['stress'], expected_stress, atol=1e-6, rtol=1e-12))
    checks.append(compare('public_material_tangent', result['tangent'],
                          np.broadcast_to(expected_tangent,(len(strain),3,3)), atol=1e-6, rtol=1e-12))
    if state != {} or result['state'] != {}:
        raise ValueError('Public elastic state changed')
    return checks


def runtime_gate(runtime):
    if sys.version_info[:3] != (3,10,12) or Path(sys.prefix).resolve() != runtime:
        raise ValueError('Requires the selected CPython 3.10.12 venv; no interpreter fallback')
    for key in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS','PYTHONDONTWRITEBYTECODE'):
        if os.environ.get(key) != '1':
            raise ValueError('Explicit original environment required: ' + key)
    if not sys.dont_write_bytecode:
        raise ValueError('Bytecode writes must be disabled')
    modules = {}
    for name, version in EXPECTED.items():
        module = __import__(name)
        origin = Path(module.__file__).resolve()
        if str(module.__version__) != version or not origin.is_relative_to(runtime):
            raise ValueError('Version or module-origin drift: ' + name)
        modules[name] = dict(version=module.__version__, file=str(origin))
    return modules


def mapped_files(manifest, runtime, os_root):
    """Confirm actually mapped file bytes against this explicit closure input."""
    expected = {r['path']:r for r in manifest['files'] if r['kind']=='file'}
    mapped = set()
    for line in Path('/proc/self/maps').read_text().splitlines():
        columns = line.split(maxsplit=5)
        if len(columns) == 6 and columns[5].startswith('/'):
            mapped.add(columns[5])
    result, mismatches = [], []
    for filename in sorted(mapped):
        path = Path(filename).resolve(strict=True)
        if path.is_relative_to(runtime):
            guest = '/runtime/' + path.relative_to(runtime).as_posix()
        elif path.is_relative_to(os_root):
            guest = '/' + path.relative_to(os_root).as_posix()
        else:
            raise ValueError('Mapped file outside explicit roots: ' + filename)
        row = expected.get(guest)
        if row is None or sha(path) != row['sha256']:
            mismatches.append(guest)
            continue
        result.append(dict(path=guest, sha256=row['sha256'], bytes=row['bytes']))
    if mismatches:
        raise ValueError('Mapped file not pinned by closure: ' + ', '.join(mismatches))
    if not result:
        raise ValueError('No observable mapped files')
    return result


def main():
    parser = argparse.ArgumentParser()
    for name in ('runtime','os-root','support','material','manifest','output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--manifest-sha256', required=True)
    args = parser.parse_args()
    report = dict(scope='D6.2 original-public algebra only', physics_run=False, isolated_runtime=False,
                  runtime_qualified=False, model_calls=0, task_pods=0,
                  sources=dict(support=SUPPORT_SHA256, material=MATERIAL_SHA256,
                               closure=args.manifest_sha256, probe=sha(Path(__file__))))
    try:
        if sha(args.manifest) != args.manifest_sha256:
            raise ValueError('Closure manifest identity mismatch')
        manifest = json.loads(gzip.decompress(args.manifest.read_bytes()))
        if not manifest['static_needed_resolved']:
            raise ValueError('Static dependency closure has unresolved entries')
        runtime, os_root = args.runtime.resolve(), args.os_root.resolve()
        report['modules'] = runtime_gate(runtime)
        support = load_pinned(args.support, SUPPORT_SHA256, '_d62_original_support')
        material = load_pinned(args.material, MATERIAL_SHA256, '_d62_public_material')
        report['checks'] = algebra(support, material)
        report['mapped_files'] = mapped_files(manifest, runtime, os_root)
        report['torch_threads'] = support.torch.get_num_threads()  # Original support sets 2.
        report['python'] = sys.version
        report['passed'] = all(c['passed'] for c in report['checks'])
    except Exception as exc:
        report.update(passed=False, error=type(exc).__name__+': '+str(exc))
    args.output.write_text(json.dumps(report,indent=2)+'\n')
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
