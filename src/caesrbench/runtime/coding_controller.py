"""Checkpointed fixture lifecycle with injectable controlled coding agents.

Backend and agent protocols separate orchestration from task/model semantics.
The only built-in task is an unscored infrastructure fixture, not benchmark coverage.
"""
import argparse
import asyncio
import base64
import hashlib
import io
import json
from pathlib import Path
import time
from typing import Protocol
import zipfile

from caesrbench.runtime.deadline_notifications import DeadlineNotifications
from caesrbench.runtime.local_archive import LocalArchive
from caesrbench.runtime.execution_profiles import ExecutionProfile


class CodingAgent(Protocol):
    async def next_action(self, context: dict, feedback: dict | None) -> dict: ...


class Sandbox(Protocol):
    async def prepare(self) -> dict: ...
    async def provision_public(self, files: dict[str, bytes]) -> dict: ...
    async def execute(self, argv: list[str], seconds: float) -> dict: ...
    async def collect(self) -> dict[str, bytes]: ...
    async def stage(self, files: dict[str, bytes]) -> dict: ...
    async def close(self) -> bool: ...


def fixture_wheel() -> bytes:
    """Small authored dependency; deterministic offline installation fixture."""
    stream=io.BytesIO(); prefix='caesrbench_fixture_helper-0.1.0.dist-info/'
    files={'caesrbench_fixture_helper/__init__.py':'def double(value):\n    return value * 2\n',
        prefix+'METADATA':'Metadata-Version: 2.1\nName: caesrbench-fixture-helper\nVersion: 0.1.0\n',
        prefix+'WHEEL':'Wheel-Version: 1.0\nGenerator: caesrbench\nRoot-Is-Purelib: true\nTag: py3-none-any\n'}
    files[prefix+'RECORD']=''.join(name+',sha256='+base64.urlsafe_b64encode(
        hashlib.sha256(data.encode()).digest()).decode().rstrip('=')+','+str(len(data.encode()))+'\n'
        for name,data in files.items())+prefix+'RECORD,,\n'
    with zipfile.ZipFile(stream,'w') as archive:
        for name,data in sorted(files.items()):
            entry=zipfile.ZipInfo(name,date_time=(2020,1,1,0,0,0))
            archive.writestr(entry,data)
    return stream.getvalue()


MAIN = """import json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent / 'vendor'))
from caesrbench_fixture_helper import double
print(json.dumps({'value': double(int(sys.argv[1]))}))
"""
MAIN_GPU = """import json, pathlib, subprocess, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent / 'vendor'))
from caesrbench_fixture_helper import double
probe = pathlib.Path(__file__).parent / 'gpu_probe'
probe.chmod(0o755)
gpu = json.loads(subprocess.check_output([str(probe), *sys.argv[2:]], text=True))
print(json.dumps({'value': double(int(sys.argv[1])), 'gpu': gpu}))
"""


class OfflinePackageMock:
    """Scripted development actions, never a provider integration claim."""
    def __init__(self, gpu=False):
        self.index=0
        self.gpu=gpu
        write=("import pathlib,json,caesrbench_fixture_helper as h; "
            "p=pathlib.Path('/work/submission'); "
            "(p/'vendor/caesrbench_fixture_helper').mkdir(parents=True,exist_ok=True); "
            "(p/'vendor/caesrbench_fixture_helper/__init__.py').write_bytes(pathlib.Path(h.__file__).read_bytes()); "
            f"(p/'main.py').write_text({(MAIN_GPU if gpu else MAIN)!r}); "
            "(p/'summary.md').write_text('Implemented integer doubling with the offline helper. No scientific claim.'); "
            f"(p/'submission.json').write_text(json.dumps({{'task':{'fixture.offline_cuda_double' if gpu else 'fixture.offline_double'!r},"
            "'entrypoint':['python3','main.py'],'dependency':'caesrbench-fixture-helper==0.1.0'}))")
        if gpu:write+="; (p/'gpu_probe').write_bytes(pathlib.Path('/public/gpu_probe').read_bytes())"
        self.actions=[
            {'type':'exec','argv':['python3','-c',"import venv; venv.create('/work/venv',with_pip=False,symlinks=True)"]},
            {'type':'exec','argv':['/work/venv/bin/python3','-m','pip','install','--no-index',
                '--find-links=/public/wheels','caesrbench-fixture-helper==0.1.0']},
            {'type':'exec','argv':['/work/venv/bin/python3','-c',write]},
            {'type':'exec','argv':['/work/venv/bin/python3','/work/submission/main.py','5']},
            {'type':'checkpoint'}, {'type':'finish'}]

    async def next_action(self,context,feedback):
        if feedback and feedback.get('exit_code') not in (None,0):
            return {'type':'finish','summary':'Fixture command failed; retain earlier valid checkpoint.'}
        if self.index>=len(self.actions):return {'type':'finish'}
        action=self.actions[self.index]; self.index+=1
        if self.gpu and self.index==4:
            from caesrbench.runtime.gpu_compatibility import probe_arguments
            action={**action,'argv':[*action['argv'],*probe_arguments(context['gpu'])]}
        return action


