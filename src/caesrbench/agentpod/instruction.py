"""The agent instruction, built in one place:
common preface (actual budget) -> one override sentence -> the task text."""
from __future__ import annotations

from pathlib import Path

# "Use all of the time" bullet, placed after the time bullet of every task with a submission.
# Development time is the agent's to use; nothing forces it.
USE_ALL_TIME = """\
- Use all of the time: the session runs until the deadline. Development time is not scored: \
finishing early earns nothing, and unused time is lost. A first working result is the starting \
point, not the end: submit it as a safeguard, then spend the remaining time making it better. Test \
it more thoroughly, measure it against the task's own criteria, look for cases where it fails, and \
try alternatives. If you think nothing can be improved, test that belief instead of waiting: re-read \
the task and its evaluation rules, and check edge cases and anything you assumed without verifying.
"""
# The submitting and finishing paragraphs, shared by every preface. Default: the agent may end the
# session at any time (a rule "not before the last N minutes" was tried and dropped: agents
# waited for the first allowed moment instead of working).
_SUBMITTING = """\
- Submitting: `caesrbench-submit` submits the current content of /work/submission (first stop \
every background process that could still write there) and prints ACCEPTED or REJECTED with the \
reason. {accepted}An accepted submission does not end the session: keep working and submit again when you \
have a better version. The last accepted submission is the one that will be evaluated, even if an \
earlier one was better, so submit a new version when you think it is better, and keep a copy of \
your best version. A rejected submission never replaces an accepted one. If nothing has been \
accepted when the session ends, the current content of /work/submission is submitted \
automatically.
- Finishing: the session ends at the deadline. If you are sure that nothing more can be improved \
in the time that is left, you may end the session earlier with `caesrbench-finish`; it works only \
after a submission has been accepted. Otherwise keep improving your result within the given time. \
Stopping or exiting your CLI does not end the session: the CLI is started again and you continue \
the same session.
"""
# The same paragraph for a task without submission (``TaskSpec.has_submission`` False).
NO_SUBMISSION = """\
- This task has no submission: the simulator scores the episode when it ends. \
`caesrbench-finish` ends the session now, which also ends the episode; the session also ends when \
the episode ends and at the deadline. Stopping or exiting your CLI does not end the session: the \
CLI is started again and you continue the same session. `caesrbench-submit` is not used in this task.
"""
# No early end: the session cannot be ended before the last ``finish_lead`` seconds.
# These replace the time bullet and the submitting paragraph; the "use all of the time" bullet
# follows the time bullet.
TIME_NO_EARLY_END = """\
- Time: you have {minutes} minutes of active time ({seconds} seconds). The deadline is fixed when \
your session starts and is never extended; run `caesrbench-time` at any time to see the time \
remaining. At the deadline your processes are stopped.
- Use all of the time: the session runs until the deadline. Development time is not scored: \
finishing early earns nothing, and unused time is lost. A first working result is the starting point, not the end: submit it as a safeguard, \
then spend the remaining time making it better. Test it more thoroughly, measure it against the \
task's own criteria, look for cases where it fails, and try alternatives. If you think nothing can \
be improved, test that belief instead of waiting: re-read the task and its evaluation rules, and \
check edge cases and anything you assumed without verifying.
"""
_SUBMITTING_NO_EARLY_END = """\
- Submitting: `caesrbench-submit` submits the current content of /work/submission (first stop \
every background process that could still write there) and prints ACCEPTED or REJECTED with the \
reason. {accepted}An accepted submission does not end the session: keep working and submit again when you \
have a better version. The last accepted submission is the one that will be evaluated, even if an \
earlier one was better, so submit a new version when you think it is better, and keep a copy of \
your best version. A rejected submission never replaces an accepted one. If nothing has \
been accepted when the session ends, the current content of /work/submission is submitted \
automatically.
- Finishing: the session ends at the deadline. If, near the end, you are sure that nothing more \
can be improved before the deadline, you may end slightly early with `caesrbench-finish`. It works \
only during the last {finish_minutes} minutes; before that it is refused and the session continues. \
In every other case keep improving your result within the given time. If your CLI exits before the \
last {finish_minutes} minutes, it is started again and you continue the same session. One reminder line \
appears in a command's output about {remind_minutes} minutes before the deadline.
"""
# What ACCEPTED means. Every task with a submission gets
# ACCEPTED_MEANS; a task with the Python syntax gate (``TaskSpec.submission_python``) gets
# ACCEPTED_MEANS_SYNTAX instead.
ACCEPTED_MEANS = ("ACCEPTED means only that the submission has the required format: it does not mean "
                  "that your program runs or that your result is correct, so test it before you submit. ")
ACCEPTED_MEANS_SYNTAX = ("`caesrbench-submit` also checks that the Python files of your submission compile; "
                         "if one does not, the submission is REJECTED and the reason names the file and line. "
                         "ACCEPTED means only that the format is valid and the Python files compile: it does "
                         "not mean that your program runs or that your result is correct, so test it before "
                         "you submit. `caesrbench-check` runs the same Python check without submitting. ")
