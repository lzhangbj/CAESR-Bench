"""One command for one scored C1 cell on the agent-in-Pod harness.

    python3 -m caesrbench.agentpod.tasks.c1_official --task D2.3 --model-slug gpt-6.1-sol --budget 1800|3600 \\
        --node node1|node2 [--effort high] [--commit C] [--dev-only | --eval-only] [--plan-only] \\
        [--records-root DIR] [--evidence-root DIR] [--eval-accepted-after-session-error --reason TEXT
        [--judge-seconds N --judge-reason TEXT --commit C]]
        [--eval-only --rejudge-scored --reason TEXT --commit C [--judge-patch NAME]]
    # dry run with the model-free fake agent (records only under a non-official root):
    python3 -m caesrbench.agentpod.tasks.c1_official --task D2.1 --model-slug dryrun-fake --agent fake \\
        --script S.json [--fake-file F]... --budget 1800 --dev-seconds 600 --node node1 \\
        --records-root results/records-dryrun [--overlay-workspace] [--dryrun-evidence-root DIR]

A real run starts ``caesrbench.agentpod.run --model-slug <slug> --effort <effort>``; ``model``, ``model_id``
and ``cli`` come from ``routes.MODELS[<slug>]`` of the source snapshot, ``cli_version`` from the development
``run.json``; before evaluation ``conformance.observed_model_effort`` (snapshot code) reads model and
effort from the CLI's own records: ``confirmed`` -> evaluate (effort as read); ``unconfirmed`` -> evaluate
with the requested effort and note ``effort not read back: <reason>``; ``mismatch`` -> ``error``, not evaluated.
A fake-agent dry run always records slug ``dryrun-fake`` / model ``Fake agent (dry run)`` / cli ``fake``.

Steps: (1) new attempt ``<evidence-root>/<budget>/<task>/<slug>/attempt-N`` (official records root),
``.cache/harbor/agentpod/official-run<...>/...`` (a further pass of the grid, records root
``results/records-run<...>``: a real run like an official one; ``--evidence-root`` may only name that
directory) or ``<dryrun-evidence-root>/...`` (any other root), never reused; (2) source snapshot
``<evidence-root>/src/<commit>/`` made once with ``git archive <commit>`` of :data:`SNAPSHOT_PATHS`
piped to ``tar -x`` (dry runs with ``--overlay-workspace``: ``<commit>+ws-<hash>`` = that archive plus the workspace's
changed/untracked files under ``src/``, listed with sha256 in ``source.json``); a preflight imports the
entry points, the model table, the effort reader and the task from the snapshot; (3) record
``in_progress``, then ``caesrbench.agentpod.run`` (``--seconds`` = budget or ``--dev-seconds``) from the
snapshot; (4) infrastructure failure -> ``infra_error`` (run again for a new attempt); (5) no accepted
submission -> ``invalid_submission`` (score null, no evaluation); (6) otherwise the effort/model check,
then (``--dev-only``: stop at ``submitted_eval_pending``) ``caesrbench.agentpod.evaluate`` of the kept final
copy -> ``scored``, ``invalid_submission`` (``rule_score`` = the evaluation's own score if any) or
``infra_error`` (``--eval-only`` evaluates the last attempt again into ``eval-2``, ...); (7) the record
``<records-root>/<budget>/<task>/<slug>.json`` is written atomically after every step; (8)
``<attempt>/cleanup_plan.json`` classifies what the run left on disk. This module never deletes anything;
its only git commands are the read-only ``rev-parse``, ``archive``, ``diff`` and ``ls-files``.

``--eval-only --eval-accepted-after-session-error --reason TEXT`` (off by
default): evaluate the last accepted submission of a development session that ended with an error because
the agent's own container stopped answering or was ended. Instead of a pending record it requires (each
failure is refused with exit 2, the condition number on stderr, nothing written): (1) the record is
``infra_error`` of the last attempt with no ``eval_dir`` and the attempt has no evaluation directory, its
``dev/run.json`` and ``dev/result.json`` exist with ``cleanup_all_gone`` true, no ``*.pid`` of the attempt
is alive and the key scan has 0 hits; (2) ``final`` is an explicit submission that ``result.json`` lists as
accepted with a sha256, its kept copy exists (no ``PRUNED.json``) and its recomputed digest matches;
(3) the error is of the kind :func:`agent_container_ended` accepts; (4) ``--reason`` is not empty. It then
writes ``<attempt>/record_before_eval_after_session_error.json`` (the old record, byte copy, first call only)
and ``<attempt>/EVAL_AFTER_SESSION_ERROR.json`` (reason, digests, the values checked), and runs the normal
effort check and evaluation; the note gets one sentence ``session ended early: agent container ended (...);
budget used N%; evaluated submission #n, the last accepted; <reason>``. When that evaluation fails
(``infra_error`` with ``eval_dir``), the same command may be repeated (the saved record is kept).

Judge stage limit of D3.4 and D3.5: 5400 s by default (``JUDGE_SECONDS`` in
``tasks/d3_separate.py`` and ``tasks/d3.py``), an ordinary evaluation needs no option and records no override.
An attempt whose snapshot predates that change keeps the 1800 s of its snapshot.

``--judge-seconds N --judge-reason TEXT --commit C`` (for a cell whose judge stage ran into the old 1800 s
limit): only together
with ``--eval-only --eval-accepted-after-session-error`` and only for a task of :data:`JUDGE_SECONDS_OVERRIDE`
(D3.4, D3.5: ``5400 < N <= 7200``); every other combination is a usage error (exit 2, nothing written). The
attempt's own snapshot has the fixed limit, so this evaluation runs from the snapshot of ``--commit`` (made or
reused exactly as for a new attempt and preflighted; refused unless the task's file of
:data:`JUDGE_SECONDS_SOURCE` in it mentions ``WB_C1_JUDGE_SECONDS``), with ``WB_C1_JUDGE_SECONDS=N`` in that
one evaluation child's environment; the
effort check still uses the attempt's snapshot and the record's ``commit`` stays the development commit.
Recorded in ``EVAL_AFTER_SESSION_ERROR.json`` (``judge_seconds``, ``evaluation_commit``,
``evaluation_snapshot``, ``attempt_snapshot_commit``), in ``attempt.json`` (``eval_overrides``), in the
evaluation's ``run.json`` (``judge_seconds_override``) and in one carried note sentence after the session
sentence: ``judge stage limit relaxed from D s to N s for this cell only (<judge reason>); judge took T s``
(D: the default of the table, now 5400; a record made under the old limit says 1800)
(``judge did not finish`` when the evaluation's ``stage_seconds`` has no judge time). Without
``--judge-seconds`` nothing changes; ``--commit`` with ``--eval-only`` alone is accepted and ignored, as before.

``--eval-only --rejudge-scored --reason TEXT --commit C [--judge-patch NAME]`` (off by default; only for a task
of :data:`REJUDGE_TASKS`, D1.4, whose frozen judge stage has an evaluation-side defect; never together with
``--eval-accepted-after-session-error``): run ONLY the judge stage again on the build output that the scored
record's original evaluation kept (``<eval dir>/build/outputs/build/results``). Refused (exit 2, one stderr line
naming the condition, nothing written) unless: (1) the record is ``scored``, of the cell's last attempt, with an
``eval_dir`` that is an ``eval``/``eval-N`` directory inside that attempt; (2) no ``*.pid`` of the attempt is
alive, no evaluation directory is unfinished, and the ``run.json`` of the original evaluation (and of the
record's evaluation, if that is a later re-judging) is ``evaluated`` with ``ok`` and ``cleanup_all_gone`` true and
the record's score is that ``run.json``'s score, or exactly its leaf re-scaling (:func:`rescaled_record_score`:
``c1_rescale.json`` of that evaluation, or the ``c1_scales --rescale-records`` note clause recomputed from the kept
``report.json``); (3) the build results directory (no symlink on the way) holds a
regular ``capture.json`` and the sha256 of the accepted ``bodies.json`` is recorded: every source found among the
judge stage's own ``--accepted-body-sha256`` (``judge/stages.json``), ``inputs.json`` ``submission_sha256`` and
the final submission's ``dev/submissions/<NN>-<mode>.files.json`` must agree (at least one is needed); (4)
``--reason`` is not empty, ``--commit`` resolves and its snapshot (made or reused as for a new attempt and
preflighted) has ``WB_C1_REJUDGE_BUILD`` (with a patch also ``WB_C1_D14_PERSON_PATCH``) in
``tasks/d1.py`` (and the patch list, see Judge patch below); (5) after an earlier re-judging (``REJUDGE.json`` exists) the build output is always that of
the ORIGINAL evaluation named in the marker, and the record's ``eval_dir`` must be that evaluation or a
re-judging listed in ``attempt.json`` ``eval_overrides``. Then: ``<attempt>/record_before_rejudge.json`` (the
record before the first re-judging, byte copy, never overwritten), ``<attempt>/REJUDGE.json`` (atomic; an
earlier marker is kept under ``earlier``), an ``eval_overrides`` entry ``{eval, rejudge: true, judge_patch,
evaluation_commit, utc}``, and ``caesrbench.agentpod.evaluate --submission <build results>`` from the snapshot of
C into a new ``eval-N`` with ``WB_C1_REJUDGE_BUILD``, ``WB_C1_REJUDGE_BODY_SHA256`` (and
``WB_C1_D14_PERSON_PATCH=NAME``) set for that child only. The record is not set to ``submitted_eval_pending``
meanwhile. The result counts only when the evaluation is ``evaluated`` with a score (or
``invalid_submission``), ``ok``, ``cleanup_all_gone``, and its ``run.json`` reports ``rejudge`` (and
``judge_patch`` = NAME when a patch was requested, none otherwise): the record then gets the new status, score
(``rule_score``) and ``eval_dir``, every other field kept; its note is the previous note without an earlier
re-judge sentence, plus one sentence ``re-judged from the kept build output (judge patch NAME | no patch;
previous score S; evaluation commit C8); <reason>`` (S: the score of ``record_before_rejudge.json``), also kept
in ``attempt.json`` ``note_carry``. Anything else: the record file is restored byte for byte, the evaluation
directory is kept, ``REJUDGE.json`` gets ``last_failure``, exit 0 (``EXIT_INFRA``); the command may be repeated.
The effort check is not repeated; ``effort_check.json`` and the cleanup plan are not touched. Without
``--judge-patch`` the task's default judge patch applies;
``--judge-patch none`` re-judges with the frozen scorer (a control). An earlier re-judging whose controller was
killed leaves an unfinished ``eval-N`` that started Pods (condition 2 would refuse it): when that directory is a
re-judging of ``attempt.json`` ``eval_overrides``, the cell lock is free (the earlier controller and every child
that inherited the lock are gone) and no ``*.pid`` of the attempt is alive, its recorded and labelled Pods/volumes
are deleted by name and UID and confirmed gone exactly as ``--recover-stale`` does for a stale evaluation
(evidence ``recover_stale_eval-<eval-N>.json``), the directory is kept and marked ``ABANDONED.json``, and the
re-judging proceeds in a new ``eval-N`` (``REJUDGE.json`` ``recovered_interrupted``). Deletion not confirmed:
exit 4, record and directory left as they are. The record file is only ever replaced atomically (old record
saved first, then the evaluation, then the new record), so an interrupted re-judging leaves the old record.

Judge patch (D1.4: only the people are scored; the
default is ``d14-person-geometry-v2``, which also decides a half-turn registration tie by the higher total;
``d14-person-geometry-v1`` stays selectable with ``--rejudge-scored``): every evaluation this command starts
for a task of :data:`JUDGE_PATCH_DEFAULT` (after a development session, ``--eval-only``, the session-error and
OOM paths, fake-agent dry runs, ``--rejudge-scored``) sets ``WB_C1_D14_PERSON_PATCH=<default>`` in the evaluation
child, unless ``--judge-patch none`` (the variable is then removed from the child's environment). Before anything
starts, the evaluation snapshot must hold the patch list (:data:`JUDGE_PATCH_LISTS`) with the patch's name and
the same sha256 as the driver's own copy, and its ``tasks/d1.py`` must read the variable; otherwise the command
is refused (exit 2; a new attempt writes no record). After the evaluation its ``run.json`` must report
``judge_patch`` with that name and sha256 (absent when disabled; absent is also accepted for an
``invalid_submission`` decided before the judge stage was built); otherwise the evaluation is ``infra_error``.
The record's note gets one sentence ``judge patch <name>: <why>`` or ``judge patch none: the frozen <task>
scorer was used without <name> (--judge-patch none)``. ``--judge-patch`` is refused for other tasks, with
``--dev-only``/``--recover-stale``, and with any name but ``none`` and the default outside ``--rejudge-scored``.
Other tasks are unchanged.

Agent container OOM-killed (automatic, no switch): when the
development session ended with ``exit_reason == 'agent_pod_terminated'`` and the recorded end state of
the agent Pod shows its container ``terminated`` with reason ``OOMKilled`` (direct evidence only; see
:func:`agent_oom_killed`, which also needs no ``run.json`` error/failure, confirmed cleanup and a key scan
with 0 hits), the development result is used as if the session had ended normally: the last accepted
submission is evaluated as usual (``scored`` or the evaluation's own ``invalid_submission``;
``submitted_eval_pending`` under ``--dev-only``) and the note carries one sentence ``session ended early:
agent container was OOM-killed; budget used N%; evaluated submission #n, the last accepted``; with no
accepted submission the record is ``invalid_submission`` with the note ``session ended early: agent
container was OOM-killed; budget used N%; no valid submission: ...``. Every other agent Pod termination
(Pod deleted or gone, evicted, node failure, container ended for another reason or not reported) stays
``infra_error``.

Exit codes:
  0  the step ran to its end and wrote the record in the state it is meant to leave (``scored``,
     ``invalid_submission``, ``error``, ``infra_error``; ``submitted_eval_pending`` after ``--dev-only``);
     ``--plan-only`` for a cell without a blocking record
  3  not run because the cell already has a record (``scored``, ``invalid_submission``, ``in_progress``,
     ``submitted_eval_pending``); ``--plan-only`` still prints its line. Cells at ``error`` or
     ``infra_error`` may be run again (a new attempt).
  2  any other refusal: bad arguments, non-C1 task, unknown slug, fake/dry-run identity rules,
     ``--overlay-workspace`` for an official run, snapshot preflight failed (e.g. no routes.MODELS),
     ``--eval-only`` with nothing to evaluate or an unconfirmed effort check, ``--dev-only`` with ``--eval-only``,
     ``--eval-accepted-after-session-error`` without ``--eval-only``/``--reason`` or with a failed condition,
     ``--rejudge-scored`` with a misused option or a failed condition, ``--judge-patch`` misused or an
     evaluation snapshot without the judge patch
  4  --recover-stale left objects whose deletion is unconfirmed (record stays in_progress; see recover_stale.json);
     ``--rejudge-scored`` could not establish that an interrupted re-judging's objects are deleted
  1  crash (Python traceback)
A per-cell flock (.cache/harbor/agentpod/official-locks/<budget>/<task>/<slug>.lock) is held from start to
exit by the command and inherited by its entry-point children; a locked cell is not run (3 if its record
blocks, else 2). ``--recover-stale`` acts only when the lock is free, on an ``in_progress`` record or on a
stale evaluation (record ``submitted_eval_pending``/evaluation ``infra_error``, last attempt has an
evaluation directory that started Pods but has no ``evaluation_result.json`` and no top-level ``run.json``
with ``end_utc``); ``--eval-only`` refuses (2) while such a directory exists.
The last stdout line is the record as JSON (``--plan-only``: one ``WB_PLAN=`` line).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import fcntl
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path
from caesrbench import site_config

_DEFAULT_WS = site_config.WORKSPACE
WORKSPACE = _DEFAULT_WS if _DEFAULT_WS.is_dir() else Path(__file__).resolve().parents[4]
SCHEMA = 'caesrbench-agentpod/score-record/1'
FIELDS = ('schema', 'task', 'model', 'model_slug', 'model_id', 'cli', 'cli_version', 'effort', 'budget_seconds',
          'status', 'score', 'budget_used_fraction', 'ended_by', 'attempt', 'commit', 'node', 'run_dir',
          'eval_dir', 'started_utc', 'updated_utc', 'note', 'rule_score')
STATUSES = ('scored', 'in_progress', 'submitted_eval_pending', 'invalid_submission', 'error', 'infra_error')
C1_TASKS = tuple(f'D{d}.{i}' for d in (1, 2, 3) for i in range(1, 6))
SNAPSHOT_PATHS = ('src', 'doc/harbor_migration/agentpod')
NOTE_MAX = 300
_SLUG = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}')
# 0: the step ran to its end and left the record in the state the step is meant to leave (any status);
# 3: not run because this cell already has a record that blocks it (EXISTING_BLOCKS; common to all four
# commands); 2: any other refusal (bad arguments, non-C1 task, unknown slug, snapshot preflight, nothing
# to evaluate); 1: crash (Python traceback; the record may be left at in_progress/submitted_eval_pending).
EXIT_OK, EXIT_USAGE, EXIT_EXISTS = 0, 2, 3
EXISTING_BLOCKS = ('scored', 'invalid_submission', 'in_progress', 'submitted_eval_pending')
EXISTING_BLOCKS_EVAL = ('scored', 'invalid_submission', 'in_progress')     # --eval-only needs the pending one
EXIT_SCORED = EXIT_INFRA = EXIT_ERROR = EXIT_OK
STR_FIELDS = ('task', 'model', 'model_slug', 'model_id', 'cli', 'cli_version', 'effort', 'ended_by', 'commit',
              'node', 'run_dir', 'eval_dir', 'started_utc', 'updated_utc', 'note')
CHECKER = (_DEFAULT_WS if _DEFAULT_WS.is_dir() else Path(__file__).resolve().parents[4]) / 'scripts/agentpod_scores.py'
NODE_ENV = 'CAESRBENCH_AGENTPOD_NODE'
DRYRUN_SLUG, DRYRUN_MODEL = 'dryrun-fake', 'Fake agent (dry run)'     # results/records/README.md
# A further pass of the grid (e.g. the second run of the grid: records under
# results/records-run2, evidence under .cache/harbor/agentpod/official-run2). Group 1 is the pass name.
FURTHER_PASS_RECORDS_RE = re.compile(r'records-(run[A-Za-z0-9._-]*)')
FURTHER_PASS_EVIDENCE_RE = re.compile(r'official-(run[A-Za-z0-9._-]*)')
DEFAULT_EFFORT = 'high'
# Tasks whose judge stage limit --judge-seconds may relax (module text): (default, max).
# The defaults are the tasks' JUDGE_SECONDS (5400; unit-tested).
JUDGE_SECONDS_OVERRIDE = {'D3.4': (5400, 7200), 'D3.5': (5400, 7200)}
JUDGE_SECONDS_ENV = 'WB_C1_JUDGE_SECONDS'          # read only by the files below
JUDGE_SECONDS_SOURCE = {'D3.4': 'src/caesrbench/agentpod/tasks/d3_separate.py',
                        'D3.5': 'src/caesrbench/agentpod/tasks/d3.py'}
JUDGE_SENTENCE_HEAD = 'judge stage limit relaxed from '
# --rejudge-scored (module text): tasks whose judge stage can run again on the kept build output.
REJUDGE_TASKS = ('D1.4',)
REJUDGE_SOURCE = 'src/caesrbench/agentpod/tasks/d1.py'      # reads the three variables below
REJUDGE_BUILD_ENV = 'WB_C1_REJUDGE_BUILD'
REJUDGE_BODY_ENV = 'WB_C1_REJUDGE_BODY_SHA256'
JUDGE_PATCH_ENV = 'WB_C1_D14_PERSON_PATCH'
REJUDGE_MARKER = 'REJUDGE.json'
REJUDGE_SAVED = 'record_before_rejudge.json'
REJUDGE_BUILD_RESULTS = 'build/outputs/build/results'          # D1Evaluation.build_output(run_dir)
REJUDGE_SENTENCE_HEAD = 're-judged from the kept build output ('
# Judge patches applied by default to every evaluation this driver starts for the task (in D1.4 only
# the people are scored, and a half-turn registration tie is decided by the higher
# total, patch v2); ``--judge-patch none`` disables it for one command. v1 stays usable with --rejudge-scored.
JUDGE_PATCH_DEFAULT = {'D1.4': 'd14-person-geometry-v2'}
# Patch list of each known patch (path in the repository and in every source snapshot) and the reason
# the record's note gives for it.
JUDGE_PATCH_LISTS = {'d14-person-geometry-v1': 'src/caesrbench/agentpod/tasks/c1_d14_person_patch.json',
                     'd14-person-geometry-v2': 'src/caesrbench/agentpod/tasks/c1_d14_person_patch_v2.json'}
JUDGE_PATCH_WHY = {'d14-person-geometry-v1': 'only person-bound geometry is scored',
                   # no '; ' inside: the note is split into sentences at '; ' (_strip_patch_sentences)
                   'd14-person-geometry-v2': ('only person-bound geometry is scored, and a half-turn registration tie '
                                              'is decided by the higher total')}
JUDGE_PATCH_NONE = 'none'
_CODE_ROOT = Path(__file__).resolve().parents[4]          # the driver's own repository tree


def _slug_cli(slug: str) -> str:
    """CLI that carries a model slug."""
    for prefix, cli in (('gpt-', 'codex'), ('claude-', 'claude'), ('gemini-', 'gemini')):
        if slug.startswith(prefix):
            return cli
    return 'opencode'


def load_checker():
    """``scripts/agentpod_scores.py`` as a module (None if it is not there)."""
    import importlib.util
    if not CHECKER.is_file():
        return None
    spec = importlib.util.spec_from_file_location('_agentpod_scores_checker', CHECKER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class UsageError(Exception):
    pass


def _utc() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def _log(msg: str) -> None:
    print(f'[c1_official {_utc()}] {msg}', file=sys.stderr, flush=True)


def _rel(path) -> str | None:
    if path is None:
        return None
    p = Path(path).resolve()
    try:
        return str(p.relative_to(WORKSPACE.resolve()))
    except ValueError:
        return str(p)


def _read_json(path: Path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def _write_atomic(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    with os.fdopen(fd, 'w') as fh:
        json.dump(data, fh, indent=2, sort_keys=False, default=str)
        fh.write('\n')
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


# ---------------------------------------------------------------- source snapshot

def resolve_commit(commit: str) -> str:
    """Full commit id of ``commit`` in the workspace repository (raises ValueError)."""
    r = subprocess.run(['git', '-C', str(WORKSPACE), 'rev-parse', '--verify', '--quiet', f'{commit}^{{commit}}'],
                       capture_output=True, text=True)
    full = r.stdout.strip()
    if r.returncode != 0 or not re.fullmatch(r'[0-9a-f]{40}', full):
        raise ValueError(f'commit {commit!r} not found in {WORKSPACE} (git rev-parse rc={r.returncode})')
    return full


def _archive(commit: str, dest: Path) -> None:
    """``git archive <commit> <paths> | tar -x -C dest``."""
    git = subprocess.Popen(['git', '-C', str(WORKSPACE), 'archive', commit, *SNAPSHOT_PATHS],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    tar = subprocess.run(['tar', '-x', '-C', str(dest)], stdin=git.stdout, capture_output=True)
    git.stdout.close()
    gerr = git.stderr.read().decode(errors='replace')
    git.wait()
    if git.returncode != 0 or tar.returncode != 0:
        raise RuntimeError(f'git archive rc={git.returncode} {gerr.strip()[:200]}; tar rc={tar.returncode} '
                           f'{tar.stderr.decode(errors="replace").strip()[:200]}')


def ensure_snapshot(evidence_root: Path, commit: str) -> tuple[Path, bool]:
    """``<evidence_root>/src/<commit>`` (created once under a lock). Returns (path, reused)."""
    base = Path(evidence_root) / 'src'
    base.mkdir(parents=True, exist_ok=True)
    snap = base / commit
    marker = snap / 'src/caesrbench/agentpod/run.py'
    with open(base / '.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if marker.is_file():
            return snap, True
        if snap.exists():
            raise RuntimeError(f'{snap} exists but has no src/caesrbench/agentpod/run.py; left as it is')
        partial = base / f'.{commit}.partial-{os.getpid()}-{secrets.token_hex(3)}'
        partial.mkdir()
        _archive(commit, partial)          # a failed partial directory is left in place (no deletion)
        if not (partial / 'src/caesrbench/agentpod/run.py').is_file():
            raise RuntimeError(f'snapshot {partial} lacks src/caesrbench/agentpod/run.py')
        os.rename(partial, snap)
        return snap, False


def hashlib_sha256(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


def workspace_overlay(commit: str) -> list[dict]:
    """Files under ``src/`` of the workspace that differ from ``commit`` (modified or untracked, not
    ignored), with their current sha256. A file deleted in the workspace is refused."""
    import hashlib
    diff = subprocess.run(['git', '-C', str(WORKSPACE), 'diff', '--name-status', '-z', '--no-renames', commit,
                           '--', 'src'], capture_output=True, check=True).stdout.decode().split('\0')
    names = []
    for status, name in zip(diff[0::2], diff[1::2]):
        if status.startswith('D'):
            raise RuntimeError(f'{name} is deleted in the workspace; an overlay cannot express that')
        names.append(name)
    names += subprocess.run(['git', '-C', str(WORKSPACE), 'ls-files', '--others', '--exclude-standard', '-z',
                             '--', 'src'], capture_output=True, check=True).stdout.decode().split('\0')
    out = []
    for name in sorted({n for n in names if n}):
        p = WORKSPACE / name
        if p.is_symlink() or not p.is_file():
            raise RuntimeError(f'overlay file {name} is not a regular file')
        data = p.read_bytes()
        out.append({'path': name, 'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)})
    return out


def ensure_overlay_snapshot(evidence_root: Path, commit: str) -> tuple[Path, bool, list]:
    """``<evidence_root>/src/<commit>+ws-<hash>``: the clean archive plus the workspace overlay (dry runs).
    The bytes copied are the ones hashed; the hash of the overlay list names the directory."""
    import hashlib
    overlay = workspace_overlay(commit)
    tag = hashlib.sha256(json.dumps(overlay, sort_keys=True).encode()).hexdigest()[:12]
    base = Path(evidence_root) / 'src'
    base.mkdir(parents=True, exist_ok=True)
    snap = base / f'{commit}+ws-{tag}'
    with open(base / '.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (snap / 'src/caesrbench/agentpod/run.py').is_file():
            return snap, True, overlay
        if snap.exists():
            raise RuntimeError(f'{snap} exists but has no src/caesrbench/agentpod/run.py; left as it is')
        partial = base / f'.{snap.name}.partial-{os.getpid()}-{secrets.token_hex(3)}'
        partial.mkdir()
        _archive(commit, partial)
        for item in overlay:
            data = (WORKSPACE / item['path']).read_bytes()
            if hashlib.sha256(data).hexdigest() != item['sha256']:
                raise RuntimeError(f'{item["path"]} changed while the overlay was made; run again')
            dest = partial / item['path']
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        os.rename(partial, snap)
        return snap, False, overlay


_PREFLIGHT = (
    'import json, sys\n'
    'try:\n'
    '    import caesrbench.agentpod.run, caesrbench.agentpod.evaluate, caesrbench.agentpod.conformance\n'
    '    from caesrbench.agentpod.conformance import observed_model_effort\n'
    '    from caesrbench.agentpod.routes import MODELS\n'
    '    from caesrbench.agentpod.tasks.registry import get_task\n'
    '    spec = get_task(sys.argv[1])\n'
    '    assert spec.evaluation is not None, "task has no evaluation"\n'
    '    print(json.dumps({"ok": True, "evaluation": type(spec.evaluation).__name__, "models": len(MODELS)}))\n'
    'except Exception as e:\n'
    '    print(json.dumps({"ok": False, "error": "%s: %s" % (type(e).__name__, str(e)[:300])}))\n')


def preflight_snapshot(snapshot: Path, task: str) -> dict:
    """The snapshot holds everything the run needs: the entry points, the effort reader, the model
    table and the task with its evaluation import from it (a subprocess with the snapshot's code)."""
    env = dict(os.environ, PYTHONPATH=str(Path(snapshot) / 'src'), PYTHONDONTWRITEBYTECODE='1')
    r = subprocess.run([sys.executable, '-c', _PREFLIGHT, task], cwd=str(snapshot), env=env,
                       capture_output=True, text=True, timeout=600)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {'ok': False, 'error': f'preflight rc={r.returncode}: {r.stderr[-300:]}'}


# ---------------------------------------------------------------- subprocesses

def _launch(argv: list[str], *, cwd: Path, env: dict, out_path: Path, pid_path: Path | None = None) -> int:
    """Run one entry point; stdout and stderr go to ``out_path``; the child's PID goes to ``pid_path``.
    The child inherits the cell lock (``pass_fds``), so the lock is held while any process of the
    attempt lives. Replaced by fakes in the tests."""
    fds = tuple(fd for fd in (_CELL_LOCK[0],) if fd is not None)
    with open(out_path, 'ab') as out:
        p = subprocess.Popen(argv, cwd=str(cwd), env=env, stdout=out, stderr=subprocess.STDOUT, pass_fds=fds)
        if pid_path is not None:
            Path(pid_path).write_text(f'{p.pid}\n')
        return p.wait()


# ---------------------------------------------------------------- cell lock and stale recovery

_CELL_LOCK: list = [None]      # fd of the held cell lock (kept open until the process ends)
EXIT_RECOVER_INCOMPLETE = 4


def lock_path(budget: int, task: str, slug: str) -> Path:
    return WORKSPACE / '.cache/harbor/agentpod/official-locks' / str(budget) / task / f'{slug}.lock'


def _try_lock(path: Path) -> int | None:
    """Exclusive non-blocking flock on ``path`` (created, never deleted): the fd, or None if held."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def lock_held_elsewhere(path: Path) -> bool:
    """Non-blocking probe: True if another process holds the lock (releases it at once otherwise)."""
    fd = _try_lock(path)
    if fd is None:
        return True
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)
    return False


def _release_lock() -> None:
    fd = _CELL_LOCK[0]
    if fd is not None:
        _CELL_LOCK[0] = None
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _kube():
    from caesrbench.agentpod.backend import get_backend
    return get_backend()


_KIND = {'Pod': 'pod', 'PersistentVolumeClaim': 'pvc', 'pod': 'pod', 'pvc': 'pvc'}


def _recorded_objects(root: Path, rel_to: Path | None = None) -> list[dict]:
    """Every (kind, name, uid) recorded below ``root``: ``uids.json`` files (development: agent_pod/
    proxy_pod with the names from agent_pod.json/proxy_pod.json, agent_pvcs; evaluation stages: pods, pvcs)."""
    rel_to = rel_to or root
    out = []
    for f in sorted(root.glob('**/uids.json')):
        data = _read_json(f) or {}
        where = str(f.relative_to(rel_to))
        for key, pod_file in (('agent_pod', 'agent_pod.json'), ('proxy_pod', 'proxy_pod.json')):
            if data.get(key):
                name = (((_read_json(f.parent / pod_file) or {}).get('metadata')) or {}).get('name')
                out.append({'kind': 'pod', 'name': name, 'uid': data[key], 'source': f'recorded {where}:{key}'})
        for key, kind in (('agent_pvcs', 'pvc'), ('pods', 'pod'), ('pvcs', 'pvc')):
            for name, uid in sorted((data.get(key) or {}).items()):
                if uid:
                    out.append({'kind': kind, 'name': name, 'uid': uid, 'source': f'recorded {where}:{key}'})
    return out


def _labelled_objects(kube, order_ids: list[str]) -> list[dict]:
    """Pods/PVCs carrying ``LABEL_KEY=<order id>`` AND named ``NAME_PREFIX + <order id> + '-'...``
    (never the label alone); the others are returned separately with ``skipped`` set."""
    from caesrbench.agentpod.podspec import LABEL_KEY, NAME_PREFIX
    out = []
    for oid in order_ids:
        r = kube.run(['get', 'pods,pvc', '-l', f'{LABEL_KEY}={oid}', '-o', 'json'])
        if r.returncode != 0:
            raise RuntimeError(f'listing label {LABEL_KEY}={oid} failed: {r.stderr.decode(errors="replace")[:300]}')
        for item in json.loads(r.stdout or b'{}').get('items') or []:
            meta = item.get('metadata') or {}
            name = meta.get('name') or ''
            out.append({'kind': _KIND.get(item.get('kind'), str(item.get('kind')).lower()), 'name': name,
                        'uid': meta.get('uid'), 'namespace': meta.get('namespace'),
                        'source': f'label {LABEL_KEY}={oid} + name prefix {NAME_PREFIX}{oid}-',
                        'skipped': not name.startswith(f'{NAME_PREFIX}{oid}-')})
    return out


SWEEP_LABEL_KEY = 'caesrbench-agentpod-run'      # the run label the common code puts on every Pod


def _intents_files(root: Path) -> list[Path]:
    return sorted([*root.glob('**/intents.jsonl'), *root.glob('**/sim_intents.jsonl')])


def _sweep_file(kube, path: Path) -> dict:
    """The common leftover sweep (workspace code) for one intents file."""
    import asyncio
    from caesrbench.agentpod import sweep as sweep_mod
    return asyncio.run(sweep_mod.sweep_file(kube, path, label_key=SWEEP_LABEL_KEY))


def _clean_objects(recorded: list[dict], order_ids: list[str], intents: list[Path] = (),
                   rel_to: Path | None = None) -> dict:
    """Delete by name and UID (then verify they are gone) every recorded object and every label+prefix object
    of ``order_ids``; then run the common sweep for every intents file. Returns the evidence (``all_gone``
    only if every object is confirmed, every sweep is ``clean`` and a final label+prefix listing is empty)."""
    kube = _kube()
    report = {'order_ids': order_ids, 'started_utc': _utc(), 'objects': [], 'skipped_foreign': [], 'errors': []}
    objs: dict = {}
    for o in recorded:
        objs.setdefault((o['kind'], o['uid']), {**o, 'sources': []})['sources'].append(o['source'])
    try:
        labelled = _labelled_objects(kube, order_ids)
    except Exception as exc:  # noqa: BLE001
        labelled = []
        report['errors'].append(f'label listing: {exc}')
    for o in labelled:
        if o['skipped']:
            report['skipped_foreign'].append({k: o[k] for k in ('kind', 'name', 'uid', 'source')})
            continue
        e = objs.setdefault((o['kind'], o['uid']), {**o, 'sources': []})
        e['sources'].append(o['source'])
        e['name'] = e.get('name') or o['name']
        if o.get('namespace') and not getattr(kube, 'namespace', None):
            kube.namespace = o['namespace']
    if not getattr(kube, 'namespace', None):
        r = kube.run(['config', 'view', '--minify', '-o', 'jsonpath={..namespace}'])
        kube.namespace = (r.stdout or b'').decode().strip() or None
    for (kind, uid), o in sorted(objs.items(), key=lambda kv: (kv[0][0] != 'pod', kv[1].get('name') or '')):
        for k in ('source', 'namespace', 'skipped'):
            o.pop(k, None)
        if not o.get('name'):
            o.update(deleted=None, confirmed_gone=False, error='name unknown')
            continue
        try:
            o['deleted'] = bool(kube.delete(o['name'], uid, kind))
            o['confirmed_gone'] = bool(kube.confirm_gone(o['name'], uid, kind, timeout=300))
        except Exception as exc:  # noqa: BLE001
            o.update(confirmed_gone=False, error=f'{type(exc).__name__}: {str(exc)[:300]}')
    report['objects'] = list(objs.values())
    report['intents_files'] = len(intents)
    report['sweeps'] = {}
    for f in intents:
        key = str(f.relative_to(rel_to)) if rel_to else str(f)
        try:
            report['sweeps'][key] = _sweep_file(kube, f)
        except Exception as exc:  # noqa: BLE001 - a sweep that could not run is never clean
            report['sweeps'][key] = {'clean': False, 'error': f'{type(exc).__name__}: {str(exc)[:300]}'}
    try:
        remaining = [o for o in _labelled_objects(kube, order_ids) if not o['skipped']]
    except Exception as exc:  # noqa: BLE001
        remaining = None
        report['errors'].append(f'final label listing: {exc}')
    report['remaining_by_label'] = remaining
    report['all_gone'] = (remaining == [] and not report['errors']
                          and all(o.get('confirmed_gone') for o in report['objects'])
                          and all(r.get('clean') is True for r in report['sweeps'].values()))
    report['ended_utc'] = _utc()
    return report


# An evaluation directory is FINISHED when ``evaluation_result.json`` exists (written by the common
# ``evaluate.evaluate_task`` after the class's ``evaluate`` returned, i.e. after its cleanup) or when
# its top-level ``run.json`` carries ``end_utc``: every C1 evaluation class (D1Evaluation,
# D1NativeEvaluation, D2Evaluation, D3NativeEvaluation, D34Evaluation, D3ComponentEvaluation) writes
# that top-level ``run.json`` exactly once, as its last act after cleanup, with ``end_utc`` set; the
# stage runner writes no top-level ``run.json`` (only uids/spec/load/stages files). It STARTED Pods
# when any ``uids.json``, ``*.spec.json`` or ``*.load.json`` exists below it.
ABANDONED = 'ABANDONED.json'


def eval_dirs(attempt: Path) -> list[Path]:
    found = [p for p in attempt.iterdir() if p.is_dir() and re.fullmatch(r'eval(-\d+)?', p.name)] \
        if attempt.is_dir() else []
    return sorted(found, key=lambda p: int(p.name.split('-')[1]) if '-' in p.name else 1)


def eval_finished(d: Path) -> bool:
    if (d / 'evaluation_result.json').is_file():
        return True
    return bool((_read_json(d / 'run.json') or {}).get('end_utc'))


def stale_eval_dir(attempt: Path) -> Path | None:
    """The first evaluation directory of ``attempt`` that started Pods, is not finished and not abandoned."""
    for d in eval_dirs(attempt):
        if (d / ABANDONED).exists() or eval_finished(d):
            continue
        if any(d.glob('**/uids.json')) or any(d.glob('**/*.spec.json')) or any(d.glob('**/*.load.json')):
            return d
    return None


def _eval_state(rec: dict | None) -> bool:
    """Record states in which a stale evaluation can exist."""
    rec = rec or {}
    return rec.get('status') == 'submitted_eval_pending' or (rec.get('status') == 'infra_error'
                                                             and bool(rec.get('eval_dir')))


def clean_stale_eval(attempt: Path, att: dict, stale: Path) -> tuple[dict, Path]:
    """Delete by name and UID (each checked gone) every Pod/PVC the stale evaluation directory ``stale`` recorded
    or that carries its order-id label and name prefix, and sweep its intents files (the caller holds the cell
    lock, so no controller of the cell is alive). Returns the evidence and its file
    ``<attempt>/recover_stale_eval-<name>.json``; ``all_gone`` is false without a recorded order id."""
    oid = (att.get('order_ids') or {}).get(stale.name)
    order_ids = [oid] if oid else []
    report = {'attempt': _rel(attempt), 'eval_dir': stale.name,
              **_clean_objects(_recorded_objects(stale, rel_to=attempt), order_ids, _intents_files(stale), attempt)}
    if not oid:
        report['errors'].append(f'no order id recorded for {stale.name} in attempt.json; label lookup skipped')
        report['all_gone'] = False
    evidence = attempt / f'recover_stale_eval-{stale.name}.json'
    _write_atomic(evidence, report)
    return report, evidence


def recover_stale(args, rpath: Path, cell: Path) -> tuple[dict | None, int]:
    """``--recover-stale`` (never with the cell lock held by another process):
    - ``in_progress`` record: delete by name and UID every Pod/PVC the attempt recorded or that carries one
      of its order-id labels and its name prefix; all confirmed gone -> record ``infra_error``.
    - ``submitted_eval_pending`` (or evaluation ``infra_error``) with a stale evaluation directory: the
      same for that evaluation only; all gone -> status unchanged, note sentence appended, ABANDONED.json.
    Anything else is refused (exit 2); unconfirmed deletion -> exit 4, record unchanged."""
    rec = _read_json(rpath) if rpath.is_file() else None
    status = (rec or {}).get('status')
    attempt = cell / f'attempt-{(rec or {}).get("attempt")}'
    stale = stale_eval_dir(attempt) if _eval_state(rec) else None
    if status != 'in_progress' and stale is None:
        print(f'refused: --recover-stale acts only on an in_progress record or on a submitted_eval_pending/'
              f'evaluation infra_error record with an unfinished evaluation directory; {rpath} is {status!r}'
              + (' with no unfinished evaluation' if _eval_state(rec) else ''), file=sys.stderr)
        return None, EXIT_USAGE
    fd = _try_lock(lock_path(args.budget, args.task, args.model_slug))
    if fd is None:
        print('refused: cell is locked by a live process (the owner is alive); nothing done', file=sys.stderr)
        return None, EXIT_USAGE
    _CELL_LOCK[0] = fd
    _NOTE_PREFIX[0] = _NOTE_SEED[0] = _NOTE_EFFORT[0] = ''
    att = _read_json(attempt / 'attempt.json') or {}
    if status == 'in_progress':
        order_ids = sorted({*(att.get('order_ids') or {}).values(),
                            *([(attempt / 'order_id').read_text().strip()] if (attempt / 'order_id').is_file()
                              else [])} - {''})
        report = {'attempt': _rel(attempt), **_clean_objects(_recorded_objects(attempt), order_ids, _intents_files(attempt), attempt)}
        _write_atomic(attempt / 'recover_stale.json', report)
        if not report['all_gone']:
            print(f'recovery incomplete: see {attempt / "recover_stale.json"}; record left in_progress',
                  file=sys.stderr)
            return None, EXIT_RECOVER_INCOMPLETE
        rec.update(status='infra_error', score=None, note='stale in_progress: owner process gone; pods cleaned by UID')
        rec.pop('rule_score', None)
        return write_record(rpath, rec), EXIT_OK
    report, evidence = clean_stale_eval(attempt, att, stale)
    if not report['all_gone']:
        print(f'recovery incomplete: see {evidence}; record and {stale.name} left as they are', file=sys.stderr)
        return None, EXIT_RECOVER_INCOMPLETE
    _write_atomic(stale / ABANDONED, {'abandoned_utc': _utc(), 'evidence': evidence.name,
                                      'reason': 'evaluation controller died; its Pods and volumes were deleted '
                                                'by UID with --recover-stale; a later --eval-only uses a new directory'})
    sentence = f'stale evaluation cleaned by UID: {stale.name}'
    att['note_carry'] = [*(att.get('note_carry') or []), sentence]     # kept by the later --eval-only record
    _write_atomic(attempt / 'attempt.json', att)
    rec['note'] = (rec.get('note') + '; ' + sentence) if rec.get('note') else sentence
    return write_record(rpath, rec), EXIT_OK


def _entry_env(snapshot: Path) -> dict:
    env = dict(os.environ)
    env['PYTHONPATH'] = str(Path(snapshot) / 'src')
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    return env


def _order_id(task: str) -> str:
    return f'c1o-{task.replace(".", "").lower()}-{secrets.token_hex(3)}'


def _tail(path: Path, n: int = 2000) -> str:
    try:
        return Path(path).read_bytes()[-n:].decode(errors='replace')
    except OSError:
        return ''


def _clip(text, limit: int) -> str:
    """One line, at most ``limit`` characters; a longer text is cut at a word boundary and ends with ' ...'
    (never in the middle of a word)."""
    t = ' '.join(str(text or '').split())
    if len(t) <= limit:
        return t
    cut = t[:max(limit - 4, 1)]
    if ' ' in cut:
        cut = cut[:cut.rindex(' ')]
    return cut.rstrip(' ,;:') + ' ...'


def _short(text) -> str:
    return _clip(text, NOTE_MAX)


# ---------------------------------------------------------------- records

def record_path(records_root: Path, budget: int, task: str, slug: str) -> Path:
    return Path(records_root) / str(budget) / task / f'{slug}.json'


def write_record(path: Path, rec: dict) -> dict:
    rec = {k: rec.get(k) for k in FIELDS}
    rec['schema'] = SCHEMA
    if rec.get('status') not in STATUSES:
        raise ValueError(f'bad record status {rec.get("status")!r}')
    if rec['status'] != 'invalid_submission':
        rec.pop('rule_score', None)            # the checker allows it only on invalid_submission
    rec['updated_utc'] = _utc()
    head = '; '.join(x for x in (_NOTE_PREFIX[0], _NOTE_SEED[0], _NOTE_EFFORT[0]) if x)
    if head and not str(rec.get('note') or '').startswith(head):
        rec['note'] = head + ('; ' + rec['note'] if rec.get('note') else '')
    for k in STR_FIELDS:                        # the checker wants strings; unknown is ''
        rec[k] = '' if rec.get(k) is None else str(rec[k])
    _write_atomic(path, rec)
    checker = _CHECKER_MOD[0] if _CHECKER_MOD else None
    if checker is not None:
        problems = checker.validate_record(rec, (path.parent.parent.name, path.parent.name, path.name),
                                           dry_run=rec.get('model_slug') == DRYRUN_SLUG)
        if problems:
            _log(f'record {path} has checker problems: {problems}')
    return rec


_CHECKER_MOD: list = []
_NOTE_PREFIX: list = ['']
_NOTE_SEED: list = ['']
_NOTE_EFFORT: list = ['']
SEED_MARKER = 'WB_CUDA_SEED'
SEED_WHY_MAX = 80


def _seed_from_text(text: str):
    """The last ``WB_CUDA_SEED=<json>`` line of a warmup log, parsed (None if there is none)."""
    found = None
    for line in (text or '').splitlines():
        if line.startswith(SEED_MARKER + '='):
            raw = line[len(SEED_MARKER) + 1:].strip()
            try:
                found = json.loads(raw)
            except ValueError:
                found = {'seeded': False, 'why': f'unparsable marker: {raw[:200]}'}
    return found


def cuda_seed_of(run_dir: Path):
    """Seed result of one warmup: ``warmup.json`` markers first, then ``warmup.log``."""
    markers = ((_read_json(Path(run_dir) / 'warmup.json') or {}).get('markers'))
    if isinstance(markers, dict) and SEED_MARKER in markers:
        v = markers[SEED_MARKER]
        return v if isinstance(v, dict) else {'seeded': False, 'why': f'unparsable marker: {str(v)[:200]}'}
    try:
        return _seed_from_text((Path(run_dir) / 'warmup.log').read_text(errors='replace'))
    except OSError:
        return None


def seed_fragment(seed) -> str:
    if not isinstance(seed, dict):
        return 'cuda_seed=absent'
    if seed.get('seeded') is True:
        return 'cuda_seed=seeded'
    why = ' '.join(str(seed.get('why') or 'no reason given').split())[:SEED_WHY_MAX]
    return f'cuda_seed=compiled({why})'


def write_cuda_seed(attempt: Path) -> str:
    """``<attempt>/cuda_seed.json`` (development plus every evaluation stage warmup log that has the
    marker); returns the note fragment of the development Pod."""
    dev = cuda_seed_of(attempt / 'dev')
    out = {'dev': dev, 'dev_fragment': seed_fragment(dev), 'eval_stages': {}}
    for ev in sorted(p for p in attempt.iterdir() if p.is_dir() and re.fullmatch(r'eval(-\d+)?', p.name)):
        for log in sorted(list(ev.glob('logs/*.warmup.log')) + list(ev.glob('*/logs/*.warmup.log'))):
            try:
                seed = _seed_from_text(log.read_text(errors='replace'))
            except OSError:
                continue
            if seed is not None:
                out['eval_stages'][str(log.relative_to(attempt))] = seed
    _write_atomic(attempt / 'cuda_seed.json', out)
    return out['dev_fragment']


def _agent_fields(args, run: dict | None, entry: dict | None) -> dict:
    """Record fields about the agent. A table entry (``routes.MODELS`` of the snapshot) gives the display
    name, model id and CLI; ``run.json`` gives the CLI version (the applied effort is checked in _after_dev)."""
    info = (run or {}).get('agent_info') or {}
    if _is_fake(args):
        return {'model': DRYRUN_MODEL, 'model_id': 'fake', 'cli': 'fake', 'cli_version': 'fake', 'effort': 'none'}
    if entry:
        model, model_id, cli = entry['display'], entry['model'], entry['route']
    else:
        names = getattr(_CHECKER_MOD[0], 'MODEL_NAMES', {}) if _CHECKER_MOD and _CHECKER_MOD[0] else {}
        agent = (run or {}).get('agent') or args.agent
        model = args.display_name or names.get(args.model_slug) or args.model_slug
        model_id = args.model_id or info.get('model') or args.model or args.model_slug
        cli = args.cli or info.get('cli') or (agent if agent in ('codex', 'claude', 'gemini', 'opencode') else None) \
            or _slug_cli(args.model_slug)
    # the requested effort; a real run whose run.json shows another applied effort becomes infra_error
    effort = args.effort or DEFAULT_EFFORT
    return {'model': model, 'model_id': model_id, 'cli': cli,
            'cli_version': args.cli_version or info.get('cli_version'), 'effort': effort}


_OBSERVED = (
    'import json, sys\n'
    'try:\n'
    '    from caesrbench.agentpod.conformance import observed_model_effort\n'
    'except ImportError as e:\n'
    '    print(json.dumps({"status": "unconfirmed", "reason": "snapshot has no conformance.observed_model_effort '
    '(%s)" % e, "efforts": [], "models": []})); sys.exit(0)\n'
    'print(json.dumps(observed_model_effort(sys.argv[1], expect_model=sys.argv[2] or None, '
    'expect_effort=sys.argv[3]), default=str))\n')


def confirm_effort_model(dev_dir: Path, entry: dict, snapshot: Path | None = None) -> dict:
    """``conformance.observed_model_effort(dev_dir, expect_model=entry['model'], expect_effort='high')``
    run with the code of ``snapshot`` (the one the run used; default: this checkout) in a subprocess.
    Returns its dict unchanged (``status`` confirmed|mismatch|unconfirmed, ``reason``, ``efforts``,
    ``models``, ...); a reader failure is reported as ``unconfirmed``."""
    code_root = Path(snapshot) if snapshot is not None else Path(__file__).resolve().parents[4]
    env = dict(os.environ, PYTHONPATH=str(code_root / 'src'), PYTHONDONTWRITEBYTECODE='1')
    r = subprocess.run([sys.executable, '-c', _OBSERVED, str(Path(dev_dir).resolve()), entry.get('model') or '',
                        DEFAULT_EFFORT], cwd=str(code_root), env=env, capture_output=True, text=True, timeout=900)
    try:
        out = json.loads(r.stdout.strip().splitlines()[-1])
        if not isinstance(out, dict) or 'status' not in out:
            raise ValueError('no status')
        return out
    except (ValueError, IndexError):
        return {'status': 'unconfirmed', 'reason': f'observed_model_effort failed (rc={r.returncode}): '
                                                   f'{r.stderr[-300:]}', 'efforts': [], 'models': []}


def _is_fake(args) -> bool:
    return args.agent == 'fake'


_RESOLVE = (
    'import json, sys\n'
    'try:\n'
    '    from caesrbench.agentpod.routes import MODELS\n'
    'except ImportError as e:\n'
    '    print(json.dumps({"error": "snapshot has no routes.MODELS (%s)" % e})); sys.exit(0)\n'
    'e = MODELS.get(sys.argv[1])\n'
    'print(json.dumps({"slug": e.slug, "display": e.display, "route": e.route, "model": e.model} if e else '
    '{"error": "slug %r is not in routes.MODELS of the snapshot" % sys.argv[1]}))\n')


def resolve_entry(snapshot: Path, slug: str) -> dict:
    """``routes.MODELS[slug]`` of the snapshot's code (a small subprocess with the snapshot's PYTHONPATH),
    as ``{slug, display, route, model}`` or ``{error}``."""
    r = subprocess.run([sys.executable, '-I', '-c', _RESOLVE.replace('import json, sys', 'import json, sys; '
                        f'sys.path.insert(0, {str(Path(snapshot) / "src")!r})', 1), slug],
                       cwd=str(snapshot), capture_output=True, text=True, timeout=120,
                       env={'PYTHONDONTWRITEBYTECODE': '1', 'PATH': os.environ.get('PATH', '/usr/bin:/bin')})
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {'error': f'could not read routes.MODELS of the snapshot (rc={r.returncode}): {r.stderr[-200:]}'}


def _node(dev: Path, run: dict | None) -> str | None:
    node = ((run or {}).get('agent_pod_times') or {}).get('node')
    if not node:
        node = (_read_json(dev / 'cleanup.json') or {}).get('node')
    return node


# ---------------------------------------------------------------- cleanup plan

KEEP_FILES = {'run.json', 'result.json', 'events.jsonl', 'summary.json', 'trajectory.json', 'report.json',
              'case_report.json', 'cleanup.json', 'uids.json', 'phases.jsonl', 'stages.json', 'inputs.json'}
DELETABLE_DIRS = {
    'host': 'staged materials and host-generated inputs (rebuilt from the packages for every run)',
    'bundle': 'copy of the agent CLI bundle (the pinned bundle stays in the bundle root)',
    'inputs': "evaluation's copy of the submission (the development run keeps the final copy)",
    'submission': "evaluation's copy of the submission",
}
REPORT_STAGES = {'judge', 'score'}
LARGE_LOG = 1 << 20
UNSURE_LARGE = 10 << 20


def _size(path: Path) -> tuple[int, int, int]:
    """(apparent bytes, bytes of files with one link only, files) without following links."""
    total = single = files = 0
    if path.is_symlink() or not path.is_dir():
        st = path.lstat()
        return st.st_size, (st.st_size if st.st_nlink == 1 else 0), 1
    for root, dirs, names in os.walk(path):
        for n in names:
            try:
                st = os.lstat(os.path.join(root, n))
            except OSError:
                continue
            total += st.st_size
            files += 1
            if st.st_nlink == 1:
                single += st.st_size
    return total, single, files


def _is_stage_dir(p: Path) -> bool:
    return p.is_dir() and any((p / n).exists() for n in ('phases.jsonl', 'stages.json', 'run.json'))


def _classify(p: Path, *, final_copy: Path | None, stage: str | None) -> tuple[str, str]:
    name = p.name
    if p.is_dir() and name in DELETABLE_DIRS:
        return 'deletable_after_record', DELETABLE_DIRS[name]
    if p.is_dir() and name == 'outputs':
        if stage in REPORT_STAGES:
            return 'keep', f'outputs of the {stage} stage (the report)'
        return 'deletable_after_record', f'intermediate outputs of the {stage or "?"} stage (captures, renders)'
    if name == 'warmup.log' or name.endswith('.warmup.log'):
        if p.stat().st_size > LARGE_LOG:
            return 'deletable_after_record', 'large warmup log (warmup.json keeps the result)'
        return 'keep', 'warmup log'
    if p.parent.name == 'submissions':
        if p.is_dir():
            if final_copy is not None and p.resolve() == final_copy.resolve():
                return 'keep', 'final accepted submission copy'
            return 'deletable_after_record', 'superseded submission copy'
        return 'keep', 'submission file list'
    if name in KEEP_FILES or name == 'agent_logs':
        return 'keep', 'run record'
    if p.is_dir() and name in ('logs', 'stage_results'):
        return 'keep', 'stage logs and per-stage records'
    if p.is_file() and p.stat().st_size <= UNSURE_LARGE:
        return 'keep', 'small record file'
    return 'keep', 'unsure: not classified, kept'


def _plan_entries(root: Path, *, final_copy: Path | None, stage: str | None, rel_to: Path) -> list[dict]:
    out = []
    for p in sorted(root.iterdir()):
        if p.name == 'submissions' and p.is_dir() and not p.is_symlink():
            out += _plan_entries(p, final_copy=final_copy, stage=stage, rel_to=rel_to)
            continue
        if p.name == 'outputs' and p.is_dir() and not p.is_symlink() and stage is None:
            subs = [c for c in sorted(p.iterdir()) if c.is_dir()]
            if subs and len(subs) == len(list(p.iterdir())):
                for c in subs:
                    cls, why = _classify(p, final_copy=final_copy, stage=c.name)
                    out.append(_entry(c, cls, why, rel_to))
                continue
        if _is_stage_dir(p) and p.parent.name != 'submissions' and p.name not in DELETABLE_DIRS \
                and p.name not in ('agent_logs', 'stage_results', 'logs', 'outputs'):
            out += _plan_entries(p, final_copy=final_copy, stage=p.name, rel_to=rel_to)
            continue
        cls, why = _classify(p, final_copy=final_copy, stage=stage)
        out.append(_entry(p, cls, why, rel_to))
    return out


def _entry(p: Path, cls: str, why: str, rel_to: Path) -> dict:
    total, single, files = _size(p)
    return {'path': str(p.relative_to(rel_to)), 'bytes': total, 'bytes_single_link': single, 'files': files,
            'class': cls, 'why': why}


def write_cleanup_plan(attempt: Path, *, final_copy: Path | None, snapshot: Path | None) -> dict:
    entries = []
    for p in sorted(attempt.iterdir()):
        if p.is_dir() and (p.name == 'dev' or re.fullmatch(r'eval(-\d+)?', p.name)):
            entries += _plan_entries(p, final_copy=final_copy, stage=None, rel_to=attempt)
        elif p.name != 'cleanup_plan.json':
            entries.append(_entry(p, 'keep', 'console output or attempt record', attempt))
    totals = {}
    for e in entries:
        t = totals.setdefault(e['class'], {'bytes': 0, 'bytes_single_link': 0, 'entries': 0})
        t['bytes'] += e['bytes']
        t['bytes_single_link'] += e['bytes_single_link']
        t['entries'] += 1
    plan = {'attempt': _rel(attempt), 'created_utc': _utc(), 'entries': entries, 'totals': totals,
            'note': 'Nothing is deleted by the command. bytes_single_link counts files with one hard link only '
                    '(what deleting would free); materials staged as hard links free nothing.'}
    if snapshot is not None and Path(snapshot).is_dir():
        total, single, files = _size(Path(snapshot))
        plan['shared_snapshot'] = {'path': _rel(snapshot), 'bytes': total, 'files': files, 'class': 'keep',
                                   'why': 'shared by every run of this commit; can be recreated with git archive'}
    _write_atomic(attempt / 'cleanup_plan.json', plan)
    return plan


# ---------------------------------------------------------------- main flow

# Peak Pods/GPUs. Development: the agent Pod (dev_resources.gpu) plus the proxy Pod (no GPU); C1 tasks
# have no companion Pods. Evaluation: every C1 evaluation class runs its stages strictly one after
# another (``evaluate_common.run_stages`` starts, runs and stops one Pod per stage in a loop; the
# classes call it sequentially, nothing is gathered), so the evaluation peak is one Pod with the
# largest stage GPU count. The stage GPU counts per class, read from the code:
#   D1Evaluation (D1.1, D1.2, D1.4): build and judge both use ``_resources()`` -> its gpu;
#   D1NativeEvaluation (D1.3, D1.5): build ``build_gpu``, inspect/align/score 0, render 2 (RENDER_GPU);
#   D2Evaluation (D2.x): one judge Stage with gpu=1 (D2_JUDGE_GPU);
#   D3NativeEvaluation (D3.3, D3.5), D34Evaluation (D3.4): capture ``capture_gpu``, judge 0;
#   D3ComponentEvaluation (D3.1, D3.2): geometry and appearance (``cap_res``, gpu=0) in one sequential
#   ``run_stages`` call, then judge (gpu=0) in another.
# The unit tests compare these numbers with the Stage objects the classes build.
RENDER_GPU = 2
D2_JUDGE_GPU = 1
POD_OVERHEAD_SECONDS = 180      # start-up and teardown per stage Pod
# Stage time limits that are literals inside the classes' stage builders (checked by the unit tests
# against the Stage objects): D1Evaluation build 300 / judge 1200; D1NativeEvaluation build 300;
# D3NativeEvaluation and D34Evaluation capture 1200; their judge limits are read from the task modules
# (d3.JUDGE_SECONDS per task: D3.3 1800, D3.5 5400; d3_separate.JUDGE_SECONDS: D3.4 5400).
D1_LIMITS = {'build': 300, 'judge': 1200}
D1N_BUILD_SECONDS = 300
D3_CAPTURE_SECONDS = 1200
# Evaluation wall time with the kernel cache: ESTIMATES from validation runs.
TYPICAL_EVAL_SECONDS = {'D1.1': 300, 'D1.2': 300, 'D1.4': 300, 'D1.3': 1000, 'D1.5': 1000,
                        'D2.1': 240, 'D2.2': 240, 'D2.3': 360, 'D2.4': 360, 'D2.5': 360,
                        'D3.1': 540, 'D3.2': 540, 'D3.3': 540, 'D3.4': 1500, 'D3.5': 1400}
PLAN_KEYS = ('task', 'model_slug', 'budget_seconds', 'phase', 'dev', 'eval', 'node', 'existing_status',
             'owner_alive', 'stale_eval')


def eval_stage_gpus(spec) -> dict:
    ev = spec.evaluation
    cls = type(ev).__name__
    if cls == 'D1Evaluation':
        g = int(ev._resources().gpu)
        return {'build': g, 'judge': g}
    if cls == 'D1NativeEvaluation':
        return {'build': int(ev.build_gpu), 'inspect': 0, 'align': 0, 'render': RENDER_GPU, 'score': 0}
    if cls == 'D2Evaluation':
        return {'judge': D2_JUDGE_GPU}
    if cls in ('D3NativeEvaluation', 'D34Evaluation'):
        return {'capture': int(ev.capture_gpu), 'judge': 0}
    if cls == 'D3ComponentEvaluation':
        return {'geometry': 0, 'appearance': 0, 'judge': 0}
    raise ValueError(f'{spec.task_id}: no plan rule for evaluation class {cls}')


def eval_worst_seconds(spec) -> int | None:
    """Sum of the stage time limits (shared budgets counted once) plus POD_OVERHEAD_SECONDS per stage
    Pod; warmups are outside the limits and not counted. None when a limit cannot be read."""
    ev = spec.evaluation
    cls = type(ev).__name__
    n_pods = len(eval_stage_gpus(spec))
    if cls == 'D1Evaluation':
        limit = sum(D1_LIMITS.values())
    elif cls == 'D1NativeEvaluation':      # build, then inspect/align/render/score share judge_seconds
        limit = D1N_BUILD_SECONDS + int(ev.row.judge_seconds)
    elif cls == 'D2Evaluation':
        limit = int(ev.row.judge_seconds)
    elif cls == 'D3NativeEvaluation':      # default judge limit (a --judge-seconds override is not counted)
        from caesrbench.agentpod.tasks import d3
        limit = D3_CAPTURE_SECONDS + int(d3.JUDGE_SECONDS[ev.task_id])
    elif cls == 'D34Evaluation':
        from caesrbench.agentpod.tasks import d3_separate
        limit = D3_CAPTURE_SECONDS + int(d3_separate.JUDGE_SECONDS)
    elif cls == 'D3ComponentEvaluation':   # geometry+appearance+pairing share CAPTURE_SECONDS, then judge
        from caesrbench.agentpod.tasks import d3_component as d3c
        limit = int(d3c.CAPTURE_SECONDS) + int(d3c.JUDGE_SECONDS)
    else:
        return None
    return limit + POD_OVERHEAD_SECONDS * n_pods


def plan_for(task: str, budget: int, slug: str, phase: str = 'all') -> dict:
    """The ``WB_PLAN`` object: peak GPUs and Pods held at one time in development and evaluation
    (reads the task spec of the workspace code; creates nothing)."""
    from caesrbench.agentpod.tasks.registry import get_task
    spec = get_task(task)
    stages = eval_stage_gpus(spec)
    return {'task': task, 'model_slug': slug, 'budget_seconds': budget, 'phase': phase,
            'dev': {'gpus': int(spec.dev_resources.gpu or 0), 'pods': 2},
            'eval': {'gpus_peak': max(stages.values()), 'pods_peak': 1,
                     'typical_seconds': TYPICAL_EVAL_SECONDS.get(task), 'worst_seconds': eval_worst_seconds(spec)},
            'node': 'node1', 'existing_status': None, 'owner_alive': None, 'stale_eval': None}


def _parser() -> argparse.ArgumentParser:
    class P(argparse.ArgumentParser):
        def error(self, message):
            raise UsageError(message)
    ap = P(prog='python3 -m caesrbench.agentpod.tasks.c1_official', description=__doc__,
           formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--task', required=True)
    ap.add_argument('--model-slug', required=True)
    ap.add_argument('--budget', type=int, required=True, help='agent seconds (1800 or 3600 for scored runs)')
    ap.add_argument('--records-root', type=Path, default=WORKSPACE / 'results/records')
    ap.add_argument('--commit', default=None,
                    help='commit of a new attempt\'s source snapshot (default HEAD); with --judge-seconds or '
                         '--rejudge-scored (required there): the commit whose snapshot runs that evaluation; '
                         'otherwise ignored by --eval-only')
    ap.add_argument('--agent', default=None, help='fake for dry runs; omit for a model of routes.MODELS')
    ap.add_argument('--model')
    ap.add_argument('--effort')
    ap.add_argument('--script', type=Path)
    ap.add_argument('--fake-file', type=Path, action='append', default=[])
    ap.add_argument('--evidence-root', type=Path, default=None,
                    help='attempts of official runs and the shared source snapshots (<root>/src/<commit>; default '
                         '.cache/harbor/agentpod/official). A further pass (--records-root results/records-run<...>) '
                         'keeps its attempts in .cache/harbor/agentpod/official-run<...> (the only value accepted '
                         'here for it)')
    ap.add_argument('--dryrun-evidence-root', type=Path, default=WORKSPACE / '.cache/harbor/agentpod/official-dryrun',
                    help='attempts of runs whose records root is neither results/records nor a further pass')
    ap.add_argument('--overlay-workspace', action='store_true',
                    help='dry runs only: snapshot = git archive of --commit plus the workspace files under src/ '
                         'that differ from it (recorded with sha256 in source.json)')
    ap.add_argument('--dev-seconds', type=int, help='dry runs: seconds given to the development run '
                    '(the record keeps --budget and says so in its note)')
    ap.add_argument('--node', default=os.environ.get(NODE_ENV),
                    help=f'controller machine label for the record (node1|node2; default ${NODE_ENV})')
    ap.add_argument('--eval-only', action='store_true',
                    help='evaluate the last attempt whose record is submitted_eval_pending (or infra_error from '
                         'its evaluation); refused if there is none or its effort check is a mismatch')
    ap.add_argument('--eval-accepted-after-session-error', action='store_true',
                    help='with --eval-only only (and --reason): evaluate the last accepted submission of a last '
                         'attempt whose development session ended with an error because the agent container '
                         'stopped answering or was ended (record infra_error, no evaluation yet); refused unless '
                         'every condition of the module text holds. With --plan-only: the plan of --eval-only, '
                         'nothing checked, started or written')
    ap.add_argument('--reason', help='required with --eval-accepted-after-session-error or --rejudge-scored (and '
                                     'only with one of them): why the accepted submission is evaluated or re-judged '
                                     "(e.g. the rule that allows it); ends the record's note sentence and is stored in "
                                     'EVAL_AFTER_SESSION_ERROR.json or REJUDGE.json')
    ap.add_argument('--rejudge-scored', action='store_true',
                    help='with --eval-only only (and --reason, --commit); only for '
                         f'{", ".join(REJUDGE_TASKS)}: run the judge stage again on the build output kept by the '
                         "scored record's original evaluation, from the snapshot of --commit, into a new eval-N; "
                         'the scored record is kept until a new result exists and is restored byte for byte when '
                         'the re-judging fails (see the module text). Not with --eval-accepted-after-session-error. '
                         'With --plan-only: the --eval-only plan line (its times are those of a full evaluation), '
                         'nothing checked, started or written; exit 0 when the record is scored')
    ap.add_argument('--judge-patch', help=f'only for {", ".join(sorted(JUDGE_PATCH_DEFAULT))}, on a command that '
                                          'evaluates: the judge patch of its evaluations '
                                          f'({JUDGE_PATCH_ENV}=NAME in the evaluation child); default: '
                                          f'{", ".join(f"{t} {p}" for t, p in sorted(JUDGE_PATCH_DEFAULT.items()))}; '
                                          f'{JUDGE_PATCH_NONE}: the frozen judge, unpatched (a control); names other '
                                          'than none and the default only with --rejudge-scored')
    ap.add_argument('--judge-seconds', type=int,
                    help='only with --eval-only --eval-accepted-after-session-error, --judge-reason and --commit, '
                         f'only for {", ".join(f"{t} ({d} < N <= {m})" for t, (d, m) in JUDGE_SECONDS_OVERRIDE.items())}: '
                         'judge stage time limit N seconds for this one evaluation, run from the '
                         'snapshot of --commit with WB_C1_JUDGE_SECONDS=N. With --plan-only: nothing started or '
                         'written; the printed worst-case evaluation time still uses the default limit')
    ap.add_argument('--judge-reason', help='required with --judge-seconds (and only with it): why the judge limit is '
                                           'relaxed; goes into the note sentence in parentheses')
    ap.add_argument('--dev-only', action='store_true',
                    help='development only: the record stays submitted_eval_pending (no evaluation)')
    ap.add_argument('--recover-stale', action='store_true',
                    help='cell lock free only. in_progress record (owner gone): delete by UID the attempt\'s recorded '
                         'and label+name-prefix Pods/PVCs, run the common sweep for every intents.jsonl/sim_intents.jsonl '
                         'of the attempt (all must be clean), then record infra_error. submitted_eval_pending or evaluation '
                         'infra_error with an unfinished evaluation directory: the same for that evaluation, status '
                         'kept, note sentence appended, directory marked ABANDONED.json. Refused otherwise')
    ap.add_argument('--plan-only', action='store_true',
                    help='print the peak GPUs/Pods and evaluation times (one WB_PLAN= JSON line; phase from '
                         '--dev-only/--eval-only); starts and writes nothing')
    ap.add_argument('--display-name')
    ap.add_argument('--model-id')
    ap.add_argument('--cli')
    ap.add_argument('--cli-version')
    return ap


def _check_args(args) -> None:
    args.evidence_root_given = args.evidence_root is not None
    if not args.evidence_root_given:
        args.evidence_root = WORKSPACE / '.cache/harbor/agentpod/official'
    if args.dev_only and args.eval_only:
        raise UsageError('--dev-only and --eval-only together')
    if args.rejudge_scored and args.eval_accepted_after_session_error:
        raise UsageError('--rejudge-scored and --eval-accepted-after-session-error exclude each other')
    if args.eval_accepted_after_session_error:
        if not args.eval_only:
            raise UsageError('--eval-accepted-after-session-error needs --eval-only')
        if not (args.reason or '').strip():
            raise UsageError('condition 4: --eval-accepted-after-session-error needs a non-empty --reason')
    elif args.rejudge_scored:
        if not args.eval_only:
            raise UsageError('--rejudge-scored needs --eval-only')
        if args.task not in REJUDGE_TASKS:
            raise UsageError(f'--rejudge-scored is only for {list(REJUDGE_TASKS)}, not {args.task!r}')
        if not (args.reason or '').strip():
            raise UsageError('condition 4: --rejudge-scored needs a non-empty --reason')
        if args.commit is None:
            raise UsageError('condition 4: --rejudge-scored needs --commit (the commit whose snapshot re-judges)')
    elif args.reason is not None:
        raise UsageError('--reason is only for --eval-accepted-after-session-error or --rejudge-scored')
    if args.judge_patch is not None:
        default = JUDGE_PATCH_DEFAULT.get(args.task)
        if default is None:
            raise UsageError(f'--judge-patch is only for {sorted(JUDGE_PATCH_DEFAULT)}, not {args.task!r}')
        if args.dev_only or args.recover_stale:
            raise UsageError('--judge-patch is only for a command that evaluates (not --dev-only/--recover-stale)')
        if not _SLUG.fullmatch(args.judge_patch):
            raise UsageError(f'bad --judge-patch {args.judge_patch!r} (letters, digits, . _ -; at most 80)')
        if not args.rejudge_scored and args.judge_patch not in (JUDGE_PATCH_NONE, default):
            raise UsageError(f'--judge-patch must be {JUDGE_PATCH_NONE} or {default} (another name only with '
                             '--rejudge-scored)')
    commit_given = args.commit is not None
    if not commit_given:
        args.commit = 'HEAD'
    if args.judge_seconds is not None or args.judge_reason is not None:
        if args.judge_seconds is None:
            raise UsageError('--judge-reason is only for --judge-seconds')
        if not (args.eval_only and args.eval_accepted_after_session_error):
            raise UsageError('--judge-seconds needs --eval-only and --eval-accepted-after-session-error')
        if args.task not in JUDGE_SECONDS_OVERRIDE:
            raise UsageError(f'--judge-seconds is only for {sorted(JUDGE_SECONDS_OVERRIDE)}, not {args.task!r}')
        lo, hi = JUDGE_SECONDS_OVERRIDE[args.task]
        if not lo < args.judge_seconds <= hi:
            raise UsageError(f'--judge-seconds {args.judge_seconds} for {args.task} must be > {lo} and <= {hi}')
        if not commit_given:
            raise UsageError('--judge-seconds needs --commit (the commit whose snapshot runs this evaluation)')
        if not (args.judge_reason or '').strip():
            raise UsageError('--judge-seconds needs a non-empty --judge-reason')
    if args.recover_stale and (args.dev_only or args.eval_only or args.plan_only):
        raise UsageError('--recover-stale with --dev-only/--eval-only/--plan-only')
    if args.recover_stale and args.model_slug == DRYRUN_SLUG and args.agent is None:
        args.agent = 'fake'          # the dry-run cell; recovery starts no agent
    if args.task not in C1_TASKS:
        raise UsageError(f'{args.task!r} is not a C1 task (D1.1-D3.5)')
    if args.budget < 60:
        raise UsageError('--budget must be an integer >= 60')
    if args.dev_seconds is not None and args.dev_seconds < 60:
        raise UsageError('--dev-seconds must be an integer >= 60')
    if not _SLUG.fullmatch(args.model_slug) or '..' in args.model_slug:
        raise UsageError(f'bad --model-slug {args.model_slug!r}')
    checker = _CHECKER_MOD[0] if _CHECKER_MOD else None
    official_root = _official_root(args)
    if _is_fake(args):
        if args.model_slug != DRYRUN_SLUG:
            raise UsageError(f'--agent fake requires --model-slug {DRYRUN_SLUG} (a real slug never runs the fake agent)')
        if official_root:
            raise UsageError('--agent fake writes only outside results/records (e.g. --records-root results/records-dryrun)')
    elif args.model_slug == DRYRUN_SLUG:
        raise UsageError(f'--model-slug {DRYRUN_SLUG} requires --agent fake')
    if args.overlay_workspace and official_root:
        raise UsageError('--overlay-workspace is for dry runs only: an official run uses a clean git archive')
    _check_further_pass(args, official_root)
    if not _is_fake(args):
        if args.agent is not None and args.agent not in ('codex', 'claude', 'gemini', 'opencode'):
            raise UsageError(f'--agent must be fake or omitted (or the route of the slug), got {args.agent!r}')
        for opt in ('display_name', 'model_id', 'cli', 'cli_version'):
            if getattr(args, opt) is not None:
                raise UsageError(f'--{opt.replace("_", "-")} is for --agent fake only (real runs take routes.MODELS)')
    if checker is not None:
        if args.model_slug not in checker.MODEL_NAMES and not _is_fake(args):
            raise UsageError(f'--model-slug {args.model_slug!r} is not one of {sorted(checker.MODEL_NAMES)}')
        if args.budget not in checker.BUDGETS and not _is_fake(args):
            raise UsageError(f'--budget {args.budget} is not one of {list(checker.BUDGETS)} (use --dev-seconds '
                             'for a short dry run)')
        if args.node not in checker.NODES and not args.plan_only:
            raise UsageError(f'--node (or ${NODE_ENV}) must be one of {list(checker.NODES)}, got {args.node!r}')
        if (args.effort or DEFAULT_EFFORT) not in checker.EFFORTS:
            raise UsageError(f'--effort must be one of {list(checker.EFFORTS)}')
    if _is_fake(args) and not (args.eval_only or args.plan_only or args.recover_stale) and not args.script:
        raise UsageError('--agent fake needs --script')
    if not _is_fake(args) and (args.script or args.fake_file):
        raise UsageError('--script/--fake-file are for --agent fake only')


def _official_root(args) -> bool:
    return Path(args.records_root).resolve() == (WORKSPACE / 'results/records').resolve()


def further_pass_name(records_root) -> str | None:
    """The pass name (e.g. ``run2``) of a records root named ``records-run<...>``, else None."""
    m = FURTHER_PASS_RECORDS_RE.fullmatch(Path(records_root).resolve().name)
    return m.group(1) if m else None


def _further_pass_evidence(name: str) -> Path:
    return (WORKSPACE / '.cache/harbor/agentpod' / f'official-{name}').resolve()


def _check_further_pass(args, official_root: bool) -> None:
    """Refusals that keep a further pass's records and evidence together (module text)."""
    name = further_pass_name(args.records_root)
    er = Path(args.evidence_root).resolve() if args.evidence_root_given else None
    if name is not None:
        if Path(args.records_root).resolve().parent != (WORKSPACE / 'results').resolve():
            raise UsageError(f'--records-root {Path(args.records_root).name} is a further pass: it must be directly '
                             'under results/')
        if _is_fake(args) or args.model_slug == DRYRUN_SLUG:
            raise UsageError('--agent fake writes only outside a further pass (results/records-run<...> is a real run)')
        if args.overlay_workspace:
            raise UsageError('--overlay-workspace is for dry runs only: a further pass uses a clean git archive')
        if er is not None and er != _further_pass_evidence(name):
            raise UsageError(f'--records-root records-{name} keeps its evidence in {_further_pass_evidence(name)} '
                             f'(--evidence-root must be that directory or omitted)')
    elif er is not None and FURTHER_PASS_EVIDENCE_RE.fullmatch(er.name) \
            and er.parent == (WORKSPACE / '.cache/harbor/agentpod').resolve() \
            and (official_root or Path(args.records_root).resolve() == (WORKSPACE / 'results/records-dryrun').resolve()):
        raise UsageError(f'--evidence-root {er.name} is a further pass: it needs --records-root '
                         f'results/records-{FURTHER_PASS_EVIDENCE_RE.fullmatch(er.name).group(1)}, not '
                         f'{Path(args.records_root).name}')


