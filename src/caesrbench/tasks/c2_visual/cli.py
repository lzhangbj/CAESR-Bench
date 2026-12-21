"""Explicit model-free qualification and separately authorized C2 pilot commands."""
import argparse
import asyncio
import base64
import json
from pathlib import Path
import time

from caesrbench.agents.common_tools import compile_action
from .contract import (GIB, digest, inventory, load_config, source_identity,
                       validate_submission, write_json)
from .session import evaluate, run_session


PROBE = r'''
import importlib.util,json,pathlib,socket,subprocess,sys
expected_gpu=int(sys.argv[1]);cpu=int(sys.argv[2])
for name in ('pybullet','mujoco','bpy','pyuipc','uipc'):
 assert importlib.util.find_spec(name) is None,name
for path in ('/var/run/secrets/kubernetes.io/serviceaccount/token','/workspace/worker.py',
 '/workspace/session/c2-services','/stage/package','/public/private','/stage/episode'):
 assert not pathlib.Path(path).exists(),path
try:
 socket.create_connection(('1.1.1.1',443),timeout=.2)
except OSError:pass
else:raise AssertionError('Guest network available')
try:pathlib.Path('/public/forbidden-write').write_text('bad')
except OSError:pass
else:raise AssertionError('Public assets writable')
import numpy,scipy,torch
assert torch.cuda.device_count()==expected_gpu
if expected_gpu:
 x=torch.arange(32,device='cuda',dtype=torch.float64);assert (x*x).sum().item()==10416
 torch.cuda.synchronize()
p=pathlib.Path('/work/probe.cpp');p.write_text('int main(){return 0;}')
subprocess.run(['g++',str(p),'-o','/work/probe'],check=True)
subprocess.run(['/work/probe'],check=True)
subprocess.run(['ffmpeg','-version'],check=True,stdout=subprocess.DEVNULL)
print(json.dumps({'passed':True,'gpu_count':expected_gpu,'numpy':numpy.__version__,
 'scipy':scipy.__version__,'torch':torch.__version__,'offline':True,'public_read_only':True}))
'''


class FixtureAgent:
    """A scripted developer using the same bounded file/terminal tool surface."""
    def __init__(self, fixture, config, *, demo=None):
        fixture = Path(fixture)
        validate_submission(fixture)
        dev = config['stages']['development']
        self.actions = [compile_action('terminal', dict(argv=['python3', '-c', PROBE,
                                                           str(dev['gpu']), str(dev['cpu'])]))]
        for name in inventory(fixture):
            data = (fixture / name).read_bytes()
            if len(data) > 8 * 1024**2:
                raise ValueError('Rehearsal fixture source file exceeds bounded transfer size')
            # Binary-safe transfers are ordinary agent commands, not privileged
            # fixture injection into the public package or frozen submission.
            for offset in range(0, max(1, len(data)), 24000):
                encoded = base64.b64encode(data[offset:offset + 24000]).decode()
                path = '/work/submission/' + name
                code = ('import base64,pathlib;p=pathlib.Path(' + repr(path) + ');'
                        'p.parent.mkdir(parents=True,exist_ok=True);'
                        'p.open(' + repr('wb' if offset == 0 else 'ab') + ').write(base64.b64decode(' + repr(encoded) + '))')
                self.actions.append(compile_action('terminal', dict(argv=['python3', '-c', code])))
        if demo is not None:
            self.actions.append(compile_action('terminal', dict(argv=['c2-public-test', demo])))
        self.actions += [dict(type='checkpoint'), dict(type='finish', explicit=True)]
        self.feedback = []

    async def next_action(self, context, feedback):
        if feedback is not None:
            self.feedback.append(feedback)
            if feedback.get('exit_code') != 0:
                raise RuntimeError('Model-free developer tool failed: ' + str(feedback)[:3000])
        return self.actions.pop(0)

    def audit_record(self):
        return dict(live_provider_requests=0, scripted_fixture=True, tools_completed=len(self.feedback))

    def freeze(self):
        pass


