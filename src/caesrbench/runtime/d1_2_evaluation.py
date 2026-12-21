"""Authorized D1.2 evaluations using the same controlled adapters as D1.1.

One invocation owns one fresh session. Qualification is checked before resource
allocation and after grading. This launcher never selects or publishes results.
"""
import argparse
import asyncio
from functools import partial
import json
import math
from pathlib import Path
import shutil
import time

from caesrbench.agents.controlled import ControlledAgent
from caesrbench.agents.hosted import create_hosted_model
from caesrbench.agents.providers.claude_account import ClaudeAccountModel
from caesrbench.agents.providers.claude_account_state import scoped_environment
from caesrbench.agents.providers.codex_account import CodexAccountModel, credentials
from caesrbench.runtime.d1_1_development import run_development
from caesrbench.runtime.development_deadline import publish_deadline
from caesrbench.runtime.d1_1_stages import prepare_stage
from caesrbench.runtime.d1_profiles import stage_allocation
from caesrbench.runtime.d1_smoke import private_bundle, SOURCE_HOSTS
from caesrbench.runtime.d1_stages import install_interface, runtime_files, build_submission, judge_capture
from caesrbench.runtime.d1_submission import inspect_snapshot
from caesrbench.runtime.kubernetes_backend import KubernetesSandbox
from caesrbench.runtime.local_archive import LocalArchive
from caesrbench.runtime.public_stream import inventory
from caesrbench.runtime.scheduling import POD_QUEUE_SECONDS
from caesrbench.tasks.d1_2_complex_object.readiness import status as qualification_status
from caesrbench.tasks.d1_2_complex_object.scoring import VERSION, WEIGHTS


MODELS = {
    'gpt-6.1-sol': 'codex', 'gpt-6-astra': 'codex', 'gpt-5.6-sol': 'codex',
    'claude-opus-5-5': 'claude', 'claude-opus-5': 'claude', 'claude-fable-5-1': 'claude',
    'kimi-k3': 'fireworks', 'glm-5.3-flash': 'fireworks',
    'deepseek-v4.1-flash': 'fireworks', 'gemini-3.8-flash': 'gemini',
}


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name+'.tmp')
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False)+'\n')
    temporary.replace(path)


def require_qualification(case, expected=None):
    current = qualification_status(case)
    if not current['ready']:
        raise ValueError('D1.2 is not qualified: '+', '.join(current['blockers']))
    if expected is not None and any(current[k] != expected[k] for k in ('case_digest', 'receipt_sha256')):
        raise ValueError('D1.2 qualification changed during the session')
    return current


def public_bundle(case, destination, allocation, limits):
    """Agent-visible declarations; no reference review or private evidence."""
    destination = Path(destination)
    shutil.copytree(Path(case)/'public', destination)
    install_interface(destination, 'D1.2')
    budget = json.loads((destination/'budget.json').read_text())
    # official_run is a completed-result flag in the existing SDK. The explicit
    # campaign fields disclose authorization without changing that SDK contract.
    budget.update(run_kind='evaluation', official_evaluation_authorized=True,
                  benchmark_eligible=True, allocation=allocation.disclosure(),
                  submission_deadline_utc=None, agent_limits=limits,
                  development_source_hosts=list(SOURCE_HOSTS['D1.2']))
    budget['stages']['development'] = allocation.disclosure()
    write_json(destination/'budget.json', budget)
    task = destination/'TASK.md'
    text = task.read_text().replace(
        'This is an engineering package, not a qualified benchmark case.',
        'This case has been accepted for official D1.2 evaluation.')
    task.write_text(text+'''
Read /public/interface/STATIC_TASK.md, /public/interface/SCORING.md and /public/budget.json. This authorized evaluation
uses the qualified current D1.2 score; generic engineering-status text in the
SDK does not describe this campaign's admission status.
The controller announces the development deadline after setup. Save a
completed .blend reconstruction, test and improve it, then package, validate and
explicitly submit before that deadline. Package/public_check is not submission.
A rejected submission may be repaired within the remaining development time.
Use /opt/blender/blender, Python, NumPy, SciPy and Pillow. Additional packages
may be installed under /work. Commands must wait for their children; background processes do not
survive a terminal call. Only supplied RGB images are target evidence. Do not
retrieve target assets, masks, calibration or hidden images through any source,
mirror or relay. Scene preparation and judging are offline.
''')
    inventory(destination, 'D1.2')
    return destination


