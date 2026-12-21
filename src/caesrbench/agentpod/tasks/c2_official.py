"""One command for an official C2 run: development, effort check, evaluation of the final submission, record.

    PYTHONPATH=src python3 -B -m caesrbench.agentpod.tasks.c2_official --task D6.4 --model-slug <slug> \\
        --budget 1800|3600 [--effort high] [--agent <route>] [--records-root DIR] [--work-dir DIR] \\
        [--commit REV] [--allow-dirty-snapshot] [--cases a,b] [--parallel-cases N] [--rerun] [--cleanup] \\
        [--dev-only | --eval-only --attempt N] [--plan-only] [--recover-stale] [--rebuild-record --attempt N] \\
        [--cleanup --attempt N] [--eval-only --attempt N --eval-accepted-after-session-error --reason TEXT] \\
        [--add-note TEXT --attempt N] [--eval-only --attempt N --reevaluate-scored --reason TEXT --commit C] \\
        [--eval-only --attempt N --eval-with-commit --reason TEXT --commit C]
    dry run:  --model-slug dryrun-fake --agent fake --script S [--fake-file F ...] [--seconds N] \\
              --records-root results/records-dryrun

1. Model and effort: ``--model-slug`` is one of ``routes.MODELS`` (model id, CLI and display name come from that
   table of the source snapshot) or ``dryrun-fake`` (fake agent only). ``--effort`` (default ``high``) is passed
   to ``caesrbench.agentpod.run``; the public ``routes.check_effort`` validates it before anything is created.
   A record whose requested effort is not ``high`` is written only under a ``records-dryrun`` root.
2. After a real agent's development run, ``conformance.observed_model_effort`` (from the snapshot) is called and
   its dict saved unchanged as ``<attempt>/effort_check.json``; ``confirmed`` -> evaluate (effort = value read),
   ``unconfirmed`` -> evaluate (effort = the requested one, note ``effort not read back: ...``), ``mismatch`` ->
   no evaluation, status ``error`` (:func:`effort_decision`).
3. Phases: full run, ``--dev-only`` (record stays ``submitted_eval_pending``), ``--eval-only --attempt N``.
   ``--parallel-cases N`` sets ``CAESRBENCH_C2_PARALLEL_CASES`` for the evaluation child only (default per task:
   :data:`DEFAULT_PARALLEL`). The total comes from ``<eval dir>/evaluation_result.json``, cross-checked with the
   evaluation's ``run.json`` (a difference -> ``infra_error``). An evaluation whose gate or evaluation Pod could not
   start or disappeared while loading (``run.json`` without case results, its ``error`` naming such a Pod failure,
   :func:`_infra_evaluation_error`) is ``infra_error`` too, so ``--eval-only`` and
   ``--eval-with-commit`` accept it. D5.1-D5.5, D4.1-D4.5: the record's score is then recomputed
   at the per-group metric scales of ``c2_scales`` (:func:`rescaled_outcome`; old-scale score in the note,
   ``<eval dir>/rescale.json``).
4. ``--plan-only`` prints one human line and one ``WB_PLAN=<JSON>`` line; creates nothing.
5. One ``flock`` per cell (``.cache/harbor/agentpod/official-locks/<budget>/<task>/<slug>.lock``), held from start
   to exit and inherited by every child process. ``--recover-stale`` cleans a dead attempt by UID.
6. ``--cleanup`` deletes the four kinds of reproducible bulk of a ``scored``/``invalid_submission`` attempt after
   writing ``<attempt>/cleanup_manifest.json``.

7. Hand-over: the command started from the work tree takes the cell lock, then (except
   ``--plan-only``) builds/reuses the source snapshot exactly as a run does and REPLACES ITSELF (``os.execve``,
   same pid, same stdin/stdout/stderr, the lock fd kept open across the exec) with
   ``python3 -B -m caesrbench.agentpod.tasks.c2_official <same argv>`` under ``PYTHONPATH=<snapshot>/src``. The
   environment variable :data:`HANDOVER_ENV` (JSON: pid, workspace root, snapshot dir, commit, ``COMMIT`` stamp,
   lock path and fd) tells that second stage to adopt the lock and the snapshot instead of building one or handing
   over again; it is removed from the environment before any child starts. Snapshot used: ``--commit`` for runs,
   ``--dev-only``, ``--rebuild-record``, ``--recover-stale``, ``--cleanup``; for ``--eval-only`` the attempt's own
   snapshot (an explicit ``--commit`` there is a usage error, exit 2, unless ``--reevaluate-scored`` or
   ``--eval-with-commit`` is given, section 13; an attempt whose snapshot predates the hand-over is evaluated
   by the work-tree command and the note says so). A ``--commit`` whose snapshot predates the hand-over is refused
   (exit 2). Each phase in ``attempt.json`` carries ``command`` (where the command itself ran) and the record note
   states it.

8. ``--eval-only --attempt N --eval-accepted-after-session-error --reason TEXT`` (off by default; the C2 port of the same switch of ``c1_official``): evaluate the last
   accepted submission of a development session that ended with an error because the agent's own container
   stopped answering or was ended. Usage errors (exit 2, nothing done): the switch without ``--eval-only``, without
   a non-empty ``--reason`` (condition 4), with ``--cases`` (always all cases); ``--reason`` without the switch.
   Instead of a pending record it requires (each failure is refused with exit 2, the condition number on stderr,
   nothing written): (1a) the record exists, is ``infra_error`` of attempt N, N is the cell's last attempt, the
   record has no ``eval_dir`` and no ``record_before_eval_after_session_error.json`` exists yet; (1b) the attempt has
   no evaluation directory and no evaluation phase in ``attempt.json``; (1c) ``dev/run.json`` and
   ``dev/result.json`` exist and ``cleanup_all_gone`` is true; (1d) no live process of the attempt: C2 writes no
   ``*.pid`` files, so this is the cell lock (held by this command, hence no other command of the cell is alive),
   development finished (``dev/run.json`` written) and any ``*.pid`` of the attempt dead; (1e) the key scan of
   ``dev/run.json`` (``key_scan_run_dir.hits``) is 0; (2a) ``result.json`` ``final`` is an explicit submission
   ``n``; (2b) ``submissions`` lists ``n`` as accepted with a sha256; (2c) its kept copy under ``dev/submissions/``
   exists (found as ``c1_official`` finds it; no ``PRUNED.json``); (2d) its recomputed digest
   (``session.tree_manifest``) equals that sha256 and its ``.files.json``; (3) the error is of the kind
   :func:`agent_container_ended` accepts and ``run.json`` has no ``error``/``failure``. No accepted submission is
   refused (2a/2b), as in C1. It then writes ``<attempt>/record_before_eval_after_session_error.json`` (the old
   record, byte copy; never overwritten) and ``<attempt>/EVAL_AFTER_SESSION_ERROR.json`` (reason, digests, the
   values checked), stores the same facts as ``eval_after_session_error`` in ``attempt.json`` (so that
   :func:`compose_record` and ``--rebuild-record`` take that copy as the final submission) and runs the normal
   ``--eval-only`` evaluation (effort step, all cases, rescaling). The note carries one sentence ``session ended
   early: agent container ended (<error>); budget used N%; evaluated submission #n, the last accepted; not re-run;
   <reason>``. When that evaluation fails (``infra_error`` with ``eval_dir``) the same command may be repeated (the
   saved record is kept). An attempt snapshot whose ``c2_official.py`` predates the switch cannot take the
   hand-over: the command then runs from the work tree (its children still from the attempt's snapshot) and the note
   says so, as in section 7. The switch admits the terminated-Pod shape (``result.exit_reason == 'agent_pod_terminated'``,
   ``error`` ``AgentPodTerminated: ...``, ``run.json`` without ``error``/``failure``) and stays the manual path for
   non-OOM Pod ends.

9. Automatic path (no switch): a development
   ``result.json`` with ``exit_reason == 'agent_pod_terminated'`` whose ``agent_pod_end`` (``result.json``, else
   ``dev/agent_pod_end.json``) has ``container.terminated.reason == 'OOMKilled'``, and a ``run.json`` without
   ``error``/``failure``, is not an infrastructure error: the normal checks follow (key scan via
   ``failure``, cleanup, submit-time check, effort step). With an accepted submission the LAST accepted one is
   evaluated (it must be the session's final submission as ``result.json`` names it, and its kept copy must match
   its sha256 and ``.files.json``, else ``infra_error``); the note gets ``session ended early: agent container was
   OOM-killed; budget used X%; evaluated submission #n, the last accepted``. Without one: ``invalid_submission``
   ("... OOM-killed at X% of the budget before any submission was accepted"). Every other
   ``agent_pod_terminated`` (Pod gone, evicted, other container reason, ``agent_pod_end`` missing or unreadable)
   stays ``infra_error``, never re-run automatically, with the Pod-end facts (gone, phase, reason, container
   reason, exitCode, signal) in the note. The CLI exit class ``lost`` is not read here: this module and
   the C2 task modules branch on no CLI exit class.

10. ``--add-note TEXT --attempt N``: a durable, auditable sentence for an existing record.
   Runs from the work tree (no snapshot, no hand-over, no child, no Pod) under the cell lock. Refused (exit 2,
   nothing written): TEXT empty or whitespace, with a line break, longer than 500 characters, an exact duplicate
   of an addendum of the attempt; the record missing or not pointing to attempt N; a rebuild by this code would
   change any key other than ``note`` and ``updated_utc`` (compared as parsed JSON values; the keys are listed).
   Otherwise ``{"text", "added_utc", "by": "manual --add-note"}`` is appended to ``<attempt>/attempt.json``
   ``note_addenda`` and the record is rewritten as ``--rebuild-record`` does. The note is the rebuild's (records
   of an older snapshot's code may get other wording; then the sentence ``record rebuilt from the evidence by the
   command from the work tree (...: --add-note)`` is added), followed by the addenda; one stderr line names the
   note parts the rebuild added or removed besides the addendum. :func:`compose_record` ends every note with the
   addenda, in order, each as ``; note added <YYYY-MM-DD of added_utc>: <text>`` (after a rebuild's own
   sentence); attempts without ``note_addenda`` are unchanged.

11. ``--eval-only --attempt N --reevaluate-scored --reason TEXT --commit C`` (off by default): re-
   evaluate the final accepted submission of an evaluation-decided record with the evaluation code of commit C, once
   per invocation, keeping the original record. Admission (exit 2, one line, nothing written; the read-only checks
   run before the snapshot of C is built): ``--reason`` non-empty, one line, at most 500 characters; ``--commit``
   given; no ``--cases``/``--rerun``/``--cleanup``/other switch; the record exists, points to attempt N, N is the
   cell's last attempt, its status is ``scored`` or ``invalid_submission`` with an ``eval_dir`` that is the
   attempt's last successful evaluation; no unfinished evaluation directory; the final accepted submission's kept
   copy is present under ``dev/submissions/`` (missing with ``PRUNED.json``: restore it from the evidence backup
   first) and matches its ``result.json`` sha256 and its ``.files.json``; ``run.json`` key scan 0 hits (a real
   agent must have one); a real agent's effort check allows evaluation; the snapshot of C supports this switch
   and C differs from the commit of the last evaluation (identical code is refused). Then, under the cell lock:
   the record is saved byte for byte as ``<attempt>/record_before_reevaluation-<k>.json`` (k = 1, 2, ...; never
   overwritten; an existing copy with the same bytes is reused), a phase ``kind: reevaluation`` with
   ``reevaluation: {reason, commit, previous_eval_dir, previous_status, previous_score, previous_commit,
   saved_record, started_utc, state}`` is appended to ``attempt.json``, and the normal evaluation (all cases, usual
   parallelism, rescaling) runs into a new ``eval-<k>`` from the snapshot of C (the command hands over to it as a
   run does). Evaluation ``scored``/``invalid_submission`` -> ``state: done``, the record from the new evaluation
   with the sentence ``re-evaluated <date> with the code of commit <c8> (reason: <text>); previous result <status>
   <score> from <previous eval dir> (code <old c8>) kept in <saved record>``. Anything else -> ``state: failed``
   (with ``failure``), the record stays byte-identical to the saved copy (restored if needed), exit 4; the same
   command may be repeated. :func:`compose_record` (and so ``--rebuild-record``/``--add-note``) ignores
   reevaluation phases that are not ``done``. ``--recover-stale`` cleans an unfinished re-evaluation directory
   without touching the record.

12. Pruned attempts and the rebuild safety net. (a) The evidence backup uploads an
   attempt (``UPLOADED.json``) and then deletes the submission copies, ``<eval>/inputs/submission/`` and execution
   outputs (``PRUNED.json``, schema ``agentpod-run-pruned-v1``); it keeps manifests, judge reports, ``rescale.json``,
   ``evaluation_result.json`` and ``run.json``. The only check of the record's composition that needs a deleted
   file is "the final submission is a directory of the run". A missing final submission directory is accepted
   when and only when :func:`pruned_submission` finds it accounted for: ``PRUNED.json`` complete without errors
   lists the directory and every file of its kept ``.files.json`` (path, sha256, size), ``UPLOADED.json`` lists
   the same files with the same hashes, nothing else under it was removed, the manifest's digest recomputes and
   equals the accepted entry's sha256 in ``result.json``. The record then gets the note part ``evidence pruned
   after upload (PRUNED.json): rebuilt from kept reports and manifests``; anything not accounted for stays
   ``infra_error`` as before. Evaluating a pruned submission (``--eval-only``, the switches of sections 8 and 11)
   is refused until it is restored from the backup. (b) ``--rebuild-record`` never replaces a ``scored`` or
   ``invalid_submission`` record by one with another ``status`` or ``score``: refused (exit 2, the keys old -> new,
   nothing written) unless ``--accept-changed-result --reason TEXT`` is given; then the record is saved byte for
   byte as ``<attempt>/record_before_rebuild-<k>.json`` and ``attempt.json`` ``note_carry`` gets ``rebuild accepted
   a changed result (<keys>) (reason: <text>); previous record kept in <file>``. Allowed without the flag: a
   scale-table bump (:func:`table_rescale_only`): both ``scored``, same ``eval_dir``, the new note names a
   ``c2_scales`` table version (``score at the per-group metric scales <V> (``) other than the old note's (or the
   old note has none), and the judge's old-scale total the new note cites (``old-scale score <x>``) equals the old
   note's old-scale score (or, without a rescale sentence in the old note, the old score).

13. ``--eval-only --attempt N --eval-with-commit --reason TEXT --commit C`` (off by default):
   evaluate the final submission of an attempt whose evaluation failed for an infrastructure reason that a later
   commit C fixes on the trusted side, with the code of C, while the submission, the cases, the judge and the task
   modules stay those of the attempt. ``--eval-only --attempt N`` with an explicit ``--commit`` and neither this
   switch nor ``--reevaluate-scored`` is a usage error (exit 2; ``--commit`` is never silently ignored). Admission
   (exit 2, one line, nothing started; the read-only checks run before the snapshot of C is built): ``--reason``
   non-empty, one line, at most 500 characters; ``--commit`` given; no ``--cases``/``--rerun``/``--cleanup``/other
   switch, no ``--allow-dirty-snapshot``; C is an ancestor of the branch ``EWC_BASE_BRANCH``
   (``git merge-base --is-ancestor C <EWC_BASE_BRANCH>`` in the repository root; an unresolvable branch or commit is
   refused too); the record exists, points to attempt N and is ``infra_error`` with an ``eval_dir`` (``scored``/
   ``invalid_submission`` -> use ``--reevaluate-scored``; any other status refused); no unfinished evaluation
   directory; the attempt's snapshot exists; the final submission is valid and present (a pruned one is restored
   from the evidence backup first); a real agent's effort check allows evaluation. Then the snapshot of C is built
   (or reused) exactly as section 11 builds it (:func:`commit_snapshot`) and the TASK-DEFINING FILES of both
   snapshot directories are compared by content hash (:func:`compare_task_files`): the tree
   ``src/caesrbench/agentpod/tasks/overrides/<task>``, every ``src/caesrbench/agentpod/tasks/*.py`` except
   ``c2_official.py`` and the other categories' modules (:data:`EWC_OTHER_CATEGORY`: base name ``^(c1|c3|c4)[_.]``
   or ``^d(1|2|3|7|8|9|10|11|12)[_.]``; a C2 evaluation does not import them; their number is recorded as
   ``comparison.excluded``), ``src/caesrbench/agentpod/evaluate_c2.py``, ``evaluate.py``, ``session.py`` and the trees
   ``src/caesrbench/tasks`` and ``src/caesrbench/runtime`` (union of both sides; a file on one side only differs).
   Any difference -> refused (exit 2), the message names the first differing paths. Other files (e.g.
   ``kube.py``, ``environment.py``, ``c2_official.py``) may differ: that is the point. The command hands over to
   the snapshot of C as section 11 does; when C's own ``c2_official.py`` predates this switch the command runs from
   the work tree (the evaluation child still from the snapshot of C) and the phase's ``command`` says so. Under the
   cell lock the record is saved byte for byte as ``<attempt>/record_before_eval_with_commit-<k>.json`` (k = 1, 2,
   ...; same convention as section 11), a phase ``kind: eval-with-commit`` (``commit``/``snapshot`` of C) with
   ``eval_with_commit: {reason, commit, attempt_commit, attempt_snapshot, comparison: {compared, different, excluded},
   saved_record, previous_eval_dir, started_utc, eval_dir}`` is appended to ``attempt.json``, and the normal
   evaluation (all cases, usual parallelism, rescaling) runs into the next ``eval-<k>``. Before the child starts,
   ``attempt.json`` ``note_addenda`` (section 10) gets ``evaluation eval-<k> run with the code of commit <C>
   (--eval-with-commit: <reason>); task-defining files identical to the attempt's snapshot <commit8> (<n>
   compared)``, so every later rebuild keeps it. The record is then rebuilt from the evidence as usual; its
   ``commit`` stays the attempt's development commit (no new record key). ``scored``/``invalid_submission`` ->
   exit 0; anything else (e.g. ``infra_error`` again, rebuilt from the new ``eval-<k>``) -> exit 4, the saved copy
   is kept and the same command may be repeated. ``--plan-only`` prints the commit whose snapshot the evaluation
   would use and where the command itself would run (read-only ``git show``; nothing built or compared).

Layout (never reused):``<work dir>/runs/<budget>/<task>/<slug>/attempt-<n>/`` with ``dev/``, ``eval/``
(``eval-<k>/`` for later evaluations), ``console/``, ``attempt.json``, ``effort_check.json``, ``cleanup_plan.json``.
Record: ``<records-root>/<budget>/<task>/<slug>.json`` (atomic writes).

Exit codes (:data:`EXIT_CODES`): 0 the step brought the record to its final state for this step (any status);
3 nothing was run because the cell already has a blocking record or its lock is held; 2 usage error or refusal;
4 recovery or cleanup could not be completed (record unchanged); 1 crash.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import routes as _routes

SCHEMA = 'caesrbench-agentpod/score-record/1'
ROOT = Path(__file__).resolve().parents[4]
DEFAULT_WORK_DIR = Path('.cache/harbor/agentpod/c2-official')
LOCKS_REL = Path('.cache/harbor/agentpod/official-locks')
EXCLUDED_NODES_REL = 'doc/harbor_migration/agentpod/EXCLUDED_NODES.txt'
TASKS = tuple(f'D{d}.{i}' for d in (4, 5, 6) for i in range(1, 6))
BUDGETS = (1800, 3600)          # the only budgets under the official records root (results/records)
DRYRUN_SLUG = 'dryrun-fake'
DRYRUN_ROOT_NAME = 'records-dryrun'
# results/records/README.md: the fixed fields of a fake-agent dry-run record.
DRYRUN_FIELDS = {'model': 'Fake agent (dry run)', 'model_id': 'fake', 'cli': 'fake', 'cli_version': 'fake',
                 'effort': 'none'}
MODELS = {slug: e.display for slug, e in _routes.MODELS.items()}       # the public model table (14 slugs)
SLUGS = (*MODELS, DRYRUN_SLUG)
DEFAULT_EFFORT = 'high'
PARALLEL_ENV = 'CAESRBENCH_C2_PARALLEL_CASES'
STATUSES = ('scored', 'in_progress', 'submitted_eval_pending', 'invalid_submission', 'error', 'infra_error')
FIELDS = ('schema', 'task', 'model', 'model_slug', 'model_id', 'cli', 'cli_version', 'effort', 'budget_seconds',
          'status', 'score', 'rule_score', 'budget_used_fraction', 'ended_by', 'attempt', 'commit', 'node',
          'run_dir', 'eval_dir', 'started_utc', 'updated_utc', 'note')
STR_FIELDS = ('task', 'model', 'model_slug', 'model_id', 'cli', 'cli_version', 'effort', 'ended_by', 'commit',
              'node', 'run_dir', 'eval_dir', 'started_utc', 'updated_utc', 'note')
# A record in one of these states prevents a new run of the cell (exit 3); --eval-only needs the pending one.
BLOCKS = ('scored', 'invalid_submission', 'in_progress', 'submitted_eval_pending')
BLOCKS_EVAL = ('scored', 'invalid_submission', 'in_progress')
# What the task's own scoring rule gives when there is no valid submission as a whole. The C2 rules define a zero
# only per CASE (e.g. overrides/D4.1/TASK.md:87-88, overrides/D5.1/TASK.md:81, d6_artifact.aggregate_reports);
# none defines a task score for an absent or rejected package, so the rule score is null.
RULE_SCORE_NO_SUBMISSION = {t: None for t in TASKS}
# Record field `node` is the host machine (node1 or node2, told by workspace path); CAESRBENCH_AGENTPOD_MACHINE
# (explicit; must match the host's address) overrides. The Kubernetes node of the agent Pod goes into
# the note.
FIRST_MACHINE_WORKSPACE = site_config.WORKSPACE
TOTAL_TOLERANCE = 1e-9
# The hand-over marker (section 7). A snapshot whose c2_official.py does not contain this name cannot take over.
HANDOVER_ENV = 'CAESRBENCH_C2_OFFICIAL_HANDOVER'
HANDOVER_VERSION = 1
MODULE = 'caesrbench.agentpod.tasks.c2_official'

EXIT_OK, EXIT_CRASH, EXIT_USAGE, EXIT_EXISTS, EXIT_INCOMPLETE = 0, 1, 2, 3, 4
EXIT_CODES = {
    0: 'the step finished and wrote the record to a final state for this step (scored, invalid_submission, '
       'error, infra_error, or submitted_eval_pending after --dev-only / a partial --cases run); --plan-only with '
       'nothing blocking; --rebuild-record, --recover-stale and --cleanup done',
    1: 'crash (uncaught exception)',
    2: 'usage error or refusal (bad arguments, slug/agent/records-root/effort refused, snapshot or probe failed, '
       '--eval-only on an attempt that cannot be evaluated or with an unfinished evaluation directory, '
       '--recover-stale with nothing to recover, --cleanup refused, --eval-accepted-after-session-error without '
       '--eval-only/--reason or with a failed condition, --rebuild-record that would change the result of a '
       'scored/invalid_submission record without --accept-changed-result, --eval-only with --commit but without '
       '--eval-with-commit/--reevaluate-scored, --eval-with-commit refused (status, differing task-defining '
       'files)); nothing created or changed',
    3: 'nothing was run: the cell already has a record that prevents this step (scored, invalid_submission, '
       'in_progress, submitted_eval_pending) or its lock is held by a live process',
    4: '--recover-stale or --cleanup could not complete (a deletion not confirmed), or a --reevaluate-scored '
       'evaluation did not end in scored/invalid_submission; record left as it was (--eval-with-commit: the '
       'record is rebuilt from the new evaluation, e.g. infra_error again; the record before it is kept)',
}


class UsageError(Exception):
    pass


class Blocked(Exception):
    """Exit 3."""


def utc() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')[:-4] + 'Z'


def rel(path: Path, root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(Path(path).resolve())


NODE2_ADDRESSES = site_config.NODE2_ADDRESSES        # as batch.NODE2_ADDRESSES and c4_official.machine_node


def host_node() -> str:
    """The machine by its address (as ``batch.this_node``): node2 by its address, node1 otherwise."""
    try:
        addrs = subprocess.run(['hostname', '-I'], capture_output=True, text=True, timeout=10).stdout.split()
    except (OSError, subprocess.SubprocessError):
        addrs = []
    return 'node2' if set(addrs) & set(NODE2_ADDRESSES) else 'node1'


def machine(root: Path = ROOT) -> str:
    env = os.environ.get('CAESRBENCH_AGENTPOD_MACHINE')
    if env:
        if env not in ('node1', 'node2'):
            raise UsageError(f'CAESRBENCH_AGENTPOD_MACHINE must be node1 or node2, not {env!r}')
        # the explicit choice is what the record's `node` says, so it must be the host it runs on
        if env != host_node():
            raise UsageError(f'CAESRBENCH_AGENTPOD_MACHINE={env} but this host is {host_node()} by its address')
        return env
    if Path(root).resolve() == FIRST_MACHINE_WORKSPACE:
        return 'node1'
    marker = os.environ.get('CAESRBENCH_AGENTPOD_NODE2_PATH')
    if marker and marker in str(Path(root).resolve()) + '/':
        return 'node2'
    raise UsageError('cannot tell the machine (node1/node2); set CAESRBENCH_AGENTPOD_MACHINE')


# --------------------------------------------------------------------------- records
def record_path(records_root: Path, budget: int, task: str, slug: str) -> Path:
    if task not in TASKS or slug not in SLUGS or isinstance(budget, bool) or int(budget) < 1:
        raise UsageError(f'bad record key {budget}/{task}/{slug}')
    return Path(records_root) / str(int(budget)) / task / f'{slug}.json'


def write_atomic(path: Path, data: dict) -> None:
    """Temp file in the same directory, fsync, rename."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f'.{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp'
    with open(tmp, 'w') as f:
        f.write(json.dumps(data, indent=2, sort_keys=False) + '\n')
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path: Path):
    try:
        return json.loads(Path(path).read_bytes())
    except (OSError, ValueError):
        return None


