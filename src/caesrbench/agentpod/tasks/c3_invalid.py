"""C3 invalid runs caused by the agent's own actions.

An evaluation without a normal score is the agent's ("A", recorded ``invalid_submission``: no
score, not 0, not rerun) only when the trusted side's own record shows that the run was declared
invalid **by the task's numerical-integrity guard while executing the agent's actions**: non-finite
state or derived quantity, a MuJoCo warning or integration failure, exhausted contact/constraint
capacity, or a task-defined numerical envelope (D8.1 penetration above 4 mm, D7.5 ball speed above
30 m/s). Everything else -- and everything that cannot be told apart -- stays on the facility side
("B", ``infra_error``).

:func:`classify_invalid` is pure (no files, no cluster). :data:`TABLE` is the data it uses: per task,
the exact exception line the guard raises (``<type>: <message>``, matched as a whole line), its kind
and the source line that raises it. The texts were checked against the repository's task sources
(identical to the prepared runtime).

* D8: the replay helper's ``stderr`` (``helper.json``, last 8000 characters, with the chained
  traceback) and ``evaluation.json`` ``error``. D8.2-D8.5 wrap the guard's exception in
  ``RuntimeError('Invalid simulator run; no task score')`` (``c3_common/d8_submission.py:52``); the
  guard's own line stays in the traceback of the cause. A sign of a timeout or a kill (rc 124/137 or
  negative, ``TimeoutError``, ``TimeoutExpired``) anywhere makes the result B.
* D7: the simulator's ``world-result.json`` (gateway ``result()``): ``valid`` false,
  ``termination_reason == 'simulator_failure'`` and the ``fault`` dict's ``type``/``message``
  (D7.2-D7.5 gateways' ``_fault``). D7.1: the frozen ``interface_mixer_quick.py`` keeps no fault
  text; its simulator source overlay (``sim_overlays/D7.1``) records the first
  exception of ``World.step`` as ``fault`` with ``termination_reason == 'invalid'``, which D7.1
  accepts. Without the overlay (older evidence) there is no fault and the result stays undetermined.
* D9 (``stage='case:<name>'``): the ``step_failed`` entry of the case's ``world-audit.json``
  (``<error_type>: <error>``), written by the simulator source overlay ``sim_overlays/D9`` of
  ``c3_common/d9_gateway.py``. The frozen gateway keeps no such entry: on a
  step-internal exception the message is replaced by a generic sentence before it leaves the server
  (``c3_common/d9_feedback.py:104-105`` via ``contract_gateway.py:24-26``) and nothing is logged.
  D9.5's ``step`` has no numerical guard (``d9_5_absolem/scene.py:328-345``), so D9.5 has no entry.
"""
from __future__ import annotations

import re

KINDS = ('nonfinite_state', 'simulator_warning', 'contact_penetration', 'solver_capacity', 'speed_envelope',
         'numerical_guard')
STAGE_D7, STAGE_D8 = 'online_episode', 'replay'
# D7 tasks whose invalid episode ends with termination_reason 'invalid' (not 'simulator_failure')
D7_INVALID_REASON = {'D7.1': 'invalid'}
BASIS_MAX = 300
NOTE_PREFIX = 'agent_invalid: '
UNDETERMINED = 'cause not determined: '

