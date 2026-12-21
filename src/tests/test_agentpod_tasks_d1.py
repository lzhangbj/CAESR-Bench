"""Model-free tests of the D1 task family file; no cluster."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from caesrbench.agentpod.tasks import d1, registry
from caesrbench.agentpod.tasks.spec import sha256_file

C = d1.CACHE
TASKS = ('D1.1', 'D1.2', 'D1.4')
OLD = {   # old accepted submission, old post invocations (prep report c1-prep-d1a)
    'D1.1': ('d11-mcp-timeout-r7-training-agent-v1/config/run/accepted/artifact',
             'd11-output-dir-r8-training-post-v1/run/trials/artifact/verifier/artifact/invocations.json'),
    'D1.2': ('d12-runtime-r8-training-agent-v1/config/run/accepted/artifact',
             'd12-runtime-r8-training-agent-v1/config/run/trials/development/verifier/artifact/invocations.json'),
    'D1.4': ('d14-stdout-r10-training-agent-v3/config/run/accepted/artifact',
             'd14-exitrace-r11-training-post-v1/run/trials/artifact/verifier/artifact/invocations.json'),
}
HAVE = all(r.published.is_dir() for r in d1.ROWS.values()) and all((C / a).is_dir() for a, _ in OLD.values())


def _tmp():
    return tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))


def _old_guest(task, stage):
    """{guest path: sha256} of the old static inputs of ``stage`` (from invocations.json)."""
    rows = json.loads((C / OLD[task][1]).read_text())['rows']
    row = next(r for r in rows if r['argv'][r['argv'].index('--stage') + 1] == stage)
    sha = {f['path']: f['sha256'] for f in row['inputs']}
    return {i['guest_path']: sha[i['path']] for i in row['data_plan']['inputs'] if i['source'] == 'static'}


@unittest.skipUnless(HAVE, 'D1 published packages / old submissions not present')
class D1SpecTests(unittest.TestCase):
    def test_specs_build_and_check(self):
        for t in TASKS:
            spec = registry.get_task(t)
            check = spec.check()
            self.assertTrue(check['ok'], (t, check['problems']))
            self.assertIn('/public', check['overrides'])
            self.assertIn('TASK.md', check['overrides']['/public'])
            self.assertIn('budget.json', check['overrides']['/public'])
            self.assertEqual(spec.instruction_paths, [d1.OVERRIDES / t / 'TASK.md'])
            self.assertEqual(spec.dev_resources.memory, '32Gi')
            self.assertEqual(spec.dev_resources.gpu, 1)
            targets = {m.target for m in spec.materials}
            self.assertEqual('/stage/models' in targets, t == 'D1.4')
            self.assertEqual(spec.runtime_note.endswith('/stage/models.'), t == 'D1.4')
            self.assertIn('stages/development/warmup_blender.py', str(spec.warmup_files['warmup_blender.py']))

    def test_prepare_launcher_and_smplx(self):
        for t in TASKS:
            spec = registry.get_task(t)
            with _tmp() as d:
                extra = spec.prepare_materials(Path(d))
                by = {m.target: m for m in extra}
                self.assertEqual((Path(d) / 'bin/caesrbench-scene').is_file(), t == 'D1.1')
                self.assertEqual('/opt/caesrbench/runtime/bin' in by, t == 'D1.1')
                if t == 'D1.1':
                    self.assertEqual((Path(d) / 'bin/caesrbench-scene').read_text(), d1.SCENE_LAUNCHER[1])
                self.assertEqual('/stage/model-licenses' in by, t == 'D1.4')
                if t == 'D1.4':
                    lic = by['/stage/model-licenses']
                    self.assertEqual(sorted(lic.manifest), ['manifest.json', 'model_license.txt',
                                                            'reference/smplx-0.1.28-LICENSE'])
                    self.assertEqual(lic.check(), [])
                    models = next(m for m in spec.materials if m.target == '/stage/models')
                    self.assertEqual(sorted(models.manifest), ['SMPLX_FEMALE.npz', 'SMPLX_MALE.npz',
                                                               'SMPLX_NEUTRAL.npz'])
                    # same identities as control/static-config.json binding.runtime_files
                    cfg = json.loads((C / 'd14-exitrace-r11-prepare-v1/control/static-config.json').read_text())
                    bound = {f['path'].rsplit('/', 1)[-1]: f['sha256'] for f in cfg['binding']['runtime_files']
                             if '/smplx/' in f['path']}
                    for name, sha in {**models.manifest, **lic.manifest}.items():
                        self.assertEqual(bound[name.rsplit('/', 1)[-1]], sha)

    def test_validate_old_accepted_and_empty(self):
        for t in TASKS:
            spec = registry.get_task(t)
            ok, reason = spec.validate(C / OLD[t][0])
            self.assertTrue(ok, (t, reason))
            with _tmp() as d:
                ok, reason = spec.validate(Path(d))
                self.assertFalse(ok)
                self.assertIn('required', reason)

    def test_stage_list(self):
        for t in TASKS:
            ev = registry.get_task(t).evaluation
            with _tmp() as d:
                run = Path(d) / 'run'
                build, judge = ev.stages(C / OLD[t][0], run)
                self.assertEqual([build.name, judge.name], ['build', 'judge'])
                self.assertEqual((build.seconds, judge.seconds), (300, 1200))
                self.assertEqual((build.output_root, build.outputs), ('/work', ['results/']))
                self.assertEqual((judge.output_root, judge.outputs), ('/work/results', ['report.json']))
                self.assertEqual(judge.output_suffixes, ('.json',))
                for st in (build, judge):
                    self.assertEqual((st.resources.cpu, st.resources.memory, st.resources.gpu), ('4', '32Gi', 1))
                    self.assertTrue(st.warmup_argv)
                    self.assertIn(f'post-runtime/stages/{"build" if st is build else "judge_score"}/',
                                  str(st.warmup_files['warmup_blender.py']))
                # judge takes build's output at /stage/capture
                cap = next(m for m in judge.materials if m.target == '/stage/capture')
                self.assertEqual(Path(cap.sources[0].path), ev.build_output(run))
                self.assertEqual(ev.build_output(run), run / 'build/outputs' / build.name / 'results')
                # no private data in build (source paths and the old package paths)
                for m in build.materials:
                    for s in m.sources:
                        self.assertFalse('/private' in str(s.path) or 'private_data' in str(s.path), (t, s.path))
                for g, p in d1.stage_sources(t, 'build').items():
                    if 'private' in p:
                        self.assertTrue(t == 'D1.4' and '/smplx/' in p, (t, g, p))
                self.assertFalse(any(m.target == '/stage/private' for m in build.materials))
                self.assertTrue(any(m.target == '/stage/private' for m in judge.materials))
                self.assertTrue(any(m.target == '/stage/submission' for m in build.materials))
                self.assertFalse(any(m.target == '/stage/submission' for m in judge.materials))
                self.assertEqual('--accepted-body-sha256' in judge.argv[-1], t == 'D1.4')
                if t == 'D1.4':
                    self.assertIn(sha256_file(C / OLD[t][0] / 'bodies.json'), judge.argv[-1])
                # exactly the old guest file set and bytes, plus the context file
                for st, old_stage in ((build, 'build'), (judge, 'judge_score')):
                    got = {}
                    for m in st.materials:
                        if m.target in d1.GUEST_ROOTS:
                            got.update({f'{m.target}/{rel}': sha for rel, sha in m.manifest.items()})
                            self.assertEqual(m.check(), [])
                    ctx = got.pop('/stage/runtime/d1-context.json')
                    self.assertEqual(got, _old_guest(t, old_stage), (t, old_stage))
                    path = next(m for m in st.materials if m.target == '/stage/runtime').sources[0].path
                    data = json.loads((Path(path) / 'd1-context.json').read_bytes())
                    self.assertEqual(sha256_file(Path(path) / 'd1-context.json'), ctx)
                    self.assertEqual(data['stage_id'], old_stage)
                    self.assertEqual(data['task_id'], t)
                    self.assertEqual(data['predecessor_statuses'], {} if st is build else {'build': 'completed'})

    def test_decode_old_report(self):
        rep = json.loads((C / 'd12-runtime-r8-training-agent-v1/config/run/trials/development/verifier/'
                          'artifact/selected_scene/judge_score/outputs/report.json').read_text())
        out = d1.decode_report('D1.2', rep, cleanup_confirmed=True)
        self.assertEqual(out['status'], 'evaluated')
        self.assertAlmostEqual(out['score'], 54.06935059499036)
        self.assertEqual(d1.decode_report('D1.2', rep, cleanup_confirmed=False)['status'], 'infrastructure_error')
        self.assertEqual(d1.decode_report('D1.2', {'status': 'invalid_submission'}, cleanup_confirmed=True),
                         {'status': 'invalid_submission', 'score': None})


LINK_ERROR = "ValueError: results/: links or special files in the output: ['./capture.json']"


def _stage_res(name, *, ok, outputs=None, error=None):
    """A ``run_stages`` overview of one stage (command exited 0)."""
    rec = {'ok': ok, 'pod': f'p-{name}', 'uid': f'u-{name}', 'cleanup': True,
           'warmup': {'exit_code': 0, 'seconds': 1.0},
           'run': {'exit_code': 0, 'timed_out': False, 'seconds': 2.0}}
    if ok:
        rec['copied'], rec['outputs'] = {}, {}
    res = {'ok': ok, 'cleanup_all_gone': True, 'stages': {name: rec}, 'outputs': outputs or {},
           'seconds_used': 2.0}
    if error:
        res.update(error=error, reason=None)
    return res


@unittest.skipUnless(HAVE, 'D1 published packages / old submissions not present')
class D1OutputRejectedTests(unittest.TestCase):
    """c1-inv2: rejected outputs of the untrusted build -> invalid_submission; of the trusted
    judge -> harness error."""

    def _evaluate(self, results):
        import asyncio
        from unittest import mock
        ev = registry.get_task('D1.2').evaluation
        calls = []

        async def fake(stages, run_dir, **kw):
            calls.append(Path(run_dir).name)
            res = results.pop(0)
            if isinstance(res, dict) and 'judge_report' in res:   # judge ok with this report
                out = Path(run_dir) / 'out'
                out.mkdir(parents=True)
                (out / 'report.json').write_text(json.dumps(res['judge_report']))
                return _stage_res('judge', ok=True, outputs={'judge': str(out)})
            if res is None:            # build ok: lay out its validated output
                out = ev.build_output(run_dir.parent)
                out.mkdir(parents=True)
                (out / 'capture.json').write_text('{}')
                res = _stage_res('build', ok=True, outputs={'build': str(out.parent)})
            return res
        with _tmp() as d, mock.patch('caesrbench.agentpod.evaluate_common.run_stages', fake), \
                mock.patch.object(type(ev), 'stages', return_value=[mock.Mock(), mock.Mock()]):
            out = asyncio.run(ev.evaluate(C / OLD['D1.2'][0], Path(d) / 'run', order_id='t'))
            case = (Path(d) / 'run/case_report.json')
            case = json.loads(case.read_text()) if case.is_file() else None
        return out, case, calls

    def test_untrusted_build_link(self):
        out, case, calls = self._evaluate([_stage_res('build', ok=False, error=LINK_ERROR)])
        self.assertEqual(calls, ['build'])                       # judge never started
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['status'], out['score']), ('invalid_submission', None))
        term = case['raw_report']['controller_terminal']
        self.assertEqual((term['reason'], term['stage_id']), ('untrusted_stage_output_rejected', 'build'))
        self.assertIn('capture.json', term['detail'])
        self.assertEqual(out['controller_terminal'], term)

    def test_untrusted_build_without_capture(self):
        ok_without = _stage_res('build', ok=True, outputs={'build': '/nonexistent'})
        out, case, calls = self._evaluate([ok_without])
        self.assertEqual(calls, ['build'])
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual(out['status'], 'invalid_submission')
        self.assertIn('expected_file_missing', case['raw_report']['controller_terminal']['detail'])

    def test_trusted_judge_link_is_error(self):
        err = "ValueError: report.json: links or special files in the output: ['report.json']"
        out, case, calls = self._evaluate([None, _stage_res('judge', ok=False, error=err)])
        self.assertEqual(calls, ['build', 'judge'])
        self.assertFalse(out['ok'])
        self.assertIn('judge stage failed', out['error'])
        self.assertIsNone(case)
        self.assertEqual((out['status'], out['invalid_stage']), ('error', None))
        self.assertTrue(out['reason'].startswith('harness_error: RuntimeError: judge stage failed'), out['reason'])

    # c1-fix3: uniform status / reason / invalid_stage in run.json
    def test_outcome_evaluated(self):
        rep = json.loads((C / 'd12-runtime-r8-training-agent-v1/config/run/trials/development/verifier/'
                          'artifact/selected_scene/judge_score/outputs/report.json').read_text())
        out, case, calls = self._evaluate([None, {'judge_report': rep}])
        self.assertEqual(calls, ['build', 'judge'])
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['status'], out['reason'], out['invalid_stage']), ('evaluated', None, None))
        self.assertAlmostEqual(out['score'], 54.06935059499036)

    def test_outcome_output_rejected(self):
        out, case, calls = self._evaluate([_stage_res('build', ok=False, error=LINK_ERROR)])
        self.assertEqual((out['status'], out['invalid_stage']), ('invalid_submission', 'build'))
        self.assertTrue(out['reason'].startswith('untrusted_stage_output_rejected: build: links_in_output:'))

    def test_outcome_build_command_failed(self):
        res = _stage_res('build', ok=False, error='RuntimeError: stage build exited 2')
        rec = res['stages']['build']
        rec['reason'] = 'command_failed'
        rec['run'].update(exit_code=2, stderr_tail='Traceback (most recent call last):\n  File "x"\n'
                          'ValueError: Unhide collections\n\nBlender quit\n', stdout_tail='')
        out, case, calls = self._evaluate([res])
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['status'], out['invalid_stage']), ('invalid_submission', 'build'))
        self.assertEqual(out['reason'],
                         'stage_command_failed: build: exit 2, last log line: ValueError: Unhide collections')
        self.assertEqual(case['raw_report']['controller_terminal']['reason'], 'build_candidate_failed')

    def test_outcome_validation_rejected(self):
        import asyncio
        ev = registry.get_task('D1.2').evaluation
        with _tmp() as d:
            (Path(d) / 'empty').mkdir()
            out = asyncio.run(ev.evaluate(Path(d) / 'empty', Path(d) / 'run', order_id='t'))
        self.assertTrue(out['ok'])
        self.assertEqual((out['status'], out['invalid_stage']), ('invalid_submission', 'host'))
        self.assertTrue(out['reason'].startswith('validation_rejected: host: '), out['reason'])


D14_REPORT = {'task_id': 'D1.4', 'status': 'evaluated_engineering',
              'category_scoring': {'task_id': 'D1.4', 'report_schema': 'c1-score-only-v1', 'complete': True,
                                   'coverage_complete': True, 'artifact_valid': True, 'missing_leaves': [],
                                   'evaluation_status': 'evaluated', 'score': 42.0}}
SWITCHES = (d1.PERSON_PATCH_ENV, d1.REJUDGE_BUILD_ENV, d1.REJUDGE_BODY_ENV)


def _tree_state(root):
    return {p.relative_to(root).as_posix(): (sha256_file(p), os.stat(p).st_ino)
            for p in sorted(Path(root).rglob('*')) if p.is_file()}


@unittest.skipUnless(HAVE, 'D1 published packages / old submissions not present')
class D14SwitchTests(unittest.TestCase):
    """WB_C1_D14_PERSON_PATCH (judge runtime code patch) and WB_C1_REJUDGE_BUILD (judge-only)."""

    def setUp(self):
        from unittest import mock
        self.env = mock.patch.dict(os.environ, {})
        self.env.start()
        for k in SWITCHES:
            os.environ.pop(k, None)
        self.addCleanup(self.env.stop)
        self.td = _tmp()
        self.tmp = Path(self.td.name)
        self.addCleanup(self.td.cleanup)

    # ------------------------------------------------------------------ helpers
    def _evaluate(self, task='D1.4', submission=None, env=None, judge_report=None, run_name='run'):
        """evaluate() with a fake run_stages: build lays out a capture, judge returns
        ``judge_report``. Returns (overview or exception, calls, stages seen, run dir)."""
        import asyncio
        from unittest import mock
        from caesrbench.agentpod.tasks import registry
        ev = registry.get_task(task).evaluation
        calls, seen = [], {}

        async def fake(stages, run_dir, **kw):
            st = stages[0]
            calls.append(st.name)
            seen[st.name] = st
            if st.name == 'build':
                out = ev.build_output(Path(run_dir).parent)
                out.mkdir(parents=True)
                (out / 'capture.json').write_text('{}')
                return _stage_res('build', ok=True, outputs={'build': str(out.parent)})
            out = Path(run_dir) / 'out'
            out.mkdir(parents=True)
            (out / 'report.json').write_text(json.dumps(judge_report or D14_REPORT))
            return _stage_res('judge', ok=True, outputs={'judge': str(out)})
        os.environ.update(env or {})
        run = self.tmp / run_name
        try:
            with mock.patch('caesrbench.agentpod.evaluate_common.run_stages', fake):
                result = asyncio.run(ev.evaluate(submission or C / OLD[task][0], run, order_id='t'))
        except ValueError as exc:
            result = exc
        finally:
            for k in SWITCHES:
                os.environ.pop(k, None)
        return result, calls, seen, run

    @staticmethod
    def _runtime(stage):
        return next(m for m in stage.materials if m.target == '/stage/runtime')

    def _original(self, name='orig', *, body='b' * 64):
        """A fake earlier evaluation E with a recorded, successful build output."""
        from caesrbench.agentpod.evaluate_common import check_output_files
        e = self.tmp / name
        res = e / 'build/outputs/build/results'
        res.mkdir(parents=True)
        (res / 'capture.json').write_text(json.dumps({'meshes': []}))
        (res / 'texture_x.png').write_bytes(b'\x89PNG\r\n\x1a\n' + b'0' * 32)
        outputs = check_output_files(res.parent, suffixes=('.json', '.png'), max_bytes=1 << 30)
        (e / 'build/stages.json').write_text(json.dumps({'ok': True, 'stages': {'build': {
            'ok': True, 'outputs': outputs}}}))
        (e / 'inputs.json').write_text(json.dumps({'published': str(d1.ROWS['D1.4'].published),
                                                   'submission_sha256': {'bodies.json': body}}))
        (e / 'judge').mkdir()
        (e / 'judge/stages.json').write_text(json.dumps({'stages': {'judge': {'run': {
            'command': f"sh -c '... --stage judge_score --accepted-body-sha256 {body}'"}}}}))
        return e, res

    def _rejudge_env(self, res, body='b' * 64):
        return {d1.REJUDGE_BUILD_ENV: str(res), d1.REJUDGE_BODY_ENV: body}

    # ------------------------------------------------------------------ person patch
    def test_switch_absent(self):
        ev = registry.get_task('D1.4').evaluation
        self.assertEqual(ev.switches(self.tmp / 'r', environ={}), {'person_patch': None, 'rejudge': None})
        self.assertEqual(ev.switches(self.tmp / 'r', environ={k: '' for k in SWITCHES}),
                         {'person_patch': None, 'rejudge': None})
        out, calls, seen, run = self._evaluate()
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual(calls, ['build', 'judge'])
        self.assertFalse({'judge_patch', 'rejudge'} & set(out))
        from caesrbench.agentpod.tasks import c1_d14_person_patch as pp
        frozen = {e['file']: e['frozen_sha256'] for e in pp.load_patch()['files']}
        manifest = self._runtime(seen['judge']).manifest
        for rel, s in frozen.items():
            self.assertEqual(manifest[rel], s)

    def test_patch_switch_on(self):
        from caesrbench.agentpod.tasks import c1_d14_person_patch as pp
        self.assertEqual(sorted(pp.PATCHES), ['d14-person-geometry-v1', 'd14-person-geometry-v2'])
        for name in sorted(pp.PATCHES):
            with self.subTest(name):
                self._patch_switch_on(name)

    def _patch_switch_on(self, name):
        from caesrbench.agentpod.tasks import c1_d14_person_patch as pp
        patch = pp.load_patch(name=name)
        self.assertEqual(patch['name'], name)
        out, calls, seen, run = self._evaluate(env={d1.PERSON_PATCH_ENV: name}, run_name='run-' + name)
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['status'], out['score']), ('evaluated', 42.0))
        self.assertEqual(calls, ['build', 'judge'])
        rec = json.loads((run / 'run.json').read_text())['judge_patch']
        self.assertEqual(rec['name'], patch['name'])
        self.assertEqual(rec['sha256'], patch['sha256'])
        self.assertEqual(rec['files'], [dict(file=e['file'], frozen_sha256=e['frozen_sha256'],
                                             patched_sha256=e['patched_sha256']) for e in patch['files']])
        judge_rt, build_rt = self._runtime(seen['judge']), self._runtime(seen['build'])
        self.assertEqual(judge_rt.check(), [])
        for e in patch['files']:
            self.assertEqual(judge_rt.manifest[e['file']], e['patched_sha256'])
            self.assertEqual(sha256_file(Path(judge_rt.sources[0].path) / e['file']), e['patched_sha256'])
            if e['file'] in build_rt.manifest:     # the build runtime is never patched
                self.assertEqual(build_rt.manifest[e['file']], e['frozen_sha256'])
                self.assertEqual(sha256_file(Path(build_rt.sources[0].path) / e['file']), e['frozen_sha256'])
        # the list actually used is reported (v2 also patches judge.py; v1 does not)
        self.assertEqual('caesrbench/tasks/d1_common/judge.py' in {f['file'] for f in rec['files']},
                         name == 'd14-person-geometry-v2')
        # the frozen release behind the hard links is intact
        self.assertEqual(len(pp.verify_frozen(d1.ROWS['D1.4'].published, patch)), len(patch['files']))
        # every other judge runtime file is unchanged
        unpatched = {e['file'] for e in patch['files']} | {d1.CONTEXT}
        old = _old_guest('D1.4', 'judge_score')
        for rel, s in judge_rt.manifest.items():
            if rel not in unpatched:
                self.assertEqual(old['/stage/runtime/' + rel], s, rel)

    def test_patch_switch_refused(self):
        for task, name in (('D1.4', 'd14-person-geometry-v0'), ('D1.4', 'd14-person-geometry-v3'),
                           ('D1.2', 'd14-person-geometry-v1'), ('D1.2', 'd14-person-geometry-v2')):
            out, calls, seen, run = self._evaluate(task=task, env={d1.PERSON_PATCH_ENV: name})
            self.assertIsInstance(out, ValueError, (task, name))
            self.assertEqual(calls, [])
            self.assertFalse(run.exists())

    # ------------------------------------------------------------------ rejudge
    def test_rejudge(self):
        e, res = self._original()
        before = _tree_state(e)
        out, calls, seen, run = self._evaluate(submission=self.tmp / 'nonexistent', env=self._rejudge_env(res))
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual(calls, ['judge'])                         # build stage not run
        self.assertEqual((out['status'], out['score']), ('evaluated', 42.0))
        self.assertEqual(out['rejudge'], {'build_results': str(res), 'original_eval_dir': str(e), 'files_verified': 2})
        self.assertNotIn('judge_patch', out)
        judge = seen['judge']
        cap = next(m for m in judge.materials if m.target == '/stage/capture')
        self.assertEqual(Path(cap.sources[0].path), res)
        self.assertIn('--accepted-body-sha256 ' + 'b' * 64, judge.argv[-1])
        self.assertEqual(json.loads((run / 'run.json').read_text())['rejudge']['files_verified'], 2)
        inputs = json.loads((run / 'inputs.json').read_text())
        self.assertEqual((inputs['mode'], inputs['original_eval_dir']), ('rejudge', str(e)))
        for f in ('case_report.json', 'report.json'):
            self.assertTrue((run / f).is_file(), f)
        self.assertEqual(_tree_state(e), before)                   # original evaluation untouched
        self.assertEqual(out['judge_seconds'], 2.0)

    def test_rejudge_with_patch(self):
        from caesrbench.agentpod.tasks import c1_d14_person_patch as pp
        for name in sorted(pp.PATCHES):
            with self.subTest(name):
                e, res = self._original('orig-' + name)
                env = dict(self._rejudge_env(res), **{d1.PERSON_PATCH_ENV: name})
                out, calls, seen, run = self._evaluate(submission=self.tmp / 'nonexistent', env=env,
                                                       run_name='run-' + name)
                self.assertTrue(out['ok'], out.get('error'))
                self.assertEqual(calls, ['judge'])
                patch = pp.load_patch(name=name)
                self.assertEqual((out['judge_patch']['name'], out['judge_patch']['sha256']), (name, patch['sha256']))
                self.assertEqual(out['rejudge']['files_verified'], 2)
                rt = self._runtime(seen['judge'])
                for entry in patch['files']:
                    self.assertEqual(rt.manifest[entry['file']], entry['patched_sha256'])

    def _refused(self, env, *, run_name='run', task='D1.4'):
        out, calls, seen, run = self._evaluate(task=task, submission=self.tmp / 'nonexistent', env=env,
                                               run_name=run_name)
        self.assertIsInstance(out, ValueError)
        self.assertEqual(calls, [])
        self.assertFalse(run.exists())
        return str(out)

    def test_rejudge_refusals(self):
        e, res = self._original()
        env = self._rejudge_env(res)
        self.assertIn('D1.4 only', self._refused(env, task='D1.2'))
        self.assertIn('together', self._refused({d1.REJUDGE_BUILD_ENV: str(res)}))
        self.assertIn('together', self._refused({d1.REJUDGE_BODY_ENV: 'b' * 64}))
        self.assertIn('absolute', self._refused(dict(env, **{d1.REJUDGE_BUILD_ENV: 'rel/results'})))
        self.assertIn('differs from the original', self._refused(self._rejudge_env(res, 'c' * 64)))
        self.assertIn('sha256 hex', self._refused(self._rejudge_env(res, 'xyz')))
        self.assertIn('lies in the original', self._refused(env, run_name='orig/rerun'))
        # symlinked directory (and a symlinked parent component)
        link = self.tmp / 'link-results'
        link.symlink_to(res)
        self.assertIn('symlink', self._refused(dict(env, **{d1.REJUDGE_BUILD_ENV: str(link)})))
        elink = self.tmp / 'link-eval'
        elink.symlink_to(e)
        self.assertIn('symlinked', self._refused(dict(env, **{
            d1.REJUDGE_BUILD_ENV: str(elink / 'build/outputs/build/results')})))
        # not the build_output layout
        other = self.tmp / 'x/y/z/results'
        other.mkdir(parents=True)
        self.assertIn('build/outputs/build/results', self._refused(dict(env, **{d1.REJUDGE_BUILD_ENV: str(other)})))

    def test_rejudge_hash_mismatch(self):
        e, res = self._original()
        (res / 'texture_x.png').write_bytes(b'\x89PNG\r\n\x1a\n' + b'1' * 32)
        self.assertIn('differ from the outputs recorded', self._refused(self._rejudge_env(res)))
        e2, res2 = self._original('orig2')
        (res2 / 'extra.json').write_text('{}')
        self.assertIn('extra.json', self._refused(self._rejudge_env(res2)))

    def test_rejudge_missing_records(self):
        e, res = self._original()
        (e / 'build/stages.json').unlink()
        self.assertIn('missing', self._refused(self._rejudge_env(res)))
        e2, res2 = self._original('orig2')
        (e2 / 'inputs.json').unlink()
        (e2 / 'judge/stages.json').unlink()
        self.assertIn('no recorded accepted bodies.json hash', self._refused(self._rejudge_env(res2)))
        e3, res3 = self._original('orig3')
        rec = json.loads((e3 / 'build/stages.json').read_text())
        rec['stages']['build']['ok'] = False
        (e3 / 'build/stages.json').write_text(json.dumps(rec))
        self.assertIn('no successful build', self._refused(self._rejudge_env(res3)))
        e4, res4 = self._original('orig4')
        (res4 / 'capture.json').unlink()
        rec = json.loads((e4 / 'build/stages.json').read_text())
        del rec['stages']['build']['outputs']['results/capture.json']
        (e4 / 'build/stages.json').write_text(json.dumps(rec))
        self.assertIn('expected_file_missing', self._refused(self._rejudge_env(res4)))


if __name__ == '__main__':
    unittest.main()