def normalize(data: dict) -> dict:
    """The form the record checker accepts: unknown string fields are '' (not null); ``rule_score`` only on
    ``invalid_submission``; ``score`` only on ``scored``."""
    out = {k: data.get(k) for k in FIELDS}
    for k in STR_FIELDS:
        if out[k] is None:
            out[k] = ''
        elif not isinstance(out[k], str):
            out[k] = str(out[k])
    if out['status'] != 'scored':
        out['score'] = None
    if out['status'] != 'invalid_submission':
        del out['rule_score']
    if out['status'] not in STATUSES:
        raise ValueError(f'bad status {out["status"]}')
    return out


def write_record(path: Path, data: dict) -> dict:
    data = normalize(dict(data, updated_utc=utc()))
    write_atomic(path, data)
    return data


def is_dryrun_root(records_root: Path) -> bool:
    return Path(records_root).name == DRYRUN_ROOT_NAME


# --------------------------------------------------------------------------- the cell lock
def lock_path(root: Path, budget: int, task: str, slug: str) -> Path:
    return Path(root) / LOCKS_REL / str(int(budget)) / task / f'{slug}.lock'


def try_lock(path: Path) -> int | None:
    """Exclusive non-blocking ``flock`` on ``path`` (parents created; the file is never deleted). Returns the
    fd (inheritable by children through ``pass_fds``) or None when another process holds the lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def lock_held(path: Path) -> bool:
    """Read-only probe (creates nothing): True when a live process (or a child of one) holds the cell lock."""
    if not Path(path).is_file():
        return False
    fd = os.open(str(path), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)        # closing releases a lock taken here
    return False


# --------------------------------------------------------------------------- snapshot
def git(root: Path, *args) -> str:
    return subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True).stdout.decode().strip()


def resolve_commit(root: Path, rev: str) -> str:
    try:
        h = git(root, 'rev-parse', '--verify', f'{rev}^{{commit}}')
    except subprocess.CalledProcessError as exc:
        raise UsageError(f'cannot resolve commit {rev!r}: {exc.stderr.decode()[:200]}') from None
    if not re.fullmatch(r'[0-9a-f]{40}', h):
        raise UsageError(f'unexpected commit hash {h!r}')
    return h


def dirty_paths(root: Path) -> list:
    out = git(root, 'status', '--porcelain', '--untracked-files=all', '--', 'src/caesrbench/agentpod/')
    return [l[3:] for l in out.splitlines() if l.strip()]


def tree_digest(src: Path) -> str:
    """sha256 over (relative path, file sha256) of a ``src`` tree, ``__pycache__`` and ``*.pyc`` excluded."""
    h = hashlib.sha256()
    for dirpath, dirnames, names in os.walk(src):
        dirnames[:] = sorted(d for d in dirnames if d != '__pycache__')
        for n in sorted(names):
            if n.endswith('.pyc'):
                continue
            p = Path(dirpath) / n
            if p.is_symlink() or not p.is_file():
                continue
            h.update(p.relative_to(src).as_posix().encode() + b'\0')
            h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def _git_archive(root: Path, commit: str, dest: Path) -> None:
    proc = subprocess.run(['git', '-C', str(root), 'archive', '--format=tar', commit, 'src', EXCLUDED_NODES_REL],
                          check=True, capture_output=True)
    import io
    with tarfile.open(fileobj=io.BytesIO(proc.stdout)) as tf:
        for m in tf.getmembers():
            if not (m.isfile() or m.isdir()) or m.name.startswith('/') or '..' in Path(m.name).parts:
                raise ValueError(f'unexpected archive member {m.name}')
        tf.extractall(dest)


def _copy_worktree(root: Path, dest: Path) -> None:
    shutil.copytree(root / 'src', dest / 'src', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'),
                    symlinks=True)
    ex = root / EXCLUDED_NODES_REL
    if ex.is_file():
        (dest / EXCLUDED_NODES_REL).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ex, dest / EXCLUDED_NODES_REL)


def snapshot(root: Path, work_dir: Path, rev: str, allow_dirty: bool, *, archive=_git_archive,
             copy_worktree=_copy_worktree) -> dict:
    """``{commit, dir, reused, seconds}``. Clean: ``src-<hash8>/`` from ``git archive`` (plus the shared
    node-exclusion file; reused when its ``COMMIT`` matches). Dirty work tree under ``src/caesrbench/agentpod/``
    without ``allow_dirty``: refused. With it: ``src-<hash8>-dirty-<digest12>/``, a copy of the work tree's
    ``src/``; commit ``<hash>+dirty``. Created under a lock in a temp dir, then renamed; nothing is removed."""
    t0 = time.monotonic()
    commit = resolve_commit(root, rev)
    dirty = dirty_paths(root)
    if dirty and not allow_dirty:
        raise UsageError(f'uncommitted changes under src/caesrbench/agentpod/ ({dirty[:5]}); commit them or pass '
                         '--allow-dirty-snapshot')
    use_dirty = bool(dirty)
    if use_dirty and commit != resolve_commit(root, 'HEAD'):
        raise UsageError('a dirty snapshot is a copy of the work tree and needs --commit HEAD')
    work_dir.mkdir(parents=True, exist_ok=True)
    if use_dirty:
        digest = tree_digest(root / 'src')
        name, stamp = f'src-{commit[:8]}-dirty-{digest[:12]}', f'{commit}+dirty {digest}'
        label = f'{commit}+dirty'
    else:
        name, stamp, label = f'src-{commit[:8]}', commit, commit
    final = work_dir / name
    with open(work_dir / '.snapshot.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if final.exists():
            have = (final / 'COMMIT').read_text().strip() if (final / 'COMMIT').is_file() else None
            if have != stamp:
                raise UsageError(f'{final} exists with COMMIT {have!r}, expected {stamp!r}')
            return {'commit': label, 'dir': final, 'reused': True, 'seconds': round(time.monotonic() - t0, 3)}
        tmp = work_dir / f'.{name}.tmp-{os.getpid()}-{secrets.token_hex(3)}'
        tmp.mkdir()
        (copy_worktree(root, tmp) if use_dirty else archive(root, commit, tmp))
        (tmp / 'COMMIT').write_text(stamp + '\n')
        os.rename(tmp, final)
    return {'commit': label, 'dir': final, 'reused': False, 'seconds': round(time.monotonic() - t0, 3)}


# --------------------------------------------------------------------------- hand-over (section 7)
class HandoverUnsupported(Exception):
    """The snapshot's own c2_official.py cannot act as the second stage (it predates the hand-over)."""


def handover_supported(snap_dir: Path) -> bool:
    f = Path(snap_dir) / 'src' / 'caesrbench' / 'agentpod' / 'tasks' / 'c2_official.py'
    return f.is_file() and not f.is_symlink() and HANDOVER_ENV.encode() in f.read_bytes()


def snapshot_stamp(snap_dir: Path) -> str | None:
    f = Path(snap_dir) / 'COMMIT'
    return f.read_text().strip() if f.is_file() else None


def handover_marker(*, root: Path, snap: dict, lock_fd: int, lock: Path) -> dict:
    d = Path(snap['dir']).resolve()
    return {'v': HANDOVER_VERSION, 'pid': os.getpid(), 'root': str(Path(root).resolve()), 'snapshot': str(d),
            'commit': snap['commit'], 'stamp': snapshot_stamp(d), 'reused': bool(snap.get('reused')),
            'seconds': snap.get('seconds'), 'lock': str(lock), 'lock_fd': int(lock_fd)}


def exec_handover(argv: list, *, root: Path, snap: dict, lock_fd: int, lock: Path):
    """Replace this process by the snapshot's copy of the command (does not return). The pid, the standard
    streams, the signal disposition seen by callers and the open cell-lock file description stay the same; no
    process is added between the caller and the run/evaluate children."""
    d = Path(snap['dir']).resolve()
    if not handover_supported(d):
        raise HandoverUnsupported(f'the snapshot {d} (commit {snap["commit"]}) predates the self-hand-over of '
                                  f'c2_official (no {HANDOVER_ENV} in its c2_official.py); use a later commit')
    marker = handover_marker(root=root, snap=snap, lock_fd=lock_fd, lock=lock)
    env = dict(os.environ)
    env.update({'PYTHONPATH': str(d / 'src'), 'PYTHONDONTWRITEBYTECODE': '1', HANDOVER_ENV: json.dumps(marker)})
    os.set_inheritable(lock_fd, True)
    sys.stdout.flush()
    sys.stderr.flush()
    os.execve(sys.executable, [sys.executable, '-B', '-m', MODULE, *argv], env)


def adopt_lock(marker: dict, lock: Path) -> int:
    """Second stage: the lock fd of the marker, checked to be this process's, open on this cell's lock file and
    holding its exclusive lock (re-asserting LOCK_EX on the same open file description cannot block)."""
    if marker.get('v') != HANDOVER_VERSION:
        raise UsageError(f'hand-over marker version {marker.get("v")!r}, expected {HANDOVER_VERSION}')
    if marker.get('pid') != os.getpid():
        raise UsageError(f'hand-over marker of pid {marker.get("pid")}, not of this process ({os.getpid()})')
    if Path(marker.get('lock') or '') != Path(lock):
        raise UsageError(f'hand-over marker names lock {marker.get("lock")!r}, this cell is {lock}')
    stamp = snapshot_stamp(Path(marker['snapshot']))
    if stamp != marker.get('stamp'):
        raise UsageError(f'snapshot {marker["snapshot"]} COMMIT {stamp!r} != hand-over marker {marker.get("stamp")!r}')
    fd = marker.get('lock_fd')
    try:
        st, want = os.fstat(fd), os.stat(lock)
        if (st.st_dev, st.st_ino) != (want.st_dev, want.st_ino):
            raise UsageError(f'hand-over lock fd {fd} is not open on {lock}')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, TypeError) as exc:
        raise UsageError(f'hand-over lock fd {fd!r} unusable: {exc}') from None
    os.set_inheritable(fd, False)        # children get it only through pass_fds, as before
    return fd


def command_origin(marker: dict | None, root: Path, why: str | None = None) -> dict:
    """``phase['command']``: where the command itself (not its children) ran."""
    if marker:
        return {'from': 'snapshot', 'commit': marker['commit'], 'snapshot': rel(Path(marker['snapshot']), root),
                'stamp': marker.get('stamp')}
    out = {'from': 'work tree' if why else 'in-process', 'module': rel(Path(__file__), root)}
    if why:
        out['why'] = why
    return out


def _dirty_digest(stamp) -> str | None:
    parts = str(stamp or '').split()
    return parts[1] if len(parts) == 2 and parts[0].endswith('+dirty') else None


def _origin_text(cmd: dict) -> str:
    if cmd.get('from') == 'snapshot':
        d = _dirty_digest(cmd.get('stamp'))
        return f'the snapshot of commit {cmd["commit"]}' + (f' (dirty snapshot, tree digest {d})' if d else '')
    if cmd.get('from') == 'work tree':
        return f'the work tree ({cmd.get("module")}: {cmd.get("why")})'
    return f'{cmd.get("module")} in-process (no hand-over)'


def command_sentence(phases: list) -> str | None:
    """The note sentence on where the command itself ran (None for attempts from before the hand-over)."""
    if not any(isinstance(p.get('command'), dict) for p in phases):
        return None
    cmds = [p.get('command') or {} for p in phases]
    same = all(c.get('from') == 'snapshot' and c.get('commit') == p.get('commit') for c, p in zip(cmds, phases))
    if same and len({c['commit'] for c in cmds}) == 1:
        return f'the command itself ran from {_origin_text(cmds[0])}, the same as its children'
    parts = []
    for c, p in zip(cmds, phases):
        where = _origin_text(c) if c else 'a place not recorded (before the hand-over)'
        parts.append(f'{p.get("kind")} step: the command itself ran from {where}, its children from the snapshot '
                     f'of commit {p.get("commit")}')
    return '; '.join(parts)


# --------------------------------------------------------------------------- children
# Run from the snapshot before anything is created: the corpus (all bound case ids) and, for a real model, the
# route-table entry, the public effort check and the importability of conformance.observed_model_effort.
PROBE_CODE = r'''
import json, sys
sys.dont_write_bytecode = True
task, slug, effort = sys.argv[1], sys.argv[2], sys.argv[3]
out = {}
if slug != 'dryrun-fake':
    try:
        from caesrbench.agentpod.routes import MODELS, check_effort, select_model
        from caesrbench.agentpod.conformance import observed_model_effort  # noqa: F401 (the effort step)
    except ImportError as exc:
        print('WB_REFUSAL=' + json.dumps('the snapshot lacks routes.select_model/check_effort or '
                                         'conformance.observed_model_effort: %s' % exc))
        sys.exit(2)
    try:
        route, model, entry = select_model(None, None, slug)
        check_effort(route, model, effort)
    except ValueError as exc:
        print('WB_REFUSAL=' + json.dumps(str(exc)))
        sys.exit(2)
    out['route'] = {'slug': slug, 'display': entry.display, 'cli': route, 'model_id': model}
from caesrbench.agentpod.tasks.registry import get_task
from caesrbench.agentpod import evaluate_c2 as ec
ev = get_task(task).evaluation
if hasattr(ev, 'case_ids'):
    cases = list(ev.case_ids())
elif hasattr(ev, 'load') and 'invocations' not in getattr(ev, 'sources', {}):   # plan generated per run (D5.3)
    cases = list(json.loads(ev.path('static_input').read_bytes())['binding']['case_ids'])
elif hasattr(ev, 'load'):
    l = ev.load()
    cases = ec.corpus_order(l['static_input']['binding'], l['invocations'])
elif task in ec.TASKS:
    t = ec.TASKS[task]
    cases = ec.corpus_order(json.loads(t.path('static_input').read_bytes())['binding'],
                            json.loads(t.path('invocations').read_bytes()))
else:
    raise SystemExit('no corpus for ' + task)
out['corpus'] = cases
print('WB_PROBE=' + json.dumps(out))
'''
# The effort step (section 2): the public function of the snapshot, its dict printed unchanged.
EFFORT_CODE = r'''
import json, sys
sys.dont_write_bytecode = True
from caesrbench.agentpod.conformance import observed_model_effort
print('WB_EFFORT=' + json.dumps(observed_model_effort(sys.argv[1], expect_model=sys.argv[2],
                                                      expect_effort=sys.argv[3]), default=str))
'''


def child_env(snap_dir: Path, extra_env: dict | None = None) -> dict:
    env = dict(os.environ)
    env.pop(PARALLEL_ENV, None)          # only the evaluation child gets it, and only from --parallel-cases
    env.pop(HANDOVER_ENV, None)          # the hand-over marker is for the command's own second stage only
    env.update(PYTHONPATH=str(Path(snap_dir) / 'src'), PYTHONDONTWRITEBYTECODE='1')
    env.update(extra_env or {})
    return env


def run_child(argv: list, *, root: Path, snap_dir: Path, log: Path, extra_env: dict | None = None,
              keep_fds=()) -> int:
    """One child process (cwd = workspace root, the snapshot's code, ``-B``). ``keep_fds``: the cell lock's fd,
    inherited so that the lock stays held while the child lives."""
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, 'ab') as f:
        f.write(f'# {utc()} {json.dumps(argv)}\n'.encode())
        f.flush()
        return subprocess.run(argv, cwd=str(root), env=child_env(snap_dir, extra_env), stdout=f,
                              stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              pass_fds=tuple(keep_fds)).returncode


def _marker(log: Path, name: str):
    found = None
    for line in log.read_text(errors='replace').splitlines() if log.is_file() else []:
        if line.startswith(name + '='):
            try:
                found = json.loads(line[len(name) + 1:])
            except ValueError:
                found = None
    return found


def probe(task: str, slug: str, effort: str, *, root: Path, snap_dir: Path, log: Path, runner,
          keep_fds=()) -> dict:
    """``{corpus, route?}`` from the snapshot; raises UsageError (nothing created yet) when it fails."""
    rc = runner([sys.executable, '-B', '-c', PROBE_CODE, task, slug, effort], root=root, snap_dir=snap_dir,
                log=log, keep_fds=keep_fds)
    refusal = _marker(log, 'WB_REFUSAL')
    if refusal:
        raise UsageError(f'refused before anything was created: {refusal}')
    out = _marker(log, 'WB_PROBE')
    if rc != 0 or not isinstance(out, dict) or not out.get('corpus'):
        raise UsageError(f'snapshot probe for {task} failed (rc={rc}); see {log}')
    if slug != DRYRUN_SLUG and not isinstance(out.get('route'), dict):
        raise UsageError(f'snapshot probe gave no route-table entry for {slug}; see {log}')
    return out


# --------------------------------------------------------------------------- effort step (section 2)
def effort_decision(check: dict, requested: str) -> tuple[bool, str, str]:
    """``(evaluate?, record effort, note)`` from the dict of ``conformance.observed_model_effort`` (saved
    unchanged as ``effort_check.json``). ``requested``: the effort requested at start (``run.json``)."""
    status, reason = check.get('status'), str(check.get('reason') or '')
    efforts = [str(e) for e in check.get('efforts') or []]
    if status == 'confirmed':
        return True, ','.join(efforts) or requested, f'effort read back: {",".join(efforts)}'
    if status == 'mismatch':
        return False, ','.join(efforts) or requested, reason
    return True, requested, f'effort not read back: {reason or "nothing could be read"}'


def run_effort_step(dev: Path, attempt_dir: Path, model_id: str, effort: str, *, root: Path, snap_dir: Path,
                    runner, keep_fds=()) -> dict:
    log = attempt_dir / 'console' / 'effort.log'
    rc = runner([sys.executable, '-B', '-c', EFFORT_CODE, str(dev.resolve()), model_id, effort], root=root,
                snap_dir=snap_dir, log=log, keep_fds=keep_fds)
    out = _marker(log, 'WB_EFFORT')
    if rc != 0 or not isinstance(out, dict) or 'status' not in out:
        raise RuntimeError(f'the effort step could not run (rc={rc}); see {log}')
    write_atomic(attempt_dir / 'effort_check.json', out)
    return out


# --------------------------------------------------------------------------- outcome classification
# Section 9: the session ended because the agent Pod
# was gone or terminal (``result.exit_reason``); the cluster's view is ``result.agent_pod_end`` (also
# ``dev/agent_pod_end.json``), fields of ``kube.pod_end_state``.
POD_TERMINATED_EXIT = 'agent_pod_terminated'
OOM_REASON = 'OOMKilled'
OOM_HEAD = 'session ended early: agent container was OOM-killed'


def agent_pod_end(dev: Path, res: dict) -> dict | None:
    """``result.json`` ``agent_pod_end``, else ``dev/agent_pod_end.json``; None when neither is a readable dict."""
    pe = res.get('agent_pod_end') if isinstance(res, dict) else None
    if not isinstance(pe, dict):
        pe = read_json(dev / 'agent_pod_end.json')
    return pe if isinstance(pe, dict) else None


def _terminated(pe) -> dict:
    c = pe.get('container') if isinstance(pe, dict) else None
    t = c.get('terminated') if isinstance(c, dict) else None
    return t if isinstance(t, dict) else {}


def oom_killed(pe) -> bool:
    """The agent container's own termination reason is ``OOMKilled`` (the memory limit was exceeded)."""
    return _terminated(pe).get('reason') == OOM_REASON


def pod_end_facts(pe) -> str:
    """The Pod-end facts for a person to decide (gone / phase / Pod reason / container reason, exit code, signal)."""
    if not isinstance(pe, dict):
        return 'agent Pod end: unreadable (no agent_pod_end in result.json or dev/agent_pod_end.json)'
    t = _terminated(pe)
    return (f'agent Pod end: gone={pe.get("gone")!r}, phase={pe.get("phase")!r}, reason={pe.get("reason")!r}, '
            f'container reason={t.get("reason")!r}, exitCode={t.get("exitCode")!r}, signal={t.get("signal")!r}')


def _pct(frac) -> str:
    return f'{frac * 100:.1f}%' if isinstance(frac, (int, float)) and not isinstance(frac, bool) else 'unknown'


