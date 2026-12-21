"""Unofficial isolated joint-reconstruction pilot, with D1.1 settings provenance.

The maintainer smoke uses a deterministic public-template agent, never private
answers. Both modes use the real acceptance/judge route. Authoring code executes only
during development; the judge consumes the accepted serialized scene.
"""
import argparse
import asyncio
from datetime import datetime, timezone
from functools import partial
import hashlib
import json
import math
from pathlib import Path
import shlex
import shutil
import time

from caesrbench.runtime.d2_profiles import stage_allocation
from caesrbench.runtime.d2_reconstruction_development import run_development
from caesrbench.runtime.d2_reconstruction_stages import (
    prepare_stage, judge_capture, install_interface, public_interface, allocation_disclosure,
)
from caesrbench.runtime.d2_reconstruction_submission import inspect_snapshot, profile_id, STAGES
from caesrbench.runtime.kubernetes_backend import KubernetesSandbox
from caesrbench.runtime.public_stream import inventory, manifest_digest


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(value, indent=2, allow_nan=False, default=str)+'\n')
    temp.replace(path)


def d1_settings(path):
    """Read nonsecret recorded settings; never silently choose another model."""
    from caesrbench.runtime.reconstruction_agents import MODELS
    path = Path(path).resolve()
    data = read(path)
    pilot_settings = (data.get('version') == 'd2-pilot-settings-v1' and data.get('task') == 'D2.4'
                      and data.get('pilot_evaluation_authorized') is True
                      and data.get('official_evaluation_authorized') is False)
    if not pilot_settings and (data.get('task') != 'D1.1' or data.get('official_evaluation_authorized') is not True):
        raise ValueError('Recorded authorized D1.1 configuration required')
    model, effort, provider = (data.get(k) for k in ('requested_model', 'requested_effort', 'provider'))
    if model not in MODELS or MODELS[model] != provider or effort != 'high':
        raise ValueError('D1.1 provider/model/effort does not match the supported official settings')
    for key in ('agent_requests', 'provider_call_seconds', 'account_testing_seconds'):
        if key not in data or data[key] is not None:
            raise ValueError('D1.1 settings must disclose uncapped requests and no testing allowance')
    return dict(model=model, effort=effort, provider=provider,
                development_seconds=data['allocation']['active_seconds'],
                basis=str(path), basis_sha256=sha(path), max_requests=None,
                provider_call_seconds=None, account_testing_seconds=None)


def same_agent_settings(first, second):
    """A byte-identical settings archive may move; inference settings may not."""
    return ({k: v for k, v in first.items() if k != 'basis'} ==
            {k: v for k, v in second.items() if k != 'basis'})


def validate_agent_backend(settings, backend):
    allowed = {'claude': ('claude', 'claude-local'), 'codex': ('codex',),
               'fireworks': ('fireworks',), 'gemini': ('gemini',)}
    if backend not in allowed.get(settings['provider'], ()):
        raise ValueError('Agent backend does not match the selected provider')
    return backend


def create_configured_agent(root, settings, api_key_file, validity, backend):
    """Select the recorded backend without substituting another CLI/provider."""
    from caesrbench.runtime.reconstruction_agents import create_agent
    validate_agent_backend(settings, backend)
    if backend == 'claude-local':
        from caesrbench.agents.controlled import ControlledAgent
        from caesrbench.agents.providers.claude_account import ClaudeAccountModel
        from caesrbench.agents.providers.claude_account_state import scoped_environment
        binary = shutil.which('claude-local')
        if binary is None:
            raise ValueError('Requested claude-local executable is unavailable')
        environment, authentication = scoped_environment(root/'auth-preflight',
                                                        min_valid_seconds=validity)
        del environment
        native = ClaudeAccountModel(root/'provider', root/'unused-testing-ledger.json',
            allow_live=True, binary=binary, model=settings['model'], effort=settings['effort'],
            max_requests=None, call_seconds=None, account_seconds=None)
        agent = ControlledAgent(native, max_requests=None, max_context_bytes=None,
            max_retries=None, settings={}, explicit_submission=True)
        disclosure = dict(provider=settings['provider'], model=settings['model'],
            effort=settings['effort'], backend=backend, binary=binary,
            authentication=authentication, max_requests=None,
            provider_call_seconds=None, account_testing_seconds=None)
    else:
        native, agent = create_agent(root, settings['model'], api_key_file, validity)
        disclosure = read(root/'provider-settings.json')
        disclosure['backend'] = backend
    write(root/'provider-settings.json', disclosure)
    return native, agent


