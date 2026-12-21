"""D10 v2 release builder (:mod:`c4_d10_v2_build`, D10 v2 design part A). Model-free, no cluster.

Needs the frozen C4 releases (``CAESRBENCH_C4_RELEASES`` or the default path); skipped without them.
Builds one probe tree per task (D10.5, D10.3; about 0.7 and 2.4 GB) into a temporary directory under
TMPDIR once per module and deletes it in ``tearDownModule``. The probe overlay is written here: a
synthetic private case (three fields and values drawn in the test, never a hidden value), a public
text file changed by one character, one public file added, one changed-world recording removed, and
for D10.3 the ``precision_scale`` of one rotor-thrust field changed in every copy of the contract.
Release code runs only through ``c4_host.run_entry`` (``-I -B``).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import shutil
import stat
import tempfile
import unittest
from pathlib import Path

# Host rule: temporary files never go to the system temporary directory.
if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

from caesrbench.agentpod.tasks import c4_d10_v2_build as vb  # noqa: E402
from caesrbench.agentpod.tasks import c4_host, c4_release, d10  # noqa: E402

FROZEN = c4_release.releases_root()
PROBE_TASKS = ('D10.5', 'D10.3')
HAVE_RELEASES = all((FROZEN / f'{t}.descriptor.json').is_file() for t in PROBE_TASKS)
REMOVED_RECORDING = {'D10.5': 'evidence/s01_changed_wrist.mp4', 'D10.3': 'evidence/seq_01/changed/onboard.mp4'}
D103_PRECISION = 0.001
STATE: dict = {}


def sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(1 << 22):
            h.update(block)
    return h.hexdigest()


def walk_files(root: Path) -> dict:
    """``{relative path: (sha256, mode, nlink)}`` of every file; a link or special file fails."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            info = p.lstat()
            if stat.S_ISDIR(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode):
                raise AssertionError(f'link or special file {p}')
            out[p.relative_to(root).as_posix()] = (sha_file(p), stat.S_IMODE(info.st_mode), info.st_nlink)
    return out


def rewrite_json(path: Path, fn) -> bytes:
    """``fn(data)`` applied to the JSON at ``path``, written back in its own format (returns bytes)."""
    raw = path.read_bytes()
    fmt = vb.json_format(raw)
    data = json.loads(raw)
    fn(data)
    return vb.dump_like(data, fmt)