# (exception line as a regular expression matched against one whole line, kind, source file:line)
TABLE: dict[str, tuple[tuple[str, str, str], ...]] = {
    # ---------------------------------------------------------------- D7 (world-result.json fault)
    'D7.1': (
        (r'RuntimeError: Simulator warning or nonfinite state', 'numerical_guard',
         'src/caesrbench/tasks/d7_1_tool_assembly/interface_mixer_quick.py:119 (any MuJoCo warning, qpos or qvel '
         'non-finite; fault from the sim_overlays/D7.1 overlay)'),
    ),
    'D7.2': (
        (r'RuntimeError: Numerical fault; not a scored physical failure', 'numerical_guard',
         'src/caesrbench/tasks/d7_2_getup/actuation.py:86, :102 (qpos/qvel/qacc non-finite or any MuJoCo warning)'),
    ),
    'D7.3': (
        (r'FloatingPointError: MuJoCo warning or non-finite state', 'numerical_guard',
         'src/caesrbench/tasks/d7_3_bdouble/scene.py:190-191'),
    ),
    'D7.4': (
        (r'RuntimeError: nonfinite (?:qpos|qvel|qacc)', 'nonfinite_state',
         'src/caesrbench/tasks/d7_4_cooperative_navigation/fetch_probe.py:197, :247'),
        (r'RuntimeError: nonfinite simulation time', 'nonfinite_state',
         'src/caesrbench/tasks/d7_4_cooperative_navigation/fetch_probe.py:198'),
        (r'RuntimeError: Invalid simulation time increment; possible internal reset', 'simulator_warning',
         'src/caesrbench/tasks/d7_4_cooperative_navigation/fetch_probe.py:248-249'),
        (r'RuntimeError: MuJoCo numerical warning \S+', 'simulator_warning',
         'src/caesrbench/tasks/d7_4_cooperative_navigation/fetch_probe.py:250-251 (BADQPOS/BADQVEL/BADQACC/BADCTRL)'),
        (r'RuntimeError: Nonfinite judge state', 'nonfinite_state',
         'src/caesrbench/tasks/d7_4_cooperative_navigation/evaluation.py:61-62'),
        (r'RuntimeError: Numerical warning while evaluating current state', 'simulator_warning',
         'src/caesrbench/tasks/d7_4_cooperative_navigation/evaluation.py:63-64'),
    ),
    'D7.5': (
        (r'RuntimeError: invalid_simulation', 'numerical_guard',
         'src/caesrbench/tasks/d7_5_table_tennis/physics.py:34 (qpos non-finite or any MuJoCo warning)'),
        (r'RuntimeError: ball_speed_outside_validated_envelope', 'speed_envelope',
         'src/caesrbench/tasks/d7_5_table_tennis/physics.py:42-43 (ball speed > 30 m/s)'),
    ),
    # ---------------------------------------------------------------- D8 (replay helper stderr)
    'D8.1': (
        (r'RuntimeError: Invalid simulation: stop rather than accept automatic reset', 'numerical_guard',
         'src/caesrbench/tasks/d8_1_cable_assembly/control.py:31-32 (any MuJoCo warning or qpos non-finite)'),
        (r'RuntimeError: Numerical contact penetration exceeds 4 mm', 'contact_penetration',
         'src/caesrbench/tasks/d8_1_cable_assembly/task.py:92'),
    ),
    'D8.2': (
        (r'RuntimeError: Invalid numerical simulation', 'numerical_guard',
         'src/caesrbench/tasks/d8_2_heavy_lift/scene.py:133-134 (qpos non-finite or any MuJoCo warning)'),
    ),
    'D8.3': (
        (r'RuntimeError: non-finite simulator state or invalid initial weight', 'nonfinite_state',
         'src/caesrbench/tasks/d8_3_deadstick/evaluation.py:18-19 (validate_state)'),
        (r'RuntimeError: non-finite derived scoring input', 'nonfinite_state',
         'src/caesrbench/tasks/d8_3_deadstick/evaluation.py:21-22 (validate_state), :40 (monitor)'),
        (r'RuntimeError: JSBSim stopped unexpectedly', 'numerical_guard',
         'src/caesrbench/tasks/d8_3_deadstick/evaluation.py:94 (deterministic replay: the action sequence is '
         'the only input that varies, so a rerun reproduces it)'),
    ),
    'D8.4': (
        (r'RuntimeError: Invalid integration time or internal reset', 'simulator_warning',
         'src/caesrbench/tasks/d8_4_beam_installation/physics.py:14-15'),
        (r'RuntimeError: Nonfinite simulator state', 'nonfinite_state',
         'src/caesrbench/tasks/d8_4_beam_installation/physics.py:16-17'),
        (r'RuntimeError: Invalid integration or capacity exhaustion', 'simulator_warning',
         'src/caesrbench/tasks/d8_4_beam_installation/physics.py:18-19 (one message for CONTACTFULL, CNSTRFULL '
         'and BADQPOS/BADQVEL/BADQACC/BADCTRL; capacity cannot be told apart)'),
    ),
    'D8.5': (
        (r'RuntimeError: Nonfinite simulator state', 'nonfinite_state',
         'src/caesrbench/tasks/d8_5_vestibule/task.py:71-72'),
        (r'RuntimeError: MuJoCo integration failure', 'simulator_warning',
         'src/caesrbench/tasks/d8_5_vestibule/task.py:77-78 (warnings listed at :75-76)'),
    ),
    # ---------------------------------------------------------------- D9 (world-audit.json step_failed)
    'D9.1': (
        (r'RuntimeError: MuJoCo warning; invalid physics run', 'simulator_warning',
         'src/caesrbench/tasks/d9_1_inhand/task.py:177 (any MuJoCo warning after the action)'),
        (r'RuntimeError: Nonfinite physics state', 'nonfinite_state',
         'src/caesrbench/tasks/d9_1_inhand/scene.py:424'),
    ),
    'D9.2': (
        (r'RuntimeError: Invalid numerical integration', 'numerical_guard',
         'src/caesrbench/tasks/d9_2_load_passage/scene.py:344 (qpos non-finite or any MuJoCo warning)'),
    ),
    'D9.3': (
        (r'RuntimeError: invalid physics run: nonfinite state or MuJoCo warning', 'numerical_guard',
         'src/caesrbench/tasks/d9_3_docking/scene.py:308 (qpos non-finite or any MuJoCo warning)'),
    ),
    'D9.4': (
        (r'RuntimeError: Nonfinite simulator velocity', 'nonfinite_state',
         'src/caesrbench/tasks/d9_4_slung_load/task.py:97'),
        (r'RuntimeError: Nonfinite simulator state', 'nonfinite_state',
         'src/caesrbench/tasks/d9_4_slung_load/evaluation.py:210'),
    ),
}

