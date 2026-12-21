"""Explicit entry point for admitted D2 route validation and official execution.

Neither mode launches without --execute. Official execution additionally requires
a sealed release whose evidence is reverified immediately before provider/pod
access. Validation uses a deterministic public starter and remains unscored as a
benchmark run. This module does not create or approve qualification evidence.
"""
import argparse
import asyncio
from pathlib import Path

from caesrbench.runtime.d2_reconstruction_release import resolve_admission


async def run(manifest, output, *, mode='official', execute=False, api_key_file='api_key.yaml'):
    if execute is not True:
        raise ValueError('Explicit execute authorization is required')
    request = {'mode': mode, 'manifest': str(Path(manifest).resolve())}
    admitted, _ = resolve_admission(request)
    # Importing the provider/runner is delayed until all applicable gates pass.
    from caesrbench.runtime.d2_reconstruction_pilot import run as run_pipeline
    return await run_pipeline(admitted['case'], output,
        settings_basis=admitted['settings_basis']['path'], smoke=mode == 'validation',
        api_key_file=api_key_file, development_seconds=admitted['settings']['development_seconds'],
        admission=request)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--mode', choices=('validation', 'official'), default='official')
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--api-key-file', default='api_key.yaml', type=Path)
    args = parser.parse_args(argv)
    result = asyncio.run(run(args.manifest, args.output, mode=args.mode, execute=args.execute,
                            api_key_file=args.api_key_file))
    return 0 if result['status'] == 'evaluated' else 1


if __name__ == '__main__':
    raise SystemExit(main())
