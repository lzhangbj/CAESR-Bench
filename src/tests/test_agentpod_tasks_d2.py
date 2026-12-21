"""Model-free tests of the D2 task family file: D2.1-D2.5 specs and the
single-stage evaluation of D2.1/D2.2/D2.4/D2.5. No cluster."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from caesrbench.agentpod.tasks import c1_cuda_seed, d2, registry

TABLE = {   # task: (dev memory, judge memory, judge seconds, evaluation assets root)
    'D2.1': ('32Gi', '32Gi', 1200, 'runtime'),
    'D2.2': ('32Gi', '32Gi', 1200, 'post-runtime'),
    'D2.3': ('64Gi', '64Gi', 1800, 'post-runtime'),
    'D2.4': ('64Gi', '64Gi', 1800, 'post-runtime'),
    'D2.5': ('64Gi', '64Gi', 1800, 'post-runtime'),
}
NEW = ('D2.1', 'D2.2', 'D2.3', 'D2.4', 'D2.5')
OLD_D21 = d2.CACHE / 'd21-cleanup-r8-training-agent-v1/config/run/accepted/artifact'
AGENT_D21 = d2.CACHE / 'agentpod/c1-v-d2/d21-claude-1/submissions/01-explicit'   # accepted, has a .py file


def _seed() -> list:
    """The CUDA seed material's target when the seed exists on this host."""
    return [c1_cuda_seed.TARGET] if c1_cuda_seed.seed_dir() else []


def _get(tc, tid):
    try:
        return registry.get_task(tid)
    except FileNotFoundError:
        tc.skipTest('task sources not on this host')


class D2SpecTests(unittest.TestCase):
    def test_specs(self):
        for tid, (mem, *_rest) in TABLE.items():
            with self.subTest(tid):
                spec = _get(self, tid)
                self.assertEqual(spec.task_id, tid)
                chk = spec.check()
                self.assertTrue(chk['ok'], chk['problems'])
                self.assertEqual(list(chk['overrides']), ['/public'])
                self.assertIn('TASK.md', chk['overrides']['/public'])
                self.assertIn('budget.json', chk['overrides']['/public'])
                self.assertEqual(spec.instruction_path, d2.OVERRIDES / tid / 'TASK.md')
                r = spec.dev_resources
                self.assertEqual((r.cpu, r.memory, r.workspace, r.gpu, r.materials_size),
                                 ('8', mem, '64Gi', 1, '9216Mi'))
                self.assertEqual(r.memory_mounts, {'/dev/shm': 1024})
                self.assertTrue(str(spec.warmup_files['warmup_blender.py']).endswith(
                    'runtime/stages/development/warmup_blender.py'))
                self.assertIsNotNone(spec.evaluation)
                self.assertEqual(sorted(m.target for m in spec.materials),
                                 sorted(['/opt/blender', '/opt/vendor', '/public', *_seed()]))

    def test_prepare_materials_checks_budget(self):
        spec = _get(self, 'D2.1')
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as d:
            mats = spec.prepare_materials(Path(d))
            self.assertEqual(sorted(m.target for m in mats),
                             ['/opt/caesrbench/runtime/bin', '/opt/caesrbench/runtime/lib'])
            self.assertTrue((Path(d) / 'bin/caesrbench-reconstruction').is_file())

    def test_validate_old_accepted_d21(self):
        if not OLD_D21.is_dir():
            self.skipTest('old D2.1 submission not on this host')
        spec = _get(self, 'D2.1')
        ok, msg = spec.validate(OLD_D21)
        self.assertTrue(ok, msg)
        self.assertIn('D2.1 package accepted', msg)
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as d:
            self.assertFalse(spec.validate(Path(d))[0])


