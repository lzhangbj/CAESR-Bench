"""One command for one scored C3 run: development, evaluation, score record.

    python -m caesrbench.agentpod.tasks.c3_official run --task D8.3 --model-slug claude-opus-5.5 --budget 1800
        [--commit SHA] [--attempt N] [--rerun] [--dev-only | --eval-only] [--plan-only] [--node node2]
        [--records-root DIR] [--evidence-root DIR]
    python -m caesrbench.agentpod.tasks.c3_official run --task D8.3 --model-slug claude-opus-5.5 --budget 1800
        --eval-only --eval-accepted-after-session-error --reason TEXT [--commit SHA] [--plan-only]
    python -m caesrbench.agentpod.tasks.c3_official run --task D7.1 --dry-run --fake-script SCRIPT --budget 300
        [--fake-file F ...] [--dev-only | --eval-only] [--plan-only]

    python -m caesrbench.agentpod.tasks.c3_official run --task D7.1 --model-slug kimi-k3.1-pro --budget 1200 \
        --diagnostic --records-root results/records-phase2 [--commit SHA] [--dev-only | --eval-only] [--plan-only]
    python -m caesrbench.agentpod.tasks.c3_official report --records-root DIR [--evidence-root DIR]

Diagnostic runs (``--diagnostic``, real model, excludes ``--dry-run``): any positive ``--budget``
(the agent seconds); an explicit ``--records-root`` that is not ``results/records`` (exit 2
otherwise); evidence under ``c3-official/diagnostic/`` by default; records as for official runs
(real slug, display name, model id, CLI from ``routes.MODELS``) with notes starting
``diagnostic run: ``. Everything else (snapshot, lock, effort check, evaluation, --dev-only,
--eval-only, --plan-only, --recover-stale, exit codes) is the same.

Conformance and report (every mode): after each development whose ``dev/run.json`` exists the
conformance check (``scripts/agentpod_conformance.py``'s entry ``conformance.main``, run with the
snapshot's code because the script itself would load the workspace's) writes ``conformance.txt``
(stdout and stderr unchanged); ``official.json`` ``conformance`` keeps its exit code, time and
counts; the note gains ``conformance: <PASS>/<FAIL>/<NOT-EXERCISED>`` (or ``conformance: see
conformance.txt``); the status never depends on it; ``--eval-only`` does not run it again. After
every final status (and at ``submitted_eval_pending`` with ``--dev-only``) ``report.json``
(:func:`build_report`) collects what each run is reported with; the ``report`` sub-command prints
those as one Markdown table, read-only.

Dry runs (fake agent, no model): ``--budget`` is any positive number of agent seconds; no real
``--model-slug``; the record uses the reserved slug ``dryrun-fake`` (model ``Fake agent (dry
run)``, model_id/cli/cli_version ``fake``, effort ``none``) under ``results/records-dryrun/``
(never ``results/records``); evidence under ``c3-official/dryrun/<budget>/<task>/dryrun-fake/``.
Official runs refuse the ``dryrun-fake`` slug.

Steps: argument check; a source snapshot of the commit under
``.cache/harbor/agentpod/c3-official/src/<sha>/`` (``git archive``, a link
``.cache/harbor/agentpod`` back to the shared directory, marker ``.wb-snapshot.json``);
``python -m caesrbench.agentpod.run`` (order id ``c3o``) and ``python -m
caesrbench.agentpod.evaluate`` (order id ``c3oe``) as child processes from the snapshot;
the score record ``<records>/<budget>/<task>/<model slug>.json`` (written atomically);
``cleanup_plan.json`` in the attempt directory. Evidence:
``<evidence>/<budget>/<task>/<model slug>/attempt-<n>/`` with ``dev/``, ``eval/``,
``dev.console``, ``eval.console``, ``official.json``. No commits or pushes (git is
used only for rev-parse and archive). No local file is ever
deleted; only ``--recover-stale`` deletes, by UID, the Pods and volumes an attempt left on the
cluster.

Hand-over (as c2_official's section 7): the command started from the
work tree (``python -m ...c3_official run ...``, :func:`cli`) takes the cell lock, makes the same
read-only checks as before (arguments, existing record, stale evaluation, missing attempt, kubectl
on PATH), builds or reuses the source snapshot of the commit and then REPLACES ITSELF
(``os.execve``: same pid, same stdin/stdout/stderr, the lock descriptor kept open across the
exec) with ``python -B -m caesrbench.agentpod.tasks.c3_official <same argv>`` under
``PYTHONPATH=<snapshot>/src``. So the command itself (record, classification, ``official.json``),
not only its children, runs the code of the commit, also when the work tree has moved on (a later
``--eval-only`` of a ``--dev-only`` attempt included). The environment variable
:data:`HANDOVER_ENV` (JSON: pid, workspace root, snapshot, commit, lock path and descriptor) makes
that second stage adopt the lock (same open file description: never released in between, never
refused as "held") and the snapshot instead of building one or handing over again; it is removed
from the environment before anything else, so no child sees it; the second stage takes its
workspace root (records, evidence, locks) from it. Which commit: ``--commit`` (default: HEAD of
the workspace, resolved once by the first stage); ``--eval-only`` without ``--commit``: the
attempt's own commit (``official.json``), as before. Modes: full run, ``--dev-only``,
``--eval-only``, ``--dry-run``/``--diagnostic`` runs and ``--recover-stale`` hand over;
``--plan-only`` (it names the commit and whether the command would hand over: plan key
``command``) and ``report`` stay in process. A snapshot whose ``c3_official.py`` does not contain
:data:`HANDOVER_ENV` (a commit older than the hand-over) cannot take over: an explicit or default
``--commit`` is refused (exit 2, "predates the self-hand-over", nothing written); the attempt's own
commit of an ``--eval-only`` is evaluated by the work-tree command, and ``official.json`` and the
note say so. A snapshot that cannot be built: the run is recorded ``infra_error`` (exit 5) by the
work-tree command as before; ``--recover-stale``: exit 5, nothing done. ``official.json``
``command`` says where the command itself ran (``from``: ``snapshot``/``work tree``/``in-process``,
``handover``, commit, snapshot, ``why``); the record has no new field, its note gains one sentence
when the command line was used (``the command itself ran from ...``).

Locks: one per cell, ``.cache/harbor/agentpod/official-locks/<budget>/<task>/<slug>.lock``
(``fcntl.flock``, non-blocking, never removed). The full run, ``--dev-only``, ``--eval-only`` and
``--recover-stale`` hold it until the process exits; a held lock refuses them. The descriptor is
opened ``O_CLOEXEC`` and handed (``pass_fds``) only to the development (``caesrbench.agentpod.run``)
and evaluation (``caesrbench.agentpod.evaluate``) child processes; their own children (kubectl...)
do not get it (they are started with ``close_fds=True``), nor do the effort probe and git. A flock
belongs to the open file description, so when only this command is killed while its run/evaluate
child lives on (and will finish and clean up its own Pods), the lock stays held: ``owner_alive``
stays true, ``stale_eval`` false, ``--recover-stale`` is refused (7) and other commands are refused
(3). Once the child exits too the lock is free; the record is still ``in_progress`` (or
``submitted_eval_pending``) and ``--recover-stale`` then finds the objects already gone, confirms
that by UID and records ``infra_error`` (or keeps the status). ``WB_PLAN=`` reports ``owner_alive`` (``in_progress`` only: is the lock
held?) and ``stale_eval`` (``submitted_eval_pending``/``infra_error`` only: does the attempt have a
stale evaluation directory, see :func:`stale_eval_dirs`; false while the lock is held).

``--recover-stale`` (excludes --dev-only/--eval-only/--plan-only; :func:`recover_stale`): for an
``in_progress`` record whose lock is free (the owner died) it deletes that attempt's Pods and
volumes by UID (recorded UIDs; objects found by the order label AND a recorded run name prefix;
never by label alone), confirms them gone, then runs the shared sweep (``caesrbench.agentpod.sweep``)
over every ``intents.jsonl``/``sim_intents.jsonl`` of the cleaned directories (objects
whose create request was in flight when the process died) and records ``infra_error``; for a
``submitted_eval_pending``/``infra_error`` record with stale evaluation directories it does the
same for those evaluations, keeps the status and appends ``stale evaluation cleaned by UID: <dir>``
to the note. A normal run never recovers by itself: it refuses (3 for in_progress; 7 for a stale
evaluation).

Modes: a full run (development, evaluation); ``--dev-only`` stops at ``submitted_eval_pending``
when the development is usable, the model/effort is confirmed and (D8/D9) an accepted final
submission exists (an earlier final status is written as usual); ``--eval-only`` evaluates an
attempt (default the latest) into ``eval/`` or, when that exists, ``eval-N/``: no ``--rerun``
needed for ``submitted_eval_pending``/``error``/``infra_error``, needed for ``scored``,
``invalid_submission`` and ``in_progress``. ``--dev-only`` refuses ``in_progress`` and
``submitted_eval_pending`` records (and final ones) without ``--rerun``.

``--eval-only --eval-accepted-after-session-error --reason TEXT`` (off by default; the same switch as ``c1_official``): evaluate the last accepted
submission of a D8/D9 development session that ended with an error because the agent's own
container stopped answering or was ended (instead of the ``infra_error`` that plain
``--eval-only`` writes for such a development). D7 is refused (exit 2): a D7 run has no
submission and no separate evaluation, its episode is the score. ``--reason`` is required, not
empty, and only allowed with the switch. With ``--plan-only``: the plan of ``--eval-only``,
nothing checked. Otherwise every condition below must hold, each failure is refused with exit 2,
one stderr line ``usage error: --eval-accepted-after-session-error refused, condition <n>: ...;
nothing done``, nothing written and no child started (the checks run in the first stage, before
the snapshot, and again in the command that does the work): (1a) the record is ``infra_error`` of
the attempt evaluated, that attempt is the last one and the record has no ``eval_dir``; (1b) the
attempt has no evaluation directory (``eval``, ``eval-N``); (1c) ``dev/run.json`` and
``dev/result.json`` exist, ``cleanup_all_gone`` is true; (1d) this command holds the cell lock (the
run/evaluate children inherit it, so no process of the attempt lives; C3 writes no pid files);
(1e) ``dev/run.json`` ``key_scan_run_dir.hits`` is 0; (2a) ``result.json`` ``final`` has an integer
``n`` and source ``explicit``; (2b) that submission is listed accepted with a sha256 and no later
submission was accepted; (2c) :func:`final_submission` finds its kept copy
``dev/submissions/<NN>-explicit``; (2d) there is no ``PRUNED.json`` in the attempt (restore the
copy from the backup first) and the copy's recomputed digest equals ``result.json`` and its
``.files.json``; (3) :func:`agent_container_ended` accepts the development error and
``dev/run.json`` has no ``error``/``failure``; (4) ``--reason`` is not empty. A retry after a
failed evaluation of this switch (marker and saved record present) may have ``eval_dir`` and
evaluation directories and status ``infra_error`` or ``error``. Then the command writes
``<attempt>/record_before_eval_after_session_error.json`` (the record as it was, byte copy, first
call only) and ``<attempt>/EVAL_AFTER_SESSION_ERROR.json`` (reason, digests, values checked),
``official-<eval tag>.json`` gets ``eval_accepted_after_session_error``, and the normal
``--eval-only`` path runs (effort/model check, evaluation, classification, report) with the
unusable development accepted; the note ends with ``session ended early: agent container ended
(<error>); budget used N%; evaluated submission #n, the last accepted; <reason>``. When the
attempt's own snapshot (``--eval-only`` without ``--commit``) supports the hand-over but not this
switch, the command runs from the work tree with that snapshot for its children (as for a
snapshot that predates the hand-over); an explicit ``--commit`` without the switch is refused (2).
A session whose agent Pod ended has ``exit_reason = agent_pod_terminated`` in
``result.json`` and no ``error``/``failure`` at the top of ``run.json`` (only under ``session``), so
condition (3) accepts that shape and still refuses a runner exception or ``secret_in_evidence``.
After the automatic handling below an OOM-killed attempt is no longer ``infra_error`` without an
evaluation directory, so the switch is refused for it by (1a)/(1b); it stays for the older evidence
and for Pod ends without direct evidence that a person decides to evaluate.

Settled records and re-evaluation ("settled" = ``scored`` or
``invalid_submission``). (A) ``--eval-only`` (with or without ``--rerun``, not the session switch,
whose condition 2d refuses on its own) of a D8/D9 attempt that has ``PRUNED.json`` (the evidence
backup removed the local submission copies) and lacks the copy ``dev/submissions/<NN>-<source>``
named by ``summary.json`` ``final``: usage error (exit 2) before the lock, the snapshot or any write
(:func:`pruned_copy_refusal`; checked again before any write in the command that does the work):
restore the attempt from the backup (HF) first. A restored copy is not refused; D7 is not concerned;
a record that refuses the command (exit 3) is reported as before. (B) ``--eval-only --rerun`` of a
settled record: before anything else is written the record is saved byte for byte as
``<attempt>/record-before-<eval tag>.json`` (an existing file with other bytes: exit 2). ``--eval-only``
writes the record only at its end, so the settled record stays untouched while the command runs
(no intermediate status; the lock, not the record, says the cell is busy). At every end (checks
before the evaluation, a Pod that did not start, an interrupted or finished evaluation, an internal
exception) the new ``(status, score)`` (scores within 1e-9; ``rule_score`` too for
``invalid_submission``) is compared with the saved record: equal -> written as usual; different and
``--accept-changed-result --reason TEXT`` -> written, the note gains ``replaces a <status> record
(score <x>) by --accept-changed-result: <reason>; old record kept in <path>``; different without it ->
not applied: the record file is put back to the saved bytes (atomic replace), ``official-<eval
tag>.json`` keeps ``eval_only_rerun_not_applied`` (new status, score, note), the evaluation directory
stays, one stderr line ``refused: ...`` names both results, the last stdout line is the old record and
the exit code is 3. ``--accept-changed-result`` needs ``--eval-only --rerun`` and a non-empty
``--reason`` (usage error otherwise); on a record that is not settled it changes nothing. A snapshot
whose ``c3_official.py`` predates the guard runs as for the switch: the attempt's own commit from the
work tree, an explicit ``--commit`` is refused (exit 2). Records that are not settled (``error``,
``infra_error``, ``submitted_eval_pending``) and the session switch behave as before. (C) ``--rerun``
opening a new attempt while the cell has a record: the record is saved byte for byte as ``<new
attempt>/replaced-record.json`` before ``in_progress`` is written, and the final note gains
``previous record (attempt <n>, <status>, score <x>) kept in <path>`` (done by the code of the
snapshot that runs the command: an explicit older ``--commit`` does not do it).

Agent container OOM-killed (automatic, no switch, no
``--reason``): recognised by :func:`agent_oom_evidence` -- ``result.json`` ``exit_reason ==
'agent_pod_terminated'``, its ``agent_pod_end.gone`` is False and
``agent_pod_end.container.terminated.reason == 'OOMKilled'``, ``agent_pod_end.json`` exists and is
equal to it -- and by :func:`agent_pod_end_verdict`: ``run.json`` has no ``error``/``failure`` of its
own. Such a development is usable (full run, ``--dev-only`` and ``--eval-only`` alike; not with
``--eval-accepted-after-session-error``, whose conditions decide alone): D8/D9 evaluate the last
accepted submission (the same kept copy and evaluation path as normally; the status is the
evaluation's), note ``session ended early: agent container was OOM-killed; budget used X%; evaluated
submission #n, the last accepted``; no accepted submission -> ``invalid_submission`` (the task's
``rule_score``), note ``... OOM-killed before any submission was accepted; budget used X%``; D7 is
scored from the simulator-side episode state: the companion (:mod:`c3_online`) ends the episode with
``__terminate`` reason ``stage_timeout`` as at the deadline (``online_result.json``
``terminate_basis``); note ``...; scored from the simulator-side episode state at that moment``; a D7
episode that was not ended that way -> ``infra_error``. ``budget used X%`` is left out when the
evidence has no fraction. ``--dev-only`` stops at ``submitted_eval_pending`` (note ``...; submission #n,
the last accepted, evaluation pending``); a later ``--eval-only`` recognises the same development and
adds the evaluated sentence. ``official(-<eval tag>).json`` ``agent_pod_end`` keeps the verdict, the
cluster's record and the original development error. Every other ``agent_pod_terminated`` (Pod gone,
another container reason, evidence missing or inconsistent, ``run.json`` error/failure) stays
``infra_error``, the note naming ``gone``, ``phase``, the container ``reason`` and ``exitCode``; no
automatic rerun. A CLI exit of class ``lost`` is an ordinary CLI exit here: nothing in
the C3 command branches on exit classes.

Output: the last line is the record JSON. With ``--plan-only`` nothing is started or written; the
output is the plan JSON (indented; the second-to-last line is its closing brace) and, as the last
line, ``WB_PLAN=<JSON>`` (``{"task", "model_slug", "budget_seconds", "phase": all|dev|eval,
"dev": {"gpus", "pods"}, "eval": {"gpus_peak", "pods_peak", "typical_seconds", "worst_seconds"},
"node", "existing_status"}``; :func:`plan_line`), whatever record the cell has. The public batch launcher reads only that line.

Exit codes: 0 = this step was done and the record was written to the step's end point, whatever
the status or score (full run: any final status; ``--dev-only``: ``submitted_eval_pending`` or an
earlier final status; ``--eval-only``: any final status; ``--plan-only``: plan printed);
1 = internal exception (record written as ``error`` when possible); 2 = bad arguments;
3 = not run because of the cell's existing record (scored, invalid_submission, in_progress or
submitted_eval_pending; see :func:`refusal_reason`), and with ``--plan-only`` "a real run would be
refused" (the plan is printed either way); 4 = interrupted (record written as ``infra_error``
when possible); 5 = kubectl missing or source snapshot failed; 6 = ``--eval-only`` names an attempt
that does not exist; 7 = other refusals: ``--recover-stale`` with nothing to recover or the cell's
lock held, or a run while the attempt has a stale evaluation (run ``--recover-stale`` first);
8 = ``--recover-stale`` could not confirm an object gone or a sweep was not ``clean`` (record unchanged).

Status values: ``scored``, ``in_progress``, ``submitted_eval_pending``, ``invalid_submission``,
``error``, ``infra_error``. How a failure is classified (``classify_evaluation``):

* development ``run.json`` missing or ``ok`` not true -> ``infra_error`` (no evaluation; the
  note says whether the session clock had started, i.e. whether model budget was spent), except an
  OOM-killed agent container (section "Agent container OOM-killed" above);
* model and effort after the development (official runs only; public
  ``conformance.observed_model_effort`` run with the snapshot's code, :func:`check_actual_model`):
  ``confirmed`` -> evaluate, effort = the value read; ``unconfirmed``, a raising call or a
  snapshot without the function -> evaluate as usual, effort = the requested one, note
  ``effort not read back: <reason>``; ``mismatch`` -> ``error``, not evaluated, effort = the
  values read. ``effort_check.json`` holds the returned dict (or a small ``source: c3_official``
  dict when there is none). No switch changes this; every CLI is treated the same;
* no accepted final submission (D8/D9) -> ``invalid_submission`` with the task's
  ``rule_score`` (table :data:`NO_SUBMISSION_RULES`); but when the development ``result.json``
  has ``submission_check_unavailable`` true (the last submission was refused because the
  submit-time check itself could not be run; not the agent's fault) -> ``infra_error``,
  not evaluated, the note names the check and its reason;
* the final submission named by ``summary.json`` cannot be located consistently -> ``error``;
* evaluation: ``evaluation.json`` missing or unreadable -> ``error`` when the evaluation process
  ran to its end, ``infra_error`` when it was interrupted or killed by a signal;
  D8 format-check rejection of the frozen submission -> ``invalid_submission``;
  agent-caused invalid run (:mod:`c3_invalid`: the trusted side's record shows the
  task's numerical-integrity guard stopped the execution of the agent's actions -- D8: the replay
  helper failed with rc 1 and its stderr has the guard's exception line, no timeout/kill sign; D7:
  the world result is invalid with the guard's ``fault`` text; D9: never, the trusted side keeps no
  guard text) with confirmed cleanup -> ``invalid_submission``, score and rule_score null, note
  ``agent_invalid: kind=<kind>; stage=<stage>; <basis>``, and ``invalid_cause.json``
  (``invalid_cause-<eval tag>.json`` for a later evaluation) in the attempt directory; any other
  invalid D7 episode -> ``error`` with ``cause not determined: <what the result shows>`` (a D7
  episode is the agent's own online session, so a rerun costs another model run: a person looks
  first; "undetermined goes to the facility side" applies only where a re-evaluation calls no
  model -- a facility-side D8 replay-helper failure and a D9 simulator failure inside a case are
  ``infra_error`` with the same note);
  a Pod that did not start, a case with ``infrastructure_error`` (D9: one of the three hidden,
  scored cases; a public case run for diagnostics does not decide), unconfirmed cleanup, or any
  other exception without a self-contradicting report -> ``infra_error``;
  a self-contradicting report (D8 ``host_check`` problems, D9 hidden-case status ``rejected``,
  D7 re-check problems) -> ``error``; ``ok`` with a numeric score and confirmed cleanup -> ``scored``.

Reference steps: ``--scoring reference-table`` (the
default; ``$CAESRBENCH_C3_SCORING``; :func:`c3_reference_steps.scoring_setting`) re-scores every
``scored`` evaluation with a tracked reference step table, by default ``c3_reference_steps_v2.json``
(``c3-reference-steps-v2``); ``c3_reference_steps.json``
(``c3-reference-steps-v1``) is kept unchanged to reproduce older records (``--reference-table
c3-reference-steps-v1``). ``--reference-table`` takes a version name or a path (trials), and the
table is loaded at start (a bad table: usage error, exit 2, before any Pod). The record's
``score`` is the re-scored task score, the note gains ``reference steps: <version>
sha256:<12 hex>; simulator score <x.xxxx>``, ``c3_scoring.json`` is written next to
``evaluation.json`` and ``official.json`` ``scoring`` holds mode, version, sha256 and both scores.
A re-scoring that fails (reconciliation with the simulator's numbers, missing evidence) -> ``error``,
score null, note ``reference-steps rescoring failed: <reason>`` (never the simulator's score).
Other statuses are unchanged. ``--scoring simulator`` keeps the simulator's score bit for bit
(table not read, no ``c3_scoring.json``, note unchanged). The snapshot's code scores the run (the
second stage loads the table again with the snapshot's module), so in ``reference-table`` mode a
snapshot is refused (usage error, exit 2, before anything is written; :func:`check_scoring_snapshot`)
when it has no module, or -- unless ``--reference-table`` is a file path, which the snapshot loads
as given -- when it lacks the table file this command resolved (same name and bytes) or a module
that knows version names: an older ``--commit`` would otherwise score with its own default (v1)
while this command's default is v2. Use a later ``--commit``, or ``--reference-table <path>``.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from pathlib import Path

from caesrbench.agentpod.routes import MODELS as ROUTE_MODELS
from caesrbench.agentpod.tasks import c3_invalid
from caesrbench.agentpod.tasks import c3_reference_steps as c3ref

# The hand-over marker (module docstring "Hand-over"). A snapshot whose c3_official.py does not
# contain this name cannot take over.
HANDOVER_ENV = 'CAESRBENCH_C3_OFFICIAL_HANDOVER'
HANDOVER_VERSION = 1
MODULE = 'caesrbench.agentpod.tasks.c3_official'


def _workspace_root() -> Path:
    """The workspace this module works in: the checkout it was loaded from, or -- in the second
    stage of the hand-over, loaded from ``<snapshot>/src`` -- the root named by the marker (only
    when this file really is that snapshot's; :func:`cli` refuses any other combination)."""
    here = Path(__file__).resolve().parents[4]
    raw = os.environ.get(HANDOVER_ENV)
    if raw:
        try:
            m = json.loads(raw)
            if Path(m['snapshot']).resolve() == here:
                return Path(m['root']).resolve()
        except (ValueError, KeyError, TypeError, OSError):
            pass
    return here


REPO = _workspace_root()
C3O =REPO / '.cache/harbor/agentpod/c3-official'
SNAP_ROOT = C3O / 'src'
EVIDENCE_ROOT = C3O / 'runs'
EVIDENCE_ROOT_DRY = C3O / 'dryrun'
EVIDENCE_ROOT_DIAG = C3O / 'diagnostic'
DIAGNOSTIC_NOTE_PREFIX = 'diagnostic run: '
CONFORMANCE_SCRIPT = REPO / 'scripts/agentpod_conformance.py'
RECORDS_ROOT = REPO / 'results/records'
RECORDS_ROOT_DRY = REPO / 'results/records-dryrun'
# One lock per cell, shared by every command that runs that cell.
LOCK_ROOT = REPO / '.cache/harbor/agentpod/official-locks'
SHARED_LINK = '.cache/harbor/agentpod'
SNAPSHOT_PATHS = ('src', 'doc/harbor_migration/agentpod/EXCLUDED_NODES.txt')
MARKER = '.wb-snapshot.json'

ORDER_DEV, ORDER_EVAL = 'c3o', 'c3oe'
SCHEMA = 'caesrbench-agentpod/score-record/1'
STATUSES = ('scored', 'in_progress', 'submitted_eval_pending', 'invalid_submission', 'error', 'infra_error')
FINAL_STATUSES = ('scored', 'invalid_submission', 'error', 'infra_error')
REFUSE_WITHOUT_RERUN = ('scored', 'invalid_submission')
BUDGETS = (1800, 3600)
TASKS = tuple(f'D{c}.{i}' for c in (7, 8, 9) for i in range(1, 6))
# The scored model table is routes.MODELS: slug -> display name, route, model id.
MODELS = {slug: entry.display for slug, entry in ROUTE_MODELS.items()}
EFFORT = 'high'
DEFAULT_NODE = 'node2'
# Fake-agent dry runs (results/records/README.md): one reserved
# slug; a real model's name never appears in a dry-run record.
DRYRUN_SLUG, DRYRUN_MODEL = 'dryrun-fake', 'Fake agent (dry run)'
DRYRUN_MODEL_ID = DRYRUN_CLI = DRYRUN_CLI_VERSION = 'fake'
DRYRUN_EFFORT = 'none'
UNCONFIRMED = 'unconfirmed'


def planned_cli(slug: str) -> str:
    """The CLI (route) a model slug is run with (records: ``cli``)."""
    return ROUTE_MODELS[slug].route


# No accepted final submission when the session ended. status is always invalid_submission with score null; rule_score is what
# the task's own scoring rule gives in this case.
NO_SUBMISSION_RULES = {
    'D8': {'rule_score': None, 'note': 'unsubmitted'},     # task text: "unsubmitted, with no final score"
    'D9': {'rule_score': 0.0, 'note': 'no_submission'},    # "recorded as no_submission with aggregate score zero"
}

# cleanup_plan.json: paths (relative to the attempt directory, one fnmatch pattern per path
# component, '*' never crosses '/') that may be deleted once the run is scored and recorded.
# Everything else is "keep" (anything uncertain stays there).
DELETABLE = (
    ('dev/host', 'materials staged on the host for the Pods (public package overrides, runtime '
                 'binaries, simulator files); rebuilt from the snapshot'),
    ('dev/bundle', 'fake agent bundle copy (script and helper files are in the snapshot)'),
    ('eval*/received', 'D8: copy of the submission as received; identical content in frozen/'),
    ('eval*/accepted', 'D8: copy of the submission after the format check; identical content in frozen/'),
    ('eval*/freeze/received', 'D9: copy of the submission as received; frozen copy is in freeze/frozen'),
    ('eval*/cases/*/host', 'D9: per-case staging of the policy bridge and submission for the Pods'),
)


# Exit codes. 0: this step was done and the record was written to
# the end point of the step, whatever the status or score (full run: any final status; --dev-only:
# submitted_eval_pending or an earlier final status; --eval-only: any final status; --plan-only:
# the plan was printed). Non-zero: the command could not finish the step.
EXIT_OK = 0
EXIT_INTERNAL = 1        # unexpected exception inside the command (record written as error when possible)
EXIT_USAGE = 2           # bad arguments (also argparse errors)
EXIT_REFUSED = 3         # not run because of the cell's existing record (needs --rerun); --plan-only: would be
EXIT_INTERRUPTED = 4     # SIGINT/SIGTERM (record written as infra_error when possible)
EXIT_ENVIRONMENT = 5     # kubectl missing or the source snapshot could not be made
EXIT_NO_ATTEMPT = 6      # --eval-only: the attempt does not exist
EXIT_NOT_STALE = 7       # other refusals: --recover-stale with nothing to recover or the lock held;
                         # --eval-only/full run while the attempt has a stale evaluation (run --recover-stale)
EXIT_RECOVER_FAILED = 8  # --recover-stale: an object could not be confirmed gone (record left as is)


class UsageError(Exception):
    """Bad arguments; nothing was started (exit 2)."""


class RefusedError(UsageError):
    """Refused because of the existing record or attempt; nothing was started (exit 3)."""


class MissingAttempt(Exception):
    """--eval-only names an attempt that does not exist; nothing was started (exit 6)."""


class NotStale(Exception):
    """--recover-stale refused (exit 7)."""


class StaleEvaluation(NotStale):
    """A run refused because the attempt has a stale evaluation directory (exit 7)."""


class EnvironmentProblem(Exception):
    """kubectl missing; nothing was started (exit 5)."""


class SnapshotError(RuntimeError):
    pass


def utc() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def family(task: str) -> str:
    return task.split('.')[0]


def read_json(path: Path):
    """Parsed JSON, or None when the file is missing or not JSON."""
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def write_json_atomic(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.tmp-{os.getpid()}')
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True, default=str) + '\n')
    os.replace(tmp, path)


