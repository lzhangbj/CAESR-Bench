"""Generic development run of any task by id.

    PYTHONPATH=src python3 -m caesrbench.agentpod.run --task D2.3 --agent fake --script s.json \\
        --run-dir .cache/harbor/agentpod/<group>/<run> [--seconds N] [--remind-lead N]
    PYTHONPATH=src python3 -m caesrbench.agentpod.run --task D2.3 --agent claude --seconds 1200 \\
        --run-dir ... [--model M] [--allow-early-finish | --finish-lead N]
    PYTHONPATH=src python3 -m caesrbench.agentpod.run --task D2.3 --model-slug kimi-k3 --run-dir ... \\
        [--effort high] [--diagnostic-kill-cli-at SECONDS]

Models: ``--model-slug`` picks a model of :data:`routes.MODELS` (route and model id;
``--agent`` may be omitted or must be that route). ``--model`` outside the table is refused
unless ``--allow-unlisted-model``. ``--effort`` (default ``high``; any level the route's CLI defines
for the model, :func:`routes.supported_efforts`, others are refused before launch) is passed the way
the route's CLI takes it and recorded in ``run.json`` (``agent_info``).
``--diagnostic-kill-cli-at T`` kills the CLI's own process once at session time T (diagnostic).
The fake agent takes ``--resume-script`` (run when the CLI is started again).

``--agent fake`` runs the scripted model-free agent (``--script``); ``claude``/``codex``/
``gemini``/``opencode``/``kimi`` run the pinned CLI bundle of :data:`routes.ROUTES` with the key of
that route from the user's ``api_key.yaml`` (OpenCode needs ``--model provider/model``).
The task comes from :func:`tasks.registry.get_task`; :class:`SpecTask` adapts it to the
shared :func:`runner.run_development` (proxy, agent Pod, warmup, clock, submit, cleanup).

Public use (Docker backend), one command from the agent run to the score:

    python -m caesrbench.agentpod.run --task D1.1 --agent claude --model claude-opus-5-5 \\
        --materials <dataset root> --api-key-env ANTHROPIC_API_KEY --run-dir <new dir>

``--materials ROOT`` sets the task's material variables from ``ROOT/tasks/<task>/repack-record.json``
(``harness_env``; only directories that exist) and the shared ones (C1: the Blender CUDA seed, C4: the
runtime assets); the process then restarts itself once with them, because they are read at import.
A variable already set to another value is an error. Key (one of): ``--api-key-env NAME`` (read, then
removed from this process's environment), ``--api-key-file PATH`` (a file holding only the key) or
``--credential-file`` (YAML, entry of the route). The key reaches the agent container only through
the exec environment on stdin; it is never put in argv, never printed, and every file of the run
directory (development and evaluation) is scanned for it (a hit fails the run and is redacted).
CLI bundles are built beforehand with ``python -m caesrbench.agentpod.cli_bundles build`` and, on the
Docker backend, checked against ``cli_pins.json`` before any container exists.

``--evaluate`` (default on the Docker backend; the Kubernetes official runners evaluate separately)
evaluates the last accepted submission in fresh containers into ``<run-dir>/eval`` and writes
``<run-dir>/score.json``. ``--agent stub`` (TEST ONLY, ``--model stub-example|stub-invalid|stub-hang``)
runs the model-free stub CLI through the same interface. ``--seconds``/``--budget`` overrides the
task's budget (3600 s by default) for diagnostics; the score record marks it.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path
from types import SimpleNamespace

# Material variables a dataset task folder may set (repack-record.json "harness_env"), without prefix.
MATERIAL_VARS = ('AGENTPOD_C1_CACHE', 'PUBLICATION_RECOVERY', 'C2_BUILD_RECORDS', 'C2_LOOP', 'WORKSPACE',
                 'ORIGINAL_CHECKOUT', 'C4_RELEASES')
ENV_PREFIX = 'CAESRBENCH_'
TASK_DIR = '<task dir>/'


def materials_env(root: Path, task: str) -> dict:
    """``{variable: path}`` for ``task`` from the dataset root ``root`` (see the module text)."""
    root = Path(root).resolve()
    tdir = root / 'tasks' / task
    try:
        rec = json.loads((tdir / 'repack-record.json').read_text())
    except (OSError, ValueError) as exc:
        raise ValueError(f'{tdir}/repack-record.json missing or unreadable ({type(exc).__name__}); '
                         f'download the task folder first') from None
    if rec.get('task') != task:
        raise ValueError(f'{tdir}/repack-record.json is for {rec.get("task")!r}, not {task}')
    env = {}
    for key, value in sorted((rec.get('harness_env') or {}).items()):
        suffix = key.split('_', 1)[1] if '_' in key else ''
        if suffix not in MATERIAL_VARS or not isinstance(value, str) or not value.startswith(TASK_DIR):
            raise ValueError(f'{task}: unexpected harness_env entry {key}={value!r}')
        path = tdir / value[len(TASK_DIR):]
        if path.is_dir():
            env[ENV_PREFIX + suffix] = str(path)
    family = int(re.match(r'D(\d+)\.', task).group(1)) if re.match(r'D\d+\.', task) else 0
    seed = root / 'shared/cuda-seed/blender-4.5.3'
    if family in (1, 2, 3) and seed.is_dir():
        env[ENV_PREFIX + 'AGENTPOD_CUDA_SEED'] = str(seed)
    assets = root / 'shared/runtime-assets'
    if family in (10, 11, 12) and assets.is_dir():
        env[ENV_PREFIX + 'C4_ASSETS'] = str(assets)
    return env


def apply_materials(root: Path, task: str, argv: list, environ=None, execv=None) -> dict:
    """Set the material variables; restart this command once (``execv``) when one was missing.
    A variable already set to a different value is a ``ValueError``."""
    environ = os.environ if environ is None else environ
    want = materials_env(root, task)
    conflict = {k: v for k, v in want.items() if environ.get(k) not in (None, '', v)}
    if conflict:
        raise ValueError(f'already set to other values: {sorted(conflict)} (unset them or drop --materials)')
    missing = {k: v for k, v in want.items() if environ.get(k) != v}
    if missing:
        environ.update(missing)
        flags = ['-B'] if sys.flags.dont_write_bytecode else []
        (execv or os.execv)(sys.executable, [sys.executable, *flags, '-m', __spec__.name if __spec__ else
                                             'caesrbench.agentpod.run', *argv])
    return want


from caesrbench.agentpod.evaluate_common import materials_size_for  # noqa: E402
from caesrbench.agentpod.instruction import instruction_for  # noqa: E402
from caesrbench.agentpod.routes import (AGENTS, CREDENTIAL_FILE, DEFAULT_EFFORT, EFFORTS, EXTRA_MODELS,  # noqa: E402
                                        MODELS, ROUTES, STUB, STUB_MODELS, check_effort, CredentialError,
                                        fake_agent_spec, key_from_env, key_from_file, real_agent_spec,
                                        select_model, stub_agent_spec)
from caesrbench.agentpod.runner import run_development  # noqa: E402
from caesrbench.agentpod.session import _takes_copy_info  # noqa: E402
from caesrbench.agentpod.tasks.registry import get_task  # noqa: E402
from caesrbench.agentpod.tasks.spec import TaskSpec  # noqa: E402

WARMUP_DIR = '/work/.wb-warmup'
_MARKER = re.compile(r'((?:CAESRBENCH|WB)_[A-Z0-9_]+)=(.*)$')


class SpecTask:
    """The runner's task interface on top of a :class:`TaskSpec`."""

    def __init__(self, spec: TaskSpec, run_dir: Path):
        self.spec, self.run_dir = spec, Path(run_dir)
        self.task_id = spec.task_id
        self.has_submission = bool(getattr(spec, 'has_submission', True))
        self.reject_skipped = bool(getattr(spec, 'reject_skipped', False))
        self.submission_python = getattr(spec, 'submission_python', None)
        self.submission_check = getattr(spec, 'submission_check', None)
        self.keep_submission_bytecode = bool(getattr(spec, 'keep_submission_bytecode', False))
        self.keep_all_submissions = bool(getattr(spec, 'keep_all_submissions', True))
        self.warmup_retries = int(getattr(spec, 'warmup_retries', 0) or 0)
        self.warmup_timeout_sec = int(spec.warmup_timeout_sec)
        self.mounts: list = []

    def prepare(self, host_dir: Path) -> list:
        check = self.spec.check()
        (self.run_dir / 'task_check.json').write_text(json.dumps(check, indent=2, sort_keys=True))
        if not check['ok']:
            raise RuntimeError(f'{self.task_id} sources failed the check: {check["problems"][:5]}')
        materials = list(self.spec.materials)
        if self.spec.prepare_materials is not None:
            materials += list(self.spec.prepare_materials(Path(host_dir)))
        overrides = {m.target: m.override_record() for m in materials if m.overrides}
        if overrides:
            (self.run_dir / 'overrides.json').write_text(json.dumps(overrides, indent=2, sort_keys=True))
        self.mounts = [m.mount(host_dir) for m in materials]
        return list(self.mounts)

    def materials_size(self) -> str:
        size = materials_size_for(self.mounts, self.spec.dev_resources.materials_size)
        return size

    def pod_kwargs(self) -> dict:
        return self.spec.dev_resources.pod_kwargs()

    def container_env(self) -> dict:
        return dict(self.spec.env)

    def instruction(self, seconds: float, remind_lead: float, finish_lead: float | None = None) -> str:
        return instruction_for(self.spec, seconds, remind_lead, finish_lead)

    def validate(self, path, info=None):
        """``info`` (what the copy left out, dropped bytecode, ...) is passed on to a task
        validator that takes a second argument."""
        if self.spec.validate is None:
            return False, 'this task has no submission'
        if info is not None and _takes_copy_info(self.spec.validate):
            return self.spec.validate(path, info)
        return self.spec.validate(path)

    async def warmup(self, env, run_dir: Path) -> dict:
        spec = self.spec
        if not spec.warmup_argv:
            return {'skipped': True}
        for name, src in sorted(spec.warmup_files.items()):
            await env.put_file_bytes(f'{WARMUP_DIR}/{name}', Path(src).read_bytes())
        cmd = ' '.join(shlex.quote(a) for a in spec.warmup_argv) + f'; rc=$?; rm -rf {WARMUP_DIR}; exit $rc'
        t = time.monotonic()
        res = await env.exec(cmd, cwd='/work', timeout_sec=int(spec.warmup_timeout_sec))
        seconds = round(time.monotonic() - t, 3)
        (Path(run_dir) / 'warmup.log').write_text(
            ((res.stdout or '') + '\n--- stderr\n' + (res.stderr or ''))[-200000:])
        markers = {}
        for line in (res.stdout or '').splitlines():
            m = _MARKER.match(line)
            if m:
                try:
                    markers[m.group(1)] = json.loads(m.group(2))
                except ValueError:
                    markers[m.group(1)] = m.group(2)[:500]
        (Path(run_dir) / 'warmup.json').write_text(json.dumps(
            {'rc': res.return_code, 'seconds': seconds, 'markers': markers}, indent=2, sort_keys=True, default=str))
        if res.return_code != 0:
            raise RuntimeError(f'{self.task_id} warmup failed (rc={res.return_code}); see warmup.log')
        return {'rc': res.return_code, 'seconds': seconds, 'markers': sorted(markers)}