class D2EvaluationTests(unittest.TestCase):
    def test_stage_list(self):
        for tid in NEW:
            _, jmem, jsec, assets = TABLE[tid]
            with self.subTest(tid):
                spec = _get(self, tid)
                ev = spec.evaluation
                self.assertIsInstance(ev, d2.D2Evaluation)
                with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as d:
                    sub = Path(d) / 'sub'
                    sub.mkdir()
                    stages = ev.stages(sub, Path(d) / 'host')
                    self.assertEqual(len(stages), 1)
                    st = stages[0]
                    self.assertEqual(st.name, 'judge')
                    by_target = {m.target: m for m in st.materials}
                    self.assertEqual(sorted(by_target), sorted(['/opt/blender', '/opt/vendor', '/opt/caesrbench/runtime/lib',
                                                                '/public', '/stage/private', '/stage/runtime',
                                                                '/stage/submission', *_seed()]))
                    pub = ev.published
                    self.assertEqual(by_target['/public'].overrides, {})
                    self.assertEqual([s.path for s in by_target['/public'].sources],
                                     [pub / 'package/cases' / tid / 'public'])
                    self.assertEqual([s.path for s in by_target['/stage/private'].sources],
                                     [pub / 'package/cases' / tid / 'private'])
                    self.assertEqual([s.path for s in by_target['/stage/runtime'].sources], [pub / 'package/runtime'])
                    self.assertEqual([s.path for s in by_target['/stage/submission'].sources], [sub])
                    blender = by_target['/opt/blender'].sources[0]
                    self.assertEqual((blender.kind, blender.path.parent.parent), ('tar.xz', pub / assets))
                    self.assertEqual(st.resources.gpu, 1)
                    self.assertEqual((st.resources.cpu, st.resources.memory, st.resources.workspace),
                                     ('4', jmem, '64Gi'))
                    self.assertEqual(st.seconds, jsec)
                    self.assertEqual(st.argv, ['/usr/bin/python3', '-I', '/stage/runtime/judge.py'])
                    self.assertIn('-I', st.argv)
                    self.assertEqual(st.cwd, '/work')
                    self.assertFalse([k for k, v in st.env.items() if '/stage/submission' in v], st.env)
                    self.assertEqual((st.output_root, st.outputs, st.output_suffixes), ('/work/results', ['report.json'], ('.json',)))
                    self.assertEqual(st.materials_size, '6Gi')
                    self.assertNotIn('HOME', st.env)
                    self.assertNotIn('TMPDIR', st.env)
                    self.assertEqual(st.warmup_files['warmup_blender.py'], pub / 'post-runtime/warmup_blender.py')
                    self.assertIn('/work/.wb-warmup/warmup_blender.py', st.warmup_argv[-1])
                    self.assertFalse((Path(d) / 'host/bin/caesrbench-reconstruction').exists())

    def test_cases_rejected(self):
        import asyncio
        spec = _get(self, 'D2.1')
        with self.assertRaises(ValueError):
            asyncio.run(spec.evaluation.evaluate('/nonexistent', '/nonexistent', cases=['D2.2']))


EVAL_D21 = d2.CACHE / 'agentpod/c1-d2/d21-eval-old/report.json'          # evaluated report (74.10)
INVALID_D21 = d2.CACHE / 'agentpod/c1-inv/d21-a/report.json'              # judge.py invalid_submission


class D2OutcomeTests(unittest.TestCase):
    """c1-fix3: uniform status / reason / invalid_stage in run.json (stages mocked)."""

    def _evaluate(self, report=None, error=None):
        import asyncio
        import json
        from unittest import mock
        if not (OLD_D21.is_dir() and EVAL_D21.is_file() and INVALID_D21.is_file()):
            self.skipTest('D2.1 evidence not on this host')
        ev = _get(self, 'D2.1').evaluation

        async def fake(stages, run_dir, **kw):
            rec = {'ok': error is None, 'pod': 'p', 'uid': 'u', 'cleanup': True,
                   'run': {'exit_code': 0, 'timed_out': False, 'seconds': 1.0}}
            res = {'ok': error is None, 'cleanup_all_gone': True, 'stages': {'judge': rec}, 'outputs': {}}
            if error:
                res.update(error=error, reason=None)
                return res
            out = Path(run_dir) / 'outputs/judge'
            out.mkdir(parents=True)
            (out / 'report.json').write_bytes(report.read_bytes())
            res['outputs'] = {'judge': str(out)}
            return res
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as d, \
                mock.patch('caesrbench.agentpod.evaluate_common.run_stages', fake), \
                mock.patch.object(type(ev), 'stages', return_value=[mock.Mock()]):
            out = asyncio.run(ev.evaluate(OLD_D21, Path(d) / 'run', order_id='t'))
            self.assertEqual(json.loads((Path(d) / 'run/run.json').read_text())['status'], out['status'])
        return out

    def test_evaluated(self):
        out = self._evaluate(EVAL_D21)
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['status'], out['reason'], out['invalid_stage']), ('evaluated', None, None))
        self.assertAlmostEqual(out['score'], 74.1, places=1)

    def test_judge_declared_invalid(self):
        out = self._evaluate(INVALID_D21)
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['status'], out['score'], out['invalid_stage']), ('invalid_submission', 0.0, 'judge'))
        self.assertTrue(out['reason'].startswith('scorer_declared_invalid:'), out['reason'])
        self.assertEqual(out['reason'], 'scorer_declared_invalid: judge: Invalid reconstruction submission: '
                                        'Unexpected or missing reconstruction fields')

    def test_harness_error(self):
        out = self._evaluate(error='RuntimeError: stage judge warmup failed')
        self.assertFalse(out['ok'])
        self.assertEqual((out['status'], out['invalid_stage']), ('error', None))
        self.assertTrue(out['reason'].startswith('harness_error: RuntimeError: judge stage failed'), out['reason'])