# ------------------------------------------------------------------ arguments
def real_agent_args(slug: str) -> list[str]:
    """``run`` arguments of a model slug: the route and model id come from routes.MODELS via
    ``--model-slug``; no --agent/--model, no diagnostic or session-end switches."""
    if slug not in MODELS:
        raise UsageError(f'unknown model slug {slug!r}')
    return ['--model-slug', slug, '--effort', EFFORT]


# Runs the public conformance.observed_model_effort with the SNAPSHOT's code (the code that ran
# the development), and prints one JSON line: the returned dict, or a marker when the function is
# missing or raised.
OBSERVE_PROBE = r"""
import json, sys
try:
    import importlib.util
    if importlib.util.find_spec('caesrbench.agentpod.conformance') is None:
        print(json.dumps({'__missing__': True})); sys.exit(0)
    from caesrbench.agentpod import conformance
except Exception as exc:
    print(json.dumps({'__exception__': f'{type(exc).__name__}: {exc}'[:2000]})); sys.exit(0)
fn = getattr(conformance, 'observed_model_effort', None)
if fn is None:
    print(json.dumps({'__missing__': True})); sys.exit(0)
try:
    out = fn(sys.argv[1], expect_model=sys.argv[2], expect_effort=sys.argv[3])
except Exception as exc:
    print(json.dumps({'__exception__': f'{type(exc).__name__}: {exc}'[:2000]})); sys.exit(0)
print(json.dumps(out, sort_keys=True, default=str))
"""


def observe_in_snapshot(snap: Path, dev_dir: Path, model: str, effort: str = EFFORT, *, tmpdir=None,
                        run=subprocess.run, python: str = sys.executable) -> tuple[str, dict | None, str]:
    """``(kind, result, message)``: kind ``ok`` (result = the dict returned by
    ``conformance.observed_model_effort`` of the snapshot's code), ``missing`` (the snapshot has no
    such function) or ``exception`` (it raised, or the probe failed; message says how)."""
    env = child_env(snap, tmpdir or Path(snap), base=None)
    try:
        r = run([python, '-B', '-c', OBSERVE_PROBE, str(dev_dir), model, effort], cwd=str(snap), env=env,
                capture_output=True, text=True, timeout=600)
    except Exception as exc:  # noqa: BLE001
        return 'exception', None, f'{type(exc).__name__}: {exc}'[:2000]
    lines = [l for l in (r.stdout or '').splitlines() if l.strip()]
    try:
        out = json.loads(lines[-1])
    except (IndexError, ValueError):
        tail = (r.stderr or '').strip().splitlines()[-1:] or ['no output']
        return 'exception', None, f'probe rc={r.returncode}: {tail[0][:1000]}'
    if not isinstance(out, dict):
        return 'exception', None, f'probe returned {type(out).__name__}, not a dict'
    if out.get('__missing__'):
        return 'missing', None, '快照不含 observed_model_effort (the snapshot has no conformance.observed_model_effort)'
    if '__exception__' in out:
        return 'exception', None, str(out['__exception__'])
    return 'ok', out, ''


def requested_effort(dev_dir: Path) -> str:
    """The effort the run was started with: run.json ``agent_info.requested.effort`` (then
    ``agent_info.reasoning_effort``), else the ``high`` this command passes."""
    info = ((read_json(Path(dev_dir) / 'run.json') or {}).get('agent_info') or {})
    val = (info.get('requested') or {}).get('effort') or info.get('reasoning_effort')
    return str(val) if val else EFFORT


def check_actual_model(dev_dir: Path, slug: str, out_dir: Path | None, snap: Path, *, tmpdir=None,
                       observe=None) -> tuple[str, str, str]:
    """``(verdict, effort for the record, note)`` from the public ``observed_model_effort`` run with
    the snapshot's code:

    * ``confirmed``: evaluate; effort = the value read (``high``);
    * ``unconfirmed`` (nothing readable), and also when the call raised or the snapshot has no such
      function: evaluate as usual; effort = the effort the run was started with
      (:func:`requested_effort`); note ``effort not read back: <reason>``;
    * ``mismatch`` (another effort or model was read): not evaluated, status error; effort = the
      efforts read joined by commas (``high`` when only the model differs); note = the reason.

    ``effort_check.json`` in ``out_dir``: the returned dict unchanged, or, when there is none,
    ``{"status": "unconfirmed", "reason": ..., "source": "c3_official"}``."""
    observe = observe or observe_in_snapshot
    kind, res, msg = observe(snap, dev_dir, ROUTE_MODELS[slug].model, EFFORT, tmpdir=tmpdir)
    if kind != 'ok':
        reason = 'snapshot has no observed_model_effort' if kind == 'missing' else msg
        if out_dir is not None:
            write_json_atomic(Path(out_dir) / 'effort_check.json',
                              {'status': 'unconfirmed', 'reason': reason, 'source': 'c3_official'})
        return 'unconfirmed', requested_effort(dev_dir), f'effort not read back: {reason}'
    if out_dir is not None:
        write_json_atomic(Path(out_dir) / 'effort_check.json', res)
    status = res.get('status')
    efforts = [str(e) for e in (res.get('efforts') or [])]
    if status == 'confirmed':
        return 'confirmed', ','.join(efforts) or EFFORT, ''
    if status == 'mismatch':
        return 'mismatch', (','.join(efforts) or requested_effort(dev_dir)), \
            f'model/effort mismatch: {res.get("reason")}'
    return 'unconfirmed', requested_effort(dev_dir), f'effort not read back: {res.get("reason")}'


# A further pass of the grid (every task of the main agents is run a second time, records
# under results/records-run2, evidence under c3-official-run2). Its two roots come as a pair: a records root named
# records-run<...> without its own evidence root would add its attempts to the first pass's cell directories, and such
# an evidence root with the official records root would replace first-pass records.
FURTHER_PASS_RECORDS_RE = re.compile(r'records-run[A-Za-z0-9._-]*')
FURTHER_PASS_EVIDENCE_RE = re.compile(r'c3-official-[A-Za-z0-9][A-Za-z0-9._-]{0,40}')


def further_pass_refusal(a) -> str | None:
    """Why an official run's ``--records-root``/``--evidence-root`` pair is refused, or None. A records root named
    ``records-run<...>`` needs ``--evidence-root <workspace>/.cache/harbor/agentpod/c3-official-<name>``; such an
    evidence root needs a ``--records-root`` other than ``results/records`` and ``results/records-dryrun``. Every
    command of such a cell (``--eval-only``, ``--rerun``, ``--recover-stale``, ``--plan-only``) takes the same pair.
    The source snapshots (``c3-official/src/<commit>``, code only) and the cell locks stay shared between passes."""
    rr = Path(a.records_root).resolve() if a.records_root is not None else None
    er = Path(a.evidence_root).resolve() if getattr(a, 'evidence_root', None) is not None else None
    rr_further = rr is not None and bool(FURTHER_PASS_RECORDS_RE.fullmatch(rr.name))
    er_further = (er is not None and er.parent == C3O.resolve().parent
                  and bool(FURTHER_PASS_EVIDENCE_RE.fullmatch(er.name)))
    if rr_further and not er_further:
        return (f'--records-root {rr.name} is a further pass of the grid: it needs --evidence-root '
                f'.cache/harbor/agentpod/c3-official-<name> (letters, digits, . _ -); its evidence never goes into '
                "the first pass's tree")
    if er_further and (rr is None or rr in (RECORDS_ROOT.resolve(), RECORDS_ROOT_DRY.resolve())):
        return (f'--evidence-root {er.name} is a further pass of the grid: it needs --records-root DIR, and DIR must '
                'not be results/records or results/records-dryrun')
    return None


def check_args(a) -> None:
    if a.task not in TASKS:
        raise UsageError(f'--task must be one of the 15 C3 tasks {", ".join(TASKS)}, not {a.task!r}')
    if a.node not in ('node1', 'node2'):
        raise UsageError(f'--node must be node1 or node2, not {a.node!r}')
    if getattr(a, 'dev_only', False) and a.eval_only:
        raise UsageError('--dev-only and --eval-only are mutually exclusive')
    if getattr(a, 'recover_stale', False) and (getattr(a, 'dev_only', False) or a.eval_only or a.plan_only):
        raise UsageError('--recover-stale excludes --dev-only, --eval-only and --plan-only')
    if eval_accepted_switch(a):
        if not a.eval_only:
            raise UsageError('--eval-accepted-after-session-error needs --eval-only')
        if family(a.task) == 'D7':
            raise UsageError(f'--eval-accepted-after-session-error does not apply to {a.task}: a D7 run has no '
                             'submission and no separate evaluation (its episode is the score)')
        if not str(getattr(a, 'reason', None) or '').strip():
            raise UsageError('condition 4: --eval-accepted-after-session-error needs a non-empty --reason')
        if accept_changed(a):
            raise UsageError(f'{ACCEPT_SWITCH} does not apply with {SESSION_SWITCH} (its record is infra_error, '
                             'not a scored or invalid_submission one)')
    elif accept_changed(a):
        if not (a.eval_only and a.rerun):
            raise UsageError(f'{ACCEPT_SWITCH} is only for --eval-only --rerun')
        if not str(getattr(a, 'reason', None) or '').strip():
            raise UsageError(f'{ACCEPT_SWITCH} needs a non-empty --reason')
    elif getattr(a, 'reason', None) is not None:
        raise UsageError(f'--reason is only for --eval-accepted-after-session-error or {ACCEPT_SWITCH}')
    if is_diagnostic(a):
        if a.dry_run:
            raise UsageError('--diagnostic and --dry-run are mutually exclusive')
        if a.model_slug not in MODELS:
            raise UsageError(f'--model-slug must be one of {", ".join(MODELS)}, not {a.model_slug!r}')
        if isinstance(a.budget, bool) or not isinstance(a.budget, int) or a.budget < 1:
            raise UsageError('--diagnostic: --budget is the agent seconds, a positive integer')
        if a.records_root is None:
            raise UsageError('--diagnostic needs an explicit --records-root (never the official results/records)')
        if Path(a.records_root).resolve() == RECORDS_ROOT.resolve():
            raise UsageError(f'--diagnostic never writes into the official records root {RECORDS_ROOT}')
        if a.fake_script or a.fake_file:
            raise UsageError('--fake-script/--fake-file only with --dry-run')
    elif a.dry_run:
        if a.model_slug not in (None, DRYRUN_SLUG):
            raise UsageError(f'--dry-run takes no real --model-slug ({a.model_slug!r}); its records use '
                             f'{DRYRUN_SLUG!r}')
        if isinstance(a.budget, bool) or not isinstance(a.budget, int) or a.budget < 1:
            raise UsageError('--dry-run: --budget is the agent seconds, a positive integer')
        runs_development = not (a.eval_only or a.plan_only or getattr(a, 'recover_stale', False))
        if not a.fake_script and runs_development:
            raise UsageError('--dry-run needs --fake-script (except with --eval-only, --plan-only, --recover-stale)')
        if a.records_root is not None and Path(a.records_root).resolve() == RECORDS_ROOT.resolve():
            raise UsageError(f'--dry-run never writes into the official records root {RECORDS_ROOT}')
    else:
        if a.budget not in BUDGETS:
            raise UsageError(f'--budget must be 1800 or 3600, not {a.budget}')
        if a.model_slug not in MODELS:
            raise UsageError(f'--model-slug must be one of {", ".join(MODELS)}, not {a.model_slug!r}')
        if a.fake_script or a.fake_file:
            raise UsageError('--fake-script/--fake-file only with --dry-run')
        why = further_pass_refusal(a)
        if why:
            raise UsageError(why)
    if a.attempt is not None and a.attempt < 1:
        raise UsageError('--attempt must be >= 1')


def is_diagnostic(a) -> bool:
    return bool(getattr(a, 'diagnostic', False))


def records_root_of(a) -> Path:
    return Path(a.records_root or (RECORDS_ROOT_DRY if a.dry_run else RECORDS_ROOT))


def evidence_root_of(a) -> Path:
    default = EVIDENCE_ROOT_DRY if a.dry_run else EVIDENCE_ROOT_DIAG if is_diagnostic(a) else EVIDENCE_ROOT
    return Path(a.evidence_root or default).resolve()


def note_prefix_of(a) -> str:
    if a.dry_run:
        return dry_note_prefix(agent_seconds(a))
    return DIAGNOSTIC_NOTE_PREFIX if is_diagnostic(a) else ''


def slug_of(a) -> str:
    return DRYRUN_SLUG if a.dry_run else a.model_slug


def agent_seconds(a) -> int:
    return int(a.budget)              # dry run: the budget is the agent seconds


def fake_files_for(script: Path, explicit=()) -> list[Path]:
    """Helper files the fake script runs from /opt/caesrbench/cli/fake/ (taken from the script's
    directory), plus explicit ``--fake-file`` paths."""
    out = [Path(f).resolve() for f in explicit]
    text = Path(script).read_text()
    json.loads(text)
    for name in sorted(set(re.findall(r'/opt/caesrbench/cli/fake/([A-Za-z0-9_.-]+)', text))):
        if name in ('fake_agent.py', 'script.json') or any(p.name == name for p in out):
            continue
        cand = Path(script).resolve().parent / name
        if not cand.is_file():
            raise UsageError(f'the fake script uses {name}, not found next to it ({cand})')
        out.append(cand)
    return out


# ------------------------------------------------------------------ paths
def attempt_base(evidence_root: Path, budget: int, task: str, slug: str) -> Path:
    return Path(evidence_root) / str(budget) / task / slug


def record_path(records_root: Path, budget: int, task: str, slug: str) -> Path:
    return Path(records_root) / str(budget) / task / f'{slug}.json'


def existing_attempts(base: Path) -> list[int]:
    out = []
    if Path(base).is_dir():
        for p in Path(base).iterdir():
            m = re.fullmatch(r'attempt-(\d+)', p.name)
            if m:
                out.append(int(m.group(1)))
    return sorted(out)


def next_attempt(base: Path) -> int:
    have = existing_attempts(base)
    return (have[-1] + 1) if have else 1


def make_attempt_dir(base: Path, n: int) -> Path:
    """Create ``attempt-<n>``; never reuses an existing one (FileExistsError)."""
    Path(base).mkdir(parents=True, exist_ok=True)
    d = Path(base) / f'attempt-{n}'
    d.mkdir()
    return d


def next_eval_dir(attempt_dir: Path) -> Path:
    n = 2
    while (Path(attempt_dir) / f'eval-{n}').exists():
        n += 1
    return Path(attempt_dir) / f'eval-{n}'


def rel(path, repo: Path = REPO) -> str | None:
    if path is None:
        return None
    p = Path(path).resolve()
    try:
        return p.relative_to(Path(repo).resolve()).as_posix()
    except ValueError:
        return str(p)