def cell_evidence_root(args) -> Path:
    """The root of the cell/attempt tree: ``--evidence-root`` for results/records, ``official-<pass>`` for a further
    pass (results/records-<pass>), ``--dryrun-evidence-root`` otherwise. Source snapshots do not use this."""
    if _official_root(args):
        return Path(args.evidence_root)
    name = further_pass_name(args.records_root)
    if name is not None:
        return Path(args.evidence_root) if args.evidence_root_given else _further_pass_evidence(name)
    return Path(args.dryrun_evidence_root)


def _cell_dir(args) -> Path:
    return cell_evidence_root(args).resolve() / str(args.budget) / args.task / args.model_slug


def _attempt_numbers(cell: Path) -> list[int]:
    if not cell.is_dir():
        return []
    return sorted(int(m.group(1)) for p in cell.iterdir() if (m := re.fullmatch(r'attempt-(\d+)', p.name)))


def _new_attempt(cell: Path) -> tuple[int, Path]:
    cell.mkdir(parents=True, exist_ok=True)
    n = (_attempt_numbers(cell) or [0])[-1] + 1
    while True:
        p = cell / f'attempt-{n}'
        try:
            p.mkdir()
            return n, p
        except FileExistsError:
            n += 1


def _final_copy(dev: Path, result: dict) -> Path | None:
    final = result.get('final')
    if not final or final.get('n') is None:
        return None
    sub = result.get('submission') or {}
    cand = []
    if sub.get('path'):
        cand.append(dev / sub['path'])
    sd = dev / 'submissions'
    if sd.is_dir():
        cand += sorted(p for p in sd.iterdir() if p.is_dir() and re.fullmatch(rf'0*{int(final["n"])}-.*', p.name))
    for c in cand:
        c = c.resolve()
        if c.is_dir() and not Path(c).is_symlink() and c.parent == sd.resolve():
            return c
    return None


