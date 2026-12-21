"""The C3 reference step counts (efficiency scale R) never appear in the text an agent gets.

The C3 efficiency score is ``40 x min(1, R / N)``; ``R`` is not
disclosed (every ``EVALUATION.md``: "efficiency reference scales ... are not disclosed"). D7.1's
``TASK.md`` once stated the old value (a reference duration scale of 100 s of simulated time, 5000
actions); this test would have caught it and keeps such a sentence from coming back.

Checked, per task (15 tasks, D7.1-D9.5):

* every text file (``.md``, ``.json``, ``.txt``, ``.py``) the agent's ``/public`` gets from the harness:
  ``tasks/overrides/<task>/`` and the other delivered overrides of the task module's
  ``public_overrides`` (network ``c3_rpc.py``, ``public_check.py``, ``run_policy.py``); always checked;
* the files of the frozen public directory (``c3_public_manifest.public_dir``) that no override
  replaces (a replaced frozen file is never seen by the agent); skipped when the frozen package is
  not on this host;
* the fixed harness text that joins the instruction: ``d7.ONLINE_NOTE``, ``d9.POLICY_NOTE``,
  ``tasks_c3.PREFACE`` and the module-level strings of ``agentpod.instruction`` (always), and the
  full ``instruction_for`` text of the registry spec (when the frozen package is on this host).

Values: the old ``R`` from the trusted simulator source (``tasks.c3_common.current_scoring.SCALES``)
and the new ``R`` from every tracked harness table (``c3_reference_steps.TABLE_VERSIONS``: v1
``c3_reference_steps.json`` and v2 ``c3_reference_steps_v2.json``); nothing
hard-coded.

Rules (:func:`violations`):

(a) a sentence that names a reference/efficiency scale (:data:`KEYWORDS`) and contains a digit,
    unless the sentence is a non-disclosure statement (:data:`NEGATION`);
(b) the old value or any table's value of the task next to an action/step unit (:func:`_value_patterns`), in
    either order, and the old value in simulated seconds (old ``R`` x the task's control period,
    read from the trusted source constant in :data:`CONTROL_DT_SOURCES`) next to a seconds-of-
    simulation unit.

Exceptions (:data:`EXCEPTIONS`, masked before the rules run; each with its reason).
"""
from __future__ import annotations

import ast
import json
import re
import unittest
from pathlib import Path

from caesrbench.agentpod import instruction
from caesrbench.agentpod.tasks import c3_public_manifest as cpm
from caesrbench.agentpod.tasks import c3_reference_steps as c3ref
from caesrbench.agentpod.tasks import d7, d9
from caesrbench.agentpod import tasks_c3
from caesrbench.tasks.c3_common.current_scoring import SCALES

SRC = Path(__file__).resolve().parents[1]
TRUSTED_TASKS = SRC / 'caesrbench' / 'tasks'
TABLES = tuple(c3ref.TABLE_VERSIONS.values())      # every tracked table (v1 and v2)
TEXT_SUFFIXES = ('.md', '.json', '.txt', '.py')
TASKS = cpm.task_ids()

# The control period of each task, read as a literal from the trusted simulator source (file under
# caesrbench/tasks, regex with one group). Every task has one; a task missing here only loses the
# simulated-seconds part of rule (b).
CONTROL_DT_SOURCES = {
    'D7.1': ('d7_1_tool_assembly/mixer_quick.py', r'^CONTROL_DT\s*=\s*([0-9.]+)'),
    'D7.2': ('d7_2_getup/interface.py', r"InterfaceSpec\('D7\.2',\s*PROFILE,\s*([0-9.]+)"),
    'D7.3': ('d7_3_bdouble/scene.py', r'^CONTROL_DT\s*=\s*([0-9.]+)'),
    'D7.4': ('d7_4_cooperative_navigation/interface.py', r"RecoveryInterfaceSpec\('D7\.4',\s*PROFILE,\s*([0-9.]+)"),
    'D7.5': ('d7_5_table_tennis/physics.py', r'^CONTROL_DT\s*=\s*([0-9.]+)'),
    'D8.1': ('d8_1_cable_assembly/task.py', r'^CONTROL_DT\s*=\s*([0-9.]+)'),
    'D8.2': ('d8_2_heavy_lift/robot.py', r'^CONTROL_DT\s*=\s*([0-9.]+)'),
    'D8.3': ('d8_3_deadstick/interface.py', r"'control_dt_s':\s*([0-9.]+)"),
    'D8.4': ('d8_4_beam_installation/scene.py', r'^CONTROL_DT\s*=\s*([0-9.]+)'),
    'D8.5': ('d8_5_vestibule/scene.py', r'^CONTROL_DT\s*=\s*([0-9.]+)'),
    'D9.1': ('d9_1_inhand/interface.py', r'control_dt_s\s*=\s*([0-9.]+)'),
    'D9.2': ('d9_2_load_passage/interface.py', r'control_dt_s\s*=\s*([0-9.]+)'),
    'D9.3': ('d9_3_docking/interface.py', r'control_dt_s\s*=\s*([0-9.]+)'),
    'D9.4': ('d9_4_slung_load/interface.py', r'control_dt_s\s*=\s*([0-9.]+)'),
    'D9.5': ('d9_5_absolem/interface.py', r'control_dt_s\s*=\s*([0-9.]+)'),
}