def make_overlay(task: str, base: Path, rng: random.Random) -> dict:
    rel = c4_release.release(task, FROZEN)
    c = rel.static_config['c4_publication']
    public = c['public']['path']
    ov = base / 'overlay'
    files = ov / 'files'
    files.mkdir(parents=True)
    contract = json.loads((rel.public / 'field_contract.json').read_bytes())
    scalar = [f for f in contract['fields'] if f['shape'] == [] and f['precision_units'] == 'log-ratio'
              and f['submission_domain']['kind'] == 'positive']
    changed_precision = None
    if task == 'D10.3':
        # (iv) precision floor of one rotor-thrust field, in every copy the release keeps
        rotor = rng.choice([f for f in scalar if f['field'] == 'thrust_coefficient'])
        changed_precision = (rotor['element'], rotor['change_type'], rotor['field'])
        copies = [k for k in rel.verified()['files']
                  if k.endswith('/field_contract.json')
                  and (k.startswith(public + '/') or k.endswith(f'/{vb.MODULES[task]}/field_contract.json'))]

        def set_precision(data):
            hits = [f for f in data['fields'] if (f['element'], f['change_type'], f['field']) == changed_precision]
            assert len(hits) == 1
            hits[0]['precision_scale'] = D103_PRECISION
        for k in copies:
            (files / k).parent.mkdir(parents=True, exist_ok=True)
            (files / k).write_bytes(rewrite_json(rel.root / k, set_precision))

        def set_public_scale(data):           # the public precision table (not a contract copy)
            hits = [f for f in data['fields'] if (f['element'], f['field']) == changed_precision[::2]]
            assert len(hits) == 1
            hits[0]['scale'] = D103_PRECISION
        k = f'{public}/precision_scales.json'
        (files / k).write_bytes(rewrite_json(rel.root / k, set_public_scale))
        picked = [rotor] + rng.sample([f for f in scalar if f is not rotor], 2)
        for f in contract['fields']:
            if (f['element'], f['change_type'], f['field']) == changed_precision:
                f['precision_scale'] = D103_PRECISION
        STATE.setdefault(task, {})['contract_copies'] = sorted(copies)
    else:
        picked = rng.sample(scalar, 3)
    # (i) synthetic private case: three fields, values drawn here, |log ratio| well above the precision
    truth_records, original_records = [], []
    for f in picked:
        step = rng.uniform(0.15, 0.6) * rng.choice((-1, 1))
        if task == 'D10.3' and (f['element'], f['change_type'], f['field']) == changed_precision:
            # between the new floor (0.001) and the frozen one (0.02): submitting the original value
            # earns 1/21 of the field only if the judge uses the new floor (1/6 under 0.02 for 0.005)
            step = rng.uniform(0.004, 0.012) * rng.choice((-1, 1))
        value = float(f['original']) * math.exp(step)
        ident = dict(element=f['element'], change_type=f['change_type'], field=f['field'])
        truth_records.append(dict(ident, estimate=value))
        original_records.append(dict(ident, estimate=f['original']))
    binding = vb.case_binding(rel.root)          # frozen bindings; the builder re-pins them
    body = dict(task_id=task, task_version=binding['task_version'], contract_sha256=binding['contract_sha256'],
                model_sha256=binding['model_sha256'], case_id=f'{task}-probe-1', records=truth_records)
    truth = dict(body, snapshot_sha256='0' * 64)   # sealed by the builder (private-snapshot pin)
    case = dict(version='c4-agent-cases-v1', task_id=task, public_manifest_sha256=binding['public_manifest_sha256'],
                cases=[dict(id=f'{task}-probe-1', truth=truth)])
    private_rel = Path(c['private_cases']['root']).relative_to(rel.root).as_posix() + '/' + c['private_cases']['file']
    (files / private_rel).parent.mkdir(parents=True)
    (files / private_rel).write_text(json.dumps(case, indent=2) + '\n')
    # (ii) one public text file changed by one character (the last digit of requirements.txt)
    req = f'{public}/requirements.txt'
    text = (rel.root / req).read_text()
    i = max(j for j, ch in enumerate(text) if ch.isdigit())
    text = text[:i] + str((int(text[i]) + 1) % 10) + text[i + 1:]
    (files / req).parent.mkdir(parents=True, exist_ok=True)
    (files / req).write_text(text)
    # (iii) one added public file, one removed changed-world recording
    added = f'{public}/probe_added.txt'
    (files / added).write_text('probe file added by the v2 builder test\n')
    removed = f'{public}/{REMOVED_RECORDING[task]}'
    (ov / 'remove.txt').write_text(removed + '\n')
    named = {private_rel, req, added, removed} | {str(p.relative_to(files)) for p in files.rglob('*') if p.is_file()}
    if task == 'D10.5':        # the evidence manifest no longer lists the removed recording
        k = f'{public}/evidence_manifest.json'
        (files / k).write_bytes(rewrite_json(rel.root / k, lambda d: d.__setitem__(
            'videos', [v for v in d['videos'] if v['path'] != REMOVED_RECORDING[task]])))
        named.add(k)
    (ov / 'overlay.json').write_text(json.dumps({'task': task, 'note': 'unit-test probe overlay'}) + '\n')
    return dict(overlay=ov, named=named, truth=truth_records, original=original_records,
                private_rel=private_rel, changed_precision=changed_precision, removed=removed, added=added,
                req=req)


def _chmod_writable(root: Path):
    for dirpath, dirnames, _ in os.walk(root):
        for d in dirnames:
            p = Path(dirpath) / d
            if not p.is_symlink():
                p.chmod(0o700)
    root.chmod(0o700)


