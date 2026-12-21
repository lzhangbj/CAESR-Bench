"""Verify the current frozen GPU package without running a model or simulation."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DEFAULT_RELEASE = ROOT / 'artifacts/d5_5/gpu_release_20261023'


def execution_sources():
    """Conservative current controller closure; never narrow it to silence drift."""
    folders = ('src/caesrbench/runtime', 'src/caesrbench/agents',
               'src/caesrbench/perception', 'src/caesrbench/tasks/c2_visual',
               'src/caesrbench/tasks/c2_common', 'src/caesrbench/tasks/d4_common',
               'src/caesrbench/tasks/d4_1_rigid_collision', 'src/caesrbench/tasks/d4_2',
               'src/caesrbench/tasks/d4_3_cloth', 'src/caesrbench/tasks/d5_common',
               'src/caesrbench/tasks/d5_5_coupling')
    paths = {p for folder in folders for p in (ROOT/folder).rglob('*.py')}
    for name in ('pilot.py', 'pilot_time_only.py', 'development.py',
                 'development_time_only.py', 'pilot_model.py', 'pilot_tools.py',
                 'preview_state.py', 'score_pilot.py', 'geometry.py'):
        p = ROOT/'scripts/d5_5_gpu_plugin'/name
        if p.is_file():
            paths.add(p)
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(paths)}


def inspect(release=DEFAULT_RELEASE):
    release = Path(release).resolve()
    manifest = json.loads((release / 'manifest.json').read_text())
    if not manifest.get('frozen') or 'controller_sha256' not in manifest:
        raise ValueError('a frozen GPU plugin manifest is required')
    public = release / 'public'
    actual = {str(p.relative_to(public)) for p in public.rglob('*') if p.is_file()}
    if actual != set(manifest['public_files']):
        raise ValueError('public inventory differs from frozen manifest')
    for name, entry in manifest['public_files'].items():
        p = public / name
        if p.is_symlink() or not p.resolve().is_relative_to(public):
            raise ValueError('public path escape: ' + name)
        if hashlib.sha256(p.read_bytes()).hexdigest() != entry['sha256']:
            raise ValueError('public hash mismatch: ' + name)
    differences = {}
    current = {}
    for name, digest in manifest['controller_sha256'].items():
        p = ROOT / name
        current[name] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
        if current[name] != digest:
            differences[name] = dict(expected=digest, current=current[name])
    closure = execution_sources()
    unbound = sorted(set(closure) - set(manifest['controller_sha256']))
    return dict(public_integrity_passed=True, public_files=len(manifest['public_files']),
                frozen_manifest_sha256=hashlib.sha256((release/'manifest.json').read_bytes()).hexdigest(),
                historical_numeric_gates=manifest.get('numeric_gates'),
                historical_evidence_preserved=True,
                frozen_controller_matches=not differences,
                current_source_admitted=not differences and not unbound,
                controller_differences=differences,model_calls=0,
                unbound_current_dependencies=unbound, current_dependency_sha256=closure,
                identity_scope='Conservative current controller closure; not a new qualification',
                note='Preserve historical hashes. Changed controller requires new admission before pilot.')


def verify(release=DEFAULT_RELEASE):
    result = inspect(release)
    if not result['current_source_admitted']:
        raise ValueError('controller changed or dependencies unbound since qualification: ' +
                         ', '.join(sorted(set(result['controller_differences']) |
                                          set(result['unbound_current_dependencies']))))
    return json.loads((Path(release)/'manifest.json').read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    check = sub.add_parser('verify')
    check.add_argument('release', type=Path, nargs='?', default=DEFAULT_RELEASE)
    status = sub.add_parser('inspect')
    status.add_argument('release', type=Path, nargs='?', default=DEFAULT_RELEASE)
    args = parser.parse_args()
    if args.action == 'inspect':
        print(json.dumps(inspect(args.release),indent=2))
    else:
        manifest = verify(args.release)
        print(json.dumps(dict(verified=True, public_files=len(manifest['public_files']), model_calls=0)))


if __name__ == '__main__':
    main()
