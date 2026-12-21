"""C4 (D10-D12) public hash manifest with the sha256 of the DELIVERED override files.

Rule (all task families): in a hash list the agent can read under ``/public``, the
entry of a file replaced by an override is the hash of the delivered file; the trusted side keeps
the frozen original. Generator: :mod:`caesrbench.agentpod.tasks.c4_public_manifest`.
Model-free, no cluster; the release-dependent tests skip when the C4 releases are not on this host.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Host rule: temporary files never go to the system temporary directory.
if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

from caesrbench.agentpod.tasks import c4_public_manifest as pm  # noqa: E402
from caesrbench.agentpod.tasks import c4_release, d10, d11, d12  # noqa: E402

TASKS = pm.TASKS
RELEASES = c4_release.releases_root()
HAVE_RELEASES = all((RELEASES / f'{t}.descriptor.json').is_file() for t in TASKS)
FAMILY = {'D10': d10, 'D11': d11, 'D12': d12}
# entries of the frozen manifest replaced in the delivered one: D10 19, D11 25, D12 25
# (D12.2 has an instruction_config.json override for the D12 wording)
EXPECTED_CHANGED = {'D10.1': 5, 'D10.2': 3, 'D10.3': 4, 'D10.4': 4, 'D10.5': 3,
                    'D11.1': 5, 'D11.2': 5, 'D11.3': 5, 'D11.4': 5, 'D11.5': 5,
                    'D12.1': 5, 'D12.2': 5, 'D12.3': 5, 'D12.4': 5, 'D12.5': 5}


def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def name_of(task: str) -> str:
    """Manifest file name without the release (d10's constant; manifest.json for D11/D12)."""
    return d10.PUBLIC_MANIFESTS[task] if task.startswith('D10') else 'manifest.json'


def delivered(task: str) -> dict:
    return FAMILY[task.split('.')[0]].override_files(task)


class ReleaseFree(unittest.TestCase):
    def test_fifteen_tasks(self):
        self.assertEqual(len(TASKS), 15)
        self.assertEqual(sum(EXPECTED_CHANGED.values()), 69)

    def test_override_manifest_is_delivered(self):
        for task in TASKS:
            with self.subTest(task):
                files = delivered(task)
                self.assertIn(name_of(task), files)
                self.assertEqual(files[name_of(task)], pm.OVERRIDES / task / name_of(task))
        self.assertIs(d12.override_files, d11.override_files)

    def test_listed_override_hashes_are_the_delivered_files(self):
        for task in TASKS:
            with self.subTest(task):
                files = delivered(task)
                obj = json.loads(files[name_of(task)].read_text())
                listed = obj[pm.hash_key(task)]
                self.assertNotIn(name_of(task), listed)
                others = {rel: p for rel, p in files.items() if rel != name_of(task)}
                self.assertTrue(others)
                for rel, path in others.items():
                    self.assertIn(rel, listed, f'{task}: override {rel} not in the manifest')
                    self.assertEqual(listed[rel], sha(path), f'{task}: {rel}')

    def test_eval_manifest_lists_the_delivered_client(self):
        """D12 program Pod: overrides/<task>.eval/ holds only manifest.json,
        whose client and document entries are the delivered files' sha256; the development set is
        not touched."""
        self.assertEqual(pm.EVAL_TASKS, tuple(f'D12.{n}' for n in range(1, 6)))
        for task in pm.EVAL_TASKS:
            with self.subTest(task):
                client = d12.CLIENT_PATHS[task]
                d = pm.OVERRIDES / f'{task}.eval'
                self.assertEqual(pm.eval_override_dir(task), d)
                self.assertEqual(sorted(p.relative_to(d).as_posix() for p in d.rglob('*')), ['manifest.json'])
                self.assertFalse((d / 'manifest.json').is_symlink())
                self.assertEqual(pm.eval_extra_files(task), [])
                over = pm.program_overrides(task)
                docs = {rel: pm.OVERRIDES / task / rel for rel in pm.EVAL_DOCUMENTS
                        if (pm.OVERRIDES / task / rel).is_file()}
                self.assertEqual(over, {client: pm.OVERRIDES / task / client, **docs,
                                        'manifest.json': d / 'manifest.json'})
                # the task documents: the same files as the development Pod's
                self.assertTrue({'TASK.md', 'INTERFACE.md'} <= set(docs))
                text = over['manifest.json'].read_text()
                obj = json.loads(text)
                self.assertEqual(json.dumps(obj, indent=2) + '\n', text)
                self.assertEqual(obj['files'][client], sha(over[client]))
                self.assertNotIn('manifest.json', obj['files'])
                # the development Pod's override set is overrides/<task>/ only: no .eval file in it
                dev = delivered(task)
                self.assertTrue(all(Path(v).resolve().is_relative_to(pm.OVERRIDES / task) for v in dev.values()))
                self.assertNotEqual(dev['manifest.json'], over['manifest.json'])
                # the two manifests agree on the client and document entries
                for rel in (client, *docs):
                    self.assertEqual(dev[rel], over[rel])
                    self.assertEqual(json.loads(dev['manifest.json'].read_text())['files'][rel], sha(over[rel]))
        for task in ('D10.1', 'D11.1'):
            with self.assertRaises(KeyError):
                pm.eval_override_dir(task)

    def test_program_overrides_refuse_a_missing_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client = d12.CLIENT_PATHS['D12.3']
            (root / 'D12.3' / client).parent.mkdir(parents=True)
            (root / 'D12.3' / client).write_text('x\n')
            with mock.patch.object(pm, 'OVERRIDES', root), mock.patch.object(d12, 'OVERRIDES', root):
                with self.assertRaisesRegex(FileNotFoundError, 'manifest.json missing'):
                    pm.program_overrides('D12.3')
                (root / 'D12.3.eval').mkdir()
                (root / 'D12.3.eval' / 'manifest.json').write_text('{}\n')
                self.assertEqual(set(pm.program_overrides('D12.3')), {client, 'manifest.json'})
                (root / 'D12.3.eval' / 'extra.txt').write_text('x')
                self.assertEqual(pm.eval_extra_files('D12.3'), ['extra.txt'])
                (root / 'D12.3' / client).unlink()
                with self.assertRaisesRegex(FileNotFoundError, 'file_client.py missing'):
                    pm.program_overrides('D12.3')

    def test_d10_refuses_a_missing_manifest_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'D10.2'
            root.mkdir()
            (root / 'TASK.md').write_text('x\n')
            with mock.patch.object(d10, 'OVERRIDES', Path(tmp)):
                with self.assertRaisesRegex(ValueError, 'package_manifest.json missing'):
                    d10.override_files('D10.2')
                (root / 'package_manifest.json').write_text('{}\n')
                self.assertEqual(set(d10.override_files('D10.2')), {'TASK.md', 'package_manifest.json'})


@unittest.skipUnless(HAVE_RELEASES, 'C4 releases not present')
class WithReleases(unittest.TestCase):
    def test_names_and_keys(self):
        for task in TASKS:
            with self.subTest(task):
                self.assertEqual(pm.manifest_name(task), name_of(task))
                _, obj = pm.frozen_manifest(task)
                self.assertIsInstance(obj[pm.hash_key(task)], dict)
                # the other candidate key does not hold a second map
                other = 'files' if pm.hash_key(task) == 'sha256' else 'sha256'
                self.assertNotIsInstance(obj.get(other), dict)

    def test_committed_equals_derived(self):
        for task in TASKS:
            with self.subTest(task):
                text, _, unlisted = pm.derive(task)
                self.assertEqual(pm.override_path(task).read_text(), text,
                                 'stale: run python3 -B -m caesrbench.agentpod.tasks.c4_public_manifest --write')
                self.assertEqual(unlisted, [])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pm.main(['--check']), 0)

    def test_differs_from_frozen_in_exactly_the_override_entries(self):
        counts = {}
        for task in TASKS:
            with self.subTest(task):
                key = pm.hash_key(task)
                frozen_text = (c4_release.release(task).public / name_of(task)).read_text()
                frozen = json.loads(frozen_text)
                self.assertEqual(json.dumps(frozen, indent=2) + '\n', frozen_text)
                new_text = pm.override_path(task).read_text()
                new = json.loads(new_text)
                self.assertEqual(json.dumps(new, indent=2) + '\n', new_text)
                self.assertEqual(list(new), list(frozen))
                self.assertEqual({k: v for k, v in new.items() if k != key},
                                 {k: v for k, v in frozen.items() if k != key})
                self.assertEqual(list(new[key]), list(frozen[key]))
                overrides = {rel: p for rel, p in delivered(task).items() if rel != name_of(task)}
                diff = {rel for rel in frozen[key] if new[key][rel] != frozen[key][rel]}
                self.assertEqual(diff, set(overrides))
                for rel in diff:
                    self.assertEqual(new[key][rel], sha(overrides[rel]))
                    self.assertEqual(frozen[key][rel], sha(c4_release.release(task).public / rel))
                counts[task] = len(diff)
        self.assertEqual(counts, EXPECTED_CHANGED)
        self.assertEqual(sum(counts.values()), 69)

    def test_eval_manifest_differs_from_frozen_in_the_delivered_entries_only(self):
        for task in pm.EVAL_TASKS:
            with self.subTest(task):
                client = d12.CLIENT_PATHS[task]
                delivered_eval = pm.eval_delivered_overrides(task)
                public = c4_release.release(task).public
                frozen_text = (public / 'manifest.json').read_text()
                frozen = json.loads(frozen_text)
                text = pm.eval_override_path(task).read_text()
                self.assertEqual(pm.derive_eval(task)[0], text,
                                 'stale: run python3 -B -m caesrbench.agentpod.tasks.c4_public_manifest --write')
                new = json.loads(text)
                self.assertEqual(list(new), list(frozen))
                self.assertEqual({k: v for k, v in new.items() if k != 'files'},
                                 {k: v for k, v in frozen.items() if k != 'files'})
                self.assertEqual(list(new['files']), list(frozen['files']))
                diff = {rel for rel in frozen['files'] if new['files'][rel] != frozen['files'][rel]}
                self.assertEqual(diff, set(delivered_eval))
                expected_text = frozen_text
                for rel, path in delivered_eval.items():
                    self.assertEqual(new['files'][rel], sha(path))
                    self.assertEqual(frozen['files'][rel], sha(public / rel))
                    expected_text = expected_text.replace(frozen['files'][rel], new['files'][rel])
                self.assertEqual(new['files'][client], sha(pm.OVERRIDES / task / client))
                # same bytes as the frozen file apart from those hashes
                self.assertEqual(text, expected_text)
                self.assertNotEqual(sha(pm.eval_override_path(task)), sha(public / 'manifest.json'))
                # the program Pod's /public: frozen base with exactly these overrides
                rel = c4_release.release(task)
                (pub,) = [m for m in d11.base_materials(rel, overrides=pm.program_overrides(task))
                          if m.target == '/public']
                self.assertEqual(set(pub.overrides), {*delivered_eval, 'manifest.json'})
                d11.check_material_sources(rel, [pub])

    def test_trusted_binding_is_the_frozen_manifest(self):
        """``public_sha256`` / ``public_manifest_sha256`` (computed by the release's controller from
        ``<release root>/<public path>/<manifest>`` and checked there against the pin) stays the
        frozen file's hash; the override manifest is outside the release and has another hash."""
        for task in TASKS:
            with self.subTest(task):
                rel = c4_release.release(task)
                c = rel.static_config['c4_publication']
                frozen = rel.root / c['public']['path'] / c['public']['manifest']
                self.assertEqual(frozen, rel.public / name_of(task))
                self.assertEqual(c['public']['manifest_sha256'], sha(frozen))
                self.assertEqual(c['expected']['public_manifest_sha256'], sha(frozen))
                self.assertEqual(rel.manifest(rel.rel(rel.public))[name_of(task)], sha(frozen))
                over = pm.override_path(task)
                self.assertFalse(over.resolve().is_relative_to(rel.root))
                self.assertNotEqual(sha(over), sha(frozen))

    def test_materials_keep_the_frozen_base_and_deliver_the_override(self):
        for task in TASKS:
            with self.subTest(task):
                rel = c4_release.release(task)
                spec = FAMILY[task.split('.')[0]].TASKS[task]()
                (public,) = [m for m in spec.materials if m.target == '/public']
                self.assertEqual([Path(s.path) for s in public.sources], [rel.public])
                self.assertEqual(public.overrides[name_of(task)], pm.override_path(task))
                record = public.override_record()[name_of(task)]
                self.assertEqual(record['base_sha256'], sha(rel.public / name_of(task)))
                self.assertEqual(record['override_sha256'], sha(pm.override_path(task)))
                # the base check of /public verifies the frozen tree against verified.json
                self.assertEqual(public.check(), [])
                # target Pods (D11 hidden target, D12 rehearsal target) get no override at all
                self.assertEqual(d11.base_materials(rel, overrides=None)[0].overrides, {})