async def run_task(spec: TaskSpec, agent, *, seconds: float, run_dir: Path, order_id: str,
                   remind_lead: float = 600, start_timeout_sec: float = 1800, kube=None,
                   finish_lead='auto', diagnostic_kill_cli_at: float | None = None) -> dict:
    run_dir = Path(run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    task = SpecTask(spec, run_dir)
    companions = list(spec.companions(SimpleNamespace(run_dir=run_dir, seconds=seconds,
                                                      remind_lead=remind_lead, order_id=order_id)))
    return await run_development(task, agent, seconds=seconds, run_dir=run_dir, order_id=order_id,
                                 remind_lead=remind_lead, kube=kube, start_timeout_sec=start_timeout_sec,
                                 companions=companions, finish_lead=finish_lead,
                                 diagnostic_kill_cli_at=diagnostic_kill_cli_at)


def final_submission_dir(run_dir: Path, result: dict) -> Path | None:
    """The kept copy of the final ACCEPTED submission of a development run (``submissions/NN-<mode>``)."""
    final = result.get('final') or {}
    sub = result.get('submission') or {}
    if final.get('n') is None or not sub.get('valid'):
        return None
    sd = (Path(run_dir) / 'submissions').resolve()
    cand = [Path(run_dir) / sub['path']] if sub.get('path') else []
    if sd.is_dir():
        cand += sorted(p for p in sd.iterdir() if re.fullmatch(rf'0*{int(final["n"])}-.*', p.name))
    for c in cand:
        if not c.is_symlink() and c.resolve().is_dir() and c.resolve().parent == sd:
            return c.resolve()
    return None


def _read_json(path: Path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def evaluate_and_score(task_id: str, run_dir: Path, overview: dict, *, secrets: list, order_id: str,
                       budget_default: float, evaluate=None) -> dict:
    """Evaluate the final accepted submission into ``run_dir/eval`` and write ``run_dir/score.json``.
    ``secrets``: the run's key values; ``eval/`` and the record are scanned for them like the
    development evidence. Returns the score record."""
    from caesrbench.agentpod import trace as trace_mod
    run_dir = Path(run_dir)
    result = _read_json(run_dir / 'result.json') or {}
    traj = _read_json(run_dir / 'trajectory.json') or {}
    info = overview.get('agent_info') or {}
    subs = result.get('submissions') or []
    rec = {'schema': 'caesrbench-agent-run-score-v1', 'task': task_id, 'agent': overview.get('agent'),
           'model': info.get('model'), 'cli_version': info.get('cli_version'), 'test_only': bool(info.get('test_only')),
           'budget_seconds': overview.get('seconds'),
           'budget_override': float(overview.get('seconds') or 0) != float(budget_default),
           'development': {'ok': overview.get('ok'), 'error': overview.get('error'),
                           'cleanup_all_gone': overview.get('cleanup_all_gone'),
                           'ended_by': result.get('ended_by'), 'exit_reason': result.get('exit_reason'),
                           'budget_used_fraction': result.get('budget_used_fraction'),
                           'submissions': len(subs), 'accepted': sum(1 for s in subs if s.get('accepted')),
                           'final': result.get('final'),
                           'key_scan_hits': (overview.get('key_scan_run_dir') or {}).get('hits')},
           'usage': traj.get('final_metrics'),
           'trace_files': {n: (run_dir / n).is_file() for n in ('trajectory.json', 'summary.json', 'result.json')},
           'evaluation': None, 'score': None, 'status': None}
    final = final_submission_dir(run_dir, result)
    if not overview.get('ok') or not overview.get('cleanup_all_gone'):
        rec['status'] = 'development_failed'
    elif final is None:
        rec.update(status='no_accepted_submission', score=0.0)
    else:
        eval_dir = run_dir / 'eval'
        rec['submission_dir'] = str(final.relative_to(run_dir.resolve()))
        try:
            if evaluate is None:
                from caesrbench.agentpod.evaluate import evaluate_task
                evaluate = evaluate_task
            ev = asyncio.run(evaluate(task_id, final, eval_dir, order_id=order_id))
            # the official score, exactly as the evaluate command records it (official_score.finish): C2/C3 and
            # the rescored C1 tasks get 'score' = official, 'evaluation_score' = the evaluation's own; without an
            # official score the evaluation is not ok
            from caesrbench.agentpod import official_score
            from caesrbench.agentpod.evaluate import _save_result
            ev = official_score.finish(task_id, eval_dir.resolve(), ev, submission=final.resolve(),
                                       save=_save_result)
        except Exception as exc:  # noqa: BLE001 - recorded in the score record
            ev = {'ok': False, 'error': f'{type(exc).__name__}: {exc}'[:1000]}
        rec['evaluation'] = {k: ev.get(k) for k in ('ok', 'status', 'score', 'cleanup_all_gone', 'error',
                                                     'score_status', 'cases_brief', 'evaluation_score',
                                                     'official_scoring', 'official_score_error') if k in ev}
        if 'evaluation_score' in ev:
            rec['evaluation_score'] = ev['evaluation_score']
        rec['evaluation']['dir'] = 'eval'
        ok = bool(ev.get('ok') and ev.get('cleanup_all_gone'))
        if ok and ev.get('status') == 'invalid_submission':
            rec.update(status='invalid_submission', score=0.0 if ev.get('score') is None else ev.get('score'))
        elif ok and ev.get('score') is not None:
            rec.update(status='scored', score=ev.get('score'))
        else:
            rec['status'] = 'evaluation_failed'
        scan = trace_mod.scan_and_redact(eval_dir, secrets)
        rec['evaluation']['key_scan_hits'] = scan['hits']
        if scan['hits']:
            rec.update(status='secret_in_evidence', score=None)
    path = run_dir / 'score.json'
    path.write_text(json.dumps(rec, indent=2, sort_keys=True, default=str) + '\n')
    if secrets and trace_mod.scan_and_redact(path, secrets)['hits']:
        rec.update(status='secret_in_evidence', score=None)
        path.write_text(json.dumps(rec, indent=2, sort_keys=True, default=str) + '\n')
    return rec


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--task', required=True, help='task id, e.g. D2.3')
    ap.add_argument('--agent', default=None, choices=[*AGENTS, STUB],
                    help='route (may be omitted with --model-slug); stub: TEST ONLY model-free CLI')
    ap.add_argument('--materials', type=Path, default=None,
                    help='dataset root (tasks/, shared/): sets the task\'s material variables')
    ap.add_argument('--evaluate', action=argparse.BooleanOptionalAction, default=None,
                    help='evaluate the final accepted submission and write score.json '
                         '(default: on with the Docker backend, off with Kubernetes)')
    ap.add_argument('--model', default=None, help='real agents: model id (route default; OpenCode: required)')
    ap.add_argument('--model-slug', default=None, choices=sorted([*MODELS, *EXTRA_MODELS]),
                    help='a model of the scored model table or of routes.EXTRA_MODELS (not scored; '
                         'selects route and model id)')
    ap.add_argument('--allow-unlisted-model', action='store_true',
                    help='allow a --model that is not in the model table')
    ap.add_argument('--effort', default=DEFAULT_EFFORT,
                    help=f'reasoning effort passed to the CLI (default: high; per route/model, one of '
                         f'{", ".join(EFFORTS)})')
    ap.add_argument('--diagnostic-kill-cli-at', type=float, default=None, metavar='SECONDS',
                    help="diagnostic: SIGKILL the agent CLI's own process once at this session time")
    ap.add_argument('--resume-script', type=Path, default=None,
                    help='fake agent: script run when the session starts the CLI again')
    ap.add_argument('--seconds', '--budget', dest='seconds', type=float, default=None,
                    help="agent budget in seconds (default: the task's dev_seconds, 3600); "
                         "another value is a diagnostic override")
    ap.add_argument('--remind-lead', type=float, default=600, help='reminder lead seconds')
    ap.add_argument('--script', type=Path, help='fake agent script (JSON)')
    ap.add_argument('--fake-file', type=Path, action='append', default=[],
                    help='fake agent: extra file placed next to it in /opt/caesrbench/cli/fake (repeatable)')
    ap.add_argument('--run-dir', type=Path, required=True)
    ap.add_argument('--order-id', default='agentpod', help='Pod name prefix wb-ap-<order-id>- and label')
    keys = ap.add_mutually_exclusive_group()
    keys.add_argument('--credential-file', type=Path, default=None,
                      help=f'YAML file with one entry per route (default: {CREDENTIAL_FILE})')
    keys.add_argument('--api-key-env', metavar='NAME', default=None,
                      help='environment variable holding the key (removed from this process once read)')
    keys.add_argument('--api-key-file', type=Path, metavar='PATH', default=None,
                      help='file holding only the key (one line)')
    ap.add_argument('--start-timeout', type=float, default=1800)
    early = ap.add_mutually_exclusive_group()
    early.add_argument('--allow-early-finish', action='store_true',
                       help='no restriction: the agent may end the session at any time')
    early.add_argument('--finish-lead', type=float, default=None,
                       help='seconds before the deadline from which the agent may end the session '
                            '(default: no restriction for any agent; a value turns the older rule '
                            '"not before the last N seconds" on for this run)')
    args = ap.parse_args(argv)
    if args.agent == 'fake' and not args.script:
        ap.error('--agent fake needs --script')
    if args.agent != 'fake' and (args.script or args.resume_script):
        ap.error('--script/--resume-script are for --agent fake')
    if args.agent == 'fake' and (args.model_slug or args.model):
        ap.error('--agent fake takes no --model/--model-slug')
    if args.agent == STUB:
        args.model = args.model or STUB_MODELS[0]
        if args.model_slug or args.model not in STUB_MODELS or args.credential_file:
            ap.error(f'--agent stub takes --model one of {", ".join(STUB_MODELS)}, no --model-slug, '
                     'no --credential-file')
    elif args.agent != 'fake':
        try:
            args.agent, args.model, _ = select_model(args.agent, args.model, args.model_slug,
                                                     args.allow_unlisted_model)
            check_effort(args.agent, args.model, args.effort)
        except ValueError as exc:
            ap.error(str(exc))
    if args.agent == 'fake' and (args.api_key_env or args.api_key_file):
        ap.error('--agent fake takes no key')
    run_dir = args.run_dir.resolve()
    if any((run_dir / n).exists() for n in ('run.json', 'phases.jsonl', 'events.jsonl', 'score.json')):
        ap.error(f'{run_dir} already holds a run')
    materials = None
    if args.materials is not None:
        try:
            materials = apply_materials(args.materials, args.task, argv)
        except ValueError as exc:
            ap.error(f'--materials: {exc}')
    from caesrbench.agentpod.backend import is_container_backend
    docker = is_container_backend()
    evaluate = docker if args.evaluate is None else args.evaluate
    spec = get_task(args.task)
    seconds = float(args.seconds or spec.dev_seconds)
    try:
        api_key = source = None
        if args.api_key_env:
            api_key, source = key_from_env(args.api_key_env), f'environment variable {args.api_key_env}'
        elif args.api_key_file:
            api_key, source = key_from_file(args.api_key_file), f'key file {args.api_key_file}'
        if args.agent == 'fake':
            run_dir.mkdir(parents=True, exist_ok=True)
            agent = fake_agent_spec(args.script, run_dir, args.fake_file, resume_script=args.resume_script)
        elif args.agent == STUB:
            run_dir.mkdir(parents=True, exist_ok=True)
            agent = stub_agent_spec(run_dir, model=args.model, api_key=api_key, credential_source=source)
        else:
            if docker:
                check_pinned_bundle(args.agent)
            agent = real_agent_spec(args.agent, credential_file=args.credential_file or CREDENTIAL_FILE,
                                    model=args.model, effort=args.effort, model_slug=args.model_slug,
                                    api_key=api_key, credential_source=source)
    except (CredentialError, ValueError, OSError) as exc:
        print(f'stopped before creating Pods: {exc}', file=sys.stderr)
        return 2
    agent.info['seconds'] = seconds
    if materials:
        agent.info['materials_env'] = sorted(materials)
    finish_lead = (None if args.allow_early_finish else
                   args.finish_lead if args.finish_lead is not None else 'auto')
    result = asyncio.run(run_task(spec, agent, seconds=seconds, run_dir=run_dir, order_id=args.order_id,
                                  remind_lead=args.remind_lead, start_timeout_sec=args.start_timeout,
                                  finish_lead=finish_lead,
                                  diagnostic_kill_cli_at=args.diagnostic_kill_cli_at))
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    ok = bool(result.get('ok') and result.get('cleanup_all_gone'))
    if not evaluate or not run_dir.joinpath('run.json').is_file():
        return 0 if ok else 1
    score = evaluate_and_score(args.task, run_dir, result, secrets=agent.secret_values(),
                               order_id=f'{args.order_id}-e', budget_default=float(spec.dev_seconds))
    print(json.dumps({k: score.get(k) for k in ('status', 'score', 'evaluation')}, indent=2, sort_keys=True,
                     default=str))
    return 0 if ok and score['status'] in ('scored', 'invalid_submission', 'no_accepted_submission') else 1


def check_pinned_bundle(agent: str) -> dict:
    """Docker backend: the route's bundle must be the one ``cli_pins.json`` pins (built with
    ``python -m caesrbench.agentpod.cli_bundles build``). Raises ``ValueError`` otherwise."""
    from caesrbench.agentpod import cli_bundles
    from caesrbench.agentpod.routes import bundle_root
    pins = cli_bundles.load_pins()
    if agent not in pins:
        raise ValueError(f'no pinned bundle for {agent} (pinned: {sorted(pins)})')
    if pins[agent]['bundle'] != ROUTES[agent].bundle:
        raise ValueError(f'pin of {agent} is {pins[agent]["bundle"]}, the route reads {ROUTES[agent].bundle}')
    res = cli_bundles.verify_dir(bundle_root() / pins[agent]['bundle'], agent, pins[agent])
    if not res['ok']:
        raise ValueError(f'{agent} CLI bundle not usable: {res["problems"][:3]} '
                         f'(build it: python -m {cli_bundles.__name__} build --agent {agent})')
    return res


if __name__ == '__main__':
    sys.exit(main())