# texts that never make an A on their own (facility side or undetermined), for the record only
NOT_AGENT: dict[str, tuple[tuple[str, str], ...]] = {
    'D7.1': (('valid false, termination_reason invalid, no fault (no overlay) or another exception text',
              'interface_mixer_quick.py:116-122, :75-81'),),
    'D7.3': (('RuntimeError: Trusted service ended an invalid run', 'd7_3_bdouble/gateway.py:72'),),
    'D7.4': (('RuntimeError: Trusted service ended an invalid run', 'd7_4_cooperative_navigation/gateway.py:75'),
             ('RuntimeError: Judge clock moved backwards', 'd7_4_cooperative_navigation/evaluation.py:79')),
    'D7.5': (('RuntimeError: Trusted service ended an invalid run', 'd7_5_table_tennis/gateway.py:76'),),
    'D8.2': (('other exceptions of the standing layer (e.g. scipy ValueError)', 'd8_2_heavy_lift/standing.py:102'),),
    'D8.4': (('RuntimeError: Missing declared hook/pin geometry', 'd8_4_beam_installation/evaluation.py:74'),),
    'D8.5': (('RuntimeError: Incomplete control action', 'd8_5_vestibule/task.py:102'),),
    # the walking network's own guards (input/output of the bundled policy, not the physics state)
    'D9.2': (('ValueError: Invalid own-state observation', 'd9_2_load_passage/locomotion.py:110'),
             ('RuntimeError: Nonfinite walking policy output', 'd9_2_load_passage/locomotion.py:114')),
}