# Rule (a): wording that names a reference step count / efficiency scale.
KEYWORDS = re.compile(
    r'参考时长|参考尺度|参考步|参考动作'
    r'|\breference[ _-]+(?:duration|time|length|scale|horizon|action|tick|step)s?\b'
    r'|\befficiency[ _-]+(?:target|reference|scale)s?\b'
    r'|\bdesign[ _-]+scales?\b', re.I)
# Rule (a) whitelist: a sentence that says the scale is not disclosed (e.g. "... efficiency reference
# scales and numerical scores are not disclosed", "No ... efficiency reference are disclosed", or
# the same statement in Chinese) is not a disclosure.
NEGATION = re.compile(
    r'\b(?:are|is)\s+not\s+(?:publicly\s+)?(?:disclosed|published|revealed|provided)\b'
    r'|\bnot\s+disclosed\b'
    r'|\bno\b[^.;]*\b(?:is|are)\s+disclosed\b'
    r'|不公开|不披露|未公开|不予公开|不提供', re.I)
# Sentence boundaries: Chinese full stop / semicolon / newline, or ASCII .!?; followed by whitespace
# (so decimals such as 0.02 stay inside a sentence).
SENTENCE_END = re.compile(r'(?<=[。！？；\n])|(?<=[.!?;])\s+')

UNIT_AFTER = r'(?:control\s+)?(?:actions?|ticks?|steps?|control|个动作|个控制|步)'
UNIT_BEFORE = r'(?:actions?|ticks?|steps?|control|动作数?|步数?)'
SECONDS_AFTER = r'(?:秒仿真时间|秒的仿真时间|simulated\s+seconds|seconds\s+of\s+simulat(?:ed|ion)(?:\s+time)?|simulation\s+seconds)'


def _exceptions(task_id: str) -> list:
    """``[(regex, reason)]`` spans removed before the rules run (rule (c) of the order)."""
    old = SCALES[task_id].reference_ticks
    out = [
        (r'\b(?:batch_)?max_actions\b["\']?\s*[:=]\s*\d+',
         '`max_actions` / `batch_max_actions` is the most actions one call may carry (a per-batch limit '
         'of the interface), not the efficiency reference.'),
        (r'(?:at\s+most|up\s+to|max(?:imum)?)\s+\d[\d,]*\s+actions?\s+per\s+(?:batch|call|step\s+call|request)',
         'a per-batch/per-call action limit is an interface limit, not the efficiency reference.'),
        (r'每批(?:最多)?\s*\d+\s*个?动作|单次(?:最多)?\s*\d+\s*个?动作',
         'a per-batch action limit (Chinese wording) is an interface limit, not the efficiency reference.'),
    ]
    if task_id.startswith(('D8.', 'D9.')):
        cap = 20 * old
        out.append((rf'(?<![\d.,]){cap}(?![\d])|(?<![\d.,]){cap:,}(?![\d])',
                    f'the public final action cap of D8/D9 ({cap} = 20 x the old reference; '
                    'current_scoring.final_action_limit) is a hard limit the agent must know, not the '
                    'efficiency reference.'))
    if task_id == 'D9.5':
        out.append((r'Limits stay at 10000 actions \(500 simulation seconds\)',
                    'D9.5: "Limits stay at 10000 actions (500 simulation seconds)" is the action cap '
                    '(20 x the old reference 500) and its duration, not the efficiency reference; it is '
                    'listed although the final-cap rule already masks 10000, because D9.5\'s new and old '
                    'reference 500 equals the number of simulation seconds in it.'))
    return out


