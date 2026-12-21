"""Model-free tests of ``tasks.c1_outcomes``: which ``run_stages`` overviews of an
untrusted stage count as rejected outputs. Error texts are produced by the real shared code
(``copy_out``, ``check_output_files``, ``SourceRefused``) and formatted as ``run_stages`` does."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

from caesrbench.agentpod import evaluate_common as ec
from caesrbench.agentpod.environment import SourceRefused, TransferLimitError
from caesrbench.agentpod.tasks.c1_outcomes import (TERMINAL_REASON, missing_files, terminal,
                                                   untrusted_output_rejected as rejected)


def _fmt(exc: BaseException) -> str:
    """``run_stages``' ``overview['error']`` for ``exc``."""
    return f'{type(exc).__name__}: {exc.args[0] if exc.args else exc}'[:2000]


def _raised(fn, *a, **k) -> BaseException:
    try:
        fn(*a, **k)
    except BaseException as exc:  # noqa: BLE001
        return exc
    raise AssertionError('no exception')


def _overview(error, *, copied=False, rec_reason=None, ov_reason=None, run=None, warmup=None, uid='u',
              earlier=False, extra=None):
    rec = {'ok': False, 'pod': 'p', 'uid': uid, 'cleanup': True,
           'run': {'exit_code': 0, 'timed_out': False, 'seconds': 1.0} if run is None else run}
    if warmup is not None:
        rec['warmup'] = warmup
    if copied:
        rec['copied'] = {'results/': {'files': 1, 'bytes': 1, 'dirs': 1}}
    if rec_reason:
        rec['reason'] = rec_reason
    rec.update(extra or {})
    stages = {'before': {'ok': True, 'outputs': {}}} if earlier else {}
    stages['build'] = rec
    return {'ok': False, 'stages': stages, 'error': error, 'reason': ov_reason, 'cleanup_all_gone': True}


class _FakeEnv:
    def __init__(self, skipped):
        self.skipped = skipped

    async def download_dir(self, src, dest):
        Path(dest).mkdir(parents=True, exist_ok=True)
        return {'files': 1, 'dirs': 1, 'bytes': 5, 'skipped': self.skipped}

    async def download_file(self, src, dest):
        raise SourceRefused(src, 'link')