def submit(base: Path, name: str, task: str, records) -> Path:
    d = base / name
    d.mkdir(parents=True)
    path = d / d10.SUBMISSION_FILES[task]
    path.write_text(json.dumps(records))
    return path


def judge(rel, path: Path, work: Path) -> dict:
    return c4_host.run_entry(rel, 'judge', {'release': str(rel.root), 'task_id': rel.task_id, 'file': str(path),
                                            'work_dir': str(work / 'judge')}, work / 'call')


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
    if not HAVE_RELEASES:
        return
    base = Path(tempfile.mkdtemp(prefix='c4-d10-v2-build-test-'))
    STATE['base'] = base
    rng = random.Random(int.from_bytes(os.urandom(8), 'big'))
    # the frozen tree judges a fixed submission before any build (compared again after the builds)
    frozen_judged = {}
    for task in PROBE_TASKS:
        STATE.setdefault(task, {})
        work = base / task
        info = make_overlay(task, work, rng)
        STATE[task].update(info)
        rel = c4_release.release(task, FROZEN)
        sub = submit(work, 'frozen-before', task, info['original'])
        frozen_judged[task] = judge(rel, sub, work / 'frozen-before-judge')
        out = work / 'releases'
        out.mkdir()
        STATE[task]['out'] = out
        STATE[task]['record'] = vb.build(task, info['overlay'], out, FROZEN)
    STATE['frozen_before'] = frozen_judged


def tearDownModule():
    try:
        base = STATE.get('base')
        if base is not None and base.exists():
            _chmod_writable(base)
            shutil.rmtree(base)
    finally:
        _no_cluster_off()