# ------------------------------------------------------------------ snapshot
def resolve_commit(repo: Path, commit: str | None) -> str:
    r = subprocess.run(['git', 'rev-parse', '--verify', f'{commit or "HEAD"}^{{commit}}'], cwd=repo,
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise UsageError(f'unknown commit {commit!r}: {r.stderr.strip()[:300]}')
    return r.stdout.strip()


def ensure_snapshot(repo: Path, sha: str, snap_root: Path = SNAP_ROOT, shared: Path | None = None) -> tuple[Path, bool]:
    """``(<snap_root>/<sha>, created)``. Reused when the marker names the same commit; a
    directory without a matching marker is an error (never removed)."""
    repo, snap_root = Path(repo), Path(snap_root)
    shared = Path(shared) if shared else repo / SHARED_LINK
    snap_root.mkdir(parents=True, exist_ok=True)
    final = snap_root / sha
    with open(snap_root / f'.{sha}.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if final.exists() or final.is_symlink():
            marker = read_json(final / MARKER)
            if not isinstance(marker, dict) or marker.get('commit') != sha:
                raise SnapshotError(f'{final} exists without a marker naming {sha}; not touching it')
            return final, False
        tmp = snap_root / f'.tmp-{sha}-{os.getpid()}-{int(time.time())}'
        tmp.mkdir()
        archive = subprocess.Popen(['git', 'archive', sha, *SNAPSHOT_PATHS], cwd=repo, stdout=subprocess.PIPE)
        untar = subprocess.run(['tar', '-x', '-C', str(tmp)], stdin=archive.stdout, capture_output=True)
        archive.stdout.close()
        if archive.wait() != 0 or untar.returncode != 0:
            raise SnapshotError(f'git archive | tar failed (git {archive.returncode}, tar {untar.returncode}: '
                                f'{untar.stderr.decode(errors="replace")[:300]}); partial copy left in {tmp}')
        link = tmp / SHARED_LINK
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(shared)
        write_json_atomic(tmp / MARKER, {'commit': sha, 'created_utc': utc(), 'paths': list(SNAPSHOT_PATHS),
                                         'shared_link': f'{SHARED_LINK} -> {shared}'})
        os.rename(tmp, final)
        return final, True


# ------------------------------------------------------------------ child processes
def child_env(snapshot: Path, tmpdir: Path, base: dict | None = None) -> dict:
    env = dict(os.environ if base is None else base)
    env.pop(HANDOVER_ENV, None)          # the hand-over marker is for the command's own second stage only
    env.update(PYTHONPATH=str(Path(snapshot) / 'src'), PYTHONDONTWRITEBYTECODE='1', TMPDIR=str(tmpdir))
    return env


def dev_argv(task: str, dev_dir: Path, seconds: int, *, agent_args: list[str], python: str = sys.executable) -> list[str]:
    return [python, '-m', 'caesrbench.agentpod.run', '--task', task, *agent_args, '--seconds', str(int(seconds)),
            '--run-dir', str(dev_dir), '--order-id', ORDER_DEV]


def fake_agent_args(script: Path, files) -> list[str]:
    out = ['--agent', 'fake', '--script', str(Path(script).resolve())]
    for f in files:
        out += ['--fake-file', str(f)]
    return out


def eval_argv(task: str, submission: Path, eval_dir: Path, *, python: str = sys.executable) -> list[str]:
    return [python, '-m', 'caesrbench.agentpod.evaluate', '--task', task, '--submission', str(submission),
            '--run-dir', str(eval_dir), '--order-id', ORDER_EVAL]


def _child_setup():
    signal.signal(signal.SIGINT, signal.SIG_DFL)


class Interrupt:
    """Forwards SIGINT/SIGTERM received by this command to the running child as SIGINT (the
    child cleans up its Pods), and remembers that it happened."""

    def __init__(self):
        self.signals: list[str] = []
        self.child = None

    def install(self):
        for s in (signal.SIGINT, signal.SIGTERM):
            signal.signal(s, self._handle)

    def _handle(self, signum, frame):
        self.signals.append(signal.Signals(signum).name)
        if self.child is not None and self.child.poll() is None:
            try:
                self.child.send_signal(signal.SIGINT)
            except OSError:
                pass

    @property
    def hit(self) -> bool:
        return bool(self.signals)


def run_child(argv, *, cwd: Path, env: dict, console: Path, interrupt: Interrupt, pass_fds=()) -> int:
    """Start ``argv`` (``run`` or ``evaluate``) and wait. ``pass_fds``: the cell lock's descriptor,
    so the lock stays held while this child lives even if this command dies (the child's own
    children do not get it: everything it starts uses ``close_fds=True``)."""
    with open(console, 'ab') as out:
        proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdout=out, stderr=subprocess.STDOUT,
                                preexec_fn=_child_setup, start_new_session=True, pass_fds=tuple(pass_fds))
        interrupt.child = proc
        try:
            while True:
                try:
                    return proc.wait()
                except InterruptedError:
                    continue
        finally:
            interrupt.child = None


# ------------------------------------------------------------------ hand-over (module docstring)
HANDOVER_FILE = 'src/caesrbench/agentpod/tasks/c3_official.py'


class HandoverUnsupported(Exception):
    """The snapshot's own c3_official.py cannot act as the second stage (it predates the hand-over)."""


class HandedOver:
    """``execute``'s record slot when the first stage handed over (only a test double returns)."""


HANDED = HandedOver()


def handover_supported(snap: Path) -> bool:
    f = Path(snap) / HANDOVER_FILE
    return f.is_file() and not f.is_symlink() and HANDOVER_ENV.encode() in f.read_bytes()


def snapshot_commit(snap: Path) -> str | None:
    m = read_json(Path(snap) / MARKER)
    return m.get('commit') if isinstance(m, dict) else None


def predates_message(snap: Path, sha: str) -> str:
    return (f'the snapshot {snap} (commit {sha}) predates the self-hand-over of c3_official (no {HANDOVER_ENV} in '
            f'its c3_official.py); use a later commit')


def handover_marker(*, root: Path, snap: dict, lock_fd: int, lock: Path) -> dict:
    """``snap``: ``{'commit', 'dir', 'created', 'seconds'}`` as the first stage got it."""
    return {'v': HANDOVER_VERSION, 'pid': os.getpid(), 'root': str(Path(root).resolve()),
            'snapshot': str(Path(snap['dir']).resolve()), 'commit': snap['commit'],
            'created': bool(snap.get('created')), 'seconds': snap.get('seconds'), 'lock': str(lock),
            'lock_fd': int(lock_fd), 'first_stage': str(Path(__file__).resolve())}


def exec_handover(argv: list, *, root: Path, snap: dict, lock_fd: int, lock: Path):
    """Replace this process by the snapshot's copy of the command (does not return). The pid, the
    standard streams and the open cell-lock file description stay the same; no process is added
    between the caller and the run/evaluate children."""
    d = Path(snap['dir']).resolve()
    if not handover_supported(d):
        raise HandoverUnsupported(predates_message(d, snap['commit']))
    marker = handover_marker(root=root, snap=snap, lock_fd=lock_fd, lock=lock)
    env = dict(os.environ)
    env.update({'PYTHONPATH': str(d / 'src'), 'PYTHONDONTWRITEBYTECODE': '1', HANDOVER_ENV: json.dumps(marker)})
    os.set_inheritable(lock_fd, True)
    sys.stdout.flush()
    sys.stderr.flush()
    os.execve(sys.executable, [sys.executable, '-B', '-m', MODULE, *argv], env)


def adopt_lock(marker: dict, lock: Path) -> int:
    """Second stage: the lock descriptor of the marker, checked to be this process's, open on this
    cell's lock file and holding its exclusive lock (LOCK_EX again on the same open file
    description cannot block), and the snapshot to be the marker's commit."""
    if marker.get('v') != HANDOVER_VERSION:
        raise UsageError(f'hand-over marker version {marker.get("v")!r}, expected {HANDOVER_VERSION}')
    if marker.get('pid') != os.getpid():
        raise UsageError(f'hand-over marker of pid {marker.get("pid")}, not of this process ({os.getpid()})')
    if Path(marker.get('lock') or '') != Path(lock):
        raise UsageError(f'hand-over marker names lock {marker.get("lock")!r}, this cell is {lock}')
    got = snapshot_commit(Path(marker.get('snapshot') or ''))
    if got is None or got != marker.get('commit'):
        raise UsageError(f'hand-over snapshot {marker.get("snapshot")!r} is of commit {got!r}, the marker names '
                         f'{marker.get("commit")!r}')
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


def command_origin(*, repo: Path, marker: dict | None = None, why: str | None = None) -> dict:
    """``official.json`` ``command``: where the command itself (not its children) ran."""
    if marker:
        return {'from': 'snapshot', 'handover': True, 'commit': marker['commit'],
                'snapshot': rel(Path(marker['snapshot']), repo), 'snapshot_created': bool(marker.get('created')),
                'first_stage': rel(Path(marker.get('first_stage') or ''), repo) if marker.get('first_stage') else None}
    out = {'from': 'work tree' if why else 'in-process', 'handover': False, 'module': rel(Path(__file__), repo)}
    if why:
        out['why'] = why
    return out


def command_sentence(cmd: dict | None, sha: str) -> str:
    """The note sentence on where the command itself ran ('' for library calls: no command line)."""
    cmd = cmd or {}
    if cmd.get('from') == 'snapshot':
        if cmd.get('commit') == sha:
            return f'the command itself ran from the snapshot of commit {sha}, the same as its children'
        return f'the command itself ran from the snapshot of commit {cmd.get("commit")}, its children from {sha}'
    if cmd.get('from') == 'work tree':
        return f'the command itself ran from the work tree ({cmd.get("module")}: {cmd.get("why")})'
    return ''


# ------------------------------------------------------------------ verdicts
def session_started(dev_dir: Path) -> bool:
    try:
        with open(Path(dev_dir) / 'events.jsonl') as fh:
            for line in fh:
                try:
                    if json.loads(line).get('event') == 'session_start':
                        return True
                except ValueError:
                    continue
    except OSError:
        pass
    return False


def dev_facts(dev_dir: Path, budget: int) -> dict:
    """Record fields taken from the development run (whatever exists)."""
    run = read_json(Path(dev_dir) / 'run.json')
    run = run if isinstance(run, dict) else {}
    info = run.get('agent_info') or {}
    session = run.get('session') or {}
    frac = session.get('budget_used_fraction')
    if frac is None and session.get('wall_seconds') is not None and budget:
        frac = round(min(1.0, float(session['wall_seconds']) / float(budget)), 4)
    return {'model_id': info.get('model'), 'cli': info.get('cli') or run.get('agent'),
            'cli_version': info.get('cli_version'), 'budget_used_fraction': frac,
            'ended_by': session.get('ended_by')}


def classify_dev(dev_dir: Path) -> tuple[bool, str]:
    """``(go_on, note)``: the development run is usable iff ``run.json`` says ``ok``."""
    run = read_json(Path(dev_dir) / 'run.json')
    started = session_started(dev_dir)
    clock = ('session clock had started (model budget may have been spent)' if started
             else 'session clock had not started (no model budget spent)')
    if not isinstance(run, dict):
        return False, f'development run.json missing or unreadable; {clock}'
    if run.get('ok') is not True:
        why = run.get('error') or run.get('failure') or (run.get('session') or {}).get('error') or 'ok is not true'
        return False, f'development failed: {str(why)[:400]}; {clock}'
    note = []
    if run.get('cleanup_all_gone') is not True:
        note.append(f'development cleanup_all_gone={run.get("cleanup_all_gone")}')
    return True, '; '.join(note)


# ------------------------------------------------------------------ agent container OOM-killed
# The agent's own processes used up the container's memory and the container was
# killed (direct evidence: the cluster's ``OOMKilled``) -> the session ends there, the last accepted
# submission is evaluated (D8/D9), or the episode is scored from the simulator-side state (D7); no
# accepted submission -> invalid_submission; not a facility error, no rerun. Every other end of the
# agent Pod (deleted, evicted, node failure, another container reason, inconsistent evidence) stays
# infra_error. Evidence: ``result.json`` ``agent_pod_end`` decides; ``agent_pod_end.json``
# must exist and be equal to it.
POD_TERMINATED = 'agent_pod_terminated'
OOM_REASON = 'OOMKilled'
POD_END_FILE = 'agent_pod_end.json'
OOM_HEAD = 'session ended early: agent container was OOM-killed'
OOM_TERMINATE_REASON = 'stage_timeout'      # D7: the episode is ended as at the deadline


def pod_end_facts(ape) -> str:
    """``gone=..., phase=..., container reason=..., exitCode=...`` of an ``agent_pod_end`` record."""
    ape = ape if isinstance(ape, dict) else {}
    cont = ape.get('container') if isinstance(ape.get('container'), dict) else {}
    term = cont.get('terminated') if isinstance(cont.get('terminated'), dict) else {}
    return (f'gone={ape.get("gone")!r}, phase={ape.get("phase")!r}, container reason={term.get("reason")!r}, '
            f'exitCode={term.get("exitCode")!r}')


def agent_oom_evidence(dev_dir: Path) -> dict:
    """The recognition of an OOM-killed agent container, from ``result.json`` and ``agent_pod_end.json`` only (it is
    also used by the D7 companion while ``run.json`` is not written yet). ``kind``: ``none`` (the session
    did not end with ``exit_reason == 'agent_pod_terminated'``), ``oom`` (``agent_pod_end.gone`` is
    False and ``agent_pod_end.container.terminated.reason == 'OOMKilled'``, ``agent_pod_end.json``
    present and equal) or ``other`` (``why`` says what is missing). Also ``facts`` (:func:`pod_end_facts`),
    ``agent_pod_end``, ``development_error`` and ``budget_used_fraction`` (None when not recorded)."""
    dev_dir = Path(dev_dir)
    result = read_json(dev_dir / 'result.json')
    out = {'kind': 'none', 'why': '', 'facts': '', 'agent_pod_end': None, 'development_error': None,
           'budget_used_fraction': None}
    if not isinstance(result, dict) or result.get('exit_reason') != POD_TERMINATED:
        return out
    ape = result.get('agent_pod_end')
    frac = result.get('budget_used_fraction')
    out.update(kind='other', agent_pod_end=ape if isinstance(ape, dict) else None, facts=pod_end_facts(ape),
               development_error=result.get('error'), budget_used_fraction=frac if _num(frac) else None)
    if not isinstance(ape, dict):
        out['why'] = 'result.json has no agent_pod_end record'
        return out
    saved = read_json(dev_dir / POD_END_FILE)
    if not isinstance(saved, dict):
        out['why'] = f'{POD_END_FILE} missing or unreadable'
        return out
    if saved != ape:
        out['why'] = f'{POD_END_FILE} differs from result.json agent_pod_end'
        return out
    if ape.get('gone') is not False:
        out['why'] = 'the agent Pod was gone, its container state could not be read'
        return out
    cont = ape.get('container') if isinstance(ape.get('container'), dict) else {}
    term = cont.get('terminated') if isinstance(cont.get('terminated'), dict) else {}
    if term.get('reason') != OOM_REASON:
        out['why'] = f'the agent container did not end with reason {OOM_REASON}'
        return out
    out.update(kind='oom', why='')
    return out


def agent_pod_end_verdict(dev_dir: Path) -> dict:
    """:func:`agent_oom_evidence` plus the development ``run.json``: an OOM kill counts only when
    ``run.json`` exists and has no ``error`` and no ``failure`` of its own (a runner exception or
    ``secret_in_evidence`` stays ``other``). ``note`` (``other`` only): the sentence for the record."""
    v = agent_oom_evidence(dev_dir)
    if v['kind'] == 'oom':
        run = read_json(Path(dev_dir) / 'run.json')
        if not isinstance(run, dict):
            v.update(kind='other', why='run.json missing or unreadable')
        elif run.get('error') or run.get('failure'):
            v.update(kind='other', why=f'run.json has error {str(run.get("error"))[:200]!r} and failure '
                                       f'{run.get("failure")!r}')
        if v['budget_used_fraction'] is None and isinstance(run, dict):
            frac = (run.get('session') or {}).get('budget_used_fraction')
            v['budget_used_fraction'] = frac if _num(frac) else None
    v['note'] = (f'agent Pod terminated, not counted as an OOM kill of the agent container ({v["why"]}): '
                 f'{v["facts"]}' if v['kind'] == 'other' else '')
    return v


def last_accepted_n(dev_dir: Path) -> int | None:
    """The highest ``n`` listed accepted in ``result.json`` ``submissions`` (None: none accepted)."""
    result = read_json(Path(dev_dir) / 'result.json')
    subs = result.get('submissions') if isinstance(result, dict) else None
    ns = [s.get('n') for s in subs or [] if isinstance(s, dict) and s.get('accepted') is True
          and type(s.get('n')) is int]
    return max(ns) if ns else None


def oom_sentence(v: dict, fam: str, stage: str, n: int | None = None) -> str:
    """The note sentence of an OOM-killed session. ``stage``: ``evaluated``, ``pending`` (--dev-only),
    ``not_evaluated`` (stopped before the evaluation) or ``no_submission``. The budget part is left out
    when the evidence has no fraction."""
    frac = v.get('budget_used_fraction')
    pct = f'; budget used {frac * 100:.1f}%' if _num(frac) else ''
    if stage == 'no_submission':
        return f'{OOM_HEAD} before any submission was accepted{pct}'
    if fam == 'D7':
        tail = {'evaluated': 'scored from the simulator-side episode state at that moment',
                'pending': 'to be scored from the simulator-side episode state at that moment (evaluation pending)'
                }.get(stage, 'not scored')
    else:
        tail = {'evaluated': f'evaluated submission #{n}, the last accepted',
                'pending': f'submission #{n}, the last accepted, evaluation pending'
                }.get(stage, f'submission #{n}, the last accepted, not evaluated')
    return f'{OOM_HEAD}{pct}; {tail}'


def d7_oom_episode(dev_dir: Path) -> str:
    """D7 after an OOM kill: '' when the companion ended the episode as at the deadline (``__terminate``
    with :data:`OOM_TERMINATE_REASON` answered ok) or the world had ended before; otherwise why not."""
    online = read_json(Path(dev_dir) / 'online_result.json')
    if not isinstance(online, dict):
        return 'online_result.json missing or unreadable'
    term = online.get('terminate') if isinstance(online.get('terminate'), dict) else {}
    if term.get('sent') is not True:
        return ''
    if term.get('reason') != OOM_TERMINATE_REASON or term.get('ok') is not True:
        return (f'the simulator companion did not end the episode as at the deadline (terminate reason '
                f'{term.get("reason")!r}, ok {term.get("ok")!r})')
    return ''


def final_submission(dev_dir: Path) -> tuple[str, Path | None, str]:
    """``(kind, path, note)`` with kind ``ok`` (path = the accepted final submission),
    ``none`` (no accepted final submission) or ``inconsistent``."""
    dev_dir = Path(dev_dir)
    summary = read_json(dev_dir / 'summary.json')
    result = read_json(dev_dir / 'result.json')
    if not isinstance(summary, dict) or not isinstance(result, dict):
        return 'inconsistent', None, 'summary.json or result.json missing or unreadable'
    final = summary.get('final')
    if final != result.get('final'):
        return 'inconsistent', None, f'summary final {final} differs from result final {result.get("final")}'
    if not final:
        return 'none', None, 'the session ended without any final submission'
    try:
        n, source = int(final['n']), str(final['source'])
    except (KeyError, TypeError, ValueError):
        return 'inconsistent', None, f'final is malformed: {final}'
    attempt = next((a for a in result.get('attempts') or [] if a.get('n') == n), None)
    if attempt is None:
        return 'inconsistent', None, f'final submission #{n} is not among the attempts'
    if attempt.get('valid') is not True:
        return 'none', None, (f'final submission #{n} ({source}) was not accepted: '
                              f'{str(attempt.get("reason"))[:300]}')
    name = f'submissions/{n:02d}-{source}'
    path = dev_dir / name
    if attempt.get('path') != name or not path.is_dir() or path.is_symlink():
        return 'inconsistent', None, f'accepted final submission #{n} not found at {name} (attempt path {attempt.get("path")})'
    return 'ok', path, f'final submission #{n} ({source})'


def check_unavailable(dev_dir: Path) -> bool:
    """``result.json`` ``submission_check_unavailable`` is true -- the final submission
    is not an accepted one and was refused because the submit-time check (Python syntax gate or
    submission check hook) itself could not be run. Such a run is ``infra_error``."""
    result = read_json(Path(dev_dir) / 'result.json')
    return isinstance(result, dict) and result.get('submission_check_unavailable') is True


def check_unavailable_note(dev_dir: Path) -> str:
    """The note for :func:`check_unavailable`: which check could not be run and why."""
    result = read_json(Path(dev_dir) / 'result.json')
    result = result if isinstance(result, dict) else {}
    final = result.get('final') or {}
    attempt = next((a for a in result.get('attempts') or [] if isinstance(a, dict)
                    and isinstance(final, dict) and a.get('n') == final.get('n')), {})
    parts = []
    syntax = attempt.get('syntax_check') if isinstance(attempt.get('syntax_check'), dict) else {}
    if syntax.get('status') == 'error':
        parts.append(f'Python syntax check: {str(syntax.get("error") or "no reason recorded")[:300]}')
    for c in attempt.get('submission_check') or []:
        if isinstance(c, dict) and c.get('status') == 'error':
            parts.append(f'submission check {c.get("name")}: {str(c.get("error") or "no reason recorded")[:300]}')
    if not parts:
        reason = str((result.get('submission') or {}).get('reason') or attempt.get('reason') or '')[:300]
        parts.append(reason or 'no reason recorded')
    return ('no accepted submission: the submission check itself could not be run, not a problem of the '
            'submission (' + '; '.join(parts) + ')')


# ------------------------------------------------------------------ --eval-accepted-after-session-error
# A development session that ended with an error because
# the agent's own container stopped responding or ended (after a submission was accepted) is the
# agent's doing; the last accepted submission is evaluated and the score recorded with a note, no new
# attempt. Same switch, conditions and file names as c1_official (implemented here, not imported).
SESSION_ERROR_MARKER = 'EVAL_AFTER_SESSION_ERROR.json'
SESSION_ERROR_SAVED = 'record_before_eval_after_session_error.json'
SESSION_SWITCH = '--eval-accepted-after-session-error'
# Names the common code uses for "the agent Pod/container was terminated"; extend here.
AGENT_POD_TERMINATED = ('agent_pod_terminated',)
# The controller's poll of the agent container timed out (the container no longer answers).
POLL_TIMEOUT_ERROR = re.compile(r'^StepTimeout: container command \(poll\) did not finish within \d+(\.\d+)? s$')
SESSION_SENTENCE_HEAD = 'session ended early: agent container ended ('
SESSION_ERROR_TEXT_MAX = 300    # the development error text in the note sentence is clipped to this


def eval_accepted_switch(a) -> bool:
    return bool(getattr(a, 'eval_accepted_after_session_error', False))


def eval_accepted_supported(snap: Path) -> bool:
    """The snapshot's own c3_official.py knows the switch (its second stage can parse it)."""
    f = Path(snap) / HANDOVER_FILE
    return f.is_file() and not f.is_symlink() and SESSION_SWITCH.encode() in f.read_bytes()


def agent_container_ended(result) -> str | None:
    """The development error text when ``result`` (a development ``result.json``) says the session ended
    because the agent container stopped answering or was ended, else None. Two accepted shapes (as
    c1_official): (1) ``exit_reason == 'error'`` and ``error`` matches :data:`POLL_TIMEOUT_ERROR`;
    (2) any of ``exit_reason``, ``ended_by``, ``early_exit_reason``, ``failure`` is a name of
    :data:`AGENT_POD_TERMINATED`, or ``error`` starts with one."""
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


def _eval_dir_names(adir: Path) -> list:
    return sorted(p.name for p in Path(adir).iterdir()
                  if p.is_dir() and not p.is_symlink() and re.fullmatch(r'eval(-\d+)?', p.name))


def session_error_checks(rpath: Path, old, adir: Path, n, last, reason, *, lock_held: bool,
                         repo: Path = REPO) -> tuple[dict | None, str]:
    """Conditions 1-4 of ``--eval-accepted-after-session-error`` (read only). Returns ``(info, '')`` or
    ``(None, 'condition <id>: <what was found>')``."""
    from caesrbench.agentpod.session import tree_manifest
    adir = Path(adir)
    dev = adir / 'dev'
    saved, marker = adir / SESSION_ERROR_SAVED, adir / SESSION_ERROR_MARKER
    retry = saved.is_file() and marker.is_file()      # an evaluation of this switch failed before; it is retried
    old = old if isinstance(old, dict) else {}
    checks: dict = {}
    # 1a record
    status, eval_dir = old.get('status'), old.get('eval_dir') or ''
    checks['1a'] = {'record': rel(rpath, repo), 'status': status, 'record_attempt': old.get('attempt'), 'attempt': n,
                    'last_attempt': last, 'eval_dir': eval_dir, 'retry_after_failed_override_evaluation': retry}
    if not Path(rpath).is_file():
        return None, f'condition 1a: no record at {rpath}'
    allowed = ('infra_error', 'error') if (retry and eval_dir) else ('infra_error',)
    if status not in allowed or old.get('attempt') != n or n != last:
        return None, (f'condition 1a: record {rpath} has status {status!r} and attempt {old.get("attempt")!r}, '
                      f'the attempt evaluated is {n!r}; needed {" or ".join(allowed)} of the last attempt ({last})')
    if eval_dir and not retry:
        return None, (f'condition 1a: record {rpath} has eval_dir {eval_dir!r}: that is a failed evaluation, '
                      'use plain --eval-only')
    # 1b evaluation directories
    names = _eval_dir_names(adir)
    checks['1b'] = {'eval_dirs': names}
    if names and not retry:
        return None, f'condition 1b: {adir} already has evaluation directories {names}'
    # 1c development files
    run, result = read_json(dev / 'run.json'), read_json(dev / 'result.json')
    checks['1c'] = {'run_json': isinstance(run, dict), 'result_json': isinstance(result, dict),
                    'cleanup_all_gone': run.get('cleanup_all_gone') if isinstance(run, dict) else None}
    if not isinstance(run, dict) or not isinstance(result, dict):
        return None, f'condition 1c: dev/run.json or dev/result.json missing or unreadable in {adir}'
    if run.get('cleanup_all_gone') is not True:
        return None, f'condition 1c: dev/run.json cleanup_all_gone is {run.get("cleanup_all_gone")!r}, not true'
    # 1d no live process of the attempt: the cell lock (inherited by every run/evaluate child) is ours
    checks['1d'] = {'cell_lock_held_by_this_command': bool(lock_held)}
    if not lock_held:
        return None, 'condition 1d: this command does not hold the cell lock'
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
    # 2b accepted entry, and the last accepted one
    subs = [s for s in (result.get('submissions') or []) if isinstance(s, dict)]
    entry = next((s for s in subs if s.get('n') == fn), None)
    sha = (entry or {}).get('sha256')
    later = sorted(s.get('n') for s in subs if s.get('accepted') is True and isinstance(s.get('n'), int)
                   and s.get('n') > fn)
    checks['2b'] = {'n': fn, 'accepted': (entry or {}).get('accepted'), 'sha256': sha, 'later_accepted': later}
    if entry is None or entry.get('accepted') is not True or not (isinstance(sha, str) and sha):
        return None, f'condition 2b: submission #{fn} in result.json is {entry!r}; needed accepted true and a sha256'
    if later:
        return None, f'condition 2b: submission #{fn} is final but later submissions {later} were accepted'
    # 2d pruned copies
    if (adir / 'PRUNED.json').exists():
        checks['2d'] = {'pruned': True}
        return None, (f'condition 2d: {adir / "PRUNED.json"} exists (local submission copies were removed by '
                      'the backup): restore the copy from the backup (HF) first')
    # 2c kept copy
    kind, copy, snote = final_submission(dev)
    checks['2c'] = {'kind': kind, 'final_copy': rel(copy, repo) if copy else None, 'note': snote}
    if kind != 'ok' or copy is None:
        return None, f'condition 2c: no usable kept copy of submission #{fn} under {dev / "submissions"} ({snote})'
    # 2d digest
    digest = tree_manifest(copy)[0]
    listed_file = copy.parent / f'{copy.name}.files.json'
    listed = read_json(listed_file) if listed_file.is_file() else None
    listed_sha = listed.get('sha256') if isinstance(listed, dict) else None
    checks['2d'] = {'recomputed_sha256': digest, 'registered_sha256': sha,
                    'files_json': listed_file.name if listed_file.is_file() else None, 'files_json_sha256': listed_sha}
    if digest != sha or (listed_file.is_file() and listed_sha != digest):
        return None, (f'condition 2d: digest of {copy} is {digest}; result.json has {sha}'
                      + (f', {listed_file.name} has {listed_sha!r}' if listed_file.is_file() else ''))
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
    frac = result.get('budget_used_fraction')
    if not _num(frac):
        frac = (run.get('session') or {}).get('budget_used_fraction')
    return {'final_n': fn, 'final_sha256': sha, 'final_copy': copy, 'development_error': err,
            'budget_used_fraction': frac if _num(frac) else None, 'checks': checks, 'retry': retry}, ''


def session_error_refusal(why: str) -> str:
    return f'{SESSION_SWITCH} refused, {why}; nothing done'


def save_before_session_error_eval(rpath: Path, adir: Path, info: dict, reason: str, repo: Path = REPO) -> dict:
    """The record as it was (byte copy, only the first time) and the marker file; returns the marker."""
    import hashlib
    data = Path(rpath).read_bytes()
    saved, marker = Path(adir) / SESSION_ERROR_SAVED, Path(adir) / SESSION_ERROR_MARKER
    if not saved.exists():
        tmp = saved.with_name(f'.{saved.name}.tmp-{os.getpid()}')
        with open(tmp, 'wb') as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, saved)
    previous = read_json(marker) if marker.is_file() else None
    out = {'utc': utc(), 'reason': reason, 'previous_record_sha256': hashlib.sha256(saved.read_bytes()).hexdigest(),
           'previous_record_file': saved.name, 'final_n': info['final_n'], 'final_sha256': info['final_sha256'],
           'final_copy': rel(info['final_copy'], repo), 'development_error': info['development_error'],
           'budget_used_fraction': info['budget_used_fraction'], 'checks': info['checks']}
    if previous is not None:            # a retry after a failed override evaluation keeps the earlier marker
        out['replaced_record_sha256'] = hashlib.sha256(data).hexdigest()
        out['earlier'] = previous
    write_json_atomic(marker, out)
    return out


