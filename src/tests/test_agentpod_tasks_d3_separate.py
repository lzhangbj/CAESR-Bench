"""Model-free tests of D3.4 in the agent-in-Pod harness: spec, validation, stage
list and the host capture-binding check. Skipped when the published D3.4 package is absent."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from caesrbench.agentpod.evaluate_common import copy_tree_bounded
from caesrbench.agentpod.tasks import d3_separate as d
from caesrbench.agentpod.tasks.d3 import accepted_files_of

OLD = d.CACHE / 'd34-separated-r12-training-agent-v1/config/run/accepted/artifact'
HAVE = d.ROW.package.is_dir() and OLD.is_dir() and d.ROW.dev_runtime.is_dir()


def _tmp():
    base = os.environ.get('TMPDIR')
    return tempfile.TemporaryDirectory(dir=base if base and Path(base).is_dir() else None)


@unittest.skipUnless(HAVE, 'published D3.4 package or old submission absent')
class D34Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = _tmp()
        root = Path(cls.tmp.name)
        cls.copy = root / 'submission'
        cls.files = copy_tree_bounded(OLD, cls.copy, d.ROW.submission_max)
        cls.accepted = accepted_files_of(cls.files)
        cls.plan = d.old_plan(cls.accepted)
        cls.pins = d.trusted_pins(cls.plan['stages']['capture_native']['configs'])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_spec(self):
        spec = d.d34()
        self.assertEqual(spec.task_id, 'D3.4')
        self.assertIs(d.TASKS_SEPARATE['D3.4'], d.d34)
        chk = spec.check()
        self.assertTrue(chk['ok'], chk['problems'])
        pub = next(m for m in spec.materials if m.target == '/public')
        self.assertEqual(set(pub.overrides), {'TASK.md', 'budget.json', 'interface/README.md',
                                              'public_manifest.json'})   # delivered hashes of the three
        self.assertEqual(spec.dev_resources.gpu, 1)
        self.assertEqual(spec.instruction_path, d.OVERRIDES / 'D3.4' / 'TASK.md')

    def test_validate(self):
        ok, reason = d.validate_d34(d.ROW.public, OLD)
        self.assertTrue(ok, reason)
        with _tmp() as t:
            empty = Path(t) / 'empty'
            empty.mkdir()
            self.assertFalse(d.validate_d34(d.ROW.public, empty)[0])
            broken = Path(t) / 'broken'
            shutil.copytree(OLD, broken)
            (broken / 'mapping.json').chmod(0o644)
            (broken / 'mapping.json').unlink()
            self.assertFalse(d.validate_d34(d.ROW.public, broken)[0])

    def test_stages(self):
        with _tmp() as t:
            capture, judge = d.D34Evaluation().stages(self.copy, Path(t) / 'host', self.accepted, plan=self.plan)
            self.assertEqual(capture.resources.gpu, 0)
            self.assertEqual(judge.resources.gpu, 0)
            self.assertEqual((capture.seconds, judge.seconds), (1200, 5400))     # judge: 5400 (formerly 1800)
            self.assertFalse([m.target for m in capture.materials if 'private' in m.target.split('/')])
            for m in capture.materials:
                for s in m.sources:
                    self.assertNotIn('private', Path(s.path).parts, m.target)
            self.assertIn('--separate-context', capture.argv[-1])
            self.assertIsNone(judge.warmup_argv)
            self.assertFalse([m for m in judge.materials if m.target == d.SUBMISSION])
            judge_cfg = json.loads(self.plan['stages']['judge']['configs']['/stage/runtime/judge.json'])
            self.assertNotIn('separate_capture', judge_cfg)
            self.assertEqual(judge_cfg['accepted_files'], self.accepted)
            self.assertEqual(judge.argv[judge.argv.index('--capture') + 1], d.JUDGE_CAPTURE)
            gpu = d.D34Evaluation(capture_gpu=1).stages(self.copy, Path(t) / 'host2', self.accepted, plan=self.plan)[0]
            self.assertEqual(gpu.resources.gpu, 1)
            self.assertTrue(gpu.warmup_argv)

    def _capture(self, root: Path, **change) -> Path:
        insp = d.inspect_separate(self.copy, self.pins, d.ROW.package / 'release/source/src', root / 'pins')
        self.assertTrue(insp['ok'], insp)
        contract = json.loads(self.pins['contract'])
        cap = dict(version='d3-native-samples-v2', task_id='D3.4', package=insp['native'],
                   contract_sha256=insp['binding']['science_contract_sha256'],
                   evaluation_schedule_sha256=insp['binding']['evaluation_schedule_sha256'],
                   render_policy=contract['render'], blender='4.5.3 LTS', benchmark_eligible=False,
                   queries=[], files={}, seconds=1.0)
        cap.update(change)
        out = root / 'capture'
        out.mkdir(parents=True, exist_ok=True)
        (out / 'capture.json').write_text(json.dumps(cap, indent=2))
        return out

    def test_capture_binding(self):
        with _tmp() as t:
            t = Path(t)
            res = d.check_capture_binding(self.copy, self._capture(t / 'a'), pins=self.pins,
                                          accepted_files=self.accepted, work_dir=t / 'w')
            self.assertTrue(res['passed'], res['problems'])
            insp = d.inspect_separate(self.copy, self.pins, d.ROW.package / 'release/source/src', t / 'p')
            pkg = json.loads(json.dumps(insp['native']))
            pkg['files']['scene.blend']['sha256'] = '0' * 64
            res = d.check_capture_binding(self.copy, self._capture(t / 'b', package=pkg), pins=self.pins,
                                          accepted_files=self.accepted, work_dir=t / 'w2')
            self.assertFalse(res['passed'])
            self.assertTrue(any('package' in p for p in res['problems']), res['problems'])
            res = d.check_capture_binding(self.copy, self._capture(t / 'c', benchmark_eligible=0), pins=self.pins,
                                          accepted_files=self.accepted, work_dir=t / 'w3')
            self.assertFalse(res['passed'])

    def _evaluate_failed(self, stage, error, report=None):
        """Evaluation with faked stage runs: ``stage`` stops with ``error`` after exit 0
        (``report``: a judge report file the ok judge writes)."""
        import asyncio
        from unittest import mock
        calls = []

        async def fake(stages, run_dir, **kw):
            name = 'capture' if not calls else 'judge'
            calls.append(name)
            rec = {'ok': name != stage, 'pod': 'p', 'uid': 'u', 'run': {'exit_code': 0, 'timed_out': False,
                                                                        'seconds': 1}}
            res = {'ok': rec['ok'], 'cleanup_all_gone': True, 'stages': {name: rec}, 'outputs': {}}
            if rec['ok']:
                rec.update(copied={}, outputs={})
                res['outputs'] = {name: str(run_dir)}
                if name == 'judge' and report is not None:
                    (Path(run_dir) / d.REPORT).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(report, Path(run_dir) / d.REPORT)
            else:
                res.update(error=error, reason=None)
            return res
        ev = d.D34Evaluation()
        with _tmp() as t, mock.patch('caesrbench.agentpod.evaluate_common.run_stages', fake), \
                mock.patch.object(d.D34Evaluation, 'stages', return_value=[mock.Mock(), mock.Mock()]), \
                mock.patch.object(d, 'check_capture_binding', return_value={'passed': True, 'problems': []}):
            out = asyncio.run(ev.evaluate(OLD, Path(t) / 'run', order_id='t'))
            case = Path(t) / 'run/case_report.json'
            return out, (json.loads(case.read_text()) if case.is_file() else None), calls

    def test_untrusted_capture_link_is_invalid_submission(self):
        out, case, calls = self._evaluate_failed(
            'capture', "ValueError: capture_native/: links or special files in the output: ['./capture/capture.json']")
        self.assertEqual(calls, ['capture'])
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['status'], out['score']), ('invalid_submission', None))
        term = case['raw_report']['controller_terminal']
        self.assertEqual((term['reason'], term['stage_id']), ('untrusted_stage_output_rejected', 'capture'))
        self.assertIn('capture.json', term['detail'])

    def test_trusted_judge_link_is_error(self):
        out, case, calls = self._evaluate_failed(
            'judge', 'SourceRefused: download of /work/results/report.json refused: WB_LINK')
        self.assertEqual(calls, ['capture', 'judge'])
        self.assertFalse(out['ok'])
        self.assertIn('judge stage failed', out['error'])
        self.assertIsNone(case)
        self.assertEqual((out['status'], out['invalid_stage']), ('error', None))
        self.assertTrue(out['reason'].startswith('harness_error: RuntimeError: judge stage failed'))

    # c1-fix3: uniform status / reason / invalid_stage in run.json
    def test_outcome_evaluated(self):
        rep = d.CACHE / 'agentpod/c1-d3b/d34-eval-old-2/report.json'
        if not rep.is_file():
            self.skipTest('c1-d3b report missing')
        out, case, calls = self._evaluate_failed(None, None, report=rep)
        self.assertEqual(calls, ['capture', 'judge'])
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['status'], out['reason'], out['invalid_stage']), ('evaluated', None, None))
        self.assertAlmostEqual(out['score'], 51.2352, places=3)

    def test_outcome_untrusted_capture_link(self):
        out, case, calls = self._evaluate_failed(
            'capture', "ValueError: capture_native/: links or special files in the output: ['./capture/capture.json']")
        self.assertEqual((out['status'], out['invalid_stage']), ('invalid_submission', 'capture'))
        self.assertTrue(out['reason'].startswith('untrusted_stage_output_rejected: capture: links_in_output:'))

    # WB_C1_JUDGE_SECONDS relaxes only the judge stage limit; the default is 5400
    def test_judge_seconds_absent_or_empty_is_today(self):
        from unittest import mock
        for env in ({}, {d.JUDGE_SECONDS_ENV: ''}, {d.JUDGE_SECONDS_ENV: ' '}):
            with self.subTest(env), _tmp() as t, mock.patch.dict(os.environ, env, clear=False):
                if not env:
                    os.environ.pop(d.JUDGE_SECONDS_ENV, None)
                capture, judge = d.D34Evaluation().stages(self.copy, Path(t) / 'host', self.accepted, plan=self.plan)
                self.assertEqual((capture.seconds, judge.seconds), (1200, 5400))
                out, _case, calls = self._evaluate_failed(None, None)
                self.assertNotIn('judge_seconds_override', out)
                self.assertEqual(calls, ['capture', 'judge'])

    def test_judge_seconds_override_stages_and_overview(self):
        from unittest import mock
        with _tmp() as t, mock.patch.dict(os.environ, {d.JUDGE_SECONDS_ENV: '6000'}):
            capture, judge = d.D34Evaluation().stages(self.copy, Path(t) / 'host', self.accepted, plan=self.plan)
            self.assertEqual((capture.seconds, judge.seconds), (1200, 6000))
            self.assertNotIn(d.JUDGE_SECONDS_ENV, judge.env)
            self.assertNotIn(d.JUDGE_SECONDS_ENV, capture.env)
            os.environ.pop(d.JUDGE_SECONDS_ENV)
            base_cap, base_judge = d.D34Evaluation().stages(self.copy, Path(t) / 'host2', self.accepted, plan=self.plan)
            self.assertEqual(judge.resources, base_judge.resources)
            self.assertEqual(capture.resources, base_cap.resources)
            self.assertEqual(base_judge.seconds, 5400)
        with mock.patch.dict(os.environ, {d.JUDGE_SECONDS_ENV: '6000'}):
            out, _case, calls = self._evaluate_failed(None, None)
        self.assertEqual(calls, ['capture', 'judge'])
        self.assertEqual(out['judge_seconds_override'],
                         {'default': 5400, 'used': 6000, 'source': 'WB_C1_JUDGE_SECONDS'})

    def test_judge_seconds_invalid_raises_before_any_stage(self):
        import asyncio
        from unittest import mock
        for bad in ('5400', '1800', '7201', 'abc', '5400.5', '-1', '0', '1e4'):
            calls = []

            async def fake(stages, run_dir, **kw):
                calls.append(1)
                raise AssertionError('no stage may run')
            with self.subTest(bad), _tmp() as t, mock.patch.dict(os.environ, {d.JUDGE_SECONDS_ENV: bad}), \
                    mock.patch('caesrbench.agentpod.evaluate_common.run_stages', fake):
                with self.assertRaises(ValueError) as cm:
                    asyncio.run(d.D34Evaluation().evaluate(OLD, Path(t) / 'run', order_id='t'))
                self.assertIn(d.JUDGE_SECONDS_ENV, str(cm.exception))
                self.assertEqual(calls, [])
                self.assertFalse((Path(t) / 'run').exists())


class JudgeSecondsParseTests(unittest.TestCase):
    """``judge_seconds_override`` alone (no package needed)."""

    def test_parse(self):
        from unittest import mock
        self.assertEqual((d.JUDGE_SECONDS, d.JUDGE_SECONDS_MAX), (5400, 7200))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(d.JUDGE_SECONDS_ENV, None)
            self.assertIsNone(d.judge_seconds_override())
        for raw, want in (('', None), (' ', None), ('6000', 6000), ('5401', 5401), ('7200', 7200)):
            with self.subTest(raw), mock.patch.dict(os.environ, {d.JUDGE_SECONDS_ENV: raw}):
                self.assertEqual(d.judge_seconds_override(), want)
        for raw in ('5400', '1800', '1801', '7201', 'abc', '5400.5', '-1', '+5400', '54 00'):
            with self.subTest(raw), mock.patch.dict(os.environ, {d.JUDGE_SECONDS_ENV: raw}):
                with self.assertRaises(ValueError):
                    d.judge_seconds_override()


if __name__ == '__main__':
    unittest.main()
