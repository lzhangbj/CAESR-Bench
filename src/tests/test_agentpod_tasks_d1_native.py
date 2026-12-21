"""Model-free tests of the D1.3/D1.5 agent-in-Pod task specs."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from caesrbench.agentpod.tasks import c1_cuda_seed, d1_native
from caesrbench.agentpod.tasks.spec import TaskSpec

REPO = Path(__file__).resolve().parents[2]
ACCEPTED = {
    'D1.3': REPO / '.cache/harbor/d13-affinity-r9-training-agent-v1/config/run/accepted/artifact',
    'D1.5': REPO / '.cache/harbor/d15-stdout-r10-training-agent-v2/config/run/accepted/artifact',
}
PRIVATE_PARTS = {'private', 'private_data', 'stage-private'}


def _available(task_id: str) -> bool:
    return d1_native.ROWS[task_id].published.is_dir()


def _sources(stage):
    return [Path(s.path) for m in stage.materials for s in m.sources]


class D1NativeSpecTests(unittest.TestCase):
    def setUp(self):
        missing = [t for t in d1_native.ROWS if not _available(t)]
        if missing:
            self.skipTest(f'published packages missing for {missing}')

    def test_specs_build_and_check(self):
        for tid, factory in d1_native.TASKS_NATIVE.items():
            with self.subTest(task=tid):
                spec = factory()
                self.assertIsInstance(spec, TaskSpec)
                self.assertEqual(spec.task_id, tid)
                chk = spec.check()
                self.assertTrue(chk['ok'], chk['problems'])
                over = chk['overrides']['/public']
                for rel in ('TASK.md', 'budget.json', 'interface/IMAGE_PREVIEWS.md'):
                    self.assertIn(rel, over)
                r = spec.dev_resources
                self.assertEqual((r.gpu, r.cpu, r.memory, r.workspace, r.materials_size),
                                 (2, '16', '128Gi', '64Gi', '9216Mi'))
                self.assertEqual(r.memory_mounts, {'/dev/shm': 1024})
                self.assertIn('Accepted exposure', spec.notes)
                self.assertIn('Two H100 GPUs', spec.runtime_note)
                self.assertEqual(spec.instruction_paths, [d1_native.OVERRIDES / tid / 'TASK.md'])
                self.assertTrue(str(spec.warmup_files['warmup_blender.py']).endswith(
                    'runtime/stages/development/warmup_blender.py'))
                self.assertIn('EXPECTED_GPU_COUNT=2', spec.warmup_files['warmup_blender.py'].read_text())
                self.assertEqual({m.target for m in spec.materials}, {'/opt/blender', '/opt/vendor', '/public'}
                                 | ({c1_cuda_seed.TARGET} if c1_cuda_seed.seed_dir() else set()))
                with tempfile.TemporaryDirectory() as d:
                    extra = spec.prepare_materials(Path(d))
                self.assertEqual([m.target for m in extra], ['/opt/caesrbench/runtime/lib'])

    def test_validate(self):
        for tid, factory in d1_native.TASKS_NATIVE.items():
            with self.subTest(task=tid):
                spec = factory()
                if ACCEPTED[tid].is_dir():
                    ok, reason = spec.validate(ACCEPTED[tid])
                    self.assertTrue(ok, reason)
                with tempfile.TemporaryDirectory() as d:
                    ok, reason = spec.validate(Path(d))
                    self.assertFalse(ok)
                    self.assertTrue(reason)

    def test_stage_definitions(self):
        for tid, factory in d1_native.TASKS_NATIVE.items():
            with self.subTest(task=tid), tempfile.TemporaryDirectory() as d:
                d = Path(d)
                ev = factory().evaluation
                ev.check_budgets()
                dirs = {n: d / 'out' / n for n in ('sub', 'build', 'inspect', 'align', 'render')}
                for p in dirs.values():
                    p.mkdir(parents=True)
                (dirs['align'] / 'query').mkdir()
                stages = {
                    'build': ev.build_stage(dirs['sub'], d / 'h/build'),
                    'inspect': ev.inspect_stage(dirs['build'], d / 'h/inspect'),
                    'align': ev.align_stage(dirs['inspect'], d / 'h/align'),
                    'render': ev.render_stage(dirs['build'], dirs['align'] / 'query', d / 'h/render'),
                    'score': ev.score_stage(dirs['render'], dirs['align'], d / 'h/score'),
                }
                for name, st in stages.items():
                    targets = {m.target for m in st.materials}
                    private = [p for p in _sources(st) if PRIVATE_PARTS & set(p.parts)]
                    if name in ('build', 'inspect', 'render'):
                        self.assertEqual(private, [], name)
                        self.assertNotIn('/stage/private', targets)
                    else:
                        self.assertIn('/stage/private', targets)
                    self.assertEqual(st.resources.gpu, 2 if name == 'render' else 0, name)
                    self.assertIn('/stage/runtime', targets)
                    rt = next(m for m in st.materials if m.target == '/stage/runtime')
                    ctx = json.loads((Path(rt.sources[0].path) / 'd1-context.json').read_bytes())
                    self.assertEqual(ctx['stage_id'], d1_native.OLD_STAGE[name])
                self.assertEqual(stages['render'].warmup_files['warmup_blender.py'],
                                 ev.published / 'post-runtime/stages/judge_render/warmup_blender.py')
                for name in ('build', 'inspect', 'align', 'score'):
                    self.assertIsNone(stages[name].warmup_argv, name)
                # render: build output and only align's query/ (never the align root / alignment.json)
                render_inputs = {m.target: Path(m.sources[0].path) for m in stages['render'].materials
                                 if m.name.startswith('in-')}
                self.assertEqual(render_inputs, {'/stage/capture': dirs['build'], '/stage/query': dirs['align'] / 'query'})
                self.assertNotIn(dirs['align'], _sources(stages['render']))
                with self.assertRaises(ValueError):
                    ev.render_stage(dirs['build'], dirs['align'], d / 'h/render2')
                score_inputs = {m.target: Path(m.sources[0].path) for m in stages['score'].materials
                                if m.name.startswith('in-')}
                self.assertEqual(score_inputs, {'/stage/capture': dirs['render'], '/stage/plan': dirs['align']})
                lpips = next(m for m in stages['score'].materials if m.target == '/stage/runtime')
                self.assertTrue((Path(lpips.sources[0].path) / 'lpips_alex_v01.npz').is_file())
                # commands and limits
                self.assertEqual(stages['build'].seconds, 300)
                self.assertEqual(stages['build'].resources.cpu, '4')
                self.assertEqual(stages['build'].resources.memory, '32Gi' if tid == 'D1.3' else '64Gi')
                self.assertIn(' -t 4 ', stages['build'].argv[2])
                self.assertIn(' -t 16 ', stages['render'].argv[2])
                py = 'python3 /stage/runtime/d1_stage.py'
                for name in ('align', 'score'):
                    self.assertEqual(py in stages[name].argv[2], tid == 'D1.5', name)
                self.assertEqual(stages['score'].outputs, ['report.json'])
                self.assertEqual(stages['render'].output_suffixes, ('.json', '.png', '.npz'))

    def test_assemble_old_report(self):
        old = REPO / ('.cache/harbor/d13-exitrace-r10-training-post-v1/run/trials/artifact/verifier/artifact/'
                      'selected_scene/judge_score/outputs/report.json')
        if not old.is_file():
            self.skipTest('old D1.3 report missing')
        raw = json.loads(old.read_bytes())
        out = d1_native.assemble('D1.3', raw, cleanup_confirmed=True)
        self.assertEqual(out['status'], 'evaluated')
        self.assertAlmostEqual(out['score'], 26.2240, places=3)
        self.assertEqual(out['score_status'], 'withheld_pending_qualification')
        self.assertEqual(set(out['categories']), {'G', 'A', 'C'})
        self.assertEqual(d1_native.assemble('D1.3', raw, cleanup_confirmed=False)['status'], 'infrastructure_error')

    def test_native_invalid_marker(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            self.assertIsNone(d1_native.native_invalid('D1.3', 'judge_align', d))
            (d / 'd1-outcome.json').write_text(json.dumps(dict(task_id='D1.3', stage_id='judge_align',
                                                                original_exit_code=3, status='invalid_submission')))
            (d / 'report.json').write_text(json.dumps(dict(task_id='D1.3', status='invalid_submission', error='x')))
            self.assertEqual(d1_native.native_invalid('D1.3', 'judge_align', d)['error'], 'x')
            with self.assertRaises(ValueError):
                d1_native.native_invalid('D1.3', 'judge_score', d)


class D1NativeOutputRejectedTests(unittest.TestCase):
    """c1-inv2: rejected outputs of an untrusted stage (build/inspect/render) ->
    invalid_submission; of a trusted stage (align/score) -> harness error."""

    def setUp(self):
        if not (_available('D1.3') and ACCEPTED['D1.3'].is_dir()):
            self.skipTest('D1.3 package or old submission missing')

    def _evaluate(self, fail_stage, error, files=None):
        import asyncio
        import os
        from types import SimpleNamespace
        from unittest import mock
        ev = d1_native.TASKS_NATIVE['D1.3']().evaluation
        calls = []

        async def fake(stages, run_dir, **kw):
            (st,) = stages
            calls.append(st.name)
            rec = {'ok': st.name != fail_stage, 'pod': 'p', 'uid': 'u', 'cleanup': True,
                   'run': {'exit_code': 0, 'timed_out': False, 'seconds': 1.0}}
            res = {'ok': rec['ok'], 'cleanup_all_gone': True, 'stages': {st.name: rec}, 'seconds_used': 1.0,
                   'outputs': {}}
            if not rec['ok']:
                res.update(error=error, reason=None)
                return res
            out = Path(run_dir) / 'outputs' / st.name / 'results'
            out.mkdir(parents=True)
            for n in {'build': ('capture.json', 'scene.blend'), 'align': ('alignment.json', 'query/job.json')
                      }.get(st.name, ()):
                (out / n).parent.mkdir(parents=True, exist_ok=True)
                (out / n).write_text('{}')
            for n, text in ((files or {}).get(st.name) or {}).items():   # score: next to results/
                ((out.parent if st.name == 'score' else out) / n).write_text(text)
            rec.update(copied={}, outputs={})
            res['outputs'] = {st.name: str(out.parent)}
            return res
        builders = {f'{n}_stage': (lambda *a, n=n, **k: SimpleNamespace(name=n))
                    for n in ('build', 'inspect', 'align', 'render', 'score')}
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as d, \
                mock.patch('caesrbench.agentpod.evaluate_common.run_stages', fake), \
                mock.patch.multiple(ev, **builders):
            out = asyncio.run(ev.evaluate(ACCEPTED['D1.3'], Path(d) / 'run', order_id='t'))
            case = Path(d) / 'run/case_report.json'
            case = json.loads(case.read_text()) if case.is_file() else None
        return out, case, calls

    def test_untrusted_inspect_link(self):
        out, case, calls = self._evaluate(
            'inspect', "ValueError: results/: links or special files in the output: ['./receipt.json']")
        self.assertEqual(calls, ['build', 'inspect'])
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['status'], out['score']), ('invalid_submission', None))
        term = case['raw_report']['controller_terminal']
        self.assertEqual((term['reason'], term['stage_id']), ('untrusted_stage_output_rejected', 'inspect'))
        self.assertIn('receipt.json', term['detail'])

    def test_trusted_align_link_is_error(self):
        out, case, calls = self._evaluate(
            'align', "ValueError: results/: links or special files in the output: ['./alignment.json']")
        self.assertEqual(calls, ['build', 'inspect', 'align'])
        self.assertFalse(out['ok'])
        self.assertIn('align stage failed', out['error'])
        self.assertIsNone(case)
        self.assertEqual((out['status'], out['invalid_stage']), ('error', None))
        self.assertTrue(out['reason'].startswith('harness_error: RuntimeError: align stage failed'), out['reason'])

    # c1-fix3: uniform status / reason / invalid_stage in run.json
    def test_outcome_evaluated_keeps_score_status(self):
        old = REPO / ('.cache/harbor/d13-exitrace-r10-training-post-v1/run/trials/artifact/verifier/artifact/'
                      'selected_scene/judge_score/outputs/report.json')
        if not old.is_file():
            self.skipTest('old D1.3 report missing')
        out, case, calls = self._evaluate(None, None, files={'score': {'report.json': old.read_text()}})
        self.assertEqual(calls, ['build', 'inspect', 'align', 'render', 'score'])
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['status'], out['reason'], out['invalid_stage']), ('evaluated', None, None))
        # the release's scientific-qualification.json qualifies D1.3, so the
        # native withheld_pending_qualification is recorded as available_category_qualified (score unchanged)
        self.assertEqual(out['score_status'], 'available_category_qualified')
        self.assertEqual(out['score_status_basis']['native_status'], 'withheld_pending_qualification')
        self.assertAlmostEqual(out['score'], 26.2240, places=3)
        self.assertEqual(case['status'], 'evaluated')

    def test_outcome_untrusted_inspect_link(self):
        out, case, calls = self._evaluate(
            'inspect', "ValueError: results/: links or special files in the output: ['./receipt.json']")
        self.assertEqual((out['status'], out['invalid_stage']), ('invalid_submission', 'inspect'))
        self.assertTrue(out['reason'].startswith('untrusted_stage_output_rejected: inspect: links_in_output:'))

    def test_outcome_align_exit3_scorer_declared_invalid(self):
        marker = json.dumps(dict(task_id='D1.3', stage_id='judge_align', original_exit_code=3,
                                 status='invalid_submission'))
        rep = json.dumps(dict(task_id='D1.3', status='invalid_submission', error='surface not registrable'))
        out, case, calls = self._evaluate(None, None, files={'align': {'d1-outcome.json': marker,
                                                                       'report.json': rep}})
        self.assertEqual(calls, ['build', 'inspect', 'align'])
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['status'], out['invalid_stage']), ('invalid_submission', 'align'))
        self.assertEqual(out['reason'], 'scorer_declared_invalid: align: surface not registrable')
        self.assertEqual(case['status'], 'invalid_submission')

    def test_scored_chain_records_category_qualification_basis(self):
        """The release's real scientific-qualification.json reaches run.json/case_report.json."""
        from unittest import mock
        rep = json.dumps(_raw('D1.3'))
        with mock.patch.object(d1_native.d1h, 'decode_report',
                               lambda t, r, cleanup_confirmed: {'status': 'evaluated', 'score': 26.2}):
            out, case, calls = self._evaluate(None, None, files={'score': {'report.json': rep}})
        self.assertEqual(calls, ['build', 'inspect', 'align', 'render', 'score'])
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['status'], out['score'], out['score_status']),
                         ('evaluated', 26.22400247370974, 'available_category_qualified'))
        basis = out['score_status_basis']
        self.assertEqual(case['score_status_basis'], basis)
        self.assertEqual(case['score_status'], 'available_category_qualified')
        self.assertEqual((basis['qualification_version'], basis['task_scope']),
                         ('c1-scoped-scoring-qualification-v1', 'released_reference_agreement'))
        self.assertEqual(len(basis['qualification_sha256']), 64)
        self.assertNotIn('accepted_native_blockers', basis)