def session_error_sentence(info: dict, reason: str) -> str:
    frac = info.get('budget_used_fraction')
    pct = f'{frac * 100:.1f}%' if _num(frac) else 'unknown'
    reason = ' '.join(str(reason).split())
    err = ' '.join(str(info.get('development_error') or '').split())
    if len(err) > SESSION_ERROR_TEXT_MAX:
        err = err[:SESSION_ERROR_TEXT_MAX - 4] + ' ...'
    return (f'{SESSION_SENTENCE_HEAD}{err}); budget used {pct}; evaluated submission #{info["final_n"]}, '
            f'the last accepted; {reason}')


# ------------------------------------------------------------------ re-evaluation guard
# A settled record (scored, invalid_submission) is never changed silently by a later --eval-only.
SETTLED = REFUSE_WITHOUT_RERUN
ACCEPT_SWITCH = '--accept-changed-result'
PRUNED_FILE = 'PRUNED.json'
REPLACED_RECORD = 'replaced-record.json'
SCORE_TOLERANCE = 1e-9


def accept_changed(a) -> bool:
    return bool(getattr(a, 'accept_changed_result', False))


def rerun_guard_supported(snap: Path) -> bool:
    """The snapshot's own c3_official.py has the re-evaluation guard (and parses its switch)."""
    f = Path(snap) / HANDOVER_FILE
    return f.is_file() and not f.is_symlink() and ACCEPT_SWITCH.encode() in f.read_bytes()


def guarded_eval_rerun(a, old) -> bool:
    """``--eval-only --rerun`` (not the session switch) on a settled record, or with the accept switch."""
    if not (a.eval_only and a.rerun) or eval_accepted_switch(a):
        return False
    return accept_changed(a) or (isinstance(old, dict) and old.get('status') in SETTLED)


def pruned_copy_refusal(task: str, adir: Path) -> str | None:
    """A: why ``--eval-only`` of a D8/D9 attempt must not start because the
    backup removed the local copy of the final submission (``PRUNED.json`` present, the copy
    ``dev/submissions/<NN>-<source>`` named by ``summary.json`` ``final`` missing); None otherwise. D7
    attempts are never pruned of anything they need; a restored copy is not refused."""
    if family(task) == 'D7':
        return None
    adir = Path(adir)
    if not (adir / PRUNED_FILE).exists():
        return None
    summary = read_json(adir / 'dev' / 'summary.json')
    final = summary.get('final') if isinstance(summary, dict) else None
    try:
        name = f'submissions/{int(final["n"]):02d}-{str(final["source"])}'
    except (KeyError, TypeError, ValueError):
        return None                 # no final submission named: there is no copy to look for
    if (adir / 'dev' / name).is_dir():
        return None
    return (f'{adir / PRUNED_FILE} exists and dev/{name} is not there: the local submission copies were '
            f'removed by the backup; restore this attempt from the backup (HF) first, then evaluate it again; '
            f'nothing done')


def _pruned_check_before_lock(a) -> None:
    """A, in the first stage before the lock, the snapshot or any write (raises :class:`UsageError`)."""
    if not a.eval_only or eval_accepted_switch(a) or getattr(a, 'plan_only', False):
        return
    rpath = record_path(records_root_of(a), a.budget, a.task, slug_of(a))
    old = read_json(rpath)
    if refusal_reason(a, old.get('status') if isinstance(old, dict) else None, rpath, old):
        return                      # refused by the record (exit 3) as before
    base = attempt_base(evidence_root_of(a), a.budget, a.task, slug_of(a))
    have = existing_attempts(base)
    n = a.attempt if a.attempt is not None else (have[-1] if have else None)
    if n is None or n not in have:
        return                      # MissingAttempt later (exit 6) as before
    why = pruned_copy_refusal(a.task, base / f'attempt-{n}')
    if why:
        raise UsageError(why)


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    path = Path(path)
    tmp = path.with_name(f'.{path.name}.tmp-{os.getpid()}')
    with open(tmp, 'wb') as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def save_record_before(rpath: Path, target: Path) -> tuple[bytes, dict | None]:
    """Byte copy of the record at ``target`` (B: ``record-before-<eval tag>.json``; C:
    ``replaced-record.json``). An existing ``target`` with other bytes is refused (UsageError);
    with the same bytes it is kept. Returns the bytes and the parsed record."""
    data = Path(rpath).read_bytes()
    target = Path(target)
    if target.exists():
        if target.is_symlink() or not target.is_file() or target.read_bytes() != data:
            raise UsageError(f'{target} exists with other content than the record {rpath}; nothing done')
    else:
        _write_bytes_atomic(target, data)
    try:
        parsed = json.loads(data)
    except ValueError:
        parsed = None
    return data, parsed if isinstance(parsed, dict) else None


def _close(x, y) -> bool:
    if x is None or y is None:
        return x is None and y is None
    return _num(x) and _num(y) and abs(x - y) <= SCORE_TOLERANCE


def same_result(old: dict, status, score, rule_score) -> bool:
    """B: the new ``(status, score)`` (and ``rule_score`` for invalid_submission) equals the old record's."""
    if old.get('status') != status:
        return False
    if status == 'scored' and not _close(old.get('score'), score):
        return False
    if status == 'invalid_submission' and not _close(old.get('rule_score'), rule_score):
        return False
    return True


def _score_text(x) -> str:
    return json.dumps(x)


def _num(x) -> bool:
    return type(x) in (int, float) and math.isfinite(x)


REPLAY_HELPER_FAILED = 'RuntimeError: replay helper failed (rc='


def invalid_cause_name(tag: str) -> str:
    """The attempt-directory file of an agent-caused invalid evaluation (``eval`` -> ``invalid_cause.json``,
    ``eval-2`` -> ``invalid_cause-eval-2.json``)."""
    return 'invalid_cause.json' if tag == 'eval' else f'invalid_cause-{tag}.json'


def d8_replay_cause(task: str, ev: dict, eval_dir) -> tuple[dict | None, str]:
    """D8: ``(cause, undetermined note)``. ``cause`` (:func:`c3_invalid.classify_invalid`)
    only when the replay itself ran and failed in the replay helper (``evaluation.json`` error from
    ``evaluate_c3_replay.py:252``, ``helper.json`` with rc 1 = an uncaught exception in the helper) and
    the helper's stderr carries the task's numerical-guard line without a timeout or kill sign. The
    note (for a facility-side result) names the helper's last exception line."""
    err = ev.get('error')
    if eval_dir is None or not isinstance(err, str) or not err.startswith(REPLAY_HELPER_FAILED):
        return None, ''
    helper = read_json(Path(eval_dir) / 'helper.json')
    if not isinstance(helper, dict):
        return None, f'{c3_invalid.UNDETERMINED}helper.json missing; {err[:200]}'
    rc, stderr = helper.get('rc'), helper.get('stderr') if isinstance(helper.get('stderr'), str) else ''
    seen = f'{c3_invalid.UNDETERMINED}replay helper rc={rc}: {c3_invalid.last_exception_line(stderr)[:200]}'
    if type(rc) is not int or rc != 1:
        return None, seen
    cause = c3_invalid.classify_invalid('D8', task, stage=c3_invalid.STAGE_D8, text=stderr + '\n' + err,
                                        fields={'rc': rc})
    return cause, ('' if cause else seen)


AUDIT_MAX_BYTES = 64 * 1024 * 1024     # the collection bound of world-audit.json (c3_policy_eval._collect)


def d9_step_failed(case_dir) -> dict | None:
    """The ``step_failed`` entry of a D9 case's ``simulator/world-audit.json`` (written by the
    ``sim_overlays/D9`` overlay of ``d9_gateway.py``), only when it is the
    audit's last entry (the driver stops at the first simulator failure); None otherwise (no
    overlay, older evidence, file missing, too large or unreadable)."""
    if case_dir is None:
        return None
    path = Path(case_dir) / 'simulator' / 'world-audit.json'
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > AUDIT_MAX_BYTES:
            return None
    except OSError:
        return None
    doc = read_json(path)
    audit = doc.get('audit') if isinstance(doc, dict) else None
    if not isinstance(audit, list) or not audit:
        return None
    last = audit[-1]
    if not isinstance(last, dict) or last.get('op') != 'step_failed':
        return None
    typ, err = last.get('error_type'), last.get('error')
    if not isinstance(typ, str) or not isinstance(err, str) or '\n' in typ:
        return None
    return last


def d9_case_cause(task: str, case: str, r: dict, eval_dir) -> tuple[dict | None, str]:
    """D9: ``(cause, seen)`` for one decisive ``infrastructure_error`` case.
    ``cause`` (:func:`c3_invalid.classify_invalid`) when the driver ended the case on a simulator
    failure and the case's audit ends with a ``step_failed`` entry whose ``<error_type>: <error>``
    is the task's numerical guard; ``seen``: the text shown in an undetermined note ('' when none)."""
    text = str((r.get('check') or {}).get('error') or r.get('error') or '')
    entry = d9_step_failed(Path(eval_dir) / 'cases' / case) if eval_dir is not None else None
    if entry is None:
        return None, (f'{case}: {text[:200]}' if text.startswith('SimulatorFailure') else '')
    line = f'{entry["error_type"]}: {entry["error"]}'
    cause = (c3_invalid.classify_invalid('D9', task, stage=f'case:{case}', text=line)
             if text.startswith('SimulatorFailure') else None)
    return cause, ('' if cause else f'{case}: step_failed at tick {entry.get("tick")}: {line[:200]}')


def _overlay_sets(ev) -> list:
    if not isinstance(ev, dict) or not isinstance(ev.get('sets'), list):
        return []
    return [(s.get('set'), s.get('version')) for s in ev['sets']
            if isinstance(s, dict) and isinstance(s.get('set'), str) and isinstance(s.get('version'), str)]


def sim_overlay_facts(dev_dir, eval_dir=None) -> dict:
    """the simulator source overlay sets the run's own evidence says were
    applied: development (``run.json`` ``companions.*.sim_overlay``) and D9 evaluation
    (``evaluation.json`` ``sim_overlay``, per case). ``{'development': [...], 'evaluation': {case:
    [...]}, 'sets': [[set, version], ...] (first-seen order), 'note': 'sim overlay: D9@r1'}``;
    ``sets`` empty and ``note`` '' when none was applied."""
    dev, evl = [], {}
    run = read_json(Path(dev_dir) / 'run.json') if dev_dir is not None else None
    for comp in ((run or {}).get('companions') or {}).values() if isinstance(run, dict) else ():
        if isinstance(comp, dict):
            dev.extend(x for x in _overlay_sets(comp.get('sim_overlay')) if x not in dev)
    ev = read_json(Path(eval_dir) / 'evaluation.json') if eval_dir is not None else None
    per_case = ev.get('sim_overlay') if isinstance(ev, dict) else None
    if isinstance(per_case, dict):
        for case, doc in per_case.items():
            evl[str(case)] = _overlay_sets(doc)
    sets = list(dev)
    for rows in evl.values():
        sets.extend(x for x in rows if x not in sets)
    return {'development': [list(x) for x in dev], 'evaluation': {c: [list(x) for x in r] for c, r in evl.items()},
            'sets': [list(x) for x in sets],
            # same sentence as c3_sim_overlay.note_of (not imported: the command may evaluate an older snapshot)
            'note': ('sim overlay: ' + ', '.join(f'{s}@{v}' for s, v in sets)) if sets else ''}


def d7_episode_cause(task: str, ev: dict) -> tuple[dict | None, str | None]:
    """D7: ``(cause, undetermined note)`` for an invalid episode that passed the
    identity checks (``world_validity`` written by ``OnlineResultCheck.evaluate``); ``(None, None)``
    when the episode is not an invalid one. A also needs the evaluation's own ``agent_invalid``
    verdict and no other re-check problem."""
    from caesrbench.agentpod.tasks.c3_online import validity_text
    wv = ev.get('world_validity')
    if not isinstance(wv, dict) or ev.get('status') not in ('agent_invalid', 'infrastructure_error'):
        return None, None
    other = [p for p in ev.get('problems') or [] if not str(p).startswith('valid is ')]
    cause = c3_invalid.classify_invalid('D7', task, stage=c3_invalid.STAGE_D7, fields=wv)
    if cause and ev.get('status') == 'agent_invalid' and not other:
        return cause, ''
    why = validity_text(wv) + (f'; other re-check problems {other[:5]}' if other else '')
    return None, f'{c3_invalid.UNDETERMINED}{why}'


def classify_evaluation(task: str, ev, *, rc: int | None, interrupted: bool,
                        eval_dir=None) -> tuple[str, float | None, float | None, str]:
    """``(status, score, rule_score, note)`` from ``evaluation.json`` (``ev``; None when missing
    or unreadable). See the module docstring for the rules."""
    return classify_evaluation_full(task, ev, rc=rc, interrupted=interrupted, eval_dir=eval_dir)[:4]


def classify_evaluation_full(task: str, ev, *, rc: int | None, interrupted: bool,
                             eval_dir=None) -> tuple[str, float | None, float | None, str, dict | None]:
    """:func:`classify_evaluation` plus the agent cause (None unless the status is
    an agent-caused ``invalid_submission``). ``eval_dir``: the evaluation directory (D8 reads its
    ``helper.json``)."""
    fam = family(task)
    if not isinstance(ev, dict):
        if interrupted or (rc is not None and rc < 0):
            return 'infra_error', None, None, f'evaluation interrupted (rc={rc}); evaluation.json missing', None
        return 'error', None, None, f'evaluation.json missing or unreadable (rc={rc})', None
    out = _classify_evaluation(task, fam, ev, rc=rc, interrupted=interrupted, eval_dir=eval_dir)
    return out if len(out) == 5 else (*out, None)


def _agent_invalid(cause: dict, note: str):
    return 'invalid_submission', None, None, f'{c3_invalid.agent_note(cause)}; {note}', cause


def _classify_evaluation(task: str, fam: str, ev: dict, *, rc, interrupted, eval_dir):
    gone = ev.get('cleanup_all_gone')
    err, status = ev.get('error'), ev.get('status')
    parts = [f'cleanup_all_gone={gone}']
    if fam == 'D7':
        parts.insert(0, f'evaluation status={status}')
    if err:
        parts.append(f'error={str(err)[:400]}')
    note = '; '.join(parts)
    if ev.get('ok') is True and _num(ev.get('score')):
        if gone is not True:
            return 'infra_error', None, None, f'score {ev["score"]} but evaluation cleanup not confirmed; {note}'
        return 'scored', float(ev['score']), None, note
    if interrupted:
        return 'infra_error', None, None, f'evaluation interrupted; {note}'
    if fam == 'D8' and isinstance(err, str) and 'rejected by the D8 format check' in err:
        return 'invalid_submission', None, NO_SUBMISSION_RULES['D8']['rule_score'], f'submission invalid at evaluation; {note}'
    undetermined = ''
    if fam == 'D8':
        # the task's numerical guard stopped the replay of the agent's actions
        cause, undetermined = d8_replay_cause(task, ev, eval_dir)
        if cause and gone is True:
            return _agent_invalid(cause, note)
    if ev.get('pod_start_failed') or ev.get('reason') == 'pod_start_failed':
        return 'infra_error', None, None, f'evaluation Pod did not start; {note}'
    if fam == 'D9':
        # only the three hidden (scored) cases decide; a diagnostically run public case is listed only
        from caesrbench.agentpod.tasks.c3_policy_eval import scored_cases
        cases = ev.get('cases') or {}
        st = {c: (r or {}).get('status') for c, r in cases.items()}
        decisive = [st[c] for c in scored_cases(task) if c in st]
        if any(s == 'infrastructure_error' for s in decisive):
            # a decisive infrastructure_error case is A only when its audit ends
            # with the task's numerical guard (step_failed, from the D9 overlay); A for the run needs
            # every such case to be A. Otherwise infra_error, with the texts seen noted as undetermined.
            seen, causes = [], []
            for c in scored_cases(task):
                r = cases.get(c) or {}
                if st.get(c) != 'infrastructure_error':
                    continue
                cause, text = d9_case_cause(task, c, r, eval_dir)
                causes.append(cause)
                if text:
                    seen.append(text)
            if causes and all(causes) and gone is True:
                return _agent_invalid(causes[0], note)
            extra = f'{c3_invalid.UNDETERMINED}{" | ".join(seen)}; ' if seen else ''
            return 'infra_error', None, None, f'{extra}case statuses {st}; {note}'
        if any(s == 'rejected' for s in decisive):
            return 'error', None, None, f'self-contradicting case report, case statuses {st}; {note}'
    if fam == 'D8' and (ev.get('host_check') or {}).get('problems'):
        return 'error', None, None, (f'host check problems {ev["host_check"]["problems"][:5]}; {note}')
    if fam == 'D7':
        # an invalid episode (identity checks passed) is A, or its cause is not
        # determined: then ``error`` (a person looks; rerunning a D7 episode is another model run)
        cause, undetermined = d7_episode_cause(task, ev)
        if cause:
            if gone is True:
                return _agent_invalid(cause, note)
            return 'infra_error', None, None, f'evaluation failed, cleanup not confirmed; {note}'
        if undetermined is not None:
            return 'error', None, None, f'{undetermined}; result re-check problems {ev.get("problems", [])[:5]}; {note}'
    if fam == 'D7' and ev.get('problems'):
        return 'error', None, None, f'result re-check problems {ev["problems"][:5]}; {note}'
    pre = f'{undetermined}; ' if undetermined else ''
    if gone is not True:
        return 'infra_error', None, None, f'{pre}evaluation failed, cleanup not confirmed; {note}'
    if err:
        return 'infra_error', None, None, f'{pre}evaluation failed; {note}'
    return 'error', None, None, f'evaluation not ok without a stated reason; {note}'