def oom_outcome(dev: Path, res: dict, fields: dict) -> dict:
    """Development outcome of an OOM-killed agent container (after the normal checks). No accepted submission ->
    ``invalid``. Otherwise the LAST accepted submission must be the session's final one exactly as the normal
    path names it (``result.final.n``, ``submission`` valid with its path; D6's evaluation requires that too), and
    its kept copy must match its sha256 and ``.files.json``; then ``ok`` with ``oom`` sentences for the record.
    An inconsistency is an infrastructure error (a person decides)."""
    from caesrbench.agentpod.session import tree_manifest
    pct = _pct(res.get('budget_used_fraction'))
    accepted = [s for s in res.get('submissions') or [] if isinstance(s, dict) and s.get('accepted') is True]
    if not accepted:
        return {'kind': 'invalid', 'note': f'agent container was OOM-killed at {pct} of the budget before any '
                                           'submission was accepted', 'fields': fields}
    last = accepted[-1]
    n, sha = last.get('n'), last.get('sha256')
    sub, final = res.get('submission') or {}, res.get('final') or {}
    copy = final_copy(dev, res)
    why = None
    pruned = (copy is None and isinstance(sub.get('path'), str) and isinstance(n, int)
              and re.fullmatch(rf'submissions/0*{n}-[^/]+', sub['path']) is not None
              and (dev.parent / PRUNED_FILE).exists() and pruned_submission(dev, sub['path'], sha) is None)
    if not (isinstance(n, int) and not isinstance(n, bool)) or final.get('n') != n or sub.get('valid') is not True:
        why = f'final {res.get("final")!r}, submission valid {sub.get("valid")!r}'
    elif pruned:                        # section 12: accounted for by PRUNED.json / UPLOADED.json
        copy = (dev / sub['path']).resolve()
    elif copy is None or sub.get('path') != f'submissions/{copy.name}':
        why = f'no kept copy matching submission path {sub.get("path")!r}'
    else:
        digest = tree_manifest(copy)[0]
        listed_file = copy.parent / f'{copy.name}.files.json'
        listed = read_json(listed_file) if listed_file.is_file() else None
        if digest != sha or not isinstance(listed, dict) or listed.get('sha256') != digest:
            why = (f'digest of {sub.get("path")} is {digest}; result.json has {sha!r}, {listed_file.name} has '
                   f'{(listed or {}).get("sha256")!r}')
    if why:
        return {'kind': 'infra', 'note': f'agent container was OOM-killed at {pct} of the budget; the last accepted '
                                         f'submission #{n} cannot be evaluated as it stands: {why}',
                'fields': fields}
    return {'kind': 'ok', 'note': f'final submission {sub["path"]} ({final.get("source") or sub.get("mode")})',
            'submission': copy, 'fields': fields, **({'pruned': True} if pruned else {}),
            'oom': {'evaluated': f'{OOM_HEAD}; budget used {pct}; evaluated submission #{n}, the last accepted',
                    'pending': f'{OOM_HEAD}; budget used {pct}; submission #{n}, the last accepted, is the one to '
                               'evaluate'}}


PRUNED_FILE, UPLOADED_FILE = 'PRUNED.json', 'UPLOADED.json'
PRUNED_SCHEMA = 'agentpod-run-pruned-v1'
PRUNED_SENTENCE = 'evidence pruned after upload (PRUNED.json): rebuilt from kept reports and manifests'


def _accepted_sha(res: dict, n) -> str | None:
    e = next((x for x in (res or {}).get('submissions') or [] if isinstance(x, dict) and x.get('n') == n
              and x.get('accepted') is True), None)
    sha = (e or {}).get('sha256')
    return sha if isinstance(sha, str) and sha else None


def pruned_submission(dev: Path, relp: str, expected_sha) -> str | None:
    """None when the missing submission directory ``dev/<relp>`` is fully accounted for by the backup's
    ``PRUNED.json`` and ``UPLOADED.json`` (section 12), else why not."""
    import hashlib as _h
    adir = Path(dev).parent
    if (Path(dev) / relp).exists() or (Path(dev) / relp).is_symlink():
        return f'{relp} exists'
    pr, up = read_json(adir / PRUNED_FILE), read_json(adir / UPLOADED_FILE)
    if not isinstance(pr, dict):
        return f'no readable {PRUNED_FILE}'
    if pr.get('schema') != PRUNED_SCHEMA or pr.get('complete') is not True or pr.get('errors'):
        return f'{PRUNED_FILE} is not a complete {PRUNED_SCHEMA} record without errors'
    if not isinstance(up, dict) or not isinstance(up.get('files'), list):
        return f'no readable {UPLOADED_FILE}'
    rel_dir = f'dev/{relp}'.rstrip('/')
    if rel_dir not in (pr.get('removed_directories') or []):
        return f'{PRUNED_FILE} does not list {rel_dir} as removed'
    man = read_json(Path(dev) / f'{relp}.files.json')
    files = man.get('files') if isinstance(man, dict) else None
    if not isinstance(files, list) or not files:
        return f'no kept manifest {relp}.files.json'
    digest = _h.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    if man.get('sha256') != digest or not expected_sha or digest != expected_sha:
        return (f'manifest {relp}.files.json digest {digest} (recorded {man.get("sha256")!r}) does not match the '
                f'accepted submission {expected_sha!r}')
    removed = {r.get('path'): r for r in pr.get('removed') or [] if isinstance(r, dict)}
    uploaded = {r.get('path'): r for r in up['files'] if isinstance(r, dict)}
    want = set()
    for f in files:
        if not isinstance(f, dict) or 'symlink' in f or not f.get('path'):
            return f'manifest entry {f!r} is not a plain file'
        path = f'{rel_dir}/{f["path"]}'
        want.add(path)
        for name, table in ((PRUNED_FILE, removed), (UPLOADED_FILE, uploaded)):
            r = table.get(path)
            if not r or r.get('sha256') != f.get('sha256') or r.get('size') != f.get('bytes'):
                return f'{path} is not listed in {name} with the manifest\'s sha256 and size'
    extra = sorted(k for k in removed if k and k.startswith(rel_dir + '/') and k not in want)
    if extra:
        return f'{PRUNED_FILE} removed files under {rel_dir} that its manifest does not list: {extra[:3]}'
    return None


def development_outcome(dev: Path) -> dict:
    """``{kind: 'infra'|'error'|'invalid'|'ok', note, submission, fields}`` from ``run.json``/``result.json``."""
    run, res = read_json(dev / 'run.json'), read_json(dev / 'result.json')
    fields = {}
    if isinstance(run, dict):
        info = run.get('agent_info') or {}
        fields.update(k8s_node=(run.get('agent_pod_times') or {}).get('node'), cli_version=info.get('cli_version'),
                      requested_effort=(info.get('requested') or {}).get('effort'))
    if isinstance(res, dict):
        fields.update(ended_by=res.get('ended_by'), budget_used_fraction=res.get('budget_used_fraction'))
    if not isinstance(run, dict):
        return {'kind': 'infra', 'note': 'development produced no readable run.json', 'fields': fields}
    if run.get('failure') == 'secret_in_evidence':
        return {'kind': 'error', 'note': 'development failed: a key was found in the evidence (redacted); '
                                         'a person must look at it', 'fields': fields}
    oom = None
    if not run.get('ok') or run.get('error') or run.get('failure'):
        why = run.get('error') or run.get('failure') or (res or {}).get('error') or 'run.json ok is false'
        reason = f'{run["reason"]}: ' if run.get('reason') else ''     # e.g. pre_clock_allowance_exceeded
        note = f'development infrastructure failure: {reason}{str(why)[:500]}'
        if isinstance(res, dict) and res.get('exit_reason') == POD_TERMINATED_EXIT:
            # Section 9: an OOM-killed agent container is the agent's own
            # doing and goes on to the normal checks below; every other Pod end stays an infrastructure error
            # with the Pod-end facts in the note, for a person to decide.
            pe = agent_pod_end(dev, res)
            if not run.get('error') and not run.get('failure') and oom_killed(pe):
                oom = pe
            else:
                return {'kind': 'infra', 'note': f'{note}; {pod_end_facts(pe)}', 'fields': fields}
        else:
            return {'kind': 'infra', 'note': note, 'fields': fields}
    if run.get('cleanup_all_gone') is not True:
        return {'kind': 'infra', 'note': 'development cleanup not confirmed by UID', 'fields': fields}
    if not isinstance(res, dict):
        return {'kind': 'infra', 'note': 'development produced no readable result.json', 'fields': fields}
    sub = res.get('submission') or {}
    path = sub.get('path')
    if sub.get('valid') is not True and res.get('submission_check_unavailable') is True:
        # the last submission was refused because the submit-time check itself could not
        # run (not the agent's fault): an infrastructure error, never an invalid submission.
        return {'kind': 'infra', 'note': 'submission check unavailable: the last submission was refused because the '
                                         'submit-time check could not run '
                                         f'(ended_by={res.get("ended_by")}, final={res.get("final")}): '
                                         f'{str(sub.get("reason"))[:400]}',
                'fields': fields}
    if oom is not None:
        return oom_outcome(dev, res, fields)
    if sub.get('valid') is not True or not path:
        return {'kind': 'invalid', 'note': 'no valid final submission at the end of the session '
                                           f'(ended_by={res.get("ended_by")}, final={res.get("final")})',
                'fields': fields}
    p = (dev / path).resolve()
    pruned = False
    if dev.resolve() not in p.parents or not p.is_dir() or (dev / path).is_symlink():
        why = (pruned_submission(dev, path, _accepted_sha(res, (res.get('final') or {}).get('n')))
               if dev.resolve() in p.parents and not (dev / path).is_symlink() and not p.exists()
               and (dev.parent / PRUNED_FILE).exists() else 'not pruned')
        if why is not None:
            return {'kind': 'infra', 'note': f'final submission path {path!r} is not a directory of the run'
                                             + (f' ({why})' if why != 'not pruned' else ''), 'fields': fields}
        pruned = True       # section 12: deleted by the evidence backup, accounted for by PRUNED.json
    src = (res.get('final') or {}).get('source') or sub.get('mode')
    return {'kind': 'ok', 'note': f'final submission {path} ({src})', 'submission': p, 'fields': fields,
            **({'pruned': True} if pruned else {})}


def _recomputed_total(ov: dict):
    """The total from the evaluation's ``run.json`` (first-pass rule, now the cross-check): its ``score``, or for
    D6.4 (run.json carries no total; tasks/d6.py C2Evaluation) the mean of the per-case ``score_percent``."""
    if 'score' in ov or 'aggregate' in ov:
        s = ov.get('score')
        return float(s) if type(s) in (int, float) else None
    per = [(r or {}).get('score_percent') for r in (ov.get('results') or {}).values()]
    if per and all(type(v) in (int, float) for v in per):
        return float(sum(per) / len(per))
    return None


# substrings of an evaluation's top-level ``run.json`` ``error`` that name a gate/evaluation Pod
# which could not start or vanished while its loader ran (tasks/d5_2.py raises ``gate infrastructure error: <reason>``;
# the public evaluation code's ``PodStartFailed`` (reason ``pod_start_failed``) and the ``... disappeared while waiting
# for the loader`` text of a preempted Pod end up in it). Matched only where the evaluation has no case results.
INFRA_EVALUATION_MARKERS = ('gate infrastructure error', 'PodStartFailed', 'pod_start_failed',
                            'disappeared while waiting for the loader')


def _infra_evaluation_error(text) -> bool:
    """True when the evaluation's top-level error text names a Pod that could not start or vanished while loading."""
    return isinstance(text, str) and any(m in text for m in INFRA_EVALUATION_MARKERS)


def evaluation_outcome(ev_dir: Path, corpus: list, cases: list) -> dict:
    """``{status, score, note}`` from ``evaluation_result.json`` (the returned dict, written by the public
    ``evaluate``) and the evaluation's ``run.json`` (cross-check)."""
    ov = read_json(ev_dir / 'run.json')
    er = read_json(ev_dir / 'evaluation_result.json')
    n, total = len(cases), len(corpus)
    if not isinstance(ov, dict):
        return {'status': 'infra_error', 'score': None, 'note': 'evaluation produced no readable run.json'}
    pre = ov.get('prevalidation')
    if isinstance(pre, dict) and pre.get('ok') is False:
        return {'status': 'invalid_submission', 'score': None,
                'note': f'evaluation rejected the submission: {str(pre.get("reason"))[:500]}'}
    if ov.get('cleanup_all_gone') is not True:
        return {'status': 'infra_error', 'score': None, 'note': 'evaluation cleanup not confirmed by UID'}
    results = ov.get('results')
    if not isinstance(results, dict):
        if ov.get('error'):
            text = str(ov['error'])
            if _infra_evaluation_error(text):
                return {'status': 'infra_error', 'score': None,
                        'note': f'evaluation infrastructure error: {text[:500]}'}
            return {'status': 'error', 'score': None, 'note': f'evaluation error: {text[:500]}'}
        return {'status': 'infra_error', 'score': None, 'note': 'evaluation has no case results'}
    bad = {c: (r or {}).get('error') or 'not ok' for c, r in results.items() if not (r or {}).get('ok')}
    if bad:
        c = next(iter(bad))
        return {'status': 'infra_error', 'score': None,
                'note': f'{len(bad)} case(s) ended in an infrastructure error, first {c}: {str(bad[c])[:400]}'}
    if ov.get('error'):
        return {'status': 'error', 'score': None, 'note': f'evaluation error: {str(ov["error"])[:500]}'}
    if sorted(results) != sorted(cases) or list(ov.get('cases') or cases) != list(cases):
        return {'status': 'error', 'score': None, 'note': f'evaluation ran {sorted(results)} instead of {cases}'}
    if n != total or set(cases) != set(corpus):
        return {'status': 'submitted_eval_pending', 'score': None, 'note': f'partial: {n}/{total} cases'}
    if ov.get('aggregate') == 'partial':
        return {'status': 'error', 'score': None, 'note': 'full evaluation reported aggregate "partial"'}
    recomputed = _recomputed_total(ov)
    agg = ov.get('aggregate')
    # The total's name: a D5/D4 chain returns {'score', 'result': {'primary_metric', ...}}; D6.4 has no aggregate.
    rule = ((agg.get('primary_metric') or (agg.get('result') or {}).get('primary_metric')) if isinstance(agg, dict)
            else (agg or 'mean of case score_percent'))
    named = f'total = {rule} ' if isinstance(rule, str) and rule else 'total '
    if isinstance(er, dict):
        # The evaluate command records the official score as 'score' and the evaluation's own (frozen-scale) total
        # as 'evaluation_score' (official_score.py); the total checked here and rescaled below is the latter.
        s = er.get('evaluation_score') if 'evaluation_score' in er else er.get('score')
        if type(s) not in (int, float) or not math.isfinite(s):
            return {'status': 'error', 'score': None, 'note': f'evaluation_result.json has no total ({s!r})'}
        if recomputed is None or abs(float(s) - recomputed) > TOTAL_TOLERANCE:
            return {'status': 'infra_error', 'score': None,
                    'note': f'total differs: evaluation_result.json {float(s)!r} vs run.json {recomputed!r}'}
        return {'status': 'scored', 'score': float(s),
                'note': f'{total}/{total} cases; {named}(evaluation_result.json; run.json cross-check equal)'}
    if recomputed is None:
        return {'status': 'error', 'score': None, 'note': 'full evaluation without a total score'}
    return {'status': 'scored', 'score': recomputed,
            'note': f'{total}/{total} cases; {named}(run.json; no evaluation_result.json)'}


def rescaled_outcome(task: str, ev_dir: Path, cases: list, res: dict) -> dict:
    """D5.1-D5.5, D4.1-D4.5, D6.1-D6.5 (``c2_scales.TABLE``): the official score at the per-group metric
    scales, recomputed from the stored judge reports; ``<eval dir>/rescale.json`` holds
    old and new scores per case and in total. The judge's own (old-scale) total goes into the note. A task whose
    new scale is pending (``c2_scales.pending``; none at present) keeps its score at the frozen scales and the note says
    so. Any other task: ``res`` unchanged."""
    from caesrbench.agentpod.tasks import c2_scales as cs
    if res['status'] != 'scored':
        return res
    if cs.pending(task) is not None:
        why = cs.pending(task)
        return {**res, 'note': (f'{res["note"]}; score at the frozen metric scales: the new per-group scale of '
                                f'{task} is pending in {cs.TABLE_VERSION} ({why["reason"]}; {why["by"]}, {why["since"]})')}
    if not cs.applies(task):
        return res
    old = res['score']
    try:
        out = cs.rescale_evaluation(task, ev_dir, cases, stored_total=old)
    except (ValueError, OSError, KeyError, TypeError) as exc:      # RescaleError is a ValueError
        write_atomic(ev_dir / cs.RESULT_FILE, {'schema': cs.SCHEMA, 'task': task, 'table_version': cs.TABLE_VERSION,
                                               'error': f'{type(exc).__name__}: {exc}', 'total': {'stored_old': old}})
        kind = ('metric scales pending' if isinstance(exc, cs.PendingScale) else
                'rescale exactness check failed' if isinstance(exc, cs.RescaleMismatch) else 'rescale failed')
        return {'status': 'infra_error', 'score': None,
                'note': f'{res["note"]}; {kind}: {str(exc)[:500]}; judge total at the old scales {old!r}'}
    write_atomic(ev_dir / cs.RESULT_FILE, out)
    new = out['total']['new']
    return {'status': 'scored', 'score': new,
            'note': (f'{res["note"]}; score at the per-group metric scales {cs.TABLE_VERSION} ({cs.FORMULA}; '
                     f'{cs.RESULT_FILE}), recomputed from the stored judge reports; old-scale score {old!r}; '
                     f'every stored case score reproduced at its own scales within {cs.TOLERANCE} (max difference '
                     f'{out["max_abs_diff"]!r}; equal within tolerance, not necessarily bit-identical: summation order)')}


# --------------------------------------------------------------------------- --eval-accepted-after-session-error
# Section 8 (ported from c1_official): a development
# session that ended with an error because the agent's own container stopped answering or ended (after a submission
# was accepted) is the agent's doing; the last accepted submission is evaluated and the score recorded with a note,
# no new attempt.
SESSION_ERROR_SWITCH = '--eval-accepted-after-session-error'
SESSION_ERROR_MARKER = 'EVAL_AFTER_SESSION_ERROR.json'
SESSION_ERROR_SAVED = 'record_before_eval_after_session_error.json'
SESSION_ERROR_META = 'eval_after_session_error'      # the key in attempt.json
# Names the common code uses for "the agent Pod/container was terminated"; extend here.
AGENT_POD_TERMINATED = ('agent_pod_terminated',)
# The controller's poll of the agent container timed out (the container no longer answers).
POLL_TIMEOUT_ERROR = re.compile(r'^StepTimeout: container command \(poll\) did not finish within \d+(\.\d+)? s$')
SESSION_SENTENCE_HEAD = 'session ended early: agent container ended ('


def agent_container_ended(result: dict | None) -> str | None:
    """The development error text when ``result`` (a development ``result.json``) says the session ended
    because the agent container stopped answering or was ended, else None (same rule as ``c1_official``). Two
    accepted shapes: (1) ``exit_reason == 'error'`` and ``error`` matches :data:`POLL_TIMEOUT_ERROR`; (2) any of
    ``exit_reason``, ``ended_by``, ``early_exit_reason``, ``failure`` is a name of :data:`AGENT_POD_TERMINATED`,
    or ``error`` starts with one (``exit_reason`` may be anything)."""
    if not isinstance(result, dict):
        return None
    err = result.get('error')
    err = err if isinstance(err, str) else None
    if result.get('exit_reason') == 'error' and err is not None and POLL_TIMEOUT_ERROR.match(err):
        return err
    for name in AGENT_POD_TERMINATED:
        if err is not None and err.startswith(name):
            return err
        if name in (result.get('exit_reason'), result.get('ended_by'), result.get('early_exit_reason'),
                    result.get('failure')):
            return err or name
    return None


def final_copy(dev: Path, result: dict) -> Path | None:
    """The kept copy of ``result['final']`` under ``dev/submissions/`` (as ``c1_official._final_copy`` finds it:
    ``submission.path`` first, then ``0*<n>-*``); a resolved directory directly in ``dev/submissions``."""
    final = result.get('final')
    if not isinstance(final, dict) or final.get('n') is None:
        return None
    sub = result.get('submission') or {}
    cand = []
    if sub.get('path'):
        cand.append(dev / sub['path'])
    sd = dev / 'submissions'
    if sd.is_dir():
        cand += sorted(p for p in sd.iterdir() if p.is_dir() and re.fullmatch(rf'0*{int(final["n"])}-.*', p.name))
    for c in cand:
        if c.is_symlink():
            continue
        c = c.resolve()
        if c.is_dir() and c.parent == sd.resolve():
            return c
    return None


def final_outcome(adir: Path, meta: dict) -> dict:
    """:func:`development_outcome`, except for an attempt released by section 8 (``attempt.json`` carries
    :data:`SESSION_ERROR_META`): its development infrastructure failure is replaced by the final accepted
    submission named there, provided the evidence still shows the same session error (run.json without
    error/failure, cleanup confirmed, :func:`agent_container_ended`) and the copy is a directory of
    ``dev/submissions``. Without that key: exactly :func:`development_outcome`."""
    dev = adir / 'dev'
    out = development_outcome(dev)
    info = (meta or {}).get(SESSION_ERROR_META)
    if not isinstance(info, dict) or out['kind'] != 'infra':
        return out
    run, res = read_json(dev / 'run.json'), read_json(dev / 'result.json')
    if not (isinstance(run, dict) and isinstance(res, dict) and run.get('cleanup_all_gone') is True
            and not run.get('error') and not run.get('failure') and agent_container_ended(res)):
        return out
    relp = str(info.get('final_copy') or '')
    p = dev / relp
    bad = (not relp or '..' in Path(relp).parts or Path(relp).is_absolute() or p.is_symlink()
           or p.resolve().parent != (dev / 'submissions').resolve())
    pruned = (not bad and not p.exists() and (adir / PRUNED_FILE).exists()
              and pruned_submission(dev, relp, info.get('final_sha256')) is None)
    if bad or not (p.is_dir() or pruned):
        return {**out, 'note': f'{out["note"]}; the accepted submission {relp!r} named in attempt.json '
                               f'{SESSION_ERROR_META} is not a directory of dev/submissions'}
    return {'kind': 'ok', 'note': f'final submission {relp} (explicit)', 'submission': p.resolve(),
            'fields': out['fields'], **({'pruned': True} if pruned else {})}


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)                 # signal 0: existence check only, nothing is sent
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _last_attempt(base: Path) -> int | None:
    return max((int(m.group(1)) for p in (base.iterdir() if base.is_dir() else [])
                if (m := re.fullmatch(r'attempt-([0-9]+)', p.name))), default=None)


