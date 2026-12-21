"""Trusted in-Pod replay of a frozen wave-1 offline submission (D8.x): no agent code, no feedback.

Runs inside a fresh simulator Pod (`wave1_offline.replay_allocated`) with the private simulator sources
on PYTHONPATH. The task's `submission.py` is the authority: it validates the frozen rows against the
public InterfaceSpec and replays them open-loop from reset on a fresh world (renderer off: no
perception takes part in a replay), scoring the terminal window with the task contract. The replay
runs twice and records whether the state trace is bit-identical, together with the sha256 of the
frozen files it consumed, so the controller can confirm it scored the accepted bytes.
"""
import argparse
import hashlib
import json
from pathlib import Path
import time

from . import wave1_profiles


def replay_frozen(directory, profile, *, twice=True, context=None):
    directory = Path(directory)
    module = wave1_profiles.submission_module(profile)
    freeze = json.loads((directory / 'freeze.json').read_text())
    if context is not None:
        from .artifact_identity import validate
        validate(freeze, profile, context=context)
    if freeze.get('profile') != profile:
        raise ValueError('frozen submission profile %r does not match %r' % (freeze.get('profile'), profile))
    def file_hash(path):
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(chunk)
        return digest.hexdigest()
    files = {name: file_hash(directory / name) for name in freeze['files']}
    if files != freeze['files']:
        raise ValueError('frozen files differ from their freeze receipt')
    started = time.monotonic()
    rows = module.validate(directory)
    validated = time.monotonic()
    first = module.replay(rows)
    replayed = time.monotonic()
    record = {'schema_version': 'c3-wave1-replay-v1', 'profile': profile, 'task_id': wave1_profiles.PROFILES[profile]['task_id'],
              'frozen': {'files': files, 'rows': len(rows)}, 'result': first, 'renderer': None,
              'timing': {'validate_s': validated - started, 'replay_s': replayed - validated}}
    if twice:
        second = module.replay(rows)
        record['replay_bit_identical'] = second['trace_sha256'] == first['trace_sha256']
        record['timing']['second_replay_s'] = time.monotonic() - replayed
    record['elapsed_wall_s'] = time.monotonic() - started
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description='Trusted model-free replay of a frozen wave-1 submission')
    parser.add_argument('--profile', required=True, choices=sorted(wave1_profiles.PROFILES))
    parser.add_argument('--submission', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args(argv)
    record = replay_frozen(args.submission, args.profile, twice=not args.once)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=1, allow_nan=False) + '\n')
    print(json.dumps({'score': record['result']['score'], 'executed_rows': record['result']['executed_rows'],
                      'termination_reason': record['result']['termination_reason']}))


if __name__ == '__main__':
    main()