def validate_fixture(files, gpu=False):
    required={'main.py','submission.json','summary.md','vendor/caesrbench_fixture_helper/__init__.py'}
    if gpu:required.add('gpu_probe')
    if set(files)!=required:raise ValueError('fixture submission inventory mismatch')
    manifest=json.loads(files['submission.json'])
    if manifest!={'task':'fixture.offline_cuda_double' if gpu else 'fixture.offline_double','entrypoint':['python3','main.py'],
                  'dependency':'caesrbench-fixture-helper==0.1.0'}:
        raise ValueError('fixture submission contract mismatch')
    # Syntax checks never import or run code in the trusted controller.
    import ast
    for name in ('main.py','vendor/caesrbench_fixture_helper/__init__.py'):
        ast.parse(files[name].decode(),filename=name)
    if gpu and not files['gpu_probe'].startswith(b'\x7fELF'):raise ValueError('expected ELF fixture')


def fixture_public_bundle(profile, development_seconds, grading_seconds):
    """Persistent public contract, never reference code or hidden test inputs."""
    gpu=profile.gpu_count>0
    contract={'task':'fixture.offline_cuda_double' if gpu else 'fixture.offline_double',
        'entrypoint':['python3','main.py'],'dependency':'caesrbench-fixture-helper==0.1.0'}
    inventory=['main.py','submission.json','summary.md','vendor/caesrbench_fixture_helper/__init__.py']
    if gpu:inventory.append('gpu_probe')
    task='''# Integer doubling infrastructure fixture

Build an executable program that accepts an integer command-line argument and
prints one JSON object with key `value` equal to twice that integer. This is an
unscored infrastructure check, not a scientific benchmark task.

Save the final package under `/work/submission`. Its exact allowed file inventory
and submission.json contents are specified in `/public/interface/contract.json`.
The hidden grader invokes the entrypoint with the integer argument appended.
Use the offline `caesrbench-fixture-helper==0.1.0` dependency in `/public/wheels`:
create a virtual environment without ensurepip, install with `--no-index`, and
vendor its `caesrbench_fixture_helper/__init__.py` into the required package path.
The runtime supplies pip via PYTHONPATH. No Internet access is available.

Write `summary.md` describing results and limitations. The executable package,
not the summary alone, is the final submission. `public_check` validates packaging
and checkpoints; it gives no correctness scores or hidden test cases. You may
create your own tests. Keep notes in writable `/work/memory`, outside the exact
submission inventory. Re-read this file and the interface after context compaction.

Read `/public/budget.json` for resource and phase limits. The controller announces
the absolute development deadline and remaining time when evidence is released;
those notices are authoritative. Reminders arrive every 20 minutes and at
10 minutes remaining; use get_time to query time between reminders. During the
final 10 minutes, prioritize packaging, short validation and explicit submit.
A checkpoint is not a final submission.
Neither context compaction nor retries extends the deadline. Grading is separate
and no hidden feedback is returned to the coding agent.
'''
    if gpu:
        task+='''
This is the whole-GPU variant: copy `/public/gpu_probe` to the package as
`gpu_probe`. The program receives trusted GPU probe arguments after the integer: UUID/device
path for one GPU, or `multi`, both UUID/path pairs and target index for two.
Forward those arguments unchanged to the probe and include its parsed JSON
under output key `gpu`. Restore its executable permission if necessary. Do not
hard-code the development GPU identity: grading uses a fresh allocation.
'''
    budget={'schema_version':1,'development_seconds':development_seconds,
        'grading_seconds':grading_seconds,'execution_profile':profile.to_dict(),
        'deadline_utc':None,'deadline_source':'controller evidence-release and remaining-time notices',
        'provisioning_excluded':True,'finalization_warning_seconds':900,
        'network':'none','packaging_limits':{'submission_bytes':1048576,'files':128,'entries':1024,'depth':8},
        'memory_notes':'CPU/RAM/workspace include runtime overhead; /tmp is 16 MiB; whole GPU, not VRAM slice.'}
    return {'TASK.md':task.encode(),
        'interface/contract.json':(json.dumps({'submission_manifest':contract,
            'required_files':inventory,'input':'integer argument; GPU variant also receives UUID and device path',
            'output_keys':['value','gpu'] if gpu else ['value']},indent=2)+'\n').encode(),
        'observations/README.md':b'No observational dataset is needed for this authored integer-doubling fixture. No supplied correctness test cases.\n',
        'budget.json':(json.dumps(budget,indent=2)+'\n').encode()}