def session_error_checks(rpath: Path, cur, n: int, adir: Path, meta: dict, reason, base: Path,
                         lock_held_here: bool) -> tuple[dict | None, str]:
    """Conditions 1a-4 of section 8 (read only). Returns ``(info, '')`` or ``(None, 'condition <x>: ...')``."""
    from caesrbench.agentpod.session import tree_manifest
    dev = adir / 'dev'
    saved, marker = adir / SESSION_ERROR_SAVED, adir / SESSION_ERROR_MARKER
    cur = cur if isinstance(cur, dict) else {}
    status, eval_dir = cur.get('status'), cur.get('eval_dir') or ''
    # a retry after a failed evaluation of this switch: saved copy, marker and attempt.json key all there
    retry = (saved.is_file() and marker.is_file() and isinstance(meta.get(SESSION_ERROR_META), dict)
             and bool(eval_dir))
    last = _last_attempt(base)
    checks: dict = {}
    # 1a record
    checks['1a'] = {'record': str(rpath), 'status': status, 'attempt': cur.get('attempt'), 'requested_attempt': n,
                    'last_attempt': last, 'eval_dir': eval_dir, 'saved_copy_exists': saved.exists(),
                    'retry_after_failed_override_evaluation': retry}
    if not rpath.is_file():
        return None, f'condition 1a: no record at {rpath}'
    if status != 'infra_error' or cur.get('attempt') != n or last != n:
        return None, (f'condition 1a: record {rpath} has status {status!r} and attempt {cur.get("attempt")!r}; '
                      f'needed infra_error of attempt {n}, the last attempt of the cell ({last})')
    if eval_dir and not retry:
        return None, (f'condition 1a: record {rpath} has eval_dir {eval_dir!r}: that is a failed evaluation, '
                      'use plain --eval-only')
    if (saved.exists() or saved.is_symlink()) and not retry:
        return None, f'condition 1a: {saved} exists already (never overwritten); nothing done'
    # 1b evaluation directories / phases
    names = [p.name for p in eval_dirs(adir)]
    ev_phases = [p.get('eval_dir') for p in meta.get('phases') or [] if p.get('eval_dir')]
    checks['1b'] = {'eval_dirs': names, 'eval_phases': ev_phases}
    if (names or ev_phases) and not retry:
        return None, f'condition 1b: {adir} already has evaluation directories {names} / phases {ev_phases}'
    # 1c development files
    run, result = read_json(dev / 'run.json'), read_json(dev / 'result.json')
    checks['1c'] = {'run_json': isinstance(run, dict), 'result_json': isinstance(result, dict),
                    'cleanup_all_gone': run.get('cleanup_all_gone') if isinstance(run, dict) else None}
    if not isinstance(run, dict) or not isinstance(result, dict):
        return None, f'condition 1c: dev/run.json or dev/result.json missing or unreadable in {adir}'
    if run.get('cleanup_all_gone') is not True:
        return None, f'condition 1c: dev/run.json cleanup_all_gone is {run.get("cleanup_all_gone")!r}, not true'
    # 1d no live process of the attempt (C2: the cell lock held here; development finished; *.pid files dead)
    pids = {}
    for f in sorted(adir.glob('*.pid')):
        try:
            text = f.read_text().strip()
        except OSError:
            continue
        if re.fullmatch(r'\d+', text) and int(text) > 0:
            pids[f.name] = {'pid': int(text), 'alive': _pid_alive(int(text))}
    checks['1d'] = {'cell_lock_held_by_this_command': bool(lock_held_here),
                    'development_unfinished': dev_unfinished(adir), 'pid_files': pids}
    alive = {k: v['pid'] for k, v in pids.items() if v['alive']}
    if not lock_held_here or alive or dev_unfinished(adir):
        return None, (f'condition 1d: cell lock held here {bool(lock_held_here)}, development unfinished '
                      f'{dev_unfinished(adir)}, live process of the attempt {alive}')
    # 1e key scan
    scan = run.get('key_scan_run_dir')
    hits = scan.get('hits') if isinstance(scan, dict) else None
    checks['1e'] = {'key_scan_run_dir_hits': hits}
    if not (isinstance(hits, int) and not isinstance(hits, bool) and hits == 0):
        return None, f'condition 1e: dev/run.json key_scan_run_dir.hits is {hits!r}, not 0'
    # 2a final
    final = result.get('final')
    fn = final.get('n') if isinstance(final, dict) else None
    checks['2a'] = {'final': final}
    if not (isinstance(fn, int) and not isinstance(fn, bool)) or final.get('source') != 'explicit':
        return None, f'condition 2a: result.json final is {final!r}; needed an integer n and source explicit'
    # 2b accepted entry
    entry = next((s for s in (result.get('submissions') or []) if isinstance(s, dict) and s.get('n') == fn), None)
    sha = (entry or {}).get('sha256')
    checks['2b'] = {'n': fn, 'accepted': (entry or {}).get('accepted'), 'sha256': sha}
    if entry is None or entry.get('accepted') is not True or not (isinstance(sha, str) and sha):
        return None, f'condition 2b: submission #{fn} in result.json is {entry!r}; needed accepted true and a sha256'
    # 2c/2d kept copy and its digest
    if (adir / 'PRUNED.json').exists():
        checks['2d'] = {'pruned': True}
        return None, (f'condition 2d: {adir / "PRUNED.json"} exists (local submission copies were removed by '
                      'the backup): restore the copy from the backup first')
    copy = final_copy(dev, result)
    checks['2c'] = {'final_copy': copy.relative_to(dev.resolve()).as_posix() if copy is not None else None}
    if copy is None:
        return None, f'condition 2c: no kept copy of submission #{fn} under {dev / "submissions"}'
    digest = tree_manifest(copy)[0]
    listed_file = copy.parent / f'{copy.name}.files.json'
    listed = (read_json(listed_file) or {}) if listed_file.is_file() else None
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
    return {'final_n': fn, 'final_sha256': sha, 'final_copy': copy.relative_to(dev.resolve()).as_posix(),
            'development_error': err, 'budget_used_fraction': result.get('budget_used_fraction'),
            'checks': checks, 'retry': retry}, ''


def save_before_session_error_eval(rpath: Path, adir: Path, info: dict, reason: str, root: Path) -> None:
    """The record as it was (byte copy, only the first time; never overwritten) and the marker file."""
    data = rpath.read_bytes()
    saved, marker = adir / SESSION_ERROR_SAVED, adir / SESSION_ERROR_MARKER
    if not saved.exists():
        tmp = adir / f'.{saved.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp'
        with open(tmp, 'xb') as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.link(tmp, saved)             # fails (FileExistsError) rather than replace an existing copy
        os.unlink(tmp)
    previous = read_json(marker) if marker.is_file() else None
    out = {'utc': utc(), 'reason': reason, 'previous_record_sha256': hashlib.sha256(saved.read_bytes()).hexdigest(),
           'previous_record_file': saved.name, 'final_n': info['final_n'], 'final_sha256': info['final_sha256'],
           'final_copy': rel(adir / 'dev' / info['final_copy'], root),
           'development_error': info['development_error'], 'budget_used_fraction': info['budget_used_fraction'],
           'checks': info['checks']}
    if previous is not None:            # a retry after a failed override evaluation keeps the earlier marker
        out['replaced_record_sha256'] = hashlib.sha256(data).hexdigest()
        out['earlier'] = previous
    write_atomic(marker, out)


def session_error_sentence(info: dict, reason: str) -> str:
    """The note sentence of an evaluation after a session error (C1's wording plus ``not re-run``; C2 records
    have no note length limit, so nothing is clipped)."""
    frac = info.get('budget_used_fraction')
    pct = (f'{frac * 100:.1f}%' if isinstance(frac, (int, float)) and not isinstance(frac, bool) else 'unknown')
    reason = ' '.join(str(reason).split())
    err = ' '.join(str(info.get('development_error') or '').split())
    return (f'{SESSION_SENTENCE_HEAD}{err}); budget used {pct}; evaluated submission #{info["final_n"]}, '
            f'the last accepted; not re-run; {reason}')


def switch_supported(snap_dir: Path) -> bool:
    """The snapshot's own c2_official.py knows section 8 (else the command runs from the work tree)."""
    f = Path(snap_dir) / 'src' / 'caesrbench' / 'agentpod' / 'tasks' / 'c2_official.py'
    return f.is_file() and not f.is_symlink() and SESSION_ERROR_META.encode() in f.read_bytes()


# --------------------------------------------------------------------------- --add-note (section 10)
NOTE_ADDENDA = 'note_addenda'       # the key in attempt.json
ADD_NOTE_MAX = 500
ADD_NOTE_BY = 'manual --add-note'


def addenda_parts(meta: dict) -> list:
    """The note parts of ``attempt.json`` ``note_addenda``, in order: ``note added <YYYY-MM-DD>: <text>``."""
    return [f'note added {str(x.get("added_utc") or "")[:10]}: {x.get("text")}'
            for x in (meta or {}).get(NOTE_ADDENDA) or [] if isinstance(x, dict)]


def check_note_text(text) -> None:
    if not isinstance(text, str) or not text.strip():
        raise UsageError('--add-note: the text is empty')
    if '\n' in text or '\r' in text:
        raise UsageError('--add-note: the text contains a line break')
    if len(text) > ADD_NOTE_MAX:
        raise UsageError(f'--add-note: the text has {len(text)} characters, more than {ADD_NOTE_MAX}')


# --------------------------------------------------------------------------- the record from evidence
# --------------------------------------------------------------------------- --reevaluate-scored (section 11)
REEVAL_SWITCH = '--reevaluate-scored'
REEVAL_KEY = 'reevaluation'                 # the phase key in attempt.json
REEVAL_SAVED = 'record_before_reevaluation-{k}.json'
REEVAL_MAX_REASON = 500
REEVAL_STATUSES = ('scored', 'invalid_submission')


def live_phases(meta: dict) -> list:
    """The phases that make the record: every phase except re-evaluations that are not ``done`` (running or
    failed). Without re-evaluations: all phases, unchanged."""
    return [p for p in (meta or {}).get('phases') or []
            if not isinstance(p.get(REEVAL_KEY), dict) or p[REEVAL_KEY].get('state') == 'done']


def last_eval_phase(meta: dict) -> dict | None:
    return next((p for p in reversed(live_phases(meta)) if p.get('eval_dir')), None)


def reeval_sentence(rv: dict) -> str:
    return (f're-evaluated {str(rv.get("started_utc"))[:10]} with the code of commit {str(rv.get("commit"))[:8]} '
            f'(reason: {rv.get("reason")}); previous result {rv.get("previous_status")} {rv.get("previous_score")!r} '
            f'from {rv.get("previous_eval_dir")} (code {str(rv.get("previous_commit"))[:8]}) kept in '
            f'{rv.get("saved_record")}')


def reeval_supported(snap_dir: Path) -> bool:
    """The snapshot's own c2_official.py knows section 11 (it can take the hand-over of this mode)."""
    f = Path(snap_dir) / 'src' / 'caesrbench' / 'agentpod' / 'tasks' / 'c2_official.py'
    return f.is_file() and not f.is_symlink() and REEVAL_SWITCH.encode() in f.read_bytes()


# --------------------------------------------------------------------------- --eval-with-commit (section 13)
EWC_SWITCH = '--eval-with-commit'
EWC_KEY = 'eval_with_commit'                # the phase key in attempt.json
EWC_SAVED = 'record_before_eval_with_commit-{k}.json'
EWC_STATUSES = ('infra_error',)
EWC_TASKS_DIR = 'src/caesrbench/agentpod/tasks'
EWC_FILES = ('src/caesrbench/agentpod/evaluate_c2.py', 'src/caesrbench/agentpod/evaluate.py',
             'src/caesrbench/agentpod/session.py')
EWC_TREES = ('src/caesrbench/tasks', 'src/caesrbench/runtime')
EWC_SHOW = 10                               # differing paths named in a refusal
# Top-level task modules of the OTHER categories (C1: d1-d3, C3: d7-d9, C4: d10-d12, and the c1/c3/c4 modules):
# a C2 evaluation does not import them, so a difference there must not block a C2 cell. Matched on the base name;
# ``d1`` needs a following ``_``/``.`` so it never takes ``d10``-``d12`` (listed on their own) and nothing that
# starts with ``d4``/``d5``/``d6`` or ``c2`` is excluded.
EWC_OTHER_CATEGORY = re.compile(r'^(?:c1|c3|c4)[_.]|^d(?:1|2|3|7|8|9|10|11|12)[_.]')


EWC_BASE_BRANCH = site_config.BASE_BRANCH        # C must be an ancestor of this branch (reviewer requirement)


def is_ancestor(root: Path, commit: str, branch: str) -> bool | None:
    """``git merge-base --is-ancestor <commit> <branch>`` in ``root`` (read-only): True/False, or None when the
    branch or the commit cannot be resolved (or git fails otherwise)."""
    try:
        b = resolve_commit(root, f'refs/heads/{branch}')
        h = resolve_commit(root, commit)
    except (UsageError, OSError):
        return None
    try:
        rc = subprocess.run(['git', '-C', str(root), '--no-optional-locks', 'merge-base', '--is-ancestor', h, b],
                            capture_output=True).returncode
    except OSError:
        return None
    return True if rc == 0 else False if rc == 1 else None


def ewc_check_ancestor(c) -> None:
    """Section 13: refused (exit 2, nothing started) unless ``--commit`` is an ancestor of
    :data:`EWC_BASE_BRANCH`."""
    ok = is_ancestor(c.root, c.args.commit, EWC_BASE_BRANCH)
    if ok is None:
        raise UsageError(f'{EWC_SWITCH} refused: cannot resolve --commit {c.args.commit!r} or the branch '
                         f'{EWC_BASE_BRANCH} in {c.root}; nothing done')
    if not ok:
        raise UsageError(f'{EWC_SWITCH} refused: --commit {c.args.commit} is not an ancestor of {EWC_BASE_BRANCH} '
                         f'(git merge-base --is-ancestor); nothing done')


def ewc_supported(snap_dir: Path) -> bool:
    """The snapshot's own c2_official.py knows section 13 (it can take the hand-over of this mode)."""
    f = Path(snap_dir) / 'src' / 'caesrbench' / 'agentpod' / 'tasks' / 'c2_official.py'
    return f.is_file() and not f.is_symlink() and EWC_SWITCH.encode() in f.read_bytes()


def _content_id(p: Path) -> str:
    return f'link:{os.readlink(p)}' if p.is_symlink() else 'sha256:' + hashlib.sha256(p.read_bytes()).hexdigest()


def task_defining_files(snap_dir: Path, task: str, excluded: set | None = None) -> dict:
    """``{relative path: content id}`` of the task-defining files of a snapshot (section 13): the tree
    ``tasks/overrides/<task>``, every ``tasks/*.py`` except ``c2_official.py`` and the other categories' modules
    (:data:`EWC_OTHER_CATEGORY`; their paths are added to ``excluded``), ``evaluate_c2.py``, ``evaluate.py``,
    ``session.py`` and the trees ``src/caesrbench/tasks``, ``src/caesrbench/runtime``.
    ``__pycache__``/``*.pyc`` are skipped; a symbolic link counts by its target text (never followed)."""
    top = Path(snap_dir)
    out = {}

    def add(relp: str) -> None:
        p = top / relp
        if p.is_symlink() or p.is_file():
            out[relp] = _content_id(p)
            return
        if not p.is_dir():
            return
        for dirpath, dirnames, names in os.walk(p):
            d = Path(dirpath)
            keep = []
            for n in sorted(dirnames):
                if n == '__pycache__':
                    continue
                if (d / n).is_symlink():
                    out[(d / n).relative_to(top).as_posix()] = _content_id(d / n)
                else:
                    keep.append(n)
            dirnames[:] = keep
            for n in sorted(names):
                if not n.endswith('.pyc'):
                    out[(d / n).relative_to(top).as_posix()] = _content_id(d / n)
    add(f'{EWC_TASKS_DIR}/overrides/{task}')
    tasks_dir = top / EWC_TASKS_DIR
    for p in sorted(tasks_dir.glob('*.py')) if tasks_dir.is_dir() else []:
        if p.name == 'c2_official.py':
            continue
        if EWC_OTHER_CATEGORY.match(p.name):
            if excluded is not None:
                excluded.add(p.relative_to(top).as_posix())
            continue
        out[p.relative_to(top).as_posix()] = _content_id(p)
    for relp in (*EWC_FILES, *EWC_TREES):
        add(relp)
    return out


def compare_task_files(snap_a: Path, snap_b: Path, task: str) -> dict:
    """``{"compared": n, "different": [paths], "excluded": m}`` over the union of both snapshots' task-defining
    files (a file present in one snapshot only is different); ``excluded``: other categories' top-level task
    modules left out (:data:`EWC_OTHER_CATEGORY`, union of both sides)."""
    skipped = set()
    a, b = task_defining_files(snap_a, task, skipped), task_defining_files(snap_b, task, skipped)
    keys = sorted(set(a) | set(b))
    return {'compared': len(keys), 'different': [k for k in keys if a.get(k) != b.get(k)],
            'excluded': len(skipped)}


def ewc_sentence(ev_name: str, commit: str, reason: str, attempt_commit, compared: int) -> str:
    return (f'evaluation {ev_name} run with the code of commit {commit} ({EWC_SWITCH}: {reason}); task-defining '
            f'files identical to the attempt\'s snapshot {str(attempt_commit)[:8]} ({compared} compared)')


def compose_record(*, adir: Path, meta: dict, root: Path, node: str) -> tuple[dict, str | None]:
    """The record of attempt ``adir`` from its evidence only (used after each step and by --rebuild-record, so a
    rebuild reproduces the record). Returns ``(record, next)``: next ``'effort'`` (a real agent's effort step is
    still to run) or ``'eval'`` (the final submission awaits evaluation) or None."""
    task, slug, budget = meta['task'], meta['model_slug'], meta['budget']
    phases = live_phases(meta)
    first = phases[0]
    fake = meta.get('agent') == 'fake'
    rec = {k: None for k in FIELDS}
    rec.update(schema=SCHEMA, task=task, model_slug=slug, budget_seconds=int(budget), attempt=meta['attempt'],
               commit=first.get('commit'), node=node, run_dir=rel(adir / 'dev', root),
               started_utc=first.get('start_utc'))
    entry = meta.get('model_entry') or {}
    if fake:
        rec.update(DRYRUN_FIELDS)
    else:
        rec.update(model=entry.get('display'), model_id=entry.get('model_id'), cli=entry.get('cli'),
                   effort=meta.get('effort'))
    notes = ['dry run with the fake agent'] if fake else []
    out = final_outcome(adir, meta)
    f = out['fields']
    rec.update(ended_by=f.get('ended_by'), budget_used_fraction=f.get('budget_used_fraction'))
    if not fake:
        rec['cli_version'] = f.get('cli_version')
    notes.append(out['note'] + (f' (agent Pod on {f["k8s_node"]})' if f.get('k8s_node') else ''))
    origin = command_sentence(phases)
    if origin:
        notes.append(origin)

    oom = out.get('oom')        # the OOM sentence (evaluated / still to evaluate)
    tail = [oom['pending']] if oom else []
    pruned_part = [PRUNED_SENTENCE] if out.get('pruned') else []     # section 12

    def done(status, extra=(), **kw):
        rec.update(status=status, note='; '.join([*notes, *extra, *tail, *pruned_part,
                                                  *(meta.get('note_carry') or []), *addenda_parts(meta)]), **kw)
        return rec
    if out['kind'] == 'infra':
        return done('infra_error'), None
    if out['kind'] == 'error':
        return done('error'), None
    if out['kind'] == 'invalid':
        notes[-1] = 'no_submission: ' + notes[-1]
        return done('invalid_submission', rule_score=RULE_SCORE_NO_SUBMISSION[task]), None
    if not fake:
        check = read_json(adir / 'effort_check.json')
        if not isinstance(check, dict):
            return done('in_progress', ['effort step pending']), 'effort'
        go, effort, why = effort_decision(check, f.get('requested_effort') or meta.get('effort') or DEFAULT_EFFORT)
        rec['effort'] = effort
        notes.append(why)
        if not go:
            return done('error'), None
    ph = last_eval_phase(meta)
    if ph is None:
        return done('submitted_eval_pending', ['evaluation pending']), 'eval'
    ev = adir / ph['eval_dir']
    rec['eval_dir'] = rel(ev, root)
    if oom:
        tail = [oom['evaluated']]
    pc = ph.get('parallel_cases')
    notes.append(f'parallel cases {pc}' if pc is not None else f'{PARALLEL_ENV} unset (task default)')
    if not eval_finished(ev):
        return done('infra_error', [f'{ev.name}: evaluation did not finish (no evaluation_result.json, no run.json '
                                    'end_utc)']), None
    res = rescaled_outcome(task, ev, ph['cases'], evaluation_outcome(ev, ph['corpus'], ph['cases']))
    extra = [f'{ev.name}: {res["note"]}'] + (['eval-only run'] if ph.get('kind') == 'eval-only' else [])
    if isinstance(ph.get(REEVAL_KEY), dict):
        extra.append(reeval_sentence(ph[REEVAL_KEY]))
    kw = {'score': res['score']}
    if res['status'] == 'invalid_submission':
        kw['rule_score'] = RULE_SCORE_NO_SUBMISSION[task]
    return done(res['status'], extra, **kw), None


# --------------------------------------------------------------------------- evaluation directories
# An evaluation directory is FINISHED when ``evaluation_result.json`` exists (the public ``evaluate`` writes it
# after the class returned, i.e. after its cleanup) or its top-level ``run.json`` has ``end_utc`` (every C2
# class writes it last: c2_stages ``_finish``, evaluate_c2 ``run``). It STARTED Pods when a ``uids.json``,
# ``*.spec.json`` or ``*.load.json`` exists below it. ``ABANDONED.json``: cleaned by --recover-stale.
ABANDONED = 'ABANDONED.json'


def eval_dirs(adir: Path) -> list:
    found = [p for p in adir.iterdir() if p.is_dir() and re.fullmatch(r'eval(-\d+)?', p.name)] \
        if adir.is_dir() else []
    return sorted(found, key=lambda p: int(p.name.split('-')[1]) if '-' in p.name else 1)


def eval_finished(d: Path) -> bool:
    if (d / 'evaluation_result.json').is_file():
        return True
    return bool((read_json(d / 'run.json') or {}).get('end_utc'))


def _started_pods(d: Path) -> bool:
    return any(d.glob('**/uids.json')) or any(d.glob('**/*.spec.json')) or any(d.glob('**/*.load.json'))


def stale_eval_dir(adir: Path) -> Path | None:
    """The first evaluation directory that started Pods, is not finished and not abandoned."""
    for d in eval_dirs(adir):
        if not (d / ABANDONED).exists() and not eval_finished(d) and _started_pods(d):
            return d
    return None


def dev_unfinished(adir: Path) -> bool:
    """The development child started (it writes phases.jsonl first), never wrote run.json, and the attempt was
    not recovered yet (no ``recover_stale.json``)."""
    dev = adir / 'dev'
    return ((dev / 'phases.jsonl').exists() and not (dev / 'run.json').exists()
            and not (adir / 'recover_stale.json').exists())


