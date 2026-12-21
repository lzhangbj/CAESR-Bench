"""Opt-in unofficial D1.2–D1.5 coding-agent workflow smoke tests.

Only public images and interface enter development. Accepted immutable packages
are prepared offline; private references enter a separate judge after agent cleanup.
"""
import argparse
import asyncio
import json
import shutil
import time
from pathlib import Path
from functools import partial

from caesrbench.agents.controlled import ControlledAgent
from caesrbench.agents.hosted import create_hosted_model
from caesrbench.runtime.d1_1_development import run_development
from caesrbench.runtime.development_deadline import publish_deadline
from caesrbench.runtime.d1_1_stages import prepare_stage
from caesrbench.runtime.d1_profiles import TASKS, stage_allocation
from caesrbench.runtime.d1_stages import install_interface, runtime_files, build_submission, judge_capture
from caesrbench.runtime.d1_submission import inspect_snapshot
from caesrbench.runtime.kubernetes_backend import KubernetesSandbox
from caesrbench.runtime.local_archive import LocalArchive
from caesrbench.runtime.public_stream import inventory
from caesrbench.runtime.scheduling import POD_QUEUE_SECONDS

CASES = {
    'D1.2': 'artifacts/d1_release_v2/cases/D1.2',
    'D1.3': 'artifacts/d1_release_v2_geometry_v1/cases/D1.3',
    'D1.4': 'artifacts/d1_release_v2/cases/D1.4',
    'D1.5': 'artifacts/d1_release_v3_arithmetic/cases/D1.5',
}

SOURCE_HOSTS = {
    'D1.2': ('huggingface.co', 'sketchfab.com', 'objaverse.allenai.org'),
    'D1.3': ('huggingface.co', 'aspis.cmpt.sfu.ca', '3dlg-hcvc.github.io',
             'scannetpp.mlsg.cit.tum.de', 'kaldir.vc.in.tum.de'),
    'D1.4': ('hi4d.ait.ethz.ch', 'yifeiyin04.github.io'),
    'D1.5': ('polyhaven.com', 'polyhaven.org'),
}


def public_bundle(case, destination, task_id, allocation):
    if task_id=='D1.5':
        from caesrbench.tasks.d1_5_street.check_case import check_case
        check_case(case)
    shutil.copytree(Path(case)/'public', destination)
    install_interface(destination, task_id)
    path = destination/'budget.json'
    budget = json.loads(path.read_text())
    budget.update(run_kind='implementation_test', benchmark_eligible=False,
                  allocation=allocation.disclosure(), submission_deadline_utc=None,
                  development_source_hosts=list(SOURCE_HOSTS[task_id]))
    budget['stages']['development'] = allocation.disclosure()
    path.write_text(json.dumps(budget, indent=2)+'\n')
    task = destination/'TASK.md'
    task.write_text(task.read_text()+'''\n## Unofficial workflow smoke test
Read /public/interface/STATIC_TASK.md and /public/budget.json. The controller
announces the absolute development deadline after setup. Create a minimal valid
completed scene package early, improve it within the remaining time, then package,
validate and explicitly submit before the deadline. Package/public_check alone
are not submission. A rejected submission can be repaired before the deadline.
Use /opt/blender/blender, Python, NumPy, SciPy and Pillow. Additional packages may
be installed under /work. Commands may spawn children but must wait for them;
background jobs do not survive a terminal call. Internet uses the controlled
proxy. Never retrieve target/source data, hidden references or leaked solutions,
including mirrors or relays. Only supplied RGB images are target evidence.
''')
    inventory(destination, task_id)
    return destination


