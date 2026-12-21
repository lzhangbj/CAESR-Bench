"""Trusted runner for c3-policy-v2 submissions (D9 tasks): one policy process per case.

The runner owns the world; the policy sees only the public root, the public case file
and the observations. Camera arrays are handed over as .npy files in a per-case
temporary directory (the sandbox mounts it read-only in the Pod deployment). Limits:
init, per-callback and per-case wall time; a late or malformed reply ends the case
where it is (protocol fault, recorded as the termination reason, scored as it stands).
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

from .subgoal_scoring import mean_case_score


class PolicyFault(Exception):
    pass


def validate_manifest(directory, profile, *, require_frozen=False):
    directory = Path(directory)
    receipt_path = directory / 'freeze_receipt.json'
    if require_frozen or receipt_path.exists() or receipt_path.is_symlink():
        from .wave1_lifecycle import verify_frozen_tree
        verify_frozen_tree(directory, profile, require_identity=require_frozen)
    if not (directory / 'submission.json').is_file():
        raise ValueError('submission.json is required')
    try:
        meta = json.loads((directory / 'submission.json').read_text())
    except RecursionError as exc:
        raise ValueError('submission.json nesting exceeds parser limits') from exc
    if not isinstance(meta, dict):
        raise ValueError('submission.json must be an object')
    if meta.get('schema_version') != 'c3-policy-v2' or meta.get('profile') != profile:
        raise ValueError('submission.json must declare schema_version c3-policy-v2 and profile %s' % profile)
    cmd = meta.get('command')
    if not isinstance(cmd, list) or not cmd or not all(isinstance(c, str) and '\0' not in c for c in cmd) or not cmd[0]:
        raise ValueError('command must be a list of strings')
    entry = cmd[-1]
    if not entry.startswith('/submission/') or '..' in entry:
        raise ValueError('the entry point must live under /submission')
    if not (directory / Path(entry).relative_to('/submission')).is_file():
        raise ValueError('entry point missing: ' + entry)
    if not (directory / 'summary.md').is_file():
        raise ValueError('summary.md is required')
    if profile in ('d92-load-passage-policy',):
        from caesrbench.tasks.d9_2_load_passage.observation_options import validate_observation_options
        validate_observation_options(meta.get('observation',{}))
    return meta


class PolicyProcess:
    def __init__(self, command, *, submission_dir, public_root, env=None, init_s=60.0, callback_s=10.0, lifetime_s=900.0):
        self.callback_s = callback_s
        self.deadline = time.monotonic() + lifetime_s
        self.init_s = init_s
        submission_dir = Path(submission_dir).resolve()
        public_root = Path(public_root).resolve()
        cmd = [c.replace('/submission', str(submission_dir)) if c.startswith('/submission') else c for c in command]
        if cmd[0] in ('python', 'python3') and os.environ.get('C3_POLICY_PYTHON'):
            cmd[0] = os.environ['C3_POLICY_PYTHON']          # local evaluation: the qualified runtime interpreter
        e = dict(os.environ if env is None else env)
        e['PYTHONPATH'] = str(public_root)                    # the public package only; no maintainer tree
        e.setdefault('PYTHONUNBUFFERED', '1')
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=e,
                                     cwd=str(submission_dir))

    def _exchange(self, msg, timeout):
        timeout = min(timeout, max(0.0, self.deadline - time.monotonic()))
        if timeout <= 0:
            raise PolicyFault('policy lifetime exhausted')
        try:
            self.proc.stdin.write(json.dumps(msg, allow_nan=False) + '\n')
            self.proc.stdin.flush()
        except (BrokenPipeError, ValueError) as exc:
            raise PolicyFault('policy process closed stdin: %s' % exc)
        import select
        ready, _, _ = select.select([self.proc.stdout], [], [], timeout)
        if not ready:
            raise PolicyFault('policy reply late (> %.1f s)' % timeout)
        line = self.proc.stdout.readline()
        if not line:
            raise PolicyFault('policy process exited')
        try:
            reply = json.loads(line)
        except ValueError:
            raise PolicyFault('malformed policy reply')
        if not isinstance(reply, dict):
            raise PolicyFault('policy reply must be an object')
        return reply

    def init(self, public_root, case, seed=0):
        reply = self._exchange({'op': 'init', 'public_root': str(public_root), 'case': case, 'seed': seed}, self.init_s)
        if reply != {'ready': True}:
            raise PolicyFault('init must answer exactly {"ready": true}')

    def act(self, observation):
        reply = self._exchange({'op': 'act', 'observation': observation}, self.callback_s)
        if reply.get('stop') is True:
            return None
        if 'action' not in reply:
            raise PolicyFault('act must answer {"action": ...} or {"stop": true}')
        return reply['action']

    def close(self):
        try:
            self.proc.stdin.write(json.dumps({'op': 'close'}) + '\n')
            self.proc.stdin.flush()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        err = ''
        try:
            err = self.proc.stderr.read()[-4000:]
        except Exception:
            pass
        return err


def _descriptor_observation(observation, directory, tick):
    out = dict(observation)
    cams = {}
    for name, frame in observation.get('cameras', {}).items():
        f = dict(frame)
        for key in ('rgb', 'depth_m'):
            arr = f.get(key)
            if isinstance(arr, np.ndarray):
                path = directory / ('%s_%s_%06d.npy' % (name, key, tick))
                np.save(path, arr, allow_pickle=False)
                f[key] = {'path': str(path), 'dtype': str(arr.dtype), 'shape': list(arr.shape)}
        cams[name] = f
    out['cameras'] = cams
    return out


def run_case(world, command, *, submission_dir, public_root, case_file, horizon, limits, seed=0, keep_frames=2):
    """Run one case to completion; returns the public result plus protocol bookkeeping."""
    spec = world.spec
    world.reset()
    tmp = Path(tempfile.mkdtemp(prefix='c3_policy_frames_', dir='/dev/shm' if os.path.isdir('/dev/shm') else None))
    proc = PolicyProcess(command, submission_dir=submission_dir, public_root=public_root, **limits)
    fault = None
    began = time.perf_counter()
    policy_s = 0.0
    result = None
    try:
        try:
            proc.init(str(Path(public_root).resolve()), case_file, seed)
            tick = 0
            while tick < horizon and not world.terminated:
                obs = world.observe()
                obs.update(schema_version='c3-observation-v2', tick=tick, time_s=tick * spec.control_dt_s, case=case_file.get('name'),
                           budget={'episode_ticks_remaining': horizon - tick})
                desc = _descriptor_observation(obs, tmp, tick)
                t0 = time.perf_counter()
                action = proc.act(desc)
                policy_s += time.perf_counter() - t0
                for old in tmp.glob('*_%06d.npy' % (tick - keep_frames)):
                    old.unlink()
                if action is None:
                    break
                try:
                    row = spec.validate_action(action)
                except (ValueError, KeyError, TypeError) as exc:
                    raise PolicyFault('invalid action: %s' % exc)
                world.step(row)
                tick += 1
        except PolicyFault as exc:
            fault = str(exc)
        result = world.public_result()
        result.update(case=case_file.get('name'), ticks=world.tick, horizon=horizon,
                      termination_reason=('protocol_fault' if fault else (world.termination_reason or ('horizon' if world.tick >= horizon else 'stop'))),
                      protocol_fault=fault, wall_s=time.perf_counter() - began, policy_s=policy_s,
                      render_s=sum(s for _, s in world.render_log))
        return result
    finally:
        err = proc.close()
        if result is not None:
            result['policy_stderr_tail'] = err[-2000:] if err else ''
        shutil.rmtree(tmp, ignore_errors=True)


def run_submission(directory, profile, *, world_factory, cases, public_root, horizon, limits, renderer='blender'):
    """Run every (name, case_file, select) triple; returns per-case results and the mean. No case may be skipped."""
    meta = validate_manifest(directory, profile)
    results = []
    world = world_factory(renderer=renderer)
    try:
        for name, case_file, selector in cases:
            selector(world)
            r = run_case(world, meta['command'], submission_dir=Path(directory), public_root=public_root, case_file=case_file,
                         horizon=horizon, limits=limits)
            results.append(r)
    finally:
        world.close()
    return aggregate(profile, results)


def aggregate(profile, results, *, expected_cases=None):
    """The c3-policy-result-v2 record: per-case results and their arithmetic mean. Every declared case must be
    present exactly once; a missing or faulted-infrastructure case is an error, never a zero."""
    results = list(results)
    if expected_cases is not None:
        names = [r.get('case') for r in results]
        if names != list(expected_cases):
            raise ValueError('case results %r do not match the declared final cases %r' % (names, list(expected_cases)))
    return {'schema_version': 'c3-policy-result-v2', 'profile': profile, 'cases': results,
            'score': mean_case_score(results), 'case_count': len(results)}
