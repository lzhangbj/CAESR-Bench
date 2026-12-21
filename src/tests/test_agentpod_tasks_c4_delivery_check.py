"""The hard check of what a C4 Pod's /public contains (c4_delivery_check):
D10 count-hidden and D12 efficiency forms. No Pods, no release interpreters."""
import tempfile
import unittest
from pathlib import Path

from caesrbench.agentpod.tasks import c4_delivery_check as dc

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


def setUpModule():
    _no_cluster_on()


def tearDownModule():
    _no_cluster_off()


OLD_D10 = 'Infer exactly three changed scalar physical field identities.\n'
NEW_D10 = 'Infer the changed scalar physical field identities (one or more; the number is not given).\n'
OLD_D12 = 'Only parameter-estimation accuracy affects the score; there are no efficiency points.\n'
NEW_D12 = 'Besides accuracy, fewer actions score higher.\n'


class Synthetic(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='c4-delivery-'))
        self.addCleanup(lambda: __import__('shutil').rmtree(self.tmp, ignore_errors=True))
        self.public = self.tmp / 'public'
        self.public.mkdir()
        self.ov = self.tmp / 'overrides'
        self.ov.mkdir()

    def write(self, root, name, text):
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def d10_tree(self):
        self.write(self.public, 'TASK.md', OLD_D10)
        self.write(self.public, 'INTERFACE.md', "print(contract['record_count'])\n")
        self.write(self.public, 'instruction_config.json', '{"supplied": "The same three unknown field identities"}\n')
        self.write(self.public, 'field_contract.json', '{"record_count": null}\n')
        self.write(self.public, 'README.md', 'Three recorded control sequences; all three changed-world recordings.\n')
        self.write(self.public, 'src/contract.py',
                   "if len(self.ticket)!=3: raise ValueError\nn=contract.data['record_count']\nfor i in range(3): pass\n")
        return {n: self.write(self.ov, n, t) for n, t in
                (('TASK.md', NEW_D10), ('INTERFACE.md', 'print(len(contract["fields"]))\n'),
                 ('instruction_config.json', '{"supplied": "The same unknown field identities"}\n'))}

    def test_d10_as_delivered_passes_and_tree_alone_is_refused(self):
        overrides = self.d10_tree()
        self.assertEqual(dc.require_d10_count_hidden('D10.9', self.public, overrides), 6)
        with self.assertRaises(dc.DeliveryError) as cm:
            dc.require_d10_count_hidden('D10.9', self.public, {})
        self.assertIn('must come from the override directory', str(cm.exception))

    def test_d10_each_required_document_must_be_overridden(self):
        overrides = self.d10_tree()
        for name in dc.D10_REQUIRED:
            with self.subTest(name=name), self.assertRaises(dc.DeliveryError):
                dc.require_d10_count_hidden('D10.9', self.public, {k: v for k, v in overrides.items() if k != name})

    def test_d10_a_count_statement_anywhere_in_the_delivered_text_is_refused(self):
        overrides = self.d10_tree()
        cases = (('schema.json', '{"changed_field_count": 3}\n'), ('fields.json', '{"record_count": 3}\n'),
                 ('sdk/contract.py', 'spec = dict(count=3, fields=FIELDS)\n'),
                 ('notes.txt', 'The three changed fields are shared.\n'),
                 ('data.yaml', 'note: exactly three\n'))
        for name, text in cases:
            with self.subTest(name=name):
                p = self.write(self.public, name, text)
                with self.assertRaises(dc.DeliveryError) as cm:
                    dc.require_d10_count_hidden('D10.9', self.public, overrides)
                self.assertIn(name, str(cm.exception))
                p.unlink()
        self.assertEqual(dc.require_d10_count_hidden('D10.9', self.public, overrides), 6)

    def test_d10_an_override_that_states_the_count_is_refused(self):
        overrides = self.d10_tree()
        overrides['TASK.md'].write_text(OLD_D10)
        with self.assertRaises(dc.DeliveryError):
            dc.require_d10_count_hidden('D10.9', self.public, overrides)

    def test_d10_legitimate_three_and_binary_files_are_not_hits(self):
        overrides = self.d10_tree()
        (self.public / 'video.mp4').write_bytes(b'exactly three changed fields')    # not a text suffix
        self.assertEqual(dc.scan(self.public, overrides, dc.D10_COUNT), [])

    def test_d12_old_rule(self):
        self.write(self.public, 'TASK.md', OLD_D12)
        self.write(self.public, 'INTERFACE.md',
                   'Accuracy-only metric: action/reset counts are diagnostic records and do not affect the score.\n')
        self.write(self.public, 'README.md', 'Development time is not scored.\n')
        overrides = {n: self.write(self.ov, n, NEW_D12) for n in ('TASK.md', 'INTERFACE.md')}
        self.assertEqual(dc.require_d12_efficiency_rule('D12.9', self.public, overrides), 3)
        with self.assertRaises(dc.DeliveryError):
            dc.require_d12_efficiency_rule('D12.9', self.public, {'TASK.md': overrides['TASK.md']})
        self.write(self.public, 'instruction_config.json',
                   '{"text": "Only accuracy counts; action/reset counts are diagnostic."}\n')
        with self.assertRaises(dc.DeliveryError) as cm:
            dc.require_d12_efficiency_rule('D12.9', self.public, overrides)
        self.assertIn('instruction_config.json', str(cm.exception))


def _real():
    try:
        from caesrbench.agentpod.tasks import c4_d10_cases, c4_release
        for n in range(1, 6):
            c4_d10_cases.selection(f'D10.{n}', None)
            c4_release.release(f'D12.{n}')
        return True
    except Exception:
        return False


@unittest.skipUnless(_real(), 'the C4 release trees are not on this machine')
class RealTrees(unittest.TestCase):
    """As delivered, nothing states the count (D10) or the accuracy-only rule (D12); the trees' own
    public directories would be refused, which is why the overrides are mandatory."""

    def test_d10_five_tasks(self):
        from caesrbench.agentpod.tasks import c4_d10_cases, d10
        for n in range(1, 6):
            task = f'D10.{n}'
            with self.subTest(task=task):
                sel = c4_d10_cases.selection(task, None)
                overrides = d10.override_files(task, v2=sel.v2)
                self.assertGreater(dc.require_d10_count_hidden(task, sel.release.public, overrides), 10)
                self.assertTrue(dc.scan(sel.release.public, {}, dc.D10_COUNT))
                d10.d10_task(task)          # the assembly path itself runs the check

    def test_d12_development_and_program_pods(self):
        from caesrbench.agentpod.tasks import c4_public_manifest, c4_release, d11
        for n in range(1, 6):
            task = f'D12.{n}'
            with self.subTest(task=task):
                rel = c4_release.release(task)
                self.assertGreater(dc.require_d12_efficiency_rule(task, rel.public, d11.override_files(task)), 10)
                self.assertGreater(dc.require_d12_efficiency_rule(
                    task, rel.public, c4_public_manifest.program_overrides(task)), 10)
                self.assertTrue(dc.scan(rel.public, {}, dc.D12_OLD_RULE))


if __name__ == '__main__':
    unittest.main()
