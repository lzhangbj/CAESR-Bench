"""Authorized D1.1 evaluations using the same controlled adapters as D1.1.

One invocation owns one fresh session. Qualification is checked before resource
allocation and after grading. This launcher never selects or publishes results.
"""
import argparse
import asyncio
from functools import partial
import json
import math
from pathlib import Path
import time

from caesrbench.agents.controlled import ControlledAgent
from caesrbench.agents.hosted import create_hosted_model
from caesrbench.agents.providers.claude_account import ClaudeAccountModel
from caesrbench.agents.providers.claude_account_state import scoped_environment
from caesrbench.agents.providers.codex_account import CodexAccountModel, credentials
from caesrbench.runtime.d1_1_development import run_development, operational_public_bundle, inspect_snapshot
from caesrbench.runtime.development_deadline import publish_deadline
from caesrbench.runtime.d1_1_stages import prepare_stage, build_submission, judge_capture, private_reference_bundle, write_bundle
from caesrbench.runtime.d1_1_profiles import stage_allocation
from caesrbench.runtime.kubernetes_backend import IMAGE, KubernetesSandbox
from caesrbench.runtime.local_archive import LocalArchive
from caesrbench.runtime.scheduling import POD_QUEUE_SECONDS
from caesrbench.tasks.d1_1_primitive_scene.readiness import status as qualification_status
from caesrbench.tasks.d1_1_primitive_scene.evaluation import METRIC_ID, EVALUATION_ID
from caesrbench.tasks.d1_1_primitive_scene.public_package import IMAGE_IDS

VERSION = METRIC_ID
WEIGHTS = dict(geometry=.5, depth=.25, color=.25)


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
        raise ValueError('D1.1 is not qualified: '+', '.join(current['blockers']))
    if expected is not None and any(current[k] != expected[k] for k in ('case_digest', 'receipt_sha256')):
        raise ValueError('D1.1 qualification changed during the session')
    return current


def public_bundle(case, destination, allocation, limits):
    """Generate the qualified image-only SDK without any private case metadata."""
    observations = Path(case)/'public/observations'
    files = operational_public_bundle(
        {name: (observations/(name+'.png')).read_bytes() for name in IMAGE_IDS}, allocation,
        runtime_inventory=dict(blender='4.5.3', terminal_python='3.10.12', blender_python='3.11.11',
            terminal_packages=dict(numpy='1.26.4', scipy='1.15.3', pillow='11.3.0'),
            blender_packages=dict(numpy='1.26.4', scipy='1.15.3', pillow='11.3.0'),
            image_digest=IMAGE, render_device='CUDA', network='proxy_only',
            # Preserve the exact measured SDK; campaign admission is declared below.
            runtime_qualification='controlled evaluation; specification not a frozen release'),
        agent_limits=limits, evaluation=True)
    budget = json.loads(files['budget.json'])
    budget.update(official_evaluation_authorized=True, benchmark_eligible=True,
        enforcement_qualified=True, note='Qualified case and runtime; only the development deadline applies. '
        'Disk emptyDir remains an eviction threshold, not a hard filesystem quota.')
    files['budget.json'] = (json.dumps(budget, indent=2)+'\n').encode()
    files['TASK.md'] += b'\nThis case is qualified for official D1.1 evaluation. The controller records its private admission receipt. Generic SDK development-status text does not describe this campaign.\n'
    write_bundle(destination, files)
    return files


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


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high and math.isfinite(value)