# Unit tests never reach the cluster: while this module's tests run,
# the first kubectl on PATH is a script that only fails, for this process and every child.
_NO_CLUSTER = {}


def _no_cluster_on():
    import os as _os, tempfile as _tempfile
    from pathlib import Path as _Path
    d = _Path(_tempfile.mkdtemp(prefix='c4-no-cluster-'))
    (d / 'kubectl').write_text('#!/bin/sh\necho "unit tests never reach the cluster" >&2\nexit 97\n')
    (d / 'kubectl').chmod(0o755)
    _NO_CLUSTER.update(dir=d, path=_os.environ.get('PATH', ''))
    _os.environ['PATH'] = f'{d}{_os.pathsep}{_NO_CLUSTER["path"]}'


def _no_cluster_off():
    import os as _os, shutil as _shutil
    if _NO_CLUSTER:
        _os.environ['PATH'] = _NO_CLUSTER['path']
        _shutil.rmtree(_NO_CLUSTER['dir'], ignore_errors=True)
        _NO_CLUSTER.clear()


# The tests of this module use the frozen release form of D10 (D10 v2 has its own module,
# test_agentpod_tasks_d10_v2): selected through the source variable while the module runs.
_D10_SOURCE = {}


def setUpModule():
    _no_cluster_on()
    from caesrbench.agentpod.tasks import c4_d10_cases
    _D10_SOURCE['saved'] = os.environ.get(c4_d10_cases.SOURCE_ENV)
    os.environ[c4_d10_cases.SOURCE_ENV] = 'release'


def tearDownModule():
    _no_cluster_off()
    from caesrbench.agentpod.tasks import c4_d10_cases
    os.environ.pop(c4_d10_cases.SOURCE_ENV, None)
    if _D10_SOURCE.get('saved') is not None:
        os.environ[c4_d10_cases.SOURCE_ENV] = _D10_SOURCE['saved']


if __name__ == '__main__':
    unittest.main()