def private_bundle(case, destination):
    """Copy only evaluator inputs; never source archives or oracle programs."""
    case = Path(case).resolve()
    reference = json.loads((case/'private/reference.json').read_text())
    if reference.get('task_id')=='D1.5':
        from caesrbench.tasks.d1_5_street.contract import validate_snapshot
        validate_snapshot(reference)
    names = {'private/reference.json', 'private/reference.npz'}
    if (case/'private/category_scoring.json').exists():
        from caesrbench.tasks.c1_scoring import from_case
        from_case(case, reference['task_id'])
        names.add('private/category_scoring.json')
    if reference.get('task_id')=='D1.2' and reference.get('precision_policy')=='input-ray-region-v1':
        for camera in reference['cameras']['inputs']:
            names.add(camera.get('geometry_auxiliary',camera['auxiliary']))
    if reference.get('scope')=='full_observable_scene':
        names.add('private/support_audit/fit_support.npz')
        for camera in reference['cameras']['inputs']:
            names.add(camera['geometry_auxiliary'])
        if (case/'private/launch_qualification.json').is_file():
            names.add('private/launch_qualification.json')
            qualification=json.loads((case/'private/launch_qualification.json').read_text())
            for row in qualification.get('checks',{}).values():
                if row.get('receipt'):names.add(row['receipt'])
    if reference.get('task_id')=='D1.5':
        for camera in reference['cameras']['inputs']:
            names.add(camera.get('geometry_auxiliary',camera['auxiliary']))
        for name in ('native_qualification.json',):
            if (case/'private'/name).is_file():names.add('private/'+name)
        for path in (case/'private/scoring_masks').glob('*.npz'):
            names.add('private/scoring_masks/'+path.name)
    for camera in reference['cameras']['hidden']:
        names.add(camera['image'])
        names.update(camera.get('person_silhouette_masks',{}).values())
        for key in ('mask','source_mask','auxiliary','geometry_auxiliary','silhouette_mask','silhouette_valid'):
            if camera.get(key):names.add(camera[key])
    for name in sorted(names):
        relative = Path(name)
        if relative.parts[0] != 'private' or '..' in relative.parts:
            raise ValueError('Reference file outside private bundle')
        source = (case/relative).resolve()
        source.relative_to(case/'private')
        target = destination/relative.relative_to('private')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    return destination