class PrevalidateD2Tests(unittest.TestCase):
    """``prevalidate_d2`` on host copies of the real accepted D2.1 agent package."""

    def setUp(self):
        if not AGENT_D21.is_dir():
            self.skipTest('accepted D2.1 agent submission not on this host')
        from caesrbench.agentpod.evaluate_common import copy_tree_bounded
        self._tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.copy = Path(self._tmp.name) / 'submission'
        copy_tree_bounded(AGENT_D21, self.copy, 512 << 20)

    def tearDown(self):
        for p in self.copy.rglob('*'):
            if p.is_file() and not p.is_symlink():
                p.chmod(0o644)
        self._tmp.cleanup()

    def test_accepts_real_package_with_source_file(self):
        out = d2.prevalidate_d2(self.copy, 'D2.1')
        self.assertEqual(out['opaque'], {'build_reconstruction.py': (AGENT_D21 / 'build_reconstruction.py').stat().st_size})
        self.assertEqual(sorted(out['files']), ['build_reconstruction.py', 'reconstruction.json',
                                                'submission.json', 'summary.md'])
        self.assertEqual(out['inspect_package_files'], 4)

    def test_executable_bit_stripped(self):
        f = self.copy / 'build_reconstruction.py'
        f.chmod(0o755)
        d2.prevalidate_d2(self.copy, 'D2.1')
        self.assertEqual(f.stat().st_mode & 0o777, 0o644)

    def test_rejects_symlink(self):
        (self.copy / 'link.txt').symlink_to(self.copy / 'summary.md')
        with self.assertRaises(ValueError):
            d2.prevalidate_d2(self.copy, 'D2.1')

    def test_rejects_bad_json(self):
        bad = self.copy / 'extra.json'
        bad.write_text('{not json')
        with self.assertRaises(ValueError):
            d2.prevalidate_d2(self.copy, 'D2.1')

    def test_rejects_bad_png(self):
        (self.copy / 'texture.png').write_bytes(b'NOTAPNG!' + bytes(64))
        with self.assertRaises(ValueError):
            d2.prevalidate_d2(self.copy, 'D2.1')