def apply_facts(rec: dict, facts: dict, dry_run: bool) -> None:
    """Development facts into the record; a dry run keeps model_id/cli/cli_version of the plan."""
    rec['budget_used_fraction'] = facts['budget_used_fraction']
    rec['ended_by'] = facts['ended_by'] or ''
    if not dry_run:
        rec['model_id'] = facts['model_id'] or rec['model_id']
        rec['cli_version'] = facts['cli_version'] or rec['cli_version']
        if facts['cli'] in CLIS:
            rec['cli'] = facts['cli']


# ------------------------------------------------------------------ record
# Format: results/records/README.md, checked by scripts/agentpod_scores.py (rule_score is written
# only with status invalid_submission; string fields are never null).
RECORD_FIELDS = ('schema', 'task', 'model', 'model_slug', 'model_id', 'cli', 'cli_version', 'effort',
                 'budget_seconds', 'status', 'score', 'rule_score', 'budget_used_fraction', 'ended_by',
                 'attempt', 'commit', 'node', 'run_dir', 'eval_dir', 'started_utc', 'updated_utc', 'note')
STRING_FIELDS = ('task', 'model', 'model_slug', 'model_id', 'cli', 'cli_version', 'effort', 'ended_by',
                 'commit', 'node', 'run_dir', 'eval_dir', 'started_utc', 'updated_utc', 'note')
CLIS = ('codex', 'claude', 'gemini', 'opencode')


def dry_note_prefix(seconds) -> str:
    return f'fake agent dry run, {int(seconds)} s: '


def new_record(*, task, slug, dry_run, budget, attempt, commit, run_dir, started_utc, repo=REPO,
               node=DEFAULT_NODE) -> dict:
    return {'schema': SCHEMA, 'task': task, 'model': DRYRUN_MODEL if dry_run else MODELS[slug], 'model_slug': slug,
            'model_id': DRYRUN_MODEL_ID if dry_run else ROUTE_MODELS[slug].model,
            'cli': DRYRUN_CLI if dry_run else planned_cli(slug),
            'cli_version': DRYRUN_CLI_VERSION if dry_run else '', 'effort': DRYRUN_EFFORT if dry_run else EFFORT,
            'budget_seconds': int(budget), 'status': 'in_progress', 'score': None, 'rule_score': None,
            'budget_used_fraction': None, 'ended_by': None, 'attempt': attempt, 'commit': commit,
            'node': node, 'run_dir': rel(run_dir, repo), 'eval_dir': None,
            'started_utc': started_utc, 'updated_utc': None, 'note': ''}


def record_document(rec: dict, note_prefix: str = '') -> dict:
    """The JSON written for ``rec``: README field set, null strings as '', rule_score only
    with invalid_submission, score only with scored, note with ``note_prefix``."""
    missing = [k for k in RECORD_FIELDS if k not in rec]
    if missing:
        raise ValueError(f'record misses {missing}')
    if rec['status'] not in STATUSES:
        raise ValueError(f'bad status {rec["status"]!r}')
    out = {k: rec[k] for k in RECORD_FIELDS if k != 'rule_score'}
    for k in STRING_FIELDS:
        if out[k] is None:
            out[k] = ''
    if out['status'] != 'scored':
        out['score'] = None
    if out['status'] == 'invalid_submission':
        out['rule_score'] = rec.get('rule_score')
    if note_prefix and not out['note'].startswith(note_prefix):
        out['note'] = note_prefix + out['note']
    return out


def write_record(path: Path, rec: dict, note_prefix: str = '') -> dict:
    rec['updated_utc'] = utc()
    doc = record_document(rec, note_prefix)
    write_json_atomic(path, doc)
    return doc


# ------------------------------------------------------------------ cleanup plan
def _matches(rel_path: str, pattern: str) -> bool:
    a, b = rel_path.split('/'), pattern.split('/')
    return len(a) == len(b) and all(fnmatchcase(x, y) for x, y in zip(a, b))


def _below(rel_path: str, pattern: str) -> bool:
    """True if some path matching ``pattern`` lies strictly below ``rel_path``."""
    a, b = rel_path.split('/'), pattern.split('/')
    return len(a) < len(b) and all(fnmatchcase(x, y) for x, y in zip(a, b[:len(a)]))


def tree_bytes(path: Path) -> int:
    """Sum of lstat sizes of the regular files below ``path`` (links are not followed)."""
    st = os.lstat(path)
    if not os.path.isdir(path) or os.path.islink(path):
        return st.st_size if not os.path.islink(path) else 0
    total = 0
    for root, dirs, files in os.walk(path, followlinks=False):
        for f in files:
            try:
                s = os.lstat(os.path.join(root, f))
            except OSError:
                continue
            if not os.path.islink(os.path.join(root, f)):
                total += s.st_size
    return total


def _kind(p: Path) -> str:
    return 'symlink' if p.is_symlink() else 'dir' if p.is_dir() else 'file'


def cleanup_plan(attempt_dir: Path, status: str) -> dict:
    """Entries of the attempt directory split into ``deletable`` (only when the status is
    scored/invalid_submission) and ``keep``; directories holding a deletable path are expanded."""
    attempt_dir = Path(attempt_dir)
    allow = status in ('scored', 'invalid_submission')
    patterns = [p for p, _ in DELETABLE] if allow else []
    why = dict(DELETABLE)
    deletable, keep = [], []

    def visit(path: Path, relp: str):
        for child in sorted(path.iterdir(), key=lambda p: p.name):
            r = f'{relp}/{child.name}' if relp else child.name
            hit = next((p for p in patterns if _matches(r, p)), None)
            if hit:
                deletable.append({'path': r, 'type': _kind(child), 'bytes': tree_bytes(child), 'why': why[hit]})
            elif child.is_dir() and not child.is_symlink() and any(_below(r, p) for p in patterns):
                visit(child, r)
            else:
                keep.append({'path': r, 'type': _kind(child), 'bytes': tree_bytes(child)})

    visit(attempt_dir, '')
    return {'schema': 'caesrbench-agentpod/c3-cleanup-plan/1', 'attempt_dir': str(attempt_dir), 'status': status,
            'generated_utc': utc(),
            'rule': ('deletable lists what may be removed after the run was scored and recorded; failed runs '
                     'keep everything. This plan was only written; nothing was removed.'),
            'deletable': deletable, 'keep': keep,
            'totals': {'deletable_bytes': sum(e['bytes'] for e in deletable),
                       'keep_bytes': sum(e['bytes'] for e in keep),
                       'deletable_entries': len(deletable), 'keep_entries': len(keep)}}


# ------------------------------------------------------------------ the command
class Official:
    """Process record of one invocation (``official.json``)."""

    def __init__(self, path: Path, header: dict):
        self.path = Path(path)
        self.data = {'schema': 'caesrbench-agentpod/c3-official/1', **header, 'steps': []}
        self.save()

    def step(self, name: str, **kw) -> dict:
        s = {'step': name, 'start_utc': utc(), **kw}
        self.data['steps'].append(s)
        self.save()
        return s

    def end(self, s: dict, t0: float, **kw) -> None:
        s.update(end_utc=utc(), seconds=round(time.monotonic() - t0, 1), **kw)
        self.save()

    def save(self) -> None:
        write_json_atomic(self.path, self.data)


# ------------------------------------------------------------------ conformance check and report
# scripts/agentpod_conformance.py puts the WORKSPACE src first on sys.path, so PYTHONPATH cannot
# point it at the snapshot. Its entry point (conformance.main) is therefore run with the
# snapshot's code: the check and the run use the same public code.
CONFORMANCE_ENTRY = ("import sys; sys.dont_write_bytecode = True; "
                     "from caesrbench.agentpod.conformance import main; sys.exit(main(sys.argv[1:]))")
COUNT_KEYS = ('PASS', 'FAIL', 'NOT-EXERCISED')


def parse_conformance(stdout: str) -> dict | None:
    """The ``counts`` of the last JSON summary line (None when there is none)."""
    for line in reversed((stdout or '').splitlines()):
        line = line.strip()
        if line.startswith('{'):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            c = d.get('counts') if isinstance(d, dict) else None
            if isinstance(c, dict) and all(isinstance(c.get(k), int) for k in COUNT_KEYS):
                return {k: c[k] for k in COUNT_KEYS}
    return None


def conformance_note(counts: dict | None) -> str:
    if not counts:
        return 'conformance: see conformance.txt'
    return f'conformance: {counts["PASS"]}/{counts["FAIL"]}/{counts["NOT-EXERCISED"]}'


def run_conformance(snap: Path, dev_dir: Path, out_dir: Path, *, tmpdir=None, run=subprocess.run,
                    python: str = sys.executable, timeout: float = 900) -> dict:
    """Run the conformance check of ``dev_dir`` with the snapshot's code; write stdout and stderr
    unchanged to ``out_dir/conformance.txt``. Never raises; the result never changes a status."""
    env = child_env(snap, tmpdir or Path(snap), base=None)
    argv = [python, '-B', '-c', CONFORMANCE_ENTRY, str(dev_dir)]
    t0 = time.monotonic()
    rec = {'argv': argv[:3] + ['<conformance.main entry>', str(dev_dir)], 'cwd': str(snap),
           'pythonpath': env['PYTHONPATH'], 'script_equivalent': f'{CONFORMANCE_SCRIPT} {dev_dir}'}
    try:
        r = run(argv, cwd=str(snap), env=env, capture_output=True, text=True, timeout=timeout)
        stdout, stderr, rc = r.stdout or '', r.stderr or '', r.returncode
    except Exception as exc:  # noqa: BLE001
        stdout, stderr, rc = '', f'{type(exc).__name__}: {exc}', None
    rec.update(rc=rc, seconds=round(time.monotonic() - t0, 2), counts=parse_conformance(stdout))
    try:
        text = stdout + (('' if stdout.endswith('\n') or not stdout else '\n') + '--- stderr ---\n' + stderr
                         if stderr else '')
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        tmp = Path(out_dir) / f'.conformance.txt.tmp-{os.getpid()}'
        tmp.write_text(text)
        os.replace(tmp, Path(out_dir) / 'conformance.txt')
    except OSError as exc:
        rec['write_error'] = f'{type(exc).__name__}: {exc}'[:300]
    if rc != 0:
        rec['error_tail'] = (stderr.strip().splitlines() or [''])[-1][:500]
    return rec


def _jsonl(path: Path) -> list:
    out = []
    try:
        for line in Path(path).read_text(errors='replace').splitlines():
            try:
                v = json.loads(line)
            except ValueError:
                continue
            if isinstance(v, dict):
                out.append(v)
    except OSError:
        pass
    return out


def proxy_hosts(dev_dir: Path) -> dict | None:
    """``{host: {'allow': n, 'deny': n}}`` from ``proxy_access.log`` (one JSON line per connection;
    host ``null`` for an incomplete request is listed as ``"(none)"``)."""
    path = Path(dev_dir) / 'proxy_access.log'
    if not path.is_file():
        return None
    hosts: dict = {}
    for e in _jsonl(path):
        h = e.get('host') or '(none)'
        d = 'allow' if e.get('decision') == 'allow' else 'deny'
        hosts.setdefault(h, {'allow': 0, 'deny': 0})[d] += 1
    return hosts


def build_report(adir: Path, record: dict, *, conformance: dict | None = None) -> dict:
    """Everything reported per run, from the attempt's files. Missing values
    are null; ``sources`` says where each value was read."""
    adir = Path(adir)
    dev = adir / 'dev'
    run = read_json(dev / 'run.json') or {}
    result = read_json(dev / 'result.json') or {}
    session = result or (run.get('session') or {})
    summary = read_json(dev / 'summary.json') or {}
    effort = read_json(adir / 'effort_check.json') or {}
    official = read_json(adir / 'official.json') or {}
    conf = conformance or official.get('conformance') or {}
    metrics = ((run.get('after_session') or {}).get('final_metrics') or {}) if isinstance(run, dict) else {}
    extra = metrics.get('extra') or {}
    events = _jsonl(dev / 'events.jsonl')
    key_events = [e for e in events if e.get('event') == 'key_scan']
    attempts = result.get('attempts') or []
    evals = {}
    for edir in sorted(p for p in adir.glob('eval*') if p.is_dir() and not p.is_symlink()):
        ev = read_json(edir / 'evaluation.json')
        evals[edir.name] = None if not isinstance(ev, dict) else {
            'ok': ev.get('ok'), 'score': ev.get('score'), 'cleanup_all_gone': ev.get('cleanup_all_gone'),
            'error': ev.get('error')}
    reminder = (session.get('reminder') or {}) if isinstance(session, dict) else {}
    anomalies = [p for p in str(record.get('note') or '').split('; ') if p]
    for where, d in (('run.json', run), ('run.json session', run.get('session') or {}), ('result.json', result)):
        for k in ('error', 'failure', 'reason'):
            if isinstance(d, dict) and d.get(k):
                anomalies.append(f'{where} {k}: {str(d[k])[:500]}')
    for name, ev in evals.items():
        if ev and ev.get('error'):
            anomalies.append(f'{name}/evaluation.json error: {str(ev["error"])[:500]}')
    if conf.get('rc') not in (0, None) and conf.get('error_tail'):
        anomalies.append(f'conformance rc={conf.get("rc")}: {conf.get("error_tail")}')
    counts = conf.get('counts') or None
    return {
        'schema': 'caesrbench-agentpod/c3-report/1', 'generated_utc': utc(), 'attempt_dir': str(adir),
        'task': record.get('task'), 'model_slug': record.get('model_slug'), 'model': record.get('model'),
        'budget_seconds': record.get('budget_seconds'), 'attempt': record.get('attempt'),
        'status': record.get('status'), 'score': record.get('score'), 'rule_score': record.get('rule_score'),
        'effort': record.get('effort'),
        'ended_by': session.get('ended_by'), 'exit_reason': session.get('exit_reason'),
        'budget_used_fraction': session.get('budget_used_fraction', record.get('budget_used_fraction')),
        'session_seconds': session.get('wall_seconds'),
        'submissions': {'count': len(attempts),
                        'attempts': [{'n': x.get('n'), 'mode': x.get('mode'), 'accepted': x.get('valid')}
                                     for x in attempts],
                        'final': summary.get('final', result.get('final'))},
        'effort_check': {'status': effort.get('status'), 'efforts': effort.get('efforts'),
                         'models': effort.get('models'), 'reason': effort.get('reason')} if effort else None,
        'usage': ({'input_tokens': metrics.get('total_prompt_tokens'),
                   'output_tokens': metrics.get('total_completion_tokens'),
                   'cached_tokens': metrics.get('total_cached_tokens'),
                   'cache_creation_tokens': extra.get('total_cache_creation_input_tokens'),
                   'cost_usd': metrics.get('total_cost_usd'), 'cost_source': extra.get('cost_source'),
                   'steps': metrics.get('total_steps')} if metrics else None),
        'proxy': {'hosts': proxy_hosts(dev), 'summary': run.get('proxy_log')},
        'key_scan': {'run_dir_hits': (run.get('key_scan_run_dir') or {}).get('hits'),
                     'events': len(key_events), 'event_hits': sum(int(e.get('hits') or 0) for e in key_events)},
        'cli_restarts': session.get('early_exit_resumes'),
        'finish_refused_no_submission': session.get('finish_refused_no_submission'),
        'cleanup': {'dev': run.get('cleanup_all_gone'),
                    'eval': {k: (v or {}).get('cleanup_all_gone') for k, v in evals.items()}},
        'evaluations': evals,
        'proxy_cutoff_confirmed': (run.get('proxy_cutoff') or {}).get('confirmed'),
        'reminder': {'shown': bool(reminder.get('shown_utc')) if reminder else None,
                     'shown_utc': reminder.get('shown_utc'), 'mark_set_utc': reminder.get('mark_set_utc')},
        'conformance': ({'pass': counts['PASS'], 'fail': counts['FAIL'], 'not_exercised': counts['NOT-EXERCISED'],
                         'rc': conf.get('rc')} if counts else ({'rc': conf.get('rc')} if conf else None)),
        'anomalies': anomalies,
        'sources': {
            'status/score/effort/note': 'record file',
            'ended_by/exit_reason/budget_used_fraction/session_seconds/cli_restarts/'
            'finish_refused_no_submission/reminder': 'dev/result.json (else dev/run.json session)',
            'submissions': 'dev/result.json attempts[].valid, dev/summary.json final',
            'effort_check': 'effort_check.json status/efforts/models',
            'usage': 'dev/run.json after_session.final_metrics (total_prompt_tokens, total_completion_tokens, '
                     'total_cached_tokens, total_cost_usd, extra.total_cache_creation_input_tokens)',
            'proxy.hosts': 'dev/proxy_access.log host/decision', 'proxy.summary': 'dev/run.json proxy_log',
            'key_scan': 'dev/run.json key_scan_run_dir.hits, dev/events.jsonl key_scan hits',
            'cleanup': 'dev/run.json cleanup_all_gone, eval*/evaluation.json cleanup_all_gone',
            'proxy_cutoff_confirmed': 'dev/run.json proxy_cutoff.confirmed',
            'conformance': 'conformance.txt (last JSON line counts), official.json conformance',
            'anomalies': 'record note parts; run.json/result.json error, failure, reason; '
                         'eval*/evaluation.json error; conformance stderr'},
    }


def write_report(adir: Path, record: dict, *, conformance: dict | None = None) -> dict:
    rep = build_report(adir, record, conformance=conformance)
    write_json_atomic(Path(adir) / 'report.json', rep)
    return rep


def _cell(v) -> str:
    return '—' if v is None or v == '' else str(v).replace('|', '/').replace('\n', ' ')


REPORT_COLUMNS = ('task', 'model', 'budget', 'status', 'ended by', 'budget used', 'submissions',
                  'effort check', 'models read', 'tokens in/out', 'cost USD', 'proxy hosts', 'key hits',
                  'CLI restarts', 'cleanup', 'proxy cutoff', 'score', 'anomalies')


def report_rows(records_root: Path, evidence_root: Path | None = None) -> list[list[str]]:
    """One row per record under ``records_root`` (read-only)."""
    rows = []
    for rp in sorted(Path(records_root).glob('*/*/*.json')):
        rec = read_json(rp)
        if not isinstance(rec, dict):
            continue
        if evidence_root is not None:
            adir = attempt_base(Path(evidence_root), rec.get('budget_seconds'), rec.get('task'),
                                rec.get('model_slug')) / f'attempt-{rec.get("attempt")}'
        else:
            rd = Path(rec.get('run_dir') or '')
            adir = (rd if rd.is_absolute() else REPO / rd).parent
        r = read_json(adir / 'report.json')
        if not isinstance(r, dict):
            rows.append([_cell(rec.get('task')), _cell(rec.get('model_slug')), _cell(rec.get('budget_seconds')),
                         _cell(rec.get('status'))] + ['no report.json'] + ['—'] * (len(REPORT_COLUMNS) - 5))
            continue
        sub = r.get('submissions') or {}
        acc = sum(1 for x in sub.get('attempts') or [] if x.get('accepted'))
        fin = sub.get('final') or {}
        ec = r.get('effort_check') or {}
        u = r.get('usage') or {}
        hosts = (r.get('proxy') or {}).get('hosts') or {}
        hs = ', '.join(f'{h} {c.get("allow", 0)}/{c.get("deny", 0)}' for h, c in sorted(hosts.items())) or None
        cl = r.get('cleanup') or {}
        ev_clean = ','.join(f'{k}={v}' for k, v in sorted((cl.get('eval') or {}).items()))
        ks = r.get('key_scan') or {}
        frac = r.get('budget_used_fraction')
        rows.append([_cell(r.get('task')), _cell(r.get('model_slug')), _cell(r.get('budget_seconds')),
                     _cell(r.get('status')), _cell(r.get('ended_by')),
                     _cell(f'{frac:.0%}' if isinstance(frac, (int, float)) else None),
                     _cell(f'{sub.get("count", 0)} ({acc} accepted; final #{fin.get("n")} {fin.get("source")})'
                           if sub else None),
                     _cell(ec.get('status')), _cell(','.join(ec.get('models') or []) or None),
                     _cell(f'{u.get("input_tokens")}/{u.get("output_tokens")}' if u else None),
                     _cell(round(u['cost_usd'], 4) if isinstance(u.get('cost_usd'), (int, float)) else None),
                     _cell(hs), _cell(f'{ks.get("run_dir_hits")}+{ks.get("event_hits")}' if ks else None),
                     _cell(r.get('cli_restarts')), _cell(f'dev={cl.get("dev")} {ev_clean}'.strip()),
                     _cell(r.get('proxy_cutoff_confirmed')), _cell(r.get('score')),
                     _cell(len(r.get('anomalies') or []))])
    return rows


def report_table(records_root: Path, evidence_root: Path | None = None) -> str:
    rows = report_rows(records_root, evidence_root)
    lines = ['| ' + ' | '.join(REPORT_COLUMNS) + ' |', '|' + '---|' * len(REPORT_COLUMNS)]
    lines += ['| ' + ' | '.join(r) + ' |' for r in rows]
    return '\n'.join(lines)


def refusal_reason(a, status_old, rpath, old) -> str | None:
    """Why the cell's existing record stops this invocation (None: it may run). The same rule for
    real runs and --plan-only. --eval-only: submitted_eval_pending/error/infra_error evaluate;
    scored/invalid_submission/in_progress need --rerun. Otherwise (full run, --dev-only):
    scored/invalid_submission/in_progress/submitted_eval_pending need --rerun."""
    if a.rerun or status_old is None:
        return None
    att = (old or {}).get('attempt')
    if a.eval_only:
        if status_old in (*REFUSE_WITHOUT_RERUN, 'in_progress'):
            return f'record {rpath} is {status_old} (attempt {att}); add --rerun to evaluate again'
        return None
    if status_old in REFUSE_WITHOUT_RERUN:
        return f'record {rpath} is {status_old} (attempt {att}); add --rerun to run again'
    if status_old == 'in_progress':
        return (f'record {rpath} is in_progress; if no command is running for this cell (its lock is free) the '
                f'owner died: clean up with --recover-stale (or --rerun to start a new attempt)')
    if status_old == 'submitted_eval_pending':
        return (f'record {rpath} is submitted_eval_pending: evaluate it with --eval-only (or --rerun to start '
                f'a new attempt)')
    return None


