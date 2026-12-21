"""One official scored run of a C4 task (D10.1-D12.5) on the agent-in-Pod harness.

    PYTHONPATH=src python3 -B -m caesrbench.agentpod.tasks.c4_official --task D10.5 \\
        --model-slug <slug> --budget 1800|3600 [--commit C] [--records-root DIR] [--attempt N]
    ... --rehearsal --model-slug dryrun-fake --agent fake --budget <any> \
        --run-arg=--script --run-arg=/abs/s.json        (fake agent; nothing else in a rehearsal)
    ... --dev-only                           development only; the record stays submitted_eval_pending
    ... --eval-only [--attempt N]
                                             evaluate the kept final submission (eval/, later eval-<k>/);
                                             outside a rehearsal refused (exit 3) when the cell record is
                                             already scored or invalid_submission
    ... --records-root DIR --work-root .cache/harbor/agentpod/c4-official-<name>
                                             a further pass of the grid (e.g. results/records-run2 and
                                             c4-official-run2): records and evidence (runs, snapshots)
                                             in their own roots; nothing of the first pass is read or
                                             written. Give the same two options to --eval-only,
                                             --recover-stale and --plan-only of such a cell
    ... --eval-only --accept-changed-result --reason TEXT
                                             deliberately replace that final record: the old record is kept
                                             as <slug>.json.replaced-<UTC>, the reason goes into the note
    ... --eval-only --eval-accepted-after-session-error --reason TEXT
                                             evaluate the last accepted submission of a development that
                                             ended because the agent container ended (see below)
    ... --cases-parallel N                  D12 evaluation: hidden cases run at once (1..5, default 5)
    ... --d12-cases table|release            D12 evaluation: hidden cases from the pinned private table
                                             (default) or the frozen release's published cases
    ... --d12-scoring efficiency|accuracy    D12 evaluation: the task score with the harness's efficiency
                                             factor (default; c4_d12_efficiency) or the judge's
                                             accuracy-only score (today's, bit for bit)
    ... --d10-cases v2|release               D10 development and evaluation: the v2 release with three
                                             hidden cases (default) or the frozen release and its one
                                             case; --eval-only keeps the attempt's development form
    (no form flag)                           D10.1-D11.5: the submit-source form, THE OFFICIAL form
                                             (the agent submits the
                                             modified simulator source; c4_source_trial): every child gets
                                             CAESRBENCH_C4_SOURCE_TRIAL=1; records in the official root
                                             (results/records), runs under runs/; note clause ``form: submit
                                             source (sequences <12 hex>)``
    ... --legacy-form                        D10.1-D11.5: the old form (the agent reports which quantities
                                             changed), only to reproduce old scores, never an official
                                             score: records under results/records-legacy-form/ (rehearsal:
                                             ...-dryrun/) unless --records-root (never results/records),
                                             runs under runs-<records root name>/
                                             (runs-records-legacy-form/); note clause ``legacy form (report
                                             the changed quantities); not an official score``
    ... --source-trial                       D10.1-D11.5: pre-switch trial bookkeeping; same form as the
                                             default; records under
                                             results/records-trial/20261113-submit-source/ (rehearsal:
                                             ...-dryrun/) unless --records-root, runs under
                                             runs-<records root name>/; note clause ``trial: submit source
                                             (sequences <12 hex>)``. Kept for batches launched before the
                                             switch (they hand over to an older snapshot). Not with
                                             --legacy-form; neither flag for D12. A hand-over of the default
                                             or --legacy-form to a snapshot whose c4_official.py lacks
                                             ``SOURCE_FORM_IS_DEFAULT = True`` is refused (exit 2); an
                                             attempt records its form (``source_form``) and --eval-only
                                             uses it, refusing flags that name another form
    ... --plan-only                          print the plan; its last line is ``WB_PLAN=`` + one-line
                                             JSON with the GPUs and Pods of both phases
    ... --diagnostic --records-root DIR --budget <any>
                                             a real model outside the official grid (a pilot): any
                                             budget; DIR must not be results/records; own run tree
    ... --recover-stale                      a record left in_progress by a command that died: remove
                                             what its attempt left on the cluster, record infra_error
    ... --report-footprint <attempt directory>

Runs from the workspace; the development run and the evaluation run as children from a source
snapshot of ``--commit`` (``git archive``; reused only when its marker names the same commit):

1. checks: task, slug, budget, commit, snapshot, ``get_task(task).check()`` in a child from the
   snapshot, free space on the scratch filesystem;
2. record ``in_progress``; 3. ``python3 -B -m caesrbench.agentpod.run --model-slug S --effort high``
   (rehearsal: ``--agent fake`` plus ``--run-arg``s; ``--seconds`` = budget, other options default)
   into ``<attempt>/dev``;
4. classification of the development evidence (:func:`classify_development`): ``infra_error``,
   ``invalid_submission`` (no accepted submission; ``rule_score`` 0.0 as in the old C4 chain) or
   ``submitted_eval_pending``; then, for a real run, the effort gate (:func:`effort_gate`, the
   shared ``conformance.observed_model_effort``, kept as ``<attempt>/effort_check.json``): another
   effort or model read from the CLI's records -> ``error``, not evaluated (no option lets such
   an attempt into evaluation); nothing readable -> evaluated, the note says so;
5. ``python3 -B -m caesrbench.agentpod.evaluate`` of the kept final submission into ``<attempt>/eval``
   (``--eval-only``: ``eval-<k>``), classified by :func:`classify_evaluation`;
6. the final record ``<records-root>/<budget>/<task>/<slug>.json`` (atomic) and
   ``<attempt>/cleanup_plan.json``. After an evaluation of a D10 or D12 cell the record's note ends
   with the hidden-case source (:func:`cases_clause`; the record has no field for it):
   ``cases: v2 (release <12 hex>)`` / ``cases: release`` (D10), ``cases: table (<12 hex>)`` /
   ``cases: release`` (D12). A D12 evaluation scored with ``--d12-scoring efficiency`` (the default)
   has, just before that clause, ``scoring: <formula version> (table <12 hex>); accuracy-only score
   <x.xx>`` (:func:`scoring_clause`); the per-case rows are in ``eval/d12_scoring.json``. Every D12
   evaluation path (a run, ``--eval-only``, both session-error paths) goes through :func:`evaluate_attempt`,
   which passes the mode to the evaluation child and refuses a result that did not apply it.

``--eval-only --eval-accepted-after-session-error --reason TEXT`` (off by default; the same switch as
c1_official): evaluate the last
accepted submission of a development session that ended in an error because the agent's own container
stopped answering or was ended (for example OOM-killed by the agent's own processes). Instead of a kept final
submission it requires (:func:`session_error_checks`, read only, with the cell lock held; each failure is
refused naming the condition, nothing written; exit 3 when the record is scored, invalid_submission,
in_progress or submitted_eval_pending, else 2): (1a) the record is ``infra_error`` of the last attempt
with no ``eval_dir``, and that attempt's ``attempt.json`` is ``infra_error`` with no evaluation, no kept
final submission and no failed effort gate (the error was the development step's); (1b) the attempt has
no ``eval*`` directory; (1c) ``dev/run.json`` and ``dev/result.json`` exist, ``cleanup_all_gone`` and
``dev/cleanup.json`` ``all_gone`` are true, and (real model) ``run.json``'s ``model_slug`` is the cell's;
(1d) no live process of the attempt: holding the cell lock proves it (every process of the cell holds
it); (1e) ``run.json`` ``key_scan_run_dir.hits`` is 0; (2a) ``result.json`` ``final`` is an explicit
submission with an integer ``n``; (2b) ``submissions`` lists #n as accepted with a sha256, #n is the last
accepted one and ``submission.valid`` is true; (2c) its kept copy exists under ``dev/submissions`` (the
directory ``submission.path`` names, as :func:`classify_development` takes it, else ``<0*n>-*``) and there
is no ``PRUNED.json``; (2d) its recomputed digest equals the registered one (and the ``.files.json``);
(3) the error is of the kind :func:`agent_container_ended` accepts (c1_official's predicate: a poll of
the agent container timed out, or ``agent_pod_terminated``), ``run.json`` has no ``error``/``failure``
and no companion is invalid; (4) ``--reason`` is not empty. When no submission at all was accepted
(and the submission check did not fail to run), conditions 2a-2d are not required and the record
becomes ``invalid_submission`` (``rule_score`` 0.0, note ``no accepted submission``) without any
evaluation (c1_official refuses such a cell at condition 2a). On release it writes
``<attempt>/record_before_eval_after_session_error.json`` and
``<attempt>/attempt_before_eval_after_session_error.json`` (byte copies, first call only) and
``<attempt>/EVAL_AFTER_SESSION_ERROR.json`` (reason, digests, the values checked); then, for a real model,
the effort gate as after any development (a mismatch -> ``error``, not evaluated); then the record goes
to ``submitted_eval_pending`` and :func:`evaluate_attempt` evaluates into ``eval/`` exactly as after a
normal development (snapshot of the attempt's commit, D10/D12 case sources). ``budget_used_fraction`` and
``ended_by`` are ``result.json``'s. The note keeps its clauses and adds, after the note proper, one
sentence ``session ended early: agent container ended (<error>); budget used N%; evaluated submission #n,
the last accepted; <reason>`` (``no accepted submission, nothing evaluated`` without one). A failed
evaluation leaves ``infra_error`` with the kept submission: plain ``--eval-only`` then retries into
``eval-2`` and the sentence stays. An attempt whose snapshot's c4_official.py predates the switch is
handled by the work-tree command (its children from the snapshot), and the record says so. The switch
admits the terminated-agent-Pod shape (``result.exit_reason == 'agent_pod_terminated'``, ``error``
``AgentPodTerminated: ...``, ``run.json`` with ``ok`` false and no ``error``/``failure``; the predicate also
takes the ``AgentPodTerminated: `` prefix, as c1_official's does) and stays the manual path for Pod ends the
automatic rule below leaves at ``infra_error``.

Automatic path (no switch): a development
``result.json`` with ``exit_reason == 'agent_pod_terminated'`` whose ``agent_pod_end`` (``result.json``, else
``dev/agent_pod_end.json``) has ``container.terminated.reason == 'OOMKilled'``, a ``run.json`` without
``error``/``failure`` and a key scan with 0 hits (the fake agent of a rehearsal may have none, as in
c1_official) is not an infrastructure error: the normal checks follow (slug, cleanup, companions, submit-time
check, effort gate). With an accepted submission the LAST accepted one is evaluated in the same invocation (it
must be the session's final submission as ``result.json`` names it, and its kept copy must match its sha256 and
``.files.json``, else ``infra_error``); the note gets ``session ended early: agent container was OOM-killed;
budget used X%; evaluated submission #n, the last accepted`` where the switch puts its sentence (before any
``cases:`` clause); ``--dev-only`` leaves ``submitted_eval_pending`` with ``... submission #n, the last accepted,
is the one to evaluate`` and a later plain ``--eval-only`` evaluates it. Without one: ``invalid_submission``
(``rule_score`` 0.0), note ``no accepted submission: agent container was OOM-killed at X% of the budget before
any submission was accepted``, no evaluation. Every other ``agent_pod_terminated`` (Pod gone or deleted,
evicted, node failure, other container reason, ``agent_pod_end`` missing or unreadable) stays ``infra_error``,
never evaluated or re-run automatically, with the Pod-end facts (gone, phase, reason, container reason,
exitCode, signal) in the note. The CLI exit class ``lost`` is not read here: this module and the C4 task
modules branch on no CLI exit class (a ``lost`` exit is restarted and counted by the shared session).

Exit codes (rule for the shared batch launcher): 0 = this step is done
and its record is written, whatever the status (scored, invalid_submission, error, infra_error;
with ``--dev-only`` also submitted_eval_pending) - read the record for the outcome; 3 = not run
because the cell already has a record (scored, invalid_submission, in progress or waiting for its
evaluation); 2 = refused for another reason before anything was written; 1 = the
record was not brought to a final state; 130 = interrupted (the record says infra_error).

A command that died. The command holds ``<cell>/cell.lock``
(flock) from start to exit and hands the lock to its development and evaluation children, so the
lock is free exactly when no process of the cell is left on this host. With the lock free,

* a record that is ``in_progress`` means the owner died during development;
* an evaluation directory without ``evaluation.json`` (and without ``stale_cleaned.json``) means
  it died during that evaluation (the record is then still ``submitted_eval_pending``, or the
  ``infra_error`` an earlier evaluation left).

Nothing runs over either (no new attempt, not even with ``--rerun``; no ``--eval-only``) until
``--recover-stale`` has taken the lock and deleted the attempt's Pods and volumes: by the UIDs in
its ``uids.json`` files, and whatever else carries the attempt's order label and name prefix; each
deletion is confirmed. Then the ``in_progress`` record becomes ``infra_error``; after a dead
evaluation the status stays and the note gains ``stale evaluation cleaned by UID: <directory>``.
It refuses while the lock is held and when nothing is stale; it is never done implicitly. The
``WB_PLAN=`` line carries ``owner_alive`` (for ``in_progress``) and ``stale_eval``. No git operation and no deletion of any kind. Standard library only.

Hand-over (the same mechanism as C2's official command). The command started from the work tree takes
the cell lock, builds or reuses the source snapshot exactly as before and then REPLACES ITSELF
(``os.execve``: same pid, same standard streams, the cell lock's descriptor kept open across the
exec) with ``python3 -B -m caesrbench.agentpod.tasks.c4_official <same arguments>`` under
``PYTHONPATH=<snapshot>/src``, so that the command itself and its children run the same commit.
The variable :data:`HANDOVER_ENV` (JSON: pid, workspace, snapshot, commit, the snapshot's marker,
lock path and descriptor) tells that second stage to adopt the lock and the snapshot instead of
taking or building them, and never to hand over again; it is removed from the environment before
anything else runs (and the children never get ``CAESRBENCH_*`` variables anyway). Snapshot used:
``--commit`` for a run (official, ``--rehearsal``, ``--diagnostic``, ``--dev-only``) and for
``--recover-stale``; for ``--eval-only`` the attempt's own commit (as before). ``--plan-only`` and
``--report-footprint`` stay in the work-tree process (they run no child). A ``--commit`` whose
``c4_official.py`` predates the hand-over is refused (exit 2, nothing written); an ``--eval-only``
of an attempt whose snapshot predates it is evaluated by the work-tree command, and the record
says so. ``attempt.json`` carries ``command`` (where the command itself ran during development)
and ``command`` in each ``evals`` entry; the record note states it.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import fnmatch
import hashlib
import io
import json
import os
import re
import secrets
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from caesrbench import site_config

# --------------------------------------------------------------------------- model table
# The record's model (display name), model_id and cli come from the shared table
# routes.MODELS[slug] (slug, display, route, model); cli_version and the actual effort come from
# the run's run.json. Development starts with --model-slug <slug> --effort high.
from caesrbench.agentpod import routes  # noqa: E402  (shared code; only the table is used)

EFFORT = 'high'                          # all models run at high effort
# The snapshot must contain the shared model table and --model-slug/--effort.
REQUIRED_ANCESTOR = 'ef2b3428'
REHEARSAL_NOTE = 'fake-agent rehearsal; effort gate not exercised (the scripted fake agent ran)'
DIAGNOSTIC_NOTE = 'diagnostic run, not an official result'
# Reserved record of a fake-agent dry run (results/records/README.md, scripts/agentpod_scores.py).
DRYRUN_SLUG, DRYRUN_MODEL, DRYRUN_CLI, DRYRUN_EFFORT = 'dryrun-fake', 'Fake agent (dry run)', 'fake', 'none'
UNCONFIRMED = 'unconfirmed'              # effort the CLI's records do not show (status error)
# Machine names of the record (results/records/README.md): a host with an address in
# site_config.NODE2_ADDRESSES is node2, every other host is node1.
NODE2_ADDRESSES = site_config.NODE2_ADDRESSES

TASKS = tuple(f'D{d}.{i}' for d in (10, 11, 12) for i in range(1, 6))
BUDGETS = (1800, 3600)
SCHEMA = 'caesrbench-agentpod/score-record/1'
PLAN_SCHEMA = 'caesrbench-agentpod/cleanup-plan/1'
STATUSES = ('scored', 'in_progress', 'submitted_eval_pending', 'invalid_submission', 'error', 'infra_error')
FINAL_STATUSES = ('scored', 'invalid_submission', 'error', 'infra_error')
EXIT_DONE, EXIT_NOT_FINAL, EXIT_REFUSED, EXIT_EXISTING, EXIT_INTERRUPTED = 0, 1, 2, 3, 130
# GPUs and Pods a cell holds at once: D10 one agent Pod; D11 and D12 agent Pod plus
# the standing target Pod; D10/D11 are judged on the host; D12 runs, per hidden case, a target Pod
# and a program Pod with one GPU each, ``cases_parallel`` cases at once.
DEV_RESOURCES = {'D10': {'gpus': 1, 'pods': 1}, 'D11': {'gpus': 2, 'pods': 2}, 'D12': {'gpus': 2, 'pods': 2}}
D12_CASES = 5
D12_CASES_PARALLEL_DEFAULT = 5           # C4's default plan
D12_CASES_PARALLEL_ENV = 'CAESRBENCH_C4_D12_CASES_PARALLEL'
# D12 hidden cases: the pinned private table outside the release by
# default; 'release' selects the cases published in the frozen release (the old ones).
D12_CASE_SOURCE_ENV = 'CAESRBENCH_C4_D12_CASE_SOURCE'
D12_CASE_SOURCES = ('table', 'release')
D12_CASE_SOURCE_DEFAULT = 'table'
D12_CASES_MODULE = 'src/caesrbench/agentpod/tasks/c4_d12_cases.py'
D12_EVAL_SOURCE = 'src/caesrbench/agentpod/tasks/c4_d12_eval.py'
# D12 task score: the harness's efficiency score over the judge's per-case
# accuracy and action counts by default; 'accuracy' keeps the judge's accuracy-only score.
D12_SCORING_ENV = 'CAESRBENCH_C4_D12_SCORING'
D12_SCORINGS = ('efficiency', 'accuracy')
D12_SCORING_DEFAULT = 'efficiency'
D12_SCORING_MODULE = 'src/caesrbench/agentpod/tasks/c4_d12_efficiency.py'
# D10 form: the v2 release (one new hidden case per task) by default;
# 'release' selects the frozen release and its single case. Unlike D12 the choice also shapes
# development (public package, texts, three submission files), so every child of a D10 cell
# (check, run, evaluate) gets it, and an evaluation always uses the form its development used.
D10_CASE_SOURCE_ENV = 'CAESRBENCH_C4_D10_CASE_SOURCE'
D10_CASE_SOURCES = ('v2', 'release')
D10_CASE_SOURCE_DEFAULT = 'v2'
D10_CASES_MODULE = 'src/caesrbench/agentpod/tasks/c4_d10_cases.py'
# "Submit the modified simulator source" (built as a trial, the official
# D10/D11 form since the switch below): every child (check, development, evaluation) gets the switch
# SOURCE_TRIAL_ENV. The names keep the word "trial" (frozen). With --source-trial the cell lives in
# the trial's own records root and run tree, never in the official ones.
SOURCE_TRIAL_ENV = 'CAESRBENCH_C4_SOURCE_TRIAL'
SOURCE_TRIAL_TASKS = tuple(f'D{f}.{n}' for f in (10, 11) for n in range(1, 6))
SOURCE_TRIAL_MODULE = 'src/caesrbench/agentpod/tasks/c4_source_trial.py'
SOURCE_TRIAL_RECORDS = 'results/records-trial/20261113-submit-source'
# For D10.1-D11.5 the submit-source form is THE OFFICIAL form. Without a
# flag every child gets SOURCE_TRIAL_ENV and the cell lives in the official records root and run
# tree. --legacy-form runs the old form (report the changed quantities) only to reproduce old scores,
# in its own records root and run tree; --source-trial keeps the pre-switch trial bookkeeping (same
# form as the default) for batches launched before the switch. The line below is the marker a
# hand-over tests in a snapshot's c4_official.py (FORM_MARKER): a snapshot without it predates the
# switch and would run the old form under the default.
SOURCE_FORM_IS_DEFAULT = True
FORM_MARKER = b'SOURCE_FORM_IS_DEFAULT = True'
LEGACY_FORM_RECORDS = 'results/records-legacy-form'
LEGACY_FORM_NOTE = 'legacy form (report the changed quantities); not an official score'
FORM_SOURCE, FORM_LEGACY, FORM_TRIAL = 'source', 'legacy', 'trial'
FORM_PRESWITCH = 'pre-switch'            # an attempt developed before the switch without --source-trial
# Evaluation wall time in seconds, (typical, worst). D10/D11: host judging, measured 1-6 s over 35
# evaluations, bounded by the 300 s judge time limit. D12 by cases_parallel: worst is the largest
# estimate (every program runs to its 1200 s limit; 1419 s measured at 5);
# typical is an estimate from the 13 evaluations so far (109-2259 s one by one, median 947).
HOST_EVAL_SECONDS = (5, 330)
D12_EVAL_SECONDS = {1: (960, 8580), 2: (600, 5160), 3: (400, 3420), 4: (400, 3420), 5: (300, 1740)}
STALE_NOTE = 'stale in_progress: owner process gone; pods cleaned by UID'
STALE_EVAL_NOTE = 'stale evaluation cleaned by UID: '
STALE_MARK = 'stale_cleaned.json'        # written into an unfinished evaluation directory once cleaned
ORDER_LABEL = 'caesrbench-agentpod'      # every Pod and volume claim of an attempt carries its order id
ORDER_ID_RE = re.compile(r'c4-o[0-9a-f]{6}')
UID_RE = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
# Directories in which the harness itself writes uids.json and intents.jsonl on this host (the run
# directory of the development run, of its target companion, of an evaluation and of each case's
# Pods). Fixed places: nothing that was copied out of a Pod (agent logs, submissions) is read.
EVIDENCE_DIRS = ('dev', 'dev/c4_target', 'eval*', 'eval*/pods/*', 'eval*/pods/*/c4_target')
UID_FILES = tuple(f'{d}/uids.json' for d in EVIDENCE_DIRS)
INTENT_FILES = tuple(f'{d}/{n}' for d in EVIDENCE_DIRS for n in ('intents.jsonl', 'sim_intents.jsonl'))
RUN_LABEL = 'caesrbench-agentpod-run'    # the label key of the shared leftover sweep (sweep.py)
PLAN_PREFIX = 'WB_PLAN='                 # the one line the shared batch launcher reads
INFRA_JUDGE_STATUSES = ('infrastructure_error', 'infrastructure_failure', 'cancelled')
# The old C4 field rule (release tasks/c4_common/field_evaluation) scores an invalid submission 0.
INVALID_JUDGE_STATUSES = {'invalid_submission': 0.0}

# --------------------------------------------------------------------------- paths and hooks
WORKSPACE = site_config.WORKSPACE
WS = WORKSPACE if WORKSPACE.is_dir() else Path(__file__).resolve().parents[4]
WORK_ROOT = WS / '.cache/harbor/agentpod/c4-official'
ASSETS = WS / '.cache/harbor/agentpod/c4-assets'
# --work-root (a further pass of the grid): the evidence root of ONE invocation in place of
# WORK_ROOT (run tree, source snapshots, temporary files). Read through work_root(); main() clears it at entry.
_WORK_ROOT_OVERRIDE: list = [None]
WORK_ROOT_NAME_RE = re.compile(r'c4-official-[A-Za-z0-9][A-Za-z0-9._-]{0,40}')
FURTHER_PASS_RECORDS_RE = re.compile(r'records-run[A-Za-z0-9._-]*')


def work_root() -> Path:
    """The evidence root of this invocation: ``--work-root`` when given, else :data:`WORK_ROOT`."""
    return _WORK_ROOT_OVERRIDE[0] or WORK_ROOT
MIN_FREE_BYTES = 300 << 30
SNAPSHOT_PATHS = ('src/caesrbench', 'doc/harbor_migration/agentpod')
MARKER = '.snapshot-complete'
# Inherited variables with these prefixes never reach the children (no redirected load-slot
# directory, CLI bundle root, diagnostic switch or release root); the children use defaults.
STRIPPED_PREFIXES = ('CAESRBENCH_', 'WB_', 'D54_')
STRIPPED_NAMES = ('PYTHONPATH', 'PYTHONHOME', 'PYTHONSTARTUP', 'PYTHONINSPECT')
# The exceptions: operating switches that the operator sets per batch. They decide
# where and when Pods run or which credential entry a route reads -- never what the agent is given or
# how a cell is scored -- so a batch may set them in its environment and they reach the children
# unchanged. Every other CAESRBENCH_ variable is still stripped. The names that were passed, with their
# values (switch values and entry names, never secrets), are logged with each child start.
PASSED_NAMES = ('CAESRBENCH_BORROW', 'CAESRBENCH_BORROW_HEADROOM_GPUS', 'CAESRBENCH_BORROW_CAP_GPUS',
                'CAESRBENCH_BORROW_TRAINING_KEEP_FREE', 'CAESRBENCH_BORROW_WAIT', 'CAESRBENCH_BORROW_WAIT_POLL_SEC',
                'CAESRBENCH_BORROW_DEV',
                'CAESRBENCH_AGENTPOD_LOAD_SLOTS', 'CAESRBENCH_AGENTPOD_LOAD_SLOT_WAIT_SEC',
                'CAESRBENCH_AGENTPOD_ADMISSION_GATE', 'CAESRBENCH_AGENTPOD_ADMISSION_MARGIN',
                'CAESRBENCH_AGENTPOD_DOWNLOAD_RETRIES', 'CAESRBENCH_AGENTPOD_DOWNLOAD_DRAIN_SEC',
                'CAESRBENCH_AGENTPOD_GEMINI_FLASH_KEY_ENTRY',
                'CAESRBENCH_AGENTPOD_MATERIAL_COMPRESS',
                'CAESRBENCH_AGENTPOD_HF_MATERIALS', 'CAESRBENCH_AGENTPOD_HF_TOKEN_ENTRY',
                'CAESRBENCH_AGENTPOD_HF_PULL_TIMEOUT_SEC')
# The hand-over marker (module docstring). A snapshot whose c4_official.py does not contain this
# name cannot act as the second stage.
HANDOVER_ENV = 'CAESRBENCH_C4_OFFICIAL_HANDOVER'
HANDOVER_VERSION = 1
MODULE = 'caesrbench.agentpod.tasks.c4_official'

CHECK_CODE = r'''
import json, sys
from caesrbench.agentpod.tasks.registry import get_task
c = get_task(sys.argv[1]).check()
print("WB_CHECK=" + json.dumps({"ok": bool(c.get("ok")), "problems": [str(p)[:300] for p in (c.get("problems") or [])][:5]}))
'''
# Module-level hook (tests replace it): argv prefix of each child command; the command appends
# its own arguments. Never selected through the environment.
CHILD_COMMANDS = {
    'check': ['python3', '-B', '-c', CHECK_CODE],
    'run': ['python3', '-B', '-m', 'caesrbench.agentpod.run'],
    'evaluate': ['python3', '-B', '-m', 'caesrbench.agentpod.evaluate'],
}


class Refused(Exception):
    """Arguments or pre-run checks refused (exit 2)."""
    code = EXIT_REFUSED


class Existing(Refused):
    """Not run because the cell already has a record: scored, invalid_submission, in progress or
    waiting for its evaluation (exit 3)."""
    code = EXIT_EXISTING


def refused(exc: Refused) -> int:
    print(f'REFUSED: {exc}', file=sys.stderr)
    return exc.code


def utc() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def rel_ws(p) -> str | None:
    if p is None:
        return None
    p = Path(p).resolve()
    try:
        return str(p.relative_to(WS.resolve()))
    except ValueError:
        return str(p)


def load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return default


def write_json_atomic(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(json.dumps(data, indent=2, sort_keys=True, default=str) + '\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):         # our own temp file, exact path
            os.unlink(tmp)
        raise


class Log:
    def __init__(self, path: Path):
        self.path = Path(path)

    def __call__(self, msg: str, **fields) -> None:
        line = f'{utc()} {msg}' + (' ' + json.dumps(fields, sort_keys=True, default=str) if fields else '')
        with self.path.open('a') as f:
            f.write(line + '\n')
        print(line, flush=True)


# --------------------------------------------------------------------------- route
def resolve_route(slug: str, *, rehearsal: bool, agent=None, effort=None) -> dict:
    if effort not in (None, EFFORT):
        raise Refused(f'--effort must be {EFFORT} (all models run at {EFFORT})')
    if agent is not None and agent != 'fake':
        raise Refused('--agent is only for a rehearsal with the fake agent (--agent fake)')
    if agent == 'fake' and not rehearsal:
        raise Refused('--agent fake is allowed only with --rehearsal')
    if rehearsal and agent != 'fake':
        raise Refused('a rehearsal runs the fake agent only: give --agent fake')
    if rehearsal:
        # results/records/README.md: a real model's slug is never used for a fake run
        if slug != DRYRUN_SLUG:
            raise Refused(f'a fake-agent rehearsal is recorded only under --model-slug {DRYRUN_SLUG}')
        return {'agent': 'fake', 'model_id': DRYRUN_CLI, 'effort': DRYRUN_EFFORT, 'display': DRYRUN_MODEL,
                'record_cli': DRYRUN_CLI, 'fake': True}
    if slug == DRYRUN_SLUG:
        raise Refused(f'--model-slug {DRYRUN_SLUG} is only for --rehearsal --agent fake')
    entry = routes.MODELS.get(slug)
    if entry is None:
        raise Refused(f'unknown model slug {slug!r} (known: {", ".join(routes.MODELS)})')
    return {'agent': entry.route, 'model_id': entry.model, 'effort': EFFORT,
            'display': entry.display, 'record_cli': entry.route, 'fake': False}


# --------------------------------------------------------------------------- git (read only)
def resolve_commit(commit: str | None) -> str:
    ref = commit or 'HEAD'
    r = subprocess.run(['git', '-C', str(WS), 'rev-parse', '--verify', '-q', f'{ref}^{{commit}}'],
                       capture_output=True, text=True)
    if r.returncode != 0 or not re.fullmatch(r'[0-9a-f]{40}', r.stdout.strip()):
        raise Refused(f'{ref} is not a commit of {WS}')
    return r.stdout.strip()


def check_ancestor(full: str) -> None:
    """The snapshot must contain the shared model table (``REQUIRED_ANCESTOR``).

    In the development repository this is an ancestry check. A history-less export of the repository
    does not hold that commit object at all, so ancestry cannot be asked there; the
    snapshot's own tree is checked instead: it must contain the shared model table ``routes.MODELS``.
    """
    # Only read-only git commands of the kinds this command already uses (rev-parse, merge-base, archive).
    known = subprocess.run(['git', '-C', str(WS), 'rev-parse', '--verify', '-q', f'{REQUIRED_ANCESTOR}^{{commit}}'],
                           capture_output=True, text=True)
    if known.returncode == 0:
        r = subprocess.run(['git', '-C', str(WS), 'merge-base', '--is-ancestor', REQUIRED_ANCESTOR, full],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise Refused(f'commit {full[:8]} does not contain {REQUIRED_ANCESTOR} (shared model table); '
                          'use a later commit')
        return
    rel = 'src/caesrbench/agentpod/routes.py'
    table = subprocess.run(['git', '-C', str(WS), 'archive', '--format=tar', full, rel], capture_output=True)
    text = ''
    if table.returncode == 0:
        try:
            with tarfile.open(fileobj=io.BytesIO(table.stdout)) as tf:
                member = tf.extractfile(rel)
                text = member.read().decode('utf-8', 'replace') if member else ''
        except (tarfile.TarError, KeyError):
            text = ''
    if not re.search(r'^MODELS\s*=', text, re.M):
        raise Refused(f'commit {full[:8]}: {REQUIRED_ANCESTOR} is not in this repository (history-less export) '
                      'and the snapshot has no shared model table (src/caesrbench/agentpod/routes.py MODELS); '
                      'use a later commit')


def ensure_snapshot(full: str, log=None) -> Path:
    """``<evidence root>/src-<short>`` from ``git archive``; built under a temporary name, marker last,
    then renamed. An existing directory is reused only with a marker naming ``full``."""
    snap = work_root() / f'src-{full[:8]}'
    if snap.exists():
        mark = snap / MARKER
        if mark.is_file() and mark.read_text().strip() == full:
            return snap
        raise Refused(f'{snap} exists but is not a complete snapshot of {full} (not touched)')
    work_root().mkdir(parents=True, exist_ok=True)
    part = work_root() / f'src-{full[:8]}.partial-{os.getpid()}-{secrets.token_hex(2)}'
    part.mkdir()
    arch = subprocess.Popen(['git', '-C', str(WS), 'archive', full, *SNAPSHOT_PATHS], stdout=subprocess.PIPE)
    tar = subprocess.run(['tar', '-x', '-C', str(part)], stdin=arch.stdout)
    arch.stdout.close()
    if arch.wait() != 0 or tar.returncode != 0 or not (part / 'src/caesrbench/agentpod/run.py').is_file():
        raise Refused(f'snapshot of {full} failed; partial directory left at {part}')
    (part / MARKER).write_text(full + '\n')
    try:
        os.rename(part, snap)
    except OSError:
        if (snap / MARKER).is_file() and (snap / MARKER).read_text().strip() == full:
            if log:
                log('snapshot made concurrently by another invocation; own copy left', left=str(part))
            return snap
        raise
    if log:
        log('snapshot created', path=str(snap))
    return snap


# --------------------------------------------------------------------------- hand-over
class HandoverUnsupported(Exception):
    """The snapshot's own c4_official.py cannot act as the second stage (it predates the hand-over)."""