def verify_case(case):
    case = Path(case)
    contract = read(case/'public/scene_contract.json')
    if contract.get('design_version') != 'd2-joint-reconstruction-v1':
        raise ValueError('Joint reconstruction case required; legacy cases are separate')
    entries = read(case/'private/public_integrity.json')
    observed = inventory(case/'public', contract['task_id'])
    for name, digest in entries.items():
        path = Path(name)
        if path.is_absolute() or '..' in path.parts or sha(case/'public'/path) != digest:
            raise ValueError('Prepared case public inventory mismatch')
    # Inventory refuses unsafe paths/links; compare its complete file set too.
    actual = {p.relative_to(case/'public').as_posix() for p in (case/'public').rglob('*') if p.is_file()}
    if actual != set(entries):
        raise ValueError('Prepared case has unrecorded public files')
    if read(case/'private/scoring.json').get('rigid_frame_policy') != read(case/'public/scoring_policy.json').get('rigid_frame_policy'):
        raise ValueError('Public/private metric frame mismatch')
    return contract['task_id'], manifest_digest(observed)


def operational_public(case, destination, task, seconds, *, admitted_mode=None):
    """Fresh run copy; refresh SDK/budget and append notices to case instructions."""
    destination = Path(destination)
    shutil.copytree(Path(case)/'public', destination,
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for name, data in public_interface(task, admitted_mode=admitted_mode).items():
        path = destination/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    install_interface(destination, task, admitted_mode=admitted_mode, preserve_prompt=True)
    # Disclose inherited scoring defaults without mutating the immutable case
    # policy. Older prepared cases omitted the angular-velocity scale.
    from caesrbench.tasks.d2_reconstruction.evaluation import DEFAULT_SCALES
    from caesrbench.tasks.d2_reconstruction.supported_policy import SUPPORTED_VERSIONS
    disclosed_policy = read(destination/'scoring_policy.json')
    effective_scales = (disclosed_policy['scales'] if disclosed_policy.get('version') in SUPPORTED_VERSIONS
                        else {**DEFAULT_SCALES, **disclosed_policy['scales']})
    from caesrbench.tasks.d2_reconstruction.prompt import migrate_submission_prompt
    task_path = destination/'TASK.md'
    task_path.write_text(migrate_submission_prompt(task_path.read_text()) +
        '\n\nEffective scoring scales (including inherited defaults):\n```json\n' +
        json.dumps(effective_scales, sort_keys=True, indent=2) + '\n```\n')
    budget = read(destination/'budget.json')
    disclosure = allocation_disclosure(task, 'development', active_seconds=seconds, admitted_mode=admitted_mode)
    budget['stages']['development'] = disclosure
    budget.update(official_run=False, benchmark_eligible=False,
                  agent_limits={'max_requests':None, 'max_context_bytes':None, 'max_retries':None,
                                'provider_call_seconds':None, 'account_testing_seconds':None})
    if admitted_mode is not None:
        budget.update(official_run=admitted_mode == 'official', qualification='release_admitted' if admitted_mode == 'official' else 'admission_route_validation')
        for role in ('judge',):
            budget['stages'][role] = allocation_disclosure(task, role, admitted_mode=admitted_mode)
        notice = ('This is an official evaluation admitted by the controller against a hash-bound release.'
                  if admitted_mode == 'official' else
                  'This is a model-free qualification run of the admitted execution route, not a benchmark result.')
        task_path = destination/'TASK.md'
        task_path.write_text(notice+'\n\n'+task_path.read_text())
    write(destination/'budget.json', budget)
    return destination


class PublicStarterAgent:
    """Maintainer infrastructure probe with no inference and no private inputs."""
    def __init__(self):
        self.actions = 0
        self.frozen = False

    async def next_action(self, context, feedback):
        self.actions += 1
        if self.actions == 1:
            code = """from pathlib import Path
import hashlib,json,shlex,subprocess
from caesrbench.domains.reconstruction_tool import main
main(['template','--public','/public','--output','/work/authoring/build_reconstruction.py'])
main(['build','--public','/public','--submission','/work/authoring','--output','/work/submission/reconstruction.json'])
observation=json.loads(Path('/public/observations.json').read_text())[0]
preview=['python3','-m','caesrbench.domains.reconstruction_tool','preview',
         '--public','/public','--capture','/work/submission/reconstruction.json',
         '--camera',observation['camera_id'],'--time',str(observation['time']),
         '--output','/work/starter-preview.png']
subprocess.run(['bash','-lc','PYTHONPATH=/public/interface:/opt/vendor '+shlex.join(preview)],check=True)
print(json.dumps({'public_starter_preview_sha256':hashlib.sha256(Path('/work/starter-preview.png').read_bytes()).hexdigest(),
                  'render_settings':json.loads(Path('/public/scene_contract.json').read_text()).get('render_settings')}),flush=True)
Path('/work/submission/summary.md').write_text('Generic public starter; infrastructure smoke, not a recovery baseline.\\n')
main(['package','--public','/public','--submission','/work/submission'])
"""
            # Exercise the documented module environment, including the vendor
            # dependencies needed by public CUDA previews.
            return {'type':'exec', 'argv':['/bin/sh','-c',
                'PYTHONPATH=/public/interface:/opt/vendor python3 -c '+shlex.quote(code)]}
        if self.actions == 2:
            if feedback.get('exit_code') != 0:
                raise RuntimeError('Public starter packaging failed')
            return {'type':'finish', 'explicit':True}
        raise RuntimeError('Public starter receipt was rejected: '+str(feedback))

    def freeze(self):
        self.frozen = True

    def audit_record(self):
        return dict(kind='deterministic_public_starter', model_calls=0, actions=self.actions,
                    frozen=self.frozen, recovery_evidence=False)


def judge_metric_for_policy(scoring):
    from caesrbench.tasks.d2_reconstruction.supported_policy import SUPPORTED_VERSIONS
    if scoring.get('version') in SUPPORTED_VERSIONS:
        return scoring['version']
    if scoring.get('version') == 'd2-joint-reconstruction-v1':
        return 'd2-joint-reconstruction-metrics-v2' if scoring.get('rigid_frame_policy') is not None else 'd2-joint-reconstruction-metrics-v1'
    raise ValueError('Unsupported reconstruction scoring policy')


def finalize(record, *, admitted_mode=None):
    """Score completed pipelines; official eligibility requires reverified admission."""
    record.update(official_run=False, benchmark_eligible=False, overall_score=None)
    admitted_manifest = None
    if admitted_mode == 'official':
        from caesrbench.runtime.d2_reconstruction_release import resolve_admission
        receipt = record.get('admission', {})
        if receipt.get('mode') != 'official' or not receipt.get('manifest'):
            raise ValueError('Official result lacks release admission')
        admitted_manifest, current = resolve_admission({'mode': 'official', 'manifest': receipt.get('manifest')})
        if current != receipt:
            raise ValueError('Release admission changed during evaluation')
        record['official_run'] = True
    if record.get('status') != 'evaluated' or record.get('development_cleanup_confirmed') is not True:
        return
    if any(record.get(role, {}).get('cleanup_confirmed') is not True for role in ('judge',)):
        record['status'] = 'infrastructure_failed'
        return
    scores = record['judge']['scores']
    score = scores.get('overall_score')
    from caesrbench.tasks.d2_reconstruction.supported_policy import SUPPORTED_VERSIONS
    expected_metric = record.get('expected_metric_version', 'd2-joint-reconstruction-metrics-v2')
    if expected_metric not in ('d2-joint-reconstruction-metrics-v1', 'd2-joint-reconstruction-metrics-v2', *SUPPORTED_VERSIONS):
        raise ValueError('Unsupported declared reconstruction metric')
    if scores.get('status') != 'invalid_submission' and scores.get('metric_version') != expected_metric:
        raise ValueError('Unexpected reconstruction judge metric')
    if score is not None and (type(score) not in (int,float) or not math.isfinite(score) or not 0 <= score <= 100):
        raise ValueError('Invalid engineering score')
    if admitted_mode == 'official' and score is None:
        raise ValueError('Admitted judge lacks mandatory scored reference support')
    if admitted_manifest is not None and scores.get('status') != 'invalid_submission':
        from caesrbench.runtime.d2_reconstruction_release import _score
        _score(scores, read(Path(admitted_manifest['case'])/'private/scoring.json'), admitted_manifest['task_id'])
    record['overall_score'] = score
    record['benchmark_eligible'] = admitted_mode == 'official'


async def run(case, output, *, settings_basis=None, smoke=False, api_key_file='api_key.yaml',
              development_seconds=None, setup_seconds=2100, queue_seconds=86400,
              agent_factory=None, stage_options=None, admission=None):
    case, root = Path(case).resolve(), Path(output).resolve()
    admitted_mode = None
    admission_receipt = None
    agent_backend = None
    if admission is not None:
        if read(settings_basis).get('version') == 'd2-pilot-settings-v1':
            raise ValueError('Pilot-only settings cannot authorize an admitted official campaign')
        from caesrbench.runtime.d2_reconstruction_release import resolve_admission
        admitted_manifest, admission_receipt = resolve_admission(admission, case=case)
        admitted_mode = admission['mode']
        agent_backend = admitted_manifest.get('agent_backend')
        if (admitted_mode == 'validation') != smoke or agent_factory is not None or stage_options is not None:
            raise ValueError('Admitted run mode/factory overrides are not permitted')
        if d1_settings(settings_basis) != admitted_manifest['settings']:
            raise ValueError('Admitted agent settings differ from release')
    task, source_public_digest = verify_case(case)
    settings = None if smoke and admission is None else d1_settings(settings_basis)
    seconds = development_seconds if development_seconds is not None else (6000 if smoke and admission is None else settings['development_seconds'])
    if type(seconds) is not int or not 0 < seconds <= 6000:
        raise ValueError('Development seconds must be within (0,6000]')
    if (not smoke or admission is not None) and seconds != settings['development_seconds']:
        raise ValueError('Live pilot must retain the selected D1.1 development budget')
    root.mkdir(parents=True, exist_ok=False); root.chmod(0o700)
    public = operational_public(case, root/'public', task, seconds, admitted_mode=admitted_mode)
    options = stage_options or dict(factory=partial(KubernetesSandbox, queue_seconds=queue_seconds),
                                    setup_seconds=setup_seconds)
    if admission is not None:
        options = {**options, 'admission': admission}
    package = Path(__file__).resolve().parents[1]
    record = dict(task_id=task, case=str(case), started_at_utc=datetime.now(timezone.utc).isoformat(),
        submission_profile=profile_id(task), stages=list(STAGES),
        expected_metric_version=judge_metric_for_policy(read(case/'private/scoring.json')),
        status='running', completed=False, official_run=admitted_mode == 'official', benchmark_eligible=False,
        admission=admission_receipt,
        run_kind=('official_evaluation' if admitted_mode == 'official' else 'official_route_validation') if admitted_mode else ('maintainer_public_starter_smoke' if smoke else 'unofficial_agent_pilot'),
        development_seconds=seconds, settings=settings, source_public_sha256=source_public_digest,
        initial_delivered_public_sha256=manifest_digest(inventory(public,task)),
        source_files={p.relative_to(package).as_posix():sha(p) for p in package.rglob('*')
                      if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc'},
        private_files={p.relative_to(case/'private').as_posix():sha(p) for p in (case/'private').rglob('*') if p.is_file()})
    backend = agent = native = None
    start = time.monotonic()

    def save():
        write(root/'report.json', record)

    def trace(kind, **data):
        event = dict(kind=kind, at_utc=datetime.now(timezone.utc).isoformat(), **data)
        with (root/'trace.jsonl').open('a') as stream:
            stream.write(json.dumps(event, default=str)+'\n')
        write(root/'progress.json', dict(event=kind, at_utc=event['at_utc'],
                                       elapsed_seconds=time.monotonic()-start))
        if kind in ('agent_start','submission_accepted','development_frozen','judge_started'):
            print(json.dumps(dict(task_id=task,event=kind)), flush=True)

    save()
    try:
        if agent_factory is not None:
            native, agent = agent_factory(root)
        elif smoke:
            agent = PublicStarterAgent()
        else:
            # Reuse only the task-independent provider construction/settings,
            # never its official case preflight, prompt or score finalizer.
            from caesrbench.runtime.reconstruction_agents import create_agent
            if agent_backend is None:
                native, agent = create_agent(root, settings['model'], api_key_file,
                                              seconds+setup_seconds+60)
            else:
                native, agent = create_configured_agent(root, settings, api_key_file,
                    seconds+setup_seconds+60, agent_backend)
        backend, setup = await prepare_stage(root/'development',task,'development',public,
                                              active_seconds=seconds,**options)
        record['setup'] = setup; save()
        if not smoke and agent_factory is None:
            if settings['provider'] == 'codex':
                from caesrbench.agents.providers.codex_account import credentials
                credentials(min_valid_seconds=seconds+60)
            elif settings['provider'] == 'claude':
                from caesrbench.agents.providers.claude_account_state import scoped_environment
                environment, _ = scoped_environment(root/'auth-readiness',min_valid_seconds=seconds+60)
                del environment
        from caesrbench.runtime.development_deadline import publish_deadline
        async def deadline(value):
            await publish_deadline(backend,value,public)
        trace('agent_start')
        development_options = {}
        if admitted_mode is not None:
            development_options['task_description'] = (
                'Official joint reconstruction evaluation admitted by the controller. ' if admitted_mode == 'official' else
                'Model-free validation of the admitted joint reconstruction execution route. ') + (
                'Recover geometry, appearance and continuous motion from public images and generic assets. '
                'Read /public/TASK.md and /public/interface/README.md. Export and package reconstruction.json and '
                'summary.md, then explicitly submit before the controller deadline.')
        result = await run_development(backend,agent,task_id=task,archive=root/'snapshots',
            **development_options,
            allocation=stage_allocation(task,'development',active_seconds=seconds),
            trace=trace,publish_deadline=deadline,
            runtime={'gpu_count':setup['allocation']['execution']['gpu_count'],
                     'cpu_enforcement':setup['cpu_enforcement']})
        record['development'] = result; save()
        from caesrbench.runtime.d1_1_stages import final_resources
        record['development_final_resources'] = await final_resources(backend)
        record['development_records'] = await asyncio.wait_for(backend.collect_development_records(root/'development-records'),600)
        record['development_cleanup_confirmed'] = await backend.close(); save()
        if not record['development_cleanup_confirmed']:
            raise RuntimeError('Development cleanup unconfirmed; no downstream stage may start')
        if result['status'] != 'frozen' or result.get('acceptance') is None:
            record['status'] = result['status']
        else:
            source = Path(result['snapshot']['path'])
            receipt = result['acceptance']
            if inspect_snapshot(source,task)['digest'] != receipt['digest']:
                raise RuntimeError('Accepted scene package changed before judging')
            write(root/'submission-acceptance.json',receipt)
            trace('judge_started')
            record['judge'] = await judge_capture(root/'judge',task,source,case/'private',public,**options)
            record['status'] = record['judge']['status']
        finalize(record, admitted_mode=admitted_mode)
    except Exception as error:
        record.update(status='infrastructure_failed',overall_score=None,
                      error_type=type(error).__name__,error=str(error)[:1000])
    except BaseException as error:
        record.update(status='infrastructure_failed',overall_score=None,
                      error_type=type(error).__name__,error='Controller interrupted')
        raise
    finally:
        if agent is not None:
            try:
                agent.freeze()
                write(root/'agent-audit.json',agent.audit_record())
            except Exception as error:
                record.update(status='infrastructure_failed',overall_score=None,
                              audit_error=type(error).__name__)
        if backend is not None:
            try:
                record['development_cleanup_confirmed'] = await backend.close()
                if not record['development_cleanup_confirmed']:
                    record.update(status='infrastructure_failed',overall_score=None)
            except Exception as error:
                record.update(status='infrastructure_failed',overall_score=None,
                              development_cleanup_confirmed=False,cleanup_error=type(error).__name__)
        record.update(provider_calls=getattr(native,'records',[]),completed=True,
                      elapsed_seconds=time.monotonic()-start)
        if record.get('status') != 'evaluated' or record.get('overall_score') is None:
            record['benchmark_eligible'] = False
        if public.exists():
            record['final_delivered_public_sha256'] = manifest_digest(inventory(public,task))
        save()
    print(json.dumps(dict(task_id=task,status=record['status'],score=record.get('overall_score'),
                         error=record.get('error'))),flush=True)
    return record


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--execute',action='store_true')
    p.add_argument('--smoke',action='store_true')
    p.add_argument('--case',required=True,type=Path)
    p.add_argument('--output',required=True,type=Path)
    p.add_argument('--settings-basis',type=Path)
    p.add_argument('--api-key-file',default='api_key.yaml',type=Path)
    p.add_argument('--development-seconds',type=int)
    p.add_argument('--setup-seconds',type=int,default=2100)
    p.add_argument('--queue-seconds',type=int,default=86400)
    args = p.parse_args(argv)
    if not args.execute:p.error('--execute is required for an authorized isolated run')
    if not args.smoke and args.settings_basis is None:p.error('--settings-basis required for live pilot')
    result = asyncio.run(run(args.case,args.output,settings_basis=args.settings_basis,smoke=args.smoke,
        api_key_file=args.api_key_file,development_seconds=args.development_seconds,
        setup_seconds=args.setup_seconds,queue_seconds=args.queue_seconds))
    return 0 if result['status']=='evaluated' else 1


if __name__ == '__main__':
    raise SystemExit(main())
