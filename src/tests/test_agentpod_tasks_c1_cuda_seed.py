"""Model-free tests of the C1 Cycles CUDA kernel seed: the material, the
in-Pod snippet (run locally with a stub nvidia-smi) and the wiring into all 15 C1 tasks."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from caesrbench.agentpod.tasks import c1_cuda_seed as cs

GPU, DRIVER = 'NVIDIA H100 80GB HBM3', '570.123.45'
C1 = [f'D{d}.{i}' for d in (1, 2, 3) for i in range(1, 6)]


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def make_seed(root: Path, *, driver: str = DRIVER, files=None) -> Path:
    files = files or {'index': b'0123', '4/2/c53e9d468f3a0a': os.urandom(4096)}
    d = root / 'seed'
    for rel, data in files.items():
        (d / 'cache' / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / 'cache' / rel).write_bytes(data)
    rows = {rel: {'sha256': _sha(data), 'bytes': len(data)} for rel, data in files.items()}
    inv = ''.join(f'{r} {rows[r]["sha256"]}\n' for r in sorted(rows))
    (d / 'receipt.json').write_text(json.dumps({
        'kind': cs.KIND, 'blender': '4.5.3', 'gpu_product': GPU, 'driver': driver, 'files': rows,
        'inventory_sha256': _sha(inv.encode()), 'made_utc': 'x', 'made_by': 'test', 'node': 'n'}))
    return d


class Snippet:
    """Runs ``with_seed(cmd)`` in ``sh -c`` with a stub nvidia-smi and a temporary cache."""

    def __init__(self, root: Path, gpus=((GPU, DRIVER),)):
        self.root = root
        self.bin = root / 'bin'
        self.bin.mkdir()
        lines = ''.join(f'{n}, {d}\\n' for n, d in gpus)
        (self.bin / 'nvidia-smi').write_text(f'#!/bin/sh\nprintf "{lines}"\n')
        (self.bin / 'nvidia-smi').chmod(0o755)
        self.cache = root / 'cuda-cache'

    def run(self, seed: Path, cmd: str = 'echo ORIGINAL; exit 7'):
        env = {'PATH': f'{self.bin}:/usr/bin:/bin', 'CUDA_CACHE_PATH': str(self.cache),
               'WB_CUDA_SEED_DIR': str(seed)}
        p = subprocess.run(['sh', '-c', cs.with_seed(cmd)], env=env, capture_output=True, text=True, timeout=60)
        lines = [l for l in p.stdout.splitlines() if l.startswith('WB_CUDA_SEED=')]
        return p, lines, json.loads(lines[0].split('=', 1)[1]) if lines else None


class SeedMaterialTests(unittest.TestCase):
    def test_material_from_fake_seed(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as t:
            d = make_seed(Path(t))
            with mock.patch.dict(os.environ, {cs.ENV_SEED: str(d)}):
                self.assertEqual(cs.seed_dir(), d)
                mats = cs.seed_materials()
            self.assertEqual(len(mats), 1)
            m = mats[0]
            self.assertEqual(m.target, '/opt/caesrbench/cuda-seed')
            self.assertEqual(sorted(m.manifest), ['cache/4/2/c53e9d468f3a0a', 'cache/index'])
            self.assertEqual(m.check(), [])

    def test_no_seed(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as t:
            with mock.patch.dict(os.environ, {cs.ENV_SEED: str(Path(t) / 'missing')}):
                self.assertIsNone(cs.seed_dir())
                self.assertEqual(cs.seed_materials(), [])
            bad = Path(t) / 'bad'
            bad.mkdir()
            (bad / 'receipt.json').write_text(json.dumps({'kind': 'other'}))
            with mock.patch.dict(os.environ, {cs.ENV_SEED: str(bad)}):
                self.assertIsNone(cs.seed_dir())
            s = Snippet(Path(t))
            p, lines, out = s.run(Path(t) / 'missing')
            self.assertEqual(p.returncode, 7)
            self.assertIn('ORIGINAL', p.stdout)
            self.assertEqual(len(lines), 1)
            self.assertFalse(out['seeded'])
            self.assertIn('no seed receipt', out['why'])


class SnippetTests(unittest.TestCase):
    def test_matching_receipt_seeds(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as t:
            d = make_seed(Path(t))
            s = Snippet(Path(t), gpus=((GPU, DRIVER), (GPU, DRIVER)))
            p, lines, out = s.run(d, 'ls "$CUDA_CACHE_PATH" >/dev/null && exit 0')
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(len(lines), 1)
            self.assertTrue(out['seeded'], out)
            self.assertEqual((out['files'], out['why'], out['gpu_product'], out['driver']), (2, None, GPU, DRIVER))
            for rel in ('index', '4/2/c53e9d468f3a0a'):
                self.assertEqual((s.cache / rel).read_bytes(), (d / 'cache' / rel).read_bytes())
            self.assertFalse(list(s.cache.rglob('*.wb-seed-tmp')))

    def test_driver_mismatch_not_seeded(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as t:
            d = make_seed(Path(t), driver='999.0')
            s = Snippet(Path(t))
            p, lines, out = s.run(d)
            self.assertEqual(p.returncode, 7)
            self.assertFalse(out['seeded'])
            self.assertIn('differ from the receipt', out['why'])
            self.assertFalse(s.cache.exists() and any(s.cache.rglob('*')))

    def test_one_of_two_gpus_differs(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as t:
            d = make_seed(Path(t))
            s = Snippet(Path(t), gpus=((GPU, DRIVER), ('NVIDIA A100-SXM4-80GB', DRIVER)))
            _, _, out = s.run(d)
            self.assertFalse(out['seeded'])

    def test_corrupted_seed_file(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as t:
            d = make_seed(Path(t))
            (d / 'cache/4/2/c53e9d468f3a0a').write_bytes(b'corrupted')
            s = Snippet(Path(t))
            p, lines, out = s.run(d, 'echo ORIGINAL; exit 5')
            self.assertEqual(p.returncode, 5)
            self.assertIn('ORIGINAL', p.stdout)
            self.assertEqual(len(lines), 1)
            self.assertFalse(out['seeded'])
            self.assertIn('differs from its receipt', out['why'])
            self.assertFalse(s.cache.exists() and any(p for p in s.cache.rglob('*') if p.is_file()))

    def test_no_nvidia_smi(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as t:
            d = make_seed(Path(t))
            s = Snippet(Path(t))
            (s.bin / 'nvidia-smi').write_text('#!/bin/sh\nexit 9\n')
            p, _, out = s.run(d, 'exit 0')
            self.assertEqual(p.returncode, 0)
            self.assertFalse(out['seeded'])


def _get(tc, tid):
    from caesrbench.agentpod.tasks import registry
    try:
        return registry.get_task(tid)
    except FileNotFoundError:
        tc.skipTest('task sources not on this host')


class WiringTests(unittest.TestCase):
    """All 15 specs build; development and GPU-stage warmups carry the snippet and the seed."""

    def setUp(self):
        t = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        p = mock.patch.dict(os.environ, {cs.ENV_SEED: str(make_seed(self.tmp))})
        p.start()
        self.addCleanup(p.stop)

    def _gpu_stage_ok(self, st):
        targets = [m.target for m in st.materials]
        if st.resources.gpu:
            self.assertEqual(st.warmup_argv[:2], ['sh', '-c'], st.name)
            self.assertTrue(st.warmup_argv[2].startswith(cs.SEED_SNIPPET), st.name)
            self.assertIn(cs.TARGET, targets, st.name)
        else:
            self.assertTrue(st.warmup_argv is None or cs.SEED_SNIPPET not in st.warmup_argv[-1], st.name)
            self.assertNotIn(cs.TARGET, targets, st.name)

    def test_development_specs(self):
        for tid in C1:
            with self.subTest(tid):
                spec = _get(self, tid)
                self.assertEqual(spec.warmup_argv[:2], ['sh', '-c'])
                self.assertTrue(spec.warmup_argv[2].startswith(cs.SEED_SNIPPET))
                self.assertTrue(spec.warmup_argv[2].endswith('/work/.wb-warmup/warmup_blender.py'))
                seeds = [m for m in spec.materials if m.target == cs.TARGET]
                self.assertEqual(len(seeds), 1)
                self.assertTrue(spec.reject_skipped)

    def test_d2_judge(self):
        for tid in ('D2.1', 'D2.2', 'D2.4', 'D2.5'):
            with self.subTest(tid):
                ev = _get(self, tid).evaluation
                sub = self.tmp / f'sub-{tid}'
                sub.mkdir()
                for st in ev.stages(sub, self.tmp / f'host-{tid}'):
                    self.assertEqual(st.resources.gpu, 1)
                    self._gpu_stage_ok(st)

    def test_d1_build_judge(self):
        for tid in ('D1.1', 'D1.2', 'D1.4'):
            with self.subTest(tid):
                ev = _get(self, tid).evaluation
                sub = self.tmp / f'sub-{tid}'
                sub.mkdir()
                (sub / 'bodies.json').write_text('{}')
                for st in ev.stages(sub, self.tmp / f'run-{tid}'):
                    self.assertEqual(st.resources.gpu, 1)
                    self._gpu_stage_ok(st)

    def test_d1_native_stages(self):
        for tid in ('D1.3', 'D1.5'):
            with self.subTest(tid):
                ev = _get(self, tid).evaluation
                h = self.tmp / f'n-{tid}'
                b = h / 'build_out'
                q = h / 'align_out/query'
                for x in (b, q):
                    x.mkdir(parents=True)
                stages = [ev.build_stage(b, h / 'b'), ev.inspect_stage(b, h / 'i'), ev.align_stage(b, h / 'a'),
                          ev.render_stage(b, q, h / 'r'), ev.score_stage(b, q.parent, h / 's')]
                self.assertEqual([s.resources.gpu for s in stages], [0, 0, 0, 2, 0])
                for st in stages:
                    self._gpu_stage_ok(st)


if __name__ == '__main__':
    unittest.main()