def complete_score(scores):
    """Require the complete current score and all eighteen fixed-policy renders."""
    if not isinstance(scores, dict):
        return False
    try:
        if (scores.get('status') != 'scored' or scores.get('metric_version') != METRIC_ID
                or scores.get('evaluation_version') != EVALUATION_ID
                or not _number(scores.get('summary'), 0, 100)
                or scores.get('sample_count') != 50000 or scores.get('strict_capture_inventory') is not True):
            return False
        components = scores['components']
        if not all(_number(components[k], 0, 1) for k in ('geometry', 'depth_consistency', 'appearance')):
            return False
        expected = 100*(.5*components['geometry']+.25*components['depth_consistency']+.25*components['appearance'])
        if abs(scores['summary']-expected) > 1e-9:
            return False
        hidden = {f'hidden_{i:02d}' for i in range(6)}
        inputs = {f'image_{i:02d}' for i in range(6)}
        views = scores['views']
        if (len(views) != 6 or {v['id'] for v in views} != hidden
                or not all(_number(v['depth_consistency'], 0, 1)
                    and _number(v['foreground_rgb_mae'], 0, 1)
                    and type(v['foreground_pixels']) is int and v['foreground_pixels'] > 0 for v in views)):
            return False
        if (len(scores['input_diagnostics']) != 6 or {v['id'] for v in scores['input_diagnostics']} != inputs
                or not all(_number(v['rgb_mae'], 0, 1) for v in scores['input_diagnostics'])):
            return False
        policy = scores['render_policy']
        receipts = policy['render_receipts']
        expected_views = {(role, view) for role, ids in (
            ('reference', hidden), ('submission_hidden', hidden),
            ('submission_input_diagnostic', inputs)) for view in ids}
        return (policy.get('reference_source') == 'fresh static-capture renders'
            and policy.get('reference_directory') == 'reference-r4096'
            and len(receipts) == 18 and {(r['role'], r['view']) for r in receipts} == expected_views
            and all(all(r.get(k) == value and type(r.get(k)) is type(value)
                for k, value in dict(samples=4096, adaptive_sampling=False, denoising=False, seed=0).items())
                for r in [policy, *receipts]))
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return False


def finalize_result(result, qualification):
    """Infrastructure failures stay unscored; established agent faults get zero."""
    result.update(official_run=False, benchmark_eligible=False, primary_score=None)
    if result.get('development_cleanup_confirmed') is not True:
        return
    if any(result[name].get('cleanup_confirmed') is not True for name in ('build', 'judge') if name in result):
        return
    if result['status'] in ('evaluated', 'submission_failed'):
        development = result.get('development', {})
        acceptance, snapshot = development.get('acceptance', {}), development.get('snapshot', {})
        if (development.get('status') != 'frozen' or development.get('stop_reason') != 'agent_submitted'
                or development.get('active_budget_seconds') != 6000
                or not _number(development.get('active_elapsed_seconds'), 0, 6000)
                or not isinstance(acceptance, dict) or not isinstance(snapshot, dict)
                or acceptance.get('status') != 'submission_accepted'
                or not isinstance(acceptance.get('digest'), str) or not acceptance['digest']
                or snapshot.get('digest') != acceptance['digest']):
            return
    scores = None
    reason = None
    if result['status'] == 'evaluated':
        for role, status, budget in (('build', 'built', 300), ('judge', 'evaluated', 1200)):
            stage = result.get(role, {})
            timing = stage.get('timing', {})
            if (stage.get('status') != status or timing.get('active_budget_seconds') != budget
                    or not _number(timing.get('active_seconds'), 0, budget)
                    or timing.get('budget_exhausted') is not False):
                return
        raw = result.get('judge', {}).get('scores')
        if complete_score(raw):
            scores = dict(raw)
        elif (isinstance(raw, dict) and raw.get('status') == 'invalid_submission'
                and raw.get('metric_version') == METRIC_ID and raw.get('evaluation_version') == EVALUATION_ID
                and type(raw.get('summary')) in (int, float) and raw['summary'] == 0
                and isinstance(raw.get('reason'), str) and raw['reason']):
            reason = raw['reason']
        else:
            return
    elif result['status'] == 'submission_failed':
        stage = result.get('judge', result.get('build', {}))
        if (stage.get('status') != 'submission_failed'
                or stage.get('reason') not in ('active_time_limit', 'memory_limit', 'scene_preparation_error',
                                              'invalid_capture_package')):
            return
        reason = stage['reason']
    elif (result['status'] == 'no_final_submission' and result.get('development', {}).get('reason') in
            ('development_deadline', 'agent_stopped_without_submission', 'invalid_agent_action')):
        reason = result['development']['reason']
    else:
        return
    if scores is None:
        scores = dict(status='invalid_submission', summary=0., metric_version=METRIC_ID,
            evaluation_version=EVALUATION_ID, reason=reason, components=None)
    scores.update(task_id='D1.1', primary_score=scores['summary'], primary_score_version=METRIC_ID,
        primary_score_status='available' if scores['status']=='scored' else 'invalid_submission',
        official_run=True, scientific_admission=True, benchmark_eligible=True, qualification=qualification)
    result.update(scores=scores, primary_score=scores['summary'], official_run=True, benchmark_eligible=True)


