"""D9.5 simulator-source overlay ``sim_overlays/D9.5`` and its public text.

Rule changes: terrain checkpoints become historical once held for 21 consecutive samples (scoring id v5),
and the D9.5-only "faults cannot earn success or efficiency" rule is removed at its source
(``FAULT_DISQUALIFIES_SUCCESS`` and ``World.adjust_terminal_result`` in ``interface.py``).
Model-free, no cluster, no MuJoCo. The frozen package (REC) is only read, never imported or executed.
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import json
import unittest
from pathlib import Path

from caesrbench.agentpod.tasks import d9

SRC = Path(__file__).resolve().parents[1]
OVERLAY = SRC / 'caesrbench/agentpod/tasks/sim_overlays/D9.5'
LEGACY = SRC / 'caesrbench'          # repository legacy source, same bytes as the frozen simulator source
OV5 = SRC / 'caesrbench/agentpod/tasks/overrides/D9.5'
PREP = d9.PREPARED['D9.5']
SERVICES = ('development_simulator',) + tuple(f'final_simulator__{c}' for c in
                                              ('dev_1', 'dev_2', 'dev_3', 'hidden_1', 'hidden_2', 'hidden_3'))
HAVE_REC = all((PREP / 'runtime/services' / s / 'src').is_dir() for s in SERVICES)
TASK = 'caesrbench/tasks/d9_5_absolem/task.py'
INTERFACE = 'caesrbench/tasks/d9_5_absolem/interface.py'
RULES = 'caesrbench/tasks/d9_5_absolem/assets/public_rules.json'
OLD_STATUS = 'Shared-interface candidate; new hidden combinations unqualified'
NEW_STATUS = ('Shared-interface candidate; all six cases verified traversable by a privileged-state '
              'maintainer reference policy')


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest() -> dict:
    return json.loads((OVERLAY / 'overlay.json').read_text())


def changes(rel: str) -> tuple[list[str], list[str]]:
    old = (LEGACY.parent / rel).read_text().splitlines()
    new = (OVERLAY / 'files' / rel).read_text().splitlines()
    removed, added = [], []
    for line in difflib.unified_diff(old, new, lineterm='', n=0):
        if line.startswith(('---', '+++', '@@')):
            continue
        (removed if line.startswith('-') else added).append(line[1:])
    return removed, added


class OverlayManifest(unittest.TestCase):
    def test_format(self):
        obj = manifest()
        self.assertEqual((OVERLAY / 'overlay.json').read_text(),
                         json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + '\n')
        self.assertEqual(set(obj), {'files', 'reason', 'schema', 'set', 'version'})
        self.assertEqual((obj['schema'], obj['set'], obj['version']), ('c3-sim-overlay-v1', 'D9.5', 'r1'))
        self.assertEqual(set(obj['files']), {TASK, INTERFACE, RULES})
        self.assertTrue(obj['reason'].strip())
        for rel, entry in obj['files'].items():
            with self.subTest(rel):
                self.assertEqual(set(entry), {'replaces_sha256', 'sha256'})
                self.assertEqual(entry['sha256'], sha(OVERLAY / 'files' / rel))
                # the replaced bytes are the repository legacy source (same as the frozen simulator source)
                self.assertEqual(entry['replaces_sha256'], sha(LEGACY.parent / rel))
        files = sorted(str(p.relative_to(OVERLAY / 'files')) for p in (OVERLAY / 'files').rglob('*') if p.is_file())
        self.assertEqual(files, sorted(obj['files']))

    @unittest.skipUnless(HAVE_REC, 'prepared D9.5 package not on this host')
    def test_replaces_frozen_bytes_in_all_seven_services(self):
        for rel, entry in manifest()['files'].items():
            for service in SERVICES:
                with self.subTest(rel=rel, service=service):
                    self.assertEqual(sha(PREP / 'runtime/services' / service / 'src' / rel), entry['replaces_sha256'])

    def test_overlay_files_parse(self):
        for rel in (TASK, INTERFACE):
            ast.parse((OVERLAY / 'files' / rel).read_text())


class StatusLine(unittest.TestCase):
    """The six cases were traversed by a privileged-state reference policy, so neither the
    simulator's public rules file nor the agent's scene.json says "new hidden combinations unqualified"."""

    def test_public_rules_overlay_changes_two_lines(self):
        old = (LEGACY.parent / RULES).read_text().splitlines()
        new = (OVERLAY / 'files' / RULES).read_text().splitlines()
        self.assertEqual(len(old), len(new))
        changed = [(a, b) for a, b in zip(old, new) if a != b]
        self.assertEqual(changed, [
            (f'  "status": "{OLD_STATUS}",', f'  "status": "{NEW_STATUS}",'),
            ('    "scoring_id": "d95-absolem-checkpoints-linear-v4",',
             '    "scoring_id": "d95-absolem-checkpoints-linear-v5",')])
        json.loads((OVERLAY / 'files' / RULES).read_text())

    def test_agent_scene_json(self):
        text = (OV5 / 'scene.json').read_text()
        self.assertEqual(json.loads(text)['status'], NEW_STATUS)
        self.assertNotIn('unqualified', text)
        self.assertEqual(d9.public_overrides('D9.5', Path('rpc'))['scene.json'], OV5 / 'scene.json')

    @unittest.skipUnless(HAVE_REC, 'prepared D9.5 package not on this host')
    def test_agent_scene_json_is_the_frozen_one_with_the_status_replaced(self):
        raw = (PREP / 'package/package/public/scene.json').read_text()
        self.assertEqual(raw.count(OLD_STATUS), 1)
        self.assertEqual((OV5 / 'scene.json').read_text(), raw.replace(OLD_STATUS, NEW_STATUS))


class OverlayDiff(unittest.TestCase):
    def test_task_py_is_patch_a_only(self):
        removed, added = changes(TASK)
        self.assertEqual(removed, [
            'SCORING_ID = "d95-absolem-checkpoints-linear-v4"',
            '        credit = {',
            '            key: bool(enough and all((s["terrain_checkpoints"][key] for s in window)))',
            '            for key in TERRAIN_KEYS.values()',
            '        }',
        ])
        self.assertEqual(added, [
            'SCORING_ID = "d95-absolem-checkpoints-linear-v5"',
            '        self.earned = {key: False for key in TERRAIN_KEYS.values()}',
            '        window = self.samples[-21:]',
            '        if len(window) == 21:',
            '            for key in self.earned:',
            '                if all(s["terrain_checkpoints"][key] for s in window):',
            '                    self.earned[key] = True',
            '        credit = {key: bool(self.earned[key]) for key in TERRAIN_KEYS.values()}',
            '            earned=dict(self.earned),',
            '        self.earned = dict(snapshot["earned"])',
        ])

    def test_interface_py_drops_the_fault_rule_only(self):
        removed, added = changes(INTERFACE)
        self.assertEqual(added, [])
        self.assertEqual(len(removed), 16)
        self.assertEqual(removed[0], 'FAULT_DISQUALIFIES_SUCCESS = True')
        # exactly the flag line and the whole method (with its trailing blank line) are gone
        method = ('    def adjust_terminal_result(self, out, reason):\n'
                  '        if reason in (\n'
                  '            "stage_timeout",\n'
                  '            "agent_fault",\n'
                  '            "protocol_fault",\n'
                  '            "resource_limit",\n'
                  '        ):\n'
                  '            out.update(\n'
                  '                success=False,\n'
                  '                success_score=0.0,\n'
                  '                efficiency_score=0.0,\n'
                  '                score=out["completion_score"],\n'
                  '            )\n'
                  '        return out\n'
                  '\n')
        old = (LEGACY.parent / INTERFACE).read_text()
        self.assertEqual(old.count(method), 1)
        text = (OVERLAY / 'files' / INTERFACE).read_text()
        self.assertEqual(old.replace('FAULT_DISQUALIFIES_SUCCESS = True\n', '').replace(method, ''), text)
        self.assertNotIn('FAULT_DISQUALIFIES_SUCCESS', text)
        self.assertNotIn('adjust_terminal_result', text)

    def test_restore_and_snapshot_carry_history(self):
        tree = ast.parse((OVERLAY / 'files' / TASK).read_text())
        task = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Task')
        methods = {n.name: ast.unparse(n) for n in task.body if isinstance(n, ast.FunctionDef)}
        self.assertIn('earned=dict(self.earned)', methods['snapshot'])
        self.assertIn("self.earned = dict(snapshot['earned'])", methods['restore'])
        self.assertIn('self.earned = {key: False for key in TERRAIN_KEYS.values()}', methods['reset'])
        # goal and stopped still use the current sample and the final window
        self.assertIn("credit['goal'] = bool(self.samples[-1]['goal'] and (not self.terminated))", methods['score'])
        self.assertIn("all((s['goal'] and s['stopped'] for s in window))", methods['score'])


class PublicText(unittest.TestCase):
    NEW_EVAL = (
        'Historical credit persists after reversing or subsequent failure.',
        'A terrain checkpoint is earned at the control boundary where this condition has held at 21 consecutive '
        'control boundaries, spanning one second, and is then kept as historical credit: later reversing, losing '
        'valid support, rollover or falling into the gap does not revoke it.',
        'Rewind to a state before that boundary restores the checkpoint history of that state; discarded branch '
        'achievements never transfer.',
        'The goal checkpoint uses the current sample; leaving the destination revokes it.',
        'Stopped credit uses the final one-second window and is revoked when the condition is lost.',
        'Policy exception, malformed output, protocol fault, callback/init timeout, policy lifetime timeout or '
        'wall/resource exhaustion ends at the last complete state and scores that state, including success and '
        'efficiency.',
    )
    OLD_EVAL = (
        'with valid support for the final one-second window.',
        'Each terrain checkpoint requires this condition at all final 21 control boundaries',
        'No historical checkpoint latch is introduced',
        'reversing or losing validity can revoke terrain credit',
        'cannot earn success or efficiency; only the resulting completion credit remains',
    )
    NEW_TASK = (
        '# D9.5 Absolem — precision-gap / scoring V5 candidate',
        'All six cases (the three development cases and the three scored cases) have been verified traversable '
        'from start to goal by a maintainer reference policy that reads privileged simulator state.',
        'Read EVALUATION.md for checkpoint validity and history.',
        'A terrain checkpoint becomes historical credit once its condition has held for one second (21 consecutive '
        'control boundaries); later reversing, invalid support, rollover or falling into the gap does not revoke '
        'it, and a rewind to before that moment discards it.',
        'previously earned terrain credit remains.',
        'These are the current reviewed rules; no extra terminal condition is introduced.',
    )
    OLD_TASK = (
        'scoring V4 candidate',
        'New cases are not solution-qualified.',
        'checkpoint validity and revocation',
        'No new historical terrain credit is added',
        'final one-second windows still govern terrain and stationary credit',
        'any terrain credit still satisfying its final window remains',
        'no historical credit or extra terminal condition',
    )

    def test_evaluation(self):
        text = (OV5 / 'EVALUATION.md').read_text()
        for s in self.NEW_EVAL:
            self.assertIn(s, text)
        self.assertEqual(text.count('Historical credit persists after reversing or subsequent failure.'), 3)
        for s in self.OLD_EVAL:
            self.assertNotIn(s, text)

    def test_task(self):
        text = (OV5 / 'TASK.md').read_text()
        for s in self.NEW_TASK:
            self.assertIn(s, text)
        for s in self.OLD_TASK:
            self.assertNotIn(s, text)

    def test_no_override_file_keeps_the_old_rules(self):
        for path in sorted(OV5.glob('*.md')):
            text = path.read_text()
            with self.subTest(path.name):
                for s in self.OLD_EVAL + self.OLD_TASK:
                    self.assertNotIn(s, text)


if __name__ == '__main__':
    unittest.main()