def eval_state(rec: dict | None) -> bool:
    """Record states in which an unfinished evaluation can exist."""
    rec = rec or {}
    return rec.get('status') == 'submitted_eval_pending' or (rec.get('status') == 'infra_error'
                                                             and bool(rec.get('eval_dir')))


# --------------------------------------------------------------------------- recovery (section 7)
_KIND = {'Pod': 'pod', 'PersistentVolumeClaim': 'pvc', 'pod': 'pod', 'pvc': 'pvc'}


def _dev_run_id(dev: Path) -> str | None:
    for line in (dev / 'phases.jsonl').read_text(errors='replace').splitlines() if (dev / 'phases.jsonl').is_file() \
            else []:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict) and ev.get('run_id'):
            return str(ev['run_id'])
    return None


def recorded_objects(top: Path, rel_to: Path) -> list:
    """Every (kind, name, uid) recorded below ``top`` in ``uids.json`` files: development (``agent_pod`` /
    ``proxy_pod`` named from agent_pod.json/proxy_pod.json, else ``wb-ap-<run id>-agent|proxy``; ``agent_pvcs``)
    and evaluation stages (``pods``, ``pvcs``). Symbolic links are not followed."""
    from caesrbench.agentpod.podspec import NAME_PREFIX
    out = []
    for dirpath, dirnames, names in os.walk(top, followlinks=False):
        if 'uids.json' not in names:
            continue
        f = Path(dirpath) / 'uids.json'
        if f.is_symlink():
            continue
        data = read_json(f) or {}
        where = f.relative_to(rel_to).as_posix()
        run_id = _dev_run_id(f.parent)
        for key, pod_file, suffix in (('agent_pod', 'agent_pod.json', 'agent'), ('proxy_pod', 'proxy_pod.json',
                                                                                  'proxy')):
            if data.get(key):
                name = (((read_json(f.parent / pod_file) or {}).get('metadata')) or {}).get('name')
                name = name or (f'{NAME_PREFIX}{run_id}-{suffix}' if run_id else None)
                out.append({'kind': 'pod', 'name': name, 'uid': data[key], 'source': f'{where}:{key}'})
        for key, kind in (('agent_pvcs', 'pvc'), ('pods', 'pod'), ('pvcs', 'pvc')):
            for name, uid in sorted((data.get(key) or {}).items()):
                if uid:
                    out.append({'kind': kind, 'name': name, 'uid': uid, 'source': f'{where}:{key}'})
    return out


def labelled_objects(kube, order_ids: list) -> list:
    """Pods/PVCs carrying ``caesrbench-agentpod=<order id>`` AND named ``wb-ap-<order id>-...`` (never by label
    alone; others are returned with ``skipped``)."""
    from caesrbench.agentpod.podspec import LABEL_KEY, NAME_PREFIX
    out = []
    for oid in order_ids:
        r = kube.run(['get', 'pods,pvc', '-l', f'{LABEL_KEY}={oid}', '-o', 'json'])
        if r.returncode != 0:
            raise RuntimeError(f'listing {LABEL_KEY}={oid} failed: {r.stderr.decode(errors="replace")[:300]}')
        for item in json.loads(r.stdout or b'{}').get('items') or []:
            meta = item.get('metadata') or {}
            name = meta.get('name') or ''
            out.append({'kind': _KIND.get(item.get('kind'), str(item.get('kind')).lower()), 'name': name,
                        'uid': meta.get('uid'), 'namespace': meta.get('namespace'),
                        'source': f'label {LABEL_KEY}={oid} + name prefix {NAME_PREFIX}{oid}-',
                        'skipped': not name.startswith(f'{NAME_PREFIX}{oid}-')})
    return out


def clean_objects(kube, recorded: list, order_ids: list, *, confirm_timeout: float = 300) -> dict:
    """Delete with the UID precondition (``Kube.delete``) and confirm gone by UID (``Kube.confirm_gone``) every
    recorded object and every label+prefix object of ``order_ids`` (Pods first). ``all_gone`` only when every
    one is confirmed and a final label+prefix listing is empty."""
    report = {'order_ids': list(order_ids), 'started_utc': utc(), 'objects': [], 'skipped_foreign': [],
              'errors': []}
    objs: dict = {}
    for o in recorded:
        objs.setdefault((o['kind'], o['uid']), {**o, 'sources': []})['sources'].append(o['source'])
    try:
        labelled = labelled_objects(kube, order_ids)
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
            o['confirmed_gone'] = bool(kube.confirm_gone(o['name'], uid, kind, timeout=confirm_timeout))
        except Exception as exc:  # noqa: BLE001
            o.update(confirmed_gone=False, error=f'{type(exc).__name__}: {str(exc)[:300]}')
    report['objects'] = list(objs.values())
    try:
        remaining = [o for o in labelled_objects(kube, order_ids) if not o['skipped']]
    except Exception as exc:  # noqa: BLE001
        remaining = None
        report['errors'].append(f'final label listing: {exc}')
    report['remaining_by_label'] = remaining
    report['all_gone'] = (remaining == [] and not report['errors']
                          and all(o.get('confirmed_gone') for o in report['objects']))
    report['ended_utc'] = utc()
    return report


def _default_kube():
    from caesrbench.agentpod.backend import get_backend
    return get_backend()


RUN_LABEL_KEY = 'caesrbench-agentpod-run'          # runner.RUN_LABEL: the per-run label the public sweep uses
INTENT_FILES = ('intents.jsonl', 'sim_intents.jsonl')   # sweep.INTENT_FILE; sim_companion's file


def intent_files(top: Path) -> list:
    """Every intent record file below ``top`` (development run dir, each evaluation dir and its stages)."""
    out = []
    for dirpath, _, names in os.walk(top, followlinks=False):
        for n in sorted(names):
            if n in INTENT_FILES and not (Path(dirpath) / n).is_symlink():
                out.append(Path(dirpath) / n)
    return sorted(out)


def _sweep_in_process(kube, path: Path) -> dict:
    """The public sweep of the CURRENT work tree (``sweep.sweep_file``, by name and by run label AND prefix)."""
    import asyncio
    from caesrbench.agentpod import sweep as sweep_mod
    return asyncio.run(sweep_mod.sweep_file(kube, path, label_key=RUN_LABEL_KEY))


def run_sweeps(*, files: list, snap_dir: Path | None, kube, root: Path, runner, log_dir: Path) -> dict:
    """The public sweep once per intent file. Branches:
    - ``snapshot``: the attempt's snapshot has ``caesrbench/agentpod/sweep.py`` (taken at or after a32024ca):
      ``python3 -B -m caesrbench.agentpod.sweep --intents <file>`` from that snapshot, like the other
      snapshot-bound children; its printed JSON is the result;
    - ``work-tree``: the snapshot predates the sweep: the current work tree's ``sweep.sweep_file`` in this process.
    (With no intent file at all the caller keeps the old label + name-prefix query instead: ``supplementary``.)
    ``clean`` only when every sweep ran and reported ``clean``; a failed sweep is never clean."""
    has_sweep = snap_dir is not None and (Path(snap_dir) / 'src/caesrbench/agentpod/sweep.py').is_file()
    out = {'branch': 'snapshot' if has_sweep else 'work-tree', 'snapshot': str(snap_dir) if snap_dir else None,
           'results': []}
    for k, f in enumerate(files):
        row = {'intents': rel(f, root)}
        try:
            if has_sweep:
                log = log_dir / f'sweep-{utc().replace(":", "")}-{k}.log'
                rc = runner([sys.executable, '-B', '-m', 'caesrbench.agentpod.sweep', '--intents', str(f)],
                            root=root, snap_dir=snap_dir, log=log)
                text = log.read_text(errors='replace')
                body = text[text.index('\n') + 1:] if text.startswith('# ') else text
                res = json.loads(body[body.index('{'):])
                row.update(rc=rc, log=rel(log, root))
            else:
                res = _sweep_in_process(kube, f)
            row['result'] = res
            row['clean'] = bool(res.get('clean')) and all(s.get('status') == 'clean'
                                                          for s in (res.get('sweeps') or {}).values())
        except Exception as exc:  # noqa: BLE001 - a failed sweep is never clean
            row.update(clean=False, error=f'{type(exc).__name__}: {str(exc)[:300]}')
        out['results'].append(row)
    out['clean'] = all(r['clean'] for r in out['results'])
    return out


def recover_stale(*, rpath: Path, base: Path, root: Path, kube_factory, runner=run_child) -> int:
    """``--recover-stale`` (the caller holds the cell lock, so no owner is alive):
    (a) record ``in_progress`` or its attempt's development left unfinished: delete by UID everything the attempt
        recorded, then the public sweep for every intent file of the attempt; all confirmed and every sweep
        ``clean`` -> ``infra_error``;
    (b) record ``submitted_eval_pending`` (or evaluation ``infra_error``) with an unfinished evaluation directory:
        the same for that evaluation directory; status unchanged, note sentence appended, ``ABANDONED.json``.
    An old attempt without any intent file (taken before a32024ca) keeps the earlier supplementary query (order-id
    label AND run name prefix) instead of the sweep. Anything else: exit 2. A deletion not confirmed, a sweep not
    ``clean`` (``unknown``/``not_clean``) or a failed sweep: exit 4, record unchanged."""
    rec = read_json(rpath)
    if not isinstance(rec, dict):
        print(f'refused: --recover-stale: no record {rpath}', file=sys.stderr)
        return EXIT_USAGE
    adir = base / f'attempt-{rec.get("attempt")}'
    meta = read_json(adir / 'attempt.json')
    if not isinstance(meta, dict):
        print(f'refused: --recover-stale: {adir} has no attempt.json', file=sys.stderr)
        return EXIT_USAGE
    stale = stale_eval_dir(adir) if eval_state(rec) else None
    reeval_phase = None
    if stale is None and rec.get('status') in REEVAL_STATUSES:     # section 11: an unfinished re-evaluation
        cand = stale_eval_dir(adir)
        reeval_phase = next((p for p in meta.get('phases') or [] if cand is not None
                             and p.get('eval_dir') == cand.name and isinstance(p.get(REEVAL_KEY), dict)), None)
        stale = cand if reeval_phase is not None else None
    case_a = rec.get('status') == 'in_progress' or dev_unfinished(adir)
    if not case_a and stale is None:
        print(f'refused: --recover-stale acts on an in_progress record (or unfinished development) or on a '
              f'submitted_eval_pending / evaluation infra_error record with an unfinished evaluation directory; '
              f'{rpath} is {rec.get("status")!r}', file=sys.stderr)
        return EXIT_USAGE
    phases = meta.get('phases') or []
    snap = (root / phases[0]['snapshot']) if phases and phases[0].get('snapshot') else None
    kube = kube_factory()
    scope = adir if case_a else stale
    if case_a:
        order_ids = sorted({p['order_id'] for p in phases if p.get('order_id')})
    else:
        order_ids = sorted({p['order_id'] for p in phases if p.get('eval_dir') == stale.name and p.get('order_id')})
    files = intent_files(scope)
    # With intent files: recorded UIDs here, then the public sweep (no own label query). Without (old attempt):
    # the earlier supplementary query by order-id label AND run name prefix.
    report = {'case': 'a' if case_a else 'b', 'attempt': rel(adir, root),
              **({} if case_a else {'eval_dir': stale.name}),
              **clean_objects(kube, recorded_objects(scope, adir), [] if files else order_ids)}
    if files:
        report['supplementary'] = None
        report['sweep'] = run_sweeps(files=files, snap_dir=snap, kube=kube, root=root, runner=runner,
                                     log_dir=adir / 'console')
        report['all_gone'] = bool(report['all_gone'] and report['sweep']['clean'])
    else:
        report['supplementary'] = 'order-id label AND run name prefix (old attempt: no intent file)'
        report['sweep'] = None
        if not order_ids:
            report['errors'].append(f'no order id recorded for {scope.name} in attempt.json')
            report['all_gone'] = False
    if case_a:
        evidence = adir / 'recover_stale.json'
        if evidence.exists():
            evidence = adir / f'recover_stale-{utc().replace(":", "")}.json'
    else:
        evidence = adir / f'recover_stale-{stale.name}.json'
    write_atomic(evidence, report)
    if not report['all_gone']:
        print(f'recovery incomplete: see {evidence}; record left as it was', file=sys.stderr)
        return EXIT_INCOMPLETE
    if case_a:
        rec.update(status='infra_error', score=None,
                   note='stale in_progress: owner process gone; pods cleaned by UID')
        write_record(rpath, rec)
        print(json.dumps({'record': str(rpath), 'status': 'infra_error', 'recovered': 'a', 'evidence': str(evidence)}))
        return EXIT_OK
    write_atomic(stale / ABANDONED, {'abandoned_utc': utc(), 'evidence': evidence.name,
                                     'reason': 'evaluation owner died; its Pods and volumes were deleted by UID '
                                               'with --recover-stale; a later --eval-only uses a new directory'})
    if reeval_phase is not None:        # section 11: the record is the original one and stays as it is
        if reeval_phase[REEVAL_KEY].get('state') != 'done':
            reeval_phase[REEVAL_KEY].update(state='failed', failure='owner died; cleaned with --recover-stale')
        write_atomic(adir / 'attempt.json', meta)
        print(json.dumps({'record': str(rpath), 'status': rec['status'], 'recovered': 'b-reevaluation',
                          'evidence': str(evidence)}))
        return EXIT_OK
    sentence = f'stale evaluation cleaned by UID: {stale.name}'
    meta['note_carry'] = [*(meta.get('note_carry') or []), sentence]
    write_atomic(adir / 'attempt.json', meta)
    rec['note'] = f'{rec["note"]}; {sentence}' if rec.get('note') else sentence
    write_record(rpath, rec)
    print(json.dumps({'record': str(rpath), 'status': rec['status'], 'recovered': 'b', 'evidence': str(evidence)}))
    return EXIT_OK