def _no_submission_note(result: dict) -> str:
    subs = result.get('submissions') or []
    rejected = sum(1 for s in subs if not s.get('accepted'))
    return (f'no valid submission: ended_by={result.get("ended_by")}, exit_reason={result.get("exit_reason")}, '
            f'{len(subs)} submissions ({rejected} rejected)')


def score_status_note(status, basis=None) -> str | None:
    """``score_status: <status>``; with the evaluation's ``score_status_basis`` (D1.3/D1.5)
    also the qualification file, its version and sha256 prefix, and the native
    status, plus the accepted stale native receipt where the basis lists it."""
    if not status:
        return None
    if not isinstance(basis, dict):
        return f'score_status: {status}'
    note = (f'score_status: {status} ({basis.get("qualification_file")} {basis.get("qualification_version")} '
            f'sha256 {str(basis.get("qualification_sha256") or "")[:12]}; native status {basis.get("native_status")})')
    if 'stale_qualification' in (basis.get('accepted_native_blockers') or ()):
        note += '; stale native qualification receipt accepted'
    return _short(note)


# ---------------------------------------------------------------- judge patch (JUDGE_PATCH_DEFAULT)

def judge_patch_of(args) -> str | None:
    """The judge patch of this command's evaluations: ``--judge-patch NAME``, else the task's default; None for
    a task without a default or with ``--judge-patch none``."""
    default = JUDGE_PATCH_DEFAULT.get(args.task)
    if default is None or args.judge_patch == JUDGE_PATCH_NONE:
        return None
    return args.judge_patch or default