class C1OutcomesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _copy_out_error(self, names, skipped=()):
        env = _FakeEnv(list(skipped))
        return _fmt(_raised(asyncio.run, ec.copy_out(env, '/work', names, self.d / 'cp', max_bytes=1 << 20)))

    def _host_error(self, files: dict, **kw):
        root = self.d / 'host'
        root.mkdir()
        for n, data in files.items():
            (root / n).parent.mkdir(parents=True, exist_ok=True)
            if data is None:
                (root / n).symlink_to('/etc/hostname')
            else:
                (root / n).write_bytes(data)
        kw.setdefault('max_bytes', 1 << 20)
        return _fmt(_raised(ec.check_output_files, root, **kw))

    # ---- recognised
    def test_source_refused_kinds(self):
        for kind in ('link', 'missing', 'not_file', 'not_dir', 'special'):
            err = _fmt(SourceRefused('/work/results/capture.json', kind))
            why = rejected(_overview(err), 'build')
            self.assertTrue(why and why.startswith('output_refused:'), (kind, why))
            self.assertIn('capture.json', why)

    def test_link_inside_output_directory(self):
        err = self._copy_out_error(['results/'], skipped=['./capture.json'])
        why = rejected(_overview(err), 'build')
        self.assertTrue(why.startswith('links_in_output:'), why)
        self.assertIn('capture.json', why)
        err = self._copy_out_error(['capture.json'])          # single file that is a link
        self.assertTrue(rejected(_overview(err), 'build').startswith('output_refused:'))

    def test_copy_out_limits(self):
        for exc in (ValueError('outputs exceed 1048576 bytes'), ValueError('outputs exceed 10 entries'),
                    TransferLimitError('download exceeded 1048576 bytes'),
                    TransferLimitError('transfer exceeded 1048576 bytes'),
                    TransferLimitError('more than 100001 tar members')):
            self.assertTrue(rejected(_overview(_fmt(exc)), 'build').startswith('output_too_large:'), exc)

    def test_outputs_missing(self):
        ov = _overview("OutputsMissing: outputs_missing: stage build: ['results/'] not under /work",
                       rec_reason='outputs_missing', ov_reason='outputs_missing',
                       extra={'missing_outputs': ['results/']})
        self.assertEqual(rejected(ov, 'build'), "outputs_missing: ['results/']")

    def test_host_check(self):
        cases = {
            'type_not_allowed': ({'a.exe': b'x'}, {'suffixes': ('.json',)}),
            'malformed_json': ({'a.json': b'{bad'}, {}),
            'malformed_png': ({'a.png': b'nope'}, {}),
            'output_too_large': ({'a.json': b'{}' * 10}, {'max_bytes': 4}),
            'not_regular': ({'capture.json': None}, {}),
        }
        for kind, (files, kw) in cases.items():
            with self.subTest(kind):
                self.tmp.cleanup()
                self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
                self.d = Path(self.tmp.name)
                err = self._host_error(files, **kw)
                why = rejected(_overview(err, copied=True), 'build')
                self.assertTrue(why and why.startswith(kind + ':'), (kind, err, why))
        for err in ('ValueError: a.json: non-finite number', 'ValueError: non-finite number in a.json',
                    "UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff"):
            self.assertTrue(rejected(_overview(err, copied=True), 'build').startswith('malformed_json:'), err)

    def test_missing_files_and_terminal(self):
        (self.d / 'capture.json').write_text('{}')
        self.assertIsNone(missing_files(self.d, ['capture.json']))
        self.assertEqual(missing_files(self.d, ['capture.json', 'scene.blend']),
                         "expected_file_missing: ['scene.blend']")
        self.assertEqual(terminal('build', 'x'), {'reason': TERMINAL_REASON, 'stage_id': 'build', 'detail': 'x'})

    # ---- not recognised: stays a harness error
    def test_not_recognised(self):
        link = _fmt(SourceRefused('/work/results/capture.json', 'link'))
        cases = {
            'command_failed': _overview('RuntimeError: stage build exited 1', rec_reason='command_failed',
                                        run={'exit_code': 1, 'timed_out': False}),
            'time_limit': _overview('RuntimeError: stage build exited 124 (time limit)', rec_reason='time_limit',
                                    run={'exit_code': 124, 'timed_out': True}),
            'timed_out_flag': _overview(link, run={'exit_code': 0, 'timed_out': True}),
            'pod_start_failed': _overview('PodStartFailed: pod_start_failed: Unschedulable', uid=None,
                                          rec_reason='pod_start_failed', ov_reason='pod_start_failed', run={}),
            'warmup_failed': _overview('WarmupFailed: warmup_failed: stage build warmup exited 2',
                                       rec_reason='warmup_failed', ov_reason='warmup_failed',
                                       warmup={'exit_code': 2}, run={}),
            'warmup_bad_with_link': _overview(link, warmup={'exit_code': 2}),
            'no_run': _overview(link, run={}),
            'transfer_failed': _overview('KubeError: download of /work/results failed (rc=1): stream reset'),
            'tar_stream': _overview('KubeError: download of /work/results failed: no valid tar stream (x)'),
            'unknown': _overview('RuntimeError: something else'),
            'no_error': _overview(None),
            'host_check_teardown_kube': _overview('KubeError: confirm failed', copied=True),
            'copy_out_text_after_copy': _overview(link, copied=True),
            'host_text_before_copy': _overview('ValueError: a.exe: file type not allowed'),
            'step_error': _overview(link, rec_reason='step_error'),
        }
        for name, ov in cases.items():
            self.assertIsNone(rejected(ov, 'build'), name)
        # not the failing stage / stage passed / chain ok / host check passed
        self.assertIsNone(rejected(_overview(link, earlier=True), 'before'))
        self.assertIsNone(rejected(_overview(link), 'judge'))
        ok = _overview(link)
        ok['ok'] = True
        self.assertIsNone(rejected(ok, 'build'))
        passed = _overview(link, extra={'outputs': {}})
        self.assertIsNone(rejected(passed, 'build'))
        self.assertIsNone(rejected({}, 'build'))
        self.assertIsNone(rejected(None, 'build'))
        json.dumps(cases)        # plain data


