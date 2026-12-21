"""D6.4 task file: model-free, no cluster. Skips when the C2 sources are not on this host."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from caesrbench.agentpod import evaluate_c2
from caesrbench.agentpod.instruction import instruction_for
from caesrbench.agentpod.tasks import d6

TASK = evaluate_c2.TASKS['D6.4']
HAVE_SOURCES = TASK.path('static_input').is_file() and TASK.path('accepted').is_dir()
REPLACED = ('Use get_time; retries never reset the clock.',
            'The trusted controller provides the fixed deadline and elapsed 20/40/50-minute notices.',
            'Use inspect_task, run_demo, check_submission, check_output, get_time and explicit submit.',
            'terminal/run_demo can request timeout_seconds',
            'native inspect_image')


def _tmp():
    return tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))


@unittest.skipUnless(HAVE_SOURCES, 'D6.4 sources not on this host')
class D64SpecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = d6.d64()

    def test_builds(self):
        s = self.spec
        self.assertEqual(s.task_id, 'D6.4')
        self.assertEqual([m.target for m in s.materials], ['/opt/python', '/opt/lib', '/opt/share', '/public'])
        self.assertEqual(s.dev_resources.gpu, 1)
        self.assertEqual((s.dev_resources.cpu, s.dev_resources.memory, s.dev_resources.workspace),
                         ('16', '32768Mi', '65536Mi'))
        self.assertEqual(s.dev_seconds, 3600)
        self.assertIsNotNone(s.evaluation)

    def test_env_has_no_runtime_library_settings(self):
        for k in ('LD_LIBRARY_PATH', 'PYTHONHOME', 'PYTHONPATH'):
            self.assertNotIn(k, self.spec.env)
            self.assertNotIn(k, self.spec.dev_resources.container_env)
        path = self.spec.env['PATH'].split(':')
        self.assertLess(path.index(d6.RUNTIME_BIN), path.index('/usr/bin'))
        self.assertLess(path.index('/public'), path.index('/usr/bin'))

    def test_launcher_bytes(self):
        with _tmp() as t:
            [m] = self.spec.prepare_materials(Path(t))
            self.assertEqual(m.target, d6.RUNTIME_BIN)
            b = Path(t) / 'runtime-bin'
            self.assertEqual(sorted(os.listdir(b)), ['ordinary-exec', 'python', 'python3', 'wb-entry-check.py'])
            want = evaluate_c2.launcher_script('D6.4', TASK.path('runtime') / 'rootfs', 16)
            self.assertEqual((b / 'ordinary-exec').read_text(), want)
            self.assertIn('LD_LIBRARY_PATH=', want)
            for n in ('python3', 'python'):
                self.assertEqual((b / n).read_bytes(),
                                 b'#!/bin/sh\nexec /opt/caesrbench/runtime/bin/ordinary-exec /opt/python/bin/python "$@"\n')
                self.assertTrue(os.access(b / n, os.X_OK))

    def test_overrides_and_instruction(self):
        public = [m for m in self.spec.materials if m.target == '/public'][0]
        self.assertEqual(sorted(public.overrides), sorted(d6.OVERRIDE_FILES))
        for rel, src in public.overrides.items():
            self.assertTrue(Path(src).is_file(), rel)
            self.assertEqual(Path(src), d6.OVERRIDES / rel)
        self.assertEqual(self.spec.instruction_paths, [d6.OVERRIDES / 'TASK.md'])
        text = instruction_for(self.spec, 3600, 600)
        for s in REPLACED:
            self.assertNotIn(s, text)
        self.assertIn('Run `caesrbench-time` to see the deadline; nothing resets the clock.', text)
        self.assertIn('one reminder line appears about 10 minutes before it', text)
        for n in ('TASK.md', 'DEVELOPMENT.md', 'SDK.md'):
            body = (d6.OVERRIDES / n).read_text()
            for s in REPLACED:
                self.assertNotIn(s, body, n)
        budget = json.loads((d6.OVERRIDES / 'budget.json').read_text())
        base = json.loads((TASK.path('package') / 'harbor_public/D6.4/budget.json').read_text())
        self.assertIsNone(budget['reminder_interval_seconds'])
        self.assertEqual(budget['finalization_warning_seconds'], 600)
        changed = {k for k in base if base[k] != budget.get(k)}
        self.assertEqual(changed, {'agent_time_policy', 'reminder_interval_seconds'})
        self.assertEqual(set(budget), set(base))

    def test_demo_readme_override_both_stages(self):
        """demos/README.txt differs from the frozen file only in the phrase naming
        the reference engine; development and every execution row receive the same override bytes; no
        other pin of any row changes; the judge rows are untouched."""
        import hashlib
        rel = 'demos/README.txt'
        base_file = TASK.path('package') / 'harbor_public/D6.4' / rel
        new_file = d6.OVERRIDES / rel
        base, new = base_file.read_bytes(), new_file.read_bytes()
        self.assertEqual(base.replace(b'OpenSees3.8.0 synthetic reference', b'synthetic reference'), new)
        self.assertNotEqual(base, new)
        base_sha, new_sha = d6.EXECUTION_PUBLIC_OVERRIDES['D6.4'][rel]
        self.assertEqual(hashlib.sha256(base).hexdigest(), base_sha)
        self.assertEqual(hashlib.sha256(new).hexdigest(), new_sha)
        self.assertEqual(list(d6.EXECUTION_PUBLIC_OVERRIDES), ['D6.4'])
        self.assertEqual(list(d6.EXECUTION_PUBLIC_OVERRIDES['D6.4']), [rel])
        # development: the /public material delivers this file
        public = [m for m in self.spec.materials if m.target == '/public'][0]
        self.assertEqual(public.overrides[rel], new_file)
        self.assertEqual(public.override_record()[rel]['base_sha256'], base_sha)
        # no delivered override text names the engine
        for p in sorted(d6.OVERRIDES.rglob('*')):
            if p.is_file():
                self.assertNotIn(b'opensees', p.read_bytes().lower(), p)
        # evaluation: every execution row swaps exactly this pin; judge rows unchanged
        inv = json.loads(TASK.path('invocations').read_bytes())
        n = 0
        for row in inv['rows']:
            if row['stage_id'] != 'execution':
                self.assertEqual(d6.execution_public_overrides('D6.1', row), row)
                continue
            out = d6.execution_public_overrides('D6.4', row)
            self.assertIsNot(out, row)
            before = {f['path']: f['sha256'] for f in row['inputs']}
            after = {f['path']: f['sha256'] for f in out['inputs']}
            self.assertEqual(before.pop(f'harbor_public/D6.4/{rel}'), base_sha)
            self.assertEqual(after.pop(str(new_file)), new_sha)
            self.assertEqual(before, after)
            groups = evaluate_c2.static_groups(out)
            self.assertEqual(groups['/public'][rel], (str(new_file), new_sha))
            self.assertEqual({k: v for k, v in groups['/public'].items() if k != rel},
                             {k: v for k, v in evaluate_c2.static_groups(row)['/public'].items() if k != rel})
            self.assertEqual({k: v for k, v in out.items() if k not in ('inputs', 'data_plan')},
                             {k: v for k, v in row.items() if k not in ('inputs', 'data_plan')})
            n += 1
            if n == 1:      # the public staging helper copies the override and verifies the new pin
                with _tmp() as t:
                    one = {'/public': {rel: groups['/public'][rel]}}
                    evaluate_c2.stage_static(one, TASK.path('package'), Path(t) / 'store', Path(t) / 'dest')
                    self.assertEqual((Path(t) / 'dest/public' / rel).read_bytes(), new)
                    bad = {'/public': {rel: (str(new_file), base_sha)}}
                    with self.assertRaises(ValueError):
                        evaluate_c2.stage_static(bad, TASK.path('package'), Path(t) / 'store2', Path(t) / 'd2')
        self.assertEqual(n, len(json.loads(TASK.path('static_input').read_bytes())['binding']['case_ids']))
        # a row that does not pin the frozen base bytes is refused
        row = next(r for r in inv['rows'] if r['stage_id'] == 'execution')
        tampered = json.loads(json.dumps(row))
        next(f for f in tampered['inputs'] if f['path'].endswith(rel))['sha256'] = '0' * 64
        with self.assertRaises(ValueError):
            d6.execution_public_overrides('D6.4', tampered)

    def test_validate(self):
        with _tmp() as t:
            good = Path(t) / 'good'
            shutil.copytree(TASK.path('accepted') / 'artifact', good)
            ok, reason = self.spec.validate(good)
            self.assertTrue(ok, reason)
            nosum = Path(t) / 'nosum'
            shutil.copytree(good, nosum)
            os.chmod(nosum / 'summary.md', 0o644)
            (nosum / 'summary.md').unlink()
            ok, reason = self.spec.validate(nosum)
            self.assertFalse(ok)
            self.assertIn('summary.md', reason)
            link = Path(t) / 'link'
            shutil.copytree(good, link)
            (link / 'extra.py').symlink_to(link / 'main.py')
            ok, reason = self.spec.validate(link)
            self.assertFalse(ok)
            self.assertIn('Linked', reason)

    def test_new_submission_binding(self):
        with _tmp() as t:
            run = Path(t) / 'run'
            sub = run / 'submissions' / '02-explicit'
            shutil.copytree(TASK.path('accepted') / 'artifact', sub)
            (run / 'result.json').write_text(json.dumps({'run_id': 'x', 'submission': {
                'mode': 'explicit', 'valid': True, 'path': 'submissions/02-explicit', 'utc': 'u'}}))
            self.assertEqual(d6.accepted_run_submission(sub), sub.resolve())
            with self.assertRaises(ValueError):
                d6.accepted_run_submission(run / 'submissions')
            (run / 'submissions' / '01-explicit').mkdir()
            with self.assertRaises(ValueError):
                d6.accepted_run_submission(run / 'submissions' / '01-explicit')
            task = d6.bind_new_submission(TASK, sub, Path(t) / 'eval' / 'new-submission')
            old = json.loads((TASK.path('accepted') / 'acceptance.json').read_bytes())
            new = json.loads((task.path('accepted') / 'acceptance.json').read_bytes())
            for k in ('files', 'inventory_sha256', 'entry_metadata', 'binding_sha256', 'profile_sha256', 'limits'):
                self.assertEqual(new[k], old[k], k)
            inv = json.loads(task.path('invocations').read_bytes())
            oldinv = json.loads(TASK.path('invocations').read_bytes())
            self.assertEqual(inv['rows'], oldinv['rows'])
            self.assertEqual(inv['accepted_receipt_sha256'],
                             evaluate_c2.sha256_file(task.path('accepted') / 'acceptance.json'))
            # the unchanged host prevalidation accepts the rebound directory
            pre = evaluate_c2.prevalidate(task.path('accepted'), Path(t) / 'pre',
                                          TASK.path('package'),
                                          json.loads(TASK.path('static_input').read_bytes())['binding']['entrypoints'])
            self.assertEqual(pre['files'], {f['path']: f['sha256'] for f in old['files']})


# --------------------------------------------------------------------------- D6.1, D6.3
OLD = {'D6.3': ('T01', 73.54017547793215), 'D6.1': ('challenge_01', 4.820705957518085)}
REPLACED_C2 = (*REPLACED, 'elapsed 20/40/50-minute notices')
SMALL_D61 = ('main.py', 'params.json', 'process.py', 'submission.json', 'summary.md')


def _have(task_id):
    try:
        ev = d6.EVALUATIONS[task_id]()
        return ev.path('static_input').is_file() and ev.path('old_accepted').is_dir()
    except (OSError, KeyError, ValueError):
        return False


class _C2D6Base:
    task_id = ''

    @classmethod
    def setUpClass(cls):
        cls.spec = d6.TASKS[cls.task_id]()
        cls.ev = cls.spec.evaluation
        cls.case, cls.old_score = OLD[cls.task_id]

    def small_artifact(self, dest: Path, skip=()):
        src = self.ev.path('old_accepted') / 'artifact'
        names = SMALL_D61 if self.task_id == 'D6.1' else sorted(os.listdir(src))
        dest.mkdir(parents=True)
        for n in names:
            if n not in skip:
                shutil.copyfile(src / n, dest / n)
        return dest

    def test_builds_and_env(self):
        s = self.spec
        self.assertEqual(s.task_id, self.task_id)
        self.assertEqual(s.materials[-1].target, '/public')
        self.assertEqual(s.dev_resources.gpu, 1)
        self.assertEqual((s.dev_resources.cpu, s.dev_resources.memory, s.dev_resources.workspace),
                         ('16', '32768Mi', '65536Mi'))
        self.assertEqual(s.dev_seconds, 3600)
        for k in ('LD_LIBRARY_PATH', 'PYTHONHOME', 'PYTHONPATH'):
            self.assertNotIn(k, s.env)
            self.assertNotIn(k, s.dev_resources.container_env)
        path = s.env['PATH'].split(':')
        self.assertLess(path.index(d6.RUNTIME_BIN), path.index('/usr/bin'))

    def test_launchers(self):
        with _tmp() as t:
            [m] = self.spec.prepare_materials(Path(t))
            self.assertEqual(m.target, d6.RUNTIME_BIN)
            b = Path(t) / 'runtime-bin'
            self.assertEqual(sorted(os.listdir(b)), ['ordinary-exec', 'python', 'python3']
                             + (['wb-entry-check.py'] if self.task_id == 'D6.1' else []))     # submit-time entry hook
            execution = evaluate_c2.launcher_script(self.task_id, self.ev.path('runtime') / 'rootfs', 16)
            want = (b / 'ordinary-exec').read_text()
            self.assertEqual(want, d6.development_ordinary_exec(self.task_id, self.ev.path('runtime') / 'rootfs', 16))
            if self.task_id == 'D6.1':          # the development installer changes nothing for D6.1
                self.assertEqual(want, execution)
                self.assertIn('export PYTHONPATH=/public:/public/sdk:/opt/vendor\n', want)
            else:                               # artifact_development_transport.c2_installer D6.3 branch
                self.assertNotEqual(want, execution)
                self.assertIn('export PYTHONPATH=/public:/opt/share\n', want)
                self.assertIn('export LD_LIBRARY_PATH=/opt/blender/lib:/opt/blender-system-libs:/opt/lib:'
                              '/opt/share/lib\n', want)
            threads = '16' if self.task_id == 'D6.1' else '1'
            self.assertIn(f'OMP_NUM_THREADS={threads} ', want)
            self.assertEqual((b / 'python3').read_bytes(), d6.PYTHON_LAUNCHER)

    def test_overrides_and_instruction(self):
        public = self.spec.materials[-1]
        self.assertEqual(sorted(public.overrides), sorted(d6.OVERRIDE_FILES_BY_TASK[self.task_id]))
        odir = d6.OVERRIDES.parent / self.task_id
        for rel, src in public.overrides.items():
            self.assertEqual(Path(src), odir / rel)
            self.assertTrue(Path(src).is_file(), rel)
        self.assertEqual(self.spec.instruction_paths, [odir / 'TASK.md'])
        text = instruction_for(self.spec, 3600, 600)
        self.assertIn('Run `caesrbench-time` to see the deadline; nothing resets the clock.', text)
        for n in d6.OVERRIDE_FILES_BY_TASK[self.task_id]:
            body = (odir / n).read_text()
            for s in REPLACED_C2:
                self.assertNotIn(s, body, n)
        self.assertIn('caesrbench-submit', (odir / 'DEVELOPMENT.md').read_text())
        budget = json.loads((odir / 'budget.json').read_text())
        base = json.loads((self.ev.path('package') / f'harbor_public/{self.task_id}/budget.json').read_text())
        self.assertEqual({k for k in base if base[k] != budget.get(k)}, {'agent_time_policy', 'reminder_interval_seconds'})
        self.assertEqual(set(budget), set(base))
        self.assertEqual(budget['agent_time_policy'], 'single-10m-notice-v1')
        self.assertIsNone(budget['reminder_interval_seconds'])

    def test_validate(self):
        with _tmp() as t:
            ok, reason = self.spec.validate(self.small_artifact(Path(t) / 'good'))
            self.assertTrue(ok, reason)
            ok, reason = self.spec.validate(self.small_artifact(Path(t) / 'nosum', skip=('summary.md',)))
            self.assertFalse(ok)
            self.assertIn('summary.md', reason)
            link = self.small_artifact(Path(t) / 'link')
            (link / 'extra.py').symlink_to(link / 'params.json')
            ok, reason = self.spec.validate(link)
            self.assertFalse(ok)
            self.assertIn('Linked', reason)

    def test_plan(self):
        from caesrbench.agentpod.tasks import c2_stages
        loaded = self.ev.load()
        self.assertEqual(self.ev.cases_for(loaded), __import__('caesrbench.agentpod.evaluate_c2', fromlist=['x']).corpus_order(loaded['static_input']['binding'], loaded['invocations']))     # default: every case
        self.assertEqual(self.ev.cases_for(loaded, [self.case]), [self.case])
        rows = evaluate_c2.plan_rows(loaded['invocations'], [self.case])[self.case]
        ex, ju = rows['execution'], rows['judge']
        self.assertEqual(c2_stages.accepted_paths(ex), self.ev.submission_paths['execution'])
        self.assertIsNone(c2_stages.stage_input(ex))
        self.assertEqual(c2_stages.stage_input(ju)[:2], ('/upstream', 'execution'))
        for row in (ex, ju):
            files = c2_stages.static_files(row)
            total = sum((self.ev.path('package') / src).stat().st_size for src, _ in files.values())
            self.assertLessEqual(total, self.ev.static_max_bytes)
        self.assertEqual(self.ev.resources(loaded['static_input']['profile'], 'judge')[0].gpu, 0)
        self.assertEqual(self.ev.resources(loaded['static_input']['profile'], 'execution')[0].gpu,
                         1 if self.task_id == 'D6.1' else 0)
        # the judge config: accepted inventory from the evaluated bytes, equal to the old receipt's
        from caesrbench.agentpod.tasks.c2_d6 import accepted_literals
        from caesrbench.harbor.schema import digest
        acc = json.loads((self.ev.path('old_accepted') / 'acceptance.json').read_bytes())
        self.assertEqual(digest({f['path']: f['sha256'] for f in acc['files']}), acc['inventory_sha256'])
        judge = accepted_literals(ju, {'inventory_sha256': acc['inventory_sha256']})
        receipts = c2_stages.stage_receipts({'status': 'completed', 'capture_failures': {}})
        [cfg] = judge['data_plan']['configs']
        value = c2_stages.resolve_template(cfg['template'], receipts)
        self.assertEqual(value, {'accepted_inventory_sha256': acc['inventory_sha256'],
                                 'binding_sha256': loaded['binding_sha256'], 'case_id': self.case,
                                 'execution_status': 'completed', 'task_id': self.task_id})
        self.assertEqual(rows['judge']['data_plan']['configs'][0]['template']['value']['accepted_inventory_sha256']['type'],
                         'receipt_value')          # the recorded row is not modified

    def test_decoder_on_old_report(self):
        from caesrbench.agentpod.tasks.c2_d6 import decode
        from caesrbench.agentpod.evaluate_common import load_report
        report = load_report(self.ev.path('old_cases') / self.case / 'judge/outputs/native.json')
        out = decode(self.task_id, report, self.case, {'status': 'completed', 'capture_failures': {}})
        self.assertEqual(out['status'], 'evaluated')
        self.assertTrue(out['valid'])
        self.assertEqual(out['score_percent'], self.old_score)
        failed = decode(self.task_id, report, self.case, {'status': 'candidate_failed',
                                                         'capture_failures': {self.case: 'x'}})
        self.assertEqual(failed['status'], 'task_failed')
        self.assertTrue(all(v == 0.0 for v in failed['scores'].values()))
        with self.assertRaises(ValueError):
            decode(self.task_id, report, 'other_case', {'status': 'completed'})


@unittest.skipUnless(_have('D6.3'), 'D6.3 sources not on this host')
class D63SpecTests(_C2D6Base, unittest.TestCase):
    task_id = 'D6.3'

    def test_development_runtime_extras(self):
        mats = {m.target: m for m in self.spec.materials}
        self.assertEqual(sorted(mats), ['/opt/blender', '/opt/blender-system-libs', '/opt/lib', '/opt/python',
                                        '/opt/share', '/public'])
        self.assertEqual(len(mats['/opt/share'].sources), 2)      # post share + development share (PIL, lib)
        manifest = mats['/opt/share']._manifest_dict()
        self.assertTrue(any(k.endswith('/rootfs/opt/share/PIL/__init__.py') for k in manifest))
        self.assertTrue(any(k.endswith('/rootfs/opt/share/d43/thread_names.c') for k in manifest))
        self.assertTrue(mats['/opt/blender']._manifest_dict())
        self.assertNotIn('/opt/blender', [t for _, t, _ in self.ev.runtime_mounts['execution']])   # eval: post only
        self.assertIn('Pillow', self.spec.runtime_note)
        self.assertNotIn('not installed', self.spec.runtime_note)

    def test_prevalidation_and_execution_materials(self):
        from caesrbench.agentpod.tasks.c2_d6 import submission_receipt_values
        with _tmp() as t:
            pre = self.ev.prevalidate(self.ev.path('old_accepted') / 'artifact', Path(t) / 'sub')
            self.assertTrue(pre['matches_old_accepted'])
            acc = json.loads((self.ev.path('old_accepted') / 'acceptance.json').read_bytes())
            self.assertEqual(submission_receipt_values(Path(t) / 'sub'), {'inventory_sha256': acc['inventory_sha256']})
            loaded = self.ev.load()
            ex = evaluate_c2.plan_rows(loaded['invocations'], [self.case])[self.case]['execution']
            mats, rec = self.ev.stage_materials(ex, Path(t) / 'ex', Path(t) / 'store', configs={},
                                                nested={'/tmp/submission': Path(t) / 'sub'})
            self.assertEqual(sorted(m.target for m in mats), ['/package', '/public', '/tmp/submission'])
            with self.assertRaises(ValueError):
                self.ev.prevalidate(self.small_artifact(Path(t) / 'bad', skip=('process.py',)), Path(t) / 'sub2')


@unittest.skipUnless(_have('D6.1'), 'D6.1 sources not on this host')
class D61SpecTests(_C2D6Base, unittest.TestCase):
    task_id = 'D6.1'

    def test_execution_runtime(self):
        self.assertEqual([t for _, t, _ in self.ev.runtime_mounts['execution']],
                         ['/opt/python', '/opt/lib', '/opt/share', '/opt/blender', '/opt/blender_system'])
        self.assertEqual(self.ev.output_suffixes, ('.json', '.zip'))
        self.assertEqual(self.ev.precreate_output, ())       # stage_rollout.py mkdirs /work/output itself
        self.assertNotIn('D6.1', d6.DEV_RUNTIME)               # its development bundle has no rootfs extras
        for n in ('SDK.md', 'TASK_DETAILS.md'):
            body = (d6.OVERRIDES.parent / 'D6.1' / n).read_text()
            self.assertNotIn('c2-public-test DEMO', body)
            self.assertNotIn('`public_check` and final submission validation launch', body)
        self.assertEqual(d6.EVALUATIONS['D6.3']().precreate_output, ('execution',))
        with _tmp() as t:
            pre = self.ev.prevalidate(self.small_artifact(Path(t) / 'small'), Path(t) / 'sub')
            self.assertFalse(pre['matches_old_accepted'])        # sdk/ and warp_cache/ left out


if __name__ == '__main__':
    unittest.main()


# --------------------------------------------------------------------------- per-case parallelism
def test_d64_case_limited_parallel_cases(tmp_path, monkeypatch):
    """D6.4 (evaluate_c2.Evaluation through tasks/d6.py): a case semaphore of N (default 1),
    max_pods = N; Pods counted from pod() until stop()."""
    import asyncio
    import hashlib
    from types import SimpleNamespace
    from unittest import mock

    import pytest

    from test_agentpod_tasks_d4 import PAR_CASES, check_parallel_runs
    from caesrbench.agentpod.tasks import c2_stages as cs

    base = tmp_path / 'task'
    (base / 'accepted/artifact').mkdir(parents=True)
    (base / 'accepted/artifact/main.py').write_text('print(1)\n')
    (base / 'accepted/acceptance.json').write_text('{"binding_sha256": "b"}')
    sha = hashlib.sha256((base / 'accepted/acceptance.json').read_bytes()).hexdigest()
    (base / 'inv.json').write_text(json.dumps({'accepted_receipt_sha256': sha, 'binding_sha256': 'b'}))
    (base / 'si.json').write_text(json.dumps({'binding': {'entrypoints': {}}, 'profile': {}}))
    (base / 'rt/rootfs/usr/bin').mkdir(parents=True)
    files = {'static_input': 'si.json', 'invocations': 'inv.json', 'runtime': 'rt', 'package': 'rt',
             'accepted': 'accepted'}
    from dataclasses import dataclass, field

    @dataclass(frozen=True)
    class FakeTask:
        task_id: str = 'DX'
        sources: dict = field(default_factory=lambda: dict(files))
        runtime_mounts: dict = field(default_factory=dict)
        judge_gpu: int = 0
        judge_gpu_reason: str = ''
        runtime_manifest_sha256: str = 'x'

        def path(self, name):
            return base / self.sources[name]
    task = FakeTask()
    monkeypatch.delenv(cs.PARALLEL_ENV, raising=False)

    def run(run_dir, parallel, log):
        async def fake_case(self, idx, case, rows):
            try:
                env, _ = await self.pod(label=f'{idx}x', mounts=[], res={'gpu': 1}, stage='execution',
                                        env_holder={})
                try:
                    return await log.run(case, None)
                finally:
                    await self.stop(env, f'{idx}x')
            except Exception as exc:          # as Evaluation.case: recorded, the run continues
                return {'case': case, 'ok': False, 'error': f'{type(exc).__name__}: {exc}'}

        async def fake_pod(self, **kw):
            return SimpleNamespace(), 0

        async def fake_stop(self, env, label):
            return {'all_gone': True}
        with mock.patch.dict(evaluate_c2.TASKS, {'DX': task}), \
                mock.patch.object(evaluate_c2, 'prevalidate', lambda *a: {}), \
                mock.patch.object(evaluate_c2, 'verify_runtime', lambda *a: {}), \
                mock.patch.object(evaluate_c2, 'guest_launchers', lambda rootfs: {}), \
                mock.patch.object(evaluate_c2, 'stage_resources', lambda profile, stage: {'cpu': 1}), \
                mock.patch.object(evaluate_c2, 'launcher_script', lambda *a: ''), \
                mock.patch.object(evaluate_c2, 'plan_rows', lambda inv, cases: {c: {} for c in cases}), \
                mock.patch.object(evaluate_c2.Evaluation, 'case', fake_case), \
                mock.patch.object(evaluate_c2.Evaluation, 'pod', fake_pod), \
                mock.patch.object(evaluate_c2.Evaluation, 'stop', fake_stop):
            ev = d6.C2Evaluation('DX')
            kw = {} if parallel is None else {'parallel_cases': parallel}   # None: neither keyword nor env
            return asyncio.run(ev.evaluate(base / 'accepted', run_dir, cases=PAR_CASES, kube=mock.Mock(), **kw))
    ov1, ov3 = check_parallel_runs(run, tmp_path, aggregate_full=False)     # explicit 1 and explicit 3
    assert ov1['parallel']['max_pods'] == 1 and ov3['parallel']['max_pods'] == 3
    assert 'legacy_default_max_pods' not in ov1['parallel'] and 'legacy_default_max_pods' not in ov3['parallel']
    # unset (no keyword, no variable): the old behaviour -- every case gathered at once, max_pods 3, no case limit
    from test_agentpod_tasks_d4 import ParLog
    log = ParLog()
    seen_max_pods = []
    real_init = evaluate_c2.Evaluation.__init__

    def spy_init(self, *a, **k):
        seen_max_pods.append(k.get('max_pods'))
        real_init(self, *a, **k)
    with mock.patch.object(evaluate_c2.Evaluation, '__init__', spy_init):
        ovl = run(tmp_path / 'legacy', None, log)
    assert seen_max_pods == [3]
    assert ovl['parallel']['parallel_cases'] is None and ovl['parallel']['legacy_default_max_pods'] == 3
    assert ovl['parallel']['max_pods'] == 3 and ovl['parallel']['cases_in_flight_peak'] == len(PAR_CASES) == log.peak
    assert [e for e, _ in log.events[:len(PAR_CASES)]] == ['start'] * len(PAR_CASES)      # all gathered
    assert ovl['results'] == ov1['results'] and ovl['ok'] is True
    on_disk = json.loads((tmp_path / 'legacy' / 'run.json').read_text())
    assert on_disk['parallel']['parallel_cases'] is None and on_disk['parallel']['legacy_default_max_pods'] == 3
    assert ov3['parallel']['peak_alive']['gpus'] == ov3['parallel']['peak_alive']['pods']
    monkeypatch.setenv(cs.PARALLEL_ENV, 'zero')
    with pytest.raises(ValueError, match=cs.PARALLEL_ENV):
        asyncio.run(d6.C2Evaluation('DX').evaluate(base / 'accepted', tmp_path / 'refused', cases=PAR_CASES))
    assert not (tmp_path / 'refused').exists()


# --------------------------------------------------------------------------- submit-time checks
ENTRY_HOOK = {'argv': ['/opt/python/bin/python', '-I', '-B', '-S', '/opt/caesrbench/runtime/bin/wb-entry-check.py'],
              'name': 'entry syntax', 'timeout_sec': 60, 'tail_lines': 20}
BUILD_HOOK = {'argv': ['/bin/sh', '/opt/caesrbench/runtime/bin/wb-build-check'], 'name': 'build', 'timeout_sec': 180,
              'tail_lines': 20}
_PY = {'mandatory': True, 'timeout_sec': 120, 'max_files': 20000, 'max_file_bytes': 4 << 20}
_CMD = {'submission_python': {'interpreter': '/opt/python/bin/python', 'files': ['*.py'], 'warn_files': ['**/*.py'],
                              **_PY},
        'submission_check': [ENTRY_HOOK]}


def _fixed(interp, *files):
    return {'submission_python': {'interpreter': interp, 'files': [*files, '*.py'], 'warn_files': ['**/*.py'], **_PY},
            'submission_check': None}


# The exact submit-check option values of every C2 task (interpreters measured).
S16_OPTIONS = {
    'D4.1': _CMD, 'D4.2': _CMD, 'D4.4': _CMD, 'D4.5': _CMD, 'D5.1': _CMD, 'D5.3': _CMD, 'D6.1': _CMD, 'D6.4': _CMD,
    'D4.3': _fixed('/opt/python/bin/python', 'main.py'),
    'D5.4': _fixed('/opt/python/bin/python', 'solution.py'),
    'D5.5': {'submission_python': {'interpreter': '/opt/python/bin/python', 'files': ['fluid.py', 'sdk/*.py', '*.py'],
                                   'warn_files': ['**/*.py'], **_PY},
             'submission_check': [BUILD_HOOK]},
    'D6.2': _fixed('/opt/d62/bin/python', 'material.py'),
    'D6.3': _fixed('/opt/python/bin/python', 'process.py'),
    'D6.5': _fixed('/runtime/bin/python', 'material.py'),
    'D5.2': {'submission_python': None, 'submission_check': [BUILD_HOOK]},
}


def _have_c2_sources() -> bool:
    return HAVE_SOURCES and d6.LOOP.is_dir()


@unittest.skipUnless(_have_c2_sources(), 'C2 sources not on this host')
class C2SubmitCheckOptionTests(unittest.TestCase):
    """One table: every C2 TaskSpec carries exactly the intended submit-check options (bytecode dropped everywhere)."""

    def test_table(self):
        from caesrbench.agentpod.tasks.registry import get_task
        self.assertEqual(len(S16_OPTIONS), 15)
        for task, want in sorted(S16_OPTIONS.items()):
            with self.subTest(task=task):
                spec = get_task(task)
                self.assertEqual(spec.submission_python, want['submission_python'])
                self.assertEqual(spec.submission_check, want['submission_check'])
                self.assertIs(spec.keep_submission_bytecode, False)
                text = instruction_for(spec, 3600, 600)
                self.assertEqual('`caesrbench-check` runs the same Python check' in text,
                                 want['submission_python'] is not None)

    def test_scripts_in_runtime_bin(self):
        """The hook scripts are shipped in the read-only runtime bin of exactly the tasks that call them."""
        from caesrbench.agentpod.tasks.registry import get_task
        for task in ('D4.1', 'D4.3', 'D5.2', 'D6.1', 'D6.3', 'D6.4'):
            with self.subTest(task=task), _tmp() as t:
                mats = get_task(task).prepare_materials(Path(t))
                self.assertEqual([m.target for m in mats], [d6.RUNTIME_BIN])
                names = set(os.listdir(Path(t) / 'runtime-bin'))
                want = S16_OPTIONS[task]['submission_check'] or []
                for hook in want:
                    self.assertIn(Path(hook['argv'][-1]).name, names)
                self.assertEqual(d6.ENTRY_CHECK in names, want == [ENTRY_HOOK])
                if want == [ENTRY_HOOK]:
                    self.assertEqual((Path(t) / 'runtime-bin' / d6.ENTRY_CHECK).read_text(), d6.ENTRY_CHECK_SCRIPT)


def _entry_check(tmp: Path, files: dict, command=None, raw=None):
    """Run the entry-check script (the bytes shipped to the Pod) on a test submission; nothing in the
    submission is executed (the script only compile()s)."""
    import subprocess
    import sys
    root = tmp / 'submission'
    root.mkdir()
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    if raw is not None:
        (root / 'submission.json').write_text(raw)
    elif command is not None:
        (root / 'submission.json').write_text(json.dumps({'schema_version': '1.0', 'command': command}))
    script = tmp / 'bin' / d6.ENTRY_CHECK
    script.parent.mkdir()
    script.write_bytes(d6.entry_check_files()[d6.ENTRY_CHECK])
    r = subprocess.run([sys.executable, '-I', '-B', '-S', str(script), str(root)], capture_output=True, text=True,
                       timeout=60, cwd=tmp)
    assert not list(root.rglob('__pycache__')) and not list(root.rglob('*.pyc'))
    return r.returncode, r.stdout


def test_entry_check_top_level_entry(tmp_path):
    rc, out = _entry_check(tmp_path, {'main.py': 'print(1)\n'}, ['/opt/python/bin/python', '/submission/main.py'])
    assert rc == 0 and 'entry syntax check passed: main.py' in out


def test_entry_check_nested_entry_syntax_error(tmp_path):
    rc, out = _entry_check(tmp_path, {'main.py': 'print(1)\n', 'pkg/run.py': 'def f(:\n    pass\n'},
                           ['python3', '/work/submission/pkg/run.py', '--x', '1'])
    lines = out.splitlines()
    assert rc == 1 and lines[0].startswith('entry syntax check FAILED: 1 of 1 entry file(s)')
    assert lines[1].startswith('pkg/run.py:1: SyntaxError: ')


def test_entry_check_relative_and_prefixed_forms(tmp_path):
    bad = 'x = (\n'
    rc, out = _entry_check(tmp_path, {'a.py': 'pass\n', 'b/c.py': bad, 'd.py': 'pass\n'},
                           ['python3', 'a.py', 'submission/b/c.py', './d.py', '/stage/submission/d.py'])
    assert rc == 1 and 'b/c.py:1: SyntaxError' in out and '1 of 3 entry file(s)' in out


def test_entry_check_indentation_error_line(tmp_path):
    rc, out = _entry_check(tmp_path, {'sub/main.py': 'def f():\n    return 1\n      x = 2\n'},
                           ['python3', '/submission/sub/main.py'])
    assert rc == 1 and 'sub/main.py:3: IndentationError: unexpected indent' in out


def test_entry_check_non_python_command(tmp_path):
    rc, out = _entry_check(tmp_path, {'run.sh': 'echo hi\n', 'bad.txt': 'def f(:'}, ['/bin/sh', 'run.sh'])
    assert rc == 0 and 'names no .py file inside the submission' in out


def test_entry_check_ignores_paths_outside_the_submission(tmp_path):
    (tmp_path / 'outside.py').write_text('def f(:\n')
    rc, out = _entry_check(tmp_path, {'m.py': 'pass\n'},
                           ['python3', '/public/c2_tools.py', '../outside.py', '/work/outside.py', 'missing.py'])
    assert rc == 0 and 'names no .py file inside the submission' in out


def test_entry_check_does_not_follow_links(tmp_path):
    (tmp_path / 'target.py').write_text('def f(:\n')
    root = tmp_path / 'submission'
    root.mkdir()
    (root / 'link.py').symlink_to(tmp_path / 'target.py')
    (root / 'submission.json').write_text(json.dumps({'command': ['python3', 'link.py']}))
    import subprocess
    import sys
    script = tmp_path / d6.ENTRY_CHECK
    script.write_text(d6.ENTRY_CHECK_SCRIPT)
    r = subprocess.run([sys.executable, '-I', '-B', '-S', str(script), str(root)], capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0 and 'names no .py file' in r.stdout


def test_entry_check_missing_or_invalid_submission_json(tmp_path):
    (tmp_path / 'a').mkdir()
    rc, out = _entry_check(tmp_path / 'a', {'main.py': 'def f(:\n'})
    assert rc == 0 and 'no readable submission.json command' in out
    (tmp_path / 'b').mkdir()
    rc, out = _entry_check(tmp_path / 'b', {'main.py': 'def f(:\n'}, raw='{not json')
    assert rc == 0 and 'no readable submission.json command' in out
    (tmp_path / 'c').mkdir()
    rc, out = _entry_check(tmp_path / 'c', {'main.py': 'def f(:\n'}, raw=json.dumps({'command': 'python3 main.py'}))
    assert rc == 0 and 'no command list' in out
    (tmp_path / 'd').mkdir()
    rc, out = _entry_check(tmp_path / 'd', {'main.py': 'def f(:\n'}, raw='[1, 2]')
    assert rc == 0 and 'no readable submission.json command' in out