def judge_patch_sentence(task: str, patch) -> str | None:
    """The record's note sentence about the judge patch (None for a task without a default)."""
    default = JUDGE_PATCH_DEFAULT.get(task)
    if default is None:
        return None
    if patch is None:
        return f'judge patch none: the frozen {task} scorer was used without {default} (--judge-patch none)'
    why = JUDGE_PATCH_WHY.get(patch)
    return f'judge patch {patch}: {why}' if why else f'judge patch {patch}'


_PATCH_PLAIN = re.compile(r'judge patch [A-Za-z0-9][A-Za-z0-9._-]{0,79}')


def _strip_patch_sentences(note, task: str) -> str:
    """``note`` without any judge patch sentence of ``task`` (a sentence is a ``'; '``-separated part)."""
    t = str(note or '')
    if task not in JUDGE_PATCH_DEFAULT:
        return t
    known = {judge_patch_sentence(task, p) for p in (None, *JUDGE_PATCH_WHY)}
    # the "none" sentence names the default; keep recognising it for every earlier default as well
    known |= {f'judge patch none: the frozen {task} scorer was used without {p} (--judge-patch none)'
              for p in JUDGE_PATCH_WHY}
    return '; '.join(p for p in t.split('; ') if p not in known and not _PATCH_PLAIN.fullmatch(p))


