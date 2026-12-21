#!/usr/bin/env python3
"""TEST ONLY. Model-free stand-in for an agent CLI ("stub agent"); it never calls a model.

It exists to test the agent-run path end to end without a model or a real API key: the harness
mounts it as the ``stub`` CLI bundle at ``/opt/caesrbench/cli/stub`` (``bin/stub-agent``, with a
``bundle.json`` verified inside the agent container like every real CLI), checks ``--version`` as
the agent user before the clock, feeds the instruction on stdin, passes a (fake) key through the
exec environment, and restarts it with ``--resume`` like a real CLI. A score obtained with it
says nothing about any model.

    stub-agent --version
    stub-agent run --mode example|invalid|hang [--resume MESSAGE]     (instruction on stdin)

Modes (``--model stub-<mode>`` of ``python -m caesrbench.agentpod.run --agent stub``):

* ``example``: build a plausible submission from the task's public example where one is known
  (D1: ``/public/interface/minimal_scene.py`` run with Blender, packaged with ``scene_tool.py``),
  else an intentionally invalid one; ``caesrbench-submit``; ``caesrbench-time``;
  ``caesrbench-finish``.
* ``invalid``: an intentionally invalid submission; submit (rejected), time, finish (refused: no
  accepted submission), exit 3, so the session restarts it and finally submits automatically.
* ``hang``: build the same submission as ``example`` but never submit or finish; sleep until the
  session's deadline ends it (tests the automatic final submission and clean-up).

Every action is one JSON line in ``/logs/agent/stub-agent.jsonl`` (pulled as the agent trace)
and on stdout. :func:`stub_trajectory` (controller side) turns that log into ``trajectory.json``
with zero token usage and zero cost. Standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

NAME = 'caesrbench-stub-agent'
VERSION = '1'
MODES = ('example', 'invalid', 'hang')
KEY_ENV = 'STUB_API_KEY'
LOG_NAME = 'stub-agent.jsonl'
TAIL = 3000
SUBMISSION = '/work/submission'
BLENDER_CANDIDATES = ('/opt/blender/blender',)     # where the C1 runtime places Blender 4.5.3 (not on PATH)


def _utc() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


class _Log:
    def __init__(self, log_dir: str):
        os.makedirs(log_dir, exist_ok=True)
        self.fh = open(os.path.join(log_dir, LOG_NAME), 'a', buffering=1)

    def __call__(self, event: str, **fields) -> dict:
        rec = {'agent': NAME, 'event': event, 'utc': _utc(), **fields}
        line = json.dumps(rec, sort_keys=True)
        self.fh.write(line + '\n')
        print(line, flush=True)
        return rec


def _sh(log: _Log, what: str, argv: list, timeout: float = 1800) -> int:
    t = time.monotonic()
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        rc, out, err = r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        rc, out, err = None, '', f'{type(exc).__name__}: {exc}'
    log('command', what=what, argv=[str(a) for a in argv], code=rc, seconds=round(time.monotonic() - t, 2),
        stdout=(out or '')[-TAIL:], stderr=(err or '')[-TAIL:])
    return rc if rc is not None else 127


def _invalid(log: _Log) -> None:
    os.makedirs(SUBMISSION, exist_ok=True)
    with open(os.path.join(SUBMISSION, 'STUB-INVALID.txt'), 'w') as f:
        f.write('Intentionally invalid submission written by the model-free stub agent (test only).\n')
    log('wrote', what='intentionally invalid submission', path=SUBMISSION + '/STUB-INVALID.txt')


def _d1_example(log: _Log) -> bool:
    """D1 tasks: the public minimal example, a summary, packaging and validation (public tools)."""
    example = '/public/interface/minimal_scene.py'
    tool = '/public/interface/scene_tool.py'
    blender = shutil.which('blender') or next((p for p in BLENDER_CANDIDATES if os.access(p, os.X_OK)), None)
    missing = [what for what, ok in (('example', os.path.isfile(example)), ('scene_tool', os.path.isfile(tool)),
                                     ('blender', bool(blender))) if not ok]
    if missing:
        log('message', text=f'no usable public example ({", ".join(missing)} missing)')
        return False
    os.makedirs(SUBMISSION, exist_ok=True)
    rc = _sh(log, 'public minimal example', [blender, '--background', '--python-exit-code', '2', '--python',
                                             example, '--', '--public', '/public', '--output', SUBMISSION])
    if rc != 0:
        return False
    summary = os.path.join(SUBMISSION, 'summary.md')
    if not os.path.exists(summary):
        with open(summary, 'w') as f:
            f.write('# Summary\n\nStub agent (test only): the unmodified public minimal example; '
                    'no reconstruction was attempted.\n')
    _sh(log, 'package', ['python3', tool, 'package', SUBMISSION])
    _sh(log, 'validate', ['python3', tool, 'validate', SUBMISSION])
    return True


def prepare(log: _Log, mode: str) -> str:
    if mode != 'invalid' and _d1_example(log):
        return 'example'
    _invalid(log)
    return 'invalid'


def run(mode: str, resume: str | None, log_dir: str) -> int:
    log = _Log(log_dir)
    text = sys.stdin.read() if not sys.stdin.isatty() else ''
    log('start', version=VERSION, mode=mode, resumed=resume is not None, cwd=os.getcwd(), uid=os.getuid(),
        stdin_chars=len(text), stdin_sha256=hashlib.sha256(text.encode()).hexdigest(),
        key_present=bool(os.environ.get(KEY_ENV)), note='TEST ONLY: no model is called')
    if resume is not None:
        log('message', text='resumed by the session; checking the time and ending')
        _sh(log, 'time', ['caesrbench-time'])
        rc = _sh(log, 'finish', ['caesrbench-finish'])
        return 0 if rc == 0 else 3
    kind = prepare(log, mode)
    log('message', text=f'prepared a {kind} submission in {SUBMISSION}')
    if mode == 'hang':
        _sh(log, 'time', ['caesrbench-time'])
        log('message', text='hang mode: not submitting; waiting for the deadline')
        while True:
            time.sleep(3600)
    if shutil.which('caesrbench-check'):
        _sh(log, 'check', ['caesrbench-check'])
    rc = _sh(log, 'submit', ['caesrbench-submit'])
    log('message', text=f'submission answer: exit code {rc}')
    _sh(log, 'time', ['caesrbench-time'])
    rc = _sh(log, 'finish', ['caesrbench-finish'])
    log('exit', code=0 if rc == 0 else 3)
    return 0 if rc == 0 else 3


def main(argv: list) -> int:
    if argv[:1] == ['--version']:
        print(f'{NAME} {VERSION} (TEST ONLY, no model)')
        return 0
    if not argv or argv[0] != 'run':
        print(__doc__, file=sys.stderr)
        return 2
    args = list(argv[1:])
    mode, resume, log_dir = 'example', None, '/logs/agent'
    while args:
        a = args.pop(0)
        if a == '--mode' and args:
            mode = args.pop(0)
        elif a == '--resume' and args:
            resume = args.pop(0)
        elif a == '--log-dir' and args:
            log_dir = args.pop(0)
        else:
            print(f'unknown argument {a!r}', file=sys.stderr)
            return 2
    if mode not in MODES:
        print(f'unknown mode {mode!r}; one of {MODES}', file=sys.stderr)
        return 2
    return run(mode, resume, log_dir)


# ------------------------------------------------------------------ controller side

def stub_trajectory(logs_dir, out_path, model: str) -> dict | None:
    """``trajectory.json`` (ATIF-shaped: agent, steps with tool calls and observations, final metrics
    with zero usage and cost) from the pulled ``stub-agent.jsonl``; None when there is no log."""
    path = Path(logs_dir) / LOG_NAME
    if not path.is_file():
        return None
    steps, session = [], None
    for line in path.read_text(errors='replace').splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get('agent') != NAME:
            continue
        ev = rec.get('event')
        step = {'step_id': len(steps) + 1, 'timestamp': rec.get('utc'), 'source': 'agent'}
        if ev == 'start':
            session = session or rec.get('utc')
            step['message'] = f'stub agent start (mode {rec.get("mode")}, resumed {rec.get("resumed")})'
        elif ev == 'command':
            cid = f'call-{len(steps) + 1}'
            step['message'] = rec.get('what')
            step['tool_calls'] = [{'tool_call_id': cid, 'function_name': 'shell',
                                   'arguments': {'argv': rec.get('argv')}}]
            step['observation'] = {'results': [{'source_call_id': cid, 'content': json.dumps(
                {'exit_code': rec.get('code'), 'stdout': rec.get('stdout'), 'stderr': rec.get('stderr')})}]}
        elif ev in ('message', 'wrote'):
            step['message'] = rec.get('text') or rec.get('what')
        else:
            continue
        steps.append(step)
    data = {'schema_version': 'ATIF-v1.2', 'session_id': session,
            'agent': {'name': NAME, 'version': VERSION, 'model_name': model},
            'steps': steps,
            'final_metrics': {'total_prompt_tokens': 0, 'total_completion_tokens': 0, 'total_cached_tokens': 0,
                              'total_cost_usd': 0.0, 'total_steps': len(steps),
                              'extra': {'note': 'TEST ONLY stub agent: no model calls', 'cost_source': 'none'}}}
    Path(out_path).write_text(json.dumps(data, indent=1) + '\n')
    return data


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