async def run_one(args, task_id):
    allocation = stage_allocation(task_id, 'development', active_seconds=args.development_seconds)
    archive = LocalArchive(Path(args.output)/task_id, config={
        'task': task_id, 'run_kind': 'implementation_test', 'official_run': False,
        'benchmark_eligible': False, 'provider': 'gemini', 'model': args.model,
        'effort': args.effort, 'allocation': allocation.disclosure()},
        max_trace_bytes=8*1024**2, max_submission_bytes=(4*1024**3 if task_id in ('D1.3','D1.5') else 512*1024**2),
        max_files=None, max_agent_audit_bytes=None, bound_results_to_trace=False)
    root = archive.path
    result = dict(task_id=task_id, archive=str(root), status='infrastructure_failed',
                  official_run=False, benchmark_eligible=False)
    backend = agent = model = None
    started = time.monotonic()
    def event(kind, **data):
        archive.append_event({'kind': kind, **data})
        if kind in ('created', 'ready', 'agent_action', 'submission_accepted', 'development_frozen', 'build_started', 'judge_started'):
            print(json.dumps(dict(task=task_id, event=kind, archive=str(root),
                elapsed_seconds=round(time.monotonic()-started, 1),
                action=data.get('action', {}).get('type'))), flush=True)
    event('created')
    options = dict(factory=partial(KubernetesSandbox, queue_seconds=args.queue_seconds),
                   setup_seconds=args.setup_seconds)
    try:
        model, settings = create_hosted_model('gemini', args.model, args.effort,
                                              args.api_key_file, allow_live=True)
        agent = ControlledAgent(model, max_requests=None, max_context_bytes=None,
                                max_retries=None, settings=settings, explicit_submission=True)
        public = public_bundle(CASES[task_id], root/'public', task_id, allocation)
        generic_inputs=None
        if task_id=='D1.4':
            from caesrbench.runtime.d1_human import verify_models
            generic_inputs={'models':verify_models(args.model_dir)}
        backend, result['setup'] = await prepare_stage(root/'development', 'development', public,
            allocation_override=allocation, runtime_override=runtime_files(task_id, 'development'),
            public_task_id=task_id, require_interface_parity=False,inputs=generic_inputs,
            development_source_hosts=SOURCE_HOSTS[task_id], **options)
        event('ready')
        snapshots = root/'snapshots'
        snapshots.mkdir()
        count = 0
        async def checkpoint(deadline):
            nonlocal count
            if time.monotonic() >= deadline:
                raise TimeoutError('Submission cutoff passed')
            count += 1
            dest = snapshots/f'{count:04d}'
            await backend.collect_directory(dest, source='submission', freeze=False,
                                              compressed=True, validate_submission=True)
            receipt = inspect_snapshot(dest, task_id)
            if time.monotonic() >= deadline:
                raise TimeoutError('Snapshot arrived after cutoff')
            return receipt
        async def submit(deadline):
            return await backend.accept_submission(max(.001, deadline-time.monotonic()))
        async def transfer(receipt):
            dest = snapshots/('accepted-'+receipt['id'])
            await backend.transfer_submission(receipt, dest)
            return inspect_snapshot(dest, task_id)
        async def diagnostic():
            dest = snapshots/'diagnostic'
            collected = await backend.collect_directory(dest, source='submission', freeze=True, compressed=True)
            return dict(path=str(dest), digest=collected['transport']['inventory_sha256'], diagnostic_only=True)
        development = await run_development(backend, agent, allocation=allocation,
            checkpoint=checkpoint, submit=submit, transfer_submission=transfer,
            final_checkpoint=diagnostic, trace=event,
            runtime={'device': f'{allocation.execution.gpu_count} H100 80 GB GPU(s)', 'cpu_enforcement': result['setup']['cpu_enforcement']},
            publish_deadline=lambda deadline: publish_deadline(backend, deadline, public),
            task_description=f'{task_id} images-only static reconstruction. Read /public/TASK.md and /public/interface/STATIC_TASK.md. This is an unofficial workflow pilot with {args.development_seconds / 60:g} minutes of active development; explicitly submit a valid completed .blend package before the deadline.')
        result['development'] = development
        result['development_records'] = await asyncio.wait_for(backend.collect_development_records(root/'development-records'), 600)
        result['development_cleanup_confirmed'] = await backend.close()
        if not result['development_cleanup_confirmed']:
            raise RuntimeError('Development cleanup unconfirmed')
        if development['status'] != 'frozen' or development['acceptance'] is None:
            result['status'] = development['status']
        else:
            source = Path(development['snapshot']['path'])
            if inspect_snapshot(source, task_id)['digest'] != development['acceptance']['digest']:
                raise RuntimeError('Accepted submission changed before scene preparation')
            archive.select_directory(source)
            archive.freeze()
            event('build_started')
            if task_id=='D1.4':options['model_dir']=args.model_dir
            result['build'] = await build_submission(root/'build', task_id, source, public, **options)
            result['status'] = result['build']['status']
            if result['status'] == 'built':
                private = private_bundle(CASES[task_id], root/'private-reference')
                event('judge_started')
                if task_id=='D1.4':options['accepted_body_sha256']=result['build']['accepted_body_sha256']
                result['judge'] = await judge_capture(root/'judge', task_id, root/'build/capture', private, public, **options)
                result['status'] = result['judge']['status']
    except Exception as error:
        result.update(status='infrastructure_failed', error_type=type(error).__name__, error=str(error)[:2000])
    finally:
        if agent:
            agent.freeze()
            result['agent_audit'] = agent.audit_record()
        if backend:
            try:
                result['development_cleanup_confirmed'] = await backend.close()
            except Exception as error:
                result.update(status='infrastructure_failed', development_cleanup_confirmed=False,
                              cleanup_error=type(error).__name__)
        result['provider_calls'] = model.records if model else []
        result['total_seconds'] = time.monotonic()-started
        archive.freeze()
        archive.write_results(result)
        (root/'report.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps({k: result.get(k) for k in ('task_id', 'archive', 'status', 'error_type', 'error')}), flush=True)
    return result


async def run(args):
    results = await asyncio.gather(*(run_one(args, task) for task in args.tasks))
    return 0 if all(r['status'] == 'evaluated' for r in results) else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--tasks', nargs='+', choices=TASKS, default=list(TASKS))
    parser.add_argument('--output', default='artifacts/d1_agent_smoke')
    parser.add_argument('--development-seconds', type=int, default=6000)
    parser.add_argument('--setup-seconds', type=int, default=2100)
    parser.add_argument('--queue-seconds', type=int, default=POD_QUEUE_SECONDS)
    parser.add_argument('--model-dir',default='private_data/d1_dependencies/smplx/models')
    parser.add_argument('--model', default='gemini-3.8-flash')
    parser.add_argument('--effort', default='high')
    parser.add_argument('--api-key-file', default='api_key.yaml')
    args = parser.parse_args()
    if not args.execute:
        parser.error('--execute is required for authorized live smoke runs')
    return asyncio.run(run(args))


if __name__ == '__main__':
    raise SystemExit(main())