def handover_supported(snap_dir: Path) -> bool:
    f = Path(snap_dir) / 'src' / 'caesrbench' / 'agentpod' / 'tasks' / 'c4_official.py'
    return f.is_file() and not f.is_symlink() and HANDOVER_ENV.encode() in f.read_bytes()


def commit_supports_handover(full: str) -> bool:
    """Read only (``git show``): whether ``full``'s c4_official.py contains the hand-over."""
    r = subprocess.run(['git', '-C', str(WS), 'show', f'{full}:src/caesrbench/agentpod/tasks/c4_official.py'],
                       capture_output=True)
    return r.returncode == 0 and HANDOVER_ENV.encode() in r.stdout


def snapshot_stamp(snap_dir: Path) -> str | None:
    f = Path(snap_dir) / MARKER
    return f.read_text().strip() if f.is_file() else None


def handover_marker(*, snap: dict, lock_fd: int, lock: Path) -> dict:
    d = Path(snap['dir']).resolve()
    return {'v': HANDOVER_VERSION, 'pid': os.getpid(), 'root': str(WS.resolve()), 'snapshot': str(d),
            'commit': snap['commit'], 'stamp': snapshot_stamp(d), 'lock': str(lock), 'lock_fd': int(lock_fd)}


def exec_handover(argv: list, *, snap: dict, lock_fd: int, lock: Path):
    """Replace this process by the snapshot's copy of the command (does not return). The pid, the
    standard streams and the open cell-lock file description stay the same; no process is added
    between the caller and the children."""
    d = Path(snap['dir']).resolve()
    if not handover_supported(d):
        raise HandoverUnsupported(f'the snapshot {d} (commit {snap["commit"]}) predates the self-hand-over of '
                                  f'c4_official (no {HANDOVER_ENV} in its c4_official.py); use a later commit')
    marker = handover_marker(snap=snap, lock_fd=lock_fd, lock=lock)
    env = dict(os.environ)
    env.update({'PYTHONPATH': str(d / 'src'), 'PYTHONDONTWRITEBYTECODE': '1', HANDOVER_ENV: json.dumps(marker)})
    os.set_inheritable(lock_fd, True)
    sys.stdout.flush()
    sys.stderr.flush()
    os.execve(sys.executable, [sys.executable, '-B', '-m', MODULE, *argv], env)


def adopt_lock(marker: dict, lock: Path) -> int:
    """Second stage: the lock descriptor of the marker, checked to be this process's, open on this
    cell's lock file and holding its exclusive lock (re-asserting LOCK_EX on the same open file
    description cannot block)."""
    if marker.get('v') != HANDOVER_VERSION:
        raise Refused(f'hand-over marker version {marker.get("v")!r}, expected {HANDOVER_VERSION}')
    if marker.get('pid') != os.getpid():
        raise Refused(f'hand-over marker of pid {marker.get("pid")}, not of this process ({os.getpid()})')
    if Path(marker.get('lock') or '') != Path(lock):
        raise Refused(f'hand-over marker names lock {marker.get("lock")!r}, this cell is {lock}')
    stamp = snapshot_stamp(Path(marker['snapshot']))
    if stamp != marker.get('stamp') or stamp != marker.get('commit'):
        raise Refused(f'snapshot {marker["snapshot"]} marker {stamp!r} != hand-over marker '
                      f'{marker.get("stamp")!r} / commit {marker.get("commit")!r}')
    fd = marker.get('lock_fd')
    try:
        st, want = os.fstat(fd), os.stat(lock)
        if (st.st_dev, st.st_ino) != (want.st_dev, want.st_ino):
            raise Refused(f'hand-over lock fd {fd} is not open on {lock}')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, TypeError) as exc:
        raise Refused(f'hand-over lock fd {fd!r} unusable: {exc}') from None
    os.set_inheritable(fd, False)        # children get it only through pass_fds, as before
    return fd


def adopt_root(marker: dict) -> None:
    """Second stage: the workspace is the first stage's (normally the same constant)."""
    root = Path(marker['root'])
    if root != WS.resolve():
        globals().update(WS=root, WORK_ROOT=root / '.cache/harbor/agentpod/c4-official',
                         ASSETS=root / '.cache/harbor/agentpod/c4-assets')


def adopt_work_root(args) -> None:
    """``--work-root DIR``: this invocation keeps its evidence (run tree, source snapshots, temporary files) under DIR
    instead of ``c4-official``; nothing is written under :data:`WORK_ROOT`. DIR is ``c4-official-<name>`` directly
    under ``<workspace>/.cache/harbor/agentpod``; the records go to an explicit ``--records-root`` that is not the
    official one. A records root named ``records-run<...>`` (a further pass of the grid) is refused without
    ``--work-root``, so that a further pass can never add attempts to the first pass's cells."""
    official = ((WS / 'results/records').resolve(), (WS / 'results/records-dryrun').resolve())
    rr = args.records_root.resolve() if args.records_root is not None else None
    if args.work_root is None:
        if rr is not None and FURTHER_PASS_RECORDS_RE.fullmatch(rr.name):
            raise Refused(f'--records-root {rr.name} is a further pass of the grid: it needs --work-root '
                          "(its evidence never goes into the first pass's tree)")
        return
    if args.diagnostic or args.source_trial or args.legacy_form:
        raise Refused('--work-root is for a further pass of the official grid: not with --diagnostic, '
                      '--source-trial or --legacy-form')
    if rr is None or rr in official:
        raise Refused('--work-root needs --records-root DIR, and DIR must not be results/records or '
                      'results/records-dryrun')
    root = args.work_root if args.work_root.is_absolute() else WS / args.work_root
    root = root.resolve()
    if root.parent != WORK_ROOT.resolve().parent or not WORK_ROOT_NAME_RE.fullmatch(root.name):
        raise Refused(f'--work-root must be {rel_ws(WORK_ROOT.parent)}/c4-official-<name> (letters, digits, . _ -), '
                      f'not {args.work_root}')
    _WORK_ROOT_OVERRIDE[0] = root


def handed_snapshot(marker: dict, full: str) -> Path:
    """Second stage: the snapshot the first stage built, never rebuilt."""
    snap = work_root() / f'src-{full[:8]}'
    if marker.get('commit') != full or snap.resolve() != Path(marker['snapshot']):
        raise Refused(f'hand-over snapshot {marker.get("snapshot")} (commit {marker.get("commit")}) is not the '
                      f'snapshot of {full}')
    return snap