class SubmissionContentTests(unittest.TestCase):
    """c1-fix4: content failures in an accepted package are the candidate's (invalid_submission);
    a link in the host copy stays a harness error."""

    def setUp(self):
        if not OLD_D21.is_dir():
            self.skipTest('old D2.1 submission not on this host')
        from caesrbench.agentpod.evaluate_common import copy_tree_bounded
        self._tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.copy = Path(self._tmp.name) / 'submission'
        copy_tree_bounded(OLD_D21, self.copy, 512 << 20)
        self.assertEqual(d2.prevalidate_d2(self.copy, 'D2.1')['inspect_package_files'], 3)

    def tearDown(self):
        self._tmp.cleanup()

    def _truncate_json(self):
        f = self.copy / 'reconstruction.json'
        f.write_bytes(f.read_bytes()[:-10])

    def _symlink(self):
        (self.copy / 'link.txt').symlink_to(self.copy / 'summary.md')

    def test_bad_json_is_content_error(self):
        self._truncate_json()
        with self.assertRaises(d2.SubmissionContentError) as cm:
            d2.prevalidate_d2(self.copy, 'D2.1')
        self.assertIn('reconstruction.json', str(cm.exception))

    def test_bad_png_is_content_error(self):
        (self.copy / 'texture.png').write_bytes(b'NOTAPNG!' + bytes(64))
        with self.assertRaises(d2.SubmissionContentError) as cm:
            d2.prevalidate_d2(self.copy, 'D2.1')
        self.assertIn('texture.png', str(cm.exception))

    def test_symlink_is_not_content_error(self):
        self._symlink()
        with self.assertRaises(ValueError) as cm:
            d2.prevalidate_d2(self.copy, 'D2.1')
        self.assertNotIsInstance(cm.exception, d2.SubmissionContentError)

    def _evaluate(self):
        import asyncio
        import json
        from unittest import mock
        ev = _get(self, 'D2.1').evaluation

        async def never(*a, **kw):
            raise AssertionError('run_stages must not be called')
        run = Path(self._tmp.name) / 'run'
        with mock.patch('caesrbench.agentpod.evaluate_common.run_stages', never), \
                mock.patch.object(type(ev), 'stages', side_effect=AssertionError('stages must not be built')):
            out = asyncio.run(ev.evaluate(self.copy, run, order_id='t'))
        self.assertEqual(json.loads((run / 'run.json').read_text())['status'], out['status'])
        self.assertNotIn('stages', out)
        return out, run

    def test_evaluate_bad_json_invalid_submission(self):
        import json
        self._truncate_json()
        out, run = self._evaluate()
        self.assertEqual((out['status'], out['invalid_stage'], out['score'], out['ok'], out['cleanup_all_gone']),
                         ('invalid_submission', 'host', None, True, True), out)
        self.assertTrue(out['reason'].startswith('validation_rejected: host:'), out['reason'])
        self.assertIn('reconstruction.json', out['reason'])
        self.assertNotIn('error', out)
        inputs = json.loads((run / 'inputs.json').read_text())
        self.assertIn('reconstruction.json', inputs['submission_sha256'])
        self.assertFalse(inputs['validation'][0])
        case = json.loads((run / 'case_report.json').read_text())
        self.assertEqual((case['status'], case['scores']['overall_score']['value']), ('invalid_submission', None))

    def test_evaluate_symlink_harness_error(self):
        # copy_tree_bounded never copies links, so place the link in the host copy itself
        import asyncio
        from unittest import mock
        from caesrbench.agentpod import evaluate_common as ec
        ev = _get(self, 'D2.1').evaluation
        real = ec.copy_tree_bounded

        def copy_then_link(src, dst, limit):
            files = real(src, dst, limit)
            (Path(dst) / 'link.txt').symlink_to(Path(dst) / 'summary.md')
            return files

        async def never(*a, **kw):
            raise AssertionError('run_stages must not be called')
        with mock.patch('caesrbench.agentpod.evaluate_common.copy_tree_bounded', copy_then_link), \
                mock.patch('caesrbench.agentpod.evaluate_common.run_stages', never):
            out = asyncio.run(ev.evaluate(self.copy, Path(self._tmp.name) / 'run', order_id='t'))
        self.assertEqual((out['status'], out['ok'], out['invalid_stage']), ('error', False, None), out)
        self.assertTrue(out['reason'].startswith('harness_error: ValueError: link.txt: not a regular file'),
                        out['reason'])


class SubmissionNotImportableTests(unittest.TestCase):
    """Shadow modules in the submission are never imported by a judge started like the stage."""

    def test_shadow_modules_not_imported(self):
        import subprocess
        import sys
        spec = _get(self, 'D2.1')
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as d:
            d = Path(d)
            sub, rt, work, markers = d / 'stage/submission', d / 'stage/runtime', d / 'work', d / 'markers'
            for x in (sub, rt, work, markers):
                x.mkdir(parents=True)
            st = spec.evaluation.stages(sub, d / 'host')[0]
            self.assertEqual(st.argv[:2], ['/usr/bin/python3', '-I'])
            for name in ('json', 'numpy', 'caesrbench'):
                (sub / f'{name}.py').write_text(
                    f"open({str(markers / name)!r}, 'w').close()\nraise RuntimeError('submission module imported')\n")
            (rt / 'judge.py').write_text(
                "import sys\nsys.path.insert(0, %r)\nimport json\n"
                "try:\n    import numpy\nexcept ImportError:\n    pass\n"
                "try:\n    import caesrbench\nexcept ImportError:\n    pass\nprint('judge ok')\n" % str(rt))
            env = {k: v.replace('/work', str(work)).replace('/stage', str(d / 'stage')).replace('/opt', str(d / 'opt'))
                   for k, v in st.env.items()}
            env['PATH'] = env['PATH'] + ':' + os.path.dirname(sys.executable)
            argv = [sys.executable, *st.argv[1:-1], str(rt / 'judge.py')]
            cwd = st.cwd.replace('/work', str(work))
            # also run with the submission put on PYTHONPATH: -I must ignore it
            for extra in ({}, {'PYTHONPATH': str(sub)}):
                out = subprocess.run(argv, cwd=cwd, env={**env, **extra}, capture_output=True, text=True, timeout=60)
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertIn('judge ok', out.stdout)
            self.assertEqual(list(markers.iterdir()), [])
            # control: without -I and with the submission as cwd, the shadow module is imported
            subprocess.run([sys.executable, '-c', 'import json'], cwd=sub, env=env, capture_output=True, timeout=60)
            self.assertEqual([p.name for p in markers.iterdir()], ['json'])


if __name__ == '__main__':
    unittest.main()