class RunOutcomeTests(unittest.TestCase):
    """c1-fix3: the one helper building ``status`` / ``reason`` / ``invalid_stage``."""

    def test_outcome_shapes(self):
        from caesrbench.agentpod.tasks import c1_outcomes as co
        self.assertEqual(co.outcome('evaluated'), {'status': 'evaluated', 'reason': None, 'invalid_stage': None})
        self.assertEqual(co.validation_rejected('missing scene.blend'),
                         {'status': 'invalid_submission', 'reason': 'validation_rejected: host: missing scene.blend',
                          'invalid_stage': 'host'})
        self.assertEqual(co.output_rejected('build', 'links_in_output: x')['reason'],
                         'untrusted_stage_output_rejected: build: links_in_output: x')
        self.assertEqual(co.scorer_declared_invalid('judge', {'reason': 'bad\nfields'})['reason'],
                         'scorer_declared_invalid: judge: bad fields')
        self.assertEqual(co.scorer_declared_invalid('score', {}, 'artifact_valid false')['reason'],
                         'scorer_declared_invalid: score: artifact_valid false')
        err = co.final_outcome({'error': 'RuntimeError: boom'}, co.outcome('evaluated'))
        self.assertEqual(err, {'status': 'error', 'reason': 'harness_error: RuntimeError: boom', 'invalid_stage': None})
        self.assertEqual(co.final_outcome({}, None)['reason'], 'harness_error: no outcome recorded')
        long = co.validation_rejected('x' * 1000)['reason']
        self.assertEqual(len(long), len('validation_rejected: ') + co.REASON_DETAIL_MAX)
        for bad in (lambda: co.outcome('evaluated', 'harness_error', 'x'), lambda: co.outcome('ok'),
                    lambda: co.outcome('invalid_submission', 'harness_error', 'x', 'host'),
                    lambda: co.outcome('invalid_submission', 'validation_rejected', 'x'),
                    lambda: co.outcome('error', 'validation_rejected', 'x')):
            with self.assertRaises(ValueError):
                bad()

    def test_stage_command_failed(self):
        from caesrbench.agentpod.tasks import c1_outcomes as co
        rec = {'run': {'exit_code': 1, 'timed_out': False,
                       'stderr_tail': 'Traceback (most recent call last):\n  File "a.py", line 1\n    main()\n'
                                      '    ^^^^\nRuntimeError: Error: File format is not supported\n\n\n'
                                      "Error: script failed, file: 'a.py', exiting.\n",
                       'stdout_tail': 'Blender 4.5.3\nBlender quit\n'}}
        self.assertEqual(co.stage_command_failed('capture', rec)['reason'],
                         'stage_command_failed: capture: exit 1, last log line: RuntimeError: Error: File format '
                         'is not supported')
        rec = {'run': {'exit_code': 124, 'timed_out': True, 'stderr_tail': '', 'stdout_tail': 'step 7\nBlender quit\n'}}
        out = co.stage_command_failed('build', rec)
        self.assertEqual(out['reason'], 'stage_command_failed: build: time limit, last log line: step 7')
        self.assertEqual(out['invalid_stage'], 'build')
        self.assertEqual(co.last_log_line({'run': {}}), 'no log output')
        self.assertEqual(len(co.last_log_line({'run': {'stderr_tail': 'E' * 900}})), co.REASON_DETAIL_MAX)


if __name__ == '__main__':
    unittest.main()
