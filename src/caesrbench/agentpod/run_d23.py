"""Run the D2.3 development phase in the agent-in-Pod structure.

    PYTHONPATH=src python3 -m caesrbench.agentpod.run_d23 --agent fake \\
        --script script.json --seconds 600 --run-dir .cache/harbor/agentpod/<order>/<run>

``--agent fake`` runs ``fake_agent.py`` with the given script (model-free).

``--agent claude`` / ``--agent codex`` run the pinned CLI bundle
(``.cache/harbor/agentpod/s2a/cli/...``, delivered read-only at
``/opt/caesrbench/cli/<name>`` and sha256-verified in the Pod) through
``cli_adapters``. The key is read in-process from the user's ``api_key.yaml``
(entry ``ANTHROPIC_API_KEY`` / ``OPENAI_API_KEY``, no other source); it reaches
the container only through the exec environment on stdin. The proxy allows
exactly the route's API host. ``--version`` runs in the Pod before the clock; the
session resumes once if the CLI exits without an accepted submission while more
than 120 s remain; afterwards Harbor's converter writes ``trajectory.json``.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from caesrbench.agentpod.routes import (CONVERT, CREDENTIAL_FILE, HARBOR_PYTHON, REPO,  # noqa: F401
                                        RESUME_MIN_REMAINING, ROUTES, CredentialError, convert_trajectory,
                                        fake_agent_spec, read_api_key, real_agent_spec)
from caesrbench.agentpod.runner import run_development
from caesrbench.agentpod.tasks_d23 import D23Task

# The agent routes live in ``routes.py`` (one table for every task); this module
# keeps the D2.3-only entry point of the earlier evidence. New work: ``python3 -m
# caesrbench.agentpod.run --task D2.3 ...``.
REAL_AGENTS = {n: ROUTES[n] for n in ('claude', 'codex')}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--agent', required=True, choices=['fake', *REAL_AGENTS])
    ap.add_argument('--model', default=None, help='real agents: model (default per CLI)')
    ap.add_argument('--credential-file', type=Path, default=CREDENTIAL_FILE)
    ap.add_argument('--script', type=Path, help='fake agent script (JSON)')
    ap.add_argument('--seconds', type=float, default=3600)
    ap.add_argument('--remind-lead', type=float, default=600, help='reminder lead seconds')
    ap.add_argument('--run-dir', type=Path, required=True)
    ap.add_argument('--order-id', default='s1d')
    ap.add_argument('--published', type=Path, default=None, help='kept D2.3 package (published/)')
    ap.add_argument('--start-timeout', type=float, default=1800)
    args = ap.parse_args(argv)
    if args.agent == 'fake' and not args.script:
        ap.error('--agent fake needs --script')
    run_dir = args.run_dir.resolve()
    if args.agent in REAL_AGENTS:
        try:
            agent = real_agent_spec(args.agent, credential_file=args.credential_file, model=args.model)
        except CredentialError as exc:
            print(f'stopped before creating Pods: {exc}', file=sys.stderr)
            return 2
    run_dir.mkdir(parents=True, exist_ok=True)
    task = D23Task(**({'published': args.published} if args.published else {}))
    if args.agent == 'fake':
        agent = fake_agent_spec(args.script, run_dir)
    agent.info['seconds'] = args.seconds
    result = asyncio.run(run_development(task, agent, seconds=args.seconds, run_dir=run_dir,
                                         order_id=args.order_id, remind_lead=args.remind_lead,
                                         start_timeout_sec=args.start_timeout))
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0 if result.get('ok') and result.get('cleanup_all_gone') else 1


if __name__ == '__main__':
    sys.exit(main())