def reference_values(task_id: str) -> tuple:
    """``(old, new, ...)`` reference step counts: simulator source, then each harness table of
    :data:`TABLES` (v1, v2)."""
    return (SCALES[task_id].reference_ticks,
            *(int(json.loads(t.read_text())['tasks'][task_id]['reference']) for t in TABLES))


def control_dt(task_id: str):
    src = CONTROL_DT_SOURCES.get(task_id)
    if not src:
        return None
    path = TRUSTED_TASKS / src[0]
    if not path.is_file():
        return None
    m = re.search(src[1], path.read_text(), re.M)
    return float(m.group(1)) if m else None


def _num_alternatives(v) -> list:
    """Spellings of a number: 5000, 5,000; 100, 100.0."""
    if isinstance(v, float) and not v.is_integer():
        return [re.escape(f'{v:g}')]
    v = int(round(v))
    alts = {str(v), f'{v:,}'}
    return [re.escape(a) + r'(?:\.0+)?' for a in sorted(alts, key=len, reverse=True)]


def _value_patterns(task_id: str) -> list:
    old, *table_values = reference_values(task_id)
    pats = []
    for v in sorted({old, *table_values}):
        for a in _num_alternatives(v):
            num = rf'(?<![\d.,]){a}(?![\d]|[.,]\d)'
            pats.append((rf'{num}\s*{UNIT_AFTER}(?![A-Za-z])', f'value {v} before an action/step unit'))
            pats.append((rf'{UNIT_BEFORE}\s*(?:of|=|:|：|为|是)?\s*{num}', f'value {v} after an action/step unit'))
    dt = control_dt(task_id)
    if dt:
        secs = round(old * dt, 6)
        for a in _num_alternatives(int(secs) if float(secs).is_integer() else secs):
            pats.append((rf'(?<![\d.,]){a}(?![\d]|[.,]\d)\s*{SECONDS_AFTER}',
                         f'old reference {old} x control period {dt:g} s = {secs:g} simulated seconds'))
    return pats


def violations(task_id: str, text: str) -> list:
    """``[(rule, sentence)]`` of ``text`` for ``task_id``; empty when nothing discloses ``R``."""
    for pat, _reason in _exceptions(task_id):
        text = re.sub(pat, ' <exempt> ', text, flags=re.I)
    found = []
    value_patterns = [(re.compile(p, re.I), reason) for p, reason in _value_patterns(task_id)]
    for sentence in SENTENCE_END.split(text):
        s = sentence.strip()
        if not s:
            continue
        if KEYWORDS.search(s) and re.search(r'\d', s) and not NEGATION.search(s):
            found.append(('a', s))
            continue
        for pat, reason in value_patterns:
            if pat.search(s):
                found.append((f'b: {reason}', s))
                break
    return found


def override_texts(task_id: str) -> dict:
    """``{public name: host file}`` of the delivered overrides with a text suffix (always present)."""
    return {name: p for name, p in cpm.delivered_overrides(task_id).items()
            if Path(name).suffix in TEXT_SUFFIXES and p.is_file()}


def frozen_texts(task_id: str):
    """``{public name: frozen file}`` not replaced by an override; ``None`` when not on this host.
    ``manifest.json`` is excluded: the delivered one is the override (``overrides/<task>/manifest.json``)."""
    root = cpm.public_dir(task_id)
    if not root.is_dir():
        return None
    replaced = set(cpm.delivered_overrides(task_id)) | {cpm.NAME}
    return {f.relative_to(root).as_posix(): f for f in sorted(root.rglob('*'))
            if f.is_file() and not f.is_symlink() and f.suffix in TEXT_SUFFIXES
            and f.relative_to(root).as_posix() not in replaced}