async def run(args):
    qualification = require_qualification(args.case)
    if args.development_seconds != 6000:
        raise ValueError('Official D1.1 evaluation requires the qualified 6000-second development budget')
    allocation = stage_allocation('development', active_seconds=args.development_seconds)
    archive = LocalArchive(Path(args.output), config=dict(task='D1.1', run_kind='evaluation',
        official_evaluation_authorized=True, provider=MODELS[args.model],
        requested_model=args.model, requested_effort=args.effort,
        stream_provider_override=getattr(args, 'stream_provider', False),
        allocation=allocation.disclosure(), qualification=qualification,
        account_testing_seconds=None, agent_requests=None, provider_call_seconds=None),
        max_trace_bytes=8*1024**2, max_submission_bytes=512*1024**2,
        max_files=None, max_agent_audit_bytes=None, bound_results_to_trace=False)
    root = archive.path
    result = dict(task_id='D1.1', run_kind='evaluation', archive=str(root),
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
            allocation_override=allocation, **options)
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
            receipt = inspect_snapshot(destination)
            if time.monotonic() >= deadline:
                raise TimeoutError('Snapshot arrived after cutoff')
            return receipt

        async def submit(deadline):
            return await backend.accept_submission(max(.001, deadline-time.monotonic()))

        async def transfer(receipt):
            destination = snapshots/('accepted-'+receipt['id'])
            await backend.transfer_submission(receipt, destination)
            return inspect_snapshot(destination)

        async def diagnostic():
            destination = snapshots/'diagnostic'
            collected = await backend.collect_directory(destination, source='submission', freeze=True, compressed=True)
            return dict(path=str(destination), digest=collected['transport']['inventory_sha256'], diagnostic_only=True)

        development = await run_development(backend, agent, allocation=allocation,
            checkpoint=checkpoint, submit=submit, transfer_submission=transfer,
            final_checkpoint=diagnostic, trace=event,
            runtime={'device': 'one H100 80 GB', 'cpu_enforcement': result['setup']['cpu_enforcement']},
            publish_deadline=lambda deadline: publish_deadline(backend, deadline, root/'public'),
            task_description='D1.1 official images-only scene reconstruction evaluation. '
                'Read /public/TASK.md and /public/interface/STATUS.md. You have '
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
            if inspect_snapshot(source)['digest'] != development['acceptance']['digest']:
                raise RuntimeError('Accepted submission changed before scene preparation')
            write_json(root/'submission-acceptance.json', development['acceptance'])
            archive.select_directory(source)
            archive.freeze()
            require_qualification(args.case, qualification)
            event('build_started')
            result['build'] = await build_submission(root/'build', source, public, **options)
            result['status'] = result['build']['status']
            if result['status'] == 'built':
                private = private_reference_bundle(args.case, root/'private-reference')
                event('judge_started')
                result['judge'] = await judge_capture(root/'judge', root/'build/capture',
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
