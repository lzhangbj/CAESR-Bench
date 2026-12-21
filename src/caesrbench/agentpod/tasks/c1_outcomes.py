"""C1 evaluation outcomes shared by the six C1 evaluation classes.

An *untrusted* stage opens the agent's ``.blend``; its Pod may be controlled by the candidate.
When such a stage's command finished normally but its declared outputs were refused at
copy-out or rejected by the host check, the case is the candidate's failure
(``invalid_submission``), not a harness error.
Trusted stages never use this: the same problems there stay harness errors.

:func:`untrusted_output_rejected` reads only what ``evaluate_common.run_stages`` records:
the stage record (``ok``, ``uid``, ``reason``, ``warmup``, ``run``, ``copied``, ``outputs``,
``missing_outputs``) and the overview's ``error``/``reason``. It recognises an explicit, small
list of error texts and returns ``None`` for everything else.
"""
from __future__ import annotations

import re

TERMINAL_REASON = 'untrusted_stage_output_rejected'
DETAIL_MAX = 500

# copy-out phase (``copy_out`` / ``AgentPodEnvironment.download_*``): no ``copied`` in the record
_COPY_OUT = (
    ('output_refused', re.compile(r'^SourceRefused: download of .* refused: WB_(LINK|MISSING|NOT_FILE|NOT_DIR|SPECIAL)$',
                                  re.S)),
    ('links_in_output', re.compile(r'^ValueError: .+: links or special files in the output: ', re.S)),
    ('output_too_large', re.compile(r'^ValueError: outputs exceed \d+ (bytes|entries)$')),
    ('output_too_large', re.compile(r'^TransferLimitError: (download exceeded \d+ bytes|transfer exceeded \d+ bytes'
                                    r'|more than \d+ tar members)$')),
)
# host check (``check_output_files``): ``copied`` present, ``outputs`` absent
_HOST_CHECK = (
    ('not_regular', re.compile(r'^ValueError: .+: not a regular file or directory$', re.S)),
    ('type_not_allowed', re.compile(r'^ValueError: .+: file type not allowed$', re.S)),
    ('output_too_large', re.compile(r'^ValueError: outputs exceed \d+ bytes or \d+ files$')),
    ('malformed_json', re.compile(r'^ValueError: (.+: non-finite number|non-finite number in .+)$', re.S)),
    ('malformed_json', re.compile(r'^(JSONDecodeError|UnicodeDecodeError): ', re.S)),
    ('malformed_png', re.compile(r'^ValueError: .+: not a PNG$', re.S)),
)


def _match(table, error: str) -> str | None:
    for kind, rx in table:
        if rx.search(error):
            return kind
    return None


def untrusted_output_rejected(stage_overview: dict, stage_name: str) -> str | None:
    """Short reason when ``stage_name``'s command finished normally (Pod started, warmup fine,
    exit 0, no time limit) and the chain then failed because its declared outputs were missing,
    refused at copy-out or rejected by the host check; else ``None``.

    ``stage_overview``: the dict ``run_stages`` returned. The stage must be the one the chain
    stopped at (the last stage record, not ok, no validated ``outputs``)."""
    if not isinstance(stage_overview, dict) or stage_overview.get('ok'):
        return None
    stages = stage_overview.get('stages') or {}
    rec = stages.get(stage_name)
    if not isinstance(rec, dict) or rec.get('ok') or list(stages)[-1:] != [stage_name]:
        return None
    if not rec.get('uid') or 'outputs' in rec:
        return None                                          # Pod never started / host check passed
    warm = rec.get('warmup')
    if warm is not None and (not isinstance(warm, dict) or warm.get('exit_code') != 0):
        return None
    run = rec.get('run')
    if not isinstance(run, dict) or run.get('exit_code') != 0 or run.get('timed_out'):
        return None
    error = stage_overview.get('error')
    if not isinstance(error, str) or not error:
        return None
    if rec.get('reason') == 'outputs_missing' and stage_overview.get('reason') == 'outputs_missing':
        return f'outputs_missing: {rec.get("missing_outputs")}'[:DETAIL_MAX]
    if rec.get('reason') is not None:
        return None
    kind = _match(_HOST_CHECK, error) if 'copied' in rec else _match(_COPY_OUT, error)
    return None if kind is None else f'{kind}: {error}'[:DETAIL_MAX]


def terminal(stage_id: str, detail: str) -> dict:
    """The ``controller_terminal`` record of an ``untrusted_stage_output_rejected`` case."""
    return {'reason': TERMINAL_REASON, 'stage_id': stage_id, 'detail': str(detail)[:DETAIL_MAX]}


def missing_files(directory, names) -> str | None:
    """Host-side check of expected files in an untrusted stage's validated output directory:
    ``'expected_file_missing: [...]'`` for the names that are not regular files, else None."""
    from pathlib import Path
    gone = [n for n in names if (Path(directory) / n).is_symlink() or not (Path(directory) / n).is_file()]
    return f'expected_file_missing: {gone}' if gone else None