def _patch_list_info(path: Path) -> dict | None:
    """``{'name', 'sha256'}`` of a patch list file (None when missing, a symlink or unreadable)."""
    try:
        if path.is_symlink() or not path.is_file():
            return None
        raw = path.read_bytes()
        data = json.loads(raw)
    except (OSError, ValueError):
        return None
    return {'name': data.get('name') if isinstance(data, dict) else None, 'sha256': hashlib_sha256(raw)}


def own_patch_list(patch: str) -> dict | None:
    """The driver's own copy of the patch list of ``patch`` (None for a patch without a list here)."""
    rel = JUDGE_PATCH_LISTS.get(patch)
    return None if rel is None else _patch_list_info(_CODE_ROOT / rel)


def judge_patch_snapshot_problem(snapshot, patch) -> str:
    """Why ``snapshot`` cannot evaluate with judge patch ``patch`` ('' when it can, when ``patch`` is None or
    when this driver has no list for it): its patch list must have the patch's name and the sha256 of the
    driver's own copy, and its ``tasks/d1.py`` must read ``WB_C1_D14_PERSON_PATCH``."""
    if patch is None or patch not in JUDGE_PATCH_LISTS:
        return ''
    rel = JUDGE_PATCH_LISTS[patch]
    own = own_patch_list(patch)
    if own is None or own['name'] != patch:
        return f"the driver's own patch list {rel} is missing or is not {patch!r}"
    theirs = _patch_list_info(Path(snapshot) / rel)
    if theirs is None:
        return f'evaluation snapshot {_rel(snapshot)} has no patch list {rel} (it predates judge patch {patch})'
    if theirs != own:
        return (f'evaluation snapshot {_rel(snapshot)} has patch list {rel} with name {theirs["name"]!r} sha256 '
                f'{theirs["sha256"][:12]}; the driver\'s copy is {patch!r} sha256 {own["sha256"][:12]}')
    try:
        text = (Path(snapshot) / REJUDGE_SOURCE).read_text(errors='replace')
    except OSError:
        text = ''
    if JUDGE_PATCH_ENV not in text:
        return f'evaluation snapshot {_rel(snapshot)} has no {JUDGE_PATCH_ENV} in {REJUDGE_SOURCE}'
    return ''


def judge_patch_report_problem(ev: dict, patch) -> str:
    """Why the evaluation ``run.json`` ``ev`` does not show judge patch ``patch`` ('' when it does): the
    reported ``judge_patch`` must have that name (and, for a patch with a list here, its sha256); absent when
    ``patch`` is None; absent is also accepted for an ``invalid_submission`` (decided before the judge stage
    was built, e.g. by the submission check)."""
    got = ev.get('judge_patch')
    if got in (None, {}, ''):
        if patch is not None and ev.get('status') == 'evaluated':
            return f'run.json reports no judge_patch (requested {patch})'
        return ''
    name = got.get('name') if isinstance(got, dict) else got
    if patch is None:
        return f'run.json reports judge_patch {name!r} although the patch was disabled (--judge-patch none)'
    if name != patch:
        return f'run.json reports judge_patch {name!r}, requested {patch}'
    own = own_patch_list(patch)
    if own is not None:
        sha = got.get('sha256') if isinstance(got, dict) else None
        if sha != own['sha256']:
            return f'run.json judge_patch sha256 {sha!r} is not that of the patch list ({own["sha256"][:12]})'
    return ''


def _evaluate(args, attempt: Path, rec: dict, rpath: Path, final_copy: Path, snapshot: Path,
              att: dict, judge: dict | None = None, rejudge: dict | None = None) -> tuple[dict, int]:
    """``judge`` (only from ``--judge-seconds``): ``{'seconds', 'commit', 'snapshot'}``; the child then runs
    from that snapshot with ``WB_C1_JUDGE_SECONDS`` set, and ``att['eval_overrides']`` gets an entry.
    ``rejudge`` (only from ``--rejudge-scored``): ``{'snapshot', 'commit', 'judge_patch', 'env'}``; the child
    runs from that snapshot with ``env`` added, ``att['eval_overrides']`` gets an entry, and the record file
    is NOT written here (no ``submitted_eval_pending``: the scored record stays until a new result exists);
    the returned record carries the new ``eval_dir``.
    A task of :data:`JUDGE_PATCH_DEFAULT` evaluates with :func:`judge_patch_of` (the snapshot is checked before
    anything is written; ``run.json`` must report it) and its note gets :func:`judge_patch_sentence`."""
    patched_task = args.task in JUDGE_PATCH_DEFAULT
    patch = judge_patch_of(args)
    if patched_task and rejudge is None:            # the callers checked already; never start unpatched
        why = judge_patch_snapshot_problem(snapshot if judge is None else judge['snapshot'], patch)
        if why:
            rec.update(status='infra_error', score=None, eval_dir=None, note=_short(f'evaluation not started: {why}'))
            return rec, EXIT_INFRA
    names = {p.name for p in attempt.iterdir()}
    k = 1
    while (f'eval-{k}' if k > 1 else 'eval') in names:
        k += 1
    name = f'eval-{k}' if k > 1 else 'eval'
    order = att['order_ids']['dev'] if k == 1 else _order_id(args.task)
    att['order_ids'][name] = order
    run_snapshot, env = snapshot, _entry_env(snapshot)
    if judge is not None:
        run_snapshot = Path(judge['snapshot'])
        env = _entry_env(run_snapshot)
        env[JUDGE_SECONDS_ENV] = str(int(judge['seconds']))
        att['eval_overrides'] = [*(att.get('eval_overrides') or []), {
            'eval': name, 'judge_seconds': int(judge['seconds']), 'evaluation_commit': judge['commit'],
            'utc': _utc()}]
    if rejudge is not None:
        run_snapshot = Path(rejudge['snapshot'])
        env = _entry_env(run_snapshot)
        env.update(rejudge['env'])
        att['eval_overrides'] = [*(att.get('eval_overrides') or []), {
            'eval': name, 'rejudge': True, 'judge_patch': rejudge['judge_patch'],
            'evaluation_commit': rejudge['commit'], 'utc': _utc()}]
    if patched_task:                                # set for this child only; removed when disabled
        env.pop(JUDGE_PATCH_ENV, None)
        if patch:
            env[JUDGE_PATCH_ENV] = patch
    _write_atomic(attempt / 'attempt.json', att)
    eval_dir = attempt / name
    if rejudge is None:
        rec.update(status='submitted_eval_pending', score=None, rule_score=None, eval_dir=_rel(eval_dir), note=None)
        rec = write_record(rpath, rec)
    else:
        rec = dict(rec, eval_dir=_rel(eval_dir))
    argv = [sys.executable, '-m', 'caesrbench.agentpod.evaluate', '--task', args.task,
            '--submission', str(final_copy), '--run-dir', str(eval_dir), '--order-id', order]
    _log(f'evaluation: {name} order {order}')
    rc = _launch(argv, cwd=run_snapshot, env=env, out_path=attempt / f'{name}.out',
                 pid_path=attempt / f'{name}.pid')
    ev = _read_json(eval_dir / 'run.json')
    status = (ev or {}).get('status')
    if ev is None or not ev.get('ok') or not ev.get('cleanup_all_gone') or status not in (
            'evaluated', 'invalid_submission'):
        why = (ev or {}).get('error') or (ev or {}).get('reason') or _tail(attempt / f'{name}.out')
        rec.update(status='infra_error', score=None,
                   note=_short(f'evaluation {name} failed (rc={rc}, status={status}, ok={(ev or {}).get("ok")}, '
                               f'cleanup_all_gone={(ev or {}).get("cleanup_all_gone")}): {why}'))
        return rec, EXIT_INFRA
    psent = None
    if patched_task:
        why = judge_patch_report_problem(ev, patch)
        if why:                                     # evaluation evidence disagrees with the request: not scored
            rec.update(status='infra_error', score=None, note=_short(f'evaluation {name} not counted: {why}'))
            return rec, EXIT_INFRA
        psent = judge_patch_sentence(args.task, patch)
    if status == 'evaluated':
        if ev.get('score') is None:
            rec.update(status='infra_error', score=None, note=_short(f'evaluation {name}: evaluated without score'))
            return rec, EXIT_INFRA
        note = score_status_note(ev.get('score_status'), ev.get('score_status_basis'))
        if psent:
            note = '; '.join(x for x in (note, psent) if x)
        from caesrbench.agentpod.tasks import c1_scales     # re-set leaf scales (c1_scales.json); else unchanged
        rec.update(c1_scales.scored_fields(args.task, eval_dir, float(ev['score']), note, clip=_short))
        return rec, (EXIT_SCORED if rec['status'] == 'scored' else EXIT_INFRA)
    rule = None if ev.get('score') is None else float(ev['score'])
    note = _short(f'invalid_submission: {ev.get("reason")}')
    rec.update(status='invalid_submission', score=None, rule_score=rule,
               note=f'{note}; {psent}' if psent else note)
    return rec, EXIT_SCORED


# ---------------------------------------------------------------- agent container OOM-killed

# All task categories: the agent's own processes exceeded the container
# memory limit and the container was OOM-killed; the session ends there and the last accepted submission
# is evaluated (no rerun). Decided from the recorded evidence only, with no switch.
OOM_REASON = 'OOMKilled'
OOM_SENTENCE_HEAD = 'session ended early: agent container was OOM-killed'


def agent_oom_killed(run: dict | None, result: dict | None, *, scan_optional: bool = False) -> dict | None:
    """The agent Pod end state (``kube.pod_end_state``) when the development session ended
    because the agent container was OOM-killed, else None. All of these must hold:
    (1) ``result['exit_reason'] == 'agent_pod_terminated'``;
    (2) the end state (``result['agent_pod_end']``, else ``run['session']['agent_pod_end']``) is a dict whose
    ``container`` is a dict whose ``terminated`` is a dict with ``reason == 'OOMKilled'``;
    (3) ``run['error']`` and ``run['failure']`` are both empty;
    (4) ``run['cleanup_all_gone'] is True``;
    (5) ``run['key_scan_run_dir']['hits'] == 0`` (an integer; missing is not 0). ``scan_optional`` (the fake
    agent of dry runs, which has no key and therefore no scan): a missing scan is accepted, a present one
    must still have 0 hits."""
    if not isinstance(run, dict) or not isinstance(result, dict):
        return None
    if result.get('exit_reason') not in AGENT_POD_TERMINATED:
        return None
    end = result.get('agent_pod_end')
    if not isinstance(end, dict):
        session = run.get('session')
        end = session.get('agent_pod_end') if isinstance(session, dict) else None
    container = end.get('container') if isinstance(end, dict) else None
    ended = container.get('terminated') if isinstance(container, dict) else None
    if not isinstance(ended, dict) or ended.get('reason') != OOM_REASON:
        return None
    if run.get('error') or run.get('failure') or run.get('cleanup_all_gone') is not True:
        return None
    scan = run.get('key_scan_run_dir')
    if scan is None and scan_optional:
        return end
    hits = scan.get('hits') if isinstance(scan, dict) else None
    if not (isinstance(hits, int) and not isinstance(hits, bool) and hits == 0):
        return None
    return end


def _budget_pct(frac) -> str:
    """``budget_used_fraction`` as a percent with one decimal (``unknown`` when it is not a number)."""
    return f'{frac * 100:.1f}%' if isinstance(frac, (int, float)) and not isinstance(frac, bool) else 'unknown'


def oom_sentence(result: dict, tail: str) -> str:
    return f'{OOM_SENTENCE_HEAD}; budget used {_budget_pct(result.get("budget_used_fraction"))}; {tail}'


def _put_oom_sentence(att: dict, result: dict) -> None:
    """Put the one OOM sentence (evaluated submission) into ``att['note_carry']``, replacing an earlier one."""
    others = [c for c in (att.get('note_carry') or []) if not str(c).startswith(OOM_SENTENCE_HEAD)]
    att['note_carry'] = [*others, oom_sentence(
        result, f'evaluated submission #{(result.get("final") or {}).get("n")}, the last accepted')]


def _apply_note_carry(att: dict, rec: dict) -> None:
    """Append the carried sentences of ``att`` that the note does not contain yet."""
    carry = [c for c in (att.get('note_carry') or []) if c not in str(rec.get('note') or '')]
    if carry:
        rec['note'] = '; '.join([*([rec['note']] if rec.get('note') else []), *carry])


