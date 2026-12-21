"""Current C1 development launcher. Preparation/preflight never call a model."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from functools import partial

from .agent_time import DEFAULT_AGENT_SECONDS, TIME_POLICY
from .c1_release import registry, repository_root, case_path


def read(path):
    return json.loads(Path(path).read_text())


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False, default=str) + '\n')
    temporary.replace(path)


def inventory(root):
    result = {}
    for path in sorted(Path(root).rglob('*')):
        if '__pycache__' in path.parts or path.suffix == '.pyc':
            continue
        if path.is_symlink():
            raise ValueError('Linked source/input is not allowed: ' + str(path))
        if path.is_file():
            with path.open('rb') as stream:
                result[path.relative_to(root).as_posix()] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return result


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def source_identity():
    return digest(inventory(repository_root() / 'src/caesrbench'))


def timing(budget):
    budget.update(agent_time_policy=TIME_POLICY, development_seconds=DEFAULT_AGENT_SECONDS,
                  reminder_interval_seconds=1200, finalization_warning_seconds=600,
                  extra_five_minute_warning=False, submission_deadline_utc=None)
    return budget


def allocation(task):
    if task == 'D1.1':
        from .d1_1_profiles import stage_allocation
        return stage_allocation('development')
    if task.startswith('D1.'):
        from .d1_profiles import stage_allocation
    else:
        from .d2_profiles import stage_allocation
    return stage_allocation(task, 'development')


def assemble_public(task, source, target):
    if task.startswith('D2.'):
        from .d2_reconstruction_stages import install_interface
        shutil.copytree(source, target)
        install_interface(target, task, preserve_prompt=True)
    else:
        shutil.copytree(source, target)
        if task.startswith('D1.') and task != 'D1.1':
            from .d1_stages import install_interface
            install_interface(target, task)
    if task == 'D1.1':
        from .d1_1_development import operational_public_bundle
        from caesrbench.tasks.d1_1_primitive_scene.public_package import IMAGE_IDS
        observations = {name: (source/'observations'/(name+'.png')).read_bytes() for name in IMAGE_IDS}
        bundle = operational_public_bundle(observations, allocation(task), runtime_inventory={
            'blender': '4.5.3 LTS', 'render_device': 'CUDA', 'network': 'controlled development proxy'}, max_actions=None)
        for name, data in bundle.items():
            path = target/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
    write(target / 'budget.json', timing(read(target / 'budget.json') if (target/'budget.json').exists() else {}))
    if task.startswith('D3.'):
        from caesrbench.tasks.d3_construction.case_audit import audit_public
        if not audit_public(target)['passed']:
            raise ValueError('Construction public boundary audit failed: ' + task)
    elif task != 'D1.1':
        from .public_stream import inventory as public_inventory
        public_inventory(target, task)
    else:
        files = inventory(target)
        if len(files) > 128 or sum(p.stat().st_size for p in target.rglob('*') if p.is_file()) > 8*1024**2:
            raise ValueError('D1.1 public bundle transport limits exceeded')


def prepare(output, *, models=None):
    output = Path(output).resolve()
    if output.is_relative_to(repository_root()):
        raise ValueError('Use a workspace outside the source release')
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    plan = dict(schema='c1-agent-preparation-v1', source_identity=source_identity(),
                source_root=str(repository_root()), metric_version=registry()['metric_version'],
                backend='claude-local', model='claude-opus-5-5', effort='high',
                development_seconds=DEFAULT_AGENT_SECONDS, time_policy=TIME_POLICY,
                scope='development_and_explicit_submission', official_admission=False,
                automatic_judging=False, tasks={})
    if models is None:
        models = repository_root() / 'private_data/d1_dependencies/smplx/models'
    from .d1_human import verify_models
    models = verify_models(models).resolve()
    plan['generic_models'] = dict(path=str(models), files=inventory(models))
    for record in registry()['tasks']:
        task = record['task_id']
        source = case_path(task)
        public = output / 'inputs' / task / 'public'
        assemble_public(task, source / 'public', public)
        plan['tasks'][task] = dict(profile=record['profile'], source_case=str(source),
                                  public_sha256=digest(inventory(public)))
    write(output / 'plan.json', plan)
    return plan


def verify(workspace, task):
    workspace = Path(workspace).resolve()
    plan = read(workspace / 'plan.json')
    if plan['source_identity'] != source_identity():
        raise ValueError('Source changed; prepare and preflight the current source again')
    if task not in plan['tasks']:
        raise ValueError('Task is not in the prepared C1 selection')
    public = workspace / 'inputs' / task / 'public'
    if digest(inventory(public)) != plan['tasks'][task]['public_sha256']:
        raise ValueError('Prepared public inputs changed')
    if inventory(Path(plan['generic_models']['path'])) != plan['generic_models']['files']:
        raise ValueError('Pinned generic models changed')
    if (plan['development_seconds'], plan['backend'], plan['model']) != (6000, 'claude-local', 'claude-opus-5-5'):
        raise ValueError('Unexpected prepared run settings')
    return plan, public


def provider_preflight():
    from caesrbench.agents.providers.claude_account_state import scoped_environment
    binary = shutil.which('claude-local')
    if binary is None:
        raise ValueError('claude-local is unavailable')
    with tempfile.TemporaryDirectory(prefix='c1-provider-preflight-') as temporary:
        environment, authentication = scoped_environment(temporary, route='claude-local')
        version = subprocess.run([binary, '--version'], env=environment, cwd=temporary,
                                 capture_output=True, text=True, timeout=30, check=True)
        # Some CLI versions truncate pipe-backed help before process exit.
        # A regular file preserves the complete capability listing.
        with tempfile.TemporaryFile(mode='w+') as help_output:
            subprocess.run([binary, '--help'], env=environment, cwd=temporary,
                           stdout=help_output, stderr=subprocess.PIPE, text=True,
                           timeout=30, check=True)
            help_output.seek(0)
            help_text = help_output.read()
        for flag in ('--safe-mode', '--restricted', '--json-schema', '--strict-mcp-config'):
            if flag not in help_text:
                raise ValueError('Required controlled CLI flag missing: ' + flag)
    return dict(binary=binary, version=version.stdout.strip(), authentication=authentication,
                model_calls=0, remote_model_authentication_tested=False)


async def provision(task, public, output, plan, *, factory=None, setup_seconds=1200):
    from .kubernetes_backend import KubernetesSandbox
    factory = factory or partial(KubernetesSandbox, queue_seconds=300)
    if task.startswith('D3.'):
        from .d3_construction_hosted import prepare_stage
        return await prepare_stage(output, public, 'development', factory=factory, setup_seconds=setup_seconds)
    if task.startswith('D2.'):
        from .d2_reconstruction_stages import prepare_stage
        return await prepare_stage(output, task, 'development', public, factory=factory, setup_seconds=setup_seconds)
    from .d1_1_stages import prepare_stage, runtime_files
    if task != 'D1.1':
        from .d1_stages import runtime_files as task_runtime
        runtime = task_runtime(task, 'development')
    else:
        runtime = runtime_files('development')
    delivered = {name: (public/name).read_bytes() for name in inventory(public)} if task == 'D1.1' else public
    return await prepare_stage(output, 'development', delivered, factory=factory, setup_seconds=setup_seconds,
        allocation_override=allocation(task), runtime_override=runtime, public_task_id=None if task == 'D1.1' else task,
        require_interface_parity=False,
        inputs={'models': Path(plan['generic_models']['path'])} if task == 'D1.4' else None)


PROBE = '''import json,pathlib,importlib.util
p=pathlib.Path('/public')
assert (p/'TASK.md').is_file() and (p/'interface/README.md').is_file()
b=json.loads((p/'budget.json').read_text())
assert b['finalization_warning_seconds']==600 and b['development_seconds']==6000
assert pathlib.Path('/work/submission').is_dir()
assert not pathlib.Path('/private').exists()
images=list(p.rglob('*.png'))+list(p.rglob('*.jpg'))
from PIL import Image
for f in images:
 with Image.open(f) as im: im.verify()
print(json.dumps(dict(public_images_verified=len(images),task_readable=True,submission_writable=__import__('os').access('/work/submission',__import__('os').W_OK))))
'''


async def preflight(workspace, task, *, factory=None):
    workspace = Path(workspace).resolve()
    plan, public = verify(workspace, task)
    root = workspace / 'preflight' / task
    root.mkdir(parents=True, exist_ok=False)
    report = dict(task=task, passed=False, model_calls=0, source_identity=plan['source_identity'],
                  plan_sha256=digest(plan), public_sha256=plan['tasks'][task]['public_sha256'])
    backend = None
    try:
        report['provider'] = provider_preflight()
        backend, report['setup'] = await provision(task, public, root/'stage', plan, factory=factory)
        # This disposable preflight pod has its own active clock; do not bypass
        # the backend's trusted-warmup-only setup boundary for a custom probe.
        report['probe'] = await backend.execute(['python3', '-c', PROBE], 120)
        if report['probe'].get('exit_code') != 0 or report['probe'].get('cleanup_confirmed') is not True:
            raise RuntimeError('Public workspace probe failed')
        report['passed'] = True
    except Exception as error:
        report.update(error_type=type(error).__name__, error=str(error)[:2000])
    finally:
        if backend is not None:
            try:
                report['cleanup_confirmed'] = await backend.close()
            except Exception as error:
                report.update(cleanup_confirmed=False, cleanup_error=type(error).__name__)
            report['passed'] = report['passed'] and report['cleanup_confirmed']
        elif (root/'stage/setup.json').exists():
            report['failed_setup'] = read(root/'stage/setup.json')
        write(root/'report.json', report)
    return report


def create_agent(output, state_directory):
    from caesrbench.agents.controlled import ControlledAgent
    from caesrbench.agents.providers.claude_account import ClaudeAccountModel
    from caesrbench.agents.providers.claude_account_state import scoped_environment
    class Native(ClaudeAccountModel):
        def child_environment(self, directory, timeout):
            return scoped_environment(Path(state_directory)/directory.parent.name,
                                      min_valid_seconds=timeout, route='claude-local')
    native = Native(output/'provider', output/'unused-ledger.json', allow_live=True,
        binary=shutil.which('claude-local') or 'claude-local', model='claude-opus-5-5', effort='high',
        max_requests=None, call_seconds=None, account_seconds=None)
    return native, ControlledAgent(native, settings={}, max_requests=None,
        max_context_bytes=None, max_retries=None, explicit_submission=True)


async def develop(task, backend, agent, root, public, *, trace=None):
    from .development_deadline import publish_deadline
    if task.startswith('D3.'):
        from .d3_construction_development import run_development
        return await run_development(backend, agent, archive=root/'snapshots', trace=trace)
    if task.startswith('D2.'):
        from .d2_reconstruction_development import run_development
        return await run_development(backend, agent, task_id=task, archive=root/'snapshots', trace=trace,
            publish_deadline=lambda value: publish_deadline(backend, value, public))
    from .d1_1_development import run_development
    if task == 'D1.1':
        from .d1_1_development import inspect_snapshot
    else:
        from .d1_submission import inspect_snapshot as inspect_task
        inspect_snapshot = lambda path: inspect_task(path, task)
    (root/'snapshots').mkdir()
    async def checkpoint(deadline):
        import uuid
        dest = root/'snapshots'/('checkpoint-'+uuid.uuid4().hex)
        await asyncio.wait_for(backend.collect_directory(dest, source='submission', freeze=False,
            compressed=True, validate_submission=True), max(0, deadline-time.monotonic()))
        return inspect_snapshot(dest)
    async def submit(deadline):
        return await backend.accept_submission(max(0, deadline-time.monotonic()))
    async def transfer(receipt):
        dest = root/'snapshots'/('accepted-'+receipt['id'])
        await backend.transfer_submission(receipt, dest)
        actual = inspect_snapshot(dest)
        if actual['digest'] != receipt['digest']:
            raise RuntimeError('Accepted artifact changed during transfer')
        return actual
    return await run_development(backend, agent, allocation=allocation(task), checkpoint=checkpoint, trace=trace,
        submit=submit, transfer_submission=transfer,
        publish_deadline=lambda value: publish_deadline(backend, value, public),
        task_description=f'{task}: read /public/TASK.md and /public/interface/README.md. '
                         'Complete the scene package and explicitly submit before the fixed deadline.')


async def run(workspace, task, output, *, execute=False):
    if not execute:
        raise ValueError('Live model calls require explicit --execute')
    workspace, output = Path(workspace).resolve(), Path(output).resolve()
    plan, public = verify(workspace, task)
    receipt = read(workspace/'preflight'/task/'report.json')
    if (receipt.get('passed') is not True or receipt.get('cleanup_confirmed') is not True
            or receipt.get('plan_sha256') != digest(plan)):
        raise ValueError('Passing preflight for the exact current plan is required')
    if output.is_relative_to(repository_root()) or output.is_relative_to(workspace/'inputs'):
        raise ValueError('Run outputs must stay outside source and prepared inputs')
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    public_copy = output/'public'
    shutil.copytree(public, public_copy)
    backend = agent = native = None
    report = dict(task=task, status='running', phase='provisioning', plan_sha256=digest(plan),
                  development_seconds=6000, official_run=False, scope=plan['scope'], model_calls=0)
    write(output/'report.json', report)
    def trace(kind, **fields):
        event = dict(kind=kind, monotonic=time.monotonic(), **fields)
        with (output/'trace.jsonl').open('a') as stream:
            stream.write(json.dumps(event, default=str)+'\n')
        write(output/'progress.json', event)
    with tempfile.TemporaryDirectory(prefix='c1-agent-state-') as state:
        try:
            provider_preflight()
            backend, report['setup'] = await provision(task, public_copy, output/'stage', plan)
            report['phase'] = 'agent_development'; write(output/'report.json', report)
            native, agent = create_agent(output, state)
            report['development'] = await develop(task, backend, agent, output, public_copy, trace=trace)
            report['status'] = report['development']['status']
            report['records'] = await asyncio.wait_for(backend.collect_development_records(output/'records'), 600)
        except BaseException as error:
            report.update(status='infrastructure_failed', error_type=type(error).__name__)
            raise
        finally:
            if agent is not None:
                agent.freeze()
                report['agent_audit'] = agent.audit_record()
            if native is not None:
                report['model_calls'] = native.requests
            if backend is not None:
                try:
                    report['cleanup_confirmed'] = await backend.close()
                except Exception as error:
                    report.update(cleanup_confirmed=False, cleanup_error=type(error).__name__)
                if not report['cleanup_confirmed']:
                    report['status'] = 'infrastructure_failed'
            report['phase'] = 'closed'
            write(output/'report.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('prepare'); p.add_argument('--output', type=Path, required=True); p.add_argument('--models', type=Path)
    p = sub.add_parser('preflight'); p.add_argument('--workspace', type=Path, required=True); p.add_argument('--task', default='all'); p.add_argument('--concurrency', type=int, choices=(1,2), default=2)
    p = sub.add_parser('run'); p.add_argument('--workspace', type=Path, required=True); p.add_argument('--task', required=True)
    p.add_argument('--output', type=Path, required=True); p.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    if args.command == 'prepare':
        result = prepare(args.output, models=args.models)
        print(json.dumps(dict(tasks=len(result['tasks']), output=str(args.output), model_calls=0)))
    elif args.command == 'preflight':
        tasks = list(read(args.workspace/'plan.json')['tasks']) if args.task == 'all' else [args.task]
        async def batch():
            semaphore = asyncio.Semaphore(args.concurrency)
            async def one(task):
                async with semaphore:
                    result = await preflight(args.workspace, task)
                    print(json.dumps(dict(task=task, passed=result['passed'], error=result.get('error'), model_calls=0)), flush=True)
                    return result
            return await asyncio.gather(*(one(task) for task in tasks))
        results = asyncio.run(batch())
        write(args.workspace/'readiness.json', dict(passed=all(r['passed'] for r in results), tasks=results, model_calls=0))
        return 0 if all(r['passed'] for r in results) else 1
    else:
        result = asyncio.run(run(args.workspace, args.task, args.output, execute=args.execute))
        print(json.dumps(dict(task=args.task, status=result['status'], model_calls=result['model_calls'])))
        return 0 if result['status'] == 'frozen' else 1


if __name__ == '__main__':
    raise SystemExit(main())