def command_origin(marker: dict | None, why: str | None = None) -> dict:
    """``command`` in attempt.json: where the command itself (not its children) ran."""
    if marker:
        return {'from': 'snapshot', 'commit': marker['commit'], 'snapshot': rel_ws(marker['snapshot']),
                'stamp': marker.get('stamp')}
    out = {'from': 'work tree' if why else 'in-process', 'module': rel_ws(Path(__file__))}
    if why:
        out['why'] = why
    return out


def _origin_text(cmd: dict) -> str:
    if cmd.get('from') == 'snapshot':
        return f'the snapshot of commit {cmd["commit"]}'
    if cmd.get('from') == 'work tree':
        return f'the work tree ({cmd.get("module")}: {cmd.get("why")})'
    return f'{cmd.get("module")} in-process (no hand-over)'


def command_sentence(state: dict) -> str | None:
    """The note sentence on where the command itself ran (None for attempts from before the
    hand-over). Steps: the development, then each evaluation."""
    steps = [('development', state.get('command'))] + [(e.get('dir') or 'evaluation', e.get('command'))
                                                        for e in state.get('evals') or []]
    if not any(isinstance(c, dict) for _, c in steps):
        return None
    commit = state.get('commit')
    if all(isinstance(c, dict) and c.get('from') == 'snapshot' and c.get('commit') == commit for _, c in steps):
        return f'the command itself ran from the snapshot of commit {commit}, the same as its children'
    parts = []
    for name, c in steps:
        where = _origin_text(c) if isinstance(c, dict) else 'a place not recorded (before the hand-over)'
        parts.append(f'{name} step: the command itself ran from {where}, its children from the snapshot of '
                     f'commit {commit}')
    return '; '.join(parts)


_COMMAND: list = [None]       # command_origin of this invocation (set by main)


# --------------------------------------------------------------------------- children
def child_env(snapshot: Path, tmpdir: Path) -> tuple[dict, list]:
    env, stripped = {}, []
    for k, v in os.environ.items():
        if k in PASSED_NAMES:
            env[k] = v
        elif k.startswith(STRIPPED_PREFIXES) or k in STRIPPED_NAMES:
            stripped.append(k)
        else:
            env[k] = v
    tmpdir.mkdir(parents=True, exist_ok=True)
    env.update(PYTHONPATH=str(snapshot / 'src'), CAESRBENCH_C4_ASSETS=str(ASSETS),
               PYTHONDONTWRITEBYTECODE='1', TMPDIR=str(tmpdir))
    return env, sorted(stripped)


def passed_env(env: dict) -> dict:
    """The operating switches (:data:`PASSED_NAMES`) a child environment carries, for the log."""
    return {k: env[k] for k in PASSED_NAMES if k in env}


def family(task: str) -> str:
    return task.split('.')[0]


def cases_parallel(args) -> int:
    """Hidden cases a D12 evaluation runs at once (1 for D10/D11, which have no case Pods)."""
    n = getattr(args, 'cases_parallel', None)
    if family(args.task) != 'D12':
        if n is not None:
            raise Refused('--cases-parallel is only for D12 tasks')
        return 1
    n = D12_CASES_PARALLEL_DEFAULT if n is None else n
    if not 1 <= n <= D12_CASES:
        raise Refused(f'--cases-parallel must be 1..{D12_CASES}')
    return n


def d12_cases(args) -> str | None:
    """Which hidden cases a D12 evaluation uses (None for D10/D11)."""
    s = getattr(args, 'd12_cases', None)
    if family(args.task) != 'D12':
        if s is not None:
            raise Refused('--d12-cases is only for D12 tasks')
        return None
    return D12_CASE_SOURCE_DEFAULT if s is None else s


def check_d12_cases(task: str, source: str | None, snapshot: Path) -> None:
    """A snapshot older than the private case tables would silently use the published cases."""
    if family(task) != 'D12' or source != 'table':
        return
    if not (snapshot / D12_CASES_MODULE).is_file():
        raise Refused(f'the snapshot {snapshot.name} has no {D12_CASES_MODULE}: '
                      'use a newer --commit or --d12-cases release')


def d12_scoring(args) -> str | None:
    """How a D12 evaluation's task score is computed (None for D10/D11)."""
    s = getattr(args, 'd12_scoring', None)
    if family(args.task) != 'D12':
        if s is not None:
            raise Refused('--d12-scoring is only for D12 tasks')
        return None
    return D12_SCORING_DEFAULT if s is None else s


def check_d12_scoring(task: str, mode: str | None, snapshot: Path) -> None:
    """A snapshot older than the efficiency module would silently give the accuracy-only score."""
    if family(task) != 'D12' or mode != 'efficiency':
        return
    if not (snapshot / D12_SCORING_MODULE).is_file():
        raise Refused(f'the snapshot {snapshot.name} has no {D12_SCORING_MODULE}: '
                      'use a newer --commit or --d12-scoring accuracy')


def d12_eval_env(state: dict) -> dict:
    env = {D12_CASES_PARALLEL_ENV: str(state.get('cases_parallel') or 1)}
    if state.get('d12_cases'):
        env[D12_CASE_SOURCE_ENV] = state['d12_cases']
    if state.get('d12_scoring'):
        env[D12_SCORING_ENV] = state['d12_scoring']
    return env


def d12_scoring_result(state: dict, e: dict, c: dict) -> dict:
    """The classification ``c`` of a D12 evaluation, checked against the scoring mode the child was
    given: a scored result must carry ``scoring`` exactly when the mode is ``efficiency`` (a child that
    did not apply it would hand over the accuracy-only score as if it were the efficiency score)."""
    mode = state.get('d12_scoring')
    sc = e.get('scoring')
    if c['status'] != 'scored' or mode is None:
        return c
    if mode == 'efficiency':
        ok = (isinstance(sc, dict) and sc.get('mode') == 'efficiency' and isinstance(sc.get('formula'), str)
              and isinstance(sc.get('table_sha256'), str) and re.fullmatch(r'[0-9a-f]{64}', sc['table_sha256'])
              and isinstance(e.get('accuracy_only_score'), (int, float))
              and not isinstance(e.get('accuracy_only_score'), bool))
        if not ok:
            return {'status': 'infra_error', 'score': None, 'rule_score': None,
                    'note': 'evaluation did not apply the D12 efficiency scoring'}
    elif sc is not None or 'accuracy_only_score' in e:
        return {'status': 'infra_error', 'score': None, 'rule_score': None,
                'note': f'evaluation applied a D12 scoring although {mode!r} was asked'}
    return c


def scoring_clause(state: dict) -> str | None:
    """The record note's clause on the D12 scoring (no reference numbers): ``scoring: <formula>
    (table <12 hex>); accuracy-only score <x.xx>``; None unless a scored D12 evaluation applied it."""
    sc = state.get('d12_scoring_applied')
    if family(state.get('task') or '') != 'D12' or state.get('status') != 'scored' or not isinstance(sc, dict):
        return None
    return (f'scoring: {sc["formula"]} (table {sc["table_sha256"][:12]}); '
            f'accuracy-only score {float(sc["accuracy_only_score"]):.2f}')


def d10_cases(args) -> str | None:
    """Which D10 form (and hidden cases) a D10 cell uses (None for D11/D12)."""
    s = getattr(args, 'd10_cases', None)
    if family(args.task) != 'D10':
        if s is not None:
            raise Refused('--d10-cases is only for D10 tasks')
        return None
    return D10_CASE_SOURCE_DEFAULT if s is None else s


def check_d10_cases(task: str, source: str | None, snapshot: Path) -> None:
    """A snapshot older than the v2 form would silently run the frozen release and its one case."""
    if family(task) != 'D10' or source != 'v2':
        return
    if not (snapshot / D10_CASES_MODULE).is_file():
        raise Refused(f'the snapshot {snapshot.name} has no {D10_CASES_MODULE}: '
                      'use a newer --commit or --d10-cases release')


def d10_env(source: str | None) -> dict | None:
    return {D10_CASE_SOURCE_ENV: source} if source else None


def source_trial(args) -> bool:
    """--source-trial: only for the trial's tasks."""
    on = bool(getattr(args, 'source_trial', False))
    if on and args.task not in SOURCE_TRIAL_TASKS:
        raise Refused(f'--source-trial is only for {SOURCE_TRIAL_TASKS[0]}..{SOURCE_TRIAL_TASKS[-1]}')
    return on


def check_source_trial(on: bool, snapshot: Path) -> None:
    """A snapshot without the trial module would silently run the normal form."""
    if on and not (snapshot / SOURCE_TRIAL_MODULE).is_file():
        raise Refused(f'the snapshot {snapshot.name} has no {SOURCE_TRIAL_MODULE}: use a newer --commit')


def child_extra_env(d10_source: str | None, trial: bool) -> dict | None:
    """The environment every child of the cell gets: the D10 form and, with --source-trial, the switch."""
    env = dict(d10_env(d10_source) or {})
    if trial:
        env[SOURCE_TRIAL_ENV] = '1'
    return env or None


def source_form(args) -> str | None:
    """The form of a D10.1-D11.5 cell from the flags: FORM_SOURCE (default, official), FORM_LEGACY
    (--legacy-form) or FORM_TRIAL (--source-trial); None for D12 (both flags refused there)."""
    trial = source_trial(args)
    legacy = bool(getattr(args, 'legacy_form', False))
    if trial and legacy:
        raise Refused('--source-trial and --legacy-form exclude each other')
    if args.task not in SOURCE_TRIAL_TASKS:
        if legacy:
            raise Refused(f'--legacy-form is only for {SOURCE_TRIAL_TASKS[0]}..{SOURCE_TRIAL_TASKS[-1]}')
        return None
    return FORM_TRIAL if trial else FORM_LEGACY if legacy else FORM_SOURCE


def form_switch(form: str | None) -> bool:
    """Whether the children get SOURCE_TRIAL_ENV (the submit-source form)."""
    return form in (FORM_SOURCE, FORM_TRIAL)


def state_form(state: dict) -> str | None:
    """The form an attempt was developed in. Attempts from before the switch carry no
    ``source_form``: with ``source_trial`` they are the trial, else (D10/D11) the old form."""
    if state.get('source_form'):
        return state['source_form']
    if state.get('source_trial'):
        return FORM_TRIAL
    return FORM_PRESWITCH if state.get('task') in SOURCE_TRIAL_TASKS else None


def form_supported(snap_dir: Path) -> bool:
    """Whether the snapshot's own c4_official.py knows the switch of D10/D11 to the submit-source form."""
    f = Path(snap_dir) / 'src' / 'caesrbench' / 'agentpod' / 'tasks' / 'c4_official.py'
    return f.is_file() and not f.is_symlink() and FORM_MARKER in f.read_bytes()


def form_refusal(name: str) -> str:
    return (f'the snapshot {name} predates the switch of D10/D11 to the submit-source form: use a commit at or '
            f'after that switch (its c4_official.py has SOURCE_FORM_IS_DEFAULT = True), or --source-trial for '
            f'the pre-switch trial bookkeeping')


def check_form_handover(form: str | None, snapshot: Path) -> None:
    """Before handing a D10/D11 cell over to ``snapshot`` (default form or --legacy-form): a snapshot
    that can take over but predates the switch would run the old form under the default (and does
    not know --legacy-form), so it is refused. --source-trial keeps working with any snapshot."""
    if form in (FORM_SOURCE, FORM_LEGACY) and handover_supported(snapshot) and not form_supported(snapshot):
        raise Refused(form_refusal(Path(snapshot).name))


def commit_supports_form(full: str) -> bool:
    """Read only (``git show``): whether ``full``'s c4_official.py has the form marker."""
    r = subprocess.run(['git', '-C', str(WS), 'show', f'{full}:src/caesrbench/agentpod/tasks/c4_official.py'],
                       capture_output=True)
    return r.returncode == 0 and FORM_MARKER in r.stdout


def eval_source_form(args, state: dict) -> str | None:
    """--eval-only: the form the attempt's development used; flags naming another form are refused.
    A pre-switch attempt without --source-trial (old form) is evaluated in its old form by the
    plain command (its records are in the official root, as before)."""
    recorded = state_form(state)
    wanted = source_form(args)
    if wanted == recorded or (recorded == FORM_PRESWITCH and wanted == FORM_SOURCE):
        return recorded
    names = {FORM_SOURCE: 'the submit-source form (default)', FORM_LEGACY: '--legacy-form',
             FORM_TRIAL: '--source-trial', FORM_PRESWITCH: 'the old form before the switch (no flag)', None: 'D12'}
    raise Refused(f'the attempt was developed with {names.get(recorded, recorded)}, not '
                  f'{names.get(wanted, wanted)}; an evaluation uses the form of its development')


def eval_source_trial(args, state: dict) -> bool:
    """--eval-only: the form the attempt's development used (see :func:`eval_source_form`)."""
    return eval_source_form(args, state) == FORM_TRIAL


def form_clause(state: dict) -> str | None:
    """The record note's clause of the form of a D10/D11 cell (after an evaluation stated its
    sequences): ``form: submit source (sequences <12 hex>)`` (default), ``trial: submit source ...``
    (--source-trial, as before the switch), :data:`LEGACY_FORM_NOTE` (--legacy-form); none for a
    pre-switch attempt in the old form."""
    form = state_form(state)
    if form == FORM_LEGACY:
        return LEGACY_FORM_NOTE
    if form not in (FORM_SOURCE, FORM_TRIAL):
        return None
    word = 'trial' if form == FORM_TRIAL else 'form'
    sha = state.get('source_trial_sequences_sha256')
    return f'{word}: submit source (sequences {sha[:12]})' if isinstance(sha, str) and sha else f'{word}: submit source'


trial_clause = form_clause


def eval_d10_cases(args, state: dict) -> str | None:
    """--eval-only: the form the attempt's development used (an attempt from before the option ran
    the frozen release); a different --d10-cases is refused."""
    if family(args.task) != 'D10':
        return d10_cases(args)
    recorded = state.get('d10_cases') or 'release'
    wanted = getattr(args, 'd10_cases', None)
    if wanted is not None and wanted != recorded:
        raise Refused(f'--d10-cases {wanted}: the attempt was developed with {recorded!r}; '
                      'an evaluation uses the form of its development')
    return recorded


def check_cases_parallel(task: str, parallel: int, snapshot: Path) -> None:
    """A snapshot older than the option would silently run the cases one by one."""
    if family(task) != 'D12' or parallel == 1:
        return
    src = snapshot / D12_EVAL_SOURCE
    if not src.is_file() or D12_CASES_PARALLEL_ENV not in src.read_text(errors='replace'):
        raise Refused(f'the snapshot {snapshot.name} has no {D12_CASES_PARALLEL_ENV} in {D12_EVAL_SOURCE}: '
                      'use a newer --commit or --cases-parallel 1')


def resources(args, parallel: int) -> dict:
    """The ``WB_PLAN=`` line: GPUs and Pods the cell holds at once in each phase (both phases are
    always stated; ``phase`` says which of them this invocation runs)."""
    task = args.task
    if family(task) == 'D12':
        typical, worst = D12_EVAL_SECONDS[parallel]
        ev = {'gpus_peak': 2 * parallel, 'pods_peak': 2 * parallel}
    else:
        typical, worst = HOST_EVAL_SECONDS
        ev = {'gpus_peak': 0, 'pods_peak': 0}
    ev.update(typical_seconds=typical, worst_seconds=worst)
    return {'task': task, 'model_slug': args.model_slug, 'budget_seconds': args.budget,
            'phase': 'dev' if args.dev_only else 'eval' if args.eval_only else 'all',
            'dev': dict(DEV_RESOURCES[family(task)]), 'eval': ev, 'node': machine_node()}


def run_child(kind: str, args: list, *, snapshot: Path, tmpdir: Path, out_log: Path, log, extra_env=None) -> int:
    env, stripped = child_env(snapshot, tmpdir)
    passed = passed_env(env)
    env.update(extra_env or {})
    argv = [*CHILD_COMMANDS[kind], *[str(a) for a in args]]
    log(f'child {kind} start', argv=argv[len(CHILD_COMMANDS[kind]) - 1:] if kind != 'check' else ['check', *args],
        stripped_env=stripped, passed_env=passed, log=str(out_log))
    t = time.monotonic()
    with open(out_log, 'ab') as f:
        rc = subprocess.run(argv, cwd=str(snapshot), env=env, stdin=subprocess.DEVNULL, stdout=f,
                            stderr=subprocess.STDOUT, pass_fds=tuple(_LOCK_FDS)).returncode
    log(f'child {kind} end', rc=rc, seconds=round(time.monotonic() - t, 1))
    return rc


def task_check(task: str, snapshot: Path, log, extra_env=None) -> dict:
    out = work_root() / 'tmp' / f'check-{task}-{os.getpid()}-{secrets.token_hex(2)}.log'
    out.parent.mkdir(parents=True, exist_ok=True)
    rc = run_child('check', [task], snapshot=snapshot, tmpdir=work_root() / 'tmp', out_log=out, log=log,
                   extra_env=extra_env)
    got = None
    for line in out.read_text(errors='replace').splitlines():
        if line.startswith('WB_CHECK='):
            got = json.loads(line[len('WB_CHECK='):])
    if rc != 0 or not got:
        return {'ok': False, 'problems': [f'check child rc={rc}; see {out}']}
    return got


def free_bytes(path: Path) -> int:
    st = os.statvfs(path)
    return st.f_bavail * st.f_frsize


# --------------------------------------------------------------------------- agent container OOM-killed
# All task families; names and wording as c2_official: the session ended because the agent Pod was gone or terminal
# (``result.exit_reason``); the cluster's view is ``result.agent_pod_end`` (else ``dev/agent_pod_end.json``),
# fields of ``kube.pod_end_state``. An agent container OOM-killed by the agent's own processes is the
# agent's doing: the last accepted submission is evaluated, no rerun. Every other Pod end is infra_error.
POD_TERMINATED_EXIT = 'agent_pod_terminated'
OOM_REASON = 'OOMKilled'
OOM_HEAD = 'session ended early: agent container was OOM-killed'


def agent_pod_end(dev: Path, res: dict) -> dict | None:
    """``result.json`` ``agent_pod_end``, else ``dev/agent_pod_end.json``; None when neither is a readable dict."""
    pe = res.get('agent_pod_end') if isinstance(res, dict) else None
    if not isinstance(pe, dict):
        pe = load_json(Path(dev) / 'agent_pod_end.json')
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


def _key_scan_ok(run: dict, fake: bool) -> bool:
    """``run.json`` ``key_scan_run_dir.hits`` is the integer 0; the fake agent (no key, so no scan) may have
    none (c1_official's rule for the OOM path)."""
    scan = run.get('key_scan_run_dir')
    if scan is None and fake:
        return True
    hits = scan.get('hits') if isinstance(scan, dict) else None
    return isinstance(hits, int) and not isinstance(hits, bool) and hits == 0


