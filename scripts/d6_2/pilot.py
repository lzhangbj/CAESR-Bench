"""One authorized bounded local pilot. Provider tools are disabled; guest tools only."""
import sys, argparse, json
from pathlib import Path
from common import ROOT, DEFAULT, verify, read
from sandbox import run, write, sha
parser = argparse.ArgumentParser()
parser.add_argument('--base', default=str(DEFAULT))
parser.add_argument('--out')
parser.add_argument('--allow-live', action='store_true')
parser.add_argument('--provider');parser.add_argument('--model');parser.add_argument('--effort');parser.add_argument('--diagnostic-seconds',type=int)
args = parser.parse_args()
BASE = Path(args.base)
PUBLIC = BASE / 'public'
OUT = Path(args.out) if args.out else BASE / 'unused-dry-run'
import sys, asyncio, time, shutil, traceback
sys.path.insert(0, str(ROOT / 'src'))
from caesrbench.tasks.d6_common.admission import require_launch
from caesrbench.tasks.d6_common.budget import DEVELOPMENT_SECONDS, TOOL_SECONDS, EVALUATION_SECONDS, PACKAGING_SECONDS, DevelopmentDeadline
from caesrbench.tasks.d6_common.evaluation import snapshot_submission
from caesrbench.tasks.d6_common.lifecycle import terminal_fields, run_tracked
from caesrbench.tasks.c2_common.agent import C2ControlledAgent as ControlledAgent
from caesrbench.tasks.c2_common.provider import create_model, resolve_launch_settings
from caesrbench.tasks.c2_common.agent_tools import TOOLS, compile_action
from caesrbench.tasks.d4_1_rigid_collision.session import provider_preflight

def packaging(work, seconds=DEVELOPMENT_SECONDS):
    return run(work,PUBLIC,['python3','/public/self_check.py','--task','D6.2'],seconds)

async def main(*, provider_settings=None, development_seconds=None):
    budget = DEVELOPMENT_SECONDS if development_seconds is None else development_seconds
    if development_seconds is not None and not 1<=development_seconds<=900:raise ValueError('Diagnostic duration must be 1..900 seconds')
    verify(BASE)
    require_launch(BASE,ROOT,diagnostic_seconds=development_seconds)
    provider_settings=resolve_launch_settings(development_seconds,**(provider_settings or {}))
    directory = OUT
    directory.mkdir(exist_ok=False)
    work = directory / 'work'
    (work / 'submission').mkdir(parents=True)
    (work / 'tool_logs').mkdir()
    write(directory / 'launch.json', dict(plan_sha256=sha(BASE / 'profile.json'), public_manifest_sha256=sha(BASE / 'public_manifest.json'), controller_sources={p.name: sha(p) for p in Path(__file__).parent.glob('*.py')}, authorization='Explicit --allow-live pilot launch; release integrity verified', seconds=budget, runs=1, per_tool_seconds=None))
    model, route = create_model(directory / 'provider', allow_live=True, **(provider_settings or {}))
    write(directory / 'route.json', route)
    agent = ControlledAgent(model, settings=dict(getattr(model,'default_settings',{})), max_requests=None, max_context_bytes=None, max_retries=None, explicit_submission=True,tools=TOOLS,action_compiler=compile_action)
    deadline = DevelopmentDeadline() if development_seconds is None else DevelopmentDeadline(seconds=budget)
    start = time.monotonic()
    feedback = None
    cleanup_confirmed = None
    cleanup_records = []
    actions = []
    status = 'running'
    try:
        while time.monotonic() - start < budget:
            remaining = deadline.remaining()
            action = await asyncio.wait_for(agent.next_action(dict(task='D6.2 material-history inference from RGB videos and known force controls', task_path='/public/TASK.md', sdk_path='/public/protocol.json', remaining_seconds=remaining, periodic_time_only=True,development_seconds=budget, feedback_policy='Public packaging and your own demos only; no numeric truth feedback'), feedback), timeout=remaining)
            actions.append(dict(elapsed=time.monotonic() - start, action=action))
            write(directory / 'actions.json', actions)
            write(directory / 'agent.json', agent.audit_record())
            write(directory / 'provider_records.json', model.records)
            print('ACTION', len(actions), action['type'], flush=True)
            if action['type'] == 'exec':
                feedback = await asyncio.to_thread(run_tracked,cleanup_records,run, work, PUBLIC, action['argv'], deadline.remaining(action.get('timeout_seconds')))
                cleanup_confirmed = feedback.get('cleanup_confirmed',cleanup_confirmed)
                log = work / 'tool_logs' / f'{len(actions):04d}.json'
                write(log, feedback)
                feedback['output_logs'] = {'full': '/work/tool_logs/' + log.name}
            elif action['type'] in ['checkpoint', 'finish']:
                if action.get('check_level')=='package':feedback=await asyncio.to_thread(run_tracked,cleanup_records,run,work,PUBLIC,['python3','/public/c2_tools.py','package-check'],deadline.remaining())
                else:feedback = await asyncio.to_thread(run_tracked,cleanup_records,packaging, work, deadline.remaining())
                cleanup_confirmed = feedback.get('cleanup_confirmed',cleanup_confirmed)
                if action['type'] == 'finish' and action.get('explicit') and (feedback['exit_code'] == 0):
                    deadline.check()
                    frozen = directory / 'submission'
                    try:manifest=snapshot_submission(work/'submission',frozen,deadline=deadline)
                    except ValueError as exc:
                        feedback=dict(exit_code=1,stdout='',stderr=str(exc),submission_accepted=False);continue
                    write(directory/'submission_manifest.json',manifest)
                    deadline.check()
                    agent.submission_accepted(dict(accepted=True, structural_only=False,public_interface_only=True))
                    status = 'submitted'
                    break
            elif action['type'] == 'stop':
                status = 'no_submission'
                break
            else:
                raise ValueError('unsupported action ' + str(action))
        else:
            status = 'deadline_no_submission'
    except (asyncio.TimeoutError, TimeoutError):
        status = 'deadline_no_submission'
    except BaseException as e:
        status = 'infrastructure_error'
        write(directory / 'error.json', dict(type=type(e).__name__, message=str(e), traceback=traceback.format_exc()))
    finally:
        agent.freeze()
        write(directory / 'agent.json', agent.audit_record())
        write(directory / 'provider_records.json', model.records)
        report = dict(status=status, seconds=time.monotonic() - start, backend=route.get('provider',route.get('backend')), requested_model=route.get('model'), provider_route=route, requests=agent.requests, input_tokens=agent.input_tokens, output_tokens=agent.output_tokens, retries=agent.retries, official_qualification=False, scope='One RGB learning attempt; separately frozen private test evaluated only after submission')
        report.update(terminal_fields(status,directory,cleanup_confirmed=cleanup_confirmed,cleanup_records=cleanup_records))
        write(directory / 'result.json', report)
        print(json.dumps(report), flush=True)
if __name__ == '__main__':
    if not args.allow_live:
        print(json.dumps(dict(model_calls=0, backend='claude-local', model='claude-opus-5-5', message='Dry run only. Use --allow-live --out NEW_DIRECTORY to start the separately authorized pilot.')))
    else:
        if not args.out:
            parser.error('--out is required with --allow-live')
        asyncio.run(main(provider_settings=dict(provider=args.provider,model=args.model,effort=args.effort),development_seconds=args.diagnostic_seconds))
