"""Host-side session loop for an agent running inside the agent Pod.

The controller keeps the clock. Everything inside the container is driven by
short ``env.exec`` calls; there is no trusted process in the agent Pod.

Uses only the public ``AgentPodEnvironment`` methods ``exec``,
``download_dir``, ``download_file``, ``put_file_bytes`` and ``kill_all``
(sync or async).

Callbacks (sync or async; sync ones run in a worker thread):

* ``validate(path: pathlib.Path) -> tuple[bool, str]`` -- ``path`` is the
  host copy of ``/work/submission``; returns ``(ok, reason)``.
* ``resume(exit_code: int | None) -> list[str] | None`` -- called at most once,
  when the agent CLI exits while no submission has been accepted (and more than
  ``resume_min_remaining`` seconds remain); returns the argv of the
  continuation command (run with the same ``agent_env``), or ``None`` to skip.
* ``on_clock_start(deadline_epoch: float)`` -- optional; called right after
  ``deadline.json`` is written and before the agent starts, with the exact
  session deadline (Unix seconds, not rounded), so companions such as a
  simulator front end share the session deadline. An exception ends the
  session with ``exit_reason = "error"`` (the agent never starts).

Submitting and finishing are separate. ``caesrbench-submit`` asks
for the current ``/work/submission`` to be copied and validated; the session
continues after ACCEPTED and after REJECTED. Every copy is kept on the host
(``keep_all_submissions``, default True). With
``keep_all_submissions=False`` only the latest accepted copy is kept (older accepted and
rejected explicit copies are removed by exact path; their sha256, size and file list stay
in the record). Either way the final submission is the last ACCEPTED one, never a later
rejected copy. ``caesrbench-finish``
ends the session (``ended_by = "finish"``); the session also ends when the agent
CLI exits (``cli_exit``) or at the deadline (``deadline``; processes are ended
first). The final submission is the last accepted one (``final.source =
"explicit"``); with none, the current content is submitted once
(``auto_finish``/``auto_exit``/``auto_deadline``). Requests after the end are
ignored.

Tasks without submission (``has_submission=False``): ``validate`` may be
``None``; a submit request is answered ``no_submission`` (``caesrbench-submit`` prints
``NO SUBMISSION: ...`` and exits 4), recorded as the event ``submit_refused_no_submission``,
nothing is copied out; there is no resume and no automatic submission; ``final`` is ``None``,
``submissions`` is ``[]``; the reminder mark file carries :data:`REMIND_TEXT_NO_SUBMISSION`
(``reminder.sh`` prints the mark file's first line when it is not empty).

No early end: with ``finish_lead`` set (seconds before the deadline from which
the agent may end the session; ``None`` = no restriction, the default) and a task with a
submission, ``caesrbench-finish`` is refused while more than ``finish_lead`` seconds remain
(answer ``status = "refused"``; ``caesrbench-finish`` prints the :func:`not_yet_text` message
and exits 5; event ``finish_refused_early``); the session continues and a later request is
served normally. A CLI exit while more than ``finish_lead`` seconds remain does not end the
session: ``resume(exit_code, message)`` (or ``resume(exit_code)`` when it takes one argument)
starts the CLI again with :func:`early_exit_text`, at most ``early_exit_resumes`` times (event
``early_exit_resumed``). After that limit, without a resume function, or when it returns
nothing, the session ends with ``ended_by = "cli_exit"`` and ``early_exit = True``
(``early_exit_reason``: ``resume_limit``, ``no_resume``, ``resume_failed``). Exits inside the
window follow the one-resume rule above. ``deadline.json`` carries ``finish_epoch`` (container
clock) for ``caesrbench-time``; the reminder mark file carries :func:`remind_text_finish`.

Companion end: ``end_requested()`` (optional, synchronous, must not block) is
asked every poll iteration; it returns ``None`` or a non-empty string, or a
``(companion name, string)`` pair. A non-empty string ends the session like
``caesrbench-finish`` (no answer file is written): ``ended_by = exit_reason = "companion"``,
event ``companion_end_requested``; with a submission and nothing accepted the current
content is submitted once (``auto_finish``). An exception is recorded once
(``end_requested_error``) and counts as ``None``.

Evidence written to ``evidence_dir``: ``events.jsonl``, ``result.json``,
``submissions/NN-<mode>/`` (every copy; kept copies only when ``keep_all_submissions`` is off), ``submissions/NN-<mode>.files.json``
(file list of every copy), ``agent_logs/`` (via :mod:`trace`), ``summary.json``.
Values of ``agent_env`` are passed only through ``exec(env=...)``. The values of
the secret variables (``secret_env`` names; all of ``agent_env`` when ``None``)
are redacted from every evidence file the session writes, and every copied
submission is scanned for them (:func:`trace.scan_and_redact`): a hit replaces the
value in the host copy, records only file names and counts, and marks the result
``failure = "secret_in_evidence"``.

How a session ends (this paragraph overrides older wording above):
``caesrbench-finish`` is the only way for the agent to end the session before the deadline;
for a task with a submission it is served only after a submission has been accepted, otherwise
it is refused (``NO_SUBMISSION_YET_TEXT``, event ``finish_refused_no_submission``). A CLI that
exits, whatever its exit code, is started again with :func:`cli_exit_text` (at most
``early_exit_resumes`` times, not when ``remaining <= resume_min_remaining``, only when a
``resume`` function exists); when it cannot be started again the session ends with
``ended_by = "cli_exit"`` and ``early_exit_reason`` (``no_resume``, ``resume_limit``,
``resume_failed``, ``too_little_time``), with the automatic submission if nothing was accepted.
A task without submission is also ended by its companion when the episode ends. ``finish_lead``
(off by default) adds the older rule "not before the last N seconds".

Diagnostic CLI kill: with ``diagnostic_kill_cli_at = T`` the controller, once the
session time reaches ``T`` seconds, sends SIGKILL once to the agent CLI's own process (the
direct child of the launch wrapper; when that child is the ``/bin/sh -c ... wb-cli`` launcher
shell that did not ``exec``, the shell's own children instead), never to processes the CLI
started. The event ``diagnostic_cli_kill`` records the run, the PIDs and their command heads;
the wrapper then records the exit and the normal rule above starts the CLI again. Result field
``diagnostic_cli_kill`` (``None`` when off or not reached). This assumes the CLI is one process (or
that its helpers die with it): a CLI that re-executes itself as a child would leave that child
running next to the restarted CLI, so Gemini CLI runs with ``GEMINI_CLI_NO_RELAUNCH``.
At the deadline ``kill_all`` ends every uid-1000 process, whatever the tree.

Nothing waits on the Pod without a bound. Trace pulls (:func:`trace.pull`) run as
background tasks, one at a time, each with ``trace_round_seconds`` (overrun: abandoned, event
``trace_round_abandoned``); the loop (deadline, reminder, diagnostic kill, CLI exit/restart,
submissions, companions) never awaits them. Every container command of the loop and of the end
is bounded (its timeout plus :data:`SH_MARGIN`; ``kill_all`` :data:`KILL_ALL_BOUND`); the final
pull after the agent's processes are ended has ``final_trace_seconds``/``final_trace_bytes`` and
never fails the run (result ``trace.final``; every round in ``trace_rounds.jsonl``). A watchdog
records a loop step running longer than ``watchdog_seconds`` (event ``loop_stalled``, result
``loop_stalls``) and, after the deadline, ends a loop stalled outside a submission step as at the
deadline (event and result ``watchdog_takeover``).

Exit classes (this paragraph overrides the restart rule above
for the classes it names). Each CLI exit is classified by :func:`exit_class.classify_exit` from the
exit code and bounded tails of ``agent-<k>.stdout``/``.stderr`` (``cli_route`` picks the CLI's own
error record): ``finished_turn`` (exit code 0) and ``other`` follow the rule above unchanged (counted
toward ``early_exit_resumes``). ``provider_error`` (rate limit, overload, 5xx, network to the model
API) is not counted: the CLI is started again with :func:`provider_error_text` after a wait of
``provider_error_backoff`` (30, 60, 120 s, then 120 s each time; the clock keeps running and nothing
extends the deadline; requests are served during the wait), at most ``provider_error_resumes`` (12)
times (then ``early_exit_reason = "provider_error_limit"``); when no more than
``resume_min_remaining`` seconds would remain after the wait, the session ends at once
(``too_little_time``). ``auth_error`` (key refused, account unusable) is never restarted:
``early_exit_reason = "auth_error"``, ``infra_failure`` and ``failure = "cli_auth_error"``. Events
``agent_exit_classified``, ``provider_error_wait``, ``provider_error_wait_done``,
``provider_error_wait_cut``. Each ``agent_runs[]`` entry gets ``exit_class``, ``exit_detail``
(``kind``, ``status``, ``source``, ``signal``), and for provider errors ``backoff_seconds``,
``backoff_waited_seconds`` and ``cli_retry_seconds`` (the CLI's own announced retry waits before it
gave up; Claude Code only). Totals: ``early_exit_resumes`` (all restarts),
``early_exit_resumes_counted``, ``provider_error_exits``, ``provider_error_resumes``,
``provider_error_wait_seconds``, ``provider_error_cli_retry_seconds``, ``provider_error_lost_seconds``
(the two added), ``exit_classes``.

Submit-time checks (:mod:`submit_checks`). After the copy-out, ``__pycache__``
directories and ``*.pyc``/``*.pyo`` files are removed from the host copy (unless
``keep_submission_bytecode``), listed in the attempt (``dropped_bytecode``) and in the validator's
``info``, never counted as skipped entries, and the verdict says ``ignored N bytecode file(s)``.
After the format validation (also when it rejected, so that the reason names file and line; it is
never overturned): with ``submission_python`` the controller compiles the
covered ``*.py`` files in the agent container with the task's interpreter (attempt ``syntax_check``,
event ``syntax_check``, record ``submissions/NN-<mode>.syntax.json``); a syntax error in a
``files`` file, a changed file (digest differs from the host copy) or a bound reached turns the
verdict into REJECTED; errors in ``warn_files``-only files become the attempt's ``warning`` (shown
after the verdict). A failure of the check itself rejects only when ``mandatory`` (default) and says
it is not the agent's fault; otherwise ``status = 'skipped'``. Then each ``submission_check``
command runs in order (attempt ``submission_check``: one record per command with its time); the
first failure rejects with ``<name> check failed (exit N): <last lines>``. Both apply equally to
the automatic submission at the end. ``CONTROL/syntax_check.conf`` tells ``caesrbench-check`` the
interpreter and patterns (absent when the task has no gate).

Terminated agent Pod. When a routine container query of the loop fails or times out
(event ``poll_failed``), and when any other step ends the session with an error, the controller
asks the cluster about the Pod itself (``env.pod_status()``: one read-only ``get pod``, bounded by
:data:`POD_STATUS_BOUND`, checked against the Pod's UID; event ``pod_status``). When the Pod is
gone, its phase is terminal or the agent container's state is ``terminated``, the session ends at
once with ``exit_reason = "agent_pod_terminated"`` (``ended_by`` None, ``error`` set, so callers
keep treating it as an infrastructure failure; no automatic submission). The cluster's answer is
kept in ``result["agent_pod_end"]`` and ``agent_pod_end.json`` (event ``agent_pod_terminated``):
``phase``, ``reason``, ``message``, ``container.terminated`` (``exitCode``, ``signal``, ``reason``,
``message``, ``startedAt``, ``finishedAt``), ``gone``, ``noticed_utc``/``noticed_seconds``. Nothing
more is sent to the dead container: ``kill_all``, the reminder read and the final trace pull are
skipped with that reason (``processes_stopped.skipped``, ``trace.final.status = "skipped"``, event
``trace_pull_skipped``); trace files pulled earlier stay. A failed or slow status read (event
``pod_status_failed``) changes nothing: the old rule (five failed polls end the session with an
error) applies.

Pod gone while a command is in flight. A routine container command (every
:meth:`_Session.sh`: polls, the reminder mark, submission copies, ...) that has been pending for
:data:`SLOW_COMMAND_CHECK` seconds makes the session read the Pod status (the same bounded read,
``why = "slow:<step>"``, plus ``pending_seconds``), and again every :data:`SLOW_COMMAND_CHECK`
seconds while it stays pending, within the command's own bound. A gone or terminal Pod ends the
session at once as above; a healthy Pod (or a failed read) just keeps waiting, as before. Once the
Pod is known gone, ``env.mark_pod_gone(state)`` (when the environment has it) makes every later
container call, and every retry loop already running in a worker thread at its next attempt, fail
at once instead of retrying for ``transport_failure_sec``; later container commands of the
session raise at once without being sent.

Lost CLI. The launch wrapper writes the CLI's session id (``sid``, it runs under
``setsid``) before its ``pid``; the routine poll (same single query) reports, when there is no
``exit`` file, ``cli=<wrapper> <session processes> <sid>``: whether the wrapper (``pid``, same
session, not a zombie) is alive and how many non-zombie processes of that session remain. Exit file
present: as before. Wrapper alive: running. Wrapper gone, session processes left: the CLI is still
working (event ``cli_wrapper_lost`` once; run field ``wrapper_lost``); the session keeps watching.
Wrapper gone and no process of the session left in :data:`LOST_POLLS` consecutive successful polls
(event ``cli_lost_suspected`` at the first; a failed poll starts the count again): a CLI exit with
unknown exit code (``exit_code`` None, never invented), class ``lost`` (event ``cli_lost``, run field
``lost`` with the polls that saw it). It takes the ordinary restart path (counted toward
``early_exit_resumes``, the 120-s rule, only with a ``resume`` function, the same restart message).
Processes outside the CLI's session are not affected. Without a ``pid`` or ``sid`` file nothing is
decided (event ``cli_liveness_unknown`` once per run). Result total: ``cli_lost_exits``.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import os
import re
import shlex
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Sequence, Union

from . import exit_class as xc
from . import submit_checks, trace

WORK = "/work"
CONTROL = "/work/.caesrbench"
SUBMISSION = "/work/submission"
BIN = "/opt/caesrbench/bin"
LOGS = "/logs/agent"

REMIND_LEAD_SECONDS = 600
REMIND_TEXT_NO_SUBMISSION = "About 10 minutes remain. The session ends at the deadline."
NO_SUBMISSION_REASON = "this task has no submission; use caesrbench-finish to end the session"
EARLY_EXIT_RESUMES = 3
# A CLI exit classified ``provider_error`` is not counted toward
# ``early_exit_resumes``; the CLI is started again after these waits (the last one repeats), at
# most PROVIDER_ERROR_RESUMES times per session. The clock runs during a wait.
PROVIDER_ERROR_BACKOFF = (30.0, 60.0, 120.0)
PROVIDER_ERROR_RESUMES = 12


def minutes_text(seconds: float) -> str:
    """``600`` -> ``"10"``, ``90`` -> ``"1.5"``."""
    m = round(float(seconds) / 60.0, 1)
    return str(int(m)) if m == int(m) else str(m)


def duration_text(seconds: float) -> str:
    """``2292`` -> ``"38 min 12 s"``; under a minute ``"45 s"``."""
    s = max(0, int(round(seconds)))
    return f"{s // 60} min {s % 60} s" if s >= 60 else f"{s} s"


def standing_text(current_n: int | None) -> str:
    return (f"Your last accepted submission (#{current_n}) stays in effect." if current_n is not None
            else "Nothing has been accepted yet: submit with caesrbench-submit.")


def not_yet_text(remaining: float, finish_lead: float, current_n: int | None) -> str:
    """What ``caesrbench-finish`` prints when it is refused."""
    # No countdown to the moment finishing becomes possible: in the first real runs agents
    # treated that moment as their target and waited for it.
    return ("NOT YET: the session runs until the deadline and cannot be ended now. "
            f"{standing_text(current_n)} Keep checking and improving your result; submit again if you "
            "think the new version is better.")


def _early_exit_body(current_n: int | None) -> str:
    return (f"Continue working on the task. {standing_text(current_n)} "
            "Keep checking and improving your result; submit again with caesrbench-submit if you think "
            "the new version is better. Run caesrbench-time to see the time remaining.")


def early_exit_text(remaining: float, finish_lead: float, current_n: int | None) -> str:
    """The message a CLI resumed after an early exit gets."""
    return ("Your CLI exited, but the session has not ended: it runs until the deadline, and "
            f"{duration_text(remaining)} remain. " + _early_exit_body(current_n))


# Kill the CLI's own process (diagnostic): direct children of the wrapper whose PID is in
# $1/pid; a child that is the `sh -c SCRIPT wb-cli ...` launcher shell is replaced by its children.
# liveness of a CLI launch without an ``exit`` file ($1 = its exec dir). Prints one line
# ``cli=W N S``: W 1/0 wrapper alive (its pid, not a zombie, in session S) or ``-`` (no pid file);
# N the number of non-zombie processes in session S or ``-`` (no sid file); S the sid or ``-``.
# When the ``exit`` file appeared meanwhile it prints ``exit=<status>`` instead.
# /proc only (no ps options), one ``read`` per process.
CLI_LIVENESS = r'''
x=$1; w=-; n=-
s=$(cat "$x/sid" 2>/dev/null) || s=
case "$s" in ""|*[!0-9]*) s= ;; esac
p=$(cat "$x/pid" 2>/dev/null) || p=
case "$p" in ""|*[!0-9]*) p= ;; esac
if [ -n "$p" ]; then
  w=0
  if { read -r st <"/proc/$p/stat"; } 2>/dev/null; then
    st=${st##*) }; set -- $st
    if [ "$1" != Z ] && { [ -z "$s" ] || [ "$4" = "$s" ]; }; then w=1; fi
  fi
fi
if [ -n "$s" ]; then
  n=0
  for d in /proc/[0-9]*; do
    { read -r st <"$d/stat"; } 2>/dev/null || continue
    st=${st##*) }; set -- $st
    if [ "$4" = "$s" ] && [ "$1" != Z ]; then n=$((n+1)); fi
  done
fi
# the wrapper may have written its exit status while this ran: then that is the answer
if [ -f "$x/exit" ]; then printf 'exit=%s\n' "$(cat "$x/exit")"; exit 0; fi
echo "cli=$w $n ${s:--}"
'''


def parse_cli_liveness(text: str) -> tuple | None:
    """``"W N S"`` from :data:`CLI_LIVENESS` -> ``(wrapper_alive, session_processes, sid)``
    (``None`` for ``-``), or None when the line is malformed."""
    parts = text.split()
    if len(parts) != 3:
        return None
    out = []
    for i, v in enumerate(parts):
        if v == "-":
            out.append(None)
        elif v.isdigit():
            out.append(bool(int(v)) if i == 0 else int(v))
        else:
            return None
    return tuple(out)


DIAG_KILL_SCRIPT = r'''
x=$1
w=$(cat "$x/pid" 2>/dev/null) || { echo nopid; exit 3; }
ch() {
  p=$1
  for d in /proc/[0-9]*; do
    { read -r st <"$d/stat"; } 2>/dev/null || continue
    st=${st##*) }
    set -- $st
    [ "$2" = "$p" ] && echo "${d#/proc/}"
  done
}
t=
for c in $(ch "$w"); do
  a=$(tr '\0' '\n' <"/proc/$c/cmdline" 2>/dev/null | sed -n 4p)
  if [ "$a" = wb-cli ]; then
    for g in $(ch "$c"); do t="$t $g"; done
  else
    t="$t $c"
  fi
done
for k in $t; do
  h=$(tr '\0' ' ' <"/proc/$k/cmdline" 2>/dev/null | head -c 120)
  if kill -KILL "$k" 2>/dev/null; then echo "killed $k $h"; else echo "failed $k $h"; fi
done
echo done
'''


# ``caesrbench-finish`` is the only way to end the session early, and only after an accepted
# submission. A CLI that exits is started again with cli_exit_text.
NO_SUBMISSION_YET_TEXT = ("NOT YET: no submission has been accepted. Submit with caesrbench-submit first; "
                          "caesrbench-finish works only after an accepted submission.")


_CLI_EXIT_BODY = ("Processes you left running are still running. If you stopped because you see "
                  "nothing more to improve, make sure a submission has been accepted with caesrbench-submit "
                  "and then end the session with caesrbench-finish. Otherwise continue working on the task.")
_CLI_EXIT_BODY_NO_SUBMISSION = ("The episode is still running, and so are processes you left running. If you "
                                "want to end the episode and the session, use caesrbench-finish. Otherwise "
                                "continue working on the task.")


def cli_exit_text(remaining: float, has_submission: bool = True) -> str:
    """The message a CLI gets when it is started again after it exited."""
    head = f"Your CLI exited, but the session has not ended: {duration_text(remaining)} remain. "
    return head + (_CLI_EXIT_BODY if has_submission else _CLI_EXIT_BODY_NO_SUBMISSION)


# After a provider error the agent did not choose to stop, so the message does not suggest finishing.
_PROVIDER_BODY = ("Processes you left running are still running. Continue working on the task from where you "
                  "were. Run caesrbench-time to see the time remaining.")
_PROVIDER_BODY_NO_SUBMISSION = ("The episode is still running, and so are processes you left running. Continue "
                                "working on the task from where you were. Run caesrbench-time to see the time "
                                "remaining.")


def provider_error_head(remaining: float) -> str:
    """First sentence for a CLI started again after a provider error."""
    return ("Your CLI stopped because the model API refused requests for a while (a provider-side error, "
            f"not caused by you); the session continues and {duration_text(remaining)} remain. ")


def provider_error_text(remaining: float, has_submission: bool = True) -> str:
    """The message a CLI gets when it is started again after a provider error."""
    return provider_error_head(remaining) + (_PROVIDER_BODY if has_submission else _PROVIDER_BODY_NO_SUBMISSION)


def remind_text_finish(remind_lead: float) -> str:
    """Reminder line when the agent may not end the session early."""
    return (f"About {minutes_text(remind_lead)} minutes remain. Make sure you have submitted at least "
            "once with caesrbench-submit before the deadline.")

Validate = Callable[[Path], Union[tuple[bool, str], Awaitable[tuple[bool, str]]]]
Resume = Callable[[Union[int, None]], Union[Sequence[str], None, Awaitable[Union[Sequence[str], None]]]]

_NONCE_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")


class SessionError(RuntimeError):
    pass


class StepTimeout(SessionError):
    """A container step did not finish within its bound."""


class AgentPodTerminated(SessionError):
    """The cluster reports the agent Pod gone or terminated."""

    def __init__(self, state: dict):
        self.state = state
        c = state.get("container") or {}
        t = c.get("terminated") or {}
        super().__init__(
            "agent Pod " + ("gone" if state.get("gone") else f"phase={state.get('phase')}")
            + (f", container {c.get('state')} exitCode={t.get('exitCode')} signal={t.get('signal')} "
               f"reason={t.get('reason')}" if c else "")
            + (f", {state.get('reason')}" if state.get("reason") else ""))


# Bounds: no step of the session loop may wait on the Pod without a limit.
SH_MARGIN = 15.0              # a container command gets its own timeout plus this, then is abandoned
KILL_ALL_BOUND = 150.0        # ending the agent's processes
POD_STATUS_BOUND = 20.0       # one read of the agent Pod's status from the cluster
SLOW_COMMAND_CHECK = 10.0     # a container command pending this long makes the session ask the cluster
POD_TERMINATED = "agent_pod_terminated"
LOST_POLLS = 2                # consecutive polls that must see a lost CLI before it counts as an exit
TRACE_ROUND_SECONDS = 60.0    # one incremental trace pull (listing + one tar stream)
FINAL_TRACE_SECONDS = 180.0   # the final trace pull after the agent's processes are ended
FINAL_TRACE_BYTES = trace.FINAL_MAX_BYTES
WATCHDOG_SECONDS = 60.0       # a loop step running longer than this is recorded (loop_stalled)
# Steps the watchdog does not take over after the deadline: a submission being copied/validated.
TAKEOVER_EXEMPT = ("submit", "finish")
_ABANDONED: set = set()       # abandoned tasks (kept referenced until they end)


def _abandon(task: "asyncio.Future") -> None:
    task.cancel()
    _ABANDONED.add(task)
    task.add_done_callback(_ABANDONED.discard)
    # an abandoned task's late exception is not "never retrieved"
    task.add_done_callback(lambda t: t.cancelled() or t.exception())


async def _bounded(aw, seconds: float, what: str):
    """Await ``aw`` for at most ``seconds``; on overrun it is cancelled and left to end on its own
    (never awaited again), and :class:`StepTimeout` is raised. The caller never waits longer."""
    task = asyncio.ensure_future(aw)
    try:
        done, _ = await asyncio.wait({task}, timeout=max(0.0, float(seconds)))
    except asyncio.CancelledError:
        _abandon(task)
        raise
    if task in done:
        return task.result()
    _abandon(task)
    raise StepTimeout(f"{what} did not finish within {float(seconds):.0f} s")


ENDED_BY_MODE = {"finish": "auto_finish", "cli_exit": "auto_exit", "deadline": "auto_deadline",
                 "companion": "auto_finish"}
EXIT_REASON = {"finish": "finish", "cli_exit": "agent_exit", "deadline": "deadline", "companion": "companion"}


def tree_manifest(root: Path) -> tuple[str, int, list[dict]]:
    """``(sha256, bytes, files)`` of a copied submission. ``files``: sorted
    ``{path, bytes, sha256}`` (symlinks: ``{path, symlink}``); ``sha256`` is the
    digest of that list as compact sorted JSON."""
    files: list[dict] = []
    for p in sorted(Path(root).rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            files.append({"path": rel, "symlink": os.readlink(p)})
        elif p.is_file():
            h = hashlib.sha256()
            with p.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            files.append({"path": rel, "bytes": p.stat().st_size, "sha256": h.hexdigest()})
    digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return digest, sum(f.get("bytes", 0) for f in files), files


def _utc(ts: float | None = None) -> str:
    dt = datetime.now(timezone.utc) if ts is None else datetime.fromtimestamp(ts, timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _nonce(raw: str) -> str:
    try:
        obj = json.loads(raw)
    except ValueError:
        return ""
    cand = str(obj.get("nonce", "")) if isinstance(obj, dict) else ""
    return cand if _NONCE_RE.fullmatch(cand) else ""


CLOCK_OFFSET_IGNORE = 2.0      # smaller measured offsets are measurement noise
CLOCK_OFFSET_MAX = 600.0       # larger ones are not applied (recorded as implausible)
CLOCK_ROUND_TRIP_MAX = 10.0    # a slower measurement is not used


def container_clock_offset(stdout, asked: float, answered: float) -> dict:
    """Offset of the container's clock against the controller's, from the last stdout line of
    a command ending in ``date +%s.%N`` sent at ``asked`` and answered at ``answered``
    (controller epoch seconds). ``applied_seconds`` (int) is what is added to the deadline
    epoch written for the container; 0 when unknown, tiny or implausible."""
    rec = {"measured_seconds": None, "applied_seconds": 0, "round_trip_seconds": round(answered - asked, 3)}
    lines = [x for x in (stdout or "").strip().splitlines() if x.strip()]
    m = re.fullmatch(r"(\d{9,11})(?:\.(\d+))?(?:\.?%N)?", lines[-1].strip()) if lines else None
    if not m:
        rec["note"] = "container clock not readable"
        return rec
    now = float(m.group(1)) + (float("0." + m.group(2)) if m.group(2) else 0.0)
    offset = now - (asked + answered) / 2.0
    rec["measured_seconds"] = round(offset, 3)
    if answered - asked > CLOCK_ROUND_TRIP_MAX:
        rec["note"] = "measurement too slow, not applied"
    elif abs(offset) > CLOCK_OFFSET_MAX:
        rec["note"] = "implausible offset, not applied"
    elif abs(offset) >= CLOCK_OFFSET_IGNORE:
        rec["applied_seconds"] = int(round(offset))
    return rec


async def _aw(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


async def _call(fn: Callable, *args: Any) -> Any:
    if inspect.iscoroutinefunction(fn):
        return await fn(*args)
    return await _aw(await asyncio.to_thread(fn, *args))


def _takes_message(fn) -> bool:
    """True when ``resume`` accepts a second positional argument (the continuation message)."""
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return False
    if any(p.kind == p.VAR_POSITIONAL for p in params):
        return True
    return len([p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]) >= 2


def _takes_copy_info(fn) -> bool:
    """True when the validator takes a second positional argument (``validate(path, info)``): a
    required one, or one named ``info`` (``SpecTask.validate(path, info=None)``)."""
    try:
        params = [p for p in inspect.signature(fn).parameters.values()
                  if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    except (TypeError, ValueError):
        return False
    return len(params) >= 2 and (params[1].default is inspect.Parameter.empty or params[1].name == "info")


def _check_unavailable(attempt: dict) -> bool:
    """True when a submit-time check of this attempt could not be run (status ``error``), or the task
    validator reported that it could not do its work (``validator_unavailable``)."""
    return ((attempt.get("syntax_check") or {}).get("status") == "error"
            or any(c.get("status") == "error" for c in attempt.get("submission_check") or [])
            or attempt.get("validator_unavailable") is True)


class _Recorder:
    def __init__(self, evidence: Path, secrets: list[bytes], t0: float):
        self.path = evidence / "events.jsonl"
        self.secrets = secrets
        self.t0 = t0
        self.seq = 0

    def rel(self) -> float:
        return round(time.monotonic() - self.t0, 3)

    def __call__(self, event: str, **fields: Any) -> None:
        self.seq += 1
        rec = {"seq": self.seq, "mono": self.rel(), "utc": _utc(), "event": event, **fields}
        line = trace.redact_bytes(json.dumps(rec, sort_keys=True, default=str).encode(), self.secrets)
        with self.path.open("ab") as fh:
            fh.write(line + b"\n")


class _Session:
    def __init__(self, env, agent_argv, agent_env, seconds, validate, evidence_dir, resume,
                 remind_lead, poll_interval, trace_interval, ack_grace, secret_env=None,
                 resume_min_remaining=0.0, on_clock_start=None, has_submission=True,
                 end_requested=None, reject_skipped=False, finish_lead=None,
                 early_exit_resumes=EARLY_EXIT_RESUMES, diagnostic_kill_cli_at=None,
                 trace_exclude=trace.DEFAULT_EXCLUDE, trace_round_seconds=TRACE_ROUND_SECONDS,
                 final_trace_seconds=FINAL_TRACE_SECONDS, final_trace_bytes=FINAL_TRACE_BYTES,
                 watchdog_seconds=WATCHDOG_SECONDS, submission_python=None, submission_check=None,
                 keep_submission_bytecode=False, cli_route=None,
                 provider_error_backoff=PROVIDER_ERROR_BACKOFF, provider_error_resumes=PROVIDER_ERROR_RESUMES,
                 keep_all_submissions=True):
        if not agent_argv:
            raise ValueError("agent_argv must not be empty")
        if seconds <= 0:
            raise ValueError("seconds must be positive")
        if has_submission and not callable(validate):
            raise ValueError("validate is required when the task has a submission")
        self.has_submission = bool(has_submission)
        # No early end: only for tasks with a submission.
        self.finish_lead = (None if finish_lead is None or not self.has_submission
                            else float(finish_lead))
        if self.finish_lead is not None and self.finish_lead < 0:
            raise ValueError("finish_lead must not be negative")
        self.early_exit_resumes_max = int(early_exit_resumes)
        # exit classification and the provider-error restart rule.
        self.cli_route = None if cli_route is None else str(cli_route)
        self.provider_backoff = tuple(float(x) for x in (provider_error_backoff or ()))
        if not self.provider_backoff or any(x < 0 for x in self.provider_backoff):
            raise ValueError("provider_error_backoff must be a non-empty list of non-negative seconds")
        self.provider_resumes_max = int(provider_error_resumes)
        if self.provider_resumes_max < 0:
            raise ValueError("provider_error_resumes must not be negative")
        self.counted_resumes = 0          # restarts counted toward early_exit_resumes_max
        self.provider_resumes = 0         # restarts after a provider error (own cap)
        self.provider_exits = 0
        self.provider_wait = 0.0          # seconds waited before restarts after provider errors
        self.pending: dict | None = None  # a restart waiting for its backoff
        self.infra_failure: dict | None = None
        self.diag_kill_at = None if diagnostic_kill_cli_at is None else float(diagnostic_kill_cli_at)
        if self.diag_kill_at is not None and self.diag_kill_at < 0:
            raise ValueError("diagnostic_kill_cli_at must not be negative")
        self.diag_kill: dict | None = None
        self.finish_refused_early = 0
        self.finish_refused_no_submission = 0
        self.early_exit_resumes = 0
        self.early_exit_reason: str | None = None
        self.reject_skipped = bool(reject_skipped)
        # opt-in Python syntax gate and submission check hook (tasks with a submission).
        self.submission_python = (submit_checks.normalize_python(submission_python)
                                  if self.has_submission else None)
        self.submission_check = (submit_checks.normalize_check(submission_check)
                                 if self.has_submission else None)
        # Bytecode is left out of every taken copy unless the task keeps it (e.g. a sealed manifest).
        self.keep_bytecode = bool(keep_submission_bytecode)
        # Every taken copy stays on the host; off = only the latest
        # accepted copy is kept (superseded and rejected explicit copies are removed as before).
        self.keep_all = bool(keep_all_submissions)
        self.end_requested = end_requested
        self.end_requested_failed = False
        self.companion_end: dict | None = None
        self.refused_submits = 0
        self.processes_stopped: dict | None = None
        self.env = env
        self.agent_argv = [str(a) for a in agent_argv]
        self.agent_env = dict(agent_env or {})
        self.seconds = float(seconds)
        self.validate = validate
        self.resume = resume
        self.evidence = Path(evidence_dir)
        self.remind_lead = float(remind_lead)
        self.poll_interval = float(poll_interval)
        self.trace_interval = float(trace_interval)
        self.ack_grace = float(ack_grace)
        names = list(self.agent_env) if secret_env is None else list(secret_env)
        missing = [n for n in names if n not in self.agent_env]
        if missing:
            raise ValueError(f"secret_env names not in agent_env: {missing}")
        self.redact = [self.agent_env[n] for n in names if self.agent_env[n]]
        self.resume_min_remaining = float(resume_min_remaining)
        self.on_clock_start = on_clock_start
        self.key_scans: list[dict] = []
        self.secrets = trace._secrets(self.redact)
        self.runs: list[dict] = []
        self.attempts: list[dict] = []
        self.final: dict | None = None
        self.final_source: str | None = None
        self.current: dict | None = None      # latest accepted attempt
        self.ended_by: str | None = None
        self.resumed = False
        self.remind = {"enabled": self.seconds > self.remind_lead, "lead_seconds": self.remind_lead,
                       "mark_set_utc": None, "mark_set_seconds": None, "shown_utc": None}
        self.exit_reason: str | None = None
        self.error: str | None = None
        # Trace pulls run in the background: the loop never waits on them.
        self.trace_exclude = tuple(trace_exclude or ())
        trace.listing_script(self.trace_exclude)          # refuse a bad exclusion before the clock
        self.trace_round_seconds = float(trace_round_seconds)
        self.final_trace_seconds = float(final_trace_seconds)
        self.final_trace_bytes = int(final_trace_bytes)
        self.trace_task: asyncio.Task | None = None
        self.trace_next = 0.0
        self.trace_stats = {"rounds": 0, "completed": 0, "abandoned": 0, "failed": 0, "execs": 0,
                            "fetched": 0, "bytes": 0, "deferred_last": 0, "excluded": [],
                            "exclude": list(self.trace_exclude), "round_seconds": self.trace_round_seconds,
                            "final": None}
        # Watchdog: the loop records each step; a step running longer than
        # watchdog_seconds is recorded, and after the deadline a stalled loop is taken over.
        self.watchdog_seconds = float(watchdog_seconds)
        self.step = "init"
        self.tick_seq = 0
        self.last_tick = time.monotonic()
        self.stalls: list[dict] = []
        self.takeover: dict | None = None
        # the cluster's answer when the agent Pod was found gone or terminated.
        self.pod_end: dict | None = None
        self.pod_dead: dict | None = None     # set as soon as a status read finds the Pod gone/terminal
        # liveness of the current CLI launch from the last successful poll.
        self.last_cli: tuple | None = None
        self.poll_seq = 0
        self.lost_streak: list[dict] = []
        self.lost_exits = 0

    # ---- container helpers -------------------------------------------------
    async def sh(self, script: str, timeout: int = 60, env: dict | None = None, bound: float | None = None):
        """Run ``script`` in the container; never waits longer than ``bound`` (default: ``timeout``
        plus :data:`SH_MARGIN`), then raises :class:`StepTimeout`."""
        if self.pod_dead is not None:        # nothing more is sent to a dead Pod
            raise AgentPodTerminated(self.pod_dead)
        limit = float(timeout) + SH_MARGIN if bound is None else float(bound)
        what = f"container command ({self.step})"
        step = self.step
        start = time.monotonic()
        end = start + max(0.0, limit)
        task = asyncio.ensure_future(_aw(self.env.exec(script, env=env, timeout_sec=timeout)))
        check_at = start + SLOW_COMMAND_CHECK
        try:
            while True:
                now = time.monotonic()
                done, _ = await asyncio.wait({task}, timeout=max(0.0, min(end, check_at) - now))
                if task in done:
                    res = task.result()
                    break
                now = time.monotonic()
                if now >= end:
                    _abandon(task)
                    raise StepTimeout(f"{what} did not finish within {float(limit):.0f} s")
                # pending for SLOW_COMMAND_CHECK s: is the Pod still there?
                st = await self.pod_status(f"slow:{step}", bound=min(POD_STATUS_BOUND, end - now),
                                           pending_seconds=round(now - start, 3))
                if st is not None and st["terminated"]:
                    _abandon(task)
                    raise AgentPodTerminated(st)
                check_at = time.monotonic() + SLOW_COMMAND_CHECK
        except asyncio.CancelledError:
            _abandon(task)
            raise
        return res.return_code, res.stdout or "", res.stderr or ""

    def tick(self, step: str) -> None:
        """The loop is alive and enters ``step`` (watchdog)."""
        self.step = step
        self.tick_seq += 1
        self.last_tick = time.monotonic()

    async def put(self, path: str, data: bytes) -> None:
        tmp = f"{path}.tmp"
        await _bounded(_aw(self.env.put_file_bytes(tmp, data)), 90, f"placing {path}")
        rc, _, _ = await self.sh(f"mv -f {shlex.quote(tmp)} {shlex.quote(path)}", 30)
        if rc != 0:
            raise SessionError(f"cannot place {path}")

    async def kill_all(self, why: str) -> None:
        try:
            remaining = await _bounded(_aw(self.env.kill_all()), KILL_ALL_BOUND, "kill_all")
            remaining = remaining if isinstance(remaining, int) and not isinstance(remaining, bool) else None
            self.processes_stopped = {"why": why, "remaining": remaining}
            self.rec("processes_ended", why=why, remaining=remaining)
        except Exception as exc:  # noqa: BLE001
            self.processes_stopped = {"why": why, "error": type(exc).__name__}
            self.rec("kill_all_failed", why=why, error=type(exc).__name__)

    def watch_cli(self, run: dict) -> bool:
        """apply the last poll's liveness facts to the running CLI ``run``; True when the
        CLI is lost (wrapper gone and no process of its session left in LOST_POLLS polls in a row)."""
        cli = self.last_cli
        if cli is None:
            self.lost_streak = []
            return False
        wrapper, n, sid = cli
        if wrapper is None or n is None:
            self.lost_streak = []
            if not wrapper and not run.get("liveness_unknown"):
                run["liveness_unknown"] = True
                self.rec("cli_liveness_unknown", run=run["run"], wrapper=wrapper, session_processes=n,
                         sid=sid, poll=self.poll_seq)
            return False
        if wrapper:
            self.lost_streak = []
            return False
        seen = {"poll": self.poll_seq, "at_seconds": self.rec.rel(), "utc": _utc(), "exit_file": False,
                "wrapper_alive": False, "session_processes": n}
        if n > 0:
            self.lost_streak = []
            if run.get("wrapper_lost") is None:
                run["wrapper_lost"] = {**seen, "sid": sid}
                self.rec("cli_wrapper_lost", run=run["run"], sid=sid, **seen)
            return False
        self.lost_streak.append(seen)
        if len(self.lost_streak) < LOST_POLLS:
            self.rec("cli_lost_suspected", run=run["run"], sid=sid, **seen)
            return False
        run["lost"] = {"sid": sid, "polls": list(self.lost_streak), "required_polls": LOST_POLLS,
                       "wrapper_lost_before": run.get("wrapper_lost")}
        self.lost_streak = []
        self.lost_exits += 1
        self.rec("cli_lost", run=run["run"], sid=sid, polls=[p["poll"] for p in run["lost"]["polls"]],
                 wrapper_lost_before=run["lost"]["wrapper_lost_before"] is not None)
        return True

    async def pod_status(self, why: str, bound: float | None = None, **extra) -> dict | None:
        """Ask the cluster about the agent Pod: bounded, read-only, never raises.
        Returns the state (``terminated`` True/False) or None when the read failed or the
        environment cannot tell (then the caller keeps its old behaviour)."""
        fn = getattr(self.env, "pod_status", None)
        if not callable(fn):
            return None
        t = time.monotonic()
        try:
            st = await _bounded(_call(fn), POD_STATUS_BOUND if bound is None else max(0.5, float(bound)),
                                "pod status read")
        except Exception as exc:  # noqa: BLE001 - fall back to the old behaviour
            self.rec("pod_status_failed", why=why, error=f"{type(exc).__name__}: {exc}"[:300],
                     seconds=round(time.monotonic() - t, 3))
            return None
        if not isinstance(st, dict) or "terminated" not in st:
            return None
        st = {**st, "terminated": bool(st.get("terminated")), "why": why, "noticed_utc": _utc(),
              "noticed_seconds": self.rec.rel(), "read_seconds": round(time.monotonic() - t, 3), **extra}
        self.rec("pod_status", **st)
        if st["terminated"] and self.pod_dead is None:
            self.pod_dead = st
            mark = getattr(self.env, "mark_pod_gone", None)
            if callable(mark):      # stop every retry loop that still talks to the Pod
                try:
                    mark(st)
                except Exception as exc:  # noqa: BLE001
                    self.rec("mark_pod_gone_failed", error=type(exc).__name__)
        return st

    def ask_companions(self) -> tuple[str | None, str] | None:
        """``end_requested()`` -> ``(companion, reason)`` or None (never raises)."""
        if self.end_requested is None:
            return None
        try:
            got = self.end_requested()
            if inspect.isawaitable(got):
                close = getattr(got, "close", None)
                if close is not None:
                    close()
                raise TypeError("end_requested must be synchronous")
            name, reason = got if isinstance(got, tuple) else (None, got)
        except Exception as exc:  # noqa: BLE001
            if not self.end_requested_failed:
                self.end_requested_failed = True
                self.rec("end_requested_error", error=f"{type(exc).__name__}: {exc}"[:300])
            return None
        if not isinstance(reason, str) or not reason:
            return None
        return (None if name is None else str(name)), reason

    # ---- agent ---------------------------------------------------------------
    async def launch(self, argv: list[str]) -> None:
        k = len(self.runs) + 1
        xdir = f"{CONTROL}/exec/session-agent-{k}"
        out, err = f"{LOGS}/agent-{k}.stdout", f"{LOGS}/agent-{k}.stderr"
        # the wrapper records its session id (``setsid``: its own pid) before its pid, so
        # the poll can tell whether any process of the CLI's session is left after a lost wrapper.
        inner = ('x=$1; o=$2; e=$3; shift 3; '
                 '(st=$(cat /proc/$$/stat) && st=${st##*) } && set -- $st && echo "$4" >"$x/sid.tmp" '
                 '&& mv -f "$x/sid.tmp" "$x/sid") 2>/dev/null; '
                 'echo $$ >"$x/pid.tmp"; mv -f "$x/pid.tmp" "$x/pid"; "$@" </dev/null >"$o" 2>"$e"; '
                 'echo $? >"$x/exit.tmp"; mv -f "$x/exit.tmp" "$x/exit"')
        q = shlex.quote
        script = (
            f"rm -rf {q(xdir)}; mkdir -p {q(xdir)} {q(LOGS)} && cd {q(WORK)} || exit 97\n"
            f"export BASH_ENV={q(BIN + '/reminder.sh')}\n"
            f"export PATH={q(BIN)}:\"$PATH\"\n"
            "if command -v setsid >/dev/null 2>&1; then S=setsid; else S=; fi\n"
            f"$S sh -c {q(inner)} wb-agent {q(xdir)} {q(out)} {q(err)} "
            + " ".join(q(a) for a in argv)
            + " </dev/null >/dev/null 2>&1 &\n"
            f"i=0; while [ ! -f {q(xdir)}/pid ] && [ $i -lt 100 ]; do sleep 0.05; i=$((i+1)); done\n"
            "echo started\n"
        )
        rc, stdout, _ = await self.sh(script, 60, env=self.agent_env or None)
        if rc != 0 or "started" not in stdout:
            raise SessionError(f"agent launch {k} failed (rc={rc})")
        self.last_cli, self.lost_streak = None, []        # a new launch is watched afresh
        self.runs.append({"run": k, "argv0": argv[0], "start_seconds": self.rec.rel(),
                          "start_utc": _utc(), "exit_code": None, "end_seconds": None, "xdir": xdir})
        self.rec("agent_started", run=k, argv0=argv[0], nargs=len(argv),
                 env_names=sorted(self.agent_env))

    async def diagnostic_kill(self) -> None:
        """SIGKILL the agent CLI's own process once; the exit is then handled normally."""
        run = self.runs[-1]
        at = self.rec.rel()
        rec: dict = {"run": run["run"], "at_seconds": at, "utc": _utc(), "killed": [], "failed": []}
        try:
            rc, out, err = await self.sh("sh -c " + shlex.quote(DIAG_KILL_SCRIPT) + " wb-diag "
                                         + shlex.quote(run["xdir"]), 30)
            rec["rc"] = rc
            for line in out.splitlines():
                word, _, rest = line.partition(" ")
                if word in ("killed", "failed"):
                    pid, _, head = rest.partition(" ")
                    rec[word].append({"pid": pid, "cmd": head.strip()[:120]})
            if "nopid" in out:
                rec["error"] = "no wrapper pid"
        except Exception as exc:  # noqa: BLE001 - diagnostic only; the session goes on
            rec["error"] = f"{type(exc).__name__}: {exc}"[:300]
        self.diag_kill = rec
        run["diagnostic_kill"] = True
        self.rec("diagnostic_cli_kill", **rec)

    async def poll(self, bound: float | None = None) -> tuple[str | None, str | None]:
        x = shlex.quote(self.runs[-1]["xdir"])
        d = shlex.quote(CONTROL)
        script = (
            f"if [ -f {x}/exit ]; then printf 'exit=%s\\n' \"$(cat {x}/exit)\"; "
            f"else sh -c {shlex.quote(CLI_LIVENESS)} wb-live {x}; fi\n"
            f"if mv -f {d}/submit.request {d}/submit.claimed 2>/dev/null; then "
            f"printf 'request='; head -c 4096 {d}/submit.claimed | tr -d '\\n'; echo; fi\n"
            f"if mv -f {d}/finish.request {d}/finish.claimed 2>/dev/null; then "
            f"printf 'finish='; head -c 4096 {d}/finish.claimed | tr -d '\\n'; echo; fi\n"
            "exit 0\n"
        )
        rc, out, _ = await self.sh(script, 30, bound=bound)
        if rc != 0:
            raise SessionError(f"poll failed (rc={rc})")
        exit_code = request = finish = None
        self.last_cli = None
        for line in out.splitlines():
            if line.startswith("cli="):
                self.last_cli = parse_cli_liveness(line[4:])
            elif line.startswith("exit="):
                exit_code = line[5:].strip()
            elif line.startswith("request="):
                request = line[8:]
            elif line.startswith("finish="):
                finish = line[7:]
        return exit_code, request, finish

    async def classify_exit(self, run: dict) -> str:
        """Classify the exit of ``run`` from its exit code and bounded tails of its
        stdout/stderr; records ``exit_class`` (and ``exit_detail``) in the run and the event
        ``agent_exit_classified``. Never raises: a failed read classifies on the exit code alone."""
        k = run["run"]
        if run.get("lost"):
            # no exit status exists; nothing to read or guess.
            run["exit_class"] = xc.LOST
            run["exit_detail"] = {"kind": "lost", "status": None, "source": "liveness", "signal": None}
            self.rec("agent_exit_classified", run=k, exit_code=None, exit_class=xc.LOST, kind="lost",
                     status=None, source="liveness", signal=None, cli_retry=None)
            return xc.LOST
        out = err = ""
        read_error = None
        if run["exit_code"] != 0:
            q = shlex.quote
            script = (f"tail -c {xc.STDOUT_TAIL_BYTES} {q(f'{LOGS}/agent-{k}.stdout')} 2>/dev/null; "
                      "printf '\n%s\n' WB_EXIT_TAIL_SPLIT; "
                      f"tail -c {xc.STDERR_TAIL_BYTES} {q(f'{LOGS}/agent-{k}.stderr')} 2>/dev/null; exit 0")
            try:
                _, text, _ = await self.sh(script, 30)
                out, _, err = text.partition("\nWB_EXIT_TAIL_SPLIT\n")
            except Exception as exc:  # noqa: BLE001 - classify on the exit code alone
                read_error = type(exc).__name__
        got = xc.classify_exit(self.cli_route, run["exit_code"], out, err)
        if got.get("signal"):
            got["signal"] = trace.redact_bytes(got["signal"].encode(), self.secrets).decode("utf-8", "replace")
        if read_error:
            got["read_error"] = read_error
        cls = got.pop("exit_class")
        run["exit_class"] = cls
        run["exit_detail"] = got
        retry = got.get("cli_retry") or {}
        if cls == xc.PROVIDER_ERROR:
            self.provider_exits += 1
            run["cli_retry_seconds"] = retry.get("wait_seconds")
        self.rec("agent_exit_classified", run=k, exit_code=run["exit_code"], exit_class=cls,
                 kind=got.get("kind"), status=got.get("status"), source=got.get("source"),
                 signal=got.get("signal"), cli_retry=got.get("cli_retry"))
        return cls

    def backoff_for(self, n: int) -> float:
        """The wait before the ``n``-th (0-based) restart after a provider error."""
        return self.provider_backoff[min(n, len(self.provider_backoff) - 1)]

    def end_pending(self, why: str) -> None:
        """The session ended while a provider-error restart was waiting: record the time waited."""
        p, self.pending = self.pending, None
        if p is None:
            return
        waited = max(0.0, time.monotonic() - p["since"])
        p["run"]["backoff_waited_seconds"] = round(waited, 1)
        self.provider_wait += waited
        self.rec("provider_error_wait_cut", run=p["run"]["run"], waited_seconds=round(waited, 1), why=why)

    # ---- submissions -----------------------------------------------------------
    async def take_submission(self, mode: str, nonce: str | None = None) -> dict:
        n = len(self.attempts) + 1
        target = self.evidence / "submissions" / f"{n:02d}-{mode}"
        target.mkdir(parents=True, exist_ok=True)
        at = self.rec.rel()
        attempt = {"n": n, "mode": mode, "nonce": nonce, "at_seconds": at, "utc": _utc(),
                   "path": target.relative_to(self.evidence).as_posix(), "valid": False, "reason": None}
        self.rec("submission_taken", n=n, mode=mode, nonce=nonce)
        try:
            rc, _, _ = await self.sh(f"test -d {shlex.quote(SUBMISSION)}", 30)
            if rc != 0:
                raise FileNotFoundError(SUBMISSION)
            copied = await _aw(self.env.download_dir(SUBMISSION, target))
        except Exception as exc:  # noqa: BLE001
            attempt["reason"] = f"submission directory could not be copied ({type(exc).__name__})"
        else:
            # Links, hard-link copies and special files inside /work/submission are never copied.
            # The validator is told (second argument, when it takes one); a task may refuse them.
            skipped = sorted(str(x) for x in ((copied or {}).get("skipped") or [])) \
                if isinstance(copied, dict) else []
            # Bytecode is never part of a taken submission: removed from the host copy,
            # listed, and not counted as a skipped entry.
            dropped = ({"paths": [], "count": 0, "bytes": 0} if self.keep_bytecode
                       else await asyncio.to_thread(submit_checks.drop_bytecode, target))
            skipped_bc = [] if self.keep_bytecode else [s for s in skipped if submit_checks.is_bytecode(s)]
            if skipped_bc:
                skipped = [s for s in skipped if not submit_checks.is_bytecode(s)]
                dropped["paths"] = sorted(dropped["paths"] + skipped_bc)
                dropped["count"] += len(skipped_bc)
            if not self.keep_bytecode:
                attempt["dropped_bytecode"] = {"count": dropped["count"], "bytes": dropped["bytes"],
                                               "paths": dropped["paths"][:200]}
            if dropped["count"]:
                self.rec("bytecode_dropped", n=n, count=dropped["count"], bytes=dropped["bytes"])
            attempt["skipped_count"] = len(skipped)
            if skipped:
                listing = target.parent / f"{target.name}.skipped.json"
                listing.write_bytes(trace.redact_bytes(json.dumps(skipped, indent=1).encode(), self.secrets))
                attempt["skipped"] = listing.relative_to(self.evidence).as_posix()
            self.scan(target, f"submission {n:02d}-{mode}")
            try:
                digest, size, files = await asyncio.to_thread(tree_manifest, target)
                manifest = target.parent / f"{target.name}.files.json"
                manifest.write_bytes(trace.redact_bytes(json.dumps(
                    {"sha256": digest, "bytes": size, "files": files}, indent=1, sort_keys=True).encode(),
                    self.secrets))
                attempt.update(sha256=digest, bytes=size, file_count=len(files),
                               manifest=manifest.relative_to(self.evidence).as_posix())
            except OSError as exc:
                files = None
                attempt["manifest_error"] = type(exc).__name__
            try:
                if skipped and self.reject_skipped:
                    shown = ", ".join(skipped[:5]) + (" ..." if len(skipped) > 5 else "")
                    ok, reason = False, (f"the submission contains {len(skipped)} symbolic link(s), hard-link "
                                         f"copies or special files, which are not allowed: {shown}")
                elif _takes_copy_info(self.validate):
                    info = {"skipped": skipped, "files": (copied or {}).get("files"),
                            "bytes": (copied or {}).get("bytes")} if isinstance(copied, dict) else {"skipped": []}
                    if "dropped_bytecode" in attempt:
                        info["dropped_bytecode"] = dict(attempt["dropped_bytecode"])
                    ok, reason = await _call(self.validate, target, info)
                else:
                    ok, reason = await _call(self.validate, target)
                attempt["valid"], attempt["reason"] = bool(ok), str(reason or "")
            except Exception as exc:  # noqa: BLE001
                attempt["reason"] = f"validator error ({type(exc).__name__})"
                attempt["validator_error"] = True
                # A validator that could not do its work for a reason outside the submission (its
                # companion Pod is gone, its own time limit, no verdict) says so by raising an
                # exception with ``infrastructure = True``; any other exception stays a plain
                # validator error (a submission must not be able to earn a rerun by crashing it).
                if getattr(exc, "infrastructure", False) is True:
                    attempt["validator_unavailable"] = True
            if attempt["valid"] or not attempt.get("validator_error"):
                await self.extra_checks(attempt, target, files)
            if (attempt.get("dropped_bytecode") or {}).get("count"):
                note = f"ignored {attempt['dropped_bytecode']['count']} bytecode file(s)"
                attempt["reason"] = f"{attempt['reason']}; {note}" if attempt["reason"] else note
        attempt.setdefault("sha256", None)
        attempt.setdefault("bytes", None)
        attempt["kept"] = True
        attempt["validated_seconds"] = self.rec.rel()
        self.attempts.append(attempt)
        self.rec("submission_validated", n=n, mode=mode, valid=attempt["valid"], reason=attempt["reason"],
                 sha256=attempt["sha256"], bytes=attempt["bytes"])
        return attempt

    async def extra_checks(self, attempt: dict, target: Path, files: list | None) -> None:
        """the task's Python syntax gate (also after a format rejection, so that the
        reason names file and line; a rejection by the validation is never overturned) and, when
        still accepted, the submission check hooks; either may turn the verdict into REJECTED."""
        n = attempt["n"]
        if self.submission_python is not None:
            opt = self.submission_python
            t = time.monotonic()
            try:
                rc, out, err, channel = await submit_checks.run_argv(
                    self.env, submit_checks.syntax_argv(opt), opt["timeout_sec"], _bounded)
            except StepTimeout:
                rc, out, err, channel = 124, "", "host-side bound reached", "unknown"
            except Exception as exc:  # noqa: BLE001 - a failure of the check, not of the submission
                rc, out, err, channel = -1, "", f"{type(exc).__name__}: {exc}"[:300], "unknown"
            rec = submit_checks.syntax_outcome(opt, rc, out, err, files or [], channel, time.monotonic() - t)
            sidecar = target.parent / f"{target.name}.syntax.json"
            sidecar.write_bytes(trace.redact_bytes(json.dumps(rec, indent=1, sort_keys=True).encode(),
                                                   self.secrets))
            summary = {k: v for k, v in rec.items() if k != "files"}
            summary["errors"] = [submit_checks.error_line(f) for f in rec.get("files", []) if not f.get("ok")][:20]
            summary["record"] = sidecar.relative_to(self.evidence).as_posix()
            attempt["syntax_check"] = summary
            self.rec("syntax_check", n=n, status=rec["status"], checked=rec.get("checked"),
                     errors=rec.get("errors_total"), channel=channel, seconds=rec["seconds"],
                     error=rec.get("error"))
            if rec.get("warning"):
                attempt["warning"] = rec["warning"]
            if rec["status"] in ("error", "skipped"):
                print(f"[session] warning: Python syntax check of submission {n} could not run: "
                      f"{rec.get('error')}", flush=True)
            if rec.get("reject"):
                if attempt["valid"]:
                    attempt["reason"] = rec["reject"]
                elif rec["status"] == "failed":   # the validation rejected too: keep its reason, add file and line
                    attempt["reason"] = f"{attempt['reason']}; {rec['reject']}" if attempt["reason"] else rec["reject"]
                attempt["valid"] = False
                return
            if not attempt["valid"]:
                return
            if rec["status"] == "passed":
                note = f"Python syntax check passed ({rec['checked_strict']} file(s))"
                attempt["reason"] = f"{attempt['reason']}; {note}" if attempt["reason"] else note
        if not attempt["valid"]:
            return
        for opt in self.submission_check or ():
            t = time.monotonic()
            try:
                rc, out, err, channel = await submit_checks.run_argv(
                    self.env, submit_checks.hook_argv(opt), opt["timeout_sec"], _bounded)
            except StepTimeout:
                rc, out, err, channel = 124, "", "host-side bound reached", "unknown"
            except Exception as exc:  # noqa: BLE001
                rc, out, err, channel = -1, "", f"{type(exc).__name__}: {exc}"[:300], "unknown"
            rec = submit_checks.hook_outcome(opt, rc, out, err, channel, time.monotonic() - t)
            attempt.setdefault("submission_check", []).append(rec)
            self.rec("submission_check", n=n, name=opt["name"], status=rec["status"], rc=rec.get("rc"),
                     seconds=rec["seconds"])
            if rec["status"] == "error":
                print(f"[session] warning: submission check {opt['name']} of submission {n} could not run: "
                      f"{rec.get('error')}", flush=True)
            if rec.get("reject"):
                attempt["valid"], attempt["reason"] = False, rec["reject"]
                return

    async def remove_copy(self, attempt: dict, why: str) -> None:
        """Remove one host copy by its exact path (record and file list stay)."""
        root = (self.evidence / "submissions").resolve()
        path = (self.evidence / attempt["path"]).resolve()
        if path.parent != root or path.name != f"{attempt['n']:02d}-{attempt['mode']}":
            raise SessionError(f"refusing to remove {path}")
        if path.is_dir():
            await asyncio.to_thread(shutil.rmtree, path)
        attempt["kept"] = False
        attempt["removed"] = why
        attempt["removed_seconds"] = self.rec.rel()
        self.rec("submission_copy_removed", n=attempt["n"], why=why)

    async def retain(self, attempt: dict) -> None:
        """The latest accepted attempt becomes ``current``; a rejected candidate never replaces it.
        With ``keep_all_submissions`` off, only the latest accepted copy is kept on the host."""
        if attempt["valid"]:
            prev, self.current = self.current, attempt
            if prev is not None and not self.keep_all:
                await self.remove_copy(prev, "superseded")
        elif attempt["mode"] == "explicit" and not self.keep_all:
            await self.remove_copy(attempt, "rejected")

    def scan(self, root: Path, where: str) -> dict:
        found = trace.scan_and_redact(root, self.redact)
        found["where"] = where
        self.key_scans.append(found)
        self.rec("key_scan", where=where, hits=found["hits"], files=found["files"])
        return found

    async def serve_request(self, raw: str) -> None:
        nonce = _nonce(raw)
        if not self.has_submission:
            self.refused_submits += 1
            self.rec("submit_refused_no_submission", nonce=nonce or None, malformed=not nonce,
                     n=self.refused_submits)
            body = json.dumps({"nonce": nonce, "status": "no_submission", "reason": NO_SUBMISSION_REASON},
                              ensure_ascii=True)
            await self.put(f"{CONTROL}/submit.response", body.encode() + b"\n")
            return
        self.rec("submit_request", nonce=nonce or None, malformed=not nonce)
        attempt = await self.take_submission("explicit", nonce or None)
        await self.retain(attempt)
        status = "accepted" if attempt["valid"] else "rejected"
        reason = " ".join((attempt["reason"] or "").split())[:2000]
        current = self.current["n"] if self.current else None
        warning = " ".join((attempt.get("warning") or "").split())[:2000].replace('"', "'")
        body = json.dumps({"nonce": nonce, "status": status, "seq": attempt["n"], "current": current,
                           **({"warning": warning} if warning else {}), "reason": reason}, ensure_ascii=True)
        await self.put(f"{CONTROL}/submit.response",
                       trace.redact_bytes(body.encode(), self.secrets) + b"\n")
        self.rec("submit_response", n=attempt["n"], status=status, current=current)

    def too_early(self, remaining: float) -> bool:
        return self.finish_lead is not None and remaining > self.finish_lead

    async def refuse_finish(self, raw: str, remaining: float) -> None:
        """``caesrbench-finish`` before the last ``finish_lead`` seconds: answer NOT YET; the session goes on."""
        nonce = _nonce(raw)
        self.finish_refused_early += 1
        current = self.current["n"] if self.current else None
        self.rec("finish_refused_early", nonce=nonce or None, malformed=not nonce,
                 remaining_seconds=round(remaining, 1), n=self.finish_refused_early)
        body = json.dumps({"nonce": nonce, "status": "refused", "current": current,
                           "message": not_yet_text(remaining, self.finish_lead, current)}, ensure_ascii=True)
        await self.put(f"{CONTROL}/finish.response", body.encode() + b"\n")

    async def refuse_finish_no_submission(self, raw: str) -> None:
        """``caesrbench-finish`` before any submission was accepted: refused; the session goes on."""
        nonce = _nonce(raw)
        self.finish_refused_no_submission += 1
        self.rec("finish_refused_no_submission", nonce=nonce or None, malformed=not nonce,
                 n=self.finish_refused_no_submission)
        body = json.dumps({"nonce": nonce, "status": "refused", "current": None,
                           "message": NO_SUBMISSION_YET_TEXT}, ensure_ascii=True)
        await self.put(f"{CONTROL}/finish.response", body.encode() + b"\n")

    async def early_exit_resume(self, exit_code, left: float, provider: bool = False):
        """The CLI exited without ``caesrbench-finish``: the argv to start it again, or None
        (then ``early_exit`` with its reason). ``provider``: the exit was a provider error:
        its own cap, not the ``early_exit_resumes`` limit, and its own first sentence."""
        reason = None
        argv2 = None
        current_n = self.current["n"] if self.current else None
        if self.resume is None:
            reason = "no_resume"
        elif provider and self.provider_resumes >= self.provider_resumes_max:
            reason = "provider_error_limit"
        elif not provider and self.counted_resumes >= self.early_exit_resumes_max:
            reason = "resume_limit"
        else:
            if provider:
                message = provider_error_head(left) + (
                    _early_exit_body(current_n) if self.too_early(left)
                    else (_PROVIDER_BODY if self.has_submission else _PROVIDER_BODY_NO_SUBMISSION))
            else:
                message = (early_exit_text(left, self.finish_lead, current_n)
                           if self.too_early(left) else cli_exit_text(left, self.has_submission))
            if _takes_message(self.resume):
                argv2 = await _call(self.resume, exit_code, message)
            else:
                argv2 = await _call(self.resume, exit_code)
            if not argv2:
                reason = "resume_failed"
        if reason is not None:
            self.early_exit_reason = reason
            self.rec("early_exit_end", reason=reason, remaining_seconds=round(left, 1),
                     resumes=self.early_exit_resumes)
            return None
        self.early_exit_resumes += 1
        if provider:
            self.provider_resumes += 1
        else:
            self.counted_resumes += 1
        self.resumed = True
        self.rec("early_exit_resumed", count=self.early_exit_resumes, remaining_seconds=round(left, 1),
                 argv0=list(argv2)[0], provider_error=provider, counted=self.counted_resumes,
                 provider_error_resumes=self.provider_resumes)
        return argv2

    async def serve_finish(self, raw: str) -> None:
        """``caesrbench-finish``: submit once if nothing was accepted, answer, then the session ends."""
        nonce = _nonce(raw)
        self.rec("finish_request", nonce=nonce or None, malformed=not nonce)
        if not self.has_submission:
            body = {"submitted": False, "accepted": False, "seq": None, "no_submission": True, "reason": ""}
        elif self.current is None:
            attempt = await self.take_submission("auto_finish", nonce or None)
            await self.retain(attempt)
            self.final, self.final_source = attempt, "auto_finish"
            body = {"submitted": True, "accepted": attempt["valid"], "seq": attempt["n"],
                    "reason": " ".join((attempt["reason"] or "").split())[:2000]}
        else:
            self.final, self.final_source = self.current, "explicit"
            body = {"submitted": False, "accepted": True, "seq": self.current["n"], "reason": ""}
        data = json.dumps({"nonce": nonce, "status": "ended", **body}, ensure_ascii=True)
        await self.put(f"{CONTROL}/finish.response", trace.redact_bytes(data.encode(), self.secrets) + b"\n")
        self.rec("finish_response", n=body["seq"], submitted=body["submitted"], accepted=body["accepted"])
        # Give caesrbench-finish a moment to read the answer before its processes end.
        end = time.monotonic() + self.ack_grace
        while time.monotonic() < end:
            rc, _, _ = await self.sh(f"test -e {shlex.quote(CONTROL)}/finish.response", 30)
            if rc != 0:
                self.rec("finish_response_read")
                break
            await asyncio.sleep(min(0.2, self.poll_interval))

    # ---- main loop ---------------------------------------------------------------
    async def run(self) -> dict:
        self.evidence.mkdir(parents=True, exist_ok=True)
        (self.evidence / "events.jsonl").write_bytes(b"")
        t0 = time.monotonic()
        self.rec = _Recorder(self.evidence, self.secrets, t0)
        start_wall = time.time()
        deadline = t0 + self.seconds
        deadline_epoch = int(start_wall + self.seconds)
        deadline_utc = (datetime.fromtimestamp(start_wall, timezone.utc)
                        + timedelta(seconds=self.seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.meta = {"start_utc": _utc(start_wall), "deadline_utc": deadline_utc, "seconds": self.seconds}
        self.rec("session_start", seconds=self.seconds, deadline_utc=deadline_utc,
                 remind_lead=self.remind_lead, poll_interval=self.poll_interval,
                 finish_lead=self.finish_lead)
        self.tick("prepare")
        watchdog = asyncio.create_task(self.watchdog(deadline))
        try:
            q = shlex.quote
            asked = time.time()
            rc, out, _ = await self.sh(
                f"mkdir -p {q(CONTROL)}/exec {q(SUBMISSION)} {q(LOGS)} && "
                f"rm -f {q(CONTROL)}/remind {q(CONTROL)}/remind.shown {q(CONTROL)}/submit.request "
                f"{q(CONTROL)}/submit.response {q(CONTROL)}/finish.request {q(CONTROL)}/finish.response "
                f"{q(CONTROL + '/' + submit_checks.CONF_NAME)} && "
                f"date +%s.%N", 60)
            answered = time.time()
            if rc != 0:
                raise SessionError("cannot prepare the control directory")
            # caesrbench-time compares deadline_epoch with the container's own clock, which can
            # differ from the controller's (seen: a node 23 s ahead). The deadline is enforced
            # here; the file only carries it in container-clock terms so the agent sees the
            # true remaining time. deadline_utc stays the controller's.
            clock = container_clock_offset(out, asked, answered)
            self.rec("container_clock", **clock)
            self.meta["container_clock"] = clock
            deadline_epoch_container = deadline_epoch + clock["applied_seconds"]
            dl = {"deadline_utc": deadline_utc, "seconds": self.seconds,
                  "deadline_epoch": deadline_epoch_container,
                  "clock_offset_seconds": clock["applied_seconds"]}
            if self.finish_lead is not None and self.seconds > self.finish_lead:
                # container clock: from this second on caesrbench-finish is served
                dl["finish_epoch"] = deadline_epoch_container - int(round(self.finish_lead))
            await self.put(f"{CONTROL}/deadline.json", json.dumps(dl).encode() + b"\n")
            if self.submission_python is not None:     # for caesrbench-check (a convenience only)
                await self.put(f"{CONTROL}/{submit_checks.CONF_NAME}",
                               submit_checks.conf_text(self.submission_python).encode())
            self.rec("deadline_written", deadline_utc=deadline_utc, deadline_epoch=deadline_epoch,
                     deadline_epoch_container=deadline_epoch_container)
            if self.on_clock_start is not None:
                exact = start_wall + self.seconds
                await _call(self.on_clock_start, exact)
                self.rec("clock_start_notified", deadline_epoch_exact=round(exact, 6))
            await self.launch(self.agent_argv)
            remind_at = deadline - self.remind_lead
            # The loop runs as its own task; the watchdog may take it over after the deadline.
            self.loop_task = asyncio.create_task(self.main_loop(t0, deadline, remind_at))
            self.takeover_event = asyncio.Event()
            stop = asyncio.create_task(self.takeover_event.wait())
            try:
                await asyncio.wait({self.loop_task, stop}, return_when=asyncio.FIRST_COMPLETED)
            except asyncio.CancelledError:
                _abandon(self.loop_task)
                raise
            finally:
                stop.cancel()
            if self.loop_task.done():
                self.loop_task.result()          # an error in the loop ends the session as before
            else:
                _abandon(self.loop_task)         # stalled after the deadline: end it here
                self.ended_by = "deadline"

            # The session has ended: end the agent's processes before anything is copied.
            self.end_pending(self.ended_by)
            self.exit_reason = EXIT_REASON[self.ended_by]
            self.rec("session_ended", ended_by=self.ended_by)
            if self.ended_by == "deadline":
                self.rec("deadline_reached")
            self.tick("kill_all")
            await self.kill_all(self.exit_reason)
            self.close_runs(self.ended_by)
            self.tick("end_poll")
            try:
                _, request, finish = await self.poll()
                for kind, raw in (("submit", request), ("finish", finish)):
                    if raw is not None:
                        self.rec(f"{kind}_ignored_after_end", ended_by=self.ended_by)
                        if self.ended_by == "deadline":
                            self.rec(f"{kind}_ignored_after_deadline")
            except Exception:  # noqa: BLE001
                pass
            if self.final is None and self.current is not None:
                self.final, self.final_source = self.current, "explicit"
            elif self.final is None and self.has_submission:
                mode = ENDED_BY_MODE[self.ended_by]
                self.tick("submit")
                self.final, self.final_source = await self.take_submission(mode), mode
        except Exception as exc:  # noqa: BLE001
            self.exit_reason = "error"
            self.error = f"{type(exc).__name__}: {exc}"
            self.rec("session_error", error=self.error)
            st = exc.state if isinstance(exc, AgentPodTerminated) else self.pod_dead
            if st is None:
                # an error elsewhere may also come from a dead Pod; one bounded read.
                self.tick("pod_status")
                st = await self.pod_status("session_error")
                st = st if st is not None and st["terminated"] else None
            if st is not None:
                self.pod_end = st
                self.exit_reason = POD_TERMINATED
                if not isinstance(exc, AgentPodTerminated):
                    self.error = f"AgentPodTerminated: {AgentPodTerminated(st)} (after {self.error})"
                self.rec(POD_TERMINATED, **st)
                try:
                    (self.evidence / "agent_pod_end.json").write_bytes(trace.redact_bytes(
                        json.dumps(st, indent=2, sort_keys=True, default=str).encode(), self.secrets))
                except OSError as wexc:
                    self.rec("agent_pod_end_write_failed", error=type(wexc).__name__)
                self.processes_stopped = {"why": POD_TERMINATED, "skipped": "agent Pod terminated"}
                self.rec("kill_all_skipped", reason=POD_TERMINATED)
                self.close_runs(POD_TERMINATED)
            else:
                self.tick("kill_all")
                await self.kill_all("error")
                self.close_runs("error")
        finally:
            try:
                await self.finish(t0)
            finally:
                watchdog.cancel()
        return self.result

    async def main_loop(self, t0: float, deadline: float, remind_at: float) -> None:
        """Poll, serve requests, restart the CLI, reminder, diagnostic kill (never a trace pull:
        those run in the background). Sets ``ended_by`` and returns."""
        q = shlex.quote
        failures = 0
        while True:
            self.tick("poll")
            if time.monotonic() >= deadline:
                self.ended_by = "deadline"
                break
            self.maybe_start_trace_round()
            try:
                # a poll never holds the loop much past the deadline
                exit_code, request, finish = await self.poll(
                    bound=max(5.0, min(30.0 + SH_MARGIN, deadline - time.monotonic() + 3.0)))
                failures = 0
                self.poll_seq += 1
            except AgentPodTerminated:
                raise                             # found while the poll was pending
            except Exception as exc:  # noqa: BLE001
                failures += 1
                self.rec("poll_failed", error=type(exc).__name__, consecutive=failures)
                # a failed query may mean the Pod itself has ended; ask the cluster.
                self.tick("pod_status")
                st = await self.pod_status("poll_failed")
                if st is not None and st["terminated"]:
                    raise AgentPodTerminated(st)
                if failures >= 5:
                    raise
                exit_code = request = finish = None
                self.last_cli = None              # no observation: the lost-CLI count starts again
            if request is not None:
                if time.monotonic() >= deadline:
                    self.rec("submit_ignored_after_deadline")
                    self.ended_by = "deadline"
                    break
                self.tick("submit")
                await self.serve_request(request)
            if finish is not None:
                if time.monotonic() >= deadline:
                    self.rec("finish_ignored_after_deadline")
                    self.ended_by = "deadline"
                    break
                left = deadline - time.monotonic()
                self.tick("finish")
                if self.too_early(left):
                    await self.refuse_finish(finish, left)
                elif self.has_submission and self.current is None:
                    await self.refuse_finish_no_submission(finish)
                else:
                    await self.serve_finish(finish)
                    self.ended_by = "finish"
                    break
            self.tick("companions")
            asked = self.ask_companions()
            if asked is not None:
                self.companion_end = {"companion": asked[0], "reason": asked[1][:500],
                                      "at_seconds": self.rec.rel(), "utc": _utc()}
                self.rec("companion_end_requested", companion=asked[0], reason=asked[1][:500])
                self.ended_by = "companion"
                break
            if self.pending is not None and time.monotonic() >= self.pending["at"]:
                # the backoff after a provider error is over; start the CLI again.
                self.tick("cli_restart")
                p, self.pending = self.pending, None
                waited = max(0.0, time.monotonic() - p["since"])
                p["run"]["backoff_waited_seconds"] = round(waited, 1)
                self.provider_wait += waited
                left = deadline - time.monotonic()
                self.rec("provider_error_wait_done", run=p["run"]["run"], waited_seconds=round(waited, 1),
                         remaining_seconds=round(left, 1))
                argv2 = None
                if left <= self.resume_min_remaining:
                    self.early_exit_reason = "too_little_time"
                    self.rec("resume_skipped", remaining_seconds=round(left, 1),
                             min_remaining=self.resume_min_remaining)
                    self.rec("early_exit_end", reason="too_little_time",
                             remaining_seconds=round(left, 1), resumes=self.early_exit_resumes)
                else:
                    argv2 = await self.early_exit_resume(p["run"]["exit_code"], left, provider=True)
                if argv2:
                    await self.launch([str(a) for a in argv2])
                    continue
                self.ended_by = "cli_exit"
                break
            if (exit_code is None and self.pending is None and self.runs[-1]["end_seconds"] is None
                    and self.watch_cli(self.runs[-1])):
                exit_code = "lost"                # a CLI exit without an exit status
            if exit_code is not None:
                self.lost_streak = []
            if exit_code is not None and self.runs[-1]["end_seconds"] is None:
                self.tick("cli_exit")
                run = self.runs[-1]
                try:
                    run["exit_code"] = int(exit_code)
                except ValueError:
                    run["exit_code"] = None
                run["end_seconds"] = self.rec.rel()
                self.rec("agent_exited", run=run["run"], exit_code=run["exit_code"],
                         **({"lost": True} if run.get("lost") else {}))
                self.tick("exit_class")
                cls = await self.classify_exit(run)
                argv2 = None
                left = deadline - time.monotonic()
                if cls == xc.AUTH_ERROR:
                    # a refused key or an unusable account does not heal; no restart.
                    self.early_exit_reason = "auth_error"
                    self.infra_failure = {"kind": "cli_auth_error", "run": run["run"],
                                          "detail": run["exit_detail"].get("kind"),
                                          "status": run["exit_detail"].get("status"),
                                          "signal": run["exit_detail"].get("signal")}
                    self.rec("early_exit_end", reason="auth_error", remaining_seconds=round(left, 1),
                             resumes=self.early_exit_resumes)
                    self.ended_by = "cli_exit"
                    break
                if cls == xc.PROVIDER_ERROR and self.resume is not None:
                    # not counted toward the limit; wait, then start again (own cap). The
                    # clock keeps running; the 120-s rule applies to the moment of the restart.
                    wait = self.backoff_for(self.provider_resumes)
                    if self.provider_resumes >= self.provider_resumes_max:
                        self.early_exit_reason = "provider_error_limit"
                        self.rec("early_exit_end", reason="provider_error_limit",
                                 remaining_seconds=round(left, 1), resumes=self.early_exit_resumes)
                        self.ended_by = "cli_exit"
                        break
                    run["backoff_seconds"] = wait
                    if left - wait <= self.resume_min_remaining:
                        run["backoff_waited_seconds"] = 0.0
                        self.early_exit_reason = "too_little_time"
                        self.rec("resume_skipped", remaining_seconds=round(left, 1),
                                 min_remaining=self.resume_min_remaining, backoff_seconds=wait,
                                 remaining_after_backoff=round(left - wait, 1))
                        self.rec("early_exit_end", reason="too_little_time",
                                 remaining_seconds=round(left, 1), resumes=self.early_exit_resumes)
                        self.ended_by = "cli_exit"
                        break
                    now = time.monotonic()
                    self.pending = {"run": run, "since": now, "at": now + wait}
                    self.rec("provider_error_wait", run=run["run"], wait_seconds=wait,
                             remaining_seconds=round(left, 1), provider_error_resumes=self.provider_resumes)
                    exit_code = None          # waiting: the rest of the loop goes on as usual
                elif self.resume is not None and left <= self.resume_min_remaining:
                    self.early_exit_reason = "too_little_time"
                    self.rec("resume_skipped", remaining_seconds=round(left, 1),
                             min_remaining=self.resume_min_remaining)
                    self.rec("early_exit_end", reason="too_little_time",
                             remaining_seconds=round(left, 1), resumes=self.early_exit_resumes)
                else:
                    argv2 = await self.early_exit_resume(run["exit_code"], left)
                if self.pending is None:
                    if argv2:
                        await self.launch([str(a) for a in argv2])
                        continue
                    self.ended_by = "cli_exit"
                    break
            if (self.diag_kill_at is not None and self.diag_kill is None and self.pending is None
                    and time.monotonic() - t0 >= self.diag_kill_at):
                self.tick("diagnostic_kill")
                await self.diagnostic_kill()
            now = time.monotonic()
            if self.remind["enabled"] and self.remind["mark_set_seconds"] is None and now >= remind_at:
                self.tick("remind")
                text = (REMIND_TEXT_NO_SUBMISSION if not self.has_submission
                        else remind_text_finish(self.remind_lead))
                if text is None:
                    rc, _, _ = await self.sh(f": > {q(CONTROL)}/remind", 30)
                else:   # written whole, then renamed: reminder.sh never sees a half file
                    rc, _, _ = await self.sh(
                        f"printf '%s\\n' {q(text)} > {q(CONTROL)}/remind.tmp && "
                        f"mv -f {q(CONTROL)}/remind.tmp {q(CONTROL)}/remind", 30)
                if rc == 0:
                    self.remind["mark_set_seconds"] = self.rec.rel()
                    self.remind["mark_set_utc"] = _utc()
                    self.rec("remind_mark_set")
            wake = [self.poll_interval, deadline - time.monotonic()]
            if self.remind["enabled"] and self.remind["mark_set_seconds"] is None:
                wake.append(remind_at - time.monotonic())
            if self.diag_kill_at is not None and self.diag_kill is None:
                wake.append(t0 + self.diag_kill_at - time.monotonic())
            if self.pending is not None:
                wake.append(self.pending["at"] - time.monotonic())
            self.tick("sleep")
            await asyncio.sleep(max(0.0, min(wake)))

    # ---- background trace pulls and the watchdog ----------------------------
    def maybe_start_trace_round(self) -> None:
        """Start one background trace pull when one is due and none is running."""
        now = time.monotonic()
        if (self.trace_task is not None and not self.trace_task.done()) or now < self.trace_next:
            return
        self.trace_next = now + self.trace_interval
        self.trace_task = asyncio.create_task(self.trace_round(self.trace_round_seconds, trace.ROUND_MAX_BYTES))

    def _trace_line(self, rec: dict) -> None:
        with (self.evidence / "trace_rounds.jsonl").open("ab") as fh:
            fh.write(trace.redact_bytes(json.dumps(rec, sort_keys=True, default=str).encode(), self.secrets) + b"\n")

    async def trace_round(self, seconds: float, max_bytes: int, final: bool = False) -> dict:
        """One trace pull with its own time budget; never raises. Overrun: abandoned and recorded."""
        st = self.trace_stats
        st["rounds"] += 1
        k = st["rounds"]
        t = time.monotonic()
        rec: dict = {"round": k, "final": final, "start_seconds": self.rec.rel(), "utc": _utc(),
                     "budget_seconds": seconds, "max_bytes": max_bytes}
        try:
            res = await _bounded(trace.pull(self.env, self.evidence, self.redact, exclude=self.trace_exclude,
                                            max_bytes=max_bytes, timeout=seconds),
                                 seconds, "trace pull")
        except StepTimeout:
            st["abandoned"] += 1
            rec.update(status="abandoned", seconds=round(time.monotonic() - t, 3))
            # the abandoned transfer ends by its own timeout; no new round before that
            self.trace_next = max(self.trace_next, t + seconds + 5.0)
            self.rec("trace_round_abandoned", round=k, final=final, budget_seconds=seconds)
        except asyncio.CancelledError:
            st["abandoned"] += 1
            rec.update(status="cancelled", seconds=round(time.monotonic() - t, 3))
            self._trace_line(rec)
            raise
        except Exception as exc:  # noqa: BLE001 - trace collection is best effort
            st["failed"] += 1
            rec.update(status="failed", error=f"{type(exc).__name__}: {exc}"[:300],
                       seconds=round(time.monotonic() - t, 3))
            self.rec("trace_round_failed", round=k, final=final, error=type(exc).__name__)
        else:
            st["completed"] += 1
            st["execs"] += res.get("execs", 0)
            st["fetched"] += res.get("fetched", 0)
            st["bytes"] += res.get("bytes", 0)
            st["deferred_last"] = res.get("deferred", 0)
            if res.get("excluded"):
                st["excluded"] = res["excluded"]
            rec.update(status="ok", seconds=round(time.monotonic() - t, 3),
                       **{key: res.get(key) for key in ("listed", "fetched", "bytes", "execs", "deferred",
                                                        "deferred_bytes", "excluded", "list_truncated",
                                                        "not_received")},
                       errors=res.get("errors", [])[:20], deferred_paths=res.get("deferred_paths"))
        self._trace_line(rec)
        return rec

    async def watchdog(self, deadline: float) -> None:
        """Records a loop step that runs longer than ``watchdog_seconds`` (``loop_stalled``, once
        per step). After the deadline, a loop stalled that long in a step other than a submission
        is taken over (``watchdog_takeover``): the session ends as at the deadline."""
        reported = -1
        while True:
            await asyncio.sleep(min(1.0, max(0.05, self.watchdog_seconds / 10.0)))
            now = time.monotonic()
            stall = now - self.last_tick
            if stall < self.watchdog_seconds:
                continue
            if reported != self.tick_seq:
                reported = self.tick_seq
                rec = {"step": self.step, "since_seconds": round(self.last_tick - (now - self.rec.rel()), 3),
                       "stalled_seconds": round(stall, 1)}
                self.stalls.append(rec)
                self.rec("loop_stalled", **rec)
            loop = getattr(self, "loop_task", None)
            if (loop is not None and not loop.done() and self.takeover is None and now >= deadline
                    and self.step not in TAKEOVER_EXEMPT):
                self.takeover = {"step": self.step, "stalled_seconds": round(stall, 1),
                                 "after_deadline_seconds": round(now - deadline, 1), "utc": _utc()}
                self.rec("watchdog_takeover", **self.takeover)
                self.takeover_event.set()

    def close_runs(self, why: str | None) -> None:
        """An agent run the controller ended (finish, deadline, companion, error) has no exit
        code; give it its end time and say who ended it."""
        for run in self.runs:
            if run.get("end_seconds") is None:
                run["end_seconds"] = self.rec.rel()
                run["stopped_by"] = why

    async def finish(self, t0: float) -> None:
        dead = self.pod_end is not None
        self.end_pending(self.exit_reason if self.exit_reason in ("error", POD_TERMINATED)
                         else (self.ended_by or "end"))
        self.tick("remind_shown")
        try:
            if not dead:     # nothing is sent to a terminated container
                rc, out, _ = await self.sh(f"cat {shlex.quote(CONTROL)}/remind.shown 2>/dev/null", 30)
                if rc == 0 and out.strip():
                    self.remind["shown_utc"] = out.strip().splitlines()[0][:40]
        except Exception:  # noqa: BLE001
            pass
        # A background round still running is abandoned (the final pull covers it); the final
        # pull has its own time and size bound and never fails the run.
        self.tick("final_trace")
        if self.trace_task is not None and not self.trace_task.done():
            _abandon(self.trace_task)
            self.rec("trace_round_abandoned", round=self.trace_stats["rounds"], final=False,
                     reason="session ended")
        try:
            if dead:
                final = {"status": "skipped", "reason": POD_TERMINATED}
                self.rec("trace_pull_skipped", reason=POD_TERMINATED)
            else:
                final = await self.trace_round(self.final_trace_seconds, self.final_trace_bytes, final=True)
        except BaseException as exc:  # noqa: BLE001 - never fails the run
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            final = {"status": "failed", "error": type(exc).__name__}
        final = {k: final.get(k) for k in ("status", "reason", "seconds", "budget_seconds", "max_bytes", "listed",
                                           "fetched", "bytes", "deferred", "deferred_bytes",
                                           "deferred_paths", "not_received", "errors", "error", "list_truncated")
                 if final.get(k) is not None}
        if dead:
            final["note"] = ("the agent Pod had terminated; no final pull was attempted. Files received by "
                             "earlier rounds are kept and listed in trace_manifest.json")
        elif final.get("status") != "ok":
            final["note"] = ("the final pull did not finish within its bound; files received earlier are "
                             "kept and listed in trace_manifest.json")
        self.trace_stats["final"] = final
        if final.get("status") == "ok":
            self.rec("trace_pulled", fetched=final.get("fetched"), errors=len(final.get("errors") or []),
                     deferred=final.get("deferred"))
        elif not dead:
            self.rec("trace_pull_failed", status=final.get("status"), error=final.get("error"))
        self.tick("result")
        if self.final is None and self.current is not None:   # e.g. error after an accepted submission
            self.final, self.final_source = self.current, "explicit"
        final = self.final or {}
        retries = [r.get("cli_retry_seconds") for r in self.runs if r.get("exit_class") == xc.PROVIDER_ERROR]
        cli_retry = (round(sum(x for x in retries if x is not None), 1)
                     if any(x is not None for x in retries) else None)
        self.result = {
            **self.meta,
            "end_utc": _utc(),
            "wall_seconds": round(time.monotonic() - t0, 3),
            # How much of the budget the session used (the agent may end early): reported with the score.
            "budget_used_fraction": round(min(1.0, (time.monotonic() - t0) / float(self.seconds)), 4),
            "exit_reason": self.exit_reason,
            "error": self.error,
            "submission": {
                "mode": final.get("mode"),
                "valid": final.get("valid"),
                "reason": final.get("reason"),
                "path": final.get("path"),
                "at_seconds": final.get("at_seconds"),
                "utc": final.get("utc"),
            },
            "attempts": self.attempts,
            "submissions": [{"n": a["n"], "at_sec": a["at_seconds"], "accepted": a["valid"],
                             "reason": a["reason"], "sha256": a.get("sha256"), "bytes": a.get("bytes"),
                             "syntax_check": (a.get("syntax_check") or {}).get("status"),
                             "submission_check": [c.get("status") for c in a.get("submission_check") or []] or None,
                             "dropped_bytecode": (a.get("dropped_bytecode") or {}).get("count")}
                            for a in self.attempts],
            "final": ({"source": self.final_source, "n": final["n"]} if self.final else None),
            # The final submission is not an accepted one and was refused because a submit-time check
            # itself could not be run (not the agent's fault): the run is an infrastructure
            # failure, not an invalid submission.
            "submission_check_unavailable": bool(not final.get("valid") and _check_unavailable(final)),
            "ended_by": self.ended_by,
            "has_submission": self.has_submission,
            "submission_python": self.submission_python,
            "submission_check": self.submission_check,
            "keep_submission_bytecode": self.keep_bytecode,
            "keep_all_submissions": self.keep_all,
            "submit_requests_refused": self.refused_submits,
            "companion_end": self.companion_end,
            "processes_stopped": self.processes_stopped,
            "agent_runs": [{k: v for k, v in r.items() if k != "xdir"} for r in self.runs],
            "resumed": self.resumed,
            "finish_lead": self.finish_lead,
            "finish_refused_early": self.finish_refused_early,
            "finish_refused_no_submission": self.finish_refused_no_submission,
            "early_exit_resumes": self.early_exit_resumes,
            "early_exit": self.early_exit_reason is not None,
            "early_exit_reason": self.early_exit_reason,
            # exit classes and the time lost to provider-side failures.
            "early_exit_resumes_counted": self.counted_resumes,
            "early_exit_resumes_max": self.early_exit_resumes_max,
            "provider_error_exits": self.provider_exits,
            "provider_error_resumes": self.provider_resumes,
            "provider_error_resumes_max": self.provider_resumes_max,
            "provider_error_backoff": list(self.provider_backoff),
            "provider_error_wait_seconds": round(self.provider_wait, 1),
            "provider_error_cli_retry_seconds": cli_retry,
            "provider_error_lost_seconds": round(self.provider_wait + (cli_retry or 0.0), 1),
            "exit_classes": [r.get("exit_class") for r in self.runs if r.get("exit_class")],
            "infra_failure": self.infra_failure,
            "cli_lost_exits": self.lost_exits,
            # what the cluster said when the agent Pod was found gone or terminated.
            "agent_pod_end": self.pod_end,
            "reminder": self.remind,
            "diagnostic_kill_cli_at": self.diag_kill_at,
            "diagnostic_cli_kill": self.diag_kill,
            "trace": self.trace_stats,
            "loop_stalls": self.stalls,
            "watchdog_takeover": self.takeover,
            "key_scans": self.key_scans,
            "failure": ("secret_in_evidence" if any(k["hits"] for k in self.key_scans)
                        else "cli_auth_error" if self.infra_failure is not None else None),
        }
        self.rec("session_end", exit_reason=self.exit_reason, ended_by=self.ended_by, mode=final.get("mode"))
        data = trace.redact_bytes(json.dumps(self.result, indent=2, sort_keys=True, default=str).encode(),
                                  self.secrets)
        (self.evidence / "result.json").write_bytes(data)
        try:
            trace.summarise(self.evidence)
        except Exception as exc:  # noqa: BLE001
            self.rec("summary_failed", error=type(exc).__name__)


async def run_session(
    env: Any,
    agent_argv: Sequence[str],
    agent_env: dict[str, str] | None,
    seconds: float,
    validate: Validate,
    evidence_dir: Path | str,
    resume: Resume | None = None,
    *,
    remind_lead: float = REMIND_LEAD_SECONDS,
    poll_interval: float = 2.0,
    trace_interval: float = 30.0,
    ack_grace: float = 5.0,
    secret_env: Sequence[str] | None = None,
    resume_min_remaining: float = 0.0,
    on_clock_start: Callable[[float], Any] | None = None,
    has_submission: bool = True,
    end_requested: Callable[[], Any] | None = None,
    reject_skipped: bool = False,
    finish_lead: float | None = None,
    early_exit_resumes: int = EARLY_EXIT_RESUMES,
    diagnostic_kill_cli_at: float | None = None,
    trace_exclude: Sequence[str] = trace.DEFAULT_EXCLUDE,
    trace_round_seconds: float = TRACE_ROUND_SECONDS,
    final_trace_seconds: float = FINAL_TRACE_SECONDS,
    final_trace_bytes: int = FINAL_TRACE_BYTES,
    watchdog_seconds: float = WATCHDOG_SECONDS,
    submission_python: dict | None = None,
    submission_check: dict | list | None = None,
    keep_submission_bytecode: bool = False,
    cli_route: str | None = None,
    provider_error_backoff: Sequence[float] = PROVIDER_ERROR_BACKOFF,
    provider_error_resumes: int = PROVIDER_ERROR_RESUMES,
    keep_all_submissions: bool = True,
) -> dict:
    """Run one agent session and return the ``result.json`` content.

    ``result["ended_by"]``: ``finish``, ``cli_exit``, ``deadline``, ``companion`` (``None`` on
    error); ``result["exit_reason"]``: ``finish``, ``agent_exit``, ``deadline``, ``companion``,
    ``error`` or ``agent_pod_terminated`` (``result["agent_pod_end"]``). ``result["has_submission"]``; ``result["companion_end"]``: ``{companion,
    reason, at_seconds, utc}`` or ``None``; ``result["submit_requests_refused"]``: submit
    requests answered ``no_submission``; ``result["processes_stopped"]``: ``{why, remaining}``
    of the last ``kill_all`` (``remaining`` None when the environment does not report it).
    ``result["final"]``: ``{source, n}`` (source ``explicit``, ``auto_finish``,
    ``auto_exit``, ``auto_deadline``) or ``None``; ``result["submission"]``
    describes that final attempt (``mode`` = its source; ``None`` fields when no
    submission could be taken, e.g. on error). ``result["submissions"]``: every
    attempt as ``{n, at_sec, accepted, reason, sha256, bytes}``.
    ``ack_grace``: seconds ``caesrbench-finish`` gets to read its answer.
    ``secret_env``: names in ``agent_env`` whose values are secrets (``None``: all).
    ``resume_min_remaining``: resume only if more than this many seconds remain.
    ``on_clock_start(deadline_epoch)``, ``has_submission``, ``end_requested``,
    ``finish_lead``, ``early_exit_resumes``: see the module docstring. Result fields:
    ``finish_lead`` (None when off), ``finish_refused_early`` (count), ``early_exit_resumes``
    (count), ``early_exit`` (bool), ``early_exit_reason`` (``resume_limit``, ``no_resume``,
    ``resume_failed`` or None). ``diagnostic_kill_cli_at``: see the module docstring.

    trace pulls (every ``trace_interval`` s) run in the background, each with at most
    ``trace_round_seconds`` s (overrun: abandoned, event ``trace_round_abandoned``); one round at a
    time; ``trace_exclude`` (``trace.TRACE_EXCLUDE``) is never pulled. The final pull after the
    agent's processes are ended gets ``final_trace_seconds`` s and ``final_trace_bytes`` bytes and
    never fails the run. Every round is a line of ``trace_rounds.jsonl``; ``result["trace"]`` sums
    them. A loop step longer than ``watchdog_seconds`` is recorded (``loop_stalled``,
    ``result["loop_stalls"]``); after the deadline such a stall outside a submission ends the
    session as at the deadline (``watchdog_takeover``).

    ``cli_route`` (``claude``, ``codex``, ``gemini``, ``opencode``; other values: a
    route-free text rule) selects how a CLI exit is classified (:mod:`exit_class`);
    ``provider_error_backoff`` and ``provider_error_resumes``: see the module docstring.

    ``keep_all_submissions`` (default True) keeps every submission copy under
    ``submissions/NN-<mode>/``; False keeps only the latest accepted one.
    ``result["keep_all_submissions"]`` records the setting; each attempt's ``kept`` says whether its
    copy is still on the host.
    """
    session = _Session(env, agent_argv, agent_env, seconds, validate, evidence_dir, resume,
                       remind_lead, poll_interval, trace_interval, ack_grace, secret_env,
                       resume_min_remaining, on_clock_start, has_submission, end_requested,
                       reject_skipped, finish_lead, early_exit_resumes, diagnostic_kill_cli_at,
                       trace_exclude, trace_round_seconds, final_trace_seconds, final_trace_bytes,
                       watchdog_seconds, submission_python, submission_check,
                       keep_submission_bytecode, cli_route, provider_error_backoff,
                       provider_error_resumes, keep_all_submissions)
    return await session.run()