def _checks(passed=True):
    return {n: {'passed': passed if n == 'reference_audit' else True, 'receipt': f'qualification/checks/{n}.json',
                'sha256': '0' * 64}
            for n in ('camera_controls', 'category_calibration', 'reference_audit')}


def _qualification(**top):
    data = {'version': 'c1-scoped-scoring-qualification-v1', 'status': 'qualified',
            'tasks': {'D1.3': {'scope': 'released_reference_agreement', 'category_policy_sha256': 'a' * 64,
                               'case_files': {}, 'checks': _checks()},
                      'D1.5': {'scope': 'synthetic_observed_surface_and_novel_view',
                               'category_policy_sha256': 'b' * 64, 'case_files': {}, 'checks': _checks()}}}
    data.update(top)
    return {'sha256': 'd' * 64, 'data': data}


def _raw(task_id, status='withheld_pending_qualification', score=26.22400247370974):
    native = ({'ready': True, 'blockers': [], 'case_digest': 'x'} if task_id == 'D1.3' else
              {'ready': False, 'score_ready': False, 'blockers': ['stale_qualification'], 'fingerprint': {}})
    return {'task_id': task_id, 'status': 'evaluated_engineering', 'primary_score': None,
            'primary_score_status': status, 'candidate_primary_score': score, 'qualification': native,
            'category_scoring': {'categories': {'G': {'contribution_points': 10.0},
                                                'A': {'contribution_points': 16.22400247370974}}}}


