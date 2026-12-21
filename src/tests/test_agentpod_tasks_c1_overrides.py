"""Model-free checks of the C1 override files (D1.1-D3.5).

Pins that the override ``budget.json`` files no longer carry the old
guest-level limits, the per-command time limit or the readiness flags (no program reads them
from the overrides: the harness budget checks read the frozen package's ``budget.json``), they
still parse, and every task still builds with the same development resources. Also pins that
no override text keeps the old-harness submission/finish wording. No cluster.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from caesrbench.agentpod.tasks import registry

OVERRIDES = Path(registry.__file__).resolve().parent / 'overrides'
TASKS = [f'D{a}.{b}' for a in (1, 2, 3) for b in range(1, 6)]
REMOVED = {'command_wall_seconds', 'processes', 'open_files_per_process', 'session_ready',
           'runtime_ready', 'official_run'}
STALE = ('freezes the package', 'freeze exact bytes', 'freeze exact\nbytes', 'To finish, run',
         'once the session preface allows it', 'until the deadline is near', 'not final submission')
DEV = {   # task: (cpu, memory, gpu) of the development Pod
    **{t: ('8', '32Gi', 1) for t in ('D1.1', 'D1.2', 'D1.4', 'D2.1', 'D2.2',
                                     'D3.1', 'D3.2', 'D3.3', 'D3.4', 'D3.5')},
    'D1.3': ('16', '128Gi', 2), 'D1.5': ('16', '128Gi', 2),
    **{t: ('8', '64Gi', 1) for t in ('D2.3', 'D2.4', 'D2.5')},
}


def _keys(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from _keys(v)
    elif isinstance(node, list):
        for v in node:
            yield from _keys(v)


class C1OverrideTests(unittest.TestCase):
    def test_budget_overrides_drop_old_keys(self):
        for t in TASKS:
            with self.subTest(task=t):
                data = json.loads((OVERRIDES / t / 'budget.json').read_text())
                keys = set(_keys(data))
                self.assertFalse({k for k in keys if k.startswith('guest_')}, t)
                self.assertFalse(keys & REMOVED, t)
                self.assertNotIn('Design limits only', json.dumps(data))
                self.assertIn('development', data['stages'])

    def test_dev_resources_unchanged(self):
        for t in TASKS:
            with self.subTest(task=t):
                try:
                    spec = registry.get_task(t)
                except FileNotFoundError as exc:      # package cache absent on this host
                    self.skipTest(f'{t}: {exc}')
                r = spec.dev_resources
                self.assertEqual((r.cpu, r.memory, r.gpu), DEV[t])
                pub = [m for m in spec.materials if m.target == '/public'][0]
                self.assertEqual(Path(pub.overrides['budget.json']), OVERRIDES / t / 'budget.json')

    def test_d3_judge_budget_matches_evaluation_default(self):
        """The judge stage limit the agent reads in /public/budget.json is the evaluation's default:
        5400 s for D3.4 and D3.5, 1800 s unchanged for D3.1-D3.3."""
        from caesrbench.agentpod.tasks import d3, d3_component, d3_separate
        evaluation = {'D3.1': d3_component.JUDGE_SECONDS, 'D3.2': d3_component.JUDGE_SECONDS,
                      'D3.3': d3.JUDGE_SECONDS['D3.3'], 'D3.4': d3_separate.JUDGE_SECONDS,
                      'D3.5': d3.JUDGE_SECONDS['D3.5']}
        self.assertEqual(evaluation, {'D3.1': 1800, 'D3.2': 1800, 'D3.3': 1800, 'D3.4': 5400, 'D3.5': 5400})
        for t, want in evaluation.items():
            with self.subTest(task=t):
                stages = json.loads((OVERRIDES / t / 'budget.json').read_text())['stages']
                self.assertEqual(stages['judge']['active_seconds'], want)
                self.assertEqual(stages['development']['active_seconds'], 3600)     # agent budget untouched

    def test_no_stale_override_text(self):
        files = [p for t in TASKS for p in (OVERRIDES / t).rglob('*') if p.is_file()]
        self.assertTrue(files)
        for p in files:
            text = p.read_text()
            for phrase in STALE:
                self.assertNotIn(phrase, text, f'{p}: {phrase!r}')


if __name__ == '__main__':
    unittest.main()


class C1PublicManifestTests(unittest.TestCase):
    """Rule: a hash list in /public gives the hash of the DELIVERED file."""

    def _have(self, task):
        from caesrbench.agentpod.tasks import c1_public_manifest as pm
        try:
            return (pm.frozen_public(task) / pm.MANIFEST).is_file()
        except Exception:
            return False

    def test_d3_delivered_manifest_lists_the_delivered_files(self):
        import hashlib
        from caesrbench.agentpod.tasks import c1_public_manifest as pm
        done = 0
        for task in pm.TASKS:
            if not self._have(task):
                continue                                   # package not on this machine
            text, changed = pm.derive(task)
            committed = OVERRIDES / task / pm.MANIFEST
            self.assertEqual(committed.read_text(), text, f'{task}: run c1_public_manifest --write')
            delivered = json.loads(text)
            frozen = json.loads((pm.frozen_public(task) / pm.MANIFEST).read_text())
            self.assertEqual(set(delivered), set(frozen), task)
            overrides = pm.override_files(task)
            self.assertEqual(set(changed), set(overrides), task)         # every override differs from the frozen file
            for rel, sha in delivered.items():
                if rel in overrides:
                    self.assertEqual(sha, hashlib.sha256(overrides[rel].read_bytes()).hexdigest(), (task, rel))
                    self.assertNotEqual(sha, frozen[rel], (task, rel))
                else:
                    self.assertEqual(sha, frozen[rel], (task, rel))
            # the development Pod really gets this file on /public
            spec = registry.get_task(task)
            public = [m for m in spec.materials if m.target == '/public']
            self.assertEqual(len(public), 1, task)
            self.assertEqual(Path(public[0].overrides[pm.MANIFEST]).resolve(), committed.resolve(), task)
            done += 1
        if not done:
            self.skipTest('no D3 package on this machine')

    def test_no_agent_readable_file_lists_the_frozen_hash_of_an_overridden_file(self):
        import hashlib
        import re
        hexes = re.compile(r'\b[0-9a-f]{64}\b')
        text_suffixes = ('.json', '.md', '.txt', '.py', '.yaml', '.yml', '.toml', '.cfg', '.csv', '.sha256')
        done = 0
        for task in TASKS:
            spec = registry.get_task(task)
            public = [m for m in spec.materials if m.target == '/public']
            if len(public) != 1 or not public[0].sources:
                continue
            root = Path(public[0].sources[0].path)
            if not root.is_dir():
                continue                                   # package not on this machine
            overrides = {rel: Path(p) for rel, p in public[0].overrides.items()}
            stale = set()
            for rel, path in overrides.items():
                if (root / rel).is_file():
                    old = hashlib.sha256((root / rel).read_bytes()).hexdigest()
                    if old != hashlib.sha256(path.read_bytes()).hexdigest():
                        stale.add(old)
            for p in sorted(root.rglob('*')):
                if not p.is_file() or p.is_symlink() or p.suffix.lower() not in text_suffixes:
                    continue
                rel = p.relative_to(root).as_posix()
                seen = overrides.get(rel, p)
                if seen.stat().st_size > 32 * 1024 * 1024:
                    continue
                found = stale & set(hexes.findall(seen.read_text(errors='replace')))
                self.assertFalse(found, f'{task}: {rel} lists the frozen hash of an overridden file')
            done += 1
        if not done:
            self.skipTest('no C1 package on this machine')
