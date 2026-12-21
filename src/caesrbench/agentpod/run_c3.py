"""One C3 development phase with a standing simulator Pod.

    PYTHONPATH=src python3 -m caesrbench.agentpod.run_c3 --agent fake --seconds 600 \\
        --run-dir .cache/harbor/agentpod/<batch>/<run>
    PYTHONPATH=src python3 -m caesrbench.agentpod.run_c3 --agent claude --seconds 1200 \\
        --run-dir .cache/harbor/agentpod/<batch>/<run>

Pods (3): trusted egress proxy, trusted simulator (GPU), agent (uid 1000; egress
only to the proxy and to ``<simulator Pod IP>:7443``). This is the shared
``runner.run_development`` with the simulator as a companion
(:class:`sim_companion.SimCompanion`): proxy; simulator Pod; agent Pod with its
materials while the simulator service starts; before the clock the CLI
``--version`` (real agents), an agent-side Python check, the network probe,
activation and one SDK call from the agent Pod; the front end's deadline is the
session deadline; ``__terminate``, simulator record, UID-confirmed deletion.

``--agent claude``: the pinned Claude Code bundle, key from the user's
``api_key.yaml`` (entry ``ANTHROPIC_API_KEY``) exactly as ``run_d23``; the agent Pod
gets the development budget of the package's ``budget.json`` (CPU, memory,
workspace, one H100, full task Python with torch).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
from pathlib import Path

from caesrbench.agentpod import fake_agent, run_d23
from caesrbench.agentpod.backend_common import PodBackend
from caesrbench.agentpod.runner import AgentSpec, run_development
from caesrbench.agentpod.sim_companion import SimCompanion
from caesrbench.agentpod.tasks_c3 import C3Task

DEMO = Path(__file__).resolve().parent / 'c3' / 'demo_agent.py'


def fake_agent_spec(run_dir: Path, hold_seconds: float = 60) -> AgentSpec:
    bundle = run_dir / 'bundle' / 'fake'
    bundle.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(fake_agent.__file__, bundle / 'fake_agent.py')
    # Docker backend: the demo's cluster service target becomes the neutral documentation address
    from caesrbench.agentpod.backend import probe_script
    (bundle / 'demo_agent.py').write_text(probe_script(DEMO.read_text()))
    d = '/opt/caesrbench/cli/fake/demo_agent.py'
    script = {'steps': [
        {'op': 'message', 'text': 'C3 fake agent: SDK example over the network'},
        {'op': 'run', 'background': True, 'cmd': f'python3 {d} hold {hold_seconds} > /work/hold.log 2>&1'},
        {'op': 'sleep', 'seconds': 3},
        {'op': 'run', 'cmd': f'python3 {d} demo'},
        {'op': 'run', 'cmd': 'cat /work/c3_hold.json; caesrbench-time'},
        {'op': 'sleep', 'seconds': max(0, hold_seconds - 5)},
        {'op': 'run', 'cmd': 'cat /work/c3_hold.json /work/hold.log'},
        {'op': 'submit'},
    ], 'exit_code': 0}
    (bundle / 'script.json').write_text(json.dumps(script, indent=1))
    return AgentSpec(name='fake', bundle_dir=bundle, allowed_hosts=['api.anthropic.com'],
                     argv=['python3', '/opt/caesrbench/cli/fake/fake_agent.py', '/opt/caesrbench/cli/fake/script.json'])


async def run_c3(task: C3Task, agent: AgentSpec, *, seconds: float, run_dir, order_id: str = 's5b',
                 remind_lead: float = 600, kube: PodBackend | None = None, start_timeout_sec: float = 1800,
                 startup_timeout_sec: float = 1500, poll_interval: float = 2.0,
                 control_probe_at=(60.0, 600.0, 1100.0)) -> dict:
    sim = SimCompanion(task, startup_timeout_sec=startup_timeout_sec,
                       control_probe_at=[t for t in control_probe_at if t < seconds])
    return await run_development(task, agent, seconds=seconds, run_dir=run_dir, order_id=order_id,
                                 remind_lead=remind_lead, kube=kube, start_timeout_sec=start_timeout_sec,
                                 poll_interval=poll_interval, companions=[sim])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--agent', required=True, choices=['fake', 'claude'])
    ap.add_argument('--model', default=None, help='claude: model (default claude-opus-5-5)')
    ap.add_argument('--credential-file', type=Path, default=run_d23.CREDENTIAL_FILE)
    ap.add_argument('--seconds', type=float, default=1200)
    ap.add_argument('--remind-lead', type=float, default=600)
    ap.add_argument('--hold-seconds', type=float, default=60)
    ap.add_argument('--run-dir', type=Path, required=True)
    ap.add_argument('--order-id', default='s5b')
    ap.add_argument('--prepared', type=Path, default=None)
    ap.add_argument('--start-timeout', type=float, default=1800)
    ap.add_argument('--sim-exclude-node', action='append', default=[],
                    help='keep the simulator Pod off this node (repeatable)')
    ap.add_argument('--dev-budget', action='store_true',
                    help='fake agent: use the budget.json development resources (always on for claude)')
    args = ap.parse_args(argv)
    run_dir = args.run_dir.resolve()
    kw = {'prepared': args.prepared} if args.prepared else {}
    kw['sim_exclude_nodes'] = tuple(args.sim_exclude_node)
    if args.agent == 'claude':
        try:
            agent = run_d23.real_agent_spec('claude', credential_file=args.credential_file, model=args.model)
        except run_d23.CredentialError as exc:
            print(f'stopped before creating Pods: {exc}', file=sys.stderr)
            return 2
        task = C3Task.development_budget(**kw)
    run_dir.mkdir(parents=True, exist_ok=True)
    if args.agent == 'fake':
        task = C3Task.development_budget(**kw) if args.dev_budget else C3Task(**kw)
        agent = fake_agent_spec(run_dir, args.hold_seconds)
    agent.info['seconds'] = args.seconds
    result = asyncio.run(run_c3(task, agent, seconds=args.seconds, run_dir=run_dir, order_id=args.order_id,
                                remind_lead=args.remind_lead, start_timeout_sec=args.start_timeout))
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0 if result.get('ok') and result.get('cleanup_all_gone') else 1


if __name__ == '__main__':
    sys.exit(main())