@unittest.skipUnless(HAVE_RELEASES, 'C4 D10 releases not present')
class ProbeTreeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d10-v2-')
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_release_checks_and_spec_manifests_match(self):
        for task in PROBE_TASKS:
            with self.subTest(task=task):
                out, record = STATE[task]['out'], STATE[task]['record']
                rel = c4_release.release(task, releases=out)
                self.assertEqual(rel.root, out / task)
                self.assertEqual(rel.release_sha256, record['release_sha256'])
                self.assertEqual(json.loads((out / f'{task}.descriptor.json').read_text()),
                                 {'path': str(out / task / 'release.json'), 'sha256': record['release_sha256']})
                old = os.environ.get('CAESRBENCH_C4_RELEASES')
                os.environ['CAESRBENCH_C4_RELEASES'] = str(out)
                try:        # the probe tree in place of the frozen release (case source "release")
                    spec = d10.d10_task(task, source='release')
                finally:
                    if old is None:
                        os.environ.pop('CAESRBENCH_C4_RELEASES')
                    else:
                        os.environ['CAESRBENCH_C4_RELEASES'] = old
                checked = 0
                for m in spec.materials:
                    if not isinstance(m.manifest, dict):
                        continue
                    source = Path(m.sources[0].path)
                    self.assertTrue(source.is_relative_to(out / task), m.target)
                    actual = {k: v[0] for k, v in walk_files(source).items()}
                    self.assertEqual(actual, m.manifest, m.target)
                    checked += 1
                self.assertEqual(checked, 3)       # /public, /opt/python, /opt/caesrbench/cuda-seed
                public = rel.manifest(rel.rel(rel.public))
                self.assertIn('probe_added.txt', public)
                self.assertNotIn(REMOVED_RECORDING[task], public)

    def test_validate_and_judge_on_probe(self):
        for task in PROBE_TASKS:
            with self.subTest(task=task):
                st = STATE[task]
                rel = c4_release.release(task, releases=st['out'])
                work = self.tmp / task
                good = submit(work, 'synthetic', task, st['truth'])
                v = c4_host.run_entry(rel, 'validate', {'release': str(rel.root), 'task_id': task,
                                                        'file': str(good)}, work / 'validate')
                self.assertTrue(v['ok'], v)
                bad = submit(work, 'bad', task, st['truth'][:2])
                v = c4_host.run_entry(rel, 'validate', {'release': str(rel.root), 'task_id': task,
                                                        'file': str(bad)}, work / 'validate-bad')
                self.assertFalse(v['ok'])
                res = judge(rel, good, work / 'judge-synthetic')
                self.assertTrue(res['ok'], res.get('error'))
                self.assertAlmostEqual(res['score'], 100.0, places=9)
                self.assertEqual(res['inputs']['public_manifest_sha256'],
                                 rel.static_config['c4_publication']['expected']['public_manifest_sha256'])
                orig = submit(work, 'original', task, st['original'])
                res = judge(rel, orig, work / 'judge-original')
                self.assertTrue(res['ok'], res.get('error'))
                self.assertAlmostEqual(res['score'], 100 / 21, places=6)
                self.assertAlmostEqual(res['score'], 4.7619, places=4)
                # D10.3: one field changed by less than the frozen floor 0.02 (log ratio 0.004-0.012), so
                # 100/21 also shows that the judge uses the new floor 0.001 (under 0.02 it would score more)
                self.assertEqual(res['inputs']['contract_sha256'],
                                 rel.static_config['c4_publication']['expected']['contract_sha256'])

    def test_frozen_tree_untouched_and_judges_as_before(self):
        for task in PROBE_TASKS:
            with self.subTest(task=task):
                rel = c4_release.release(task, FROZEN)
                record = STATE[task]['record']
                self.assertEqual(rel.release_sha256, record['frozen']['release_sha256'])
                self.assertEqual(hashlib.sha256((FROZEN / f'{task}.descriptor.json').read_bytes()).hexdigest(),
                                 record['frozen']['descriptor_sha256'])
                listed = set(rel.verified()['files']) | {'release.json', 'verified.json'}
                present = {(Path(d) / n).relative_to(rel.root).as_posix()
                           for d, _, fs in os.walk(rel.root) for n in fs}
                self.assertEqual(present, listed)
                sub = submit(self.tmp / task, 'frozen-after', task, STATE[task]['original'])
                after = judge(rel, sub, self.tmp / task / 'frozen-after-judge')
                before = STATE['frozen_before'][task]
                self.assertTrue(after['ok'] and before['ok'])
                self.assertEqual((after['score'], after['judgment_sha256'], after['inputs']),
                                 (before['score'], before['judgment_sha256'], before['inputs']))
                # judged against its own old case, not the probe's
                probe_spec = c4_release.release(task, STATE[task]['out']).static_config['c4_publication']
                self.assertNotEqual(after['inputs']['public_manifest_sha256'],
                                    probe_spec['expected']['public_manifest_sha256'])

    def test_probe_differs_only_where_named_or_repinned(self):
        """The probe differs from the frozen tree only in the files the overlay
        names plus the hash/metadata files the builder re-pinned (each in the build record), and every
        controller file that is not a re-pinned data file is byte-identical (all .py files identical)."""
        for task in PROBE_TASKS:
            with self.subTest(task=task):
                st, record = STATE[task], STATE[task]['record']
                frozen_rel = c4_release.release(task, FROZEN)
                frozen = frozen_rel.verified()['files']
                probe = walk_files(st['out'] / task)
                self.assertTrue(all(nlink == 1 for _, _, nlink in probe.values()))
                generated = {'release.json', 'verified.json'}
                differ = {k for k in (set(frozen) | set(probe)) - generated
                          if frozen.get(k) != (probe.get(k) or (None,))[0]}
                repinned = {r['path'] for r in record['repinned']}
                self.assertEqual(differ, st['named'] | repinned)
                self.assertEqual({a['path'] for a in record['added']}, {k for k in differ if k not in frozen})
                self.assertEqual({r['path'] for r in record['removed']}, {k for k in differ if k not in probe})
                self.assertEqual({r['path'] for r in record['replaced']} | repinned,
                                 {k for k in differ if k in frozen and k in probe})
                for r in record['replaced'] + record['added']:
                    self.assertEqual(probe[r['path']][0], r['final_sha256'])
                    self.assertEqual(r['new_sha256'] == r['final_sha256'], r['path'] not in repinned, r['path'])
                for r in record['repinned']:
                    self.assertEqual(probe[r['path']][0], r['sha256'])
                    self.assertEqual(frozen.get(r['path']), r['frozen_sha256'])
                    self.assertFalse(r['path'].endswith('.py'))
                # unchanged files keep their bytes and permission bits
                for k, (digest, mode, _) in probe.items():
                    if k in frozen and k not in differ and k not in generated:
                        self.assertEqual(mode, stat.S_IMODE((frozen_rel.root / k).lstat().st_mode), k)
                controller = [k for k in probe if k.startswith('controller/')]
                self.assertEqual(set(controller), {k for k in frozen if k.startswith('controller/')})
                for k in controller:
                    if k.endswith('.py'):
                        self.assertEqual(probe[k][0], frozen[k], k)
                    elif probe[k][0] != frozen[k]:
                        # a re-pinned data file, or (D10.3 only) the controller's copy of the contract
                        self.assertTrue(k in repinned or (task == 'D10.3' and k in st['contract_copies']), k)
                # the chain of pins that every probe change sets off
                public = frozen_rel.static_config['c4_publication']['public']
                self.assertTrue({f"{public['path']}/{public['manifest']}", 'doc/release/task_spec/C4_CURRENT_INTERFACES.json',
                                 'controller/caesrbench/harbor/data/task_profiles_c4.json', st['private_rel']} <= repinned)
                kinds = {k for r in record['repinned'] for k in r['kinds']}
                self.assertTrue({'public-manifest', 'file-sha256', 'private-snapshot'} <= kinds)
                self.assertEqual(record['metadata']['release_json']['new_sha256'], record['release_sha256'])

    def test_d103_precision_change_everywhere(self):
        st, record = STATE['D10.3'], STATE['D10.3']['record']
        root = st['out'] / 'D10.3'
        copies = st['contract_copies']
        self.assertEqual(len(copies), 4)
        shas = set()
        for k in copies:
            data = json.loads((root / k).read_bytes())
            hit = [f for f in data['fields'] if (f['element'], f['change_type'], f['field']) == st['changed_precision']]
            self.assertEqual(hit[0]['precision_scale'], D103_PRECISION)
            shas.add(vb.contract_sha((root / k).read_bytes()))
        self.assertEqual(len(shas), 1)
        rel = c4_release.release('D10.3', st['out'])
        c = rel.static_config['c4_publication']
        self.assertEqual(shas, {c['expected']['contract_sha256']})
        frozen_c = c4_release.release('D10.3', FROZEN).static_config['c4_publication']
        self.assertNotEqual(c['expected']['contract_sha256'], frozen_c['expected']['contract_sha256'])
        self.assertIn('contract-sha256', {d['kind'] for d in record['digest_map']})
        public = c['public']['path']
        repinned = {r['path']: r['kinds'] for r in record['repinned']}
        for k in (f'{public}/instruction_config.json', f'{public}/manifest.json', st['private_rel']):
            self.assertIn('contract-sha256', repinned[k], k)

    def test_build_refuses(self):
        task = 'D10.5'
        st = STATE[task]
        with self.assertRaisesRegex(vb.BuildError, 'exists'):
            vb.build(task, st['overlay'], st['out'], FROZEN)
        out = self.tmp / 'out'
        out.mkdir()
        bad = self.tmp / 'bad'
        (bad / 'files/controller/caesrbench').mkdir(parents=True)
        (bad / 'files/controller/caesrbench/__init__.py').write_text('')
        (bad / 'overlay.json').write_text(json.dumps({'task': task, 'note': 'x'}))
        with self.assertRaisesRegex(vb.BuildError, 'controller code'):
            vb.build(task, bad, out, FROZEN)
        (bad / 'files/controller/caesrbench/__init__.py').unlink()
        (bad / 'remove.txt').write_text('runtime/receipt.json\n')
        with self.assertRaisesRegex(vb.BuildError, 'runtime/'):
            vb.build(task, bad, out, FROZEN)
        with self.assertRaisesRegex(vb.BuildError, 'must not contain'):
            vb.build(task, bad, FROZEN / 'D10.5', FROZEN)
        self.assertEqual(list(out.iterdir()), [])