def _after_dev(args, attempt: Path, rec: dict, rpath: Path, snapshot: Path, att: dict, *,
               accept_session_error: bool = False, judge: dict | None = None) -> tuple[dict, int, Path | None]:
    """``accept_session_error`` (only from ``--eval-accepted-after-session-error``, after its checks): a
    development ``run.json`` with ``ok`` false does not stop the flow; everything else is unchanged.
    The same holds without a switch when :func:`agent_oom_killed` finds the container OOM-killed; then the
    note gets the OOM sentence (carried in ``att['note_carry']`` when a final copy exists)."""
    dev = attempt / 'dev'
    run, result = _read_json(dev / 'run.json'), _read_json(dev / 'result.json')
    oom = agent_oom_killed(run, result, scan_optional=_is_fake(args)) is not None
    entry = att.get('model_entry')
    rec.update(_agent_fields(args, run, entry))
    rec['node'] = args.node
    att['pod_node'] = _node(dev, run)
    _write_atomic(attempt / 'attempt.json', att)
    _NOTE_SEED[0] = write_cuda_seed(attempt) if dev.is_dir() else ''
    _NOTE_EFFORT[0] = ''
    if result:
        rec['budget_used_fraction'] = result.get('budget_used_fraction')
        rec['ended_by'] = result.get('ended_by')
    if run is None or result is None or (not run.get('ok') and not accept_session_error and not oom) \
            or not run.get('cleanup_all_gone'):
        why = ((run or {}).get('error') or (result or {}).get('error') or (result or {}).get('failure')
               or _tail(attempt / 'dev.out'))
        missing = [n for n, v in (('run.json', run), ('result.json', result)) if v is None]
        rec.update(status='infra_error', score=None, eval_dir=None,
                   note=_short(f'development run failed (missing={missing}, ok={(run or {}).get("ok")}, '
                               f'cleanup_all_gone={(run or {}).get("cleanup_all_gone")}): {why}'))
        return rec, EXIT_INFRA, None
    if not _is_fake(args):
        obs = confirm_effort_model(dev, entry or {}, snapshot=snapshot)
        _write_atomic(attempt / 'effort_check.json', obs)
        status = obs.get('status')
        if status == 'confirmed':
            rec['effort'] = ','.join(obs.get('efforts') or []) or rec.get('effort')
            _NOTE_EFFORT[0] = ''
        elif status == 'mismatch':      # a different effort or model was positively read: not evaluated
            efforts = obs.get('efforts') or []
            rec.update(status='error', score=None, eval_dir=None,
                       note=_short(obs.get('reason') or 'effort/model mismatch'),
                       effort=','.join(efforts) if efforts else 'unconfirmed')
            return rec, EXIT_ERROR, None
        else:                           # unconfirmed: nothing read back; evaluate with the requested effort
            info = run.get('agent_info') or {}
            rec['effort'] = ((info.get('requested') or {}).get('effort') or info.get('reasoning_effort')
                             or args.effort or DEFAULT_EFFORT)
            _NOTE_EFFORT[0] = _clip(f'effort not read back: {obs.get("reason") or status}', 200)
    final_copy = _final_copy(dev, result)
    if final_copy is None:
        if result.get('final'):
            rec.update(status='infra_error', score=None, eval_dir=None,
                       note=_short(f'final submission {result.get("final")} has no kept copy under dev/submissions'))
            return rec, EXIT_INFRA, None
        if result.get('submission_check_unavailable'):
            # the last submission was refused because the submit-time check itself could not run
            # (not the agent's fault): an infrastructure error, never an invalid submission.
            rec.update(status='infra_error', score=None, eval_dir=None,
                       note=_short('submission check unavailable: the last submission was refused because the '
                                   'submit-time check could not run; ' + _no_submission_note(result)))
            return rec, EXIT_INFRA, None
        note = _no_submission_note(result)
        rec.update(status='invalid_submission', score=None, rule_score=None, eval_dir=None,
                   note=_short(oom_sentence(result, note) if oom else note))
        return rec, EXIT_SCORED, None
    if oom:
        _put_oom_sentence(att, result)
        _write_atomic(attempt / 'attempt.json', att)
    if args.dev_only:
        rec.update(status='submitted_eval_pending', score=None, eval_dir=None,
                   note=f'dev-only: final submission {_rel(final_copy)} waits for --eval-only')
        return rec, EXIT_OK, final_copy
    rec, code = _evaluate(args, attempt, rec, rpath, final_copy, snapshot, att, judge=judge)
    return rec, code, final_copy


# ---------------------------------------------------------------- --eval-accepted-after-session-error

# A development session that ended with an error because the agent's
# own container stopped responding or ended (after a submission was accepted) is the agent's doing; the
# last accepted submission is evaluated and the score recorded with a note, no new attempt.
SESSION_ERROR_MARKER = 'EVAL_AFTER_SESSION_ERROR.json'
SESSION_ERROR_SAVED = 'record_before_eval_after_session_error.json'
# Names the common code uses for "the agent Pod/container was terminated"; extend here.
AGENT_POD_TERMINATED = ('agent_pod_terminated',)
# Prefixes of the development ``error`` text for the same event (``AgentPodTerminated: agent Pod gone``).
AGENT_POD_TERMINATED_ERRORS = ('AgentPodTerminated: ',)
# The controller's poll of the agent container timed out (the container no longer answers).
POLL_TIMEOUT_ERROR = re.compile(r'^StepTimeout: container command \(poll\) did not finish within \d+(\.\d+)? s$')
SESSION_SENTENCE_HEAD = 'session ended early: agent container ended ('
SESSION_ERROR_MIN = 16          # the development error text is never clipped below this many characters


def agent_container_ended(result: dict | None) -> str | None:
    """The development error text when ``result`` (a development ``result.json``) says the session ended
    because the agent container stopped answering or was ended, else None. Two accepted shapes:
    (1) ``exit_reason == 'error'`` and ``error`` matches :data:`POLL_TIMEOUT_ERROR`;
    (2) any of ``exit_reason``, ``ended_by``, ``early_exit_reason``, ``failure`` is a name of
    :data:`AGENT_POD_TERMINATED`, or ``error`` starts with one of them or with a prefix of
    :data:`AGENT_POD_TERMINATED_ERRORS` (``exit_reason`` may be anything)."""
    if not isinstance(result, dict):
        return None
    err = result.get('error')
    err = err if isinstance(err, str) else None
    if result.get('exit_reason') == 'error' and err is not None and POLL_TIMEOUT_ERROR.match(err):
        return err
    if err is not None and err.startswith(AGENT_POD_TERMINATED_ERRORS):
        return err
    for name in AGENT_POD_TERMINATED:
        if err is not None and err.startswith(name):
            return err
        if name in (result.get('exit_reason'), result.get('ended_by'), result.get('early_exit_reason'),
                    result.get('failure')):
            return err or name
    return None


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)                 # signal 0: existence check only, nothing is sent
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _session_error_checks(rpath: Path, cur: dict, last: int, attempt: Path, reason) -> tuple[dict | None, str]:
    """Conditions 1-4 of ``--eval-accepted-after-session-error`` (read only). Returns ``(info, '')`` or
    ``(None, '<condition>: <what was found>')``."""
    from caesrbench.agentpod.session import tree_manifest
    dev = attempt / 'dev'
    saved, marker = attempt / SESSION_ERROR_SAVED, attempt / SESSION_ERROR_MARKER
    retry = saved.is_file() and marker.is_file()     # the override evaluation failed before; it is retried
    checks: dict = {}
    # 1a record
    status, eval_dir = cur.get('status'), cur.get('eval_dir') or ''
    checks['1a'] = {'record': _rel(rpath), 'status': status, 'attempt': cur.get('attempt'), 'last_attempt': last,
                    'eval_dir': eval_dir, 'retry_after_failed_override_evaluation': retry}
    if not rpath.is_file():
        return None, f'condition 1a: no record at {rpath}'
    if status != 'infra_error' or cur.get('attempt') != last:
        return None, (f'condition 1a: record {rpath} has status {status!r} and attempt {cur.get("attempt")!r}; '
                      f'needed infra_error of the last attempt ({last})')
    if eval_dir and not retry:
        return None, (f'condition 1a: record {rpath} has eval_dir {eval_dir!r}: that is a failed evaluation, '
                      'use plain --eval-only')
    # 1b evaluation directories
    names = [p.name for p in eval_dirs(attempt)]
    checks['1b'] = {'eval_dirs': names}
    if names and not retry:
        return None, f'condition 1b: {attempt} already has evaluation directories {names}'
    # 1c development files
    run, result = _read_json(dev / 'run.json'), _read_json(dev / 'result.json')
    checks['1c'] = {'run_json': isinstance(run, dict), 'result_json': isinstance(result, dict),
                    'cleanup_all_gone': (run or {}).get('cleanup_all_gone') if isinstance(run, dict) else None}
    if not isinstance(run, dict) or not isinstance(result, dict):
        return None, f'condition 1c: dev/run.json or dev/result.json missing or unreadable in {attempt}'
    if run.get('cleanup_all_gone') is not True:
        return None, f'condition 1c: dev/run.json cleanup_all_gone is {run.get("cleanup_all_gone")!r}, not true'
    # 1d no live process of the attempt
    pids = {}
    for f in sorted(attempt.glob('*.pid')):
        try:
            text = f.read_text().strip()
        except OSError:
            continue
        if re.fullmatch(r'\d+', text) and int(text) > 0:
            pids[f.name] = {'pid': int(text), 'alive': _pid_alive(int(text))}
    checks['1d'] = pids
    alive = {k: v['pid'] for k, v in pids.items() if v['alive']}
    if alive:
        return None, f'condition 1d: live process of the attempt: {alive}'
    # 1e key scan
    scan = run.get('key_scan_run_dir')
    hits = scan.get('hits') if isinstance(scan, dict) else None
    checks['1e'] = {'key_scan_run_dir_hits': hits}
    if not (isinstance(hits, int) and not isinstance(hits, bool) and hits == 0):
        return None, f'condition 1e: dev/run.json key_scan_run_dir.hits is {hits!r}, not 0'
    # 2a final
    final = result.get('final')
    n = final.get('n') if isinstance(final, dict) else None
    checks['2a'] = {'final': final}
    if not (isinstance(n, int) and not isinstance(n, bool)) or final.get('source') != 'explicit':
        return None, f'condition 2a: result.json final is {final!r}; needed an integer n and source explicit'
    # 2b accepted entry
    entry = next((s for s in (result.get('submissions') or []) if isinstance(s, dict) and s.get('n') == n), None)
    sha = (entry or {}).get('sha256')
    checks['2b'] = {'n': n, 'accepted': (entry or {}).get('accepted'), 'sha256': sha}
    if entry is None or entry.get('accepted') is not True or not (isinstance(sha, str) and sha):
        return None, f'condition 2b: submission #{n} in result.json is {entry!r}; needed accepted true and a sha256'
    # 2c/2d kept copy and its digest
    if (attempt / 'PRUNED.json').exists():
        checks['2d'] = {'pruned': True}
        return None, (f'condition 2d: {attempt / "PRUNED.json"} exists (local submission copies were removed by '
                      'the backup): restore the copy from the backup first')
    copy = _final_copy(dev, result)
    checks['2c'] = {'final_copy': _rel(copy)}
    if copy is None:
        return None, f'condition 2c: no kept copy of submission #{n} under {dev / "submissions"}'
    digest = tree_manifest(copy)[0]
    listed_file = copy.parent / f'{copy.name}.files.json'
    listed = (_read_json(listed_file) or {}) if listed_file.is_file() else None
    listed_sha = listed.get('sha256') if isinstance(listed, dict) else None
    checks['2d'] = {'recomputed_sha256': digest, 'registered_sha256': sha,
                    'files_json': listed_file.name if listed is not None else None, 'files_json_sha256': listed_sha}
    if digest != sha or (listed is not None and listed_sha != digest):
        return None, (f'condition 2d: digest of {copy} is {digest}; result.json has {sha}'
                      + (f', {listed_file.name} has {listed_sha!r}' if listed is not None else ''))
    # 3 kind of development error
    err = agent_container_ended(result)
    checks['3'] = {'exit_reason': result.get('exit_reason'), 'ended_by': result.get('ended_by'),
                   'result_error': result.get('error'), 'run_error': run.get('error'),
                   'run_failure': run.get('failure'), 'accepted_as': err}
    if run.get('error') or run.get('failure') or err is None:
        return None, (f'condition 3: development error is not "agent container ended" (exit_reason '
                      f'{result.get("exit_reason")!r}, error {result.get("error")!r}, run.json error '
                      f'{run.get("error")!r}, failure {run.get("failure")!r})')
    # 4 reason
    checks['4'] = {'reason_given': bool(str(reason or '').strip())}
    if not str(reason or '').strip():
        return None, 'condition 4: --reason is empty'
    return {'final_n': n, 'final_sha256': sha, 'final_copy': copy, 'development_error': err,
            'budget_used_fraction': result.get('budget_used_fraction'), 'checks': checks, 'retry': retry}, ''


def _save_before_session_error_eval(rpath: Path, attempt: Path, info: dict, reason: str,
                                    extra: dict | None = None) -> None:
    """The record as it was (byte copy, only the first time) and the marker file (``extra``: the
    ``--judge-seconds`` fields)."""
    import hashlib
    data = rpath.read_bytes()
    saved, marker = attempt / SESSION_ERROR_SAVED, attempt / SESSION_ERROR_MARKER
    if not saved.exists():
        fd, tmp = tempfile.mkstemp(prefix=f'.{saved.name}.', suffix='.tmp', dir=attempt)
        with os.fdopen(fd, 'wb') as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, saved)
    previous = _read_json(marker) if marker.is_file() else None
    out = {'utc': _utc(), 'reason': reason, 'previous_record_sha256': hashlib.sha256(saved.read_bytes()).hexdigest(),
           'previous_record_file': saved.name, 'final_n': info['final_n'], 'final_sha256': info['final_sha256'],
           'final_copy': _rel(info['final_copy']), 'development_error': info['development_error'],
           'budget_used_fraction': info['budget_used_fraction'], 'checks': info['checks'], **(extra or {})}
    if previous is not None:            # a retry after a failed override evaluation keeps the earlier marker
        out['replaced_record_sha256'] = hashlib.sha256(data).hexdigest()
        out['earlier'] = previous
    _write_atomic(marker, out)


def session_error_sentence(info: dict, reason: str, room: int) -> str:
    """The note sentence of an evaluation after a session error; only the development error text is
    clipped (never below SESSION_ERROR_MIN characters) to keep the sentence within ``room``."""
    pct = _budget_pct(info.get('budget_used_fraction'))
    reason = ' '.join(str(reason).split())
    err = ' '.join(str(info.get('development_error') or '').split())

    def build(e: str) -> str:
        return (f'{SESSION_SENTENCE_HEAD}{e}); budget used {pct}; evaluated submission #{info["final_n"]}, '
                f'the last accepted; {reason}')
    s = build(err)
    if len(s) <= room:
        return s
    return build(_clip(err, max(room - (len(s) - len(err)), SESSION_ERROR_MIN)))


def _put_session_sentence(att: dict, info: dict, reason: str, note) -> None:
    """Replace this override's sentence in ``att['note_carry']`` by one that fits next to the note
    prefixes, ``note`` and the other carried sentences."""
    head = '; '.join(x for x in (_NOTE_PREFIX[0], _NOTE_SEED[0], _NOTE_EFFORT[0]) if x)
    others = [c for c in (att.get('note_carry') or []) if not str(c).startswith(SESSION_SENTENCE_HEAD)]
    parts = [x for x in (head, note) if x] + [c for c in others if c not in str(note or '')]
    used = len('; '.join(parts)) + (2 if parts else 0)
    att['note_carry'] = [*others, session_error_sentence(info, reason, NOTE_MAX - used)]


# ---------------------------------------------------------------- --judge-seconds

def judge_eval_snapshot(args) -> tuple[dict | None, str]:
    """The snapshot of ``--commit`` for a ``--judge-seconds`` evaluation, made or reused as for a new attempt
    and preflighted; refused unless the task's :data:`JUDGE_SECONDS_SOURCE` file in it supports the override. Returns
    ``({'seconds', 'default', 'commit', 'snapshot'}, '')`` or ``(None, why)``."""
    try:
        commit = resolve_commit(args.commit)
        snapshot, _reused = ensure_snapshot(args.evidence_root, commit)
    except Exception as exc:  # noqa: BLE001
        return None, f'--judge-seconds: source snapshot of --commit {args.commit!r} failed: {exc}'
    source = JUDGE_SECONDS_SOURCE[args.task]
    src = Path(snapshot) / source
    try:
        supported = JUDGE_SECONDS_ENV in src.read_text(errors='replace')
    except OSError:
        supported = False
    if not supported:
        return None, (f'--judge-seconds: snapshot of commit {commit} ({_rel(snapshot)}) has no {JUDGE_SECONDS_ENV} '
                      f'in {source}; it would evaluate with the default limit')
    pre = preflight_snapshot(snapshot, args.task)
    if not pre.get('ok'):
        return None, f'--judge-seconds: snapshot preflight of commit {commit} failed: {pre.get("error")}'
    return {'seconds': int(args.judge_seconds), 'default': JUDGE_SECONDS_OVERRIDE[args.task][0], 'commit': commit,
            'snapshot': str(snapshot)}, ''


def judge_sentence(judge: dict, reason: str, eval_run: dict | None) -> str:
    """``judge stage limit relaxed from D s to N s for this cell only (<reason>); judge took T s`` (T from
    the evaluation's ``stage_seconds['judge']``; ``judge did not finish`` when it has none)."""
    t = ((eval_run or {}).get('stage_seconds') or {}).get('judge') if isinstance(eval_run, dict) else None
    took = (f'judge took {t:.0f} s' if isinstance(t, (int, float)) and not isinstance(t, bool)
            else 'judge did not finish')
    return (f'{JUDGE_SENTENCE_HEAD}{judge["default"]} s to {judge["seconds"]} s for this cell only '
            f'({" ".join(str(reason).split())}); {took}')


# ---------------------------------------------------------------- --rejudge-scored

_BODY_ARG = re.compile(r'--accepted-body-sha256[ =]([0-9A-Za-z]+)')
_SHA256 = re.compile(r'[0-9a-f]{64}')


def _dig(obj, *keys):
    for k in keys:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(k)
    return obj


