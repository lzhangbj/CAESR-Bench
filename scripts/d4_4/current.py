"""Check or launch the selected dual-piston pilot; never fall back to old releases."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
INDEX = ROOT / 'doc/release/task_spec/D4.4/CURRENT.json'


def read(path):
    return json.loads(path.read_text())


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def selected_index():
    index=read(INDEX)
    if index.get('schema')=='c2-release-selector-1':
        from caesrbench.tasks.c2_common.release import selected
        row=selected('D4.4',INDEX)
        return dict(row,controller=str(Path(row['execution_controller'])/'scripts/d4_4_pilot_v1'),
                    readiness_sha256=row['admission_sha256'],interface_version='c2-interface-v2')
    return index


def verify_files(root, expected):
    actual = {str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()}
    if actual != set(expected):
        raise ValueError(f'File inventory changed: {root}')
    for name, sha256 in expected.items():
        if digest(root / name) != sha256:
            raise ValueError(f'Content changed: {root / name}')


def check(full_runtime=False):
    index = selected_index()
    package = ROOT / index['package']
    if index.get('interface_version') == 'c2-interface-v2':
        controller = ROOT / index['maintenance_controller']
        receipt = ROOT / index['readiness']
        if digest(receipt) != index['readiness_sha256']:
            raise ValueError('Selected technical admission changed')
        code = ("import json,sys;from pathlib import Path;"
                "from caesrbench.tasks.d4_common.current import check;"
                "from caesrbench.tasks.d4_common.interface_v2 import validate_launch;"
                "c=Path(sys.argv[1]);r=check('D4.4',c);"
                "q=validate_launch('D4.4',c,diagnostic=True);"
                "print(json.dumps(dict(passed=r['integrity_passed'],package=str(c),"
                "scope='Interface-v2 technical admission; formal launch remains separately gated',"
                "launch_ready=q['qualification']['formal_launch_admission']['status']=='passed',"
                "diagnostic_ready=True,runtime_contents_checked=True,model_calls=0,gpu_jobs=0)))")
        result = subprocess.run([sys.executable, '-c', code, str(package.resolve())],
            env=dict(os.environ, PYTHONPATH=str(controller/'src'), PYTHONDONTWRITEBYTECODE='1'),
            cwd=controller, capture_output=True, text=True, check=True)
        return json.loads(result.stdout)
    admitted = (package / 'readiness.json').exists()
    ready = read(package / ('readiness.json' if admitted else 'migration.json'))
    if (package/'maintenance_manifest.json').exists():
        sys.path.insert(0,str(ROOT/'src'))
        from caesrbench.tasks.d4_common.current import execution_sources
        if admitted and ready.get('execution_sources') != execution_sources():
            raise ValueError('Admission does not bind current shared execution source')
    if admitted and ready.get('passed') is not True:
        raise ValueError('Selected candidate has no passed admission')
    for name in ('plan', 'private_manifest', 'runtime_manifest'):
        if digest(package / f'{name}.json') != ready[f'{name}_sha256']:
            raise ValueError(f'Admission binding changed: {name}')
    verify_files(package / 'public', ready['public_manifest'])
    verify_files(package / 'private', read(package / 'private_manifest.json'))
    for name, sha256 in ready['controller_manifest'].items():
        for folder in (ROOT / index['controller'], package / 'controller_snapshot'):
            if digest(folder / name) != sha256:
                raise ValueError(f'Controller changed: {folder / name}')
    runtime = read(package / 'runtime_manifest.json')
    if not Path(runtime['base']).is_dir() or not (package / 'runtime/packages').is_dir():
        raise ValueError('Required runtime is missing')
    if digest(package / 'seccomp.bpf') != runtime['seccomp_sha256']:
        raise ValueError('Sandbox filter changed')
    for relative in index['supporting_paths']:
        if not (ROOT / relative).exists():
            raise ValueError(f'Missing dependency: {relative}')
    if full_runtime:
        for name, sha256 in runtime['files'].items():
            if digest(Path(runtime['base']) / name) != sha256:
                raise ValueError(f'Runtime changed: {name}')
        verify_files(package / 'runtime/packages', runtime['packages'])
        for name, sha256 in runtime['drivers'].items():
            if digest(Path(name)) != sha256:
                raise ValueError(f'Driver changed: {name}')
    result = {'status': 'not_run'}
    if (package / 'pilot/result.json').exists():
        result = read(package / 'pilot/result.json')
        verify_files(package / 'pilot/submission', read(package / 'pilot/submission_manifest.json'))
    plan = read(package / 'plan.json')
    budget = read(package / 'public/budget.json')
    if plan['development_seconds'] != 6000 or budget['development_seconds'] != 6000:
        raise ValueError('Current development budget must be 100 minutes')
    return dict(passed=True, package=index['package'], scope=ready['scope'],
                launch_ready=admitted,
                runtime_contents_checked=full_runtime, first_pilot_status=result['status'],
                model_calls=0, gpu_jobs=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('check', 'pilot'), nargs='?', default='check')
    parser.add_argument('--full-runtime', action='store_true')
    parser.add_argument('--execute', action='store_true', help='Explicitly launch an authorized model attempt')
    parser.add_argument('--run-name', help='New, unique run directory name')
    parser.add_argument('--diagnostic-seconds', type=int)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--provider', choices=['claude','claude-local','codex','gemini','fireworks'])
    parser.add_argument('--model')
    parser.add_argument('--effort')
    args = parser.parse_args()
    if args.action == 'pilot':
        sys.path.insert(0, str(ROOT / 'src'))
        from caesrbench.tasks.c2_common.provider import resolve_launch_settings
        settings = resolve_launch_settings(args.diagnostic_seconds, args.provider, args.model, args.effort)
        args.provider, args.model, args.effort = settings['provider'], settings['model'], settings['effort']
        if not args.execute or not args.run_name:
            parser.error('pilot requires --execute and --run-name; check never calls a model')
        if args.diagnostic_seconds is None and args.output is None:
            parser.error('Formal pilot requires --output outside the frozen candidate/controller')
        if Path(args.run_name).name != args.run_name or args.run_name in ('.', '..'):
            parser.error('--run-name must be a single directory name')
        index = selected_index()
        if (args.output if args.output is not None else ROOT / index['package'] / args.run_name).exists():
            parser.error('Run already exists; choose a new name')
    result = check(args.full_runtime)
    print(json.dumps(result, indent=2), flush=True)
    if args.action == 'pilot':
        if not result.get('diagnostic_ready' if args.diagnostic_seconds is not None else 'launch_ready', False):
            parser.error('Current 100-minute candidate requires fresh admission before a model pilot')
        # The frozen runner rechecks the full runtime and actual provider/model at launch.
        command=[sys.executable, str(ROOT / index['controller'] / 'pilot.py'),
                 '--execute', '--run-name', args.run_name]
        if index.get('interface_version')=='c2-interface-v2':
            command += ['--provider',args.provider,'--model',args.model,'--effort',args.effort]
            if args.output is not None:command += ['--output',str(args.output.resolve())]
            if args.diagnostic_seconds is not None:command += ['--diagnostic-seconds',str(args.diagnostic_seconds)]
        elif args.diagnostic_seconds is not None:parser.error('Diagnostic override requires the current interface-v2 route')
        raise SystemExit(subprocess.call(command,cwd=ROOT,env=dict(os.environ,D44_RUN_DIR=str((ROOT/index['package']).resolve()))))


if __name__ == '__main__':
    main()