# --------------------------------------------------------------------------- run.json outcome
# Every C1 evaluation writes ``status``, ``reason`` and ``invalid_stage`` at the top level of
# ``run.json``, built only by :func:`outcome` / :func:`final_outcome`, so the wording is the same
# for all six classes.
STATUSES = ('evaluated', 'invalid_submission', 'error')
INVALID_KINDS = ('validation_rejected', 'stage_command_failed', 'untrusted_stage_output_rejected',
                 'scorer_declared_invalid')
ERROR_KIND = 'harness_error'
REASON_DETAIL_MAX = 300
_NOISE = re.compile(r'^(Blender quit|Error: script failed, file: .*|Traceback \(most recent call last\):'
                    r'|exiting\.?|[\^~ ]+)$')


def _one_line(text, limit: int = REASON_DETAIL_MAX) -> str:
    return ' '.join(str(text).split())[:limit]


def outcome(status: str, kind: str | None = None, detail=None, stage: str | None = None) -> dict:
    """``{'status', 'reason', 'invalid_stage'}``. ``evaluated``: no kind/detail/stage;
    ``invalid_submission``: ``kind`` in :data:`INVALID_KINDS` and the deciding ``stage``
    (``host`` for the host validation); ``error``: ``kind`` ``harness_error``, no stage.
    ``reason`` is ``'<kind>: <detail>'`` on one line, the detail at most 300 characters."""
    if status == 'evaluated':
        if kind is not None or detail is not None or stage is not None:
            raise ValueError('evaluated takes no reason')
        return {'status': status, 'reason': None, 'invalid_stage': None}
    if status == 'invalid_submission':
        if kind not in INVALID_KINDS or not stage:
            raise ValueError(f'invalid_submission needs a kind in {INVALID_KINDS} and a stage')
    elif status == 'error':
        if kind != ERROR_KIND or stage is not None:
            raise ValueError('error takes kind harness_error and no stage')
    else:
        raise ValueError(f'status must be one of {STATUSES}')
    return {'status': status, 'reason': f'{kind}: {_one_line(detail or "no detail")}',
            'invalid_stage': stage if status == 'invalid_submission' else None}


def last_log_line(rec: dict, step: str | None = None) -> str:
    """Last meaningful line of a stage (or one step's) stderr tail, else its stdout tail:
    blank lines, indented traceback frames and Blender's closing noise are skipped."""
    src = rec or {}
    if step is not None:
        src = next((s for s in (rec or {}).get('steps') or [] if s.get('name') == step), {})
    else:
        src = src.get('run') or {}
    for tail in (src.get('stderr_tail'), src.get('stdout_tail')):
        for line in reversed(str(tail or '').splitlines()):
            s = line.strip()
            if not s or line[:1].isspace() or _NOISE.match(s):
                continue
            return _one_line(s)
    return 'no log output'


def stage_command_failed(stage: str, rec: dict, step: str | None = None) -> dict:
    """``invalid_submission`` outcome of an untrusted stage (or step) whose command failed:
    ``stage_command_failed: <stage>[ step <step>]: exit <code>|time limit, last log line: <line>``."""
    run = (rec or {}).get('run') or {}
    if step is not None:
        run = next((s for s in (rec or {}).get('steps') or [] if s.get('name') == step), {})
    how = 'time limit' if run.get('timed_out') else f'exit {run.get("exit_code")}'
    where = stage + (f' step {step}' if step else '')
    return outcome('invalid_submission', 'stage_command_failed',
                   f'{where}: {how}, last log line: {last_log_line(rec, step)}', stage)


def scorer_reason(raw, fallback: str = 'report status invalid_submission') -> str:
    """The reason text of a scorer report that declares the submission invalid."""
    raw = raw if isinstance(raw, dict) else {}
    cat = raw.get('category_scoring') if isinstance(raw.get('category_scoring'), dict) else {}
    for v in (raw.get('reason'), raw.get('error'), raw.get('invalid_reason'), cat.get('reason')):
        if isinstance(v, str) and v.strip():
            return v
    return fallback


def scorer_declared_invalid(stage: str, raw, fallback: str = 'report status invalid_submission') -> dict:
    return outcome('invalid_submission', 'scorer_declared_invalid', f'{stage}: {scorer_reason(raw, fallback)}',
                   stage)


def final_outcome(overview: dict, decided: dict | None) -> dict:
    """The three fields for ``run.json``: an ``error`` recorded in ``overview`` wins (harness
    failure), else the outcome the class decided; nothing decided is a harness error too."""
    if overview.get('error'):
        return outcome('error', ERROR_KIND, overview['error'])
    if decided is None:
        return outcome('error', ERROR_KIND, 'no outcome recorded')
    return decided


def validation_rejected(cause) -> dict:
    """Host validation at evaluation time refused the submission: ``validation_rejected: host: <cause>``."""
    return outcome('invalid_submission', 'validation_rejected', f'host: {cause}', 'host')


def output_rejected(stage: str, why) -> dict:
    """An untrusted stage's outputs were refused (``why`` from :func:`untrusted_output_rejected`
    or :func:`missing_files`): ``untrusted_stage_output_rejected: <stage>: <why>``."""
    return outcome('invalid_submission', TERMINAL_REASON, f'{stage}: {why}', stage)