def template_texts() -> dict:
    """Fixed harness text joined into every C3 instruction."""
    out = {'d7.ONLINE_NOTE': d7.ONLINE_NOTE, 'd9.POLICY_NOTE': d9.POLICY_NOTE, 'tasks_c3.PREFACE': tasks_c3.PREFACE}
    tree = ast.parse(Path(instruction.__file__).read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            value = getattr(instruction, node.targets[0].id, None)
            if isinstance(value, str):
                out[f'instruction.{node.targets[0].id}'] = value
    return out


HAVE_FROZEN = all(cpm.public_dir(t).is_dir() for t in TASKS)
DELETED_SENTENCE = '参考时长尺度为 100 秒仿真时间（5000 actions），不是回合硬上限。'
NEGATIVE_SENTENCE = '具体评分公式、checkpoint 权重、效率参考尺度及数值分数不公开。'
NEGATIVE_SENTENCE_EN = ('Numerical scoring formulas, checkpoint weights, efficiency reference scales and numerical '
                        'scores are not disclosed.')


def _report(hits: list) -> str:
    return '\n'.join(f'{t} {name}: [{rule}] {s[:300]}' for t, name, rule, s in hits)


class ReferenceNotDisclosedTest(unittest.TestCase):
    def test_values_read(self):
        self.assertEqual(len(TASKS), 15)
        self.assertGreaterEqual(len(TABLES), 2)
        self.assertTrue(all(t.is_file() for t in TABLES))
        self.assertEqual(reference_values('D9.3')[1:], (200, 150))
        self.assertEqual(reference_values('D8.3')[1:], (900, 800))
        for t in TASKS:
            values = reference_values(t)
            self.assertEqual(len(values), 1 + len(TABLES))
            for v in values:
                self.assertGreater(v, 0)
            self.assertIsNotNone(control_dt(t), f'{t}: control period not found in trusted source')

    def test_detector_catches_deleted_sentence(self):
        """The D7.1 sentence removed from TASK.md is a violation (rules a and b)."""
        hits = violations('D7.1', DELETED_SENTENCE)
        self.assertTrue(hits)
        self.assertEqual(hits[0][0], 'a')
        # Without the keyword, rule (b) alone still catches the value next to "actions".
        self.assertTrue(violations('D7.1', '回合时长为 5000 actions。'))
        self.assertTrue(violations('D7.1', 'Plan for about 100 simulated seconds.'))
        self.assertTrue(violations('D7.1', 'The reference horizon is 1000 control ticks.'))

    def test_detector_accepts_non_disclosure(self):
        for t in TASKS:
            self.assertEqual(violations(t, NEGATIVE_SENTENCE), [])
            self.assertEqual(violations(t, NEGATIVE_SENTENCE_EN), [])

    def test_exceptions(self):
        """Each listed exception is not a violation; the masked spans are only those."""
        self.assertEqual(violations('D9.5', 'Limits stay at 10000 actions (500 simulation seconds).'), [])
        for t in TASKS:
            if t.startswith(('D8.', 'D9.')):
                cap = 20 * SCALES[t].reference_ticks
                self.assertEqual(violations(t, f'final 最多 {cap} actions。'), [], t)
                self.assertEqual(violations(t, f'Final maximum {cap} actions at 50 ms.'), [], t)
            for v in reference_values(t):
                self.assertEqual(violations(t, f'"batch_max_actions": {v}'), [], t)
        # The exceptions do not hide the D7.1 sentence.
        self.assertTrue(violations('D7.1', DELETED_SENTENCE))

    def test_override_texts(self):
        hits = []
        for t in TASKS:
            files = override_texts(t)
            self.assertIn('TASK.md', files, t)
            for name, p in files.items():
                for rule, s in violations(t, p.read_text(errors='replace')):
                    hits.append((t, name, rule, s))
        self.assertEqual(hits, [], '\n' + _report(hits))

    def test_frozen_public_texts_not_replaced(self):
        if not HAVE_FROZEN:
            self.skipTest('frozen C3 public directories not on this host')
        hits = []
        for t in TASKS:
            for name, p in frozen_texts(t).items():
                for rule, s in violations(t, p.read_text(errors='replace')):
                    hits.append((t, name, rule, s))
        self.assertEqual(hits, [], '\n' + _report(hits))

    def test_instruction_templates(self):
        hits = []
        for name, text in template_texts().items():
            for t in TASKS:
                for rule, s in violations(t, text):
                    hits.append((t, name, rule, s))
        self.assertEqual(hits, [], '\n' + _report(hits))

    def test_full_instruction(self):
        if not HAVE_FROZEN:
            self.skipTest('frozen C3 packages not on this host')
        from caesrbench.agentpod.tasks import registry
        hits = []
        for t in TASKS:
            text = instruction.instruction_for(registry.get_task(t), 3600, 600)
            for rule, s in violations(t, text):
                hits.append((t, 'instruction', rule, s))
        self.assertEqual(hits, [], '\n' + _report(hits))


if __name__ == '__main__':
    unittest.main()