PATCH = Path(vb.__file__).with_name('c4_d10_count_patch.json')


@unittest.skipUnless((FROZEN / 'D10.5.descriptor.json').is_file(), 'C4 D10 releases not present')
class CodePatchAllowanceTests(unittest.TestCase):
    """``--code-patch``: an overlay may replace exactly the listed copies, each only from the frozen
    hash to the patched hash; every other controller ``.py`` stays refused; without it nothing changes."""
    task = 'D10.5'

    def setUp(self):
        from caesrbench.agentpod.tasks import c4_d10_v2_overlay as ov
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d10-codepatch-')
        self.tmp = Path(self._tmp.name)
        rel = c4_release.release(self.task, FROZEN)
        self.verified = rel.verified()['files']
        self.public = rel.static_config['c4_publication']['public']['path']
        self.patch = vb.load_code_patch(PATCH, self.task, self.verified, self.public)
        self.patched = ov.code_patch_files(ov.Frozen(FROZEN, self.task), PATCH)['files']
        self.ov = self.tmp / 'overlay'
        for k, data in self.patched.items():
            (self.ov / 'files' / k).parent.mkdir(parents=True, exist_ok=True)
            (self.ov / 'files' / k).write_bytes(data)
        (self.ov / 'overlay.json').write_text(json.dumps({'task': self.task, 'note': 'code patch test'}))

    def tearDown(self):
        self._tmp.cleanup()

    def test_copies_resolved(self):
        copies = self.patch['copies']
        self.assertEqual(len(copies), 5)
        self.assertEqual(sum(k.startswith('controller/') for k in copies), 2)
        self.assertEqual(sum(k.startswith(self.public + '/') for k in copies), 1)
        self.assertEqual(set(copies), set(self.patched))
        for k, (frozen_sha, patched_sha) in copies.items():
            self.assertEqual(self.verified[k], frozen_sha)
            self.assertEqual(hashlib.sha256(self.patched[k]).hexdigest(), patched_sha)
        self.assertEqual(self.patch['sha256'], sha_file(PATCH))

    def test_accepted_only_with_the_patch_and_matching_hashes(self):
        got = vb.read_overlay(self.ov, self.task, self.patch)
        self.assertEqual(set(got['files']), set(self.patch['copies']))
        with self.assertRaisesRegex(vb.BuildError, 'controller code'):
            vb.read_overlay(self.ov, self.task)                       # without --code-patch: as before
        victim = next(k for k in self.patched if k.startswith('controller/'))
        (self.ov / 'files' / victim).write_bytes(self.patched[victim] + b'\n')
        with self.assertRaisesRegex(vb.BuildError, 'patched_sha256'):
            vb.read_overlay(self.ov, self.task, self.patch)
        (self.ov / 'files' / victim).unlink()
        with self.assertRaisesRegex(vb.BuildError, 'lacks'):
            vb.read_overlay(self.ov, self.task, self.patch)
        (self.ov / 'files' / victim).write_bytes(self.patched[victim])
        other = self.ov / 'files/controller/caesrbench/__init__.py'
        other.write_text('')
        with self.assertRaisesRegex(vb.BuildError, 'controller code'):
            vb.read_overlay(self.ov, self.task, self.patch)
        other.unlink()
        (self.ov / 'remove.txt').write_text(victim + '\n')
        with self.assertRaisesRegex(vb.BuildError, 'may not remove'):
            vb.read_overlay(self.ov, self.task, self.patch)

    def test_patch_with_another_frozen_hash_refused(self):
        data = json.loads(PATCH.read_text())
        data['files'][0]['frozen_sha256'] = '0' * 64
        bad = self.tmp / 'bad_patch.json'
        bad.write_text(json.dumps(data))
        with self.assertRaisesRegex(vb.BuildError, 'frozen_sha256'):
            vb.load_code_patch(bad, self.task, self.verified, self.public)


if __name__ == '__main__':
    unittest.main()