def oom_development(dev: Path, res: dict) -> dict:
    """Development outcome of an OOM-killed agent container (after the normal checks; c2_official's
    ``oom_outcome``). No accepted submission -> ``invalid_submission``. Otherwise the LAST accepted
    submission must be the session's final one as ``result.json`` names it (``final.n``, ``submission``
    valid with its path), and its kept copy must match its sha256 and ``.files.json``; then
    ``submitted_eval_pending`` with ``oom`` (``n``, ``pct``) for the record's sentence. An inconsistency is
    ``infra_error`` (a person decides)."""
    from caesrbench.agentpod.session import tree_manifest
    pct = _pct(res.get('budget_used_fraction'))
    accepted = [s for s in res.get('submissions') or [] if isinstance(s, dict) and s.get('accepted') is True]
    if not accepted:
        return {'status': 'invalid_submission', 'rule_score': 0.0,
                'note': f'no accepted submission: agent container was OOM-killed at {pct} of the budget before any '
                        'submission was accepted'}
    last = accepted[-1]
    n, sha = last.get('n'), last.get('sha256')
    sub, final = res.get('submission') or {}, res.get('final') or {}
    copy = _kept_copy(dev, res)
    why = None
    if not (isinstance(n, int) and not isinstance(n, bool)) or final.get('n') != n or sub.get('valid') is not True:
        why = f'final {res.get("final")!r}, submission valid {sub.get("valid")!r}'
    elif copy is None or sub.get('path') != f'submissions/{copy.name}':
        why = f'no kept copy matching submission path {sub.get("path")!r}'
    else:
        digest = tree_manifest(copy)[0]
        listed_file = copy.parent / f'{copy.name}.files.json'
        listed = load_json(listed_file) if listed_file.is_file() else None
        if digest != sha or not isinstance(listed, dict) or listed.get('sha256') != digest:
            why = (f'digest of {sub.get("path")} is {digest}; result.json has {sha!r}, {listed_file.name} has '
                   f'{(listed or {}).get("sha256")!r}')
    if why:
        return {'status': 'infra_error',
                'note': f'agent container was OOM-killed at {pct} of the budget; the last accepted submission #{n} '
                        f'cannot be evaluated as it stands: {why}'[:1000]}
    return {'status': 'submitted_eval_pending', 'final_submission': str(copy),
            'note': f'final submission {sub["path"]} ({final.get("source") or sub.get("mode")})',
            'oom': {'n': n, 'pct': pct}}


def oom_sentence(state: dict) -> str | None:
    """The record note's sentence after an OOM-killed agent container (``state['oom']``): ``session ended
    early: agent container was OOM-killed; budget used X%; evaluated submission #n, the last accepted`` once
    an evaluation ran; before it (``--dev-only``) ``submission #n, the last accepted, is the one to evaluate``
    (c2_official's pending wording); after a failed effort gate ``submission #n, the last accepted, not
    evaluated``."""
    o = state.get('oom')
    if not isinstance(o, dict):
        return None
    n = o.get('n')
    if state.get('gate_failed'):
        what = f'submission #{n}, the last accepted, not evaluated'
    elif state.get('evals'):
        what = f'evaluated submission #{n}, the last accepted'
    else:
        what = f'submission #{n}, the last accepted, is the one to evaluate'
    return f'{OOM_HEAD}; budget used {o.get("pct")}; {what}'


# --------------------------------------------------------------------------- classification
def classify_development(dev: Path, expect_slug: str | None = None, *, fake: bool = False) -> dict:
    """Development evidence -> ``{status, note, final_submission, ended_by, budget_used_fraction,
    cli, cli_version, effort, node}`` (plus ``oom`` and ``oom_killed`` after an OOM-killed agent
    container). Fields read: run.json ``error``, ``failure``, ``ok``,
    ``cleanup_all_gone``, ``companions.*.target_valid``, ``agent_info`` (``cli_version``,
    ``model_slug``: with ``expect_slug`` a different slug is an infrastructure problem), cleanup.json ``all_gone``; result.json ``submission``
    (``valid``, ``path``), ``ended_by``, ``budget_used_fraction``; for ``exit_reason ==
    'agent_pod_terminated'`` ``agent_pod_end`` (else ``dev/agent_pod_end.json``),
    ``submissions``, ``final`` and run.json ``key_scan_run_dir`` (``fake``: may be absent).

    Agent Pod terminated: with ``container.terminated.reason == 'OOMKilled'``, run.json without
    ``error``/``failure`` and a key scan with 0 hits, ``ok`` false is not a problem and
    :func:`oom_development` decides; otherwise ``infra_error`` with the Pod-end
    facts in the note (never evaluated automatically, never re-run)."""
    dev = Path(dev)
    run = load_json(dev / 'run.json')
    res = load_json(dev / 'result.json') or {}
    cleanup = load_json(dev / 'cleanup.json') or {}
    out = {'final_submission': None, 'ended_by': res.get('ended_by'),
           'budget_used_fraction': res.get('budget_used_fraction'), 'cli': None, 'cli_version': None,
           'node': None}
    if not isinstance(run, dict):
        return dict(out, status='infra_error', note='development wrote no run.json (harness error)')
    info = run.get('agent_info') or {}
    out['cli'] = info.get('cli') or run.get('agent')
    out['cli_version'] = info.get('cli_version')
    out['effort'] = info.get('reasoning_effort')
    out['node'] = (run.get('agent_pod_times') or {}).get('node')
    if out['ended_by'] is None:
        out['ended_by'] = (run.get('session') or {}).get('ended_by')
    if out['budget_used_fraction'] is None:
        out['budget_used_fraction'] = (run.get('session') or {}).get('budget_used_fraction')
    problems = []
    if run.get('error'):
        problems.append(f'harness error: {str(run["error"])[:300]}')
    if run.get('failure'):
        problems.append(f'failure: {run["failure"]}')
    if expect_slug is not None:
        if info.get('model_slug') != expect_slug:
            problems.append(f'run.json model_slug {info.get("model_slug")!r}, expected {expect_slug!r}')
    if run.get('cleanup_all_gone') is not True or cleanup.get('all_gone') is not True:
        problems.append('cleanup not confirmed')
    for name, comp in sorted((run.get('companions') or {}).items()):
        if isinstance(comp, dict) and 'target_valid' in comp and comp.get('target_valid') is not True:
            problems.append(f'companion {name}: target_valid {comp.get("target_valid")}')
        elif isinstance(comp, dict) and comp.get('evidence_error'):
            problems.append(f'companion {name}: evidence error')
    oom = False
    if res.get('exit_reason') == POD_TERMINATED_EXIT:
        # An OOM-killed agent container is the agent's own
        # doing and goes on to the normal checks; every other Pod end stays an infrastructure error with the
        # Pod-end facts in the note, for a person to decide.
        pe = agent_pod_end(dev, res)
        if oom_killed(pe) and not run.get('error') and not run.get('failure') and _key_scan_ok(run, fake):
            oom = True
        else:
            if oom_killed(pe) and not _key_scan_ok(run, fake):
                scan = run.get('key_scan_run_dir')
                problems.append(f'key scan of the run directory: hits '
                                f'{scan.get("hits") if isinstance(scan, dict) else None!r}, not 0')
            problems.append(f'development infrastructure failure: {str(res.get("error"))[:300]}; {pod_end_facts(pe)}')
    if not problems and run.get('ok') is not True and not oom:
        problems.append('run not ok')
    if not problems and not res:
        problems.append('no result.json')
    if problems:
        return dict(out, status='infra_error', note='; '.join(problems)[:1000])
    sub = res.get('submission') or {}
    path = sub.get('path')
    if oom and not (sub.get('valid') is not True and res.get('submission_check_unavailable') is True):
        return dict(out, oom_killed=True, **oom_development(dev, res))
    if sub.get('valid') is True and path and (dev / path).is_dir():
        return dict(out, status='submitted_eval_pending', final_submission=str((dev / path).resolve()),
                    note=f'final submission {path} ({(res.get("final") or {}).get("source")})')
    if res.get('submission_check_unavailable') is True:
        # the last submission was refused because the submit-time check itself could not
        # be run (interpreter or hook unavailable), not because of what the agent submitted
        reason = str(sub.get('reason') or '')[:300]
        return dict(out, status='infra_error',
                    note='no accepted submission: the submission check could not be run'
                         + (f' ({reason})' if reason else ''))
    return dict(out, status='invalid_submission', rule_score=0.0, note='no accepted submission')


def classify_evaluation(ev: Path, rc: int | None = None) -> dict:
    """evaluation.json -> ``{status, score, rule_score, note}``. ``ok`` with a numeric ``score`` and
    ``cleanup_all_gone`` -> scored; ``invalid_program`` (D12 freeze refused) -> invalid_submission
    with rule_score None; judgment status ``invalid_submission`` -> invalid_submission (rule 0.0);
    unconfirmed cleanup, infrastructure case or judge status, host call failure or any other
    exception -> infra_error; any other judgment status -> error."""
    e = load_json(Path(ev) / 'evaluation.json')
    if not isinstance(e, dict):
        return {'status': 'infra_error', 'score': None, 'rule_score': None,
                'note': f'evaluation wrote no evaluation.json (rc={rc})'}
    err = str(e.get('error') or '')
    if e.get('cleanup_all_gone') is not True:
        return {'status': 'infra_error', 'score': None, 'rule_score': None,
                'note': 'evaluation cleanup not confirmed' + (f'; {err[:300]}' if err else '')}
    score = e.get('score')
    if e.get('ok') is True and isinstance(score, (int, float)) and not isinstance(score, bool) and not e.get('partial'):
        return {'status': 'scored', 'score': float(score), 'rule_score': None, 'note': None}
    m = re.search(r'invalid_program: (.*)', err)
    if m:
        return {'status': 'invalid_submission', 'score': None, 'rule_score': None,
                'note': f'evaluation refused the frozen program: {m.group(1)[:300]}'}
    infra_cases = [b.get('case_index') for b in e.get('cases_brief') or []
                   if b.get('status') in INFRA_JUDGE_STATUSES]
    if infra_cases:
        return {'status': 'infra_error', 'score': None, 'rule_score': None,
                'note': f'infrastructure cases {infra_cases} after retries'}
    m = re.search(r'judgment not completed: ([A-Za-z_]+):', err)
    if m:
        st = m.group(1)
        if st in INFRA_JUDGE_STATUSES:
            return {'status': 'infra_error', 'score': None, 'rule_score': None, 'note': f'judgment status {st}'}
        if st in INVALID_JUDGE_STATUSES:
            return {'status': 'invalid_submission', 'score': None, 'rule_score': INVALID_JUDGE_STATUSES[st],
                    'note': f'judgment status {st}'}
        return {'status': 'error', 'score': None, 'rule_score': None, 'note': f'judgment status {st}'}
    if e.get('partial'):
        return {'status': 'error', 'score': None, 'rule_score': None, 'note': 'partial evaluation (no task score)'}
    return {'status': 'infra_error', 'score': None, 'rule_score': None,
            'note': f'evaluation failed: {err[:300] or "not ok"}'}


def effort_gate(dev: Path, want_model: str) -> dict:
    """Model and effort of the run as the CLI's own records show them, through the shared
    :func:`conformance.observed_model_effort` (the requirement is that the launch sets high; the
    records are read back as a check):

    * ``confirmed``: evaluated; the record's effort is the value read;
    * ``unconfirmed`` (nothing readable, e.g. OpenCode): evaluated all the same; the record's effort
      is the one requested at launch (``run.json``) and its note says ``effort not read back: ...``;
    * ``mismatch`` (another effort or model was read): status ``error``, not evaluated; the record's
      effort is the value read.
    A requested effort other than high is refused like a mismatch. Returns ``{ok, effort, model,
    status, note, read_back_note, check}``; ``check`` is the function's dictionary as returned
    (written to ``<attempt>/effort_check.json``)."""
    from caesrbench.agentpod import conformance
    try:
        check = conformance.observed_model_effort(Path(dev), expect_model=want_model, expect_effort=EFFORT)
    except Exception as exc:  # noqa: BLE001 - an unreadable record is "not read back", not a mismatch
        check = {'status': 'unconfirmed', 'reason': f'observed_model_effort failed: {type(exc).__name__}: {exc}'[:500],
                 'efforts': [], 'models': [], 'requested': {'model': want_model, 'effort': EFFORT}}
    status = check.get('status')
    info = (load_json(Path(dev) / 'run.json') or {}).get('agent_info') or {}
    requested = (info.get('requested') or {}).get('effort') or info.get('reasoning_effort')
    read = ','.join(str(e) for e in check.get('efforts') or []) or None
    models = ','.join(str(m) for m in check.get('models') or []) or None
    out = {'ok': False, 'effort': read, 'model': models, 'status': status, 'requested_effort': requested,
           'note': None, 'read_back_note': None, 'check': check}
    if requested != EFFORT:
        out['note'] = f'effort_not_requested: run.json requests effort {requested!r}, not {EFFORT!r}'
    elif status == 'confirmed':
        out['ok'] = True
    elif status == 'unconfirmed':
        out.update(ok=True, effort=requested, read_back_note=f'effort not read back: {check.get("reason")}'[:600])
    else:
        out['note'] = f'effort_mismatch ({status}): {check.get("reason")}'[:1000]
    return out


# --------------------------------------------------------------------------- footprint
KEEP, CAND = 'keep', 'candidate'
# (pattern relative to the attempt directory, class, reason); first match wins. ``E`` = eval*.
_RULES = [
    ('command.log', KEEP, 'command step log'),
    ('attempt.json', KEEP, 'attempt record'),
    ('cleanup_plan.json', KEEP, 'cleanup plan'),
    ('effort_check.json', KEEP, 'model and effort as the CLI recorded them (conformance.observed_model_effort)'),
    ('dev.log', KEEP, 'development child output'),
    ('E.log', KEEP, 'evaluation child output'),
    ('tmp', CAND, 'temporary directory of the child commands'),
    ('dev/bundle', CAND, 'copy of the agent bundle (pinned source kept elsewhere)'),
    ('dev/host', CAND, 'material staging (launchers, libraries, overrides), re-derivable'),
    ('dev/trajectory_work', CAND, 'trajectory conversion scratch'),
    ('dev/agent_logs', KEEP, 'agent logs'),
    ('dev/trajectory.json', KEEP, 'unified trajectory'),
    ('dev/submissions/*.files.json', KEEP, 'submission file list (record)'),
    ('dev/c4_target/host', CAND, 'target runtime staging, re-derivable'),
    ('dev/c4_target/*', KEEP, 'target/companion evidence'),
    ('dev/*', KEEP, 'run evidence'),
    ('E/submission', CAND, 'copy of the accepted submission (original kept in dev/submissions)'),
    ('E/hosts', CAND, 'per-case host staging of the evaluation Pods (incl. the program copy)'),
    ('E/pods/*/host', CAND, 'per-case host staging, re-derivable'),
    ('E/pods/*/c4_target/host', CAND, 'per-case target runtime staging, re-derivable'),
    ('E/pods/*/c4_target/*', KEEP, 'per-case target evidence'),
    ('E/pods/*/*', KEEP, 'per-case Pod evidence'),
    ('E/*', KEEP, 'evaluation report and records'),
]
_EXPAND = ('', 'dev', 'dev/submissions', 'dev/c4_target', 'E', 'E/pods', 'E/pods/*', 'E/pods/*/c4_target')
# directories whose keep children are merged into one row
_MERGE_KEEP = ('dev/c4_target', 'E/pods/*', 'E/pods/*/c4_target')
LARGE = 1 << 20


def _norm(rel: str) -> str:
    """``eval``/``eval-2`` -> ``E`` in the first component (for matching only)."""
    head, sep, rest = rel.partition('/')
    if re.fullmatch(r'eval(-\d+)?', head):
        head = 'E'
    elif re.fullmatch(r'eval(-\d+)?\.log', head):
        head = 'E.log'
    return head + sep + rest


def _size(p: Path) -> tuple[int, int]:
    if p.is_symlink() or not p.is_dir():
        try:
            return p.lstat().st_size, 1
        except OSError:
            return 0, 0
    b = n = 0
    for root, dirs, files in os.walk(p, followlinks=False):
        for name in files + [d for d in dirs if os.path.islink(os.path.join(root, d))]:
            try:
                b += os.lstat(os.path.join(root, name)).st_size
                n += 1
            except OSError:
                pass
    return b, n


def _final_submission_rel(attempt: Path) -> str | None:
    res = load_json(attempt / 'dev' / 'result.json') or {}
    sub = res.get('submission') or {}
    if sub.get('valid') is True and sub.get('path'):
        return f'dev/{sub["path"]}'
    return None


def footprint(attempt: Path) -> list[dict]:
    attempt = Path(attempt).resolve()
    final = _final_submission_rel(attempt)
    rows: list[dict] = []

    def rule_for(rel: str):
        if final and (rel == final or rel == final + '.validate'):
            return KEEP, 'final accepted submission' + (' (validation record)' if rel != final else '')
        if rel.startswith('dev/submissions/') and rel.count('/') == 2 and not rel.endswith('.files.json'):
            return CAND, 'superseded submission copy or its validation scratch'
        n = _norm(rel)
        for pat, cls, why in _RULES:
            if fnmatch.fnmatchcase(n, pat) and n.count('/') == pat.count('/'):
                return cls, why
        return None

    def visit(rel: str):
        p = attempt / rel if rel else attempt
        n = _norm(rel)
        expand = p.is_dir() and not p.is_symlink() and any(
            fnmatch.fnmatchcase(n, e) and n.count('/') == e.count('/') for e in _EXPAND if e) or rel == ''
        if expand:
            merge = any(fnmatch.fnmatchcase(n, m) and n.count('/') == m.count('/') for m in _MERGE_KEEP)
            merged = {'bytes': 0, 'files': 0, 'names': 0}
            for child in sorted(p.iterdir(), key=lambda c: c.name):
                crel = f'{rel}/{child.name}' if rel else child.name
                cn = _norm(crel)
                if merge and not any(fnmatch.fnmatchcase(cn, e) and cn.count('/') == e.count('/') for e in _EXPAND):
                    r = rule_for(crel)
                    if r and r[0] == KEEP:
                        b, f = _size(child)
                        merged['bytes'] += b
                        merged['files'] += f
                        merged['names'] += 1
                        continue
                visit(crel)
            if merge and merged['names']:
                r = rule_for(f'{rel}/x') or (KEEP, 'evidence')
                rows.append({'path': f'{rel}/(other entries: {merged["names"]})', 'bytes': merged['bytes'],
                             'files': merged['files'], 'class': KEEP, 'reason': r[1]})
            return
        b, f = _size(p)
        r = rule_for(rel)
        if r is None:
            r = (CAND, 'unclassified, large') if b >= LARGE else (KEEP, 'unclassified, small')
        rows.append({'path': rel, 'bytes': b, 'files': f, 'class': r[0], 'reason': r[1]})

    visit('')
    return rows


def totals(rows) -> dict:
    t = {'bytes': 0, 'files': 0, KEEP: {'bytes': 0, 'files': 0}, CAND: {'bytes': 0, 'files': 0}}
    for r in rows:
        t['bytes'] += r['bytes']
        t['files'] += r['files']
        t[r['class']]['bytes'] += r['bytes']
        t[r['class']]['files'] += r['files']
    return t


def print_footprint(attempt: Path) -> int:
    attempt = Path(attempt).resolve()
    if not attempt.is_dir():
        print(f'not a directory: {attempt}', file=sys.stderr)
        return EXIT_REFUSED
    rows = footprint(attempt)
    w = max([len(r['path']) for r in rows] + [4])
    print(f'{"path":<{w}}  {"bytes":>12}  {"files":>6}  class      reason')
    for r in rows:
        print(f'{r["path"]:<{w}}  {r["bytes"]:>12}  {r["files"]:>6}  {r["class"]:<9}  {r["reason"]}')
    t = totals(rows)
    print(f'total {t["bytes"]} bytes, {t["files"]} files; keep {t[KEEP]["bytes"]} bytes / {t[KEEP]["files"]} files; '
          f'candidate {t[CAND]["bytes"]} bytes / {t[CAND]["files"]} files')
    return 0


def write_cleanup_plan(attempt: Path, status: str) -> dict:
    """``cleanup_plan.json``: candidates only for scored/invalid_submission; nothing is deleted."""
    attempt = Path(attempt).resolve()
    rows = [r for r in footprint(attempt) if r['path'] != 'cleanup_plan.json']
    keep, cand = [], []
    for r in rows:
        item = {k: r[k] for k in ('path', 'bytes', 'files', 'reason')}
        if r['class'] == CAND and status in ('scored', 'invalid_submission'):
            cand.append(item)
        else:
            if r['class'] == CAND:
                item['reason'] = f'kept while status is {status}: {item["reason"]}'
            keep.append(item)
    plan = {'schema': PLAN_SCHEMA, 'attempt_dir': rel_ws(attempt), 'generated_utc': utc(), 'status': status,
            'keep': keep, 'candidates': cand,
            'totals': {'keep_bytes': sum(i['bytes'] for i in keep), 'keep_files': sum(i['files'] for i in keep),
                       'candidate_bytes': sum(i['bytes'] for i in cand),
                       'candidate_files': sum(i['files'] for i in cand)}}
    write_json_atomic(attempt / 'cleanup_plan.json', plan)
    return plan