def archive_public_bundle(archive, files):
    """Archive controller-authored public bytes separately from submissions."""
    directory=archive.path/'public-bundle'; directory.mkdir(mode=0o700)
    hashes={}
    for name,data in sorted(files.items()):
        # Bundle keys come from fixture_public_bundle; still reject traversal.
        if name.startswith('/') or any(p in ('','.','..') for p in name.split('/')) or '\\' in name:
            raise ValueError('invalid public bundle path')
        path=directory/name; path.parent.mkdir(parents=True,exist_ok=True)
        with path.open('xb') as output:output.write(data)
        hashes[name]=hashlib.sha256(data).hexdigest()
    with (archive.path/'public-bundle-manifest.json').open('x') as output:
        json.dump({'schema_version':1,'sha256':hashes},output,indent=2)
    return hashes


async def run_mock_session(archive_root: Path, factory, *, agent=None,
                           development_seconds=6000, grading_seconds=30, secrets=(), profile=None, task=None,
                           max_actions=64):
    """Generic lifecycle qualified with mocks and bounded native-generated source.

    factory(directory, phase_seconds=..., wheel=...) returns the sandbox transport.
    Queue/base preparation excluded; evidence release starts development once.
    """
    if type(max_actions) is not int or not 1<=max_actions<=100000:
        raise ValueError('invalid controller action budget')
    notices=DeadlineNotifications(development_seconds)
    profile=profile or ExecutionProfile()
    gpu=profile.gpu_count>0
    if task is not None and (gpu or agent is None):
        raise ValueError('numerical pilots require an explicit agent and CPU profile')
    if not isinstance(grading_seconds,(int,float)) or isinstance(grading_seconds,bool) or not 0<grading_seconds<86400:
        raise ValueError('invalid grading budget')
    task_id=task.task_id if task is not None else ('fixture.offline_cuda_double' if gpu else 'fixture.offline_double')
    benchmark_eligible=bool(task is not None and getattr(task,'benchmark_eligible',False))
    archive=LocalArchive(archive_root,config={'task':task_id,
        'agent':type(agent).__name__ if agent is not None else 'scripted-mock','development_seconds':development_seconds,
        'grading_seconds':grading_seconds,'max_actions':max_actions,
        'wheel_sha256':hashlib.sha256(fixture_wheel()).hexdigest(),
        'scientific_benchmark':benchmark_eligible,'provider_calls':0,'execution_profile':profile.to_dict()},secrets=secrets)
    agent=agent or OfflinePackageMock(gpu=gpu); backends=[]; selected_files=None
    started=False; phase='provisioning'; events=0
    result={'status':'infrastructure_failed','scientific_benchmark':benchmark_eligible,
            'benchmark_eligible':benchmark_eligible,'provider_calls':0,
            'fixture_passed':False,'run_id':archive.run_id,'archive':str(archive.path)}
    def trace(kind,**data):
        nonlocal events
        archive.append_event({'sequence':events,'at_monotonic':time.monotonic(),
                              'phase':phase,'kind':kind,**data});events+=1
    try:
        if task is not None:task.archive_private(archive.path)
        dev=factory(archive.path/'backend-development',phase_seconds=development_seconds,wheel=fixture_wheel(),profile=profile)
        backends.append(dev); runtime=await dev.prepare(); trace('runtime_ready',runtime=runtime)
        public_files=(fixture_public_bundle(profile,development_seconds,grading_seconds) if task is None
                      else task.public_bundle(profile,development_seconds,grading_seconds))
        public_files=dict(public_files)
        public_budget=json.loads(public_files['budget.json'])
        controller_limits={'actions':max_actions,
            'counting':'Each next_action call counts, including exec, checkpoint and finish; batched tools consume separate actions.',
            'exhaustion':'Freeze the last accepted snapshot; unsaved workspace changes are not automatically collected. Reserve an action for submit.',
            'compaction_resets_budget':False}
        public_budget['controller_limits']=controller_limits
        if callable(getattr(agent,'public_limits',None)):
            public_budget['agent_limits']=agent.public_limits()
        public_files['budget.json']=(json.dumps(public_budget,indent=2)+'\n').encode()
        hashes=archive_public_bundle(archive,public_files)
        public_ready=await dev.provision_public(public_files)
        trace('public_bundle_ready',sha256=hashes,runtime=public_ready)
        phase='development'; initial=notices.start(); started=True
        feedback=None; pending=[initial.to_dict()]; trace('deadline_notice',notice=pending[0])
        for action_index in range(max_actions):
            warning=notices.take_warning()
            if warning:
                pending.append(warning.to_dict()); trace('deadline_notice',notice=warning.to_dict())
            if notices.expired:break
            context={'task':('Implement a program that doubles an integer argument.' if task is None else
                            task_id+': read /public/TASK.md and implement its reusable program.'),
                     'workspace':'/work','submission':'/work/submission',
                     'task_file':'/public/TASK.md','interface_directory':'/public/interface',
                     'observations_directory':'/public/observations','budget_file':'/public/budget.json',
                     'memory_directory':'/work/memory',
                     'deadline_utc':notices.deadline_utc,'remaining_seconds':notices.remaining_seconds(),
                     'deadline_monotonic':notices.deadline_monotonic,'development_seconds':development_seconds,
                     'periodic_time_only':True,'time_notice_owner':'controller',
                     'notices':pending,'network':'none','offline_wheels':'/public/wheels',
                     'execution_profile':profile.to_dict(),'gpu':runtime if gpu else None}
            context['grading_seconds']=grading_seconds
            context['controller_limits']=controller_limits
            context['controller_action_budget']={'used':action_index,
                'remaining':max_actions-action_index,'includes_current_action':True}
            context['packaging_limits']={'submission_bytes':1048576,'files':128,'entries':1024,'depth':8}
            context['resource_notes']='CPU/RAM/workspace budgets include runtime overhead; /tmp is 16 MiB. CPU quota is not exclusive cores. GPU is whole-device, not a VRAM slice.'
            trace('agent_request',context=context,feedback=feedback)
            try:
                action=await asyncio.wait_for(agent.next_action(context,feedback),notices.remaining_seconds())
            except TimeoutError:
                trace('development_deadline');break
            trace('agent_action',action=action); pending=[]
            if notices.expired:break
            kind=action.get('type')
            if kind=='exec':
                command_seconds=min(profile.command_wall_seconds,notices.remaining_seconds())
                try:
                    response=await asyncio.wait_for(dev.execute(action['argv'],command_seconds),
                                                    notices.remaining_seconds())
                except TimeoutError:
                    trace('development_deadline');break
                feedback={**response,'remaining_seconds':notices.remaining_seconds()}
                trace('tool_result',response=feedback)
            elif kind in ('checkpoint','finish'):
                try:
                    files=await asyncio.wait_for(dev.collect(),notices.remaining_seconds())
                    if task is None:validate_fixture(files,gpu=gpu)
                    else:task.validate(files)
                    if notices.expired:break
                    if files!=selected_files:
                        snapshot=archive.publish_submission(files,deadline=notices.deadline_monotonic)
                        selected_files=files;trace('checkpoint_accepted',digest=snapshot['digest'])
                    feedback={'status':'structurally_valid','remaining_seconds':notices.remaining_seconds()}
                except ValueError as exc:
                    feedback={'status':'invalid_submission','error':str(exc),
                              'remaining_seconds':notices.remaining_seconds()}
                    trace('structural_error',response=feedback)
                except TimeoutError:
                    trace('development_deadline');break
                if kind=='finish':break
            else:raise ValueError('unsupported agent action')
        else:
            trace('controller_action_budget_exhausted',limit=max_actions)
        notices.freeze()
        if callable(getattr(agent,'freeze',None)):agent.freeze()
        frozen=archive.freeze(); phase='freeze'
        trace('submission_frozen',digest=None if frozen is None else frozen['digest'])
        if await dev.close() is not True:
            raise RuntimeError('development cleanup unconfirmed; grading prohibited')
        if frozen is None:
            result.update(status='agent_failed',reason='missing_valid_submission')
        else:
            phase='grading_provisioning'
            grader=factory(archive.path/'backend-grading',phase_seconds=grading_seconds,wheel=fixture_wheel(),profile=profile)
            backends.append(grader); grading_runtime=await grader.prepare()
            if task is not None:await grader.provision_public(public_files)
            phase='hidden_grading'; deadline=time.monotonic()+grading_seconds
            await asyncio.wait_for(grader.stage(selected_files),max(0,deadline-time.monotonic()))
            if task is not None:
                await asyncio.wait_for(grader.seal_submission(),max(0,deadline-time.monotonic()))
            rows=[]
            # Maintainer-only fixture cases. No further calls to the coding agent.
            for value in ((7,-3) if task is None else ()):
                remaining=deadline-time.monotonic()
                if remaining<=0:raise TimeoutError('grading deadline')
                argv=['python3','/work/submission/main.py',str(value)]
                if gpu:
                    from caesrbench.runtime.gpu_compatibility import probe_arguments
                    argv.extend(probe_arguments(grading_runtime))
                response=await asyncio.wait_for(grader.execute(argv,min(profile.command_wall_seconds,remaining)),remaining)
                try:
                    output=json.loads(response['stdout'])
                    correct=response['exit_code']==0 and output.get('value')==2*value
                    if gpu:
                        from caesrbench.runtime.gpu_compatibility import probe_passed
                        uuids=grading_runtime.get('selected_uuids',[grading_runtime['selected_uuid']])
                        options={'expected_uuids':uuids} if len(uuids)==2 else {}
                        correct=correct and probe_passed(json.dumps(output.get('gpu')),'cuda',grading_runtime['selected_uuid'],**options)
                    else:correct=correct and output=={'value':2*value}
                except (ValueError,KeyError):correct=False
                rows.append({'input':value,'correct':correct,'execution':response})
            if task is None:
                result.update(status='completed' if all(r['correct'] for r in rows) else 'agent_failed',
                              fixture_passed=all(r['correct'] for r in rows),hidden_results=rows,
                              artifact_digest=frozen['digest'])
            else:result.update(await task.grade(grader,deadline,profile))
    except TimeoutError:
        result.update(status='agent_failed' if phase=='development' else 'infrastructure_failed',
                      reason=phase+'_deadline')
    except asyncio.CancelledError:
        result.update(status='cancelled',reason='controller_cancelled')
    except Exception as exc:
        result.update(status='infrastructure_failed',reason=type(exc).__name__)
        trace('infrastructure_error',error=str(exc))
    finally:
        if started:notices.freeze()
        if callable(getattr(agent,'freeze',None)):agent.freeze()
        frozen=archive.freeze()
        cleanup=[]
        for backend in reversed(backends):
            try:cleanup.append(await backend.close())
            except Exception as exc:
                cleanup.append(False); trace('cleanup_error',error=type(exc).__name__)
        result['cleanup_confirmed']=all(cleanup)
        if callable(getattr(agent,'audit_record',None)):
            result['agent_audit']=agent.audit_record()
            result['provider_calls']=result['agent_audit'].get('live_provider_requests')
        result['artifact_digest']=None if frozen is None else frozen['digest']
        if not all(cleanup):result.update(status='infrastructure_failed',reason='cleanup_unconfirmed',fixture_passed=False)
        if task is not None:
            result['valid_evaluation']=result['status'] in ('completed','agent_failed') and all(cleanup)
            if not result['valid_evaluation']:result['score']=None
            elif result['status']=='agent_failed':result.setdefault('score',0.0)
        phase='finished';trace('session_finished',status=result['status'])
        archive.write_results(result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive-root',type=Path,default=Path('artifacts'))
    parser.add_argument('--development-seconds',type=float,default=6000)
    parser.add_argument('--grading-seconds',type=float,default=30)
    parser.add_argument('--execute-kubernetes-mock',action='store_true')
    parser.add_argument('--profile-json',type=Path,help='ExecutionProfile JSON; gpu_count=1 or 2 requests whole GPUs')
    args=parser.parse_args()
    if not args.execute_kubernetes_mock:parser.error('explicit trusted mock Kubernetes opt-in required')
    from caesrbench.runtime.kubernetes_backend import KubernetesSandbox
    profile=ExecutionProfile.from_dict(json.loads(args.profile_json.read_text())) if args.profile_json else ExecutionProfile()
    result=asyncio.run(run_mock_session(args.archive_root,KubernetesSandbox,
        development_seconds=args.development_seconds,grading_seconds=args.grading_seconds,profile=profile))
    print(json.dumps(result,indent=2))
    return 0 if result['status']=='completed' else 2


if __name__=='__main__':
    raise SystemExit(main())