def create_agent(args, root):
    provider = MODELS[args.model]
    validity = args.development_seconds+args.setup_seconds+60
    if provider in ('fireworks', 'gemini'):
        model, settings = create_hosted_model(provider, args.model, args.effort,
            args.api_key_file, allow_live=True,
            diagnostics_path=root/'provider/transport-events.jsonl')
        if getattr(args, 'stream_provider', False):
            if provider != 'fireworks':
                raise ValueError('Streaming override is supported only for Fireworks')
            model.transport.stream_chat = True
        disclosure = dict(authentication='controller_only_api_key',
            credential_copied_to_disk=False, refresh_enabled=False,
            endpoint=model.config.endpoint, model_id=model.config.model_id,
            settings=settings, access_live_verified=False,
            stream_chat=model.transport.stream_chat)
    else:
        if provider == 'claude':
            environment, disclosure = scoped_environment(root/'auth-preflight', min_valid_seconds=validity)
            del environment
            model_class = ClaudeAccountModel
        else:
            credentials(min_valid_seconds=validity)
            disclosure = dict(authentication='saved_account_read_only_external_token',
                              credential_copied_to_disk=False, refresh_enabled=False)
            model_class = CodexAccountModel
        model = model_class(root/'provider', root/'unused-testing-ledger.json',
            allow_live=True, model=args.model, effort=args.effort,
            max_requests=None, call_seconds=None, account_seconds=None)
        settings = {}
    agent = ControlledAgent(model, max_requests=None, max_context_bytes=None,
                            max_retries=None, settings=settings, explicit_submission=True)
    return model, agent, disclosure


def complete_score(scores):
    """Recognize only a finite result from the qualified D1.2 scorer."""
    if not isinstance(scores, dict):
        return False
    score = scores.get('primary_score')
    return (scores.get('task_id') == 'D1.2'
        and scores.get('primary_score_status') == 'available'
        and scores.get('primary_score_version') == VERSION
        and type(score) in (int, float) and 0 <= score <= 100 and math.isfinite(score))


def finalize_result(result, qualification):
    """Only completed measurements or established submission faults get scores."""
    result.update(official_run=False, benchmark_eligible=False, primary_score=None)
    if result.get('development_cleanup_confirmed') is not True:
        return
    for name in ('build', 'judge'):
        if name in result and result[name].get('cleanup_confirmed') is not True:
            return
    scores = None
    if result['status'] == 'evaluated':
        scores = result.get('judge', {}).get('scores')
        if not scores or not complete_score(scores):
            return
        for role, status, budget in (('build', 'built', 300), ('judge', 'evaluated', 1200)):
            stage = result.get(role, {})
            timing = stage.get('timing', {})
            elapsed = timing.get('active_seconds')
            if (stage.get('status') != status or timing.get('active_budget_seconds') != budget
                    or type(elapsed) not in (int, float) or not math.isfinite(elapsed)
                    or not 0 <= elapsed <= budget or timing.get('budget_exhausted') is not False):
                return
    elif result['status'] == 'submission_failed':
        stage = result.get('judge', result.get('build', {}))
        if stage.get('reason') not in ('active_time_limit', 'memory_limit', 'scene_preparation_error',
                                      'invalid_capture', 'invalid_stage_artifact'):
            return
        reason = stage['reason']
    elif (result['status'] == 'no_final_submission' and
          result.get('development', {}).get('reason') in
          ('development_deadline', 'agent_stopped_without_submission', 'invalid_agent_action')):
        reason = result['development']['reason']
    else:
        return
    if scores is None:
        scores = dict(task_id='D1.2', status='invalid_submission', primary_score=0.,
            primary_score_status='invalid_submission', primary_score_version=VERSION, primary_score_reason=reason,
            primary_score_weights=dict(WEIGHTS), primary_score_components=None)
    if scores.get('primary_score_status') not in ('available', 'invalid_submission'):
        return
    score = scores.get('primary_score')
    if type(score) not in (int, float) or not math.isfinite(score) or not 0 <= score <= 100:
        return
    scores = dict(scores, official_run=True, scientific_admission=True,
                  benchmark_eligible=True, qualification=qualification)
    result.update(scores=scores, primary_score=scores['primary_score'],
                  official_run=True, benchmark_eligible=True)