def plan(a, *, repo, snap_root, slug, rpath, base, n, agent_args, evidence_root, old, out, lpath=None) -> dict:
    """``--plan-only``: what would run, without starting a process or writing anything."""
    sha, own = _target_commit(a, repo, base, n)     # read-only git rev-parse
    snap = Path(snap_root) / sha
    can = handover_supported(snap) if snap.is_dir() else None     # nothing is started to find out
    if can and eval_accepted_switch(a) and not eval_accepted_supported(snap):
        command = ({'handover': False, 'from': 'work tree', 'commit': sha,
                    'why': f"the attempt's own snapshot predates {SESSION_SWITCH}"} if own else
                   {'handover': False, 'commit': sha,
                    'why': f'the commit predates {SESSION_SWITCH}: a run would be refused (exit 2)'})
    elif can and guarded_eval_rerun(a, old) and not rerun_guard_supported(snap):
        command = ({'handover': False, 'from': 'work tree', 'commit': sha,
                    'why': "the attempt's own snapshot predates the re-evaluation guard"} if own else
                   {'handover': False, 'commit': sha,
                    'why': 'the commit predates the re-evaluation guard: a run would be refused (exit 2)'})
    elif can:
        command = {'handover': True, 'from': 'snapshot', 'commit': sha}
    elif can is None:
        command = {'handover': None, 'commit': sha,
                   'why': 'no snapshot yet: whether the commit can take over is checked when it is built'}
    elif own:
        command = {'handover': False, 'from': 'work tree', 'commit': sha,
                   'why': "the attempt's own snapshot predates the hand-over"}
    else:
        command = {'handover': False, 'commit': sha, 'why': 'the commit predates the hand-over: a run would be '
                                                            'refused (exit 2)'}
    adir = (base / f'attempt-{n}')
    dev_dir = adir / 'dev'
    eval_dir = (next_eval_dir(adir) if a.eval_only and (adir / 'eval').exists() else adir / 'eval')
    sub = (dev_dir if family(a.task) == 'D7' else
           dev_dir / 'submissions/<NN>-<source of summary.json final>')
    seconds = agent_seconds(a)
    rec = new_record(task=a.task, slug=slug, dry_run=a.dry_run, budget=a.budget, attempt=n, commit=sha,
                     run_dir=dev_dir, started_utc=utc(), repo=repo, node=a.node)
    rec['updated_utc'] = rec['started_utc']
    doc = record_document(rec, note_prefix_of(a))
    env = {'PYTHONPATH': str(snap / 'src'), 'PYTHONDONTWRITEBYTECODE': '1', 'TMPDIR': str(evidence_root / 'tmp')}
    info = {
        'plan_only': True, 'commit': sha, 'snapshot': str(snap), 'snapshot_exists': snap.is_dir(),
        'cwd': str(snap), 'env': env, 'attempt': n, 'attempt_dir': str(adir),
        'attempt_dir_exists': adir.exists(), 'record': str(rpath),
        'existing_record_status': (old or {}).get('status') if isinstance(old, dict) else None,
        'development_argv': (None if a.eval_only else
                             dev_argv(a.task, dev_dir, agent_seconds(a), agent_args=agent_args)),
        'evaluation_argv_template': eval_argv(a.task, sub, eval_dir),
        'in_progress_record': doc, 'command': command,
    }
    out(json.dumps(info, indent=2, sort_keys=True))
    existing = old.get('status') if isinstance(old, dict) else None
    lp = lpath or lock_path(a.budget, a.task, slug)
    alive = owner_alive(lp) if existing == 'in_progress' else None
    stale = None
    if existing in ('submitted_eval_pending', 'infra_error'):
        stale = (not owner_alive(lp)) and bool(stale_eval_dirs(base / f'attempt-{old.get("attempt")}'))
    out('WB_PLAN=' + json.dumps(plan_line(a.task, slug, a.budget, phase_of(a), a.node, existing_status=existing,
                                          owner_alive=alive, stale_eval=stale),
                                sort_keys=True, separators=(',', ':')))
    return doc


def phase_of(a) -> str:
    return 'dev' if getattr(a, 'dev_only', False) else 'eval' if a.eval_only else 'all'