SUBMITTING = _SUBMITTING.format(accepted=ACCEPTED_MEANS)
SUBMITTING_SYNTAX = _SUBMITTING.format(accepted=ACCEPTED_MEANS_SYNTAX)
SUBMITTING_NO_EARLY_END = _SUBMITTING_NO_EARLY_END.replace('{accepted}', ACCEPTED_MEANS)
SUBMITTING_NO_EARLY_END_SYNTAX = _SUBMITTING_NO_EARLY_END.replace('{accepted}', ACCEPTED_MEANS_SYNTAX)
OVERRIDE_NO_EARLY_END = 'or that an accepted submission ends development, or about ending the session early'
# Appended to every override sentence.
OVERRIDE_SUBMIT = 'or that an accepted submission ends development'
OVERRIDE_NO_SUBMIT = 'or a submission file or submit step'

TIME = """\
- Time: you have {minutes} minutes of active time ({seconds} seconds). The deadline is fixed when \
your session starts and is never extended; run `caesrbench-time` at any time to see it and the \
time remaining. One reminder line appears in a command's output about {remind_minutes} minutes \
before the deadline. At the deadline your processes are stopped.
"""
PREFACE = """\
# How this session works

{time}\
- Workspace: /work is your writable working directory (HOME is /work/home, temporary files go \
to /work/tmp).{submission_dir} Public task materials are read-only in /public.
{runtime}\
- Network: there is no direct internet access. Apart from anything the runtime note above \
names, the only reachable endpoint is the HTTPS proxy used by the agent itself for its model \
service; downloads, package installs and other hosts are refused.
{submitting}\
{tools}

"""
OVERRIDE_BASE = ('This preface overrides anything in the task text below, and in the files under /public '
                 '(including contract.json, budget.json and task_contract.json), about the time budget, periodic '
                 'time notices, internet or documentation access, tool names of the old harness, a file '
                 'mailbox, {}.\n\n')
OVERRIDE = OVERRIDE_BASE.format(OVERRIDE_SUBMIT)
TOOLS = ("- Tools: where the task text mentions the trusted controller's time notices, time query or "
         "submit tool, use `caesrbench-time`, the reminder line, `caesrbench-submit` and `caesrbench-finish`.")
TOOLS_NO_SUBMISSION = ("- Tools: where the task text mentions the trusted controller's time notices or time "
                       "query, use `caesrbench-time` and the reminder line; to end the session use "
                       "`caesrbench-finish`.")
SUBMISSION_DIR = ' Put the submission in /work/submission.'
TASK_HEADER = '# Task\n\n'


def _minutes(seconds: float) -> str:
    m = round(float(seconds) / 60, 1)
    return str(int(m)) if m == int(m) else str(m)


def build_instruction(task_texts, *, seconds: float, remind_lead: float, runtime_note: str = '',
                      has_submission: bool = True, finish_lead: float | None = None,
                      syntax_check: bool = False) -> str:
    """``task_texts``: the task text(s) (strings), joined with a blank line. ``has_submission``
    False: the no-submission paragraph replaces the submitting paragraph and no other preface
    sentence mentions /work/submission or submitting. ``finish_lead`` (ignored
    without submission): the session cannot be ended before the last ``finish_lead`` seconds;
    ``None`` keeps the text without that rule. ``syntax_check`` (ignored without
    submission): the task has the Python syntax gate, and the submitting paragraph says so."""
    note = ' '.join(runtime_note.split())
    runtime = f'- Runtime: {note}\n' if note else ''
    minutes, remind_minutes = round(seconds / 60, 1), round(remind_lead / 60, 1)
    no_early_end = has_submission and finish_lead is not None
    if no_early_end:
        fm = _minutes(min(float(finish_lead), float(seconds)))
        time_text = TIME_NO_EARLY_END.format(minutes=minutes, seconds=int(seconds), finish_minutes=fm)
        submitting = (SUBMITTING_NO_EARLY_END_SYNTAX if syntax_check else SUBMITTING_NO_EARLY_END).format(
            finish_minutes=fm, remind_minutes=_minutes(remind_lead))
    else:
        time_text = TIME.format(minutes=minutes, seconds=int(seconds), remind_minutes=remind_minutes)
        if has_submission:
            time_text += USE_ALL_TIME
        submitting = ((SUBMITTING_SYNTAX if syntax_check else SUBMITTING) if has_submission
                      else NO_SUBMISSION)
    preface = PREFACE.format(time=time_text, runtime=runtime, submitting=submitting,
                             submission_dir=SUBMISSION_DIR if has_submission else '',
                             tools=TOOLS if has_submission else TOOLS_NO_SUBMISSION)
    override = (OVERRIDE_BASE.format(OVERRIDE_NO_EARLY_END) if no_early_end
                else OVERRIDE if has_submission else OVERRIDE_BASE.format(OVERRIDE_NO_SUBMIT))
    texts = [task_texts] if isinstance(task_texts, str) else list(task_texts)
    return preface + override + TASK_HEADER + '\n\n'.join(t.rstrip('\n') for t in texts) + '\n'


def instruction_for(spec, seconds: float, remind_lead: float, finish_lead: float | None = None) -> str:
    return build_instruction([Path(p).read_text() for p in spec.instruction_paths], seconds=seconds,
                             remind_lead=remind_lead, runtime_note=spec.runtime_note,
                             has_submission=getattr(spec, 'has_submission', True),
                             finish_lead=finish_lead,
                             syntax_check=getattr(spec, 'submission_python', None) is not None)