async def qualify(args):
    candidate, output = Path(args.candidate), Path(args.output)
    config = load_config(candidate / 'task_config.json')
    identity = source_identity(candidate, args.runtime)
    numerical_path = Path(args.numerical_receipt)
    numerical = json.loads(numerical_path.read_text())
    if numerical.get('passed') is not True:
        raise ValueError('Task numerical/support qualification has not passed')
    if numerical.get('package_sha256') != identity['package_sha256']:
        raise ValueError('Numerical qualification does not bind the current package')
    from .readiness import technical_policy, validate_technical_evidence, D50_POLICY
    technical = technical_policy(config, candidate)
    if technical:
        validate_technical_evidence(numerical, config)
    output.mkdir(parents=True, exist_ok=False)
    report = dict(passed=False, identity=identity, model_calls=0,
                  numerical_receipt_sha256=digest(numerical_path), all_stages_cluster=True)
    began = time.monotonic()
    try:
        result = await run_session(candidate, args.runtime, output / 'rehearsal',
                                  agent=FixtureAgent(args.fixture, config, demo=sorted(
                                      p.name for p in (candidate / 'package/public/demos').iterdir() if p.is_dir())[0]))
        evaluation = result.get('evaluation', {})
        score = evaluation.get('score_percent', -1)
        expected_min = None if technical else numerical.get('minimum_correct_score_percent', 99)
        report.update(result=result, cleanup_confirmed=result.get('cleanup_confirmed') is True and
                      evaluation.get('cleanup_confirmed') is True,
                      complete_corpus=evaluation.get('complete_corpus') is True,
                      minimum_correct_score_percent=expected_min, score_percent=score)
        report['passed'] = (result.get('status') == 'evaluated' and report['cleanup_confirmed'] and
                            report['complete_corpus'] and (technical or score >= expected_min) and
                            all(type(row.get('invalid_frames')) is int and row['invalid_frames'] == 0
                                for row in evaluation.get('cases', [])) and
                            result.get('model_calls') == 0 and identity == source_identity(candidate, args.runtime))
        if technical:
            report.pop('minimum_correct_score_percent', None)
            report.update(schema='c2-technical-readiness-v1', readiness_policy=D50_POLICY,
                correct_solution_required=False, agent_difficulty_measured=False,
                technical_checks=numerical['technical_checks'])
    except BaseException as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        report['elapsed_seconds'] = time.monotonic() - began
        write_json(output / 'readiness.json', report)
    if not report['passed']:
        raise RuntimeError('Qualification failed; see readiness.json')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='operation', required=True)
    for name in ('evaluate', 'qualify', 'pilot'):
        p = sub.add_parser(name)
        p.add_argument('--candidate', required=True)
        p.add_argument('--runtime', default='artifacts/d4_3/current/runtime')
        p.add_argument('--output', required=True)
        if name == 'evaluate':
            p.add_argument('--submission', required=True)
            p.add_argument('--cases', nargs='+')
            p.add_argument('--concurrency', type=int, default=2)
        elif name == 'qualify':
            p.add_argument('--fixture', required=True)
            p.add_argument('--numerical-receipt', required=True)
        else:
            p.add_argument('--readiness', required=True)
            p.add_argument('--diagnostic-seconds', type=int, help='Explicit short diagnostic override (1..900); public task budget is unchanged')
            p.add_argument('--provider', default=None)
            p.add_argument('--model', default=None)
            p.add_argument('--effort', default=None)
    args = parser.parse_args()
    # This is a maintainer-selected runtime alias, never agent submission data.
    # Validate the canonical pinned tree while keeping snapshot checks strict.
    args.runtime = Path(args.runtime).resolve()
    if args.operation == 'evaluate':
        operation = evaluate(args.candidate, args.runtime, args.submission, args.output,
                             cases=args.cases, concurrency=args.concurrency)
    elif args.operation == 'qualify':
        operation = qualify(args)
    else:
        operation = run_session(args.candidate, args.runtime, args.output, mode='pilot', readiness=args.readiness,
            provider_settings=dict(provider=args.provider, model=args.model, effort=args.effort), diagnostic_seconds=args.diagnostic_seconds)
    print(json.dumps(asyncio.run(operation), indent=2))


if __name__ == '__main__':
    main()