# --------------------------------------------------------------------------- cleanup (section 8)
def _tree_manifest(top: Path) -> dict:
    """``{relative path: sha256}`` of the regular files below ``top`` (None when a symlink or special file is
    found)."""
    out = {}
    for dirpath, dirnames, names in os.walk(top, followlinks=False):
        for n in dirnames + names:
            p = Path(dirpath) / n
            if p.is_symlink() or not (p.is_dir() or p.is_file()):
                return None
        for n in names:
            p = Path(dirpath) / n
            out[p.relative_to(top).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _bytes(p: Path) -> int:
    if p.is_symlink() or p.is_file():
        return p.lstat().st_size
    seen, total = set(), 0
    for dirpath, _, names in os.walk(p):
        for n in names:
            st = os.lstat(os.path.join(dirpath, n))
            if (st.st_dev, st.st_ino) not in seen:
                seen.add((st.st_dev, st.st_ino))
                total += st.st_size
    return total


def _freed(top: Path, dele: list) -> tuple[int, int]:
    """``(bytes freed by deleting the paths ``dele``, bytes kept)`` under ``top``; each inode counted once; an
    inode with any link outside ``dele`` is kept."""
    dele_s = [str(Path(d)) for d in dele]
    sizes, outside = {}, set()
    for dirpath, _, names in os.walk(top):
        for n in names:
            path = os.path.join(dirpath, n)
            st = os.lstat(path)
            key = (st.st_dev, st.st_ino)
            sizes[key] = st.st_size
            if not any(path == d or path.startswith(d + os.sep) for d in dele_s):
                outside.add(key)
    freed = sum(v for k, v in sizes.items() if k not in outside)
    return freed, sum(v for k, v in sizes.items() if k in outside)


# The four kinds --cleanup may delete (section 6); everything else is kept.
KIND_BUNDLE = 'development bundle copy (the pinned bundle is identified by hash in run.json agent_info)'
KIND_STORE = ('evaluation content store / hard-linked static inputs (reproducible from the task package by the '
              'sha256 in inputs.json / materials-inventory.json)')
KIND_SUBMISSION_COPY = 'duplicate copy of the final submission (content identical; the frozen final copy stays)'
KIND_OUTPUTS = ('candidate execution outputs (the judge report and the hashes in execution-record.json / case.json '
                'stay)')


def cleanup_plan(attempt_dir: Path) -> dict:
    """Exact paths (relative to the attempt dir) that ``--cleanup`` may delete once the record is ``scored`` or
    ``invalid_submission``, and what is kept. Read-only."""
    a = Path(attempt_dir)
    deletable, keep = [], []

    def add(lst, p: Path, reason: str):
        if p.exists() or p.is_symlink():
            lst.append({'path': p.relative_to(a).as_posix(), 'bytes': _bytes(p), 'reason': reason})
    dev = a / 'dev'
    res = read_json(dev / 'result.json') or {}
    sub = res.get('submission') or {}
    final = dev / sub['path'] if sub.get('valid') and sub.get('path') else None
    final_manifest = _tree_manifest(final) if final is not None and final.is_dir() and not final.is_symlink() \
        else None
    add(deletable, dev / 'bundle', KIND_BUNDLE)
    if dev.is_dir():
        for p in sorted(dev.iterdir()):
            if p.name != 'bundle':
                add(keep, p, 'final accepted submission and run evidence' if p.name == 'submissions'
                    else 'agent logs' if p.name == 'agent_logs' else 'run evidence')
    for ev in eval_dirs(a):
        host = ev / 'host'
        if host.is_dir():
            for p in sorted(host.iterdir()):
                if p.name == 'runtime-bin':
                    continue                     # generated launchers: small, not one of the four kinds
                if p.is_dir() and not p.is_symlink():
                    add(deletable, p, KIND_STORE)
        for relp in ('inputs/submission', 'new-submission/accepted/artifact'):
            p = ev / relp
            if p.is_dir() and not p.is_symlink():
                same = final_manifest is not None and _tree_manifest(p) == final_manifest
                add(deletable if same else keep, p,
                    KIND_SUBMISSION_COPY if same else 'submission copy that is not identical to the final one')
        cases = ev / 'cases'
        if cases.is_dir():
            for c in sorted(cases.iterdir()):
                if not c.is_dir() or c.is_symlink():
                    continue
                for p in sorted(c.rglob('*')):
                    if not p.is_dir() or p.is_symlink():
                        continue
                    if p.name in ('static', 'stage-tree') and p.parent.parent == c:
                        add(deletable, p, KIND_STORE)
                    elif (p.name == 'outputs' and p.parent.name == 'execution' and p.parent.parent == c) or \
                            (p.name == 'execution-outputs' and p.parent == c):
                        add(deletable, p, KIND_OUTPUTS)
        dele_ev = [a / d['path'] for d in deletable if d['path'].startswith(ev.name + '/')]
        keep.append({'path': ev.name, 'bytes': _freed(ev, dele_ev)[1],
                     'reason': 'evaluation evidence (run.json, evaluation_result.json, inputs.json, uids/cleanup, '
                               'per-case case.json, reports, comparisons, logs, stage results, launchers) minus '
                               'the deletable paths listed'})
    for name, why in (('console', 'console logs of the child processes'), ('attempt.json', 'attempt metadata'),
                      ('effort_check.json', 'effort step result')):
        add(keep, a / name, why)
    freed, kept = _freed(a, [a / d['path'] for d in deletable]) if a.is_dir() else (0, 0)
    return {'schema': 'caesrbench-agentpod/c2-cleanup-plan/2', 'attempt_dir': str(a), 'utc': utc(),
            'final_submission': final.relative_to(a).as_posix() if final is not None else None,
            'total_bytes': freed + kept, 'deletable_bytes': freed, 'kept_bytes': kept,
            'bytes_note': 'per-item bytes count hard links once within the item; deletable_bytes counts only files '
                          'all of whose links lie in deletable paths (what deleting them all frees)',
            'deletable_after_scored_record': deletable, 'keep': keep}


class CleanupRefused(Exception):
    pass


def _inside(adir: Path, relp: str) -> Path:
    """The path ``adir/relp`` after checks: relative, no ``..``, no symbolic link in any component, resolving
    inside ``adir``."""
    if not relp or relp.startswith('/') or '..' in Path(relp).parts or '\\' in relp:
        raise CleanupRefused(f'not an exact relative path: {relp!r}')
    cur = adir
    for part in Path(relp).parts:
        cur = cur / part
        if cur.is_symlink():
            raise CleanupRefused(f'symbolic link in path: {relp}')
    real = Path(os.path.realpath(cur))
    if real != adir.resolve() / relp or adir.resolve() not in real.parents:
        raise CleanupRefused(f'path resolves outside the attempt directory: {relp}')
    return cur


def run_cleanup(adir: Path) -> dict:
    """Delete exactly the paths of ``<attempt>/cleanup_plan.json`` (``deletable_after_scored_record``): first a
    manifest of every file (relative path, bytes, sha256) is written and kept, then each listed file is unlinked
    and each enumerated directory removed bottom-up with ``rmdir`` (fails on anything not enumerated). Refuses
    (nothing deleted) on a symbolic link, a path outside the attempt directory or a special file."""
    adir = Path(adir)
    plan = read_json(adir / 'cleanup_plan.json')
    if not isinstance(plan, dict) or not isinstance(plan.get('deletable_after_scored_record'), list):
        raise CleanupRefused(f'{adir}/cleanup_plan.json missing or unreadable')
    files, dirs = [], []
    for item in plan['deletable_after_scored_record']:
        top = _inside(adir, str(item.get('path')))
        if not top.exists():
            continue
        if top.is_file():
            files.append(top)
            continue
        if not top.is_dir():
            raise CleanupRefused(f'not a file or directory: {item["path"]}')
        dirs.append(top)
        for dirpath, dirnames, names in os.walk(top, followlinks=False):
            for n in dirnames:
                p = Path(dirpath) / n
                if p.is_symlink():
                    raise CleanupRefused(f'symbolic link: {p.relative_to(adir)}')
                dirs.append(p)
            for n in names:
                p = Path(dirpath) / n
                if p.is_symlink() or not p.is_file():
                    raise CleanupRefused(f'symbolic link or special file: {p.relative_to(adir)}')
                files.append(p)
    manifest = {'schema': 'caesrbench-agentpod/c2-cleanup-manifest/1', 'attempt_dir': str(adir), 'utc': utc(),
                'plan_utc': plan.get('utc'),
                'files': [{'path': p.relative_to(adir).as_posix(), 'bytes': p.lstat().st_size,
                           'sha256': hashlib.sha256(p.read_bytes()).hexdigest()} for p in files],
                'directories': [p.relative_to(adir).as_posix() for p in dirs]}
    mpath = adir / 'cleanup_manifest.json'
    if mpath.exists():
        mpath = adir / f'cleanup_manifest-{utc().replace(":", "")}.json'
    write_atomic(mpath, manifest)
    deleted = 0
    for p in files:
        os.unlink(p)
        deleted += 1
    for p in sorted(dirs, key=lambda q: len(q.parts), reverse=True):
        os.rmdir(p)
    return {'manifest': mpath.name, 'files_deleted': deleted, 'directories_removed': len(dirs),
            'bytes_listed': sum(f['bytes'] for f in manifest['files'])}


# --------------------------------------------------------------------------- plan (section 5)
# Evaluation shape per task, read from the evaluation classes (pods/GPUs alive per case at one time; Pods started
# per case), the stage limits (seconds; warm-ups included, 300 s each where the stage has one) and the measured
# per-case wall time:
#   exec_gpu  GPUs of one case's execution Pod: profile gpu_count of the 'execution' stage unless the class's
#             stage_gpu overrides it (judges are stage_gpu 0 everywhere). D4.x/D5.1/D5.3/D6.1: profile 1;
#             D5.4: stage_gpu execution 0 (d5_4.py:581, EXEC_RESOURCES gpu=0 :115); D5.5: profile compile+execution
#             in one Pod, 1; D5.2: stage_gpu {'gate': 1, 'execution': 1, 'judge': 0} (d5_2.py:353); D6.2/D6.3/D6.5:
#             profile execution 0; D6.4: CPU-only (c2-par REPORT "Peak alive": D6.4 4 Pods / 0 GPUs).
#   case_pods Pods alive at once in one case: 1 (execution, then judge: c2_stages.py:604/648 holding(ctx, 1, ..));
#             D6.5 2 (solver + execution Pod, d6_5.py:447 holding(ctx, 2, ..)).
#   stage_pods Pods started per case: 2 (execution + judge); D6.5 3.
#   gate      D5.2 only: one gate Pod (1 GPU) BEFORE the cases (d5_2.py:578, GATE_SECONDS 1200 :69, warm-up 300
#             :483); measured gate = c2-d52/eval-1 wall 1070.7 s - its one case 560.8 s = 509.9 s.
#   limits    per case, seconds: execution + judge active seconds (static_input profile / d5_time_policy profiles
#             / D5.2 EXECUTION_SECONDS 1200 + JUDGE_SECONDS 600 :71-72 / D6.5 limit + 60 for the material Pod
#             d6_5.py:252,324) plus warm-ups (c2_d5.py:338,386 D5.1/D5.3 exec+judge; d5_4.py:420 exec; d5_5.py:421,469
#             exec+judge; d5_2.py:496 exec).
#   typical_case measured wall seconds of one case: c2-par REPORT par-4 per-case means (D4.1 252, D5.1 256, D6.4
#             263; these include the slot contention of 4 cases at once); otherwise the case wall_seconds of the
#             one-case baseline evidence of c2-opened/ORDER.md (dirs below, run.json results.<case>.wall_seconds).
EVAL_SHAPE = {
    #        exec_gpu case_pods stage_pods limits typical_case  source of typical_case
    'D4.1': (1, 1, 2, 1200 + 600, 252.0, 'c2-par par-4 mean'),
    'D4.2': (1, 1, 2, 1200 + 600, 317.5, 'c2-d4e/D4.2-run1'),
    'D4.3': (1, 1, 2, 180 + 300, 263.1, 'c2-d4e/D4.3-run1'),
    'D4.4': (1, 1, 2, 180 + 300, 334.7, 'c2-d4e/D4.4-run1'),
    'D4.5': (1, 1, 2, 1200 + 600, 286.7, 'c2-d4db/D4.5-eval-1'),
    'D5.1': (1, 1, 2, 1200 + 600 + 300 + 300, 256.0, 'c2-par par-4 mean'),
    'D5.2': (1, 1, 2, 1200 + 600 + 300, 560.8, 'c2-d52/eval-1'),
    'D5.3': (1, 1, 2, 1200 + 600 + 300 + 300, 228.0, 'c2-d53/eval-1'),
    'D5.4': (0, 1, 2, 1200 + 600 + 300, 366.9, 'c2-d54/eval-2-r2'),
    'D5.5': (1, 1, 2, 1200 + 600 + 300 + 300, 385.2, 'c2-clean/d55-reg'),
    'D6.1': (1, 1, 2, 1200 + 600, 580.4, 'c2-d6a/d61-eval-2'),
    'D6.2': (0, 1, 2, 1200 + 600, 933.5, 'c2-clean/d62-h1b'),
    'D6.3': (0, 1, 2, 1200 + 600, 195.1, 'c2-d6a/d63-eval-1'),
    'D6.4': (0, 1, 2, 1200 + 600, 263.0, 'c2-par par-4 mean'),
    'D6.5': (0, 2, 3, 1260 + 600, 473.1, 'c2-clean/d65-n1'),
}
GATE = {'D5.2': {'pods': 1, 'gpus': 1, 'limit': 1200 + 300, 'typical': 509.9}}
POD_OVERHEAD_SECONDS = 180      # start-up incl. material load and teardown per stage Pod (same value as c1_official)
CORPUS_SIZE = 12                # every C2 corpus has 12 cases (c2-official REPORT, checked for all 15 tasks)
# Default --parallel-cases (c2-par REPORT "Recommendation"): 4 per evaluation; D6.5 3 (2 Pods per case + judge).
DEFAULT_PARALLEL = {**{t: 4 for t in TASKS}, 'D6.5': 3}
PLAN_KEYS = ('task', 'model_slug', 'budget_seconds', 'phase', 'dev', 'eval', 'node', 'existing_status',
             'owner_alive', 'stale_eval')


def dev_shape(task: str) -> dict:
    """Development Pods/GPUs from the task's TaskSpec: agent Pod + proxy Pod + companions."""
    from types import SimpleNamespace
    from caesrbench.agentpod.tasks.registry import get_task
    spec = get_task(task)
    comps = list(spec.companions(SimpleNamespace(run_dir=None, seconds=1.0, remind_lead=600.0, order_id='plan')))
    return {'gpus': int(spec.dev_resources.gpu or 0), 'pods': 2 + len(comps)}


def eval_shape(task: str, parallel: int) -> dict:
    exec_gpu, case_pods, stage_pods, limits, typical_case, _ = EVAL_SHAPE[task]
    waves = math.ceil(CORPUS_SIZE / parallel)
    gate = GATE.get(task)
    pods_peak = max(case_pods * parallel, gate['pods'] if gate else 0)
    gpus_peak = max(exec_gpu * case_pods * parallel, gate['gpus'] if gate else 0)
    worst = waves * (limits + POD_OVERHEAD_SECONDS * stage_pods)
    typical = waves * typical_case if typical_case is not None else None
    if gate:
        worst += gate['limit'] + POD_OVERHEAD_SECONDS
        typical = typical + gate['typical'] if typical is not None else None
    return {'gpus_peak': gpus_peak, 'pods_peak': pods_peak,
            'typical_seconds': round(typical) if typical is not None else None, 'worst_seconds': int(worst)}


# --------------------------------------------------------------------------- arguments
def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog='python3 -m caesrbench.agentpod.tasks.c2_official', description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--task', required=True, choices=TASKS)
    ap.add_argument('--model-slug', required=True, choices=SLUGS)
    ap.add_argument('--budget', required=True, type=int,
                    help='1800 or 3600 under the official records root; any positive integer elsewhere')
    ap.add_argument('--agent', default=None, help='fake (with dryrun-fake) or the route of the slug (optional)')
    ap.add_argument('--effort', default=DEFAULT_EFFORT, help='reasoning effort (validated by routes.check_effort)')
    ap.add_argument('--script', type=Path)
    ap.add_argument('--fake-file', type=Path, action='append', default=[])
    ap.add_argument('--commit', default=None, help='source commit (default HEAD)')
    ap.add_argument('--allow-dirty-snapshot', action='store_true')
    ap.add_argument('--records-root', type=Path, default=Path('results/records'))
    ap.add_argument('--work-dir', type=Path, default=DEFAULT_WORK_DIR,
                    help='snapshots, probe logs and runs/ (default .cache/harbor/agentpod/c2-official)')
    ap.add_argument('--cases', default=None)
    ap.add_argument('--parallel-cases', type=int, default=None,
                    help=f'{PARALLEL_ENV} for the evaluation child (default per task)')
    ap.add_argument('--seconds', type=float, default=None, help=f'dry runs only ({DRYRUN_SLUG})')
    ap.add_argument('--attempt', type=int, default=None)
    ap.add_argument('--rerun', action='store_true',
                    help='replace a scored / invalid_submission / submitted_eval_pending record with a new attempt')
    ap.add_argument('--dev-only', action='store_true')
    ap.add_argument('--eval-only', action='store_true')
    ap.add_argument('--rebuild-record', action='store_true',
                    help='rewrite the record of --attempt N from its evidence (no Pod, no child run)')
    ap.add_argument('--plan-only', action='store_true')
    ap.add_argument('--recover-stale', action='store_true')
    ap.add_argument('--cleanup', action='store_true',
                    help='with --attempt N alone: clean that attempt; with a run: clean it at the end')
    ap.add_argument('--add-note', default=None, metavar='TEXT',
                    help='with --attempt N alone: append TEXT to the note of the record of attempt N durably '
                         f'(attempt.json {NOTE_ADDENDA}), then rewrite the record as --rebuild-record does')
    ap.add_argument(SESSION_ERROR_SWITCH, action='store_true',
                    help='with --eval-only --attempt N only (and --reason): evaluate the last accepted submission of '
                         'an attempt whose development session ended with an error because the agent container '
                         'stopped answering or was ended (record infra_error, no evaluation yet); refused unless '
                         'every condition of section 8 holds. With --plan-only: the plan of --eval-only, nothing '
                         'checked, started or written')
    ap.add_argument(REEVAL_SWITCH, action='store_true',
                    help='with --eval-only --attempt N --reason TEXT --commit C only: re-evaluate the final accepted '
                         'submission of a scored/invalid_submission record with the evaluation code of commit C '
                         '(section 11); the original record is saved and restored if the evaluation does not end '
                         'in scored/invalid_submission')
    ap.add_argument('--accept-changed-result', action='store_true',
                    help='with --rebuild-record and --reason only: let the rebuild change the status or score of a '
                         'scored/invalid_submission record (the old record is saved as record_before_rebuild-<k>.json)')
    ap.add_argument(EWC_SWITCH, action='store_true',
                    help='with --eval-only --attempt N --reason TEXT --commit C only: evaluate the final submission '
                         'of an infra_error record with the code of commit C (section 13); refused unless the '
                         "task-defining files of C's snapshot equal those of the attempt's snapshot")
    ap.add_argument('--reason', help=f'required with {SESSION_ERROR_SWITCH}, {REEVAL_SWITCH}, {EWC_SWITCH} or '
                                     "--accept-changed-result (and only with one of them): why; it goes into the "
                                     "record's note and the evidence")
    args = ap.parse_args(argv)
    args.commit_given = args.commit is not None
    if args.commit is None:
        args.commit = 'HEAD'
    return args


def check_usage(args, root: Path) -> None:
    """Every refusal that needs no file and no child (nothing is created before it)."""
    fake = args.model_slug == DRYRUN_SLUG
    if fake:
        if args.agent not in (None, 'fake'):
            raise UsageError(f'{DRYRUN_SLUG} runs only the fake agent (not --agent {args.agent})')
        args.agent = 'fake'
    else:
        if args.agent == 'fake':
            raise UsageError(f'the fake agent runs only under --model-slug {DRYRUN_SLUG}, never a real model slug')
        route, model, _ = _routes.select_model(None, None, args.model_slug)
        if args.agent not in (None, route):
            raise UsageError(f'--model-slug {args.model_slug} belongs to route {route}, not --agent {args.agent}')
        args.agent = route
        try:
            _routes.check_effort(route, model, args.effort)       # the public validation of the level
        except ValueError as exc:
            raise UsageError(f'refused before anything was created: {exc}') from None
        if args.script or args.fake_file:
            raise UsageError('--script/--fake-file are for the fake agent')
        if args.seconds is not None:
            raise UsageError(f'--seconds is for dry runs with {DRYRUN_SLUG} only')
    rr = (args.records_root if args.records_root.is_absolute() else root / args.records_root).resolve()
    args.records_root = rr
    args.work_dir = (args.work_dir if args.work_dir.is_absolute() else root / args.work_dir).resolve()
    official = (root / 'results' / 'records').resolve()
    if args.budget < 1:
        raise UsageError(f'--budget must be a positive integer, not {args.budget}')
    if (rr == official or official in rr.parents) and args.budget not in BUDGETS:
        raise UsageError(f'--budget {args.budget}: the official records root takes only {BUDGETS} '
                         '(use another records root, e.g. results/records-phase2, for other budgets)')
    if fake and not is_dryrun_root(rr):
        raise UsageError(f'fake-agent records go only under a {DRYRUN_ROOT_NAME} root (e.g. --records-root '
                         f'results/{DRYRUN_ROOT_NAME}), not {rr}')
    if args.effort != DEFAULT_EFFORT and not is_dryrun_root(rr):
        raise UsageError(f'a record with requested effort {args.effort!r} may be written only under a '
                         f'{DRYRUN_ROOT_NAME} root')
    if args.seconds is not None and args.seconds <= 0:
        raise UsageError('--seconds must be positive')
    if args.attempt is not None and args.attempt < 1:
        raise UsageError('--attempt must be >= 1')
    if args.parallel_cases is not None and args.parallel_cases < 1:
        raise UsageError('--parallel-cases must be >= 1')
    if args.dev_only and args.eval_only:
        raise UsageError('--dev-only and --eval-only exclude each other')
    if args.eval_accepted_after_session_error:
        if not args.eval_only:
            raise UsageError(f'{SESSION_ERROR_SWITCH} needs --eval-only')
        if not (args.reason or '').strip():
            raise UsageError(f'condition 4: {SESSION_ERROR_SWITCH} needs a non-empty --reason')
        if args.cases:
            raise UsageError(f'{SESSION_ERROR_SWITCH} evaluates all cases (no --cases)')
    elif args.reevaluate_scored:
        if not args.eval_only:
            raise UsageError(f'{REEVAL_SWITCH} needs --eval-only')
        r = args.reason or ''
        if not r.strip() or '\n' in r or '\r' in r or len(r) > REEVAL_MAX_REASON:
            raise UsageError(f'{REEVAL_SWITCH} needs a non-empty one-line --reason of at most {REEVAL_MAX_REASON} '
                             'characters')
        if not args.commit_given:
            raise UsageError(f'{REEVAL_SWITCH} needs --commit C (the commit whose evaluation code is used)')
        if args.cases or args.rerun or args.cleanup or args.dev_only:
            raise UsageError(f'{REEVAL_SWITCH} evaluates all cases and takes no --cases/--rerun/--cleanup')
    elif args.eval_with_commit:
        if not args.eval_only:
            raise UsageError(f'{EWC_SWITCH} needs --eval-only')
        r = args.reason or ''
        if not r.strip() or '\n' in r or '\r' in r or len(r) > REEVAL_MAX_REASON:
            raise UsageError(f'{EWC_SWITCH} needs a non-empty one-line --reason of at most {REEVAL_MAX_REASON} '
                             'characters')
        if not args.commit_given:
            raise UsageError(f'{EWC_SWITCH} needs --commit C (the commit whose code evaluates)')
        if args.cases or args.rerun or args.cleanup or args.dev_only:
            raise UsageError(f'{EWC_SWITCH} evaluates all cases and takes no --cases/--rerun/--cleanup')
        if args.allow_dirty_snapshot:
            raise UsageError(f'{EWC_SWITCH} evaluates with committed code only (no --allow-dirty-snapshot)')
    elif args.accept_changed_result:
        if not args.rebuild_record:
            raise UsageError('--accept-changed-result needs --rebuild-record')
        r = args.reason or ''
        if not r.strip() or '\n' in r or '\r' in r or len(r) > REEVAL_MAX_REASON:
            raise UsageError('--accept-changed-result needs a non-empty one-line --reason of at most '
                             f'{REEVAL_MAX_REASON} characters')
    elif args.reason is not None:
        raise UsageError(f'--reason is only for {SESSION_ERROR_SWITCH}, {REEVAL_SWITCH}, {EWC_SWITCH} or '
                         '--accept-changed-result')
    if args.accept_changed_result and (args.eval_accepted_after_session_error or args.reevaluate_scored
                                       or args.eval_with_commit):
        raise UsageError('--accept-changed-result goes with --rebuild-record only')
    if args.reevaluate_scored and args.eval_accepted_after_session_error:
        raise UsageError(f'{REEVAL_SWITCH} and {SESSION_ERROR_SWITCH} exclude each other')
    if args.eval_with_commit and (args.reevaluate_scored or args.eval_accepted_after_session_error):
        raise UsageError(f'{EWC_SWITCH} excludes {REEVAL_SWITCH} and {SESSION_ERROR_SWITCH}')
    if args.eval_only and args.commit_given and not (args.reevaluate_scored or args.eval_with_commit):
        # section 13 (1): --eval-only alone evaluates from the attempt's own snapshot; --commit is never ignored
        raise UsageError(f'--eval-only --attempt N evaluates with the attempt\'s own snapshot, so --commit '
                         f'{args.commit} would be ignored: to evaluate an infra_error attempt with the code of a '
                         f'commit use {EWC_SWITCH} --reason TEXT --commit C ({REEVAL_SWITCH} for a scored/'
                         'invalid_submission record), or drop --commit; nothing done')
    if args.add_note is not None:
        check_note_text(args.add_note)
        if args.attempt is None:
            raise UsageError('--add-note needs --attempt N')
        if (args.dev_only or args.eval_only or args.plan_only or args.cleanup or args.rebuild_record
                or args.recover_stale or args.rerun or args.cases or args.eval_accepted_after_session_error
                or args.reevaluate_scored or args.eval_with_commit):
            raise UsageError('--add-note stands alone (with --attempt N)')
    actions = [n for n in ('rebuild_record', 'recover_stale') if getattr(args, n)]
    if len(actions) > 1 or (actions and (args.dev_only or args.eval_only or args.plan_only or args.cleanup)):
        raise UsageError('--rebuild-record and --recover-stale stand alone')
    if args.plan_only and (args.cleanup or args.rerun and args.eval_only):
        raise UsageError('--plan-only takes only the options of the run it plans')
    if (args.eval_only or args.rebuild_record) and args.attempt is None:
        raise UsageError('--eval-only and --rebuild-record need --attempt N')
    if args.eval_only and args.rerun:
        raise UsageError('--eval-only does not take --rerun')
    if args.dev_only and (args.cleanup or args.cases):
        raise UsageError('--dev-only takes no --cleanup/--cases')
    runs = not (args.eval_only or args.rebuild_record or args.recover_stale or args.plan_only
                or args.add_note is not None or (args.cleanup and args.attempt is not None))
    if runs and fake and not args.script:
        raise UsageError('--agent fake needs --script')
    for f in [args.script, *args.fake_file] if runs and fake else []:
        if f is None or not Path(f).is_file():
            raise UsageError(f'missing file {f}')


# --------------------------------------------------------------------------- the command
def next_attempt(base: Path) -> int:
    nums = [int(m.group(1)) for p in (base.iterdir() if base.is_dir() else [])
            if (m := re.fullmatch(r'attempt-([0-9]+)', p.name))]
    return max(nums, default=0) + 1


def claim_attempt(base: Path, n: int | None) -> tuple[int, Path]:
    base.mkdir(parents=True, exist_ok=True)
    for _ in range(100):
        k = n if n is not None else next_attempt(base)
        d = base / f'attempt-{k}'
        try:
            d.mkdir()
        except FileExistsError:
            if n is not None:
                raise UsageError(f'{d} already exists (attempts are never reused)') from None
            continue
        return k, d
    raise RuntimeError('could not claim an attempt directory')


def next_eval_dir(attempt_dir: Path) -> Path:
    for k in range(1, 1000):
        d = attempt_dir / ('eval' if k == 1 else f'eval-{k}')
        try:
            d.mkdir()
            return d
        except FileExistsError:
            continue
    raise RuntimeError('no free eval directory')


class Ctx:
    def __init__(self, args, root, runner, snapshotter, kube_factory):
        self.args, self.root, self.runner, self.snapshotter, self.kube_factory = (args, root, runner, snapshotter,
                                                                                    kube_factory)
        self.node = machine(root)
        self.rpath = record_path(args.records_root, args.budget, args.task, args.model_slug)
        self.base = args.work_dir / 'runs' / str(args.budget) / args.task / args.model_slug
        self.lock = lock_path(root, args.budget, args.task, args.model_slug)
        self.lock_fd = None
        self.command = command_origin(None, root)     # replaced in the second stage / work-tree fallback

    def child(self, argv, *, snap_dir, log, extra_env=None) -> int:
        kw = {'extra_env': extra_env} if extra_env else {}
        return self.runner(argv, root=self.root, snap_dir=snap_dir, log=log, keep_fds=(self.lock_fd,), **kw)


def planned_commit(c: Ctx) -> str:
    """Plan line: the commit whose snapshot the command and its children would run from (read-only: rev-parse
    and ``git --no-optional-locks status``; nothing is built)."""
    a = c.args
    meta = read_json(c.base / f'attempt-{a.attempt}' / 'attempt.json') if a.eval_only else None
    first = ((meta or {}).get('phases') or [{}])[0] if isinstance(meta, dict) else {}
    # a re-evaluation (section 11) and --eval-with-commit (section 13) use the snapshot of --commit, as a run does
    if a.eval_only and not (a.reevaluate_scored or a.eval_with_commit):
        if not first.get('snapshot'):
            return 'commit: no attempt snapshot'
        snap = c.root / first['snapshot']
        how = '' if handover_supported(snap) else ' (snapshot predates the hand-over: the command would run from ' \
                                                   'the work tree)'
        if not how and a.eval_accepted_after_session_error and not switch_supported(snap):
            how = f' (snapshot predates {SESSION_ERROR_SWITCH}: the command would run from the work tree)'
        return f'commit {first.get("commit")} (the attempt\'s snapshot){how}'
    try:
        h = resolve_commit(c.root, a.commit)
        dirty = [l for l in git(c.root, '--no-optional-locks', 'status', '--porcelain', '--untracked-files=all',
                                '--', 'src/caesrbench/agentpod/').splitlines() if l.strip()]
    except (UsageError, subprocess.CalledProcessError, OSError) as exc:
        return f'commit {a.commit!r} not resolvable ({str(exc)[:120]})'
    if a.eval_with_commit:
        try:        # read-only: the commit's own c2_official.py decides where the command itself would run
            own = git(c.root, '--no-optional-locks', 'show', f'{h}:{EWC_TASKS_DIR}/c2_official.py')
        except (subprocess.CalledProcessError, OSError):
            own = ''
        where = 'its snapshot' if EWC_SWITCH in own else \
            f'the work tree (the commit\'s c2_official.py predates {EWC_SWITCH})'
        att = (f'the attempt\'s snapshot {first.get("snapshot")} (commit {first.get("commit")})'
               if first.get('snapshot') else 'the attempt\'s snapshot (none recorded: refused)')
        anc = {True: 'an ancestor of', False: 'NOT an ancestor of (refused, exit 2)',
               None: 'not checkable against (refused, exit 2)'}[is_ancestor(c.root, h, EWC_BASE_BRANCH)]
        tail = (f'{EWC_SWITCH}: evaluation children from the snapshot of commit {h} ({anc} {EWC_BASE_BRANCH}), the '
                f'command itself from {where}; task-defining files compared with {att} before anything starts')
        if dirty and not a.allow_dirty_snapshot:
            return f'{tail}; work tree dirty under src/caesrbench/agentpod/, refused (exit 2)'
        return tail + ('; +dirty (a copy of the work tree)' if dirty else '')
    if not dirty:
        return f'commit {h} (command and children from its snapshot)'
    if a.allow_dirty_snapshot:
        return f'commit {h}+dirty (a copy of the work tree; command and children from it)'
    return f'commit {h}: work tree dirty under src/caesrbench/agentpod/, a run would be refused (exit 2)'


def plan_only(c: Ctx) -> int:
    a = c.args
    phase = 'dev' if a.dev_only else 'eval' if a.eval_only else 'all'
    parallel = a.parallel_cases or DEFAULT_PARALLEL[a.task]
    rec = read_json(c.rpath) if c.rpath.is_file() else None
    status = rec.get('status') if isinstance(rec, dict) else None
    adir = c.base / f'attempt-{rec.get("attempt")}' if isinstance(rec, dict) else None
    held = lock_held(c.lock)
    unfinished_dev = status == 'in_progress' or (adir is not None and dev_unfinished(adir))
    plan = {'task': a.task, 'model_slug': a.model_slug, 'budget_seconds': a.budget, 'phase': phase,
            'dev': dev_shape(a.task), 'eval': eval_shape(a.task, parallel), 'node': c.node,
            'existing_status': status, 'owner_alive': held if unfinished_dev else None,
            'stale_eval': ((stale_eval_dir(adir) is not None and not held) if eval_state(rec) and adir else None)}
    blocks = BLOCKS_EVAL if phase == 'eval' else BLOCKS
    if a.reevaluate_scored:             # section 11: needs a scored / invalid_submission record (nothing checked here)
        blocks = tuple(b for b in BLOCKS_EVAL if b not in REEVAL_STATUSES)
    blocked = held or (status in blocks and not (a.rerun and status != 'in_progress'))
    print(f'{a.task} {a.model_slug} {a.budget}s phase {phase}: development {plan["dev"]["pods"]} Pods / '
          f'{plan["dev"]["gpus"]} GPU(s); evaluation at {parallel} parallel case(s): peak {plan["eval"]["pods_peak"]} '
          f'Pods / {plan["eval"]["gpus_peak"]} GPU(s), ~{plan["eval"]["typical_seconds"]} s typical, '
          f'{plan["eval"]["worst_seconds"]} s worst; record {status}; {planned_commit(c)}; '
          + ('blocked (exit 3)' if blocked else 'would run'))
    print('WB_PLAN=' + json.dumps({k: plan[k] for k in PLAN_KEYS}))
    return EXIT_EXISTS if blocked else EXIT_OK


def finish(c: Ctx, adir: Path, meta: dict) -> tuple[dict, str | None]:
    rec, nxt = compose_record(adir=adir, meta=meta, root=c.root, node=c.node)
    return write_record(c.rpath, rec), nxt


def evaluate_step(c: Ctx, adir: Path, meta: dict, phase: dict, snap_dir: Path, *, write: bool = True,
                  on_dir=None) -> dict | None:
    """Evaluation of the final submission in a new eval directory (record ``submitted_eval_pending`` while it
    runs), then the record from the evidence. ``write=False`` (section 11): only the evaluation, no record.
    ``on_dir(ev)`` (section 13): called with the new directory before ``attempt.json`` is written for it."""
    a = c.args
    dev = final_outcome(adir, meta)
    ev = next_eval_dir(adir)
    parallel = a.parallel_cases or DEFAULT_PARALLEL[a.task]
    phase.update(eval_dir=ev.name, parallel_cases=parallel)
    if on_dir is not None:
        on_dir(ev)
    write_atomic(adir / 'attempt.json', meta)
    cur = read_json(c.rpath) or {}
    if cur.get('attempt') == meta['attempt'] and cur.get('status') in ('submitted_eval_pending', 'infra_error'):
        write_record(c.rpath, dict(cur, eval_dir=rel(ev, c.root),
                                   note=f'{ev.name}: evaluation running (parallel cases {parallel})'))
    argv = [sys.executable, '-B', '-m', 'caesrbench.agentpod.evaluate', '--task', a.task, '--submission',
            str(dev['submission']), '--run-dir', str(ev), '--cases', ','.join(phase['cases']),
            '--order-id', phase['order_id']]
    t = time.monotonic()
    phase['eval_rc'] = c.child(argv, snap_dir=snap_dir, log=adir / 'console' / f'{ev.name}.log',
                               extra_env={PARALLEL_ENV: str(parallel)})
    phase['eval_wall_seconds'] = round(time.monotonic() - t, 3)
    write_atomic(adir / 'attempt.json', meta)
    if not write:
        return None
    rec, _ = finish(c, adir, meta)
    return rec


def _end(c: Ctx, adir: Path, meta: dict, phase: dict, rec: dict, t0: float) -> int:
    phase.update(end_utc=utc(), status=rec['status'], wall_seconds=round(time.monotonic() - t0, 3))
    write_atomic(adir / 'attempt.json', meta)
    write_atomic(adir / 'cleanup_plan.json', cleanup_plan(adir))
    out = {'record': str(c.rpath), 'status': rec['status'], 'score': rec.get('score'), 'attempt_dir': str(adir)}
    if c.args.cleanup and rec['status'] in ('scored', 'invalid_submission'):
        out['cleanup'] = run_cleanup(adir)
    print(json.dumps(out))
    return EXIT_OK


def check_run_blocked(c: Ctx) -> None:
    a = c.args
    cur = read_json(c.rpath) if c.rpath.is_file() else None
    status = cur.get('status') if isinstance(cur, dict) else None
    if status in BLOCKS and not (a.rerun and status != 'in_progress'):
        raise Blocked(f'{c.rpath} already has a record with status {status!r}'
                      + (' (run --recover-stale if its owner is gone)' if status == 'in_progress' else
                         ' (pass --rerun to replace it)'))


def full_run(c: Ctx) -> int:
    a = c.args
    check_run_blocked(c)
    t0 = time.monotonic()
    snap = c.snapshotter(c.root, a.work_dir, a.commit, a.allow_dirty_snapshot)
    pr = probe(a.task, a.model_slug, a.effort, root=c.root, snap_dir=snap['dir'], runner=c.runner,
               keep_fds=(c.lock_fd,), log=a.work_dir / 'probe' / f'{a.task}-{utc()[:19]}-{secrets.token_hex(3)}.log')
    corpus = pr['corpus']
    cases = [x for x in a.cases.split(',') if x] if a.cases else list(corpus)
    unknown = [x for x in cases if x not in corpus]
    if unknown or len(set(cases)) != len(cases):
        raise UsageError(f'unknown or repeated cases {unknown or cases}')
    cases = sorted(cases, key=corpus.index)
    attempt, adir = claim_attempt(c.base, a.attempt)
    (adir / 'console').mkdir()
    order_id = f'c2o-{secrets.token_hex(3)}'
    phase = {'kind': 'dev-only' if a.dev_only else 'full', 'order_id': order_id, 'commit': snap['commit'],
             'snapshot': rel(snap['dir'], c.root), 'snapshot_reused': snap['reused'],
             'snapshot_seconds': snap['seconds'], 'corpus': corpus, 'cases': cases, 'start_utc': utc(),
             'seconds': a.seconds, 'command': c.command}
    meta = {'task': a.task, 'model_slug': a.model_slug, 'budget': a.budget, 'attempt': attempt, 'agent': a.agent,
            'effort': None if a.agent == 'fake' else a.effort, 'model_entry': pr.get('route'),
            'records_path': str(c.rpath), 'phases': [phase]}
    write_atomic(adir / 'attempt.json', meta)
    base = compose_record(adir=adir, meta=meta, root=c.root, node=c.node)[0]
    write_record(c.rpath, dict(base, status='in_progress', score=None, eval_dir=None, ended_by=None,
                               budget_used_fraction=None, note='in progress (development)'))
    dev = adir / 'dev'
    argv = [sys.executable, '-B', '-m', 'caesrbench.agentpod.run', '--task', a.task]
    if a.agent == 'fake':
        argv += ['--agent', 'fake', '--script', str(Path(a.script).resolve())]
        for f in a.fake_file:
            argv += ['--fake-file', str(Path(f).resolve())]
    else:
        argv += ['--model-slug', a.model_slug, '--effort', a.effort]
    seconds = a.seconds if a.seconds is not None else float(a.budget)
    argv += ['--seconds', str(seconds), '--run-dir', str(dev), '--order-id', order_id]
    t = time.monotonic()
    phase['dev_rc'] = c.child(argv, snap_dir=snap['dir'], log=adir / 'console' / 'dev.log')
    phase['dev_wall_seconds'] = round(time.monotonic() - t, 3)
    write_atomic(adir / 'attempt.json', meta)
    rec, nxt = finish(c, adir, meta)
    if nxt == 'effort':
        try:
            run_effort_step(dev, adir, meta['model_entry']['model_id'], a.effort, root=c.root, snap_dir=snap['dir'],
                            runner=c.runner, keep_fds=(c.lock_fd,))
            rec, nxt = finish(c, adir, meta)
        except RuntimeError as exc:
            rec = write_record(c.rpath, dict(rec, status='infra_error', note=f'{rec["note"]}; {exc}'))
            nxt = None
    if nxt == 'eval' and not a.dev_only:
        rec = evaluate_step(c, adir, meta, phase, snap['dir'])
    return _end(c, adir, meta, phase, rec, t0)


def eval_only(c: Ctx) -> int:
    a = c.args
    adir = c.base / f'attempt-{a.attempt}'
    cur = read_json(c.rpath) if c.rpath.is_file() else None
    status = cur.get('status') if isinstance(cur, dict) else None
    if status in BLOCKS_EVAL:
        raise Blocked(f'{c.rpath} already has a record with status {status!r}')
    meta = read_json(adir / 'attempt.json')
    if not isinstance(meta, dict) or not (adir / 'dev').is_dir():
        raise UsageError(f'{adir} is not an attempt of this command')
    override = bool(a.eval_accepted_after_session_error)
    if override:        # section 8: conditions 1a-4 replace the "pending" requirement (nothing written on refusal)
        info, why = session_error_checks(c.rpath, cur, a.attempt, adir, meta, a.reason, c.base,
                                         c.lock_fd is not None)
        if info is None:
            raise UsageError(f'{SESSION_ERROR_SWITCH} refused, {why}; nothing done')
        reason = ' '.join(a.reason.split())
        released = {k: info[k] for k in ('final_n', 'final_sha256', 'final_copy', 'development_error',
                                         'budget_used_fraction')}
        check_meta = dict(meta, **{SESSION_ERROR_META: released})      # in memory until the evaluation starts
    elif not isinstance(cur, dict) or cur.get('attempt') != a.attempt or not (
            status == 'submitted_eval_pending' or (status == 'infra_error' and cur.get('eval_dir'))):
        raise UsageError(f'--eval-only: record {c.rpath} (status {status!r}, attempt '
                         f'{(cur or {}).get("attempt")!r}) is not a submitted_eval_pending (or evaluation '
                         f'infra_error) record of attempt-{a.attempt}')
    else:
        check_meta = meta
    stale = stale_eval_dir(adir)
    if stale is not None:
        raise UsageError(f'{stale} is an unfinished evaluation (Pods were started, no result): run --recover-stale '
                         'for this cell first; nothing done')
    first = meta['phases'][0]
    snap_dir = c.root / first['snapshot']
    if not (snap_dir / 'src').is_dir():
        raise UsageError(f'the attempt\'s snapshot {snap_dir} is missing')
    fo = final_outcome(adir, check_meta)
    if fo['kind'] != 'ok':
        raise UsageError(f'{adir} has no valid final submission to evaluate')
    if fo.get('pruned') or not Path(fo['submission']).is_dir():
        raise UsageError(f'the final submission {fo["submission"]} was deleted by the evidence backup '
                         f'({adir / PRUNED_FILE}): restore the submission from the evidence backup first; nothing done')
    t0 = time.monotonic()
    if meta.get('agent') != 'fake' and read_json(adir / 'effort_check.json') is None:
        try:     # the effort step never ran for this attempt: run it now (a saved answer is always reused)
            run_effort_step(adir / 'dev', adir, meta['model_entry']['model_id'], meta.get('effort') or a.effort,
                            root=c.root, snap_dir=snap_dir, runner=c.runner, keep_fds=(c.lock_fd,))
        except RuntimeError as exc:
            raise UsageError(str(exc)) from None
    cases = [x for x in a.cases.split(',') if x] if a.cases else list(first['corpus'])
    if any(x not in first['corpus'] for x in cases) or len(set(cases)) != len(cases):
        raise UsageError(f'unknown or repeated cases {cases}')
    cases = sorted(cases, key=first['corpus'].index)
    phase = {'kind': 'eval-only', 'order_id': f'c2o-{secrets.token_hex(3)}', 'commit': first.get('commit'),
             'snapshot': first['snapshot'], 'corpus': first['corpus'], 'cases': cases, 'start_utc': utc(),
             'command': c.command}
    if override:
        dev_meta = dict(check_meta, phases=[p for p in meta['phases'] if not p.get('eval_dir')])
        rec, nxt = compose_record(adir=adir, meta=dev_meta, root=c.root, node=c.node)     # nothing written yet
        if rec['status'] == 'error' or nxt != 'eval':
            raise UsageError(f'--eval-only: the effort step of {adir} does not allow an evaluation ({rec["note"]})')
        save_before_session_error_eval(c.rpath, adir, info, reason, c.root)
        meta[SESSION_ERROR_META] = dict(released, reason=reason, released_utc=utc())
        sentence = session_error_sentence(released, reason)
        meta['note_carry'] = [*(x for x in meta.get('note_carry') or [] if not str(x).startswith(
            SESSION_SENTENCE_HEAD)), sentence]
        phase[SESSION_ERROR_META] = True
    meta['phases'].append(phase)
    write_atomic(adir / 'attempt.json', meta)
    rec, nxt = compose_record(adir=adir, meta=meta, root=c.root, node=c.node)
    if rec['status'] == 'error' or nxt == 'effort':
        meta['phases'].pop()
        write_atomic(adir / 'attempt.json', meta)
        raise UsageError(f'--eval-only: the effort step of {adir} does not allow an evaluation ({rec["note"]})')
    rec = evaluate_step(c, adir, meta, phase, snap_dir)
    return _end(c, adir, meta, phase, rec, t0)


def reeval_admission(c: Ctx) -> dict:
    """The read-only admission checks of section 11 that need no snapshot; raises UsageError (one line)."""
    from caesrbench.agentpod.session import tree_manifest
    a = c.args
    adir = c.base / f'attempt-{a.attempt}'
    pre = f'{REEVAL_SWITCH} refused: '
    cur = read_json(c.rpath) if c.rpath.is_file() else None
    if not isinstance(cur, dict):
        raise UsageError(f'{pre}no record {c.rpath}; nothing done')
    last = _last_attempt(c.base)
    if cur.get('attempt') != a.attempt or last != a.attempt:
        raise UsageError(f'{pre}record {c.rpath} points to attempt {cur.get("attempt")!r}; needed attempt '
                         f'{a.attempt}, the last attempt of the cell ({last}); nothing done')
    if cur.get('status') not in REEVAL_STATUSES or not cur.get('eval_dir'):
        raise UsageError(f'{pre}record status {cur.get("status")!r} (eval_dir {cur.get("eval_dir")!r}); needed an '
                         'evaluation-decided scored or invalid_submission record; nothing done')
    meta = read_json(adir / 'attempt.json')
    if not isinstance(meta, dict) or not meta.get('phases') or not (adir / 'dev').is_dir():
        raise UsageError(f'{pre}{adir} is not an attempt of this command; nothing done')
    meta = dict(meta, task=a.task, model_slug=a.model_slug, budget=a.budget, attempt=a.attempt)
    if meta.get('agent') is None:
        meta['agent'] = meta['phases'][0].get('agent')
    prev = last_eval_phase(meta)
    if prev is None or rel(adir / prev['eval_dir'], c.root) != cur.get('eval_dir'):
        raise UsageError(f'{pre}the record\'s eval_dir {cur.get("eval_dir")!r} is not the last successful '
                         f'evaluation of {adir} ({(prev or {}).get("eval_dir")!r}); rebuild the record first; '
                         'nothing done')
    stale = stale_eval_dir(adir)
    if stale is not None:
        raise UsageError(f'{pre}{stale} is an unfinished evaluation (Pods were started, no result): run '
                         '--recover-stale for this cell first; nothing done')
    run, res = read_json(adir / 'dev/run.json'), read_json(adir / 'dev/result.json')
    if not isinstance(run, dict) or not isinstance(res, dict):
        raise UsageError(f'{pre}dev/run.json or dev/result.json unreadable in {adir}; nothing done')
    out = final_outcome(adir, meta)
    copy = out.get('submission')
    if copy is None or not Path(copy).is_dir():
        if (adir / 'PRUNED.json').exists():
            raise UsageError(f'{pre}the final accepted submission is not under {adir / "dev/submissions"} and '
                             f'{adir / "PRUNED.json"} exists: restore the submission from the evidence backup '
                             'first; nothing done')
        raise UsageError(f'{pre}no kept copy of the final accepted submission ({out.get("note")}); nothing done')
    copy = Path(copy)
    m = re.match(r'0*([0-9]+)-', copy.name)
    n = int(m.group(1)) if m else None
    entry = next((s for s in res.get('submissions') or [] if isinstance(s, dict) and s.get('n') == n), None)
    sha = (entry or {}).get('sha256')
    if entry is None or entry.get('accepted') is not True or not sha:
        raise UsageError(f'{pre}submission #{n} ({copy.name}) is not listed as accepted with a sha256 in '
                         'result.json; nothing done')
    digest = tree_manifest(copy)[0]
    listed_file = copy.parent / f'{copy.name}.files.json'
    listed = read_json(listed_file) if listed_file.is_file() else None
    if digest != sha or not isinstance(listed, dict) or listed.get('sha256') != digest:
        raise UsageError(f'{pre}digest of {copy} is {digest}; result.json has {sha}, {listed_file.name} has '
                         f'{(listed or {}).get("sha256")!r}; nothing done')
    scan = run.get('key_scan_run_dir')
    hits = scan.get('hits') if isinstance(scan, dict) else None
    if (scan is not None or meta.get('agent') != 'fake') and not (
            isinstance(hits, int) and not isinstance(hits, bool) and hits == 0):
        raise UsageError(f'{pre}dev/run.json key_scan_run_dir.hits is {hits!r}, not 0; nothing done')
    if meta.get('agent') != 'fake':
        check = read_json(adir / 'effort_check.json')
        go = isinstance(check, dict) and effort_decision(
            check, out['fields'].get('requested_effort') or meta.get('effort') or DEFAULT_EFFORT)[0]
        if not go:
            raise UsageError(f'{pre}the effort check of {adir} does not allow an evaluation; nothing done')
    return {'adir': adir, 'cur': cur, 'prev': prev, 'copy': copy, 'n': n}


def _same_code(commit_a, commit_b) -> bool:
    a, b = str(commit_a or ''), str(commit_b or '')
    return bool(a) and a.split('+')[0] == b.split('+')[0] and a.endswith('+dirty') == b.endswith('+dirty')


def save_before_reevaluation(rpath: Path, adir: Path, pattern: str = REEVAL_SAVED) -> str:
    """``record_before_reevaluation-<k>.json`` (section 13: ``record_before_eval_with_commit-<k>.json``): an
    existing copy with the same bytes is reused, else the next free k (created with a hard link: never
    overwritten)."""
    data = rpath.read_bytes()
    k = 1
    while (adir / pattern.format(k=k)).exists():
        if (adir / pattern.format(k=k)).read_bytes() == data:
            return pattern.format(k=k)
        k += 1
    saved = adir / pattern.format(k=k)
    tmp = adir / f'.{saved.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp'
    with open(tmp, 'xb') as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o644)
    os.link(tmp, saved)
    os.unlink(tmp)
    return saved.name


