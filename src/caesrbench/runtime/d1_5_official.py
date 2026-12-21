"""One authorized D1.5 official session; never selects or publishes a campaign."""
import argparse
import asyncio
from functools import partial
import json
import math
from pathlib import Path
import shutil
import time
from .d1_4_evaluation import MODELS, create_agent, write_json
from .d1_1_development import run_development
from .development_deadline import publish_deadline
from .d1_1_stages import prepare_stage
from .d1_profiles import stage_allocation
from .d1_smoke import private_bundle, SOURCE_HOSTS
from .d1_stages import install_interface, runtime_files, build_submission, judge_capture
from .d1_submission import inspect_snapshot
from .kubernetes_backend import KubernetesSandbox
from .local_archive import LocalArchive
from .public_stream import inventory
from .scheduling import POD_QUEUE_SECONDS
from caesrbench.tasks.d1_5_street.readiness import require_ready as require_qualification
from caesrbench.tasks.d1_5_street.scoring import WEIGHTS


def public_bundle(case, destination, allocation, limits):
    destination = Path(destination)
    shutil.copytree(Path(case)/'public', destination)
    install_interface(destination, 'D1.5')
    budget = json.loads((destination/'budget.json').read_text())
    budget.update(run_kind='evaluation', official_evaluation_authorized=True,
        benchmark_eligible=True, allocation=allocation.disclosure(),
        submission_deadline_utc=None, agent_limits=limits,
        development_source_hosts=list(SOURCE_HOSTS['D1.5']))
    budget['stages']['development'] = allocation.disclosure()
    write_json(destination/'budget.json', budget)
    task = destination/'TASK.md'
    task.write_text(task.read_text()+"\nThis session is authorized for official D1.5 evaluation under the frozen qualification. "
        "Read interface/STATIC_TASK.md, interface/SCORING.md and budget.json. "
        "Only supplied RGB images are target evidence. Do not retrieve source scenes, assets, mirrors or hidden answers. "
        "Create a completed .blend package during development and explicitly submit before the announced deadline. "
        "No submitted Python program runs after acceptance. Preparation and judging are offline.\n")
    inventory(destination, 'D1.5')
    return destination


SUBMISSION_FAILURES = {'active_time_limit','memory_limit','invalid_native_submission',
    'invalid_native_artifact','invalid_capture','invalid_stage_artifact',
    'scene_preparation_error'}


def official_scores(stage, qualification):
    """Infrastructure faults never become zero-scored official submissions."""
    if stage.get('cleanup_confirmed') is not True:
        return None
    if stage.get('status') == 'evaluated':
        scores = stage.get('scores', {})
        if (scores.get('primary_score_status') != 'available_engineering'
                or scores.get('primary_score_weights') != WEIGHTS
                or type(scores.get('primary_score')) not in (int, float)
                or not math.isfinite(scores['primary_score'])
                or not 0 <= scores['primary_score'] <= 100):
            return None
        scores = dict(scores, primary_score_status='available')
    elif stage.get('status') == 'submission_failed' and stage.get('reason') in SUBMISSION_FAILURES:
        scores = dict(task_id='D1.5', status='invalid_submission', primary_score=0.,
            primary_score_status='invalid_submission', primary_score_reason=stage['reason'],
            primary_score_weights=dict(WEIGHTS), primary_score_components=None)
    else:
        return None
    return dict(scores, official_run=True, scientific_admission=True,
                benchmark_eligible=True, qualification=qualification)


def finalize_result(result, qualification):
    result.update(official_run=False, benchmark_eligible=False, primary_score=None)
    if result.get('development_cleanup_confirmed') is not True:
        return
    if any(result[name].get('cleanup_confirmed') is not True for name in ('build','judge') if name in result):
        return
    stage = result.get('judge', result.get('build', {}))
    if result.get('status') == 'no_final_submission' and result.get('development', {}).get('reason') in (
            'development_deadline','agent_stopped_without_submission','invalid_agent_action'):
        stage = dict(status='submission_failed', reason='invalid_native_submission', cleanup_confirmed=True)
    elif result.get('status') != stage.get('status'):
        return
    scores = official_scores(stage, qualification)
    if scores is not None:
        result.update(scores=scores, primary_score=scores['primary_score'], official_run=True, benchmark_eligible=True)