# Evaluation wall time per run, seconds (typical, worst); estimates from measured runs.
EVAL_SECONDS = {'D7': (1, 60), 'D8': (180, 1400)}
# D8 worst case per task: its replay limit (tasks_c3.C3Task.replay_seconds) + 200 s
# (Pod start, upload, teardown): D8.1 7300, D8.4 2200, the others 1400 = EVAL_SECONDS['D8'][1].
D8_EVAL_OVERHEAD_SECONDS = 200
D9_EVAL_SECONDS_AT_3 = (1400, 3500)        # measured: 6 cases, 3 in parallel = 2 rounds
# One round of 3 cases in parallel (half the measured two rounds). An evaluation
# runs only the 3 hidden cases (c3_policy_eval.scored_cases): one round at the default parallelism.
D9_ROUND_SECONDS_AT_3 = tuple(s // 2 for s in D9_EVAL_SECONDS_AT_3)
D9_ROUND_SETUP, D9_CASE_TYPICAL, D9_CASE_WORST = 360, 120, 1380   # other parallelism: ceil(3/p) rounds


def plan_line(task: str, slug: str, budget: int, phase: str, node: str, environ=None,
              existing_status: str | None = None, owner_alive: bool | None = None,
              stale_eval: bool | None = None) -> dict:
    """The ``WB_PLAN=`` JSON. dev: agent Pod GPUs (``get_task(task).dev_resources.gpu``) + simulator
    Pod (budget.json ``development_simulator``), 3 Pods (agent, proxy, simulator). eval peaks: D7
    none (host re-check); D8 one replay Pod (budget.json ``replay``); D9 per case one policy and one
    simulator Pod (``c3_policy_eval.stage_resources`` ``policy``/``final_simulator``; a failed
    simulator is confirmed gone before its replacement, so they never overlap) times the cases run
    in parallel (``CAESRBENCH_C3_POLICY_CONCURRENCY``, default 3, at most the number of evaluated
    cases, which is the 3 hidden ones: ``c3_policy_eval.scored_cases``)."""
    import math as _math
    from caesrbench.agentpod.tasks.registry import get_task
    from caesrbench.agentpod.tasks_c3 import C3Task
    environ = os.environ if environ is None else environ
    c3 = C3Task(task_id=task)
    stages = c3.budget()['harbor_execution']['stages']
    dev_gpus = int(get_task(task).dev_resources.gpu) + int(stages['development_simulator']['resources']['gpu_count'])
    fam = family(task)
    if fam == 'D7':
        gpus, pods = 0, 0
        typ, worst = EVAL_SECONDS['D7']
    elif fam == 'D8':
        gpus, pods = int(stages['replay']['resources']['gpu_count']), 1
        typ, worst = EVAL_SECONDS['D8'][0], c3.replay_seconds + D8_EVAL_OVERHEAD_SECONDS
    else:
        from caesrbench.agentpod.tasks import c3_policy_eval as pe
        per_case = sum(int(pe.stage_resources(c3, st)[0].get('gpu_count') or 0) for st in ('policy', 'final_simulator'))
        ncases = len(pe.scored_cases(task))      # the evaluation runs the 3 hidden cases only
        par = min(max(1, int(environ.get('CAESRBENCH_C3_POLICY_CONCURRENCY', '3') or 3)), ncases)
        gpus, pods = per_case * par, 2 * par
        rounds = _math.ceil(ncases / par)
        if par == 3:
            typ, worst = (rounds * s for s in D9_ROUND_SECONDS_AT_3)
        else:
            typ, worst = rounds * (D9_ROUND_SETUP + D9_CASE_TYPICAL), rounds * (D9_ROUND_SETUP + D9_CASE_WORST)
    return {'task': task, 'model_slug': slug, 'budget_seconds': int(budget), 'phase': phase,
            'dev': {'gpus': dev_gpus, 'pods': 3},
            'eval': {'gpus_peak': gpus, 'pods_peak': pods, 'typical_seconds': int(typ), 'worst_seconds': int(worst)},
            'node': node, 'existing_status': existing_status, 'owner_alive': owner_alive,
            'stale_eval': stale_eval}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog='python -m caesrbench.agentpod.tasks.c3_official', description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('run', help='development, evaluation and score record of one run')
    r.add_argument('--task', required=True)
    r.add_argument('--model-slug', default=None,
                   help='one of the 14 model slugs (official runs); not with --dry-run (records use dryrun-fake)')
    r.add_argument('--budget', type=int, required=True,
                   help='budget cell in seconds: 1800 or 3600; --dry-run: any positive integer, the agent seconds')
    r.add_argument('--node', default=DEFAULT_NODE, help='node1 or node2 (default node2)')
    r.add_argument('--commit', default=None, help='source commit (default: HEAD of the workspace)')
    r.add_argument('--attempt', type=int, default=None)
    r.add_argument('--rerun', action='store_true', help='run again although the record is final')
    r.add_argument('--eval-only', action='store_true', help='evaluate an existing attempt again (eval-2/, ...)')
    r.add_argument('--eval-accepted-after-session-error', action='store_true',
                   help='with --eval-only only (and --reason), D8/D9 only: evaluate the last accepted submission '
                        'of a last attempt whose development session ended with an error because the agent '
                        'container stopped answering or was ended (record infra_error, no evaluation yet); '
                        'refused unless every condition of the module text holds. With --plan-only: the plan '
                        'of --eval-only, nothing checked, started or written')
    r.add_argument('--reason', default=None,
                   help='required with --eval-accepted-after-session-error: why the accepted '
                        "submission is evaluated (e.g. the rule that allows it); ends the record's note sentence and "
                        'is stored in EVAL_AFTER_SESSION_ERROR.json; required with --accept-changed-result: why '
                        'the changed result replaces the record (in its note); not allowed otherwise')
    r.add_argument('--accept-changed-result', action='store_true',
                   help='with --eval-only --rerun and a non-empty --reason only: write the new result although it '
                        'differs (status or score) from a scored or invalid_submission record (the old record '
                        'is kept as record-before-<eval tag>.json); without it such a difference is not applied')
    r.add_argument('--dry-run', action='store_true', help='fake agent, no model calls')
    r.add_argument('--diagnostic', action='store_true',
                   help='real-model diagnostic run: any positive --budget (agent seconds), an explicit '
                        '--records-root that is not results/records, evidence under c3-official/diagnostic')
    r.add_argument('--fake-script', type=Path, default=None)
    r.add_argument('--fake-file', type=Path, action='append', default=[],
                   help='extra fake agent helper file (files the script names are found automatically)')
    r.add_argument('--dev-only', action='store_true',
                   help='development only: stop at submitted_eval_pending (evaluate later with --eval-only)')
    r.add_argument('--recover-stale', action='store_true',
                   help='an in_progress record whose owner died (lock free): delete that attempt\'s Pods and '
                        'volumes by UID, confirm them gone, then record infra_error')
    r.add_argument('--plan-only', action='store_true',
                   help='print the commands, paths and in_progress record; start nothing, write nothing')
    r.add_argument('--records-root', type=Path, default=None,
                   help='records root (default results/records). A root named records-run<...> is a further pass '
                        'of the grid and needs --evidence-root .cache/harbor/agentpod/c3-official-<name>')
    r.add_argument('--evidence-root', type=Path, default=None,
                   help='evidence root (default c3-official/runs). c3-official-<name> next to c3-official is a '
                        'further pass of the grid and needs a --records-root other than results/records')
    r.add_argument('--scoring', choices=c3ref.MODES, default=None,
                   help='scored evaluations: re-score with the reference step table (default; '
                        f'${c3ref.SCORING_ENV}) or keep the simulator\'s score')
    r.add_argument('--reference-table', type=Path, default=None, metavar='PATH|VERSION',
                   help='a reference step table: a version name ('
                        f'{", ".join(c3ref.TABLE_VERSIONS)}; v1 reproduces older records) or a file '
                        f'(trials); default: {c3ref.TABLE_FILE.name}')
    rp = sub.add_parser('report', help='read-only: a Markdown table of the report.json of every record')
    rp.add_argument('--records-root', type=Path, required=True)
    rp.add_argument('--evidence-root', type=Path, default=None,
                    help='where the attempt directories are (default: the record\'s run_dir)')
    return ap


REFERENCE_STEPS_MODULE = 'src/caesrbench/agentpod/tasks/c3_reference_steps.py'
REFERENCE_TABLE_DIR = 'src/caesrbench/agentpod/tasks'
REFERENCE_VERSIONS_MARK = b'TABLE_VERSIONS'       # a module that resolves version names


def scoring_of(a) -> dict:
    """``{'mode', 'table'}`` of a run (cached on ``a``): the mode from ``--scoring`` (else
    ``$CAESRBENCH_C3_SCORING``, else ``reference-table``) and, in ``reference-table`` mode, the
    loaded table (``--reference-table``: a version name or a path; default :data:`c3ref.TABLE_FILE`,
    v2). A bad mode or table: :class:`UsageError`."""
    cached = getattr(a, '_c3_scoring', None)
    if cached is not None:
        return cached
    try:
        mode = c3ref.scoring_setting(getattr(a, 'scoring', None))
        table = c3ref.load_table(getattr(a, 'reference_table', None)) if mode == 'reference-table' else None
    except (ValueError, OSError) as exc:
        raise UsageError(f'C3 scoring: {exc}') from None
    out = {'mode': mode, 'table': table}
    try:
        setattr(a, '_c3_scoring', out)
    except AttributeError:
        pass
    return out


def check_scoring_snapshot(a, snap: Path, sha: str) -> None:
    """``reference-table`` mode needs the module in the snapshot whose code scores the run (an older
    second stage would silently keep the simulator's score). Unless ``--reference-table`` is a file
    path (the snapshot's code loads the same path), the snapshot must also hold the table this
    command resolved (the default v2, or the version named), same file name and bytes, and a module
    that resolves version names; otherwise an older snapshot would score with its own default (v1)
    although this command's default is v2."""
    sc = scoring_of(a)
    if sc['mode'] != 'reference-table':
        return
    module = Path(snap) / REFERENCE_STEPS_MODULE
    if not module.is_file():
        raise UsageError(f'the snapshot {snap} (commit {sha}) has no {REFERENCE_STEPS_MODULE}: use a later '
                         f'--commit, or --scoring simulator')
    spec = getattr(a, 'reference_table', None)
    if spec is not None and str(spec) not in c3ref.TABLE_VERSIONS:
        return
    table = sc['table']
    name = Path(table['path']).name
    f = Path(snap) / REFERENCE_TABLE_DIR / name
    have = (hashlib.sha256(f.read_bytes()).hexdigest()
            if f.is_file() and not f.is_symlink() else None)
    if have != table['sha256'] or REFERENCE_VERSIONS_MARK not in module.read_bytes():
        raise UsageError(f'the snapshot {snap} (commit {sha}) does not score with {table["version"]} '
                         f'({REFERENCE_TABLE_DIR}/{name} sha256:{table["sha256"][:12]} '
                         f'{"missing or different" if have != table["sha256"] else "present, but its module does not know version names"}): '
                         f'use a later --commit, or --reference-table <path of the table file>')


def rescore_scored(a, task: str, eval_dir: Path, dev_dir: Path, score, enote: str, official) -> tuple:
    """The ``scored`` outcome in ``reference-table`` mode: ``(status, score, note)`` after
    re-scoring (``c3_scoring.json`` next to ``evaluation.json``, ``official.json`` ``scoring``); a
    failure -> ``error`` with no score. ``simulator`` mode: unchanged."""
    sc = scoring_of(a)
    if sc['mode'] != 'reference-table':
        return 'scored', score, enote
    table = sc['table']
    try:
        res = c3ref.rescore(task, eval_dir, table, dev_dir=dev_dir)
        if abs(res['simulator_score'] - float(score)) > 1e-9:
            raise c3ref.ReferenceStepsError(f'evidence task score {res["simulator_score"]!r} is not the '
                                            f'evaluation score {score!r}')
        write_json_atomic(Path(eval_dir) / c3ref.EVIDENCE_NAME, c3ref.scoring_document(res, table))
    except (c3ref.ReferenceStepsError, OSError, ValueError, KeyError, TypeError) as exc:
        official.data['scoring'] = {'mode': 'reference-table', 'version': table['version'],
                                    'sha256': table['sha256'], 'simulator_score': score, 'score': None,
                                    'error': str(exc)[:500]}
        return 'error', None, f'reference-steps rescoring failed: {str(exc)[:400]}; {enote}'
    official.data['scoring'] = {'mode': 'reference-table', 'version': table['version'], 'sha256': table['sha256'],
                                'simulator_score': res['simulator_score'], 'score': res['score'],
                                'evidence': c3ref.EVIDENCE_NAME}
    return 'scored', res['score'], '; '.join([enote, c3ref.note_clause(table, res['simulator_score'])])


def preflight_kubectl() -> None:
    """The selected backend's client (``kubectl``, or ``docker`` under the Docker backend) is on PATH."""
    from caesrbench.agentpod.backend import client_binary
    tool = client_binary()
    if shutil.which(tool) is None:
        raise EnvironmentProblem(f'{tool} is not on PATH; run this command in a login shell (bash -lc ...)')


# ------------------------------------------------------------------ --recover-stale
ORDER_LABEL = 'caesrbench-agentpod'
RUN_LABEL = 'caesrbench-agentpod-run'
NAME_PREFIX = 'wb-ap-'
STALE_NOTE_CLEANED = 'stale in_progress: owner process gone; pods cleaned by UID'
STALE_NOTE_NOTHING = 'stale in_progress: owner process gone; no cluster objects recorded for the attempt'
INTENT_FILE_NAMES = ('intents.jsonl', 'sim_intents.jsonl')   # sweep.Intents files (runner/evaluate/companion)


def _labels_of(spec) -> dict:
    return ((spec or {}).get('metadata') or {}).get('labels') or {} if isinstance(spec, dict) else {}


def _name_of(spec) -> str | None:
    return ((spec or {}).get('metadata') or {}).get('name') if isinstance(spec, dict) else None


def collect_attempt_objects(adir: Path, *, dev: bool = True, evals=None) -> dict:
    """Pods and volumes (PVCs) of one attempt as recorded in its directory, and the run prefixes
    (``wb-ap-<run id>-``, each with its order label) under which a listing may find more.

    Development (``dev/``): ``uids.json`` (agent_pod, proxy_pod, sim_pod, agent_pvcs, sim_pvc,
    agent_pod_earlier, sim_attempts), names from ``agent_pod.json``/``proxy_pod.json``/
    ``sim_pod*.json``, ``*_created`` events in ``phases.jsonl`` (written as each object is created),
    the run id in ``run.json`` and the run label of the Pod specs. Evaluation (``eval*/``): every
    ``uids.json`` (``{pods: {name: uid}, pvcs: {name: uid}}``), ``evaluation.json`` ``run_id`` and
    ``cleanup.uids``, run labels and names of ``*_pod.json``/``*.spec.json``, ``*_created`` events of
    every ``phases.jsonl``. ``dev``: include ``dev/``; ``evals``: names of the evaluation
    directories to include (None: all ``eval*``)."""
    adir = Path(adir)
    objs: dict = {}
    prefixes: dict = {}
    names: set = set()          # object names recorded before creation (Pod specs)

    def add(kind, name, uid, source):
        if not name or not uid or not str(name).startswith(NAME_PREFIX):
            return
        objs.setdefault((kind, str(name), str(uid)), set()).add(source)

    def add_prefix(run_id, order, source):
        if run_id and order and str(run_id).startswith(f'{order}-'):
            prefixes.setdefault(f'{NAME_PREFIX}{run_id}-', {'order': order, 'sources': set()})['sources'].add(source)

    dev_dir = adir / 'dev'
    specs = {}
    for f in (sorted(dev_dir.glob('*_pod*.json')) if dev else []):
        spec = read_json(f)
        lab = _labels_of(spec)
        add_prefix(lab.get(RUN_LABEL), lab.get(ORDER_LABEL), f'dev/{f.name} labels')
        specs[f.name] = _name_of(spec)
    try:
        lines = (dev_dir / 'phases.jsonl').read_text().splitlines() if dev else []
    except OSError:
        lines = []
    name_by_uid = {}
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if str(ev.get('event', '')).endswith('_created') and ev.get('name') and ev.get('uid'):
            add('pod', ev['name'], ev['uid'], f'dev/phases.jsonl {ev["event"]}')
            name_by_uid[str(ev['uid'])] = ev['name']
        if isinstance(ev.get('pvcs'), dict):
            for name, uid in ev['pvcs'].items():
                add('pvc', name, uid, f'dev/phases.jsonl {ev.get("event")}')

    def latest_spec(stem):
        cands = [n for n in specs if n == f'{stem}.json' or re.fullmatch(rf'{stem}_(\d+)\.json', n)]
        cands.sort(key=lambda n: int(re.findall(r'_(\d+)\.json$', n)[0]) if re.findall(r'_(\d+)\.json$', n) else 1)
        return specs.get(cands[-1]) if cands else None

    uids = (read_json(dev_dir / 'uids.json') or {}) if dev else {}
    if isinstance(uids, dict):
        for key, stem in (('agent_pod', 'agent_pod'), ('proxy_pod', 'proxy_pod'), ('sim_pod', 'sim_pod')):
            if uids.get(key):
                uid = str(uids[key])
                add('pod', name_by_uid.get(uid) or latest_spec(stem), uid, f'dev/uids.json {key}')
        for key in ('agent_pvcs', 'sim_pvc'):
            for name, uid in (uids.get(key) or {}).items():
                add('pvc', name, uid, f'dev/uids.json {key}')
        for key in ('sim_attempts', 'agent_pod_earlier'):
            items = uids.get(key) or []
            for it in (items if isinstance(items, list) else [items]):
                if isinstance(it, dict):
                    add('pod', it.get('pod') or it.get('name'), it.get('uid'), f'dev/uids.json {key}')
                    add('pvc', it.get('pvc'), it.get('pvc_uid'), f'dev/uids.json {key}')
    run = (read_json(dev_dir / 'run.json') or {}) if dev else {}
    if isinstance(run, dict) and run.get('run_id'):
        add_prefix(run['run_id'], str(run['run_id']).rsplit('-', 1)[0], 'dev/run.json run_id')
    edirs = sorted(p for p in adir.glob('eval*') if p.is_dir() and not p.is_symlink()
                   and (evals is None or p.name in evals))
    for edir in edirs:
        for f in sorted(edir.rglob('phases.jsonl')):
            try:
                elines = f.read_text().splitlines()
            except OSError:
                elines = []
            for line in elines:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if (isinstance(ev, dict) and str(ev.get('event', '')).endswith('_created')
                        and ev.get('name') and ev.get('uid')):
                    add('pod', ev['name'], ev['uid'], f'{f.relative_to(adir).as_posix()} {ev["event"]}')
        for f in sorted(edir.rglob('uids.json')):
            data = read_json(f) or {}
            rel_f = f.relative_to(adir).as_posix()
            for name, uid in ((data.get('pods') or {}) if isinstance(data, dict) else {}).items():
                add('pod', name, uid, rel_f)
            for name, uid in ((data.get('pvcs') or {}) if isinstance(data, dict) else {}).items():
                add('pvc', name, uid, rel_f)
        for f in sorted([*edir.rglob('*_pod.json'), *edir.rglob('*.spec.json')]):
            spec = read_json(f)
            lab = _labels_of(spec)
            add_prefix(lab.get(RUN_LABEL), lab.get(ORDER_LABEL), f'{f.relative_to(adir).as_posix()} labels')
            if _name_of(spec):
                names.add(_name_of(spec))
        ev = read_json(edir / 'evaluation.json') or {}
        if isinstance(ev, dict) and ev.get('run_id'):
            add_prefix(ev['run_id'], str(ev['run_id']).rsplit('-', 1)[0], f'{edir.name}/evaluation.json run_id')
            cu = ((ev.get('cleanup') or {}).get('uids') or {})
            rp = read_json(edir / 'replay_pod.json')
            if cu.get('pod') and _name_of(rp):
                add('pod', _name_of(rp), cu['pod'], f'{edir.name}/evaluation.json cleanup.uids')
    return {'objects': [{'kind': k, 'name': n, 'uid': u, 'sources': sorted(src)} for (k, n, u), src in sorted(objs.items())],
            'prefixes': {p: {'order': v['order'], 'sources': sorted(v['sources'])} for p, v in sorted(prefixes.items())},
            'names': sorted(names | {n for (_, n, _) in objs})}


def cleaned_eval_dirs(adir: Path) -> set:
    """Evaluation directories an earlier --recover-stale cleaned (all objects confirmed gone)."""
    rep = read_json(Path(adir) / 'recover_stale.json') or {}
    done = set()
    for e in (rep.get('entries') or []) if isinstance(rep, dict) else []:
        if e.get('ok') and e.get('kind') == 'stale_evaluation':
            done.update(e.get('eval_dirs') or [])
    return done


def stale_eval_dirs(adir: Path) -> list:
    """Evaluation directories of the attempt that recorded a Pod/volume UID or object name but have
    no ``evaluation.json`` (the command died during the evaluation) and were not cleaned yet. A
    directory without any recorded object (death before any Pod was made) does not count."""
    adir = Path(adir)
    if not adir.is_dir():
        return []
    done = cleaned_eval_dirs(adir)
    out = []
    for edir in sorted(p for p in adir.glob('eval*') if p.is_dir() and not p.is_symlink()):
        if (edir / 'evaluation.json').exists() or edir.name in done:
            continue
        c = collect_attempt_objects(adir, dev=False, evals={edir.name})
        if c['objects'] or c['names']:
            out.append(edir.name)
    return out


def list_by_prefix(kube, order: str, prefix: str) -> tuple[list, str | None]:
    """Pods and PVCs carrying label ``caesrbench-agentpod=<order>`` whose name starts with
    ``prefix`` (the label alone is never enough). Returns ``(objects, namespace)``."""
    out = kube.run(['get', 'pods,pvc', '-l', f'{ORDER_LABEL}={order}', '-o', 'json'])
    if out.returncode != 0:
        raise RuntimeError(f'listing by label failed: {out.stderr.decode(errors="replace")[:300]}')
    items = (json.loads(out.stdout or b'{}') or {}).get('items') or []
    found, ns = [], None
    for it in items:
        meta = it.get('metadata') or {}
        if (meta.get('labels') or {}).get(ORDER_LABEL) != order:
            continue
        name = str(meta.get('name') or '')
        if not name.startswith(prefix):
            continue
        kind = {'Pod': 'pod', 'PersistentVolumeClaim': 'pvc'}.get(it.get('kind'))
        if kind and meta.get('uid'):
            found.append({'kind': kind, 'name': name, 'uid': meta['uid'], 'sources': [f'listing {ORDER_LABEL}={order} prefix {prefix}']})
            ns = ns or meta.get('namespace')
    return found, ns


def cleanup_attempt(kube, adir: Path, *, confirm_timeout: float = 180.0, dev: bool = True, evals=None) -> dict:
    """Delete every recorded object of the attempt with a UID precondition and confirm it gone
    (pods first, then volumes). Objects found only by listing are added when their name starts
    with a recorded run prefix and their name is not a recorded object's name with another UID."""
    coll = collect_attempt_objects(adir, dev=dev, evals=evals)
    objects = [dict(o) for o in coll['objects']]
    known_names = {(o['kind'], o['name']): o['uid'] for o in objects}
    listing, skipped, namespace = [], [], None
    for prefix, info in coll['prefixes'].items():
        found, ns = list_by_prefix(kube, info['order'], prefix)
        namespace = namespace or ns
        for o in found:
            rec_uid = known_names.get((o['kind'], o['name']))
            if rec_uid is None:
                objects.append(o)
                known_names[(o['kind'], o['name'])] = o['uid']
                listing.append(o)
            elif rec_uid != o['uid']:
                skipped.append(dict(o, why=f'same name as a recorded object with uid {rec_uid}; not touched'))
    if objects:
        _ensure_namespace(kube, namespace)
    results = []
    for o in sorted(objects, key=lambda x: (x['kind'] != 'pod', x['name'])):
        res = dict(o)
        try:
            res['deleted'] = bool(kube.delete(o['name'], o['uid'], o['kind']))
        except Exception as exc:  # noqa: BLE001 - e.g. the name now has another UID
            res['delete_error'] = f'{type(exc).__name__}: {exc}'[:500]
        try:
            res['confirmed_gone'] = bool(kube.confirm_gone(o['name'], o['uid'], o['kind'], confirm_timeout))
        except Exception as exc:  # noqa: BLE001
            res['confirmed_gone'] = False
            res['confirm_error'] = f'{type(exc).__name__}: {exc}'[:500]
        results.append(res)
    return {'prefixes': coll['prefixes'], 'objects': results, 'found_by_listing': len(listing),
            'skipped_same_name_other_uid': skipped, 'namespace': getattr(kube, 'namespace', None),
            'all_gone': all(r['confirmed_gone'] for r in results), 'nothing_recorded': not objects}


def _ensure_namespace(kube, namespace: str | None = None) -> None:
    """UID-precondition deletes need the namespace: the listing's, else the kubectl context's."""
    if not getattr(kube, 'namespace', None):
        if namespace is None:
            r = kube.run(['config', 'view', '--minify', '-o', 'jsonpath={..namespace}'])
            namespace = (r.stdout.decode().strip() if r.returncode == 0 else '') or 'default'
        kube.namespace = namespace


def attempt_intent_files(adir: Path, *, dev: bool = True, evals=None) -> list:
    """Every ``intents.jsonl``/``sim_intents.jsonl`` (:data:`INTENT_FILE_NAMES`) below ``dev/`` (when
    ``dev``) and the evaluation directories ``eval*`` (``evals``: their names, None: all), found
    recursively without following symbolic links (same scope as :func:`collect_attempt_objects`)."""
    adir = Path(adir)
    roots = ([adir / 'dev'] if dev else []) + sorted(
        p for p in adir.glob('eval*') if p.is_dir() and not p.is_symlink() and (evals is None or p.name in evals))
    files = []
    for root in roots:
        if root.is_symlink() or not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames.sort()
            for fn in sorted(filenames):
                f = Path(dirpath) / fn
                if fn in INTENT_FILE_NAMES and f.is_file() and not f.is_symlink():
                    files.append(f)
    return files


def sweep_attempt(kube, adir: Path, *, dev: bool = True, evals=None) -> dict:
    """The shared sweep (:func:`caesrbench.agentpod.sweep.sweep_file`, label key :data:`RUN_LABEL`,
    each intent's own name as prefix) over every intents file of :func:`attempt_intent_files`.
    ``clean`` only when every file's result is clean (no file: clean; an exception: ``unknown``)."""
    adir = Path(adir)
    files = attempt_intent_files(adir, dev=dev, evals=evals)
    out = {'files': [f.relative_to(adir).as_posix() for f in files], 'results': {}, 'clean': True}
    if not files:
        return out
    import asyncio
    from caesrbench.agentpod import sweep as sweep_mod
    _ensure_namespace(kube)
    for f in files:
        try:
            res = asyncio.run(sweep_mod.sweep_file(kube, f, label_key=RUN_LABEL))
        except Exception as exc:  # noqa: BLE001 - unknown, never clean
            res = {'clean': False, 'status': 'unknown', 'error': f'{type(exc).__name__}: {exc}'[:500]}
        out['results'][f.relative_to(adir).as_posix()] = res
    out['clean'] = all(r.get('clean') is True for r in out['results'].values())
    return out


def _append_recover_report(adir: Path, entry: dict) -> None:
    """``recover_stale.json`` = ``{schema, entries: [...]}``; a new entry is appended."""
    path = Path(adir) / 'recover_stale.json'
    cur = read_json(path)
    if not isinstance(cur, dict) or not isinstance(cur.get('entries'), list):
        cur = {'schema': 'caesrbench-agentpod/c3-recover-stale/1', 'entries': []}
    cur['entries'].append(entry)
    write_json_atomic(path, cur)


def recover_stale(a, *, slug: str, lpath: Path, kube=None, out=None, lock_fd: int | None = None,
                  command: dict | None = None) -> tuple[int, dict | None]:
    """``--recover-stale``, only while the cell's lock is free:

    * record ``in_progress`` (the owner died): delete that attempt's Pods and volumes by UID
      (development and evaluation), confirm them gone, then record ``infra_error``;
    * record ``submitted_eval_pending`` or ``infra_error`` with stale evaluation directories
      (:func:`stale_eval_dirs`): delete those evaluations' Pods and volumes by UID, confirm them
      gone; the status stays, the note gains ``stale evaluation cleaned by UID: <dir>`` per dir.

    After the cleanup by UID, the shared sweep runs over every intents file of the cleaned
    directories (:func:`sweep_attempt`; ``sweep`` in the entry). Each run appends an entry to
    ``recover_stale.json`` in the attempt directory. Any object not confirmed gone, or any sweep
    result not ``clean`` (false or ``unknown``): exit 8, record unchanged. No intents file (an
    attempt from an older snapshot): only the cleanup by UID and by label + prefix counts.
    Anything else: exit 7, nothing done. ``lock_fd``: the cell lock already held by the caller
    (``execute``; released by it), else taken here. ``command``: where the command ran (the
    entry's ``command``)."""
    records_root = records_root_of(a)
    evidence_root = evidence_root_of(a)
    rpath = record_path(records_root, a.budget, a.task, slug)
    fd = lock_fd if lock_fd is not None else acquire_cell_lock(lpath)
    if fd is None:
        raise NotStale(f'the cell is owned by a running command (lock {lpath} is held); nothing done')
    try:
        old = read_json(rpath)
        if not isinstance(old, dict):
            raise NotStale(f'no record {rpath}; nothing to recover')
        status, n = old.get('status'), old.get('attempt')
        adir = attempt_base(evidence_root, a.budget, a.task, slug) / f'attempt-{n}'
        if status == 'in_progress':
            kind, evals, dev = 'stale_in_progress', None, True
        elif status in ('submitted_eval_pending', 'infra_error'):
            evals = stale_eval_dirs(adir)
            if not evals:
                raise NotStale(f'record {rpath} is {status} and attempt {n} has no stale evaluation; nothing to '
                               f'recover')
            kind, dev = 'stale_evaluation', False
        else:
            raise NotStale(f'record {rpath} is {status}; nothing to recover')
        if kube is None:
            preflight_kubectl()
            from caesrbench.agentpod.backend import get_backend
            kube = get_backend()
        started = utc()
        if adir.is_dir():
            result = cleanup_attempt(kube, adir, dev=dev, evals=evals)
            result['sweep'] = sweep_attempt(kube, adir, dev=dev, evals=evals)
        else:
            result = {'prefixes': {}, 'objects': [], 'found_by_listing': 0, 'skipped_same_name_other_uid': [],
                      'namespace': None, 'all_gone': True, 'nothing_recorded': True, 'attempt_dir_missing': True,
                      'sweep': {'files': [], 'results': {}, 'clean': True}}
        ok = bool(result['all_gone'] and result['sweep']['clean'] is True)
        entry = {'kind': kind, 'record': str(rpath), 'attempt': n, 'attempt_dir': str(adir),
                 'record_status_before': status, 'record_note_before': old.get('note'),
                 'eval_dirs': evals, 'start_utc': started, 'end_utc': utc(), 'host': socket.gethostname(),
                 'ok': ok, **result}
        if command is not None:
            entry['command'] = command
        if adir.is_dir():
            _append_recover_report(adir, entry)
        if not ok:
            if out:
                out(json.dumps({'recover_stale': 'failed', 'not_gone': [o for o in result['objects']
                                                                         if not o['confirmed_gone']],
                                'sweep_not_clean': [f for f, r in result['sweep']['results'].items()
                                                    if r.get('clean') is not True]}, default=str))
            return EXIT_RECOVER_FAILED, old
        rec = dict(old)
        rec.setdefault('rule_score', None)
        if kind == 'stale_in_progress':
            swept_any = any(sw.get('found_by_sweep') for r in result['sweep']['results'].values()
                            for sw in (r.get('sweeps') or {}).values())
            rec.update(status='infra_error', score=None, rule_score=None,
                       note=STALE_NOTE_NOTHING if result['nothing_recorded'] and not swept_any else STALE_NOTE_CLEANED)
        else:
            added = [f'stale evaluation cleaned by UID: {d}' for d in evals]
            rec['note'] = '; '.join([x for x in (old.get('note') or '', *added) if x])
        return EXIT_OK, write_record(rpath, rec)
    finally:
        if lock_fd is None:
            release_cell_lock(fd)


def lock_path(budget: int, task: str, slug: str, root: Path | None = None) -> Path:
    return Path(root or LOCK_ROOT) / str(budget) / task / f'{slug}.lock'


def acquire_cell_lock(path: Path) -> int | None:
    """Non-blocking exclusive flock on the cell's lock file (created if needed, never removed).
    Returns the descriptor (O_CLOEXEC: only the run/evaluate children get it, via pass_fds) or None when another
    process holds it."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def release_cell_lock(fd: int | None) -> None:
    if fd is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def owner_alive(path: Path) -> bool:
    """True when another process holds the cell's lock. A missing lock file means no owner
    (nothing is created to find out)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    except FileNotFoundError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def execute(a, *, repo: Path = REPO, snap_root: Path = SNAP_ROOT, interrupt: Interrupt | None = None,
            runner=None, out=None, kube=None, handover=None, stage2: dict | None = None,
            raw_argv: list | None = None) -> tuple[int, dict | None]:
    """The ``run`` sub-command. Returns ``(exit code, record)``. Real runs (full, --dev-only,
    --eval-only) and --recover-stale hold the cell's lock for their whole duration (released when
    this returns, i.e. at process exit); a held lock refuses the run (exit 3; --recover-stale 7).

    ``handover`` (first stage; :func:`exec_handover` from the command line, None = everything in
    this process as library callers and most tests use it): called with ``raw_argv`` once the
    lock is held and the snapshot is ready; it does not return (a test double returns the second
    stage's exit code, and the record slot is :data:`HANDED`). ``stage2``: the hand-over marker of
    the second stage (lock and snapshot come from it; it never hands over again)."""
    check_args(a)
    if not getattr(a, 'recover_stale', False):
        scoring_of(a)                       # a bad mode or table: usage error before anything else
    slug = slug_of(a)
    lpath = lock_path(a.budget, a.task, slug)
    if stage2 is not None:
        handover = None
        if Path(stage2.get('root') or '').resolve() != Path(repo).resolve():
            raise UsageError(f'hand-over marker names workspace {stage2.get("root")!r}, this command works in {repo}')
    if getattr(a, 'recover_stale', False):
        fd = adopt_lock(stage2, lpath) if stage2 is not None else acquire_cell_lock(lpath)
        if fd is None:
            raise NotStale(f'the cell is owned by a running command (lock {lpath} is held); nothing done')
        try:
            command = command_origin(repo=repo, marker=stage2)
            if handover is not None:
                sha = resolve_commit(repo, a.commit)
                try:
                    snap = _first_stage_snapshot(repo, sha, snap_root)
                except (SnapshotError, OSError) as exc:
                    raise EnvironmentProblem(f'source snapshot of {sha} failed: {exc}') from None
                if not handover_supported(snap['dir']):
                    raise UsageError(predates_message(snap['dir'], sha))
                return _handover(handover, raw_argv, repo, snap, fd, lpath), HANDED
            return recover_stale(a, slug=slug, lpath=lpath, kube=kube, out=out, lock_fd=fd, command=command)
        finally:
            release_cell_lock(fd)
    if a.plan_only:
        return _execute(a, repo=repo, snap_root=snap_root, interrupt=interrupt, runner=runner, out=out,
                        lpath=lpath)
    _pruned_check_before_lock(a)          # A: a pruned D8/D9 attempt, before the lock and anything else
    fd = adopt_lock(stage2, lpath) if stage2 is not None else acquire_cell_lock(lpath)
    if fd is None:
        raise RefusedError(f'another command is running for this cell (lock {lpath} is held)')
    try:
        prepared, command = None, command_origin(repo=repo, marker=stage2)
        if stage2 is not None:
            prepared = {'commit': stage2['commit'], 'dir': Path(stage2['snapshot']),
                        'created': bool(stage2.get('created')), 'seconds': stage2.get('seconds')}
        elif handover is not None:
            interrupt = interrupt or Interrupt()
            first = _first_stage(a, repo=repo, snap_root=snap_root, interrupt=interrupt)
            if first.get('why') is None:
                return _handover(handover, raw_argv, repo, first, fd, lpath), HANDED
            prepared, command = first, command_origin(repo=repo, why=first['why'])
        return _execute(a, repo=repo, snap_root=snap_root, interrupt=interrupt, runner=runner, out=out,
                        lpath=lpath, lock_fd=fd, prepared=prepared, command=command)
    finally:
        release_cell_lock(fd)


def _handover(handover, raw_argv, repo, snap, fd, lpath) -> int:
    try:
        return handover(list(sys.argv[1:] if raw_argv is None else raw_argv), root=repo, snap=snap, lock_fd=fd,
                        lock=lpath)
    except HandoverUnsupported as exc:      # exec_handover checks again; _first_stage decided already
        raise UsageError(str(exc)) from None


def _first_stage_snapshot(repo: Path, sha: str, snap_root: Path) -> dict:
    t0 = time.monotonic()
    snap, created = ensure_snapshot(repo, sha, snap_root)
    return {'commit': sha, 'dir': snap, 'created': created, 'seconds': round(time.monotonic() - t0, 3)}


def _first_stage(a, *, repo: Path, snap_root: Path, interrupt: Interrupt) -> dict:
    """First stage of a run (lock held): the checks ``_execute`` makes before anything is written
    (they raise as there: 3, 7, 6, 5, 2), then the snapshot. Returns the snapshot dict; with
    ``why`` set the command goes on in this process (``_execute`` uses this snapshot, or records
    its ``error``): the snapshot could not be built (recorded ``infra_error``, exit 5, as before), the
    attempt's own snapshot of an ``--eval-only`` predates the hand-over, or a signal came."""
    cell = _cell_state(a, repo)
    _check_cell_state(a, cell)
    if eval_accepted_switch(a):
        _session_switch_info(a, cell, lock_held=True, repo=repo)    # refused before the snapshot is built
    preflight_kubectl()
    sha, own = _target_commit(a, repo, cell['base'], cell['n'])
    try:
        snap = _first_stage_snapshot(repo, sha, snap_root)
    except (SnapshotError, OSError) as exc:
        return {'commit': sha, 'dir': None, 'error': exc, 'why': f'source snapshot of {sha} failed'}
    if not handover_supported(snap['dir']):
        if not own:
            raise UsageError(predates_message(snap['dir'], sha))
        snap['why'] = f"the attempt's own snapshot (commit {sha}) predates the hand-over"
    elif eval_accepted_switch(a) and not eval_accepted_supported(snap['dir']):
        if not own:
            raise UsageError(f'the snapshot {snap["dir"]} (commit {sha}) predates {SESSION_SWITCH} (its '
                             f'c3_official.py does not know the switch); use a later --commit')
        snap['why'] = f"the attempt's own snapshot (commit {sha}) predates {SESSION_SWITCH}"
    elif guarded_eval_rerun(a, cell['old']) and not rerun_guard_supported(snap['dir']):
        if not own:
            raise UsageError(f'the snapshot {snap["dir"]} (commit {sha}) predates the re-evaluation guard (its '
                             f'c3_official.py does not know {ACCEPT_SWITCH}); use a later --commit')
        snap['why'] = f"the attempt's own snapshot (commit {sha}) predates the re-evaluation guard"
    elif interrupt.hit:
        snap['why'] = f'interrupted by {",".join(interrupt.signals)} before the hand-over'
    if snap.get('why') is None:     # the snapshot's code will score the run
        check_scoring_snapshot(a, snap['dir'], sha)
    return snap


def _session_switch_info(a, cell: dict, *, lock_held: bool, repo: Path) -> dict:
    """Conditions of ``--eval-accepted-after-session-error`` for the cell (read only); raises
    :class:`UsageError` (exit 2, nothing done) when one fails."""
    have = existing_attempts(cell['base'])
    adir = Path(cell['base']) / f'attempt-{cell["n"]}'
    info, why = session_error_checks(cell['rpath'], cell['old'], adir, cell['n'], have[-1] if have else None,
                                     getattr(a, 'reason', None), lock_held=lock_held, repo=repo)
    if info is None:
        raise UsageError(session_error_refusal(why))
    return info


def _cell_state(a, repo: Path) -> dict:
    """What ``_execute`` and the first stage read about the cell before anything is written."""
    slug = slug_of(a)
    records_root = records_root_of(a)
    evidence_root = evidence_root_of(a)
    rpath = record_path(records_root, a.budget, a.task, slug)
    base = attempt_base(evidence_root, a.budget, a.task, slug)
    old = read_json(rpath)
    if a.dry_run:
        agent_args = (fake_agent_args(a.fake_script, fake_files_for(a.fake_script, a.fake_file))
                      if a.fake_script else [])
    else:
        agent_args = real_agent_args(slug)          # raises until the routes are connected
    status_old = old.get('status') if isinstance(old, dict) else None
    refused = refusal_reason(a, status_old, rpath, old)
    if a.eval_only:
        have = existing_attempts(base)
        n = a.attempt if a.attempt is not None else (have[-1] if have else None)
        if n is None or n not in have:
            raise MissingAttempt(f'--eval-only: no attempt {n} under {base}')
    else:
        n = a.attempt if a.attempt is not None else next_attempt(base)
    prev = a.attempt if (a.eval_only and a.attempt) else (old or {}).get('attempt') if isinstance(old, dict) else None
    stale_dirs = stale_eval_dirs(base / f'attempt-{n if a.eval_only else prev}') if (a.eval_only or prev) else []
    return {'slug': slug, 'records_root': records_root, 'evidence_root': evidence_root, 'rpath': rpath, 'base': base,
            'old': old, 'agent_args': agent_args, 'refused': refused, 'n': n, 'prev': prev, 'stale_dirs': stale_dirs}


def _check_cell_state(a, cell: dict) -> None:
    if cell['refused']:
        raise RefusedError(cell['refused'])
    if cell['stale_dirs']:
        raise StaleEvaluation(f'attempt {cell["n"] if a.eval_only else cell["prev"]} has a stale evaluation '
                              f'{cell["stale_dirs"]} (its command died with Pods recorded): run --recover-stale first')


def _target_commit(a, repo: Path, base: Path, n) -> tuple[str, bool]:
    """``(sha, the attempt's own)``: ``--commit`` (default HEAD); ``--eval-only`` without
    ``--commit``: the commit in the attempt's ``official.json`` (its own sources)."""
    sha = resolve_commit(repo, a.commit)
    if a.eval_only and not a.commit:
        prior = read_json(Path(base) / f'attempt-{n}' / 'official.json')
        if isinstance(prior, dict) and prior.get('commit'):
            return prior['commit'], True
    return sha, False


def _execute(a, *, repo: Path = REPO, snap_root: Path = SNAP_ROOT, interrupt: Interrupt | None = None,
             runner=None, out=None, lpath: Path | None = None, lock_fd: int | None = None,
             prepared: dict | None = None, command: dict | None = None) -> tuple[int, dict | None]:
    """``prepared``: the snapshot the first stage built (``commit``, ``dir``, ``created``,
    ``seconds``; ``error`` when it failed), not built again. ``command``: ``official.json``
    ``command`` (default: in-process)."""
    out = out or (lambda text: print(text, flush=True))
    lock_fds = (lock_fd,) if lock_fd is not None else ()     # handed to the run/evaluate children only
    interrupt = interrupt or Interrupt()
    runner = runner or run_child
    command = command or command_origin(repo=repo)
    cell = _cell_state(a, repo)
    slug, records_root, evidence_root, rpath, base, old, agent_args, refused, n, stale_dirs = (
        cell[k] for k in ('slug', 'records_root', 'evidence_root', 'rpath', 'base', 'old', 'agent_args', 'refused',
                          'n', 'stale_dirs'))
    if getattr(a, 'plan_only', False):
        doc = plan(a, repo=repo, snap_root=snap_root, slug=slug, rpath=rpath, base=base, n=n,
                   agent_args=agent_args, evidence_root=evidence_root, old=old, out=out, lpath=lpath)
        return (EXIT_REFUSED if refused else EXIT_NOT_STALE if stale_dirs else EXIT_OK), doc
    _check_cell_state(a, cell)
    if a.eval_only and not eval_accepted_switch(a):     # A again (second stage, library callers)
        why = pruned_copy_refusal(a.task, base / f'attempt-{n}')
        if why:
            raise UsageError(why)
    # --eval-accepted-after-session-error: every condition again, before anything is written
    override = (_session_switch_info(a, cell, lock_held=lock_fd is not None, repo=repo)
                if eval_accepted_switch(a) else None)
    preflight_kubectl()
    sha = prepared['commit'] if prepared else _target_commit(a, repo, base, n)[0]
    tmpdir = evidence_root / 'tmp'
    tmpdir.mkdir(parents=True, exist_ok=True)

    if a.eval_only:
        adir = base / f'attempt-{n}'
        dev_dir = adir / 'dev'
        eval_dir = adir / 'eval' if not (adir / 'eval').exists() else next_eval_dir(adir)
        tag = eval_dir.name
        off_path = adir / f'official-{tag}.json'
        prior = read_json(adir / 'official.json')
        prior = prior if isinstance(prior, dict) else {}
        started =(old or {}).get('started_utc') if (old or {}).get('attempt') == n else None
        seconds = agent_seconds(a)
        rec = new_record(task=a.task, slug=slug, dry_run=a.dry_run, budget=a.budget, attempt=n, commit=sha,
                         run_dir=dev_dir, started_utc=started or prior.get('start_utc') or utc(), repo=repo,
                         node=a.node)
    else:
        adir = make_attempt_dir(base, n)
        dev_dir, eval_dir, tag = adir / 'dev', adir / 'eval', 'eval'
        off_path = adir / 'official.json'
        seconds = agent_seconds(a)
        rec = new_record(task=a.task, slug=slug, dry_run=a.dry_run, budget=a.budget, attempt=n, commit=sha,
                         run_dir=dev_dir, started_utc=utc(), repo=repo, node=a.node)
    # B: --eval-only --rerun of a settled record keeps the record as it was
    # (byte copy) before anything else is written; finish() decides against it.
    guard = None
    if guarded_eval_rerun(a, old) and isinstance(old, dict) and old.get('status') in SETTLED and rpath.is_file():
        saved = adir / f'record-before-{tag}.json'
        data, parsed = save_record_before(rpath, saved)
        guard = {'path': saved, 'bytes': data, 'old': parsed if parsed is not None else old}
    # C: --rerun opening a new attempt keeps the record it replaces (byte copy) before in_progress is written
    replaced_sentence = ''
    if not a.eval_only and a.rerun and rpath.is_file():
        saved = adir / REPLACED_RECORD
        _, parsed = save_record_before(rpath, saved)
        parsed = parsed or {}
        replaced_sentence = (f'previous record (attempt {parsed.get("attempt")}, {parsed.get("status")}, score '
                             f'{_score_text(parsed.get("score"))}) kept in {rel(saved, repo)}')
    prefix = note_prefix_of(a)
    session_sentence = ''
    if override is not None:        # the record as it was (byte copy) and the marker, before any other write
        reason = ' '.join(a.reason.split())
        save_before_session_error_eval(rpath, adir, override, reason, repo)
        session_sentence = session_error_sentence(override, reason)
    official = Official(off_path, {
        'task': a.task, 'model_slug': slug, 'budget_seconds': a.budget, 'attempt': n, 'commit': sha,
        'dry_run': bool(a.dry_run), 'eval_only': bool(a.eval_only),
        'dev_only': bool(getattr(a, 'dev_only', False)), 'record': str(rpath),
        'agent_seconds': seconds, 'record_node': a.node,
        'attempt_dir': str(adir), 'node': socket.gethostname(), 'start_utc': utc(), 'pid': os.getpid(),
        'argv': list(sys.argv[1:]), 'command': command})
    if override is not None:
        official.data['eval_accepted_after_session_error'] = {
            'reason': ' '.join(a.reason.split()), 'final_n': override['final_n'],
            'final_sha256': override['final_sha256'], 'final_copy': rel(override['final_copy'], repo),
            'development_error': override['development_error'],
            'budget_used_fraction': override['budget_used_fraction'], 'retry': override['retry'],
            'saved_record': SESSION_ERROR_SAVED, 'marker': SESSION_ERROR_MARKER}
        official.save()

    conf_state = {'result': None, 'note': ''}
    origin_note = command_sentence(command, sha)
    # the agent container was OOM-killed (verdict, final n, evaluation started)
    oom = {'v': None, 'n': None, 'evaluated': False}

    def oom_note(status) -> str:
        if oom['v'] is None:
            return ''
        no_sub = family(a.task) != 'D7' and oom['n'] is None
        stage = ('no_submission' if no_sub else 'pending' if status == 'submitted_eval_pending'
                 else 'evaluated' if oom['evaluated'] else 'not_evaluated')
        return oom_sentence(oom['v'], family(a.task), stage, oom['n'])

    def dev_usable(note_go: tuple) -> tuple[bool, str]:
        """``classify_dev`` and, for an unusable development, the agent-Pod verdict (not with the
        switch, whose own conditions decide). OOM kill -> usable; other Pod ends -> facts in the note."""
        go, dnote = note_go
        if go or override is not None:
            return go, dnote
        v = agent_pod_end_verdict(dev_dir)
        if v['kind'] == 'none':
            return go, dnote
        official.data['agent_pod_end'] = {
            'verdict': v['kind'], 'why': v['why'], 'facts': v['facts'], 'agent_pod_end': v['agent_pod_end'],
            'development_error': v['development_error'], 'development_note': dnote,
            'budget_used_fraction': v['budget_used_fraction']}
        official.save()
        if v['kind'] != 'oom':
            return False, f'{dnote}; {v["note"]}'
        oom['v'], oom['n'] = v, last_accepted_n(dev_dir)
        run = read_json(dev_dir / 'run.json')
        gone = run.get('cleanup_all_gone') if isinstance(run, dict) else None
        return True, ('' if gone is True else f'development cleanup_all_gone={gone}')

    def finish(status, score=None, note='', rule_score=None, code=EXIT_OK):
        overlay = sim_overlay_facts(dev_dir, eval_dir)       # simulator source overlays
        if overlay['sets']:
            official.data['sim_overlay'] = overlay
        note = '; '.join(x for x in (note, overlay['note'], conf_state['note'], origin_note, session_sentence,
                                     oom_note(status), replaced_sentence) if x)
        if guard is not None and not same_result(guard['old'], status, score, rule_score):
            prev = guard['old']
            if not accept_changed(a):
                # not applied: the record goes back to its saved bytes; the new result stays in the evidence
                _write_bytes_atomic(rpath, guard['bytes'])
                official.data['eval_only_rerun_not_applied'] = {
                    'status': status, 'score': score, 'rule_score': rule_score, 'note': note,
                    'record_status': prev.get('status'), 'record_score': prev.get('score'),
                    'record_kept': rel(rpath, repo), 'saved_record': guard['path'].name}
                official.data.update(final_status=status, final_score=score, end_utc=utc(), exit_code=EXIT_REFUSED,
                                     record_unchanged=True)
                official.save()
                print(f'refused: --eval-only --rerun of {prev.get("status")} record {rpath} (score '
                      f'{_score_text(prev.get("score"))}) gave {status} (score {_score_text(score)}): not applied, the '
                      f'record is unchanged (saved in {guard["path"]}); to apply it add {ACCEPT_SWITCH} --reason '
                      f'TEXT', file=sys.stderr, flush=True)
                return EXIT_REFUSED, prev
            reason = ' '.join(str(a.reason).split())
            note = '; '.join(x for x in (note, (
                f'replaces a {prev.get("status")} record (score {_score_text(prev.get("score"))}) by {ACCEPT_SWITCH}: '
                f'{reason}; old record kept in {rel(guard["path"], repo)}')) if x)
            official.data['eval_only_rerun_applied'] = {
                'reason': reason, 'record_status': prev.get('status'), 'record_score': prev.get('score'),
                'saved_record': guard['path'].name}
        rec.update(status=status, score=score, rule_score=rule_score, note=note)
        doc = write_record(rpath, rec, prefix)
        official.data.update(final_status=status, final_score=score, end_utc=utc(), exit_code=code)
        if status in FINAL_STATUSES or status == 'submitted_eval_pending':
            try:
                plan = cleanup_plan(adir, status)
                write_json_atomic(adir / 'cleanup_plan.json', plan)
                official.data['cleanup_plan'] = plan['totals']
            except OSError as exc:
                official.data['cleanup_plan_error'] = f'{type(exc).__name__}: {exc}'[:300]
        official.save()
        if status in FINAL_STATUSES or status == 'submitted_eval_pending':
            try:
                write_report(adir, doc, conformance=conf_state['result'])
            except Exception as exc:  # noqa: BLE001 - the report never changes the outcome
                official.data['report_error'] = f'{type(exc).__name__}: {exc}'[:300]
                official.save()
        return code, doc

    try:
        if not a.eval_only:
            write_record(rpath, rec, prefix)
        # ---- snapshot
        t0 = time.monotonic()
        s = official.step('snapshot')
        try:
            if prepared and prepared.get('error') is not None:
                raise prepared['error']
            if prepared:
                snap, created = Path(prepared['dir']), bool(prepared.get('created'))
            else:
                snap, created = ensure_snapshot(repo, sha, snap_root)
        except (SnapshotError, OSError) as exc:
            official.end(s, t0, ok=False, error=str(exc)[:500])
            return finish('infra_error', note=f'snapshot failed: {exc}'[:600], code=EXIT_ENVIRONMENT)
        official.end(s, t0, ok=True, snapshot=str(snap), created=created,
                     **({'built_by': 'the first stage (work-tree command)',
                         'first_stage_seconds': prepared.get('seconds')} if prepared else {}))
        env = child_env(snap, tmpdir)
        env_rec = {k: env[k] for k in ('PYTHONPATH', 'PYTHONDONTWRITEBYTECODE', 'TMPDIR')}
        notes = []
        if interrupt.hit:
            return finish('infra_error', note=f'被中断 (interrupted by {",".join(interrupt.signals)}) before development',
                          code=EXIT_INTERRUPTED)
        # ---- development
        if not a.eval_only:
            argv = dev_argv(a.task, dev_dir, agent_seconds(a), agent_args=agent_args)
            t0 = time.monotonic()
            s = official.step('development', argv=argv, cwd=str(snap), env=env_rec)
            rc = runner(argv, cwd=snap, env=env, console=adir / 'dev.console', interrupt=interrupt,
                        pass_fds=lock_fds)
            go, dnote = dev_usable(classify_dev(dev_dir))
            apply_facts(rec, dev_facts(dev_dir, agent_seconds(a)), a.dry_run)
            official.end(s, t0, rc=rc, usable=go, note=dnote, signals=list(interrupt.signals))
            if (dev_dir / 'run.json').exists():
                # conformance check of the development run (all modes; never changes the status)
                t0 = time.monotonic()
                s = official.step('conformance')
                conf = run_conformance(snap, dev_dir, adir, tmpdir=tmpdir)
                conf_state.update(result=conf, note=conformance_note(conf.get('counts')))
                official.data['conformance'] = conf
                official.end(s, t0, rc=conf.get('rc'), counts=conf.get('counts'))
            if interrupt.hit:
                return finish('infra_error', note=f'被中断 (interrupted by {",".join(interrupt.signals)}) during '
                                                  f'development; {dnote}', code=EXIT_INTERRUPTED)
            if not go:
                return finish('infra_error', note=dnote)
            if not a.dry_run:
                verdict, rec['effort'], cnote = check_actual_model(dev_dir, slug, adir, snap, tmpdir=tmpdir)
                official.data['effort_check'] = {'verdict': verdict, 'effort': rec['effort']}
                if verdict == 'mismatch':
                    return finish('error', note='; '.join([cnote, 'not evaluated', *([dnote] if dnote else [])]))
                if cnote:
                    notes.append(cnote)
            if dnote:
                notes.append(dnote)
            rec.update(status='submitted_eval_pending', note='; '.join(notes))
            write_record(rpath, rec, prefix)
        else:
            apply_facts(rec, dev_facts(dev_dir, a.budget), a.dry_run)
            # keep what --recover-stale added to the record (stale evaluations cleaned by UID) and the
            # development's conformance counts (--eval-only does not run the check again)
            for part in str((old or {}).get('note') or '').split('; '):
                if part.startswith('stale evaluation cleaned by UID: '):
                    notes.append(part)
                elif part.startswith('conformance: ') and not conf_state['note']:
                    conf_state['note'] = part
            go, dnote = dev_usable(classify_dev(dev_dir))
            if not go and override is None:
                return finish('infra_error', note=f'eval-only on an unusable development run: {dnote}')
            if not go:          # the agent-container error the switch accepted (its sentence ends the note)
                dnote = ''
            if not a.dry_run:
                verdict, rec['effort'], cnote = check_actual_model(dev_dir, slug, adir, snap, tmpdir=tmpdir)
                official.data['effort_check'] = {'verdict': verdict, 'effort': rec['effort']}
                if verdict == 'mismatch':
                    return finish('error', note=f'{cnote}; not evaluated')
                if cnote:
                    notes.append(cnote)
            if dnote:
                notes.append(dnote)
        # ---- which submission
        fam = family(a.task)
        if fam == 'D7':
            submission = dev_dir
            why = d7_oom_episode(dev_dir) if oom['v'] is not None else ''
            if why:
                return finish('infra_error', note='; '.join([f'agent container OOM-killed but {why}', *notes]))
        else:
            kind, submission, snote = final_submission(dev_dir)
            official.data['final_submission'] = {'kind': kind, 'path': str(submission) if submission else None,
                                                 'note': snote}
            official.save()
            if kind == 'none' and check_unavailable(dev_dir):
                return finish('infra_error', note='; '.join([check_unavailable_note(dev_dir), snote, *notes]))
            if kind == 'none' and oom['v'] is not None and oom['n'] is not None:
                return finish('error', note='; '.join([f'final submission: {snote}, but submission #{oom["n"]} '
                                                       'was accepted', *notes]))
            if kind == 'none':
                rule = NO_SUBMISSION_RULES[fam]
                return finish('invalid_submission', note='; '.join([rule['note'], snote, *notes]),
                              rule_score=rule['rule_score'])
            if kind != 'ok':
                return finish('error', note='; '.join([f'final submission: {snote}', *notes]))
            if override is not None and Path(submission) != Path(override['final_copy']):
                return finish('error', note='; '.join([f'final submission {submission} is not the checked copy '
                                                       f'{override["final_copy"]}', *notes]))
            if oom['v'] is not None and (oom['n'] is None or submission.name != f'{oom["n"]:02d}-explicit'):
                return finish('error', note='; '.join([f'{snote} is not the last accepted submission '
                                                       f'(#{oom["n"]})', *notes]))
            notes.append(snote)
        # ---- --dev-only: stop before the evaluation
        if getattr(a, 'dev_only', False):
            return finish('submitted_eval_pending', note='; '.join(['dev-only: evaluation pending', *notes]))
        # ---- evaluation
        if interrupt.hit:
            return finish('infra_error', note=f'被中断 (interrupted by {",".join(interrupt.signals)}) before evaluation',
                          code=EXIT_INTERRUPTED)
        argv = eval_argv(a.task, submission, eval_dir)
        rec['eval_dir'] = rel(eval_dir, repo)
        oom['evaluated'] = True
        t0 = time.monotonic()
        s = official.step('evaluation', argv=argv, cwd=str(snap), env=env_rec, out_dir=tag)
        rc = runner(argv, cwd=snap, env=env, console=adir / f'{tag}.console', interrupt=interrupt,
                    pass_fds=lock_fds)
        ev = read_json(eval_dir / 'evaluation.json')
        status, score, rule_score, enote, cause = classify_evaluation_full(a.task, ev, rc=rc, interrupted=interrupt.hit,
                                                                          eval_dir=eval_dir)
        if status == 'scored':      # the reference step table (default mode)
            status, score, enote = rescore_scored(a, a.task, eval_dir, dev_dir, score, enote, official)
        if cause is not None:    # the agent-caused invalid run, next to the record's note
            write_json_atomic(adir / invalid_cause_name(tag),
                              {**cause, 'task': a.task, 'utc': utc(), 'eval_dir': rel(eval_dir, repo)})
        official.end(s, t0, rc=rc, status=status, score=score, note=enote, signals=list(interrupt.signals))
        if interrupt.hit and status != 'scored':
            enote = f'被中断 (interrupted by {",".join(interrupt.signals)}) during evaluation; {enote}'
        return finish(status, score, '; '.join([enote, *notes]), rule_score,
                      code=EXIT_INTERRUPTED if interrupt.hit else EXIT_OK)
    except Exception as exc:  # noqa: BLE001 - recorded; exit code EXIT_INTERNAL
        official.data['exception'] = f'{type(exc).__name__}: {exc}'[:1000]
        return finish('error', note=f'command error: {type(exc).__name__}: {exc}'[:600], code=EXIT_INTERNAL)


def main(argv=None, *, handover=None, stage2: dict | None = None) -> int:
    """``handover``: the first stage's hand-over (:func:`exec_handover` from :func:`cli`; None =
    everything in this process). ``stage2``: the checked hand-over marker of the second stage."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    ap = build_parser()
    a = ap.parse_args(raw_argv)
    if a.cmd == 'report':                     # read-only: no file written, no cluster, no hand-over
        print(report_table(a.records_root, a.evidence_root))
        return EXIT_OK
    interrupt = Interrupt()
    interrupt.install()
    try:
        code, rec = execute(a, interrupt=interrupt, handover=handover, stage2=stage2, raw_argv=raw_argv,
                            **({'repo': Path(stage2['root'])} if stage2 else {}))
        if rec is HANDED:                     # only a test double of the hand-over returns
            return code
    except EnvironmentProblem as exc:
        print(f'stopped: {exc}', file=sys.stderr)
        return EXIT_ENVIRONMENT
    except MissingAttempt as exc:
        print(f'stopped: {exc}', file=sys.stderr)
        return EXIT_NO_ATTEMPT
    except NotStale as exc:
        print(f'refused: {exc}', file=sys.stderr)
        return EXIT_NOT_STALE
    except UsageError as exc:
        refused = isinstance(exc, RefusedError)
        print(f'{"refused" if refused else "usage error"}: {exc}', file=sys.stderr)
        if not refused:
            return EXIT_USAGE
        rp = None
        try:
            rp = record_path(records_root_of(a),
                             a.budget, a.task, slug_of(a))
        except Exception:  # noqa: BLE001
            pass
        old = read_json(rp) if rp else None
        print(json.dumps(old if isinstance(old, dict) else None, sort_keys=True))
        return EXIT_REFUSED
    if not a.plan_only:            # --plan-only: the plan's last two lines are printed by plan()
        print(json.dumps(rec, sort_keys=True))
    return code


def cli(module_file: str = __file__) -> int:
    """The command line. Without the marker: the first stage (hands over by ``exec``). With it:
    the second stage, after checking that this module and the ``caesrbench`` package really were
    loaded from the marker's snapshot (a stray ``caesrbench`` in the current directory would
    shadow it) and that the workspace root was taken from the marker, and after removing the
    marker from the environment so that no child sees it. A bad marker: exit 2."""
    raw = os.environ.pop(HANDOVER_ENV, None)
    if raw is None:
        return main(handover=exec_handover)
    try:
        marker = json.loads(raw)
        if not isinstance(marker, dict) or any(k not in marker for k in ('v', 'pid', 'root', 'snapshot', 'commit',
                                                                         'lock', 'lock_fd')):
            raise UsageError(f'incomplete marker {raw[:200]!r}')
        snap = Path(marker['snapshot']).resolve()
        import caesrbench
        for f in (module_file, caesrbench.__file__):
            if snap not in Path(f).resolve().parents:
                raise UsageError(f'{f} is not inside the hand-over snapshot {snap}')
        if REPO != Path(marker['root']).resolve():
            raise UsageError(f'workspace root {REPO} is not the marker\'s {marker["root"]}')
    except (ValueError, KeyError, TypeError, UsageError) as exc:
        print(f'usage error: invalid hand-over marker: {exc}', file=sys.stderr)
        return EXIT_USAGE
    return main(stage2=marker)


if __name__ == '__main__':
    sys.exit(cli())