class D1NativeCategoryQualificationTests(unittest.TestCase):
    """A withheld D1.3/D1.5 score becomes available_category_qualified when
    the release's scientific-qualification.json fully qualifies the task; the score never changes."""

    def _assemble(self, task_id, raw, decoded='evaluated', **kw):
        from unittest import mock
        with mock.patch.object(d1_native.d1h, 'decode_report',
                               lambda t, r, cleanup_confirmed: {'status': decoded, 'score': 26.2}):
            return d1_native.assemble(task_id, raw, cleanup_confirmed=True, **kw)

    def _today(self, task_id, raw):
        return self._assemble(task_id, raw)

    def test_d13_qualified(self):
        raw = _raw('D1.3')
        out = self._assemble('D1.3', raw, category_qualification=_qualification())
        today = self._today('D1.3', raw)
        self.assertEqual(out['score_status'], 'available_category_qualified')
        self.assertEqual({k: v for k, v in out.items() if k not in ('score_status', 'score_status_basis')},
                         {k: v for k, v in today.items() if k != 'score_status'})
        self.assertEqual(out['score'], 26.22400247370974)
        self.assertEqual(out['score_status_basis'], {
            'qualification_file': 'scientific-qualification.json',
            'qualification_version': 'c1-scoped-scoring-qualification-v1', 'qualification_sha256': 'd' * 64,
            'qualification_status': 'qualified', 'task_scope': 'released_reference_agreement',
            'category_policy_sha256': 'a' * 64, 'native_status': 'withheld_pending_qualification',
            'native_qualification': {'ready': True, 'blockers': []},
            'decision': 'the release category-scorer qualification is authoritative'})

    def test_d15_qualified_with_stale_native_receipt(self):
        raw = _raw('D1.5', score=13.744872726577727)
        out = self._assemble('D1.5', raw, category_qualification=_qualification())
        basis = out['score_status_basis']
        self.assertEqual(out['score_status'], 'available_category_qualified')
        self.assertEqual(out['score'], 13.744872726577727)
        self.assertEqual(basis['task_scope'], 'synthetic_observed_surface_and_novel_view')
        self.assertEqual(basis['category_policy_sha256'], 'b' * 64)
        self.assertEqual(basis['native_qualification'],
                         {'ready': False, 'score_ready': False, 'blockers': ['stale_qualification']})
        self.assertEqual(basis['accepted_native_blockers'], ['stale_qualification'])
        self.assertEqual(basis['decision'], 'the release category-scorer qualification '
                                            'is authoritative; the stale native qualification receipt is accepted '
                                            'knowingly')

    def test_without_argument_is_todays_result(self):
        for tid in ('D1.3', 'D1.5'):
            out = self._assemble(tid, _raw(tid))
            self.assertEqual(out, {'status': 'evaluated', 'decoded_score': 26.2, 'score': 26.22400247370974,
                                   'score_status': 'withheld_pending_qualification',
                                   'categories': {'G': 10.0, 'A': 16.22400247370974}})
            self.assertEqual(self._assemble(tid, _raw(tid), category_qualification=None), out)

    def test_not_qualified_keeps_withheld(self):
        def no_task():
            q = _qualification()
            del q['data']['tasks']['D1.3']
            return q

        def failing():
            q = _qualification()
            q['data']['tasks']['D1.3']['checks'] = _checks(passed=False)
            return q

        def edit(**entry):
            q = _qualification()
            q['data']['tasks']['D1.3'].update(entry)
            return q
        bad = [no_task(), failing(), _qualification(status='engineering'), _qualification(status=None),
               _qualification(tasks=[]), _qualification(version=''), edit(checks={}), edit(checks=[]),
               edit(checks={'x': {'passed': 'true'}}), edit(checks={'x': True}), edit(scope=None),
               edit(category_policy_sha256=3), {'sha256': None, 'data': _qualification()['data']},
               {'sha256': 'd' * 64, 'data': []}, {}, [], 'qualified']
        today = self._today('D1.3', _raw('D1.3'))
        for q in bad:
            with self.subTest(q=str(q)[:80]):
                self.assertEqual(self._assemble('D1.3', _raw('D1.3'), category_qualification=q), today)

    def test_unaccepted_native_blocker_keeps_withheld(self):
        raw = _raw('D1.3')
        raw['qualification']['blockers'] = ['stale_qualification']      # accepted for D1.5 only
        self.assertEqual(self._assemble('D1.3', raw, category_qualification=_qualification()),
                         self._today('D1.3', raw))
        raw = _raw('D1.5')
        raw['qualification']['blockers'] = ['stale_qualification', 'other']
        self.assertEqual(self._assemble('D1.5', raw, category_qualification=_qualification()),
                         self._today('D1.5', raw))

    def test_available_and_invalid_unchanged(self):
        q = _qualification()
        for status in ('available', 'engineering'):
            raw = _raw('D1.3', status=status)
            out = self._assemble('D1.3', raw, category_qualification=q)
            self.assertEqual(out, self._today('D1.3', raw))
            self.assertEqual(out['score_status'], status)
        raw = _raw('D1.3')
        out = self._assemble('D1.3', raw, decoded='invalid_submission', category_qualification=q)
        self.assertEqual(out, {'status': 'invalid_submission', 'decoded_score': 26.2, 'score': None,
                               'score_status': 'invalid_submission', 'categories': None})
        out = self._assemble('D1.3', raw, decoded='infrastructure_error', category_qualification=q)
        self.assertEqual((out['status'], out['score_status'], out['score']), ('infrastructure_error', None, None))

    def test_loader(self):
        import os
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as d:
            pub = Path(d)
            self.assertIsNone(d1_native.load_category_qualification(pub))            # missing
            rel = pub / 'package/release'
            rel.mkdir(parents=True)
            f = rel / 'scientific-qualification.json'
            f.write_text('{not json')
            self.assertIsNone(d1_native.load_category_qualification(pub))            # unreadable JSON
            f.write_text('[1]')
            self.assertIsNone(d1_native.load_category_qualification(pub))            # not an object
            f.write_bytes(b'{"a": "' + b'x' * d1_native.QUALIFICATION_MAX_BYTES + b'"}')
            self.assertIsNone(d1_native.load_category_qualification(pub))            # oversized
            f.unlink()
            f.mkdir()
            self.assertIsNone(d1_native.load_category_qualification(pub))            # not a file
            f.rmdir()
            body = json.dumps(_qualification()['data']).encode()
            f.write_bytes(body)
            import hashlib
            got = d1_native.load_category_qualification(pub)
            self.assertEqual(got, {'sha256': hashlib.sha256(body).hexdigest(), 'data': _qualification()['data']})

    def test_real_release_files(self):
        for tid in ('D1.3', 'D1.5'):
            if not _available(tid):
                self.skipTest(f'{tid} package missing')
            q = d1_native.load_category_qualification(d1_native.ROWS[tid].published)
            self.assertIsNotNone(q)
            self.assertEqual(q['data']['version'], 'c1-scoped-scoring-qualification-v1')
            self.assertIsNotNone(d1_native._qualified_entry(tid, q))


if __name__ == '__main__':
    unittest.main()