async def run(args):
    qualification = require_qualification(args.case)
    if args.development_seconds != 6000:
        raise ValueError('Official D1.2 evaluation requires the qualified 6000-second development budget')
    allocation = stage_allocation('D1.2', 'development', active_seconds=args.development_seconds)
    archive = LocalArchive(Path(args.output), config=dict(task='D1.2', run_kind='evaluation',
        official_evaluation_authorized=True, provider=MODELS[args.model],
        requested_model=args.model, requested_effort=args.effort,
        stream_provider_override=getattr(args, 'stream_provider', False),
        allocation=allocation.disclosure(), qualification=qualification,
        account_testing_seconds=None, agent_requests=None, provider_call_seconds=None),
        max_trace_bytes=8*1024**2, max_submission_bytes=512*1024**2,
        max_files=None, max_agent_audit_bytes=None, bound_results_to_trace=False)
    root = archive.path
    result = dict(task_id='D1.2', run_kind='evaluation', archive=str(root),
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
            allocation_override=allocation, runtime_override=runtime_files('D1.2', 'development'),
            public_task_id='D1.2', require_interface_parity=False,
            development_source_hosts=SOURCE_HOSTS['D1.2'], **options)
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
            receipt = inspect_snapshot(destination, 'D1.2')
            if time.monotonic() >= deadline:
                raise TimeoutError('Snapshot arrived after cutoff')
            return receipt

        async def submit(deadline):
            return await backend.accept_submission(max(.001, deadline-time.monotonic()))

        async def transfer(receipt):
            destination = snapshots/('accepted-'+receipt['id'])
            await backend.transfer_submission(receipt, destination)
            return inspect_snapshot(destination, 'D1.2')

        async def diagnostic():
            destination = snapshots/'diagnostic'
            collected = await backend.collect_directory(destination, source='submission', freeze=True, compressed=True)
            return dict(path=str(destination), digest=collected['transport']['inventory_sha256'], diagnostic_only=True)

        development = await run_development(backend, agent, allocation=allocation,
            checkpoint=checkpoint, submit=submit, transfer_submission=transfer,
            final_checkpoint=diagnostic, trace=event,
            runtime={'device': 'one H100 80 GB', 'cpu_enforcement': result['setup']['cpu_enforcement']},
            publish_deadline=lambda deadline: publish_deadline(backend, deadline, public),
            task_description='D1.2 official images-only object reconstruction evaluation. '
                'Read /public/TASK.md and /public/interface/SCORING.md. You have '
                f'{args.development_seconds/60:g} minutes of active development. '
                'Explicitly submit a completed scene.blend package before the deadline.')
        result['development'] = development
        result['development_records'] = await asyncio.wait_for(backend.collect_development_records(root/'development-records'), 600)
        result['development_cleanup_confirmed'] = await backend.close()
        if not result['development_cleanup_confirmed']:
            raise RuntimeError('Development cleanup unconfirmed')
        if development['status'] != 'frozen' or development['acceptance'] is None:
            result['status'] = development['status']
        else:
            source = Path(development['snapshot']['path'])
            if inspect_snapshot(source, 'D1.2')['digest'] != development['acceptance']['digest']:
                raise RuntimeError('Accepted submission changed before scene preparation')
            write_json(root/'submission-acceptance.json', development['acceptance'])
            archive.select_directory(source)
            archive.freeze()
            require_qualification(args.case, qualification)
            event('build_started')
            result['build'] = await build_submission(root/'build', 'D1.2', source, public, **options)
            result['status'] = result['build']['status']
            if result['status'] == 'built':
                private = private_bundle(args.case, root/'private-reference')
                event('judge_started')
                result['judge'] = await judge_capture(root/'judge', 'D1.2', root/'build/capture',
                    private, public, **options)
                result['status'] = result['judge']['status']
    except Exception as error:
        result.update(status='infrastructure_failed', error_type=type(error).__name__, error=str(error)[:2000])
    finally:
        if agent:
            try:
                agent.freeze()
            except Exception as error:
                result.update(status='infrastructure_failed', agent_freeze_error=type(error).__name__)
        if backend:
            try:
                result['development_cleanup_confirmed'] = await backend.close()
                if not result['development_cleanup_confirmed']:
                    result['status'] = 'infrastructure_failed'
            except Exception as error:
                result.update(status='infrastructure_failed', development_cleanup_confirmed=False,
                              cleanup_error=type(error).__name__)
        if agent:
            try:
                result['agent_audit'] = agent.audit_record()
                write_json(root/'agent-audit.json', result['agent_audit'])
            except Exception as error:
                result.update(status='infrastructure_failed', agent_audit_error=type(error).__name__)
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