# --------------------------------------------------------------------------- records
_RUNS = ['runs']             # run tree of the invocation: 'runs', or 'runs-<records root name>' (--diagnostic)


def cell_dir(budget: int, task: str, slug: str) -> Path:
    return work_root() / _RUNS[0] / str(budget) / task / slug


def record_path(records_root: Path, budget: int, task: str, slug: str) -> Path:
    return Path(records_root) / str(budget) / task / f'{slug}.json'


def attempt_numbers(cell: Path) -> list[int]:
    if not cell.is_dir():
        return []
    return sorted(int(m.group(1)) for c in cell.iterdir() if (m := re.fullmatch(r'attempt-(\d+)', c.name)))


def new_attempt_dir(cell: Path, wanted: int | None) -> tuple[int, Path]:
    """A new ``attempt-<n>`` (never an existing one): ``wanted`` or the next free number."""
    cell.mkdir(parents=True, exist_ok=True)
    while True:
        n = wanted if wanted is not None else (max(attempt_numbers(cell), default=0) + 1)
        d = cell / f'attempt-{n}'
        try:
            d.mkdir()
        except FileExistsError:
            if wanted is not None:
                raise Refused(f'{d} exists: an attempt directory is never reused') from None
            continue
        return n, d


def attempt_summaries(cell: Path) -> list[dict]:
    out = []
    for n in attempt_numbers(cell):
        a = load_json(cell / f'attempt-{n}' / 'attempt.json') or {}
        out.append({'attempt': n, 'status': a.get('status'), 'score': a.get('score'),
                    'run_dir': a.get('run_dir'), 'eval_dir': a.get('eval_dir'), 'order_id': a.get('order_id'),
                    'updated_utc': a.get('updated_utc')})
    return out


# results/records/README.md: exactly these fields; rule_score only with invalid_submission; the
# string fields are strings ('' when unknown).
RECORD_FIELDS = ('schema', 'task', 'model', 'model_slug', 'model_id', 'cli', 'cli_version', 'effort',
                 'budget_seconds', 'status', 'score', 'budget_used_fraction', 'ended_by', 'attempt',
                 'commit', 'node', 'run_dir', 'eval_dir', 'started_utc', 'updated_utc', 'note')
STR_FIELDS = ('task', 'model', 'model_slug', 'model_id', 'cli', 'cli_version', 'effort', 'ended_by', 'commit',
              'node', 'run_dir', 'eval_dir', 'started_utc', 'updated_utc', 'note')


def machine_node() -> str:
    try:
        addrs = subprocess.run(['hostname', '-I'], capture_output=True, text=True, timeout=10).stdout.split()
    except (OSError, subprocess.SubprocessError):
        addrs = []
    return 'node2' if set(addrs) & set(NODE2_ADDRESSES) else 'node1'


def cases_clause(state: dict) -> str | None:
    """The record note's clause on the hidden cases of the evaluation (the record has no field for
    it): D10 ``cases: v2 (release <12 hex>)`` / ``cases: release``, D12 ``cases: table (<12 hex>)`` /
    ``cases: release``; None for D11 and before an evaluation set the source in the state."""
    fam = family(state.get('task') or '')
    if fam == 'D10':
        src, sha = state.get('d10_case_source'), state.get('d10_release_sha256')
        hint = 'v2'
    elif fam == 'D12':
        src, sha = state.get('d12_case_source'), state.get('d12_case_table_sha256')
        hint = 'table'
    else:
        return None
    if not src:
        return None
    if src == hint and isinstance(sha, str) and sha:
        return f'cases: v2 (release {sha[:12]})' if fam == 'D10' else f'cases: table ({sha[:12]})'
    return f'cases: {src}'


def make_record(state: dict) -> dict:
    rec = {k: state.get(k) for k in RECORD_FIELDS}
    rec['schema'] = SCHEMA
    rec['cli'] = state.get('record_cli')           # routes.MODELS[slug].route
    if state.get('session_error_sentence'):        # --eval-accepted-after-session-error: after the note
        rec['note'] = (f'{rec["note"]}; ' if rec['note'] else '') + state['session_error_sentence']
    oom = oom_sentence(state)                      # at the same place
    if oom:
        rec['note'] = (f'{rec["note"]}; ' if rec['note'] else '') + oom
    sentence = command_sentence(state)             # where the command itself ran (hand-over)
    if sentence:
        rec['note'] = sentence + (f'; {rec["note"]}' if rec['note'] else '')
    # effort gate: the value the CLI's records show; the requested one when nothing could be read
    # back (said in the note); 'high' before the gate ran; a refused run (status error) carries the
    # value read, or 'unconfirmed'
    gate = state.get('gate')
    rec['effort'] = EFFORT if gate is None else (gate.get('effort') or UNCONFIRMED)
    if state.get('effort_note'):
        rec['note'] = state['effort_note'] + (f'; {rec["note"]}' if rec['note'] else '')
    if state.get('rehearsal_fake'):
        rec.update(cli=DRYRUN_CLI, cli_version=DRYRUN_CLI, effort=DRYRUN_EFFORT,
                   note=REHEARSAL_NOTE + (f'; {rec["note"]}' if rec['note'] else ''))
    if state.get('diagnostic'):
        rec['note'] = DIAGNOSTIC_NOTE + (f'; {rec["note"]}' if rec['note'] else '')
    scoring = scoring_clause(state)                # D12: before the cases clause
    if scoring:
        rec['note'] = (f'{rec["note"]}; ' if rec['note'] else '') + scoring
    cases = cases_clause(state)                    # last: the hidden-case source of the evaluation
    if cases:
        rec['note'] = (f'{rec["note"]}; ' if rec['note'] else '') + cases
    trial = form_clause(state)                     # D10/D11: the form (submit source, trial or legacy)
    if trial:
        rec['note'] = (f'{rec["note"]}; ' if rec['note'] else '') + trial
    changed = state.get('changed_result')          # --eval-only --accept-changed-result
    if changed:
        rec['note'] = (f'{rec["note"]}; ' if rec['note'] else '') + (
            f'replaced a final record ({CHANGED_RESULT_SWITCH}): {changed["reason"]}; previous record kept as '
            f'{changed["replaced_record"] or "(none)"}')
    for k in STR_FIELDS:
        rec[k] = '' if rec[k] is None else str(rec[k])
    if state['status'] == 'invalid_submission':
        rec['rule_score'] = state.get('rule_score')
    return rec


def save(state: dict, attempt: Path, records_root: Path) -> dict:
    """Write ``attempt.json`` and the cell record (atomic). Returns the record."""
    assert state['status'] in STATUSES, state['status']
    state['updated_utc'] = utc()
    write_json_atomic(attempt / 'attempt.json', state)
    rec = make_record(state)
    write_json_atomic(attempt.parent / 'attempts.json', attempt_summaries(attempt.parent))
    write_json_atomic(record_path(records_root, state['budget_seconds'], state['task'], state['model_slug']), rec)
    return rec


# --------------------------------------------------------------------------- flow
def _abs_run_args(args: list) -> list:
    out = []
    for a in args:
        if not a.startswith('-') and not os.path.isabs(a) and os.path.exists(a):
            a = os.path.abspath(a)
        out.append(a)
    return out


def evaluate_attempt(state: dict, attempt: Path, records_root: Path, snapshot: Path, log, k: int | None) -> dict:
    name = 'eval' if k is None else f'eval-{k}'
    ev = attempt / name
    if ev.exists():
        raise Refused(f'{ev} exists: an evaluation directory is never reused')
    state.setdefault('evals', [])
    state['eval_dir'] = rel_ws(ev)
    sub = state['final_submission_abs']
    parallel = state.get('cases_parallel') or 1
    check_cases_parallel(state['task'], parallel, snapshot)
    check_d12_cases(state['task'], state.get('d12_cases'), snapshot)
    check_d12_scoring(state['task'], state.get('d12_scoring'), snapshot)
    check_d10_cases(state['task'], state.get('d10_cases'), snapshot)
    switch = form_switch(state_form(state))
    check_source_trial(switch, snapshot)
    extra = (d12_eval_env(state) if family(state['task']) == 'D12'
             else child_extra_env(state.get('d10_cases'), switch))
    rc = run_child('evaluate', eval_command(state['task'], sub, ev, state['order_id']),
                   snapshot=snapshot, tmpdir=attempt / 'tmp', out_log=attempt / f'{name}.log', log=log,
                   extra_env=extra)
    c = classify_evaluation(ev, rc)
    e = load_json(ev / 'evaluation.json') or {}
    if family(state['task']) == 'D12':
        c = d12_scoring_result(state, e, c)
    state['evals'].append({'dir': name, 'rc': rc, 'status': c['status'], 'score': c['score'],
                           'wall_seconds': e.get('wall_seconds'), 'cases_parallel': e.get('cases_parallel'),
                           'case_source': e.get('case_source'),
                           'case_table_sha256': e.get('case_table_sha256'), 'utc': utc(),
                           'command': _COMMAND[0]})
    if family(state['task']) == 'D12':
        state['d12_case_source'] = e.get('case_source')
        state['d12_case_table_sha256'] = e.get('case_table_sha256')
        if isinstance(e.get('scoring'), dict) and c['status'] == 'scored':
            state['d12_scoring_applied'] = dict(e['scoring'], accuracy_only_score=e.get('accuracy_only_score'))
            state['evals'][-1]['scoring'] = state['d12_scoring_applied']
        else:                       # 'accuracy' (or not scored): the state as before, no key
            state.pop('d12_scoring_applied', None)
    if family(state['task']) == 'D10':
        state['d10_case_source'] = e.get('case_source')
        state['d10_release_sha256'] = e.get('release_sha256') or (e.get('release') or {}).get('release_sha256')
        state['d10_case_table_sha256'] = e.get('case_table_sha256')
        state['evals'][-1]['release_sha256'] = state['d10_release_sha256']
    if switch:
        st = e.get('source_trial') if isinstance(e.get('source_trial'), dict) else {}
        state['source_trial_sequences_sha256'] = e.get('sequences_sha256') or st.get('sequences_sha256')
        state['evals'][-1]['source_trial'] = st or None
    state.update(status=c['status'], score=c['score'], rule_score=c['rule_score'],
                 note=c['note'] if c['note'] else state.get('note'))
    log('evaluation classified', **{k2: c[k2] for k2 in ('status', 'score', 'note')})
    return save(state, attempt, records_root)


def run_cell(args, route: dict, full: str, snapshot: Path, records_root: Path) -> int:
    cell = cell_dir(args.budget, args.task, args.model_slug)
    n, attempt = new_attempt_dir(cell, args.attempt)
    log = Log(attempt / 'command.log')
    order_id = f'c4-o{secrets.token_hex(3)}'
    log('attempt start', task=args.task, slug=args.model_slug, budget=args.budget, attempt=n, commit=full,
        order_id=order_id, rehearsal=args.rehearsal, snapshot=str(snapshot))
    dev = attempt / 'dev'
    state = {'task': args.task, 'model': route['display'], 'model_slug': args.model_slug,
             'model_id': route['model_id'], 'cli': None, 'cli_version': None, 'effort': route['effort'],
             'budget_seconds': args.budget, 'status': 'in_progress', 'score': None, 'rule_score': None,
             'budget_used_fraction': None, 'ended_by': None, 'attempt': n, 'commit': full, 'node': machine_node(),
             'record_cli': route.get('record_cli'), 'rehearsal_fake': bool(route.get('fake')), 'k8s_node': None,
             'run_dir': rel_ws(dev), 'eval_dir': None, 'started_utc': utc(), 'note': None, 'order_id': order_id,
             'rehearsal': bool(args.rehearsal), 'agent': route['agent'], 'final_submission': None,
             'final_submission_abs': None, 'dev_only': bool(args.dev_only), 'phase': 'development',
             'diagnostic': bool(args.diagnostic), 'command': _COMMAND[0],
             'cases_parallel': cases_parallel(args), 'd12_cases': d12_cases(args), 'd10_cases': d10_cases(args)}
    form = source_form(args)
    if form is not None:
        state['source_form'] = form                # which of the three D10/D11 modes (eval-only reuses it)
    if form == FORM_TRIAL:
        state['source_trial'] = True
    if family(args.task) == 'D12':
        state['d12_scoring'] = d12_scoring(args)
    save(state, attempt, records_root)
    try:
        run_args = dev_command(args, route, dev, order_id)
        rc = run_child('run', run_args, snapshot=snapshot, tmpdir=attempt / 'tmp', out_log=attempt / 'dev.log',
                       log=log, extra_env=child_extra_env(state['d10_cases'], form_switch(form)))
        c = classify_development(dev, None if route['fake'] else args.model_slug, fake=bool(route['fake']))
        for k in ('cli_version', 'ended_by', 'budget_used_fraction'):
            state[k] = c.get(k)
        state['run_cli'], state['run_effort'] = c.get('cli'), c.get('effort')
        state['k8s_node'] = c.get('node')
        if c.get('oom'):                  # the record's OOM sentence (oom_sentence)
            state['oom'] = c['oom']
        # the development child exits 1 whenever run.json ok is false, as after an OOM-killed container
        quiet = rc == 0 or c['status'] == 'infra_error' or c.get('oom_killed')
        state['note'] = c['note'] if quiet else f'{c["note"]}; run rc={rc}'
        state['status'] = c['status']
        state['phase'] = None
        if c['status'] == 'invalid_submission':
            state['rule_score'] = c.get('rule_score')
        if c['final_submission']:
            state['final_submission_abs'] = c['final_submission']
            state['final_submission'] = rel_ws(c['final_submission'])
        log('development classified', status=c['status'], note=state['note'])
        if not route['fake'] and c['status'] in ('submitted_eval_pending', 'invalid_submission'):
            g = effort_gate(dev, route['model_id'])
            write_json_atomic(attempt / 'effort_check.json', g.pop('check'))
            state['gate'] = g
            log('effort gate', **g)
            state['effort_note'] = g.get('read_back_note')
            if not g['ok']:
                state.update(status='error', score=None, rule_score=None, gate_failed=True,
                             note=g['note'] + (f'; {state["note"]}' if state.get('note') else ''))
        rec = save(state, attempt, records_root)
        if state['status'] == 'submitted_eval_pending' and not args.dev_only:
            rec = evaluate_attempt(state, attempt, records_root, snapshot, log, None)
        elif state['status'] == 'submitted_eval_pending':
            log('--dev-only: evaluation left for --eval-only')
    except Exception as exc:  # noqa: BLE001 - recorded as infrastructure, re-runnable
        state.update(status='infra_error', phase=None, note=f'command failed: {type(exc).__name__}: {exc}'[:1000])
        rec = save(state, attempt, records_root)
    except KeyboardInterrupt:
        state.update(status='infra_error', phase=None,
                     note='command interrupted (children may have been interrupted too)')
        rec = save(state, attempt, records_root)
        finish(rec, attempt, log)
        return EXIT_INTERRUPTED
    return finish(rec, attempt, log, dev_only=args.dev_only)


def finish(rec: dict, attempt: Path, log, *, dev_only: bool = False) -> int:
    plan = write_cleanup_plan(attempt, rec['status'])
    done = rec['status'] in FINAL_STATUSES or (dev_only and rec['status'] == 'submitted_eval_pending')
    log('final record', status=rec['status'], score=rec['score'], rule_score=rec.get('rule_score'),
        note=rec['note'], candidates_bytes=plan['totals']['candidate_bytes'], step_done=done)
    print(json.dumps(rec, indent=2, sort_keys=True, default=str))
    return EXIT_DONE if done else EXIT_NOT_FINAL


EVAL_ONLY_OK = ('submitted_eval_pending', 'infra_error')
EVAL_ONLY_REHEARSAL = ('scored', 'invalid_submission', 'error')
# Plain --eval-only outside a rehearsal never changes a record with one of these statuses (exit 3)
# unless --accept-changed-result --reason TEXT is given; the replaced record is kept beside it.
CHANGED_RESULT_SWITCH = '--accept-changed-result'
EVAL_ONLY_FINAL = ('scored', 'invalid_submission')
REPLACED_SUFFIX = '.replaced-'


def guard_changed_result(args, records_root: Path, n: int) -> None:
    """Read only. Plain --eval-only outside a rehearsal: refuse (:class:`Existing`, exit 3) when the cell
    record is final (:data:`EVAL_ONLY_FINAL`), whichever attempt ``n`` would be evaluated, unless
    ``--accept-changed-result`` was given."""
    if args.rehearsal or getattr(args, 'accept_changed_result', False):
        return
    rpath = record_path(records_root, args.budget, args.task, args.model_slug)
    rec = load_json(rpath) if rpath.is_file() else None
    if not isinstance(rec, dict) or rec.get('status') not in EVAL_ONLY_FINAL:
        return
    which = (f'it would evaluate attempt {n} again' if rec.get('attempt') == n
             else f'it would evaluate attempt {n}, not the record\'s attempt')
    raise Existing(f'the cell record {rel_ws(rpath)} is final: status {rec.get("status")!r}, score '
                   f'{rec.get("score")!r}, attempt {rec.get("attempt")!r}; --eval-only does not change a final '
                   f'result ({which}). To replace it deliberately give {CHANGED_RESULT_SWITCH} --reason TEXT '
                   f'(the record is kept as {rpath.name}{REPLACED_SUFFIX}<UTC>)')


def keep_replaced_record(args, records_root: Path) -> Path | None:
    """--accept-changed-result: the bytes of the existing record copied next to it as
    ``<slug>.json.replaced-<UTC>`` (never over an existing copy); None when there is no record."""
    rpath = record_path(records_root, args.budget, args.task, args.model_slug)
    if not rpath.is_file():
        return None
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    data = rpath.read_bytes()
    i = 1
    while True:
        dst = rpath.parent / (f'{rpath.name}{REPLACED_SUFFIX}{stamp}' + ('' if i == 1 else f'-{i}'))
        try:
            fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            i += 1
            continue
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        return dst


def select_eval_attempt(args) -> tuple[int, dict, int | None]:
    """(attempt number, attempt state, k of the new eval-<k> or None for eval/); no writes."""
    cell = cell_dir(args.budget, args.task, args.model_slug)
    allowed = EVAL_ONLY_OK + (EVAL_ONLY_REHEARSAL if args.rehearsal else ())
    chosen = None
    for n in reversed(attempt_numbers(cell)):
        if args.attempt is not None and n != args.attempt:
            continue
        a = load_json(cell / f'attempt-{n}' / 'attempt.json') or {}
        sub = a.get('final_submission_abs')
        if a.get('gate_failed'):         # another effort or model was read: never evaluated
            if args.attempt is not None:
                raise Refused(f'attempt {n} failed the effort gate ({a.get("note")}): it is not evaluated')
            continue
        if a.get('status') in allowed and sub and Path(sub).is_dir():
            chosen = (n, a)
            break
        if args.attempt is not None:
            raise Refused(f'attempt {n} is {a.get("status")!r} without a usable kept submission '
                          f'(eval-only needs one of {allowed})')
    if chosen is None:
        msg = f'no attempt in {cell} with status in {allowed} and a kept final submission'
        if args.attempt is None and any((load_json(cell / f'attempt-{n}' / 'attempt.json') or {}).get('status')
                                        in ('scored', 'invalid_submission', 'in_progress')
                                        for n in attempt_numbers(cell)):
            raise Existing(msg + ': the cell is already scored or invalid_submission, or was left in_progress '
                                 '(then: --recover-stale)')
        raise Refused(msg)
    n, state = chosen
    attempt = cell / f'attempt-{n}'
    k = 2
    while (attempt / f'eval-{k}').exists():
        k += 1
    if not (attempt / 'eval').exists():
        k = None
    return n, state, k