def commit_snapshot(c: Ctx, switch: str, supported=None) -> dict:
    """The snapshot of ``--commit`` for sections 11 and 13, built (or reused) as a run builds it; with
    ``supported``: refused unless the snapshot's own command knows ``switch``. In the second stage the snapshotter
    returns the snapshot the first stage handed over."""
    a = c.args
    snap = c.snapshotter(c.root, a.work_dir, a.commit, a.allow_dirty_snapshot)
    if supported is not None and not supported(snap['dir']):
        raise UsageError(f'{switch} refused: the snapshot of commit {snap["commit"]} does not support {switch}; '
                         'nothing done')
    return snap


def reevaluate(c: Ctx) -> int:
    """Section 11 (the cell lock is held)."""
    a = c.args
    info = reeval_admission(c)
    adir, cur, prev = info['adir'], info['cur'], info['prev']
    snap = commit_snapshot(c, REEVAL_SWITCH, reeval_supported)
    if _same_code(snap['commit'], prev.get('commit')):
        raise UsageError(f'{REEVAL_SWITCH} refused: commit {snap["commit"]} is the code of the last evaluation '
                         f'({prev.get("eval_dir")}); re-evaluating with identical code is not done; nothing done')
    t0 = time.monotonic()
    saved = save_before_reevaluation(c.rpath, adir)
    original = (adir / saved).read_bytes()
    meta = read_json(adir / 'attempt.json')
    first = meta['phases'][0]
    reason = ' '.join(a.reason.split())
    phase = {'kind': 'reevaluation', 'order_id': f'c2o-{secrets.token_hex(3)}', 'commit': snap['commit'],
             'snapshot': rel(snap['dir'], c.root), 'snapshot_reused': snap.get('reused'),
             'corpus': first['corpus'], 'cases': list(first['corpus']), 'start_utc': utc(), 'command': c.command,
             REEVAL_KEY: {'reason': reason, 'commit': snap['commit'], 'previous_eval_dir': prev['eval_dir'],
                          'previous_status': cur.get('status'), 'previous_score': cur.get('score'),
                          'previous_commit': prev.get('commit'), 'saved_record': saved, 'started_utc': utc(),
                          'state': 'running'}}
    meta['phases'].append(phase)
    write_atomic(adir / 'attempt.json', meta)
    evaluate_step(c, adir, meta, phase, snap['dir'], write=False)
    view = json.loads(json.dumps(meta))
    view['phases'][-1][REEVAL_KEY]['state'] = 'done'
    view = dict(view, task=a.task, model_slug=a.model_slug, budget=a.budget, attempt=a.attempt)
    if view.get('agent') is None:
        view['agent'] = view['phases'][0].get('agent')
    rec, _ = compose_record(adir=adir, meta=view, root=c.root, node=c.node)
    if rec['status'] in REEVAL_STATUSES:
        phase[REEVAL_KEY]['state'] = 'done'
        rec = write_record(c.rpath, rec)
        return _end(c, adir, meta, phase, rec, t0)
    # not an evaluation-decided result: the original record stays (byte for byte), the phase is marked failed
    phase[REEVAL_KEY].update(state='failed', failure=f'{rec["status"]}: {str(rec.get("note"))[-600:]}')
    phase.update(end_utc=utc(), status='failed', wall_seconds=round(time.monotonic() - t0, 3))
    write_atomic(adir / 'attempt.json', meta)
    if not c.rpath.is_file() or c.rpath.read_bytes() != original:
        tmp = c.rpath.parent / f'.{c.rpath.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp'
        tmp.write_bytes(original)
        os.replace(tmp, c.rpath)
    print(f'c2_official: {REEVAL_SWITCH}: the evaluation in {phase["eval_dir"]} ended {rec["status"]!r}; the '
          f'record {c.rpath} is unchanged (= {saved}); the same command may be run again', file=sys.stderr)
    print(json.dumps({'record': str(c.rpath), 'status': cur.get('status'), 'score': cur.get('score'),
                      'attempt_dir': str(adir), 'reevaluation': 'failed', 'eval_dir': phase['eval_dir']}))
    return EXIT_INCOMPLETE


