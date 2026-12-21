"""Launch the selected gyro candidate through the qualified common C2 lifecycle."""
import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from caesrbench.tasks.c2_visual.contract import load_config
from caesrbench.tasks.c2_visual.session import run_session
from caesrbench.tasks.d4_common.current import selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', type=Path)
    parser.add_argument('--runtime', type=Path, default=ROOT / 'artifacts/d4_3/current/runtime')
    parser.add_argument('--readiness', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--diagnostic-seconds', type=int)
    parser.add_argument('--provider')
    parser.add_argument('--model')
    parser.add_argument('--effort')
    parser.add_argument('--allow-live', action='store_true')
    args = parser.parse_args()
    if not args.allow_live:
        parser.error('Explicit --allow-live is required')
    from caesrbench.tasks.c2_common.provider import resolve_launch_settings
    settings = resolve_launch_settings(args.diagnostic_seconds, args.provider, args.model, args.effort)
    candidate = args.candidate or selected('D4.5')
    config = load_config(candidate / 'task_config.json')
    if config['task_id'] != 'D4.5' or config['stages']['development']['seconds'] != 6000:
        raise ValueError('Expected the D4.5 100-minute task contract')
    result = asyncio.run(run_session(candidate, args.runtime.resolve(), args.output, mode='pilot',
        readiness=args.readiness, diagnostic_seconds=args.diagnostic_seconds,
        provider_settings=settings))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