def eval_only(args, snapshot_for, records_root: Path) -> int:
    refuse_stale_evals(cell_dir(args.budget, args.task, args.model_slug))
    info = None
    if getattr(args, 'eval_accepted_after_session_error', False):
        n, state, info = session_error_checks(args, records_root)
        k = None                                   # conditions 1a/1b: the attempt has no evaluation yet
    else:
        n, state, k = select_eval_attempt(args)
        guard_changed_result(args, records_root, n)      # nothing written before this
        if getattr(args, 'accept_changed_result', False):
            kept = keep_replaced_record(args, records_root)
            state['changed_result'] = {'utc': utc(), 'reason': ' '.join(args.reason.split()),
                                       'replaced_record': rel_ws(kept) if kept else None}
    attempt = cell_dir(args.budget, args.task, args.model_slug) / f'attempt-{n}'
    snapshot = snapshot_for(state['commit'])
    log = Log(attempt / 'command.log')
    state['cases_parallel'] = cases_parallel(args)
    state['d12_cases'] = d12_cases(args)
    if family(args.task) == 'D12':
        state['d12_scoring'] = d12_scoring(args)
    state['d10_cases'] = eval_d10_cases(args, state)
    eval_source_form(args, state)
    check_cases_parallel(args.task, state['cases_parallel'], snapshot)
    check_d12_cases(args.task, state['d12_cases'], snapshot)
    check_d12_scoring(args.task, state.get('d12_scoring'), snapshot)
    check_d10_cases(args.task, state['d10_cases'], snapshot)
    log('eval-only start', attempt=n, previous_status=state.get('status'), eval_dir=f'eval-{k}' if k else 'eval',
        cases_parallel=state['cases_parallel'], after_session_error=info is not None)
    try:
        if info is not None:
            rec = release_after_session_error(args, state, info, attempt, records_root, snapshot, log)
        else:
            rec = evaluate_attempt(state, attempt, records_root, snapshot, log, k)
    except Refused:
        raise
    except Exception as exc:  # noqa: BLE001
        state.update(status='infra_error', phase=None, note=f'command failed: {type(exc).__name__}: {exc}'[:1000])
        rec = save(state, attempt, records_root)
    return finish(rec, attempt, log)


# --------------------------------------------------------------------------- --eval-accepted-after-session-error
# All task families: a development session that ended in
# an error because the agent's own container stopped answering or was ended (for example killed for exceeding
# its memory limit by the agent's own processes) is the agent's doing; the last accepted submission is
# evaluated, no rerun. The same explicit switch as c1_official;
# the names, the predicate and the sentence are C1's.
SESSION_SWITCH = '--eval-accepted-after-session-error'
SESSION_ERROR_MARKER = 'EVAL_AFTER_SESSION_ERROR.json'
SESSION_ERROR_SAVED = 'record_before_eval_after_session_error.json'
SESSION_ERROR_SAVED_ATTEMPT = 'attempt_before_eval_after_session_error.json'
# Names the common code uses for "the agent Pod/container was terminated" (as c1_official; extend there too).
AGENT_POD_TERMINATED = ('agent_pod_terminated',)
# Prefixes of the development ``error`` text for the same event (``AgentPodTerminated: agent Pod
# gone``, also ``AgentPodTerminated: ... (after <earlier error>)``); c1_official's list.
AGENT_POD_TERMINATED_ERRORS = ('AgentPodTerminated: ',)
# The controller's poll of the agent container timed out (the container no longer answers).
POLL_TIMEOUT_ERROR = re.compile(r'^StepTimeout: container command \(poll\) did not finish within \d+(\.\d+)? s$')
SESSION_SENTENCE_HEAD = 'session ended early: agent container ended ('
SESSION_ERROR_TEXT_MAX = 300
# Record statuses with which the switch is "not run because the cell already has a record" (exit 3,
# the C4 exit-code rule; c1_official's EXISTING_BLOCKS).
SESSION_SWITCH_BLOCKS = ('scored', 'invalid_submission', 'in_progress', 'submitted_eval_pending')


def agent_container_ended(result: dict | None) -> str | None:
    """The development error text when ``result`` (a development ``result.json``) says the session ended
    because the agent container stopped answering or was ended, else None (c1_official's predicate,
    unchanged). Two accepted shapes: (1) ``exit_reason == 'error'`` and ``error`` matches
    :data:`POLL_TIMEOUT_ERROR`; (2) any of ``exit_reason``, ``ended_by``, ``early_exit_reason``,
    ``failure`` is a name of :data:`AGENT_POD_TERMINATED`, or ``error`` starts with one of them or with a
    prefix of :data:`AGENT_POD_TERMINATED_ERRORS` (the terminated-agent-Pod shape: ``exit_reason`` ``agent_pod_terminated``,
    ``error`` ``AgentPodTerminated: ...``)."""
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


def _kept_copy(dev: Path, result: dict) -> Path | None:
    """The kept copy of ``result.json``'s ``final`` submission: ``submission.path`` (what
    :func:`classify_development` uses after a normal session), else ``submissions/<0*n>-*``; only a real
    directory directly under ``dev/submissions`` (c1_official's ``_final_copy``)."""
    final = result.get('final')
    if not isinstance(final, dict) or final.get('n') is None:
        return None
    sub = result.get('submission') or {}
    sd = dev / 'submissions'
    cand = [dev / sub['path']] if isinstance(sub.get('path'), str) and sub.get('path') else []
    if sd.is_dir():
        cand += sorted(p for p in sd.iterdir() if p.is_dir() and re.fullmatch(rf'0*{int(final["n"])}-.*', p.name))
    for c in cand:
        if c.is_symlink():
            continue
        c = c.resolve()
        if c.is_dir() and c.parent == sd.resolve():
            return c
    return None


def session_error_checks(args, records_root: Path, *, plan: bool = False) -> tuple[int, dict, dict]:
    """The release conditions of ``--eval-accepted-after-session-error`` (read only; called with the cell
    lock held, or from ``--plan-only``). Returns ``(attempt number, attempt state, info)`` or raises
    :class:`Refused` (exit 2) / :class:`Existing` (exit 3: the record is scored, invalid_submission,
    in_progress or submitted_eval_pending) naming the failed condition. ``info['final_n']`` is None when
    the session accepted no submission (then nothing is evaluated)."""
    cell = cell_dir(args.budget, args.task, args.model_slug)
    rpath = record_path(records_root, args.budget, args.task, args.model_slug)
    nums = attempt_numbers(cell)
    last = nums[-1] if nums else None
    checks: dict = {}
    # 1a the record and the attempt: a development step that ended in infra_error, nothing evaluated
    rec = load_json(rpath) if rpath.is_file() else None
    if not isinstance(rec, dict):
        raise Refused(f'condition 1a: no readable record at {rel_ws(rpath)}')
    status = rec.get('status')
    checks['1a'] = {'record': rel_ws(rpath), 'status': status, 'attempt': rec.get('attempt'), 'last_attempt': last,
                    'eval_dir': rec.get('eval_dir') or ''}
    if status in SESSION_SWITCH_BLOCKS:
        raise Existing(f'condition 1a: the cell record has status {status!r} (attempt {rec.get("attempt")}); '
                       f'{SESSION_SWITCH} applies only to infra_error of a development step')
    if status != 'infra_error' or last is None or rec.get('attempt') != last:
        raise Refused(f'condition 1a: record {rel_ws(rpath)} has status {status!r} and attempt '
                      f'{rec.get("attempt")!r}; needed infra_error of the last attempt ({last})')
    if args.attempt is not None and args.attempt != last:
        raise Refused(f'condition 1a: --attempt {args.attempt} is not the record\'s attempt ({last})')
    if rec.get('eval_dir'):
        raise Refused(f'condition 1a: record {rel_ws(rpath)} has eval_dir {rec.get("eval_dir")!r}: that is a '
                      'failed evaluation, use plain --eval-only')
    attempt = cell / f'attempt-{last}'
    state = load_json(attempt / 'attempt.json')
    if not isinstance(state, dict):
        raise Refused(f'condition 1a: {rel_ws(attempt)}/attempt.json missing or unreadable')
    checks['1a'].update(attempt_status=state.get('status'), gate_failed=bool(state.get('gate_failed')),
                        evals=[e.get('dir') for e in state.get('evals') or []],
                        final_submission=state.get('final_submission'))
    if state.get('status') != 'infra_error' or state.get('attempt') != last:
        raise Refused(f'condition 1a: attempt.json has status {state.get("status")!r} and attempt '
                      f'{state.get("attempt")!r}; needed infra_error of attempt {last}')
    if state.get('gate_failed'):
        raise Refused(f'condition 1a: attempt {last} failed the effort gate: it is not evaluated')
    if state.get('evals') or state.get('eval_dir'):
        raise Refused(f'condition 1a: attempt {last} already has an evaluation ({state.get("eval_dir")!r}): '
                      'use plain --eval-only')
    if state.get('final_submission_abs'):
        raise Refused(f'condition 1a: attempt.json already names a kept final submission '
                      f'({state.get("final_submission")!r}): its error was not one of the development step; '
                      'use plain --eval-only')
    if not ORDER_ID_RE.fullmatch(str(state.get('order_id') or '')) or not state.get('commit'):
        raise Refused(f'condition 1a: attempt.json has no usable order id or commit')
    # 1b no evaluation directory
    names = sorted(p.name for p in attempt.iterdir() if re.fullmatch(r'eval(-\d+)?', p.name)) \
        if attempt.is_dir() else []
    checks['1b'] = {'eval_dirs': names}
    if names:
        raise Refused(f'condition 1b: {rel_ws(attempt)} already has evaluation directories {names}')
    # 1c development evidence present, cleanup confirmed, the run is this cell's
    dev = attempt / 'dev'
    run, result, cleanup = load_json(dev / 'run.json'), load_json(dev / 'result.json'), load_json(dev / 'cleanup.json')
    info_ = (run or {}).get('agent_info') or {} if isinstance(run, dict) else {}
    checks['1c'] = {'run_json': isinstance(run, dict), 'result_json': isinstance(result, dict),
                    'cleanup_all_gone': (run or {}).get('cleanup_all_gone') if isinstance(run, dict) else None,
                    'cleanup_json_all_gone': (cleanup or {}).get('all_gone') if isinstance(cleanup, dict) else None,
                    'model_slug': info_.get('model_slug')}
    if not isinstance(run, dict) or not isinstance(result, dict):
        raise Refused(f'condition 1c: dev/run.json or dev/result.json missing or unreadable in {rel_ws(attempt)}')
    if run.get('cleanup_all_gone') is not True or not isinstance(cleanup, dict) or cleanup.get('all_gone') is not True:
        raise Refused(f'condition 1c: cleanup not confirmed (dev/run.json cleanup_all_gone '
                      f'{run.get("cleanup_all_gone")!r}, dev/cleanup.json all_gone '
                      f'{(cleanup or {}).get("all_gone") if isinstance(cleanup, dict) else None!r})')
    if not state.get('rehearsal_fake') and info_.get('model_slug') != state.get('model_slug'):
        raise Refused(f'condition 1c: dev/run.json model_slug {info_.get("model_slug")!r}, expected '
                      f'{state.get("model_slug")!r}')
    # 1d no live process of the attempt: the cell lock (every process of the cell holds it)
    checks['1d'] = {'cell_lock': 'free (plan only)' if plan else 'held by this command'}
    # 1e key scan
    scan = run.get('key_scan_run_dir')
    hits = scan.get('hits') if isinstance(scan, dict) else None
    checks['1e'] = {'key_scan_run_dir_hits': hits}
    if not (isinstance(hits, int) and not isinstance(hits, bool) and hits == 0):
        raise Refused(f'condition 1e: dev/run.json key_scan_run_dir.hits is {hits!r}, not 0')
    # 2 the last accepted submission and its kept copy (or none accepted at all)
    subs = [s for s in result.get('submissions') or [] if isinstance(s, dict)]
    accepted = [s for s in subs if s.get('accepted') is True]
    final = result.get('final')
    sub = result.get('submission') or {}
    out = {'final_n': None, 'final_sha256': None, 'final_copy': None, 'final_source': None}
    if not accepted and sub.get('valid') is not True:
        checks['2'] = {'submissions': len(subs), 'accepted': 0, 'final': final, 'submission_valid': sub.get('valid'),
                       'submission_check_unavailable': result.get('submission_check_unavailable')}
        if result.get('submission_check_unavailable') is True:
            raise Refused('condition 2: no accepted submission because the submission check could not be run '
                          '(an infrastructure error)')
    else:
        # 2a final
        n = final.get('n') if isinstance(final, dict) else None
        checks['2a'] = {'final': final}
        if not (isinstance(n, int) and not isinstance(n, bool)) or final.get('source') != 'explicit':
            raise Refused(f'condition 2a: result.json final is {final!r}; needed an integer n and source explicit')
        # 2b accepted entry, and the last accepted one
        entry = next((s for s in subs if s.get('n') == n), None)
        sha = (entry or {}).get('sha256')
        last_n = max((s.get('n') for s in accepted if isinstance(s.get('n'), int)), default=None)
        checks['2b'] = {'n': n, 'accepted': (entry or {}).get('accepted'), 'sha256': sha, 'last_accepted_n': last_n,
                        'submission_valid': sub.get('valid')}
        if entry is None or entry.get('accepted') is not True or not (isinstance(sha, str) and sha):
            raise Refused(f'condition 2b: submission #{n} in result.json is {entry!r}; needed accepted true and a '
                          'sha256')
        if n != last_n or sub.get('valid') is not True:
            raise Refused(f'condition 2b: final #{n} is not the last accepted submission (#{last_n}, '
                          f'submission.valid {sub.get("valid")!r})')
        # 2c/2d kept copy and its digest
        if (attempt / 'PRUNED.json').exists():
            checks['2d'] = {'pruned': True}
            raise Refused(f'condition 2d: {rel_ws(attempt / "PRUNED.json")} exists (local submission copies were '
                          'removed by the backup): restore the copy from the backup first')
        copy = _kept_copy(dev, result)
        checks['2c'] = {'final_copy': rel_ws(copy)}
        if copy is None:
            raise Refused(f'condition 2c: no kept copy of submission #{n} under {rel_ws(dev / "submissions")}')
        from caesrbench.agentpod.session import tree_manifest
        digest = tree_manifest(copy)[0]
        listed_file = copy.parent / f'{copy.name}.files.json'
        listed = load_json(listed_file) if listed_file.is_file() else None
        listed_sha = listed.get('sha256') if isinstance(listed, dict) else None
        checks['2d'] = {'recomputed_sha256': digest, 'registered_sha256': sha,
                        'files_json': listed_file.name if listed_file.is_file() else None,
                        'files_json_sha256': listed_sha}
        if digest != sha or (listed_file.is_file() and listed_sha != digest):
            raise Refused(f'condition 2d: digest of {rel_ws(copy)} is {digest}; result.json has {sha}'
                          + (f', {listed_file.name} has {listed_sha!r}' if listed_file.is_file() else ''))
        out.update(final_n=n, final_sha256=sha, final_copy=copy, final_source=final.get('source'))
    # 3 kind of development error
    err = agent_container_ended(result)
    comp = [name for name, c in sorted((run.get('companions') or {}).items()) if isinstance(c, dict) and (
        ('target_valid' in c and c.get('target_valid') is not True) or c.get('evidence_error'))]
    checks['3'] = {'exit_reason': result.get('exit_reason'), 'ended_by': result.get('ended_by'),
                   'result_error': result.get('error'), 'run_error': run.get('error'),
                   'run_failure': run.get('failure'), 'companion_problems': comp, 'accepted_as': err}
    if run.get('error') or run.get('failure') or err is None or comp:
        raise Refused(f'condition 3: development error is not "agent container ended" (exit_reason '
                      f'{result.get("exit_reason")!r}, error {result.get("error")!r}, run.json error '
                      f'{run.get("error")!r}, failure {run.get("failure")!r}, companion problems {comp})')
    # 4 reason
    reason = getattr(args, 'reason', None)
    checks['4'] = {'reason_given': bool(str(reason or '').strip())}
    if not str(reason or '').strip():
        raise Refused('condition 4: --reason is empty')
    frac = result.get('budget_used_fraction')
    if frac is None:
        frac = (run.get('session') or {}).get('budget_used_fraction')
    ended = result.get('ended_by')
    if ended is None:
        ended = (run.get('session') or {}).get('ended_by')
    out.update(development_error=err, budget_used_fraction=frac, ended_by=ended, checks=checks,
               record_path=rpath)
    return last, state, out


def session_error_sentence(info: dict, reason: str, what: str | None = None) -> str:
    """The note sentence (c1_official's wording): ``session ended early: agent container ended (<error>);
    budget used N%; evaluated submission #n, the last accepted; <reason>``."""
    frac = info.get('budget_used_fraction')
    pct = (f'{frac * 100:.1f}%' if isinstance(frac, (int, float)) and not isinstance(frac, bool) else 'unknown')
    err = ' '.join(str(info.get('development_error') or '').split())
    if len(err) > SESSION_ERROR_TEXT_MAX:
        err = err[:SESSION_ERROR_TEXT_MAX - 4] + ' ...'
    if what is None:
        what = (f'evaluated submission #{info["final_n"]}, the last accepted' if info.get('final_n') is not None
                else 'no accepted submission, nothing evaluated')
    return f'{SESSION_SENTENCE_HEAD}{err}); budget used {pct}; {what}; {" ".join(str(reason).split())}'


def _copy_bytes_once(src: Path, dst: Path) -> None:
    """``dst`` = the bytes of ``src`` (atomic), only when ``dst`` does not exist yet."""
    if dst.exists():
        return
    data = src.read_bytes()
    fd, tmp = tempfile.mkstemp(prefix=f'.{dst.name}.', suffix='.tmp', dir=dst.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dst)
    except BaseException:
        if os.path.exists(tmp):         # our own temp file, exact path
            os.unlink(tmp)
        raise


def _save_before_session_error_eval(attempt: Path, info: dict, reason: str) -> None:
    """The record and attempt.json as they were (byte copies, only the first time) and the marker file."""
    rpath = info['record_path']
    rec_now, att_now = rpath.read_bytes(), (attempt / 'attempt.json').read_bytes()
    saved, saved_att, marker = attempt / SESSION_ERROR_SAVED, attempt / SESSION_ERROR_SAVED_ATTEMPT, \
        attempt / SESSION_ERROR_MARKER
    _copy_bytes_once(rpath, saved)
    _copy_bytes_once(attempt / 'attempt.json', saved_att)
    previous = load_json(marker) if marker.is_file() else None
    out = {'utc': utc(), 'reason': reason, 'previous_record_file': saved.name,
           'previous_record_sha256': hashlib.sha256(saved.read_bytes()).hexdigest(),
           'previous_attempt_file': saved_att.name,
           'previous_attempt_sha256': hashlib.sha256(saved_att.read_bytes()).hexdigest(),
           'final_n': info['final_n'], 'final_sha256': info['final_sha256'], 'final_copy': rel_ws(info['final_copy']),
           'development_error': info['development_error'], 'budget_used_fraction': info['budget_used_fraction'],
           'ended_by': info['ended_by'], 'checks': info['checks'], 'command': _COMMAND[0]}
    if previous is not None:            # an earlier call stopped before the record changed: keep its marker
        out['replaced_record_sha256'] = hashlib.sha256(rec_now).hexdigest()
        out['replaced_attempt_sha256'] = hashlib.sha256(att_now).hexdigest()
        out['earlier'] = previous
    write_json_atomic(marker, out)