def ewc_admission(c: Ctx) -> dict:
    """The read-only admission checks of section 13 that need no snapshot of C; raises UsageError (one line)."""
    a = c.args
    adir = c.base / f'attempt-{a.attempt}'
    pre = f'{EWC_SWITCH} refused: '
    cur = read_json(c.rpath) if c.rpath.is_file() else None
    if not isinstance(cur, dict):
        raise UsageError(f'{pre}no record {c.rpath}; nothing done')
    if cur.get('attempt') != a.attempt:
        raise UsageError(f'{pre}record {c.rpath} points to attempt {cur.get("attempt")!r}, not {a.attempt}; '
                         'nothing done')
    status = cur.get('status')
    if status in REEVAL_STATUSES:
        raise UsageError(f'{pre}record status {status!r}: {EWC_SWITCH} is for an infra_error record only; an '
                         f'evaluation-decided record is re-evaluated with {REEVAL_SWITCH}; nothing done')
    if status not in EWC_STATUSES or not cur.get('eval_dir'):
        raise UsageError(f'{pre}record status {status!r} (eval_dir {cur.get("eval_dir")!r}); needed an infra_error '
                         'record of an evaluation; nothing done')
    meta = read_json(adir / 'attempt.json')
    if not isinstance(meta, dict) or not meta.get('phases') or not (adir / 'dev').is_dir():
        raise UsageError(f'{pre}{adir} is not an attempt of this command; nothing done')
    stale = stale_eval_dir(adir)
    if stale is not None:
        raise UsageError(f'{pre}{stale} is an unfinished evaluation (Pods were started, no result): run '
                         '--recover-stale for this cell first; nothing done')
    first = meta['phases'][0]
    snap_dir = c.root / first['snapshot'] if first.get('snapshot') else None
    if snap_dir is None or not (snap_dir / 'src').is_dir():
        raise UsageError(f'{pre}the attempt\'s snapshot {snap_dir} is missing (nothing to compare with); nothing '
                         'done')
    fo = final_outcome(adir, meta)
    if fo['kind'] != 'ok':
        raise UsageError(f'{pre}{adir} has no valid final submission to evaluate; nothing done')
    if fo.get('pruned') or not Path(fo['submission']).is_dir():
        raise UsageError(f'{pre}the final submission {fo["submission"]} was deleted by the evidence backup '
                         f'({adir / PRUNED_FILE}): restore the submission from the evidence backup first; nothing '
                         'done')
    if (meta.get('agent') or first.get('agent')) != 'fake':
        check = read_json(adir / 'effort_check.json')
        go = isinstance(check, dict) and effort_decision(
            check, fo['fields'].get('requested_effort') or meta.get('effort') or DEFAULT_EFFORT)[0]
        if not go:
            raise UsageError(f'{pre}the effort check of {adir} is missing or does not allow an evaluation; nothing '
                             'done')
    return {'adir': adir, 'cur': cur, 'first': first, 'snap_dir': snap_dir}


def ewc_compare(info: dict, snap: dict, task: str) -> dict:
    """Section 13: the task-defining files of the snapshot of C must equal the attempt's (refusal names the first
    differing paths)."""
    cmp = compare_task_files(info['snap_dir'], Path(snap['dir']), task)
    diff = cmp['different']
    if diff:
        more = f' (+{len(diff) - EWC_SHOW} more)' if len(diff) > EWC_SHOW else ''
        raise UsageError(f'{EWC_SWITCH} refused: {len(diff)} of {cmp["compared"]} task-defining files differ '
                         f'between the attempt\'s snapshot {info["first"]["snapshot"]} and the snapshot of commit '
                         f'{snap["commit"]}: {", ".join(diff[:EWC_SHOW])}{more}; nothing done')
    if not cmp['compared']:
        raise UsageError(f'{EWC_SWITCH} refused: no task-defining files found in {info["snap_dir"]}; nothing done')
    return cmp


def eval_with_commit(c: Ctx) -> int:
    """Section 13 (the cell lock is held)."""
    a = c.args
    info = ewc_admission(c)
    adir, first = info['adir'], info['first']
    ewc_check_ancestor(c)
    snap = commit_snapshot(c, EWC_SWITCH)
    cmp = ewc_compare(info, snap, a.task)
    t0 = time.monotonic()
    saved = save_before_reevaluation(c.rpath, adir, EWC_SAVED)
    meta = read_json(adir / 'attempt.json')
    reason = ' '.join(a.reason.split())
    prev = last_eval_phase(meta)
    phase = {'kind': 'eval-with-commit', 'order_id': f'c2o-{secrets.token_hex(3)}', 'commit': snap['commit'],
             'snapshot': rel(Path(snap['dir']), c.root), 'snapshot_reused': snap.get('reused'),
             'corpus': first['corpus'], 'cases': list(first['corpus']), 'start_utc': utc(), 'command': c.command,
             EWC_KEY: {'reason': reason, 'commit': snap['commit'], 'attempt_commit': first.get('commit'),
                       'attempt_snapshot': first['snapshot'], 'comparison': cmp, 'saved_record': saved,
                       'previous_eval_dir': (prev or {}).get('eval_dir'), 'started_utc': utc()}}
    meta['phases'].append(phase)

    def on_dir(ev: Path) -> None:       # the durable note (section 10 mechanism), written before the child starts
        phase[EWC_KEY]['eval_dir'] = ev.name
        meta[NOTE_ADDENDA] = [*(meta.get(NOTE_ADDENDA) or []),
                              {'text': ewc_sentence(ev.name, snap['commit'], reason, first.get('commit'),
                                                    cmp['compared']),
                               'added_utc': utc(), 'by': EWC_SWITCH}]
    rec = evaluate_step(c, adir, meta, phase, Path(snap['dir']), on_dir=on_dir)
    rc = _end(c, adir, meta, phase, rec, t0)
    if rec['status'] in REEVAL_STATUSES:
        return rc
    print(f'c2_official: {EWC_SWITCH}: the evaluation in {phase["eval_dir"]} ended {rec["status"]!r}; the record '
          f'before it is kept in {saved}; the same command may be run again', file=sys.stderr)
    return EXIT_INCOMPLETE


_TABLE_RE =re.compile(r'score at the per-group metric scales (\S+) \(')
_OLDSCALE_RE = re.compile(r'old-scale score (None|[-+0-9.eE]+|nan|inf)')
REBUILD_SAVED = 'record_before_rebuild-{k}.json'


def table_rescale_only(cur: dict, new: dict) -> bool:
    """Section 12: the score changed only because ``c2_scales`` has a new table version (see the module text)."""
    if cur.get('status') != 'scored' or new.get('status') != 'scored' or cur.get('eval_dir') != new.get('eval_dir'):
        return False
    old_note, new_note = str(cur.get('note') or ''), str(new.get('note') or '')
    v_old, v_new = _TABLE_RE.search(old_note), _TABLE_RE.search(new_note)
    if v_new is None or (v_old is not None and v_old.group(1) == v_new.group(1)):
        return False
    o_new = _OLDSCALE_RE.search(new_note)
    o_old = _OLDSCALE_RE.search(old_note) if v_old is not None else None
    try:
        judge_new = float(o_new.group(1))
        judge_old = float(o_old.group(1)) if v_old is not None else float(cur.get('score'))
    except (AttributeError, TypeError, ValueError):
        return False
    return (math.isfinite(judge_new) and abs(judge_new - judge_old) <= TOTAL_TOLERANCE
            and type(new.get('score')) in (int, float))


def _save_numbered(src: Path, adir: Path, pattern: str) -> str:
    """Byte copy of ``src`` as the next free ``pattern`` (k = 1, 2, ...; hard link: never overwritten)."""
    data = src.read_bytes()
    k = 1
    while (adir / pattern.format(k=k)).exists():
        k += 1
    saved = adir / pattern.format(k=k)
    tmp = adir / f'.{saved.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp'
    with open(tmp, 'xb') as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o644)
    os.link(tmp, saved)
    os.unlink(tmp)
    return saved.name


def rebuild(c: Ctx) -> int:
    a = c.args
    # --rebuild-record; with --add-note TEXT (section 10) the text is first appended to attempt.json note_addenda,
    # after checking that the record exists, points to this attempt, and is exactly what a rebuild by this code
    # gives now (so that only its note changes).
    add_note = getattr(a, 'add_note', None)
    adir = c.base / f'attempt-{a.attempt}'
    raw = read_json(adir / 'attempt.json')
    if not isinstance(raw, dict) or not raw.get('phases') or not (adir / 'dev').is_dir():
        raise UsageError(f'{adir} is not an attempt of this command')

    def overlay(m):
        m = dict(m, task=a.task, model_slug=a.model_slug, budget=a.budget, attempt=a.attempt)
        if m.get('agent') is None:          # first-pass attempt.json: the agent is in the phase
            m['agent'] = m['phases'][0].get('agent')
        return m
    meta = overlay(raw)
    if (meta['agent'] == 'fake') != (a.model_slug == DRYRUN_SLUG):
        raise UsageError(f'{adir} was run by agent {meta["agent"]!r}; it is not a record of {a.model_slug}')
    cur = read_json(c.rpath) if c.rpath.is_file() else None
    if add_note is not None:
        if not isinstance(cur, dict) or cur.get('attempt') != a.attempt:
            raise UsageError(f'--add-note: the record {c.rpath} does not exist or does not point to attempt-'
                             f'{a.attempt} (attempt {(cur or {}).get("attempt")!r}); nothing done')
        if any(isinstance(x, dict) and x.get('text') == add_note for x in raw.get(NOTE_ADDENDA) or []):
            raise UsageError(f'--add-note: {adir / "attempt.json"} already has this addendum; nothing done')
        # Every key but note/updated_utc must stay as it is (compared as parsed JSON values); the note may change
        # as a rebuild by this code changes it today (e.g. records written by an older snapshot's code).
        now = normalize(compose_record(adir=adir, meta=meta, root=c.root, node=c.node)[0])
        diff = sorted(k for k in set(now) | set(cur) if k not in ('note', 'updated_utc') and now.get(k) != cur.get(k))
        if diff:
            raise UsageError(f'--add-note: a rebuild by this code would change {diff} of the record {c.rpath} '
                             f'({", ".join(f"{k}: {cur.get(k)!r} -> {now.get(k)!r}" for k in diff)[:600]}); '
                             'nothing done')
        old_add = addenda_parts(raw)
        old_suffix = '; ' + '; '.join(old_add) if old_add else ''
        old_head = str(cur.get('note') or '')
        if old_suffix and old_head.endswith(old_suffix):
            old_head = old_head[:-len(old_suffix)]
        raw[NOTE_ADDENDA] = [*(raw.get(NOTE_ADDENDA) or []),
                             {'text': add_note, 'added_utc': utc(), 'by': ADD_NOTE_BY}]
        write_atomic(adir / 'attempt.json', raw)
        meta = overlay(raw)
    if isinstance(cur, dict) and cur.get('attempt') != a.attempt and cur.get('status') in BLOCKS and not a.rerun:
        raise Blocked(f'{c.rpath} holds attempt {cur.get("attempt")} with status {cur.get("status")!r}')
    def make(meta):
        rec, _ = compose_record(adir=adir, meta=meta, root=c.root, node=c.node)   # nothing written in the attempt
        run_cmds = {(p.get('command') or {}).get('commit') for p in live_phases(meta)}
        if c.command.get('from') == 'snapshot' and run_cmds != {c.command['commit']}:
            # the record now comes from another commit's code than the run's command: say which (a rebuild by the
            # run's own commit adds nothing, so it reproduces the record); the manual addenda stay last
            sentence = f'record rebuilt from the evidence by the command from {_origin_text(c.command)}'
            add = addenda_parts(meta)
            head = rec['note'][:len(rec['note']) - len('; '.join(add)) - 2] if add else rec['note']
            rec['note'] = '; '.join([head, sentence, *add])
        return rec
    rec = make(meta)
    if add_note is None and isinstance(cur, dict) and cur.get('status') in REEVAL_STATUSES:
        # section 12: never replace an evaluated result silently
        new = normalize(dict(rec, updated_utc=cur.get('updated_utc')))
        changed = [k for k in ('status', 'score') if new.get(k) != cur.get(k)]
        if changed and not table_rescale_only(cur, new):
            what = ', '.join(f'{k}: {cur.get(k)!r} -> {new.get(k)!r}' for k in changed)
            if not getattr(a, 'accept_changed_result', False):
                raise UsageError(f'--rebuild-record refused: it would change the result of {c.rpath} ({what}); '
                                 'pass --accept-changed-result --reason TEXT to accept that; nothing done')
            target = c.base / f'attempt-{cur.get("attempt")}' if (c.base / f'attempt-{cur.get("attempt")}').is_dir() \
                else adir
            saved = _save_numbered(c.rpath, target, REBUILD_SAVED)
            reason = ' '.join(a.reason.split())
            raw['note_carry'] = [*(raw.get('note_carry') or []),
                                 f'rebuild accepted a changed result ({what}) (reason: {reason}); previous record '
                                 f'kept in {rel(target / saved, c.root)}']
            write_atomic(adir / 'attempt.json', raw)
            meta = overlay(raw)
            rec = make(meta)
    if add_note is not None:
        add = addenda_parts(meta)
        head = rec['note'][:len(rec['note']) - len('; '.join(add)) - 2]
        if head != old_head:
            # the note itself changed with the rebuild (written by other code before): say by which command
            head = '; '.join([head, 'record rebuilt from the evidence by the command from '
                                    + _origin_text(command_origin(None, c.root, why='--add-note'))])
            rec['note'] = '; '.join([head, *add])
        old_p, new_p = old_head.split('; '), head.split('; ')
        added = [x for x in new_p if x not in old_p]
        removed = [x for x in old_p if x not in new_p]
        print('c2_official: --add-note: besides the addendum the rebuild ' + (
            f'added note parts {added} and removed {removed}' if added or removed else 'changed nothing in the note'),
            file=sys.stderr)
    rec = write_record(c.rpath, rec)
    print(json.dumps({'record': str(c.rpath), 'status': rec['status'], 'score': rec.get('score'),
                      'attempt_dir': str(adir), 'rebuilt': True, **({'note_added': add_note} if add_note else {})}))
    return EXIT_OK


def cleanup_only(c: Ctx) -> int:
    a = c.args
    adir = c.base / f'attempt-{a.attempt}'
    cur = read_json(c.rpath) if c.rpath.is_file() else None
    if not isinstance(cur, dict) or cur.get('attempt') != a.attempt or cur.get('status') not in (
            'scored', 'invalid_submission'):
        raise UsageError(f'--cleanup: the record {c.rpath} is not a scored/invalid_submission record of '
                         f'attempt-{a.attempt} (status {(cur or {}).get("status")!r}); everything kept')
    try:
        out = run_cleanup(adir)
    except CleanupRefused as exc:
        raise UsageError(f'--cleanup refused, nothing deleted: {exc}') from None
    print(json.dumps({'record': str(c.rpath), 'status': cur['status'], 'attempt_dir': str(adir), 'cleanup': out}))
    return EXIT_OK


def stage_one(c: Ctx, raw_argv: list, handover) -> int | None:
    """First stage (work-tree copy, cell lock held): pick the snapshot and hand over to it. Returns the second
    stage's exit code (only a test double returns; ``exec_handover`` does not) or None to go on in this process
    (``--eval-only`` whose attempt has no usable snapshot -- ``eval_only`` then refuses by itself -- or whose
    snapshot predates the hand-over; ``--add-note``, which always runs from the work tree)."""
    a = c.args
    if a.add_note is not None:          # section 10: no snapshot, no hand-over
        return None
    if a.reevaluate_scored:             # section 11: the read-only checks, then the snapshot of --commit, as a run
        reeval_admission(c)
        snap = commit_snapshot(c, REEVAL_SWITCH, reeval_supported)
        try:
            return handover(raw_argv, root=c.root, snap=snap, lock_fd=c.lock_fd, lock=c.lock)
        except HandoverUnsupported as exc:
            raise UsageError(str(exc)) from None
    if a.eval_with_commit:              # section 13: read-only checks, snapshot of --commit, file comparison
        info = ewc_admission(c)
        ewc_check_ancestor(c)
        snap = commit_snapshot(c, EWC_SWITCH)
        ewc_compare(info, snap, a.task)
        if not ewc_supported(snap['dir']):
            if not handover_supported(snap['dir']):
                raise UsageError(f'{EWC_SWITCH} refused: the snapshot of commit {snap["commit"]} predates the '
                                 'self-hand-over of c2_official; nothing done')
            # the snapshot's command would reject the switch: run here (the evaluation child from that snapshot)
            c.command = command_origin(None, c.root, why=f'the snapshot of commit {snap["commit"]} predates '
                                                          f'{EWC_SWITCH}')
            return None
        try:
            return handover(raw_argv, root=c.root, snap=snap, lock_fd=c.lock_fd, lock=c.lock)
        except HandoverUnsupported as exc:
            raise UsageError(str(exc)) from None
    if a.eval_only:
        meta = read_json(c.base / f'attempt-{a.attempt}' / 'attempt.json')
        first = ((meta or {}).get('phases') or [{}])[0] if isinstance(meta, dict) else {}
        if not first.get('snapshot') or not (c.root / first['snapshot'] / 'src').is_dir():
            return None
        snap = {'commit': first.get('commit'), 'dir': c.root / first['snapshot'], 'reused': True, 'seconds': 0.0}
        if a.eval_accepted_after_session_error and handover_supported(snap['dir']) \
                and not switch_supported(snap['dir']):
            # the snapshot's command would reject the switch: run here (children still from that snapshot)
            c.command = command_origin(None, c.root, why=f'the attempt\'s snapshot {first["snapshot"]} predates '
                                                          f'{SESSION_ERROR_SWITCH}')
            return None
        try:
            return handover(raw_argv, root=c.root, snap=snap, lock_fd=c.lock_fd, lock=c.lock)
        except HandoverUnsupported:
            c.command = command_origin(None, c.root, why=f'the attempt\'s snapshot {first["snapshot"]} predates the '
                                                          'hand-over')
            return None
    if not (a.recover_stale or a.rebuild_record or (a.cleanup and a.attempt is not None)):
        check_run_blocked(c)              # a blocked run builds no snapshot (exit 3 as before)
    snap = c.snapshotter(c.root, a.work_dir, a.commit, a.allow_dirty_snapshot)
    try:
        return handover(raw_argv, root=c.root, snap=snap, lock_fd=c.lock_fd, lock=c.lock)
    except HandoverUnsupported as exc:
        raise UsageError(str(exc)) from None


def main(argv=None, *, root: Path = ROOT, runner=run_child, snapshotter=snapshot, kube_factory=_default_kube,
         handover=None, stage2: dict | None = None) -> int:
    """``handover``: the first stage's hand-over (``exec_handover`` from the command line; None = everything in
    this process, as library callers and most tests use it). ``stage2``: the verified hand-over marker of the
    second stage (root, snapshot and cell lock come from it; never hands over again)."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        args = parse_args(raw_argv)
    except SystemExit as exc:
        return EXIT_USAGE if exc.code else EXIT_OK
    root = Path(stage2['root'] if stage2 else root).resolve()
    try:
        check_usage(args, root)
        if stage2:
            handed = {'commit': stage2['commit'], 'dir': Path(stage2['snapshot']), 'reused': stage2.get('reused'),
                      'seconds': stage2.get('seconds')}

            def snapshotter(*_a, **_k):               # the first stage built it; never rebuilt here
                return dict(handed)
        c = Ctx(args, root, runner, snapshotter, kube_factory)
        if args.plan_only:
            return plan_only(c)
        if stage2:
            c.lock_fd = adopt_lock(stage2, c.lock)
            c.command = command_origin(stage2, root)
        else:
            c.lock_fd = try_lock(c.lock)
        if c.lock_fd is None:
            raise Blocked(f'the cell lock {c.lock} is held by a live process')
        try:
            if handover is not None and not stage2:
                rc = stage_one(c, raw_argv, handover)
                if rc is not None:
                    return rc
            if args.recover_stale:
                return recover_stale(rpath=c.rpath, base=c.base, root=root, kube_factory=kube_factory,
                                     runner=runner)
            if args.rebuild_record:
                return rebuild(c)
            if args.add_note is not None:
                return rebuild(c)
            if args.reevaluate_scored:
                return reevaluate(c)
            if args.eval_with_commit:
                return eval_with_commit(c)
            if args.eval_only:
                return eval_only(c)
            if args.cleanup and args.attempt is not None:
                return cleanup_only(c)
            return full_run(c)
        finally:
            fcntl.flock(c.lock_fd, fcntl.LOCK_UN)
            os.close(c.lock_fd)
    except Blocked as exc:
        print(f'c2_official: not run: {exc}', file=sys.stderr)
        return EXIT_EXISTS
    except (UsageError, CleanupRefused) as exc:
        print(f'c2_official: {exc}', file=sys.stderr)
        return EXIT_USAGE


def cli(module_file: str = __file__) -> int:
    """The command line. Without the marker: the first stage (hands over by ``exec``). With it: the second stage,
    after checking that this module and the ``caesrbench`` package really were loaded from the marker's snapshot
    (a stray ``caesrbench`` in the current directory would shadow it) and removing the marker from the
    environment so that no child sees it."""
    raw = os.environ.pop(HANDOVER_ENV, None)
    if raw is None:
        return main(handover=exec_handover)
    try:
        marker = json.loads(raw)
        if not isinstance(marker, dict) or any(k not in marker for k in ('v', 'pid', 'root', 'snapshot', 'commit',
                                                                         'stamp', 'lock', 'lock_fd')):
            raise UsageError(f'incomplete marker {raw[:200]!r}')
        snap = Path(marker['snapshot']).resolve()
        import caesrbench
        for f in (module_file, caesrbench.__file__):
            if snap not in Path(f).resolve().parents:
                raise UsageError(f'{f} is not inside the hand-over snapshot {snap}')
    except (ValueError, KeyError, TypeError, UsageError) as exc:
        print(f'c2_official: invalid hand-over marker: {exc}', file=sys.stderr)
        return EXIT_USAGE
    return main(stage2=marker)


if __name__ == '__main__':
    sys.exit(cli())