TIMEOUT_RE = re.compile(r'\bTimeout(?:Error|Expired)\b')
KILL_RCS = frozenset({124, 137})
_COMPILED = {t: tuple((re.compile(rf'(?m)^[ \t]*{p}[ \t]*$'), k, s) for p, k, s in rows) for t, rows in TABLE.items()}


def _family(task_id: str) -> str:
    return task_id.split('.', 1)[0] if isinstance(task_id, str) else ''


def _stage_ok(family: str, stage) -> bool:
    if family == 'D7':
        return stage == STAGE_D7
    if family == 'D8':
        return stage == STAGE_D8
    if family == 'D9':
        return isinstance(stage, str) and stage.startswith('case:') and len(stage) > 5
    return False


def d7_fault_line(fields) -> str | None:
    """``<type>: <message>`` of a D7 world result's ``fault`` dict, or None."""
    fault = (fields or {}).get('fault')
    if not isinstance(fault, dict):
        return None
    typ, msg = fault.get('type'), fault.get('message')
    if not isinstance(typ, str) or not isinstance(msg, str) or '\n' in typ or '\n' in msg:
        return None
    return f'{typ}: {msg}'


def timeout_or_kill(text: str, fields) -> bool:
    rc = (fields or {}).get('rc')
    if type(rc) is int and (rc in KILL_RCS or rc < 0):
        return True
    return bool(TIMEOUT_RE.search(text or ''))


def classify_invalid(family, task_id, *, stage, text=None, fields=None) -> dict | None:
    """``None``: not agent-caused (keep the facility-side handling). Otherwise
    ``{'cause': 'agent', 'kind', 'stage', 'basis'}`` (basis: the matched text or fields, at most
    300 characters).

    D8 (``stage='replay'``): ``text`` is the replay helper's stderr and/or the evaluation error;
    ``fields`` may carry the helper's ``rc``. D7 (``stage='online_episode'``): ``fields`` are the
    world result's ``valid``, ``termination_reason`` and ``fault``; A needs ``valid`` not true,
    ``termination_reason == 'simulator_failure'`` (D7.1: ``'invalid'``) and a fault line of the
    table. D9 (``stage='case:<name>'``): ``text`` is the ``<error_type>: <error>`` of the case's
    ``step_failed`` audit entry. A timeout or kill sign anywhere, a task of another family, an
    unknown stage or empty input give None."""
    fields = fields if isinstance(fields, dict) else {}
    if family != _family(task_id) or task_id not in _COMPILED or not _stage_ok(family, stage):
        return None
    if family == 'D7':
        line = d7_fault_line(fields)
        reason = D7_INVALID_REASON.get(task_id, 'simulator_failure')
        if fields.get('valid') is True or fields.get('termination_reason') != reason or line is None:
            return None
        search = '\n'.join(x for x in (text, line) if isinstance(x, str))
        basis_of = (lambda m: f'fault {line}; termination_reason={reason}; '
                              f'status={fields.get("status")}; valid={fields.get("valid")}')
    else:
        if not isinstance(text, str) or not text.strip():
            return None
        search = text
        basis_of = (lambda m: m.group(0).strip())
    if timeout_or_kill(search, fields):
        return None
    for rx, kind, _src in _COMPILED[task_id]:
        m = rx.search(search)
        if m:
            return {'cause': 'agent', 'kind': kind, 'stage': stage, 'basis': basis_of(m)[:BASIS_MAX]}
    return None


def agent_note(cause: dict) -> str:
    """The fixed record-note prefix of an A run."""
    return f'{NOTE_PREFIX}kind={cause["kind"]}; stage={cause["stage"]}; {str(cause["basis"])[:200]}'


def last_exception_line(text: str) -> str:
    """The last non-empty line of a traceback text (what an undetermined note shows)."""
    lines = [ln.strip() for ln in (text or '').splitlines() if ln.strip()]
    return lines[-1] if lines else ''