def release_after_session_error(args, state: dict, info: dict, attempt: Path, records_root: Path, snapshot: Path,
                                log) -> dict:
    """After :func:`session_error_checks`: originals saved, the effort gate (real models) as after a
    normal development, then the evaluation of the last accepted submission through
    :func:`evaluate_attempt` into ``eval/``; with no accepted submission ``invalid_submission`` and no
    evaluation. The record's note carries :func:`session_error_sentence`."""
    reason = ' '.join(args.reason.split())
    _save_before_session_error_eval(attempt, info, reason)
    log('eval-accepted-after-session-error released', final_n=info['final_n'], reason=reason,
        development_error=info['development_error'], budget_used_fraction=info['budget_used_fraction'])
    state['session_error'] = {'utc': utc(), 'reason': reason, 'final_n': info['final_n'],
                              'development_error': info['development_error'], 'marker': SESSION_ERROR_MARKER,
                              'saved_record': SESSION_ERROR_SAVED, 'saved_attempt': SESSION_ERROR_SAVED_ATTEMPT}
    state.update(ended_by=info['ended_by'], budget_used_fraction=info['budget_used_fraction'], phase=None)
    if not state.get('rehearsal_fake'):
        g = effort_gate(attempt / 'dev', state['model_id'])
        write_json_atomic(attempt / 'effort_check.json', g.pop('check'))
        state['gate'] = g
        log('effort gate', **g)
        state['effort_note'] = g.get('read_back_note')
        if not g['ok']:
            what = (f'submission #{info["final_n"]}, the last accepted, not evaluated' if info['final_n'] is not None
                    else 'no accepted submission, nothing evaluated')
            state.update(status='error', score=None, rule_score=None, gate_failed=True, note=g['note'],
                         session_error_sentence=session_error_sentence(info, reason, what))
            return save(state, attempt, records_root)
    state['session_error_sentence'] = session_error_sentence(info, reason)
    if info['final_n'] is None:
        state.update(status='invalid_submission', score=None, rule_score=0.0, note='no accepted submission')
        return save(state, attempt, records_root)
    copy = info['final_copy']
    state.update(final_submission_abs=str(copy), final_submission=rel_ws(copy), status='submitted_eval_pending',
                 score=None, rule_score=None,
                 note=f'final submission {copy.relative_to(attempt / "dev").as_posix()} ({info["final_source"]})')
    save(state, attempt, records_root)
    return evaluate_attempt(state, attempt, records_root, snapshot, log, None)


def session_switch_supported(snap_dir: Path) -> bool:
    """Whether the snapshot's own c4_official.py knows the switch (else the work tree runs the command)."""
    f = Path(snap_dir) / 'src' / 'caesrbench' / 'agentpod' / 'tasks' / 'c4_official.py'
    return f.is_file() and not f.is_symlink() and SESSION_SWITCH.encode() in f.read_bytes()


def changed_result_supported(snap_dir: Path) -> bool:
    """Whether the snapshot's own c4_official.py knows --accept-changed-result (else the work tree runs it)."""
    f = Path(snap_dir) / 'src' / 'caesrbench' / 'agentpod' / 'tasks' / 'c4_official.py'
    return f.is_file() and not f.is_symlink() and CHANGED_RESULT_SWITCH.encode() in f.read_bytes()


_LOCK_FDS: list = []          # the held cell lock; run_child hands it to the children


@contextlib.contextmanager
def cell_lock(cell: Path, adopt: dict | None = None):
    """Exclusive non-blocking lock on ``<cell>/cell.lock`` for the whole invocation. The children
    inherit the descriptor, so the lock stays held while any of them is alive. ``adopt``: the
    hand-over marker of the second stage, whose descriptor already holds the lock. Yields the
    descriptor."""
    if adopt is None:
        cell.mkdir(parents=True, exist_ok=True)
        f = open(cell / 'cell.lock', 'a')
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            raise Existing(f'cell {rel_ws(cell)} is busy: another command holds {rel_ws(cell / "cell.lock")}') from None
        fd = f.fileno()
    else:
        f, fd = None, adopt_lock(adopt, cell / 'cell.lock')
    _LOCK_FDS.append(fd)
    try:
        yield fd
    finally:
        _LOCK_FDS.remove(fd)
        fcntl.flock(fd, fcntl.LOCK_UN)
        if f is not None:
            f.close()
        else:
            os.close(fd)


def owner_alive(cell: Path) -> bool:
    """Whether some process holds the cell lock; creates nothing."""
    path = cell / 'cell.lock'
    if not path.is_file():
        return False
    with open(path) as f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    return False


def guard_existing(args, records_root: Path) -> None:
    """Called with the cell lock held. A record left ``in_progress`` (its owner is gone, or the
    lock could not have been taken) is never run over: ``--recover-stale`` first. A new attempt
    over a finished or waiting result needs ``--rerun``; infra_error and error cells re-run freely."""
    rec = load_json(record_path(records_root, args.budget, args.task, args.model_slug))
    st = rec.get('status') if isinstance(rec, dict) else None
    if st != 'in_progress':
        refuse_stale_evals(cell_dir(args.budget, args.task, args.model_slug))
    if not isinstance(rec, dict):
        return
    if st == 'in_progress':
        raise Existing(f'the cell record is in_progress (attempt {rec.get("attempt")}) but no command holds the '
                       'cell: its owner is gone; run --recover-stale first (it removes what that attempt left '
                       'on the cluster and records infra_error)')
    if args.rerun:
        return
    if st in ('scored', 'invalid_submission'):
        raise Existing(f'the cell already has status {st} (score {rec.get("score")}, attempt {rec.get("attempt")}); '
                       'give --rerun to start a new attempt')
    if st == 'submitted_eval_pending':
        raise Existing(f'the cell record is {st} (attempt {rec.get("attempt")}): evaluate it with --eval-only, '
                       'or start a new attempt with --rerun')


# --------------------------------------------------------------------------- stale in_progress
def recorded_uids(attempt: Path, order_id: str) -> dict:
    """Pods and volume claims the attempt recorded: ``{'named': {(kind, name): uid}, 'bare':
    {uid}, 'files': [...], 'ignored': [...]}`` from the ``uids.json`` files at the fixed places
    the harness writes them (links are not followed). Names must carry the attempt's order id."""
    named, bare, files, ignored = {}, set(), [], []
    prefix = f'wb-ap-{order_id}-'

    def walk(o, kind=None):
        if isinstance(o, dict):
            for key, v in o.items():
                sub = 'pod' if str(key).endswith('pods') else 'pvc' if str(key).endswith('pvcs') else None
                if kind and isinstance(v, str):
                    if str(key).startswith(prefix) and UID_RE.fullmatch(v):
                        named[(kind, str(key))] = v
                    else:
                        ignored.append(f'{kind}/{key}')
                elif isinstance(v, str):
                    if UID_RE.fullmatch(v):
                        bare.add(v)
                else:
                    walk(v, sub)
        elif isinstance(o, list):
            for v in o:
                if isinstance(v, str) and UID_RE.fullmatch(v):
                    bare.add(v)
                else:
                    walk(v, kind)

    for pat in UID_FILES:
        for f in sorted(attempt.glob(pat)):
            if f.is_symlink() or not f.is_file():
                continue
            files.append(f.relative_to(attempt).as_posix())
            walk(load_json(f))
    return {'named': named, 'bare': bare, 'files': files, 'ignored': ignored}


def cluster_cleanup(attempt: Path, order_id: str, k=None) -> dict:
    """Delete what the attempt left on the cluster and confirm it is gone. Every live Pod and
    volume claim carrying the attempt's order label is deleted by name with its UID as the
    precondition (Pods first; claims that outlive their Pod after that); every recorded
    ``(name, uid)`` is confirmed gone; then the shared sweep (``caesrbench.agentpod.sweep``)
    runs over every ``intents.jsonl`` of the attempt, for objects whose
    create request was in flight when the command died; the label listing must end empty. Returns
    the evidence; ``all_gone`` only when every step was confirmed and every sweep is clean."""
    from caesrbench.agentpod.backend import get_backend
    k = k or get_backend()
    out = {'order_id': order_id, 'started_utc': utc(), 'errors': [], 'deleted': {}, 'confirmed_gone': {},
           'left_by_label': None, 'all_gone': False}
    rec = recorded_uids(attempt, order_id)
    out['recorded'] = {'files': rec['files'], 'named': {f'{kd}/{n}': u for (kd, n), u in sorted(rec['named'].items())},
                       'bare': sorted(rec['bare']), 'ignored': rec['ignored']}
    known = set(rec['named'].values()) | rec['bare']

    def listing():
        r = k.run(['get', 'pods,pvc', '-l', f'{ORDER_LABEL}={order_id}', '-o', 'json'])
        if r.returncode != 0:
            raise RuntimeError('label listing failed: ' + r.stderr.decode(errors='replace')[:300])
        items = []
        for it in json.loads(r.stdout).get('items') or []:
            m = it.get('metadata') or {}
            if not str(m.get('name') or '').startswith(f'wb-ap-{order_id}-'):   # never by the label alone
                out['errors'].append(f'labelled object with another name left alone: {m.get("name")}'[:200])
                continue
            items.append({'kind': 'pod' if it.get('kind') == 'Pod' else 'pvc', 'name': m.get('name'),
                          'uid': m.get('uid'), 'namespace': m.get('namespace'),
                          'phase': (it.get('status') or {}).get('phase'), 'recorded_uid': m.get('uid') in known})
        return items

    def remove(items, timeout):
        for it in items:
            key = f'{it["kind"]}/{it["name"]}'
            try:
                if not getattr(k, 'namespace', None) and it.get('namespace'):
                    k.namespace = it['namespace']
                out['deleted'][key] = {'uid': it['uid'], 'recorded_uid': it['recorded_uid'],
                                       'deleted': bool(k.delete(it['name'], it['uid'], it['kind']))}
            except Exception as exc:  # noqa: BLE001
                out['errors'].append(f'delete {key}: {type(exc).__name__}: {exc}'[:400])
        for it in items:
            key = f'{it["kind"]}/{it["name"]}'
            try:
                out['confirmed_gone'][key] = bool(k.confirm_gone(it['name'], it['uid'], it['kind'], timeout))
            except Exception as exc:  # noqa: BLE001
                out['confirmed_gone'][key] = False
                out['errors'].append(f'confirm {key}: {type(exc).__name__}: {exc}'[:400])

    try:
        live = listing()
        out['live_at_start'] = live
        remove([it for it in live if it['kind'] == 'pod'], 300)
        remove([it for it in listing() if it['kind'] == 'pvc'], 180)       # claims that outlived their Pod
        for (kind, name), uid in sorted(rec['named'].items()):             # recorded, not (or no longer) listed
            key = f'{kind}/{name}'
            if key not in out['confirmed_gone']:
                gone = bool(k.confirm_gone(name, uid, kind, 20))
                if not gone:
                    remove([{'kind': kind, 'name': name, 'uid': uid, 'namespace': None, 'recorded_uid': True}], 300)
                else:
                    out['confirmed_gone'][key] = True
        out['sweeps'] = {}
        intent_files = [f for pat in INTENT_FILES for f in sorted(attempt.glob(pat))
                        if f.is_file() and not f.is_symlink()]
        if intent_files:
            import asyncio
            from caesrbench.agentpod import sweep as sweep_mod
            for f in intent_files:
                res = asyncio.run(sweep_mod.sweep_file(k, f, label_key=RUN_LABEL))
                out['sweeps'][f.relative_to(attempt).as_posix()] = res
        left = listing()
        out['left_by_label'] = [f'{it["kind"]}/{it["name"]}' for it in left]
        out['all_gone'] = (not left and not out['errors'] and all(out['confirmed_gone'].values())
                           and all(r.get('clean') is True for r in out['sweeps'].values()))
    except Exception as exc:  # noqa: BLE001
        out['errors'].append(f'{type(exc).__name__}: {exc}'[:400])
    out['ended_utc'] = utc()
    return out


def stale_evals(cell: Path) -> list:
    """``[(attempt directory, evaluation directory name)]`` of evaluations that never wrote their
    result and were not cleaned yet. Only meaningful while nobody holds the cell lock."""
    out = []
    for n in attempt_numbers(cell):
        attempt = cell / f'attempt-{n}'
        for ev in sorted(attempt.glob('eval*')):
            if (ev.is_dir() and not ev.is_symlink() and re.fullmatch(r'eval(-\d+)?', ev.name)
                    and not (ev / 'evaluation.json').is_file() and not (ev / STALE_MARK).is_file()):
                out.append((attempt, ev.name))
    return out


def refuse_stale_evals(cell: Path) -> None:
    """With the cell lock held: an unfinished evaluation directory is what a dead command left."""
    stale = stale_evals(cell)
    if stale:
        names = ', '.join(f'{a.name}/{e}' for a, e in stale)
        raise Refused(f'unfinished evaluation left by a command that died ({names}): run --recover-stale first '
                      '(it removes the Pods that evaluation left on the cluster)')


def _cleanup_logged(attempt: Path, order_id: str, log) -> tuple[dict, str]:
    out = cluster_cleanup(attempt, order_id)
    n = 1
    while (attempt / f'recover_stale-{n}.json').exists():
        n += 1
    write_json_atomic(attempt / f'recover_stale-{n}.json', out)
    log('recover-stale cluster cleanup', all_gone=out['all_gone'], live_at_start=len(out.get('live_at_start') or []),
        deleted=len(out['deleted']), left_by_label=out['left_by_label'], errors=out['errors'][:3])
    return out, f'recover_stale-{n}.json'


def _order_id(state, attempt: Path) -> str:
    order_id = str((state or {}).get('order_id') or '')
    if not ORDER_ID_RE.fullmatch(order_id):
        raise Refused(f'{rel_ws(attempt)} has no usable order id ({order_id!r})')
    return order_id


def recover_stale(args, records_root: Path) -> int:
    """``--recover-stale``, with the cell lock held (so the owner is gone). A record that is
    ``in_progress``: clean the cluster, then record ``infra_error``. Unfinished evaluations: clean
    the cluster, mark each directory, add the note; the status stays. Refuses when nothing is stale."""
    cell = cell_dir(args.budget, args.task, args.model_slug)
    rpath = record_path(records_root, args.budget, args.task, args.model_slug)
    rec = load_json(rpath)
    st = rec.get('status') if isinstance(rec, dict) else None
    stale = stale_evals(cell)
    if st != 'in_progress' and not stale:
        raise Refused(f'--recover-stale: nothing stale in this cell (record status {st!r}, no unfinished '
                      'evaluation directory)')
    code = EXIT_DONE
    if st == 'in_progress':
        attempt = cell / f'attempt-{rec.get("attempt")}'
        state = load_json(attempt / 'attempt.json')
        if not isinstance(state, dict) or state.get('status') != 'in_progress':
            raise Refused(f'{rel_ws(attempt)}/attempt.json is not an in_progress attempt: nothing to recover from')
        order_id = _order_id(state, attempt)
        log = Log(attempt / 'command.log')
        log('recover-stale start', attempt=rec.get('attempt'), order_id=order_id, phase=state.get('phase'))
        out, name = _cleanup_logged(attempt, order_id, log)
        if not out['all_gone']:
            print(f'NOT RECOVERED: the cleanup of attempt {rec.get("attempt")} is not confirmed; the record stays '
                  f'in_progress; see {rel_ws(attempt)}/{name}', file=sys.stderr)
            return EXIT_NOT_FINAL
        state.pop('phase', None)
        state.update(status='infra_error', score=None, rule_score=None, recovered_utc=utc(), note=STALE_NOTE)
        code = finish(save(state, attempt, records_root), attempt, log)
    for attempt in sorted({a for a, _ in stale}, key=lambda a: int(a.name.split('-')[1])):
        names = [e for a, e in stale if a == attempt]
        state = load_json(attempt / 'attempt.json')
        order_id = _order_id(state, attempt)
        log = Log(attempt / 'command.log')
        log('recover-stale start (evaluation)', attempt=attempt.name, order_id=order_id, evaluations=names)
        out, name = _cleanup_logged(attempt, order_id, log)
        if not out['all_gone']:
            print(f'NOT RECOVERED: the cleanup after {attempt.name}/{names} is not confirmed; see '
                  f'{rel_ws(attempt)}/{name}', file=sys.stderr)
            return EXIT_NOT_FINAL
        for e in names:
            write_json_atomic(attempt / e / STALE_MARK, {'cleaned_utc': utc(), 'evidence': name,
                                                         'order_id': order_id})
        note = STALE_EVAL_NOTE + ', '.join(names)
        state['note'] = note + (f'; {state["note"]}' if state.get('note') else '')
        state.setdefault('stale_evals', []).extend(names)
        if isinstance(rec, dict) and rec.get('attempt') == state.get('attempt'):
            new = save(state, attempt, records_root)       # the cell record is this attempt: note added
        else:                                              # an older attempt: its own file only
            state['updated_utc'] = utc()
            write_json_atomic(attempt / 'attempt.json', state)
            new = None
        log('recover-stale evaluation cleaned', evaluations=names, status=state.get('status'))
        if new is not None:
            print(json.dumps(new, indent=2, sort_keys=True, default=str))
    return code


def dev_command(args, route: dict, dev: Path, order_id: str) -> list:
    run_args = ['--task', args.task]
    run_args += ['--agent', 'fake'] if route['fake'] else ['--model-slug', args.model_slug, '--effort', EFFORT]
    run_args += ['--seconds', str(args.budget), '--run-dir', str(dev), '--order-id', order_id,
                 *_abs_run_args(args.run_arg)]
    return run_args


def eval_command(task: str, submission, ev: Path, order_id: str) -> list:
    return ['--task', task, '--submission', str(submission), '--run-dir', str(ev), '--order-id', order_id]