def _bytes_atomic(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    with os.fdopen(fd, 'wb') as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def _rejudge_eval_dir(value, attempt: Path) -> Path | None:
    """``attempt/<name>`` when ``value`` (a record's or marker's ``eval_dir``, workspace-relative or absolute)
    names a real ``eval``/``eval-N`` directory directly inside ``attempt`` (not a symlink), else None."""
    if not value:
        return None
    p = Path(value)
    p = p if p.is_absolute() else WORKSPACE / p
    if p.is_symlink() or not p.is_dir() or not re.fullmatch(r'eval(-\d+)?', p.name):
        return None
    if p.resolve().parent != attempt.resolve():
        return None
    return attempt / p.name


def accepted_body_sha256_sources(orig: Path, attempt: Path) -> list[dict]:
    """Every recorded sha256 of the accepted ``bodies.json`` of the evaluation ``orig`` (read only):
    (a) the judge stage's own command line in ``judge/stages.json`` (``--accepted-body-sha256``: the value
    the original judge checked; the most direct source); (b) ``inputs.json`` ``submission_sha256
    ['bodies.json']`` (the evaluation's hash of its input copy); (c) the ``files`` list of the final
    submission's ``dev/submissions/<NN>-<mode>.files.json`` (``final.n`` of ``dev/result.json``; kept after
    the backup removed the copies)."""
    out = []
    cmd = _dig(_read_json(orig / 'judge/stages.json'), 'stages', 'judge', 'run', 'command')
    if isinstance(cmd, str):
        for v in dict.fromkeys(_BODY_ARG.findall(cmd)):
            out.append({'source': 'judge/stages.json stages.judge.run.command --accepted-body-sha256', 'sha256': v})
    v = _dig(_read_json(orig / 'inputs.json'), 'submission_sha256', 'bodies.json')
    if v is not None:
        out.append({'source': 'inputs.json submission_sha256 bodies.json', 'sha256': v})
    n = _dig(_read_json(attempt / 'dev/result.json'), 'final', 'n')
    subs = attempt / 'dev/submissions'
    if isinstance(n, int) and not isinstance(n, bool) and subs.is_dir() and not subs.is_symlink():
        lists = [p for p in sorted(subs.iterdir()) if re.fullmatch(rf'0*{n}-[^/]+\.files\.json', p.name)
                 and p.is_file() and not p.is_symlink()]
        if len(lists) == 1:
            files = _dig(_read_json(lists[0]), 'files')
            for f in files if isinstance(files, list) else []:
                if isinstance(f, dict) and f.get('path') == 'bodies.json':
                    out.append({'source': f'dev/submissions/{lists[0].name} files bodies.json',
                                'sha256': f.get('sha256')})
    return out


_SCALES_CLAUSE = re.compile(r'scales: (\S+) \(score with the frozen scales: ([^)]*)\)')


def rescaled_record_score(task: str, eval_dir: Path, run_score, rec: dict) -> tuple[dict | None, str]:
    """Condition 2 (score part): the record's score is the score of its evaluation ``eval_dir``, either as that
    evaluation's ``run.json`` reports it (exact equality, as before) or as a leaf re-scaling of exactly that
    score (``c1_scales``). Evidence read, both exact: (a) the hook's ``<eval_dir>/c1_rescale.json``
    (``c1_scales.scored_fields``): its ``schema``/``task`` match, ``total_old == run.json score``,
    ``total_new == record score``, the note's scales clause names its ``table_version`` and frozen score, and,
    when the current table has that version, ``rescale_report`` of the kept ``report.json`` gives the same
    ``total_new``; (b) no such file (``c1_scales --rescale-records`` leaves only the record's note clause): the
    clause's frozen score == ``run.json`` score, its version is the current table's, and ``rescale_report`` of
    the kept ``report.json`` gives ``total_old == run.json score`` and ``total_new == record score``.
    Returns ``({'basis': 'run.json'|'c1_rescale.json'|'rescale-records', ...}, '')`` or ``(None, why)``."""
    score = rec.get('score')
    if run_score == score:
        return {'basis': 'run.json', 'score': score}, ''
    head = (f'{eval_dir.name}/run.json score {run_score!r} is not the record score {score!r}')
    found = _SCALES_CLAUSE.findall(str(rec.get('note') or ''))
    clause = found[-1] if found else None
    try:
        clause_old = float(clause[1]) if clause else None
    except ValueError:
        clause_old = None
    from caesrbench.agentpod.tasks import c1_scales

    def recompute(version):
        table = c1_scales.load_table()
        if table['table_version'] != version:
            return None, table['table_version']
        rp = eval_dir / c1_scales.REPORT_NAME
        if rp.is_symlink() or not rp.is_file():
            raise c1_scales.RescaleError(f'{eval_dir.name}/{c1_scales.REPORT_NAME} missing')
        return c1_scales.rescale_report(task, c1_scales._load_report(rp), table), version

    f = eval_dir / c1_scales.RESULT_FILE
    if f.is_symlink() or f.exists():
        data = _read_json(f) if not f.is_symlink() and f.is_file() else None
        if not isinstance(data, dict) or data.get('schema') != c1_scales.SCHEMA or data.get('task') != task:
            return None, f'{head}; {f.name} is unreadable or not a {task} re-scaling'
        old, new, version = data.get('total_old'), data.get('total_new'), data.get('table_version')
        if old != run_score:
            return None, f'{head}; {f.name} total_old {old!r} is not the run.json score {run_score!r}'
        if new != score:
            return None, f'{head}; {f.name} total_new {new!r} is not the record score {score!r}'
        if clause is None or clause[0] != version or clause_old != run_score:
            return None, (f'{head}; the note\'s scales clause {clause!r} does not name {f.name} table_version '
                          f'{version!r} and frozen score {run_score!r}')
        try:
            out, current = recompute(version)
        except (c1_scales.RescaleError, OSError, KeyError, TypeError, ValueError) as exc:
            return None, f'{head}; re-scaling of the kept report not reproduced: {type(exc).__name__}: {exc}'
        if out is not None and out['total_new'] != new:
            return None, (f'{head}; {f.name} total_new {new!r} is not the re-scaled total {out["total_new"]!r} of '
                          f'the kept report under {version}')
        return {'basis': f.name, 'score': score, 'total_old': old, 'table_version': version,
                'recomputed': out is not None}, ''
    if clause is None:
        return None, f'{head}; no re-scaling evidence ({f.name} absent, no scales clause in the note)'
    if clause_old != run_score:
        return None, (f'{head}; the note\'s scales clause names frozen score {clause[1]}, not the run.json '
                      f'score {run_score!r}')
    try:
        out, current = recompute(clause[0])
    except (c1_scales.RescaleError, OSError, KeyError, TypeError, ValueError) as exc:
        return None, f'{head}; re-scaling of the kept report not reproduced: {type(exc).__name__}: {exc}'
    if out is None:
        return None, (f'{head}; the note\'s scales clause names table {clause[0]}, the current table is {current}: '
                      'the re-scaled total cannot be recomputed')
    if out['total_old'] != run_score or out['total_new'] != score:
        return None, (f'{head}; re-scaling the kept report under {clause[0]} gives {out["total_old"]!r} -> '
                      f'{out["total_new"]!r}')
    return {'basis': 'rescale-records', 'score': score, 'total_old': run_score, 'table_version': clause[0],
            'recomputed': True}, ''


def _rejudge_checks(args, rpath: Path, cell: Path) -> tuple[dict | None, str]:
    """Conditions 1-5 of ``--rejudge-scored`` (read only). Returns ``(info, '')`` or ``(None, why)``."""
    checks: dict = {}
    nums = _attempt_numbers(cell)
    last = nums[-1] if nums else None
    # 1 record, attempt, evaluation directory
    if not rpath.is_file():
        return None, f'condition 1: no record at {rpath}'
    raw = rpath.read_bytes()
    try:
        cur = json.loads(raw)
    except ValueError:
        cur = None
    if not isinstance(cur, dict):
        return None, f'condition 1: record {rpath} is not readable JSON'
    checks['1'] = {'record': _rel(rpath), 'status': cur.get('status'), 'attempt': cur.get('attempt'),
                   'last_attempt': last, 'eval_dir': cur.get('eval_dir')}
    if cur.get('status') != 'scored' or last is None or cur.get('attempt') != last:
        return None, (f'condition 1: record {rpath} has status {cur.get("status")!r} and attempt '
                      f'{cur.get("attempt")!r}; needed scored of the last attempt ({last})')
    attempt = cell / f'attempt-{last}'
    att = _read_json(attempt / 'attempt.json')
    if not isinstance(att, dict):
        return None, f'condition 1: {attempt / "attempt.json"} is missing or unreadable'
    rec_eval = _rejudge_eval_dir(cur.get('eval_dir'), attempt)
    if rec_eval is None:
        return None, (f'condition 1: record eval_dir {cur.get("eval_dir")!r} is not an existing evaluation '
                      f'directory inside {attempt}')
    # 5 an earlier re-judging: the original evaluation is the one its first marker recorded
    marker_p, saved_p = attempt / REJUDGE_MARKER, attempt / REJUDGE_SAVED
    marker = None
    if marker_p.exists():
        marker = _read_json(marker_p)
        if not isinstance(marker, dict) or not saved_p.is_file() or saved_p.is_symlink():
            return None, f'condition 5: {marker_p} is unreadable or {saved_p.name} is missing'
        orig = _rejudge_eval_dir(marker.get('original_eval_dir'), attempt)
        if orig is None:
            return None, (f'condition 5: original_eval_dir {marker.get("original_eval_dir")!r} of {marker_p.name} '
                          f'is not an evaluation directory inside {attempt}')
        allowed = {orig.name} | {o.get('eval') for o in (att.get('eval_overrides') or [])
                                 if isinstance(o, dict) and o.get('rejudge')}
        if rec_eval.name not in allowed:
            return None, (f'condition 5: record eval_dir {rec_eval.name} is neither the original evaluation '
                          f'{orig.name} nor a re-judging of attempt.json eval_overrides')
    else:
        if saved_p.exists() and saved_p.read_bytes() != raw:
            return None, f'condition 5: {saved_p} exists without {marker_p.name} and differs from the record'
        orig = rec_eval
    checks['5'] = {'earlier_rejudge': marker is not None, 'original_eval_dir': orig.name,
                   'record_eval_dir': rec_eval.name}
    # 2 no live process, no unfinished evaluation, the evaluation(s) ended cleanly
    pids = {}
    for f in sorted(attempt.glob('*.pid')):
        try:
            text = f.read_text().strip()
        except OSError:
            continue
        if re.fullmatch(r'\d+', text) and int(text) > 0:
            pids[f.name] = {'pid': int(text), 'alive': _pid_alive(int(text))}
    alive = {k: v['pid'] for k, v in pids.items() if v['alive']}
    stale = stale_eval_dir(attempt)
    # an unfinished re-judging (its controller was killed): recovered by rejudge_scored, never by guessing
    rejudged = {o.get('eval') for o in (att.get('eval_overrides') or []) if isinstance(o, dict) and o.get('rejudge')}
    interrupted = stale if stale is not None and marker is not None and stale.name in rejudged else None
    runs = {d.name: _read_json(d / 'run.json') for d in dict.fromkeys([orig, rec_eval])}
    checks['2'] = {'pids': pids, 'stale_eval_dir': stale.name if stale else None,
                   'interrupted_rejudge': interrupted.name if interrupted else None,
                   'eval_runs': {k: {x: (v or {}).get(x) for x in ('status', 'ok', 'cleanup_all_gone', 'score')}
                                 for k, v in runs.items()}}
    if alive:
        return None, f'condition 2: live process of the attempt: {alive}'
    if stale is not None and interrupted is None:
        return None, f'condition 2: {stale} is an unfinished evaluation (Pods were started, no result)'
    for name, ev in runs.items():
        if not isinstance(ev, dict) or ev.get('status') != 'evaluated' or ev.get('ok') is not True \
                or ev.get('cleanup_all_gone') is not True:
            return None, (f'condition 2: {name}/run.json has status {(ev or {}).get("status")!r}, ok '
                          f'{(ev or {}).get("ok")!r}, cleanup_all_gone {(ev or {}).get("cleanup_all_gone")!r}; '
                          'needed evaluated, true, true')
    rescaled, why = rescaled_record_score(args.task, rec_eval, runs[rec_eval.name].get('score'), cur)
    checks['2']['record_score_basis'] = rescaled
    if rescaled is None:
        return None, f'condition 2: {why}'
    # 3 kept build output of the original evaluation and the accepted bodies.json hash
    build, p = orig / REJUDGE_BUILD_RESULTS, orig
    for part in REJUDGE_BUILD_RESULTS.split('/'):
        p = p / part
        if p.is_symlink() or not p.is_dir():
            return None, f'condition 3: {p} is missing, not a directory or a symlink'
    cap = build / 'capture.json'
    sources = accepted_body_sha256_sources(orig, attempt)
    values = sorted({str(s['sha256']) for s in sources})
    checks['3'] = {'build_results': _rel(build), 'capture_json': cap.is_file() and not cap.is_symlink(),
                   'accepted_body_sha256_sources': sources}
    if cap.is_symlink() or not cap.is_file():
        return None, f'condition 3: {cap} is missing, not a regular file or a symlink'
    if not sources:
        return None, (f'condition 3: no recorded sha256 of the accepted bodies.json (judge/stages.json, inputs.json '
                      f'of {orig.name}, final submission .files.json)')
    if len(values) != 1 or not _SHA256.fullmatch(values[0]):
        return None, f'condition 3: recorded sha256 values of the accepted bodies.json disagree or are malformed: {sources}'
    # 4 reason (the commit and its snapshot: rejudge_eval_snapshot)
    checks['4'] = {'reason_given': bool(str(args.reason or '').strip()), 'commit': args.commit,
                   'judge_patch': judge_patch_of(args), 'judge_patch_option': args.judge_patch}
    if not str(args.reason or '').strip():
        return None, 'condition 4: --reason is empty'
    return {'attempt': attempt, 'att': att, 'cur': cur, 'raw': raw, 'orig': orig, 'rec_eval': rec_eval,
            'build': build, 'body_sha256': values[0], 'sources': sources, 'checks': checks,
            'interrupted': interrupted}, ''


def rejudge_eval_snapshot(args) -> tuple[dict | None, str]:
    """The snapshot of ``--commit`` for ``--rejudge-scored`` (made or reused as for a new attempt and
    preflighted); refused unless its ``tasks/d1.py`` names the re-judge variable (and the patch variable
    when ``--judge-patch`` is given). Returns ``({'commit', 'snapshot'}, '')`` or ``(None, why)``."""
    try:
        commit = resolve_commit(args.commit)
        snapshot, _reused = ensure_snapshot(args.evidence_root, commit)
    except Exception as exc:  # noqa: BLE001
        return None, f'condition 4: source snapshot of --commit {args.commit!r} failed: {exc}'
    try:
        text = (Path(snapshot) / REJUDGE_SOURCE).read_text(errors='replace')
    except OSError:
        text = ''
    patch = judge_patch_of(args)
    missing = [m for m in (REJUDGE_BUILD_ENV, *([JUDGE_PATCH_ENV] if patch else ())) if m not in text]
    if missing:
        return None, (f'condition 4: snapshot of commit {commit} ({_rel(snapshot)}) has no {", ".join(missing)} in '
                      f'{REJUDGE_SOURCE}')
    why = judge_patch_snapshot_problem(snapshot, patch)
    if why:
        return None, f'condition 4: snapshot of commit {commit}: {why}'
    pre = preflight_snapshot(snapshot, args.task)
    if not pre.get('ok'):
        return None, f'condition 4: snapshot preflight of commit {commit} failed: {pre.get("error")}'
    return {'commit': commit, 'snapshot': Path(snapshot)}, ''


def rejudge_sentence(patch, previous_score, commit: str, reason: str) -> str:
    score = (f'{previous_score:.4f}' if isinstance(previous_score, (int, float))
             and not isinstance(previous_score, bool) else 'unknown')
    return (f'{REJUDGE_SENTENCE_HEAD}{"judge patch " + patch if patch else "no patch"}; previous score {score}; '
            f'evaluation commit {commit[:8]}); {" ".join(str(reason).split())}')


def _strip_rejudge_sentence(note, att: dict) -> str:
    """``note`` without an earlier re-judge sentence (the carried one, and anything from the sentence head on:
    the re-judge sentence is always the last part of a note)."""
    t = str(note or '')
    for s in (att.get('note_carry') or []):
        if str(s).startswith(REJUDGE_SENTENCE_HEAD):
            t = t.replace('; ' + str(s), '').replace(str(s), '')
    i = t.find(REJUDGE_SENTENCE_HEAD)
    if i >= 0:
        t = t[:i]
    return t.rstrip('; ').strip()


def rejudge_scored(args, rpath: Path, cell: Path) -> tuple[dict | None, int]:
    """``--eval-only --rejudge-scored`` (the cell lock is held); see the module text."""
    import hashlib
    info, why = _rejudge_checks(args, rpath, cell)
    snap = None
    if info is not None:
        snap, why = rejudge_eval_snapshot(args)
    if info is None or snap is None:
        print(f'usage error: --rejudge-scored refused, {" ".join(why.split())}; nothing done', file=sys.stderr)
        return None, EXIT_USAGE
    attempt, att, cur, raw = info['attempt'], info['att'], info['cur'], info['raw']
    build, patch = info['build'], judge_patch_of(args)
    _NOTE_PREFIX[0] = _NOTE_SEED[0] = _NOTE_EFFORT[0] = ''     # the note is built from the previous record's
    saved, marker_p = attempt / REJUDGE_SAVED, attempt / REJUDGE_MARKER
    recovered = None
    if info.get('interrupted') is not None:
        # An earlier re-judging whose controller was killed. We hold the cell lock (that controller and every
        # child that inherited the lock are gone) and no *.pid of the attempt is alive (condition 2); its
        # Pods/volumes are deleted by UID and confirmed gone as --recover-stale does; the directory is kept.
        stale = info['interrupted']
        report, evidence = clean_stale_eval(attempt, att, stale)
        if not report['all_gone']:
            print(f'--rejudge-scored refused: {stale.name} is an interrupted re-judging whose Pods/volumes could not '
                  f'all be confirmed deleted by UID (see {evidence}); the record {rpath} and {stale.name} are left as '
                  'they are', file=sys.stderr)
            return None, EXIT_RECOVER_INCOMPLETE
        _write_atomic(stale / ABANDONED, {
            'abandoned_utc': _utc(), 'evidence': evidence.name,
            'reason': 'interrupted --rejudge-scored: its controller was gone (cell lock free, no live pid of the '
                      'attempt); its Pods and volumes were deleted by UID and confirmed gone; the next re-judging '
                      'uses a new directory'})
        recovered = {'eval': stale.name, 'evidence': evidence.name, 'utc': _utc()}
        _log(f'--rejudge-scored: interrupted re-judging {stale.name} cleaned by UID and marked {ABANDONED}')
        again = stale_eval_dir(attempt)
        if again is not None:
            print(f'usage error: --rejudge-scored refused, condition 2: {again} is an unfinished evaluation (Pods '
                  'were started, no result); nothing else done', file=sys.stderr)
            return None, EXIT_USAGE
    if not saved.exists():                  # first call only: the record before any re-judging
        _bytes_atomic(saved, raw)
    original = _read_json(saved) or {}
    reason = ' '.join(args.reason.split())
    previous = _read_json(marker_p) if marker_p.is_file() else None
    marker = {'utc': _utc(), 'reason': reason, 'previous_record_file': saved.name,
              'previous_record_sha256': hashlib.sha256(saved.read_bytes()).hexdigest(),
              'previous_score': original.get('score'), 'replaced_record_sha256': hashlib.sha256(raw).hexdigest(),
              'replaced_score': cur.get('score'), 'replaced_eval_dir': info['rec_eval'].name,
              'original_eval_dir': _rel(info['orig']), 'build_results': _rel(build),
              'accepted_body_sha256': info['body_sha256'], 'accepted_body_sha256_sources': info['sources'],
              'evaluation_commit': snap['commit'], 'evaluation_snapshot': _rel(snap['snapshot']),
              'attempt_snapshot_commit': att.get('commit'), 'judge_patch': patch,
              'judge_patch_source': ('disabled' if args.judge_patch == JUDGE_PATCH_NONE else
                                     'option' if args.judge_patch else 'default'),
              'controller_node': args.node, 'checks': info['checks']}
    if recovered is not None:
        marker['recovered_interrupted'] = recovered
    if previous is not None:
        marker['earlier'] = previous
    _write_atomic(marker_p, marker)
    env = {REJUDGE_BUILD_ENV: str(build), REJUDGE_BODY_ENV: info['body_sha256']}     # + the patch (_evaluate)
    att.setdefault('order_ids', {})
    new, _code = _evaluate(args, attempt, {k: cur.get(k) for k in FIELDS}, rpath, build, snap['snapshot'], att,
                           rejudge={'snapshot': snap['snapshot'], 'commit': snap['commit'], 'judge_patch': patch,
                                    'env': env})
    name = Path(new['eval_dir']).name
    ev = _read_json(attempt / name / 'run.json')
    got_rejudge, got_patch = (ev or {}).get('rejudge'), (ev or {}).get('judge_patch')
    got_patch_name = got_patch.get('name') if isinstance(got_patch, dict) else got_patch
    confirmed = bool(got_rejudge) and (got_patch_name == patch if patch else not got_patch)
    if new['status'] not in ('scored', 'invalid_submission') or not confirmed:
        why = (new.get('note') if new['status'] not in ('scored', 'invalid_submission') else
               f'evaluation {name} ended {new["status"]} but its run.json reports rejudge={got_rejudge!r}, '
               f'judge_patch={got_patch!r} (requested {patch!r})')
        if not rpath.is_file() or rpath.read_bytes() != raw:
            _bytes_atomic(rpath, raw)
        marker['last_failure'] = {'utc': _utc(), 'eval': name, 'status': (ev or {}).get('status'),
                                  'ok': (ev or {}).get('ok'), 'cleanup_all_gone': (ev or {}).get('cleanup_all_gone'),
                                  'rejudge_reported': got_rejudge, 'judge_patch_reported': got_patch, 'why': why}
        _write_atomic(marker_p, marker)
        print(f'--rejudge-scored: re-judging in {name} failed ({" ".join(str(why).split())}); the record {rpath} '
              'is unchanged; the same command may be run again', file=sys.stderr)
        return cur, EXIT_INFRA
    sentence = rejudge_sentence(patch, original.get('score'), snap['commit'], reason)
    base = _strip_patch_sentences(_strip_rejudge_sentence(cur.get('note'), att), args.task)
    from caesrbench.agentpod.tasks import c1_scales     # the new evaluation's scales clause replaces an earlier one
    base = c1_scales.carry_clause(base, new.get('note') if new['status'] == 'scored' else None)
    extra = (_strip_patch_sentences(new.get('note'), args.task) if new['status'] == 'invalid_submission'
             else None)
    psent = judge_patch_sentence(args.task, patch)      # the re-judge sentence stays the last part
    att['note_carry'] = [*(c for c in (att.get('note_carry') or []) if not str(c).startswith(REJUDGE_SENTENCE_HEAD)),
                         sentence]
    _write_atomic(attempt / 'attempt.json', att)
    rec = {k: cur.get(k) for k in FIELDS}
    rec.update(status=new['status'], score=new.get('score'), eval_dir=new['eval_dir'],
               rule_score=new.get('rule_score') if new['status'] == 'invalid_submission' else None,
               note='; '.join(x for x in (base, extra, psent, sentence) if x))
    rec = write_record(rpath, rec)
    marker['result'] = {'utc': _utc(), 'eval': name, 'status': rec['status'], 'score': rec.get('score'),
                        'rule_score': rec.get('rule_score')}
    _write_atomic(marker_p, marker)
    return rec, EXIT_SCORED


def _set_note_prefix(args) -> None:
    cell = f'(budget_seconds {args.budget} is the cell)'
    if _is_fake(args):
        _NOTE_PREFIX[0] = (f'dry run: agent fake, development seconds {args.dev_seconds or args.budget} {cell}'
                           '; effort/model check skipped (fake agent)')
    elif args.dev_seconds is not None:      # a real model with a diagnostic agent time (phase-two checks)
        _NOTE_PREFIX[0] = f'diagnostic run: development seconds {args.dev_seconds} {cell}'
    else:
        _NOTE_PREFIX[0] = ''


def run_cell(argv=None) -> tuple[dict | None, int]:
    if not _CHECKER_MOD:
        _CHECKER_MOD.append(load_checker())
    try:
        args = _parser().parse_args(argv)
        _check_args(args)
    except UsageError as exc:
        print(f'usage error: {exc}', file=sys.stderr)
        return None, EXIT_USAGE
    for name in ('script', 'records_root', 'evidence_root'):
        if getattr(args, name) is not None:
            setattr(args, name, Path(getattr(args, name)).resolve())
    args.fake_file = [Path(f).resolve() for f in args.fake_file]
    _set_note_prefix(args)
    cell = _cell_dir(args)
    rpath = record_path(args.records_root, args.budget, args.task, args.model_slug)

    if args.plan_only:
        phase = 'dev' if args.dev_only else 'eval' if args.eval_only else 'all'
        plan = plan_for(args.task, args.budget, args.model_slug, phase)
        print(f'{args.task} {args.model_slug} {args.budget}s phase {phase}: development {plan["dev"]["pods"]} Pods / '
              f'{plan["dev"]["gpus"]} GPUs; evaluation peak {plan["eval"]["pods_peak"]} Pod / '
              f'{plan["eval"]["gpus_peak"]} GPUs, ~{plan["eval"]["typical_seconds"]} s typical, '
              f'{plan["eval"]["worst_seconds"]} s worst')
        cur = (_read_json(rpath) or {}) if rpath.is_file() else {}
        existing = cur.get('status')
        plan['existing_status'] = existing
        held = (lock_held_elsewhere(lock_path(args.budget, args.task, args.model_slug))
                if existing == 'in_progress' or _eval_state(cur) else None)
        plan['owner_alive'] = held if existing == 'in_progress' else None
        plan['stale_eval'] = (stale_eval_dir(cell / f'attempt-{cur.get("attempt")}') is not None
                              if _eval_state(cur) and held is False else None)
        print('WB_PLAN=' + json.dumps(plan, sort_keys=False))
        blocks = EXISTING_BLOCKS if phase != 'eval' else EXISTING_BLOCKS_EVAL
        if args.rejudge_scored:             # a scored record is what --rejudge-scored needs
            blocks = tuple(b for b in blocks if b != 'scored')
        return None, (EXIT_EXISTS if existing in blocks else EXIT_OK)

    if args.recover_stale:
        try:
            return recover_stale(args, rpath, cell)
        finally:
            _release_lock()
    fd = _try_lock(lock_path(args.budget, args.task, args.model_slug))
    if fd is None:
        existing = (_read_json(rpath) or {}).get('status') if rpath.is_file() else None
        if args.eval_only and args.rejudge_scored:
            print(f'refused: cell is locked by a live process ({lock_path(args.budget, args.task, args.model_slug)}; '
                  'an earlier --rejudge-scored or its evaluation may still be running); nothing done', file=sys.stderr)
            return None, EXIT_USAGE
        if existing in EXISTING_BLOCKS:
            print(f'not run: {rpath} already has a record with status {existing!r} (cell locked)', file=sys.stderr)
            return None, EXIT_EXISTS
        print(f'refused: cell is locked by a live process ({lock_path(args.budget, args.task, args.model_slug)})',
              file=sys.stderr)
        return None, EXIT_USAGE
    _CELL_LOCK[0] = fd
    try:
        return _run_locked(args, rpath, cell)
    finally:
        _release_lock()


def _run_locked(args, rpath: Path, cell: Path) -> tuple[dict | None, int]:
    if args.eval_only and args.rejudge_scored:
        return rejudge_scored(args, rpath, cell)
    if args.eval_only:
        nums = _attempt_numbers(cell)
        if not nums:
            print(f'usage error: --eval-only: no attempt under {cell}', file=sys.stderr)
            return None, EXIT_USAGE
        attempt = cell / f'attempt-{nums[-1]}'
        att = _read_json(attempt / 'attempt.json')
        if not att or not att.get('snapshot') or not Path(att['snapshot']).is_dir():
            print(f'usage error: --eval-only: {attempt} has no usable attempt.json/snapshot', file=sys.stderr)
            return None, EXIT_USAGE
        cur = _read_json(rpath) or {}
        if cur.get('status') in EXISTING_BLOCKS_EVAL:
            print(f'not run: {rpath} already has a record with status {cur.get("status")!r}', file=sys.stderr)
            return None, EXIT_EXISTS
        override = bool(args.eval_accepted_after_session_error)
        if override:            # conditions 1-4 replace the "pending" requirement (nothing written on refusal)
            info, why = _session_error_checks(rpath, cur, nums[-1], attempt, args.reason)
            if info is None:
                print(f'usage error: --eval-accepted-after-session-error refused, {why}; nothing done',
                      file=sys.stderr)
                return None, EXIT_USAGE
        pending = cur.get('status') == 'submitted_eval_pending' or (
            cur.get('status') == 'infra_error' and cur.get('eval_dir'))
        if not override and (cur.get('attempt') != nums[-1] or not pending):
            print(f'usage error: --eval-only: record {rpath} (status {cur.get("status")!r}, attempt '
                  f'{cur.get("attempt")!r}) is not a submitted_eval_pending (or evaluation infra_error) record of '
                  f'attempt-{nums[-1]}', file=sys.stderr)
            return None, EXIT_USAGE
        stale = stale_eval_dir(attempt)
        if stale is not None:
            print(f'refused: {stale} is an unfinished evaluation (Pods were started, no result): run --recover-stale '
                  'for this cell first; nothing done', file=sys.stderr)
            return None, EXIT_USAGE
        why = judge_patch_snapshot_problem(att['snapshot'], judge_patch_of(args))
        if why:
            print(f'usage error: --eval-only refused, {why}; nothing done', file=sys.stderr)
            return None, EXIT_USAGE
        judge = None
        if override and args.judge_seconds is not None:     # snapshot of --commit (nothing else written)
            judge, why = judge_eval_snapshot(args)
            if judge is None:
                print(f'usage error: {why}; nothing done', file=sys.stderr)
                return None, EXIT_USAGE
        if override:            # the effort/model check runs in _after_dev (development ended before it)
            reason = ' '.join(args.reason.split())
            extra = None if judge is None else {
                'judge_seconds': {'default': judge['default'], 'used': judge['seconds']},
                'evaluation_commit': judge['commit'], 'evaluation_snapshot': _rel(judge['snapshot']),
                'attempt_snapshot_commit': att.get('commit')}
            _save_before_session_error_eval(rpath, attempt, info, reason, extra=extra)
            _put_session_sentence(att, info, reason, None)      # provisional; refitted after the evaluation
        chk = _read_json(attempt / 'effort_check.json')
        if not override and (att.get('args') or {}).get('agent') != 'fake' and (chk or {}).get('status') not in (
                'confirmed', 'unconfirmed'):
            print(f'usage error: --eval-only: effort/model check of {attempt} failed or missing: '
                  f'{(chk or {}).get("reason")}', file=sys.stderr)
            return None, EXIT_USAGE
        args.dev_only = False
        for k in ('display_name', 'model_id', 'cli', 'cli_version', 'effort', 'model', 'dev_seconds', 'node',
                  'agent'):
            if getattr(args, k) is None:
                setattr(args, k, (att.get('args') or {}).get(k))
        _set_note_prefix(args)
        snapshot = Path(att['snapshot'])
        rec = {'task': args.task, 'model_slug': args.model_slug, 'budget_seconds': args.budget,
               'attempt': nums[-1], 'commit': att.get('commit'), 'node': args.node, 'run_dir': _rel(attempt / 'dev'),
               'started_utc': att.get('started_utc')}
        n_overrides = len(att.get('eval_overrides') or [])
        rec, code, final_copy = _after_dev(args, attempt, rec, rpath, snapshot, att, accept_session_error=override,
                                           judge=judge)
        if (attempt / 'dev').is_dir():
            write_cuda_seed(attempt)
        if override:
            launched = (att.get('eval_overrides') or [])[n_overrides:]
            jsent = None
            if judge is not None and launched:      # this call ran the relaxed evaluation
                jsent = judge_sentence(judge, args.judge_reason,
                                       _read_json(attempt / launched[-1]['eval'] / 'run.json'))
                att['note_carry'] = [*(c for c in (att.get('note_carry') or [])
                                       if not str(c).startswith(JUDGE_SENTENCE_HEAD)), jsent]
            _put_session_sentence(att, info, reason, rec.get('note'))   # its room counts the judge sentence
            if jsent is not None:                   # the judge sentence comes after the session sentence
                att['note_carry'] = [*(c for c in att['note_carry'] if c != jsent), jsent]
            _write_atomic(attempt / 'attempt.json', att)
        _apply_note_carry(att, rec)
        rec = write_record(rpath, rec)
        write_cleanup_plan(attempt, final_copy=final_copy, snapshot=snapshot)
        return rec, code

    existing = (_read_json(rpath) or {}).get('status') if rpath.is_file() else None
    if existing in EXISTING_BLOCKS:
        print(f'not run: {rpath} already has a record with status {existing!r}', file=sys.stderr)
        return None, EXIT_EXISTS
    n, attempt = _new_attempt(cell)
    started = _utc()
    order = _order_id(args.task)
    att = {'attempt': n, 'started_utc': started, 'commit_requested': args.commit, 'commit': None, 'snapshot': None,
           'order_ids': {'dev': order}, 'records_path': str(rpath),
           'args': {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(args).items()
                    if k not in ('fake_file', 'eval_accepted_after_session_error', 'reason', 'judge_seconds',
                                 'judge_reason', 'rejudge_scored', 'judge_patch', 'evidence_root_given')}
           | {'fake_file': [str(f) for f in args.fake_file]}}
    _write_atomic(attempt / 'attempt.json', att)
    (attempt / 'order_id').write_text(order + '\n')
    rec = {'task': args.task, 'model_slug': args.model_slug, 'budget_seconds': args.budget, 'attempt': n,
           'commit': args.commit, 'node': args.node, 'run_dir': _rel(attempt / 'dev'), 'eval_dir': None,
           'started_utc': started,
           **_agent_fields(args, None, None)}
    snapshot = None
    try:
        commit = resolve_commit(args.commit)
        rec['commit'] = commit
        # snapshots (<evidence-root>/src/<commit>) hold code only and stay shared between passes
        if args.overlay_workspace:
            snapshot, reused, overlay = ensure_overlay_snapshot(args.evidence_root, commit)
        else:
            (snapshot, reused), overlay = ensure_snapshot(args.evidence_root, commit), []
    except Exception as exc:  # noqa: BLE001
        rec.update(status='infra_error', score=None, note=_short(f'source snapshot failed: {exc}'))
        rec = write_record(rpath, rec)
        write_cleanup_plan(attempt, final_copy=None, snapshot=None)
        return rec, EXIT_INFRA
    att.update(commit=commit, snapshot=str(snapshot), snapshot_reused=reused)
    pre = preflight_snapshot(snapshot, args.task)
    att['preflight'] = pre
    if not pre.get('ok'):
        att['refused'] = f'before starting anything: snapshot preflight failed: {pre.get("error")}'
        _write_atomic(attempt / 'attempt.json', att)
        print(f'usage error: {att["refused"]} (snapshot {snapshot}); no record written', file=sys.stderr)
        return None, EXIT_USAGE
    why = judge_patch_snapshot_problem(snapshot, judge_patch_of(args))
    if why:                 # the evaluation would run from this snapshot: refuse before the session
        att['refused'] = f'before starting anything: {why}'
        _write_atomic(attempt / 'attempt.json', att)
        print(f'usage error: {att["refused"]}; no record written', file=sys.stderr)
        return None, EXIT_USAGE
    entry = resolve_entry(snapshot, args.model_slug)
    if 'error' in entry:
        if not _is_fake(args):
            att['refused'] = f'before starting anything: {entry["error"]}'
            _write_atomic(attempt / 'attempt.json', att)
            print(f'usage error: {att["refused"]} (commit {commit[:12]}); no record written', file=sys.stderr)
            return None, EXIT_USAGE
        entry = None
    elif args.agent not in (None, 'fake', entry['route']) or (
            not _is_fake(args) and args.model not in (None, entry['model'])):
        att['refused'] = f'--agent/--model do not match routes.MODELS[{args.model_slug!r}] = {entry}'
        _write_atomic(attempt / 'attempt.json', att)
        print(f'usage error: {att["refused"]}; no record written', file=sys.stderr)
        return None, EXIT_USAGE
    att['model_entry'] = entry
    rec.update(_agent_fields(args, None, entry))
    _write_atomic(attempt / 'attempt.json', att)
    _write_atomic(attempt / 'source.json', {
        'commit': commit, 'snapshot': str(snapshot), 'reused': reused, 'paths': list(SNAPSHOT_PATHS),
        'made_by': (f'git archive {commit} {" ".join(SNAPSHOT_PATHS)}'
                    + (' plus workspace overlay of the files below' if overlay else ' (clean, no overlay)')),
        'overlay': overlay})
    rec.update(status='in_progress', score=None, note=None)
    rec = write_record(rpath, rec)

    argv_dev = [sys.executable, '-m', 'caesrbench.agentpod.run', '--task', args.task]
    if _is_fake(args):
        argv_dev += ['--agent', 'fake']
    else:
        argv_dev += ['--model-slug', args.model_slug, '--effort', args.effort or DEFAULT_EFFORT]
    if args.script:
        argv_dev += ['--script', str(args.script)]
    for f in args.fake_file:
        argv_dev += ['--fake-file', str(f)]
    argv_dev += ['--seconds', str(args.dev_seconds or args.budget), '--run-dir', str(attempt / 'dev'), '--order-id', order]
    att['dev_argv'] = argv_dev
    _write_atomic(attempt / 'attempt.json', att)
    _log(f'development: attempt-{n} order {order} snapshot {commit[:12]}')
    _launch(argv_dev, cwd=snapshot, env=_entry_env(snapshot), out_path=attempt / 'dev.out',
            pid_path=attempt / 'dev.pid')
    rec, code, final_copy = _after_dev(args, attempt, rec, rpath, snapshot, att)
    if (attempt / 'dev').is_dir():
        write_cuda_seed(attempt)
    _apply_note_carry(att, rec)         # a new attempt carries only the OOM sentence (none otherwise)
    rec = write_record(rpath, rec)
    write_cleanup_plan(attempt, final_copy=final_copy, snapshot=snapshot)
    return rec, code


def main(argv=None) -> int:
    rec, code = run_cell(argv)
    if rec is not None:
        print(json.dumps(rec, sort_keys=False, default=str))
    return code


if __name__ == '__main__':
    sys.exit(main())
