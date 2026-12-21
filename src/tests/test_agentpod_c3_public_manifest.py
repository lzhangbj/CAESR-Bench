"""The agent's ``/public/manifest.json`` of the C3 tasks lists the hashes of the delivered files
(coordination rule 2026-11-12). Model-free, no cluster."""
from __future__ import annotations

import hashlib
import json
import unittest

from caesrbench.agentpod.tasks import c3_public_manifest as pm
from caesrbench.agentpod.tasks import d7

HAVE_REC = all(p.is_dir() for p in d7.PREPARED.values())


def sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@unittest.skipUnless(HAVE_REC, 'prepared C3 packages not on this host')
class PublicManifest(unittest.TestCase):
    def test_fifteen_tasks(self):
        self.assertEqual(len(pm.task_ids()), 15)
        self.assertEqual({t.split('.')[0] for t in pm.task_ids()}, {'D7', 'D8', 'D9'})

    def test_override_manifest_is_the_generated_one(self):
        for tid in pm.task_ids():
            with self.subTest(tid):
                self.assertTrue(pm.override_path(tid).is_file(), 'run python -m caesrbench.agentpod.tasks.c3_public_manifest')
                self.assertEqual(pm.override_path(tid).read_bytes(), pm.build(tid),
                                 'stale: run python -m caesrbench.agentpod.tasks.c3_public_manifest')
        self.assertEqual(pm.main(['--check']), 0)

    def test_every_listed_hash_is_the_hash_of_the_delivered_file(self):
        replaced_total = 0
        for tid in pm.task_ids():
            frozen = json.loads((pm.public_dir(tid) / pm.NAME).read_text())
            new = json.loads(pm.override_path(tid).read_text())
            delivered = pm.delivered_overrides(tid)
            with self.subTest(tid):
                # same shape and same file list as the frozen manifest; only hashes of replaced files differ
                self.assertEqual({k: v for k, v in new.items() if k != 'files'},
                                 {k: v for k, v in frozen.items() if k != 'files'})
                self.assertEqual(list(new['files']), list(frozen['files']))
                self.assertNotIn(pm.NAME, new['files'])
                for name, digest in new['files'].items():
                    path = delivered.get(name, pm.public_dir(tid) / name)
                    self.assertEqual(digest, sha(path), f'{tid}/{name}')
                    if name in delivered:
                        replaced_total += 1
                    else:
                        self.assertEqual(digest, frozen['files'][name], f'{tid}/{name}')
                # the replaced files include the network c3_rpc.py and the task texts
                self.assertIn('c3_rpc.py', delivered)
                self.assertIn('c3_rpc.py', new['files'])
                self.assertIn('AGENT_INSTRUCTIONS.md', delivered)
                # the manifest override itself is delivered with the other overrides
                mod, _ = pm._modules()[tid]
                from caesrbench.agentpod.tasks_c3 import NET_RPC
                self.assertEqual(mod.public_overrides(tid, NET_RPC)[pm.NAME], pm.override_path(tid))
        self.assertGreaterEqual(replaced_total, 69 + 15)        # 69 text/budget files and 15 c3_rpc.py at the start

    def test_frozen_manifests_round_trip(self):
        for tid in pm.task_ids():
            raw = (pm.public_dir(tid) / pm.NAME).read_bytes()
            self.assertEqual(pm.dumps(json.loads(raw)), raw, tid)


try:
    from tests import c3_offline
except ImportError:  # pragma: no cover - run as a plain script from src/tests
    import c3_offline


def setUpModule():
    c3_offline.enter()          # no kubectl on PATH while this module runs


def tearDownModule():
    c3_offline.leave()


if __name__ == '__main__':
    unittest.main()