def print_plan(args, route: dict, records_root: Path) -> int:
    """--plan-only: what the command would do; creates nothing. The ``WB_PLAN=`` line is printed
    whenever the arguments are valid; exit 3 when the cell's existing record keeps it from running,
    2 when something else does."""
    cell = cell_dir(args.budget, args.task, args.model_slug)
    rpath = record_path(records_root, args.budget, args.task, args.model_slug)
    rec = load_json(rpath)
    parallel = cases_parallel(args)
    res = resources(args, parallel)
    res['existing_status'] = rec.get('status') if isinstance(rec, dict) else None
    alive = owner_alive(cell)
    res['owner_alive'] = alive if res['existing_status'] == 'in_progress' else None
    # an unfinished evaluation directory while nobody holds the cell: a command died in it
    res['stale_eval'] = (bool(stale_evals(cell)) and not alive) if attempt_numbers(cell) else None
    plan = {'record_path': str(rpath), 'record_now': rec, 'cell_dir': str(cell),
            'cell_lock': str(cell / 'cell.lock'), 'resources': res, 'would_refuse': None, 'environment': {
                'CAESRBENCH_C4_ASSETS': str(ASSETS), 'PYTHONDONTWRITEBYTECODE': '1'}}
    if family(args.task) == 'D12' and not args.dev_only:
        plan['evaluation_environment'] = d12_eval_env({'cases_parallel': parallel,
                                                       'd12_cases': d12_cases(args),
                                                       'd12_scoring': d12_scoring(args)})
    if family(args.task) == 'D10':
        # every child (check, development, evaluation) gets the form
        plan['d10_cases'] = d10_cases(args)
        plan['environment'].update(d10_env(plan['d10_cases']))
        if not args.dev_only:
            plan['evaluation_environment'] = d10_env(plan['d10_cases'])
    form = source_form(args)
    if form is not None:
        plan['source_form'] = form
    if form == FORM_TRIAL:
        plan['source_trial'] = True
    if form_switch(form):
        plan['environment'][SOURCE_TRIAL_ENV] = '1'
        if not args.dev_only:
            plan['evaluation_environment'] = dict(plan.get('evaluation_environment') or {}, **{SOURCE_TRIAL_ENV: '1'})
    code = EXIT_DONE
    try:
        if args.eval_only:
            plan['mode'] = 'eval-only'
            if alive:
                raise Existing(f'cell {rel_ws(cell)} is busy: another command holds the cell lock')
            refuse_stale_evals(cell)
            if args.eval_accepted_after_session_error:
                plan['mode'] = f'eval-only {SESSION_SWITCH}'
                n, state, info = session_error_checks(args, records_root, plan=True)
                k = None
                plan['after_session_error'] = {
                    'final_n': info['final_n'], 'final_copy': rel_ws(info['final_copy']),
                    'development_error': info['development_error'],
                    'outcome': ('evaluate the last accepted submission' if info['final_n'] is not None
                                else 'invalid_submission without evaluation (no accepted submission)'),
                    'switch_in_snapshot': session_switch_supported(work_root() / f'src-{state["commit"][:8]}')}
                state = dict(state, final_submission_abs=str(info['final_copy']) if info['final_copy'] else None)
            else:
                n, state, k = select_eval_attempt(args)
                guard_changed_result(args, records_root, n)
            plan['source_form'] = eval_source_form(args, state)
            if not form_switch(plan['source_form']):          # a pre-switch attempt: its old form
                plan['environment'].pop(SOURCE_TRIAL_ENV, None)
                if isinstance(plan.get('evaluation_environment'), dict):
                    plan['evaluation_environment'].pop(SOURCE_TRIAL_ENV, None)
            attempt = cell / f'attempt-{n}'
            ev = attempt / ('eval' if k is None else f'eval-{k}')
            snap = work_root() / f'src-{state["commit"][:8]}'
            if family(args.task) == 'D10':
                plan['d10_cases'] = eval_d10_cases(args, state)
                plan['environment'].update(d10_env(plan['d10_cases']))
                plan['evaluation_environment'] = d10_env(plan['d10_cases'])
            supported = handover_supported(snap) if (snap / MARKER).is_file() else commit_supports_handover(
                state['commit'])
            if args.eval_accepted_after_session_error:
                supported = supported and plan['after_session_error']['switch_in_snapshot']
            plan['command'] = (f'from the snapshot of commit {state["commit"]} (the attempt\'s), as its children'
                               if supported else f'from the work tree (the attempt\'s snapshot of commit '
                                                 f'{state["commit"]} predates the hand-over'
                                                 + (f' or {SESSION_SWITCH}' if args.eval_accepted_after_session_error
                                                    else '') + '); children from that snapshot')
            plan.update(commit=state['commit'], snapshot=str(snap), snapshot_exists=snap.is_dir(),
                        attempt_dir=str(attempt), eval_dir=str(ev),
                        evaluation_command=[*CHILD_COMMANDS['evaluate'], *eval_command(
                            args.task, state.get('final_submission_abs'), ev, state.get('order_id'))])
        else:
            plan['mode'] = 'rehearsal' if args.rehearsal else 'official'
            full = resolve_commit(args.commit)
            check_ancestor(full)
            snap = work_root() / f'src-{full[:8]}'
            plan['command'] = (f'from the snapshot of commit {full}, as its children' if commit_supports_handover(full)
                               else f'commit {full} predates the hand-over: a run would be refused (exit 2)')
            n = args.attempt if args.attempt is not None else max(attempt_numbers(cell), default=0) + 1
            attempt = cell / f'attempt-{n}'
            oid = 'c4-o<6 hex, drawn at start>'
            plan.update(commit=full, snapshot=str(snap), snapshot_exists=(snap / MARKER).is_file(),
                        attempt_dir=str(attempt), attempt_dir_exists=attempt.exists(), dev_only=bool(args.dev_only),
                        development_command=[*CHILD_COMMANDS['run'], *dev_command(args, route, attempt / 'dev', oid)],
                        evaluation_command=None if args.dev_only else [*CHILD_COMMANDS['evaluate'], *eval_command(
                            args.task, attempt / 'dev/submissions/<final>', attempt / 'eval', oid)],
                        effort_gate=not route['fake'])
            if alive:
                raise Existing(f'cell {rel_ws(cell)} is busy: another command holds the cell lock')
            guard_existing(args, records_root)
            if (form in (FORM_SOURCE, FORM_LEGACY) and commit_supports_handover(full)
                    and not commit_supports_form(full)):
                raise Refused(form_refusal(snap.name))
        plan['environment'].update(PYTHONPATH=str(Path(plan['snapshot']) / 'src'),
                                   TMPDIR=str(Path(plan['attempt_dir']) / 'tmp'))
    except Refused as exc:
        plan['would_refuse'], code = str(exc), exc.code
    print(json.dumps(plan, indent=2, sort_keys=True, default=str))
    # last line, for the shared batch launcher: GPUs and Pods held at once per phase
    print(PLAN_PREFIX + json.dumps(res, sort_keys=True))
    return code


def parse(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--report-footprint', type=Path, metavar='ATTEMPT_DIR')
    ap.add_argument('--task')
    ap.add_argument('--model-slug')
    ap.add_argument('--budget', type=int)
    ap.add_argument('--commit')
    ap.add_argument('--records-root', type=Path)
    ap.add_argument('--work-root', type=Path,
                    help='a further pass of the grid: keep the evidence of this invocation (runs, snapshots) under '
                         '.cache/harbor/agentpod/c4-official-<name> instead of c4-official; needs --records-root '
                         '(not results/records). A records root named records-run<...> needs it')
    ap.add_argument('--rehearsal', action='store_true')
    ap.add_argument('--agent')
    ap.add_argument('--effort', help=f'only {EFFORT} (the default)')
    ap.add_argument('--run-arg', action='append', default=[])
    ap.add_argument('--dev-only', action='store_true',
                    help='development only: the record stays submitted_eval_pending for a later --eval-only')
    ap.add_argument('--eval-only', action='store_true')
    ap.add_argument(SESSION_SWITCH, action='store_true',
                    help='with --eval-only only (and --reason): evaluate the last accepted submission of a last '
                         'attempt whose development ended in an error because the agent container ended '
                         '(see the module docstring for the conditions)')
    ap.add_argument(CHANGED_RESULT_SWITCH, action='store_true',
                    help='with plain --eval-only only (and --reason): replace a cell record that is already '
                         'scored or invalid_submission; the old record is kept as <slug>.json.replaced-<UTC>')
    ap.add_argument('--reason', help=f'required with {SESSION_SWITCH} or {CHANGED_RESULT_SWITCH} (and only with '
                                     'one of them): why; goes into the record note')
    ap.add_argument('--cases-parallel', type=int,
                    help=f'D12 evaluation: hidden cases at once, 1..{D12_CASES} (default {D12_CASES_PARALLEL_DEFAULT})')
    ap.add_argument('--d12-cases', choices=D12_CASE_SOURCES,
                    help='D12 evaluation: hidden cases from the pinned private table (default) or the '
                         'cases published in the frozen release (the old ones)')
    ap.add_argument('--d12-scoring', choices=D12_SCORINGS,
                    help='D12 evaluation: the task score with the efficiency factor (default) or the '
                         'judge\'s accuracy-only score')
    ap.add_argument('--d10-cases', choices=D10_CASE_SOURCES,
                    help='D10: the v2 release with its new hidden case (default) or the frozen release and its '
                         'single case (development and evaluation; --eval-only keeps the attempt\'s form)')
    ap.add_argument('--source-trial', action='store_true',
                    help='D10.1-D11.5: pre-switch trial bookkeeping; same form as the default (submit the modified '
                         'simulator source); records under ' + SOURCE_TRIAL_RECORDS + '/, own run tree; kept for '
                         'batches launched before the switch of 2026-11-13')
    ap.add_argument('--legacy-form', action='store_true',
                    help='D10.1-D11.5: the old form (report the changed quantities), only to reproduce old scores; '
                         'never an official score: records under ' + LEGACY_FORM_RECORDS + '/ (not results/records), '
                         'runs under runs-records-legacy-form/')
    ap.add_argument('--attempt', type=int)
    ap.add_argument('--rerun', action='store_true',
                    help='start a new attempt although the cell is scored/invalid_submission or was left in progress')
    ap.add_argument('--plan-only', action='store_true', help='print what would be done; create nothing')
    ap.add_argument('--diagnostic', action='store_true',
                    help='a real-model pilot outside the official grid: any --budget; needs --records-root '
                         '(not results/records); runs live under runs-<records root name>/')
    ap.add_argument('--recover-stale', action='store_true',
                    help='a record left in_progress by a dead command: clean its Pods, record infra_error')
    return ap.parse_args(argv)


def _hand_over(handover, raw_argv, full: str, snapshot: Path, fd: int, cell: Path) -> int:
    """First stage: replace this process by the snapshot's command (a test double returns its code)."""
    try:
        return handover(raw_argv, snap={'commit': full, 'dir': snapshot}, lock_fd=fd, lock=cell / 'cell.lock')
    except HandoverUnsupported as exc:
        raise Refused(str(exc)) from None


def _eval_stage_one(args, handover, raw_argv, fd: int, cell: Path, records_root: Path | None = None) -> int | None:
    """First stage of --eval-only: the attempt's own snapshot, selected exactly as :func:`eval_only`
    does (same refusals). Returns the second stage's code, or None to evaluate in this process
    (the attempt's snapshot predates the hand-over, or with the switch predates the switch; the record
    says so)."""
    refuse_stale_evals(cell)
    if getattr(args, 'eval_accepted_after_session_error', False):
        n, state, _ = session_error_checks(args, records_root)
        eval_source_form(args, state)                    # before the snapshot: nothing written when refused
        full = resolve_commit(state['commit'])
        snapshot = ensure_snapshot(full)
        if not session_switch_supported(snapshot):
            _COMMAND[0] = command_origin(None, why=f'the attempt\'s snapshot {rel_ws(snapshot)} predates '
                                                   f'{SESSION_SWITCH}')
            return None
    else:
        n, state, k = select_eval_attempt(args)
        guard_changed_result(args, records_root, n)      # before the snapshot: nothing written when refused
        eval_source_form(args, state)
        full = resolve_commit(state['commit'])
        snapshot = ensure_snapshot(full)
        if getattr(args, 'accept_changed_result', False) and not changed_result_supported(snapshot):
            _COMMAND[0] = command_origin(None, why=f'the attempt\'s snapshot {rel_ws(snapshot)} predates '
                                                   f'{CHANGED_RESULT_SWITCH}')
            return None
    try:
        return handover(raw_argv, snap={'commit': full, 'dir': snapshot}, lock_fd=fd, lock=cell / 'cell.lock')
    except HandoverUnsupported:
        _COMMAND[0] = command_origin(None, why=f'the attempt\'s snapshot {rel_ws(snapshot)} predates the hand-over')
        return None


@contextlib.contextmanager
def _eval_lock(args, cell: Path, stage2, records_root: Path):
    """:func:`cell_lock` for --eval-only. Unchanged without the switch; with it a busy cell is refused
    with exit 2 unless its record blocks (exit 3), as c1_official does."""
    try:
        cm = cell_lock(cell, adopt=stage2)
        fd = cm.__enter__()
    except Existing as exc:
        if getattr(args, 'eval_accepted_after_session_error', False):
            rec = load_json(record_path(records_root, args.budget, args.task, args.model_slug))
            if not (isinstance(rec, dict) and rec.get('status') in SESSION_SWITCH_BLOCKS):
                raise Refused(str(exc)) from None
        raise
    try:
        yield fd
    finally:
        cm.__exit__(None, None, None)


def main(argv=None, *, handover=None, stage2: dict | None = None) -> int:
    """``handover``: the first stage's hand-over (:func:`exec_handover` from the command line; None
    = everything in this process, as library callers use it). ``stage2``: the hand-over marker of
    the second stage (snapshot, commit and cell lock come from it; never hands over again)."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    _WORK_ROOT_OVERRIDE[0] = None
    try:
        args = parse(raw_argv)
    except SystemExit as exc:
        return EXIT_REFUSED if exc.code else 0
    if args.report_footprint:
        return print_footprint(args.report_footprint)
    if stage2:
        handover = None
    try:
        if stage2:
            adopt_root(stage2)
        _COMMAND[0] = command_origin(stage2)
        if args.task not in TASKS:
            raise Refused(f'unknown task {args.task!r} (C4: {TASKS[0]}..{TASKS[-1]})')
        if not args.model_slug:
            raise Refused('--model-slug is required')
        if args.budget is None or args.budget <= 0 or (
                args.budget not in BUDGETS and not args.rehearsal and not args.diagnostic):
            raise Refused(f'--budget must be one of {BUDGETS} (others only with --rehearsal or --diagnostic)')
        if args.diagnostic:
            # a pilot with a real model: its records never go to the official root, its runs
            # live in their own tree (an official cell of the same budget is not touched)
            if args.rehearsal:
                raise Refused('--diagnostic is for a real model; a fake-agent run is --rehearsal')
            if args.records_root is None or args.records_root.resolve() == (WS / 'results/records').resolve():
                raise Refused('--diagnostic needs --records-root DIR, and DIR must not be results/records')
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,60}', args.records_root.resolve().name):
                raise Refused(f'--records-root name {args.records_root.name!r} cannot name the run tree')
        form = source_form(args)
        own = {FORM_TRIAL: (SOURCE_TRIAL_RECORDS, '--source-trial'),
               FORM_LEGACY: (LEGACY_FORM_RECORDS, '--legacy-form')}.get(form)
        if own and args.records_root is None:
            args.records_root = WS / (own[0] + ('-dryrun' if args.rehearsal else ''))
        if own:
            if args.records_root.resolve() in ((WS / 'results/records').resolve(), (WS / 'results/records-dryrun').resolve()):
                raise Refused(f'{own[1]} records never go to results/records or results/records-dryrun')
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,60}', args.records_root.resolve().name):
                raise Refused(f'--records-root name {args.records_root.name!r} cannot name the run tree')
        # a diagnostic, source-trial or legacy-form cell lives in its own run tree, runs-<records root name>/;
        # the default (D10/D11: the submit-source form, the official one) in runs/
        _RUNS[0] = f'runs-{args.records_root.resolve().name}' if (args.diagnostic or own) else 'runs'
        adopt_work_root(args)                  # --work-root: a further pass keeps its evidence in its own root
        if args.attempt is not None and args.attempt < 1:
            raise Refused('--attempt must be >= 1')
        if args.eval_only and args.run_arg:
            raise Refused('--eval-only starts no development: --run-arg is not allowed')
        if args.eval_only and args.dev_only:
            raise Refused('--dev-only and --eval-only exclude each other')
        if args.eval_accepted_after_session_error:
            if not args.eval_only:
                raise Refused(f'{SESSION_SWITCH} needs --eval-only')
            if not (args.reason or '').strip():
                raise Refused(f'condition 4: {SESSION_SWITCH} needs a non-empty --reason')
        elif args.accept_changed_result:
            if not args.eval_only:
                raise Refused(f'{CHANGED_RESULT_SWITCH} needs --eval-only')
            if not (args.reason or '').strip():
                raise Refused(f'{CHANGED_RESULT_SWITCH} needs a non-empty --reason')
        elif args.reason is not None:
            raise Refused(f'--reason is only for {SESSION_SWITCH} or {CHANGED_RESULT_SWITCH}')
        if args.accept_changed_result and args.eval_accepted_after_session_error:
            raise Refused(f'{CHANGED_RESULT_SWITCH} is for plain --eval-only, not with {SESSION_SWITCH}')
        cases_parallel(args)
        d12_cases(args)
        d12_scoring(args)
        d10_cases(args)
        route = resolve_route(args.model_slug, rehearsal=args.rehearsal, agent=args.agent, effort=args.effort)
        records_root = (args.records_root or (WS / 'results' / ('records-dryrun' if args.rehearsal else 'records')))
        records_root = records_root.resolve()
        if args.recover_stale and (args.plan_only or args.dev_only or args.eval_only or args.rerun or args.run_arg
                                   or args.attempt is not None):
            raise Refused('--recover-stale takes only the cell (--task, --model-slug, --budget; '
                          '--rehearsal --agent fake for a rehearsal cell)')
        if args.plan_only:
            return print_plan(args, route, records_root)
        cell = cell_dir(args.budget, args.task, args.model_slug)
        if args.recover_stale:
            if not (cell / 'cell.lock').is_file():
                raise Refused(f'no cell {rel_ws(cell)}: nothing to recover')
            with cell_lock(cell, adopt=stage2) as fd:     # held by a live owner: refused with exit 3
                if handover is not None:
                    full = resolve_commit(args.commit)
                    check_ancestor(full)
                    snapshot = ensure_snapshot(full)
                    check_form_handover(form, snapshot)
                    return _hand_over(handover, raw_argv, full, snapshot, fd, cell)
                return recover_stale(args, records_root)
        if args.eval_only:
            with _eval_lock(args, cell, stage2, records_root) as fd:
                if handover is not None:
                    rc = _eval_stage_one(args, handover, raw_argv, fd, cell, records_root)
                    if rc is not None:
                        return rc
                if stage2:
                    def snapshot_for(c):
                        return handed_snapshot(stage2, c)
                else:
                    def snapshot_for(c):
                        return ensure_snapshot(resolve_commit(c))
                return eval_only(args, snapshot_for, records_root)
        if stage2:
            full = stage2['commit']           # resolved (and checked) by the first stage
        else:
            full = resolve_commit(args.commit)
            check_ancestor(full)
        lock = cell_lock(cell, adopt=stage2)
        fd = lock.__enter__()
    except Refused as exc:
        return refused(exc)
    try:
        return _locked_new_attempt(args, route, full, records_root, handover=handover, raw_argv=raw_argv,
                                   lock_fd=fd, stage2=stage2)
    finally:
        lock.__exit__(None, None, None)


def _locked_new_attempt(args, route, full, records_root, *, handover=None, raw_argv=None, lock_fd=None,
                        stage2=None) -> int:
    try:
        guard_existing(args, records_root)
        if stage2:
            snapshot = handed_snapshot(stage2, full)
        else:
            snapshot = ensure_snapshot(full, log=lambda m, **f: print(m, json.dumps(f), flush=True))
        form = source_form(args)
        if handover is not None:
            check_form_handover(form, snapshot)       # an old snapshot would run the old form: refused
            return _hand_over(handover, raw_argv, full, snapshot, lock_fd,
                              cell_dir(args.budget, args.task, args.model_slug))
        free = free_bytes(WS)
        if free < MIN_FREE_BYTES:
            raise Refused(f'scratch filesystem has {free} bytes free, below {MIN_FREE_BYTES}')
        if not args.dev_only:
            check_cases_parallel(args.task, cases_parallel(args), snapshot)
            check_d12_cases(args.task, d12_cases(args), snapshot)
            check_d12_scoring(args.task, d12_scoring(args), snapshot)
        check_d10_cases(args.task, d10_cases(args), snapshot)          # shapes development too
        check_source_trial(form_switch(form), snapshot)
        check = task_check(args.task, snapshot, lambda m, **f: print(m, json.dumps(f, default=str), flush=True),
                           extra_env=child_extra_env(d10_cases(args), form_switch(form)))
        if not check.get('ok'):
            raise Refused(f'{args.task} task check failed: {check.get("problems")}')
    except Refused as exc:
        return refused(exc)
    try:
        return run_cell(args, route, full, snapshot, records_root)
    except Refused as exc:            # e.g. --attempt N names an existing attempt
        return refused(exc)


def cli(module_file: str = __file__) -> int:
    """The command line. Without the marker: the first stage (hands over by ``exec``). With it: the
    second stage, after checking that this module and the ``caesrbench`` package really were loaded
    from the marker's snapshot (a stray ``caesrbench`` in the current directory would shadow it) and
    removing the marker from the environment."""
    raw = os.environ.pop(HANDOVER_ENV, None)
    if raw is None:
        return main(handover=exec_handover)
    try:
        marker = json.loads(raw)
        if not isinstance(marker, dict) or any(k not in marker for k in ('v', 'pid', 'root', 'snapshot', 'commit',
                                                                         'stamp', 'lock', 'lock_fd')):
            raise Refused(f'incomplete marker {raw[:200]!r}')
        snap = Path(marker['snapshot']).resolve()
        import caesrbench
        for f in (module_file, caesrbench.__file__):
            if snap not in Path(f).resolve().parents:
                raise Refused(f'{f} is not inside the hand-over snapshot {snap}')
    except (ValueError, KeyError, TypeError, Refused) as exc:
        print(f'REFUSED: invalid hand-over marker: {exc}', file=sys.stderr)
        return EXIT_REFUSED
    return main(stage2=marker)


if __name__ == '__main__':
    sys.exit(cli())