async def run(args):
    qualification = require_qualification(args.case)
    allocation = stage_allocation('D1.5', 'development', active_seconds=args.development_seconds)
    archive = LocalArchive(Path(args.output), config=dict(task='D1.5', run_kind='evaluation',
        official_evaluation_authorized=True, provider=MODELS[args.model],
        requested_model=args.model, requested_effort=args.effort,
        stream_provider_override=getattr(args, 'stream_provider', False),
        allocation=allocation.disclosure(), qualification=qualification,
        account_testing_seconds=None, agent_requests=None, provider_call_seconds=None),
        max_trace_bytes=8*1024**2, max_submission_bytes=4*1024**3,
        max_files=None, max_agent_audit_bytes=None, bound_results_to_trace=False)
    root = archive.path
    result = dict(task_id='D1.5', run_kind='evaluation', archive=str(root),
        provider=MODELS[args.model], requested_model=args.model, requested_effort=args.effort,
        official_evaluation_authorized=True, official_run=False, benchmark_eligible=False,
        status='infrastructure_failed', qualification=qualification)
    backend = model = agent = None
    started = time.monotonic()

    def event(kind, **data):
        archive.append_event(dict(kind=kind, **data))
        if kind in ('created', 'ready', 'agent_action', 'submission_accepted',
                    'development_frozen', 'build_started', 'judge_started'):
            progress = dict(event=kind, model=args.model, archive=str(root),
                elapsed_seconds=round(time.monotonic()-started, 1),
                action=data.get('action', {}).get('type'))
            write_json(root/'progress.json', progress)
            print(json.dumps(progress), flush=True)

    event('created')
    options = dict(factory=partial(KubernetesSandbox, queue_seconds=args.queue_seconds),
                   setup_seconds=args.setup_seconds)
    try:
        model, agent, result['authentication_preflight'] = create_agent(args, root)
        limits = dict(agent.public_limits(), provider_call_seconds=None, account_testing_seconds=None,
                      account_testing_policy='Disabled; only the development deadline applies.')
        public = public_bundle(args.case, root/'public', allocation, limits)
        backend, result['setup'] = await prepare_stage(root/'development', 'development', public,
            allocation_override=allocation, runtime_override=runtime_files('D1.5', 'development'),
            public_task_id='D1.5', require_interface_parity=False,
            development_source_hosts=SOURCE_HOSTS['D1.5'], **options)
        require_qualification(args.case, qualification)
        event('ready')
        snapshots = root/'snapshots'
        snapshots.mkdir()
        count = 0

        async def checkpoint(deadline):
            nonlocal count
            if time.monotonic() >= deadline:
                raise TimeoutError('Submission cutoff passed')
            count += 1
            destination = snapshots/f'{count:04d}'
            await backend.collect_directory(destination, source='submission', freeze=False,
                                            compressed=True, validate_submission=True)
            receipt = inspect_snapshot(destination, 'D1.5')
            if time.monotonic() >= deadline:
                raise TimeoutError('Snapshot arrived after cutoff')
            return receipt

        async def submit(deadline):
            return await backend.accept_submission(max(.001, deadline-time.monotonic()))

        async def transfer(receipt):
            destination = snapshots/('accepted-'+receipt['id'])
            await backend.transfer_submission(receipt, destination)
            return inspect_snapshot(destination, 'D1.5')

        async def diagnostic():
            destination = snapshots/'diagnostic'
            collected = await backend.collect_directory(destination, source='submission', freeze=True, compressed=True)
            return dict(path=str(destination), digest=collected['transport']['inventory_sha256'], diagnostic_only=True)

        development = await run_development(backend, agent, allocation=allocation,
            checkpoint=checkpoint, submit=submit, transfer_submission=transfer,
            final_checkpoint=diagnostic, trace=event,
            runtime={'device': f'{allocation.execution.gpu_count} H100 80 GB GPU(s)',
                     'cpu_enforcement': result['setup']['cpu_enforcement']},
            publish_deadline=lambda deadline: publish_deadline(backend, deadline, public),
            task_description='D1.5 official images-only outdoor reconstruction evaluation. '
                'Read /public/TASK.md and /public/interface/SCORING.md. You have '
                f'{args.development_seconds/60:g} minutes of active development. '
                'Explicitly submit a valid packed scene.blend and scene.json before the deadline.')
        result['development'] = development
        result['development_records'] = await asyncio.wait_for(backend.collect_development_records(root/'development-records'), 600)
        result['development_cleanup_confirmed'] = await backend.close()
        if not result['development_cleanup_confirmed']:
            raise RuntimeError('Development cleanup unconfirmed')
        if development['status'] != 'frozen' or development['acceptance'] is None:
            result['status'] = development['status']
        else:
            source = Path(development['snapshot']['path'])
            if inspect_snapshot(source, 'D1.5')['digest'] != development['acceptance']['digest']:
                raise RuntimeError('Accepted submission changed before scene preparation')
            write_json(root/'submission-acceptance.json', development['acceptance'])
            archive.select_directory(source)
            archive.freeze()
            require_qualification(args.case, qualification)
            event('build_started')
            result['build'] = await build_submission(root/'build', 'D1.5', source, public, **options)
            result['status'] = result['build']['status']
            if result['status'] == 'built':
                private = private_bundle(args.case, root/'private-reference')
                event('judge_started')
                result['judge'] = await judge_capture(root/'judge', 'D1.5', root/'build/capture',
                    private, public, **options)
                result['status'] = result['judge']['status']
    except Exception as error:
        result.update(status='infrastructure_failed', error_type=type(error).__name__, error=str(error)[:2000])
    finally:
        if agent:
            agent.freeze()
            result['agent_audit'] = agent.audit_record()
            write_json(root/'agent-audit.json', result['agent_audit'])
        if backend:
            try:
                result['development_cleanup_confirmed'] = await backend.close()
                if not result['development_cleanup_confirmed']:
                    result['status'] = 'infrastructure_failed'
            except Exception as error:
                result.update(status='infrastructure_failed', development_cleanup_confirmed=False,
                              cleanup_error=type(error).__name__)
        result['provider_calls'] = model.records if model else []
        result['total_seconds'] = time.monotonic()-started
        try:
            require_qualification(args.case, qualification)
            finalize_result(result, qualification)
        except Exception as error:
            result.update(status='infrastructure_failed', error_type=type(error).__name__,
                          error=str(error)[:2000], official_run=False, benchmark_eligible=False, primary_score=None)
        archive.freeze()
        archive.write_results(result)
        write_json(root/'report.json', result)
    print(json.dumps({k: result.get(k) for k in ('archive', 'requested_model', 'status', 'official_run', 'primary_score')}), flush=True)
    return 0 if result['official_run'] else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--case', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--model', choices=tuple(MODELS), required=True)
    parser.add_argument('--effort', choices=('high',), default='high')
    parser.add_argument('--api-key-file', type=Path, default=Path('api_key.yaml'))
    parser.add_argument('--development-seconds', type=int, choices=(6000,), default=6000)
    parser.add_argument('--setup-seconds', type=int, default=2100)
    parser.add_argument('--queue-seconds', type=int, default=POD_QUEUE_SECONDS)
    parser.add_argument('--stream-provider', action='store_true',
                        help='Use the existing complete-response SSE assembler for Fireworks diagnostics.')
    args = parser.parse_args()
    if not args.execute:
        parser.error('--execute is required for an authorized live evaluation')
    return asyncio.run(run(args))


if __name__ == '__main__':
    raise SystemExit(main())
