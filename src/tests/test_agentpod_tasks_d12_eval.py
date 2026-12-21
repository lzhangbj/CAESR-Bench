"""D12.1-D12.5 evaluation on the agent-in-Pod harness. Model-free, no cluster.

* the session front in case mode (fake worker, loopback);
* ``c4_entry.py`` ``d12_freeze`` / ``d12_case_prepare`` / ``d12_case_row`` / ``d12_judge`` through
  :mod:`c4_host` (release code; needs the published C4 releases, skipped without them), including
  every status of every family, legacy per-case records (read-only, skipped without them) and the
  full five-case legacy D12.1 run ``f-d121-s2`` (task score reproduced exactly);
* :class:`c4_d12_eval.D12Evaluation` orchestration with fake Pods (order, egress, retries, cleanup).

Release interpreters start only through ``c4_host.run_entry``. ``CAESRBENCH_C4_ENTRY`` (tests only)
points :mod:`c4_host` at another ``c4_entry.py``. unittest; runs under pytest too.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from caesrbench import site_config
from types import SimpleNamespace

# Host rule: temporary files never go to the system temporary directory.
if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

from caesrbench.agentpod.tasks import c4_host, c4_release  # noqa: E402

if os.environ.get('CAESRBENCH_C4_ENTRY'):
    c4_host.ENTRY = Path(os.environ['CAESRBENCH_C4_ENTRY']).resolve()

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
TASKS_DIR = REPO / 'src/caesrbench/agentpod/tasks'
TASKS = ('D12.1', 'D12.2', 'D12.3', 'D12.4', 'D12.5')
RELEASES = c4_release.releases_root()
HAVE_RELEASES = all((RELEASES / f'{t}.descriptor.json').is_file() for t in TASKS)
LEGACY = site_config.ARCHIVE_ROOT / 'c4_legacy'
S2 = LEGACY / 'f-d121-s2/trials/c4/verifier/c4/run'
HAVE_S2 = (S2 / 'evaluation/judging/report.json').is_file()
MIB = 1024 ** 2

_spec = importlib.util.spec_from_file_location('test_agentpod_tasks_d12_base', HERE / 'test_agentpod_tasks_d12.py')
base_tests = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base_tests)
sess_mod = base_tests.sess_mod
PUBLIC, CONTROL, post = base_tests.PUBLIC, base_tests.CONTROL, base_tests.post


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



def setUpModule():
    _no_cluster_on()


def tearDownModule():
    _no_cluster_off()
    if RELEASES.is_dir():
        found = [str(p) for p in RELEASES.rglob('*.pyc')]
        if found:
            raise AssertionError(f'.pyc files under the releases: {found[:5]}')


# =========================================================================== case-mode front
class CaseFront(base_tests.FrontCase):
    def start_case(self, task='D12.1', case=None, **kw):
        self.start(task=task, mode=kw.pop('mode', 'normal'), delay=kw.pop('delay', 0.0), **kw,
                   **{'mode': 'case'} if False else {})
        return self

    def start(self, task='D12.1', mode='normal', delay=0.0, param_argv=None, case=None, **cfg):
        cfg.setdefault('case_seconds', 60)
        super().start(task=task, mode=mode, delay=delay, param_argv=param_argv, **cfg)
        # restart the front in case mode on the same directories
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(5)
        config = json.loads(self.cfg_path.read_text())
        config.update(mode='case', port=0)
        self.case_bytes = json.dumps(case or {'a': 1.5, 'b': 2.5, 'c': 3.5}).encode()
        (self.work / 'private_case.json').write_bytes(self.case_bytes)
        self.cfg_path.write_text(json.dumps(config))
        self.front = sess_mod.SessionFront(sess_mod.load_config(self.cfg_path))
        self.server = sess_mod.make_server(self.front)
        self.port = self.server.server_address[1]
        config['port'] = self.port
        self.cfg_path.write_text(json.dumps(config))
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs=dict(poll_interval=.05), daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.port}/{PUBLIC}'
        self.url = self.base + '/rpc'

    def public(self, op, body=b'{}'):
        return post(f'{self.base}/session/{op}', body)[0]


class TestCaseModeFront(CaseFront):
    def test_public_session_endpoints_404_and_open_once(self):
        self.start()
        for op in ('open', 'status', 'close', 'other'):
            self.assertEqual(self.public(op), 404, op)
        self.assertEqual(self.rpc({'op': 'get_time', 'request_id': 'x'})[1], {'ok': False, 'error': 'no_session'})
        code, reply = self.control('open_case')
        self.assertEqual(code, 200, reply)
        self.assertEqual((reply['ok'], reply['ready'], reply['seconds']), (True, True, 60))
        self.assertNotIn('parameters', reply)
        self.assertEqual(self.control('open_case'), (409, {'ok': False, 'error': 'case_already_opened'}))
        start = [n for n in self.notes() if n['event'] == 'start']
        self.assertEqual(len(start), 1)
        self.assertEqual(start[0]['seconds'], 60.0)
        self.assertEqual(start[0]['parameters'], json.loads(self.case_bytes))       # bytes passed unchanged
        st, r = self.rpc({'op': 'observe', 'request_id': 'r1'})
        self.assertTrue(r['ok'])
        self.rpc({'op': 'execute', 'actions': [[0, 0]] * 3, 'request_id': 'r2', 'episode': 0, 'expected_tick': 1})
        for op in ('open', 'status'):
            self.assertEqual(self.public(op), 404)
        code, closed = self.control('close')
        self.assertEqual(code, 200)
        rec = closed['record']
        self.assertEqual(closed['finalized']['ended_by'], 'closed_by_harness')
        self.assertEqual(rec['ledger']['actions'], 3)                               # full ledger to the host
        self.assertIsNone(rec['parameters'])                                        # never the case contents
        self.assertTrue(rec['ready_reached'])
        self.assertEqual(rec['mode'], 'case')
        self.assertEqual(self.control('open_case')[0], 409)
        text = Path(self.front.log_path).read_text()
        # no parameter values in log rows. The clock fields are dropped first: a timestamp such as
        # ...671.5xx contains "1.5" by chance (a source of intermittent failures).
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        for row in rows:
            for key in [k for k in row if k in ('time', 'wait_s', 'seconds_left') or k.startswith('remaining_s')]:
                del row[key]
        self.assertTrue(rows)
        self.assertNotIn('1.5', json.dumps(rows))
        self.assertEqual(self.rpc({'op': 'observe', 'request_id': 'r3'})[1]['error'], 'target_closed')

    def test_invalid_request_reasons(self):
        self.start()
        self.control('open_case')
        self.rpc(b'{not json')
        self.rpc(json.dumps({'request_id': 'x' * 200, 'op': 'observe'}).encode())
        self.rpc(json.dumps({'request_id': 'y'}).encode())
        self.rpc(b'[1, 2]')
        rows = [r for r in self.log() if r.get('outcome') == 'invalid_request']
        self.assertEqual([r['relay_protocol'] for r in rows], [True, False, False, True])
        self.assertEqual(rows[0]['reason'], 'malformed json')
        self.control('close')

    def test_d122_answers_before_ready_and_close_waits(self):
        self.start(task='D12.2', delay=0.0)
        code, reply = self.control('open_case')
        self.assertEqual((code, reply['ok'], reply['ready']), (200, True, False))
        self.rpc({'op': 'execute', 'actions': [[0]] * 4, 'request_id': 'q', 'episode': 0, 'expected_tick': 0})
        code, closed = self.control('close')
        rec = closed['record']
        self.assertTrue(rec['ready_reached'])
        self.assertEqual((rec['ledger']['actions'], rec['ledger']['cost']), (4, 4))
        self.assertEqual(closed['finalized']['cost'], 4)

    def test_d124_close_host_finish_and_worker_failure(self):
        self.start(task='D12.4')
        self.control('open_case')
        self.rpc({'op': 'observe', 'request_id': 'o'})
        closed = self.control('close')[1]
        self.assertTrue(closed['record']['detail']['host_finish']['accepted'])
        self.assertEqual(closed['finalized']['ended_by'], 'closed_by_harness')

    def test_worker_failure_before_ready(self):
        self.start(case={'mode': 'no_ready'})
        code, reply = self.control('open_case')
        self.assertEqual((code, reply['ok'], reply['error']), (200, False, 'target_failure'))
        closed = self.control('close')[1]
        self.assertIsNone(closed['finalized'])
        self.assertEqual(closed['record']['ended_by'], 'target_failure')
        self.assertFalse(closed['record']['ready_reached'])

    def test_dev_mode_unchanged_defaults(self):
        cfg = sess_mod.SESSION_DEFAULTS
        self.assertIsNone(cfg['mode'])
        self.start()
        self.assertTrue(self.front.case_mode)


# =========================================================================== release side
def run(task, command, payload, call_dir, timeout=None):
    rel = c4_release.release(task)
    t = time.monotonic()
    out = c4_host.run_entry(rel, command, {'release': str(rel.root), 'task_id': task, **payload}, call_dir,
                            timeout=timeout)
    out['_seconds'] = time.monotonic() - t
    return out


def scripted_program(task: str, records: list) -> str:
    """The old scripted-smoke programs (release harbor/c4_scripted.py:22-24)."""
    if task == 'D12.2':
        return ('import json\nRECORDS = {records!r}\nwith open("/work/diagnosis.json", "w") as stream:\n'
                '    json.dump(RECORDS, stream)\n').format(records=records)
    return 'RECORDS = {records!r}\n\n\ndef estimate(original_world, ticket, client):\n    return RECORDS\n'.format(
        records=records)


def original_records(task: str) -> list:
    """Three format-valid "nothing changed" records (release c4_scripted.original_records) from
    the release's public field contract."""
    from caesrbench.agentpod.tasks import d12
    pub = c4_release.release(task).public
    c = json.loads((pub / 'src/caesrbench/tasks' / d12.MODULES[task] / 'field_contract.json').read_text())
    return [{k: f[k] for k in ('element', 'change_type', 'field')} | dict(estimate=f['original'])
            for f in c['fields'][:3]]


class ReleaseCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d12e-')
        self.tmp = Path(self._tmp.name)
        self.n = 0

    def tearDown(self):
        self._tmp.cleanup()

    def call(self, task, command, payload, timeout=None):
        self.n += 1
        return run(task, command, payload, self.tmp / 'calls' / f'{self.n:03d}-{command}', timeout=timeout)

    def program(self, task, records=None, name='prog'):
        src = self.tmp / name / task / 'submission'
        src.mkdir(parents=True)
        text = scripted_program(task, records if records is not None else original_records(task))
        if task in ('D12.3', 'D12.5'):
            with zipfile.ZipFile(src / 'estimator.zip', 'w') as z:
                z.writestr('estimator.py', text)
        else:
            (src / 'estimator.py').write_text(text)
        out = self.call(task, 'd12_freeze', {'submission_dir': str(src), 'out_dir': str(self.tmp / name / task / 'program')})
        self.assertTrue(out['ok'], out)
        return out

    def prepare(self, task, i, cases_dir):
        Path(cases_dir).mkdir(parents=True, exist_ok=True)
        out = self.call(task, 'd12_case_prepare', {'case_index': i, 'out_dir': str(cases_dir / f'case_{i}')})
        self.assertTrue(out['ok'])
        return out

    def ledger(self, task, actions=7, *, failed=False, extra=None):
        d = dict(actions=actions, resets=0)
        if task in ('D12.3', 'D12.5'):
            d.update(remaining_s=500.0, failed=failed, deadline_expired=False, original_deadline=1201.0, model_calls=0)
        if task == 'D12.2':
            d['cost'] = actions
        d.update(extra or {})
        p = self.tmp / 'files' / f'ledger-{self.n}-{time.monotonic_ns()}.json'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d))
        return str(p)

    def result(self, data: bytes):
        p = self.tmp / 'files' / f'result-{time.monotonic_ns()}.json'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return str(p)

    def facts(self, task, **kw):
        """A completed case: exit 0, valid result, ledger, ready, cleanup confirmed."""
        f = {'case_id': None, 'program_started': True, 'program_exit_code': 0, 'program_timed_out': False,
             'program_processes_confirmed_gone': True, 'case_seconds_left_at_end': 600.0,
             'result_file': self.result(json.dumps(original_records(task)).encode()), 'result_refused': None,
             'target': {'ready': True, 'open_error': None, 'ended_by': 'closed_by_harness',
                        'infrastructure_failure': False, 'ledger': self.ledger(task), 'timings': None,
                        'failure': None, 'rpc_outcomes': {'forwarded': 5}, 'host_finish': None},
             'protocol_error': {'rows': 0, 'reasons': []}, 'infrastructure_errors': [], 'cleanup_confirmed': True,
             'program_sha256': 'f' * 64}
        target = kw.pop('target', None)
        f.update(kw)
        if target:
            f['target'] = dict(f['target'], **target)
        return f

    def row(self, task, facts, cases_dir=None, index=0):
        cases_dir = cases_dir or (self.tmp / f'cases-{self.n}-{time.monotonic_ns()}')
        cases_dir.mkdir(parents=True, exist_ok=True)
        prep = self.prepare(task, index, cases_dir)
        facts = dict(facts, case_id=prep['case_id'])
        out = self.call(task, 'd12_case_row', {'facts': facts, 'case_dir': prep['case_dir']})
        self.assertTrue(out['ok'], out)
        return out['row'], Path(prep['case_dir']), out


# Classification coverage: family x status x branch (old harbor/tasks/c4_d12.py lines).
SYNTHETIC = {
    'D12.1': [
        ('completed', {}, 'HT:108-114'),
        ('timeout', dict(program_timed_out=True, program_exit_code=124, case_seconds_left_at_end=0.0), 'HT:103-104'),
        ('timeout', dict(target={'ready': False, 'open_error': 'deadline'}, program_started=False,
                         case_seconds_left_at_end=0.0), 'HT:137-139 (startup expiry)'),
        ('crashed', dict(program_exit_code=1), 'HT:105-106'),
        ('invalid_submission', dict(result_file=None, result_refused='missing'), 'HT:73-83,115-116'),
        ('invalid_submission', dict(protocol_error={'rows': 1, 'reasons': ['malformed json']}), 'HT:129-131'),
        ('infrastructure_error', dict(infrastructure_errors=['program Pod start: x']), 'HT:134-136'),
        ('infrastructure_error', dict(target={'ready': False, 'open_error': 'target_failure'}, program_started=False),
         'session.py:249-250 -> HT:134-136'),
        ('infrastructure_error', dict(target={'ledger': None}), 'HT:119-121 -> HT:132-133'),
        ('infrastructure_error', dict(target={'rpc_outcomes': {'forwarded': 2, 'target_closed': 1}}),
         'session.py:254-260 -> HT:134-136'),
    ],
    'D12.4': [
        ('completed', {}, 'HT:186-192'),
        ('timeout', dict(program_timed_out=True, program_exit_code=124, case_seconds_left_at_end=-0.5), 'HT:181-182'),
        ('crashed', dict(program_exit_code=2), 'HT:183-184'),
        ('invalid_submission', dict(result_file=None, result_refused='too_large'), 'HT:193-194'),
        ('invalid_submission', dict(protocol_error={'rows': 2, 'reasons': ['malformed json']}), 'HT:219-220'),
        ('infrastructure_error', dict(program_processes_confirmed_gone=False), 'HT:179-180 -> HT:221-222'),
        ('infrastructure_error', dict(target={'host_finish': {'accepted': False}}), 'HT:197-201 -> HT:221-222'),
        ('infrastructure_error', dict(target={'ledger': None}), 'HT:202-204 -> HT:209-210'),
        ('infrastructure_error', dict(protocol_error={'rows': 1, 'reasons': ['x']},
                                      target={'infrastructure_failure': True}), 'HT:215-216'),
        ('completed', dict(target={'ended_by': 'finish', 'rpc_outcomes': {'forwarded': 3, 'target_closed': 1}}),
         'session.py:281-282 (finish-aware)'),
    ],
    'D12.2': [
        ('completed', {}, 'HT:303-305'),
        ('timeout', dict(program_timed_out=True, program_exit_code=124, case_seconds_left_at_end=0.0), 'HT:273-274'),
        ('program_failure', dict(program_exit_code=1), 'HT:275-276'),
        ('invalid_submission', dict(result_file=None, result_refused='link'), 'HT:294-300'),
        ('invalid_request', dict(protocol_error={'rows': 1, 'reasons': ['malformed json']}), 'HT:311-312'),
        ('infrastructure_error', dict(program_processes_confirmed_gone=False), 'HT:277-278 -> HT:325-326'),
        ('infrastructure_error', dict(target={'ledger': None}), 'HT:288-290 -> HT:318-319'),
        ('infrastructure_error', dict(target={'infrastructure_failure': True}), 'HT:292-293 -> HT:325-326'),
        ('infrastructure_error', dict(infrastructure_errors=['upload failed']), 'HT:320-321'),
        ('infrastructure_error', dict(target={'ready': False, 'open_error': 'target_failure'}),
         'HT:279-284 -> HT:320-321'),
    ],
    'D12.3': [
        ('ok', {}, 'HT:404-409'),
        ('timeout', dict(program_timed_out=True, program_exit_code=124, case_seconds_left_at_end=0.0), 'HT:399-400'),
        ('crash', dict(program_exit_code=3), 'HT:401-402'),
        ('crash', dict(protocol_error={'rows': 1, 'reasons': ['malformed json']}), 'HT:422-424'),
        ('invalid', dict(result_file=None, result_refused='missing'), 'HT:412-414,452-454'),
        ('infrastructure_failure', dict(target={'ledger': None}), 'HT:435-438'),
        ('infrastructure_failure', dict(target={'infrastructure_failure': True}), 'HT:416-419'),
        ('infrastructure_failure', dict(infrastructure_errors=['copy']), 'HT:425-427'),
        ('ok', dict(target={'ended_by': 'finish', 'rpc_outcomes': {'forwarded': 3, 'target_closed': 2}}),
         'session.py:269-271 (finish-aware)'),
    ],
    'D12.5': [
        ('ok', {}, 'HT:404-409'),
        ('timeout', dict(case_seconds_left_at_end=0.0, program_timed_out=True, program_exit_code=124), 'HT:399-400'),
        ('crash', dict(program_exit_code=1), 'HT:401-402'),
        ('invalid', dict(result_file=None, result_refused='special'), 'HT:412-414'),
        ('infrastructure_failure', dict(target={'rpc_outcomes': {'target_closed': 1}, 'ended_by': 'finish'}),
         'session.py:254-260 (not finish-aware) -> HT:425-427'),
        ('infrastructure_failure', dict(target={'ledger_failed': True}), 'HT:417-418 (accounting.failed)'),
    ],
}


@unittest.skipUnless(HAVE_RELEASES, 'C4 D12 releases not present')
class TestFreeze(ReleaseCase):
    def test_forms_accept_and_reject(self):
        for task in TASKS:
            with self.subTest(task=task):
                out = self.program(task)
                art = json.loads(Path(out['artifact']).read_text())
                self.assertEqual(out['sha256'], art['binding']['sha256'])
                src = Path(out['deliver']['source'])
                if task in ('D12.3', 'D12.5'):
                    self.assertEqual((out['kind'], out['deliver']['target'], out['deliver']['type']),
                                     ('archive', '/work/estimator.zip', 'file'))
                    self.assertEqual(src.stat().st_mode & 0o777, 0o444)
                else:
                    self.assertEqual(out['deliver']['target'], '/work/submission')
                    self.assertEqual((src / 'estimator.py').stat().st_mode & 0o777, 0o444)
                    if task == 'D12.2':
                        self.assertEqual(src.name, 'program')
                bad = self.tmp / 'bad' / task
                bad.mkdir(parents=True)
                (bad / 'other.py').write_text('x = 1\n')
                if task in ('D12.3', 'D12.5'):
                    (bad / 'estimator.zip').write_bytes(b'not a zip')
                (self.tmp / 'bad-out').mkdir(exist_ok=True)
                r = self.call(task, 'd12_freeze', {'submission_dir': str(bad), 'out_dir': str(self.tmp / 'bad-out' / task)})
                self.assertFalse(r['ok'])
                self.assertTrue(r['reason'])
        link = self.tmp / 'link'
        link.mkdir()
        (link / 'estimator.py').write_text('x = 1\n')
        (link / 'alias.py').symlink_to(link / 'estimator.py')
        self.assertFalse(self.call('D12.1', 'd12_freeze', {'submission_dir': str(link),
                                                           'out_dir': str(self.tmp / 'link-out')})['ok'])


@unittest.skipUnless(HAVE_RELEASES, 'C4 D12 releases not present')
class TestPrepare(ReleaseCase):
    def test_prepare_layout_modes_and_no_contents(self):
        for task in ('D12.1', 'D12.2'):
            out = self.prepare(task, 3, self.tmp / task)
            case = Path(out['case_dir'])
            self.assertEqual(case.stat().st_mode & 0o777, 0o700)
            session = case if task == 'D12.2' else case / 'session'
            for n in ('private_target.json', 'private_field_snapshot.json'):
                self.assertEqual((session / n).stat().st_mode & 0o777, 0o600)
            text = json.dumps(out)
            params = json.loads((session / 'private_target.json').read_text())
            for v in params.values():
                self.assertNotIn(repr(v), text)
            self.assertEqual(out['case_id'], f'{task}-v2-3')
            self.assertEqual(out['worker_relative'], __import__('caesrbench.agentpod.tasks.d12', fromlist=['x']).WORKERS[task])


@unittest.skipUnless(HAVE_RELEASES, 'C4 D12 releases not present')
class TestCaseRow(ReleaseCase):
    def test_every_status_of_every_family(self):
        for task, rows in SYNTHETIC.items():
            for status, kw, where in rows:
                with self.subTest(task=task, status=status, where=where):
                    kw = json.loads(json.dumps(kw))
                    if kw.get('target', {}).get('ledger_failed'):
                        kw['target'] = {'ledger': self.ledger(task, failed=True)}
                    f = self.facts(task, **kw)
                    row, case_dir, _ = self.row(task, f)
                    self.assertEqual(row['status'], status, (where, row))
                    self.assertTrue(row['cleanup_confirmed'])
                    frozen = case_dir / 'frozen_result.json'
                    if status in ('completed', 'ok'):
                        self.assertTrue(frozen.exists(), where)
                    elif status not in ('infrastructure_error', 'infrastructure_failure'):
                        self.assertFalse(frozen.exists(), where)   # old code froze before the ledger check
                    name = 'result.json' if task == 'D12.2' else 'report.json'
                    self.assertTrue((case_dir / name).is_file())
                    self.assertEqual(json.loads((case_dir / 'cleanup.json').read_text()), {'cleanup_confirmed': True})

    def test_untrusted_result_bytes(self):
        garbage = {'malformed': b'{"a": [1, 2', 'garbage_1mib': os.urandom(MIB), 'deep': b'[' * 5000 + b']' * 5000,
                   'nan': b'[{"element": "x", "change_type": "parameter", "field": "f", "estimate": NaN}]',
                   'duplicate_keys': None, 'not_utf8': b'\xff\xfe\x00{', 'empty': b''}
        recs = original_records('D12.1')
        dup = json.dumps(recs)[:-2] + ', "estimate": 1.0}]'
        garbage['duplicate_keys'] = dup.encode()
        invalid = {'D12.1': 'invalid_submission', 'D12.2': 'invalid_submission', 'D12.3': 'invalid'}
        for task, want in invalid.items():
            for name, data in garbage.items():
                with self.subTest(task=task, case=name):
                    f = self.facts(task, result_file=self.result(data))
                    row, _, out = self.row(task, f)
                    self.assertEqual(row['status'], want, name)
                    self.assertLess(out['_seconds'], c4_host.TIMEOUTS['d12_case_row'])

    def test_legacy_records(self):
        """Every legacy per-case record (evaluation and rehearsal) gets the same status."""
        if not LEGACY.is_dir():
            self.skipTest('legacy records not present')
        seen = 0
        for task_dir in sorted(LEGACY.glob('f-d12?-??')):
            task = f'D12.{task_dir.name[5]}'
            for name in ('report.json', 'result.json'):
                for p in sorted(task_dir.glob(f'trials/c4/verifier/c4/run/**/{name}')):
                    if p.parent.name == 'run' or 'judging' in p.parts or p.parent.name == 'c4':
                        continue
                    if p.parent.name.startswith('case') is False and p.parent.parent.name != 'evaluation':
                        if p.parent.name != 'case':
                            continue
                    legacy = json.loads(p.read_text())
                    if 'status' not in legacy:
                        continue
                    with self.subTest(record=str(p.relative_to(LEGACY))):
                        f = legacy_facts(self, task, p.parent, legacy)
                        row, _, _ = self.row(task, f)
                        self.assertEqual(row['status'], legacy['status'])
                        seen += 1
        self.assertGreaterEqual(seen, 15)


def legacy_facts(tc: ReleaseCase, task: str, case: Path, legacy: dict) -> dict:
    """Host facts re-expressed from a legacy per-case record (the old row and its files)."""
    session = case if task == 'D12.2' else case / 'session'
    error = str(legacy.get('error') or '')
    execution = legacy.get('execution') if isinstance(legacy.get('execution'), dict) else None
    if task == 'D12.2' and (case / 'program_execution.json').is_file():
        execution = json.loads((case / 'program_execution.json').read_text())
    ledger_name = 'private_accounting.json' if task in ('D12.3', 'D12.5') else 'private_cost.json'
    ledger = None
    if (session / ledger_name).is_file():
        ledger = str(session / ledger_name)
    elif isinstance(legacy.get('accounting'), dict):
        ledger = tc.ledger(task, extra=legacy['accounting'])
    elif isinstance(legacy.get('cost'), dict):
        ledger = tc.ledger(task, extra=legacy['cost'])
    infra = [error] if any(k in error for k in ('UnitError', 'BackendError', 'Control command failed')) else []
    expired = 'Session expired' in error
    f = tc.facts(task, infrastructure_errors=infra,
                 program_exit_code=(execution or {}).get('exit_code', 0 if not expired else None),
                 program_timed_out=expired or (execution or {}).get('status') == 'timeout',
                 case_seconds_left_at_end=0.0 if expired else 1200.0 - float((execution or {}).get(
                     'elapsed_seconds', 1.0)) - 1.0,
                 result_file=str(case / 'frozen_result.json') if (case / 'frozen_result.json').is_file() else None,
                 result_refused=None if (case / 'frozen_result.json').is_file() else 'missing')
    f['target']['ledger'] = ledger
    return f


@unittest.skipUnless(HAVE_RELEASES and HAVE_S2, 'C4 D12 releases or the legacy f-d121-s2 run not present')
class TestJudgeLegacyS2(ReleaseCase):
    """f-d121-s2: the old harness's scripted D12.1 program, five completed cases, score 4.7619...
    Rebuilt from its frozen result (the program returns those records), judged by the release."""

    def build(self, cases_dir, *, infra_case=None, retry_case=None):
        cases_dir.mkdir(parents=True, exist_ok=True)
        for i in range(5):
            legacy_case = S2 / f'evaluation/case_{i}'
            legacy = json.loads((legacy_case / 'report.json').read_text())
            if retry_case == i:
                bad = self.facts('D12.1', infrastructure_errors=['program Pod start: synthetic'])
                prep = self.prepare('D12.1', i, cases_dir)
                self.call('D12.1', 'd12_case_row', {'facts': dict(bad, case_id=prep['case_id']),
                                                     'case_dir': prep['case_dir']})
                Path(prep['case_dir']).rename(cases_dir / f'case_{i}.infrastructure-1')
            f = legacy_facts(self, 'D12.1', legacy_case, legacy)
            if infra_case == i:
                f['infrastructure_errors'] = ['target copy-out: synthetic']
            prep = self.prepare('D12.1', i, cases_dir)
            snap_new = (Path(prep['session_dir']) / 'private_field_snapshot.json').read_bytes()
            snap_old = (legacy_case / 'session/private_field_snapshot.json').read_bytes()
            self.assertEqual(hashlib.sha256(snap_new).digest(), hashlib.sha256(snap_old).digest())
            out = self.call('D12.1', 'd12_case_row', {'facts': dict(f, case_id=prep['case_id']),
                                                      'case_dir': prep['case_dir']})
            self.assertEqual(out['row']['status'], 'infrastructure_error' if infra_case == i else legacy['status'])

    def program_from_legacy(self):
        records = json.loads((S2 / 'evaluation/case_0/frozen_result.json').read_text())
        text = scripted_program('D12.1', records)
        self.assertEqual(len(text.encode()), 388)          # legacy receipt: 'written 388'
        src = self.tmp / 's2prog'
        src.mkdir()
        (src / 'estimator.py').write_text(text)
        return self.call('D12.1', 'd12_freeze', {'submission_dir': str(src), 'out_dir': str(self.tmp / 's2frozen')})

    def judge(self, cases_dir, frozen, name):
        return self.call('D12.1', 'd12_judge', {'program_dir': str(Path(frozen['artifact']).parent),
                                                'cases_dir': str(cases_dir), 'work_dir': str(self.tmp / name),
                                                'program_sha256': frozen['sha256']})

    def test_reproduces_legacy_score_and_rules(self):
        legacy = json.loads((S2 / 'evaluation/judging/report.json').read_text())['judgment']
        frozen = self.program_from_legacy()
        self.assertTrue(frozen['ok'])
        self.build(self.tmp / 'cases')
        out = self.judge(self.tmp / 'cases', frozen, 'judge')
        self.assertTrue(out['ok'], out)
        self.assertEqual(out['score'], legacy['score'])
        self.assertEqual([(c['case_id'], c['status'], c['score']) for c in out['cases']],
                         [(c['case_id'], c['status'], c['score']) for c in legacy['cases']])
        self.assertEqual(out['metric_version'], legacy['metric_version'])
        # any infrastructure case -> no score
        self.build(self.tmp / 'cases-infra', infra_case=2)
        bad = self.judge(self.tmp / 'cases-infra', frozen, 'judge-infra')
        self.assertFalse(bad['ok'])
        self.assertIsNone(bad['score'])
        self.assertEqual(bad['status'], 'infrastructure_error')
        self.assertIn('Case 2 infrastructure', bad['error'])
        # a retried case (infrastructure attempt kept beside it) is judged on its final attempt
        self.build(self.tmp / 'cases-retry', retry_case=1)
        ok = self.judge(self.tmp / 'cases-retry', frozen, 'judge-retry')
        self.assertTrue(ok['ok'], ok)
        self.assertEqual(ok['score'], legacy['score'])
        self.assertEqual([a['attempt'] for a in ok['attempts_served']][:3], ['case_0', 'case_1.infrastructure-1', 'case_1'])
        # a frozen program that changed after the freeze is refused (verify_program before every case)
        prog = Path(frozen['path']) / 'estimator.py'
        prog.chmod(0o644)
        prog.write_text(prog.read_text() + '\n# changed\n')
        changed = self.judge(self.tmp / 'cases', frozen, 'judge-changed')
        self.assertFalse(changed['ok'])


@unittest.skipUnless(HAVE_RELEASES, 'C4 D12 releases not present')
class TestCaseTable(ReleaseCase):
    """Private case tables outside the release. Every table here is drawn
    with a test seed into the test directory; the real private tables are never read."""

    def table(self, task, seed=12345, tag='t9'):
        out = self.call(task, 'd12_make_cases', {'seed': seed, 'tag': tag})
        self.assertTrue(out['ok'], out)
        data = (json.dumps(out['table'], indent=2, sort_keys=True) + '\n').encode()
        p = self.tmp / 'tables' / f'{task}-{seed}-{self.n}.json'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        p.chmod(0o600)
        return out, {'path': str(p), 'sha256': hashlib.sha256(data).hexdigest()}

    def contract(self, task):
        from caesrbench.agentpod.tasks import d12
        pub = c4_release.release(task).public
        return json.loads((pub / 'src/caesrbench/tasks' / d12.MODULES[task] / 'field_contract.json').read_text())['fields']

    def test_make_cases_seeded_uniform_and_valid(self):
        for task in TASKS:
            fields = {f['binding']['key']: f for f in self.contract(task)}
            a, _ = self.table(task)
            b, _ = self.table(task)
            c, _ = self.table(task, seed=54321)
            self.assertEqual(a['table'], b['table'], task)                  # same seed, same table
            self.assertNotEqual(a['table']['cases'], c['table']['cases'], task)
            self.assertEqual(a['selection'], 'uniform-rejection-v1')
            self.assertEqual([x['id'] for x in a['table']['cases']], [f'{task}-t9-{i}' for i in range(5)])
            for case in a['table']['cases']:
                self.assertEqual(set(case['parameters']), set(fields), task)
                for k, v in case['parameters'].items():
                    self.assertIsInstance(v, float)
                    self.assertNotEqual(v, fields[k]['original'])
        for bad in ({'seed': '1'}, {'seed': 1, 'tag': '../x'}):
            with self.assertRaises(c4_host.C4HostError):
                self.call('D12.1', 'd12_make_cases', bad)

    def test_table_selects_the_cases_and_the_truth(self):
        task = 'D12.1'
        made, table = self.table(task)
        fields = self.contract(task)
        # preparation: the table's case, not the release's
        old = self.prepare(task, 2, self.tmp / 'old')
        self.assertEqual(old['case_id'], f'{task}-v2-2')
        cases = self.tmp / 'cases'
        cases.mkdir()
        for i, case in enumerate(made['table']['cases']):
            prep = self.call(task, 'd12_case_prepare', {'case_index': i, 'out_dir': str(cases / f'case_{i}'),
                                                        'case_table': table})
            self.assertEqual(prep['case_id'], f'{task}-t9-{i}')
            target = json.loads(Path(prep['private_target']).read_text())
            self.assertEqual(target, case['parameters'])
            self.assertNotIn(repr(case['parameters']['com_height']), json.dumps(prep))
            truth = [{k: f[k] for k in ('element', 'change_type', 'field')}
                     | dict(estimate=case['parameters'][f['binding']['key']]) for f in fields]
            facts = self.facts(task, result_file=self.result(json.dumps(truth).encode()))
            row = self.call(task, 'd12_case_row', {'facts': dict(facts, case_id=prep['case_id']),
                                                   'case_dir': prep['case_dir']})
            self.assertEqual(row['row']['status'], 'completed', row)
        frozen = self.program(task)

        def judge(name, **extra):
            return self.call(task, 'd12_judge', {'program_dir': str(Path(frozen['artifact']).parent),
                                                 'cases_dir': str(cases), 'work_dir': str(self.tmp / name),
                                                 'program_sha256': frozen['sha256'], **extra})
        out = judge('judge', case_table=table)
        self.assertTrue(out['ok'], out)
        self.assertEqual([c['case_id'] for c in out['cases']], [f'{task}-t9-{i}' for i in range(5)])
        self.assertAlmostEqual(out['score'], 100.0, places=6)           # the table's values are the truth
        # the same case directories judged against the release's cases do not pass as those cases
        try:
            other = judge('judge-release')
        except c4_host.C4HostError:
            other = {'ok': False, 'score': None}
        self.assertFalse(other['ok'] and other['score'] == out['score'])

    def test_table_refusals(self):
        task = 'D12.1'
        _, table = self.table(task)
        rel = c4_release.release(task)

        def prepare(name, case_table, t=task):
            return self.call(t, 'd12_case_prepare', {'case_index': 0, 'out_dir': str(self.tmp / name),
                                                     'case_table': case_table})
        with self.assertRaises(c4_host.C4HostError) as cm:           # not the pinned bytes
            prepare('pin', dict(table, sha256='0' * 64))
        self.assertIn('differs from its pin', str(cm.exception))
        self.assertFalse((self.tmp / 'pin' / 'session').exists())
        private = rel.root / 'private' / f'{task}.json'
        with self.assertRaises(c4_host.C4HostError):                 # a file inside the release
            prepare('inside', {'path': str(private), 'sha256': hashlib.sha256(private.read_bytes()).hexdigest()})
        with self.assertRaises(c4_host.C4HostError):                 # a relative path
            prepare('relative', dict(table, path='tables/x.json'))
        with self.assertRaises(c4_host.C4HostError):                 # another task's table
            prepare('other', table, t='D12.2')
        ok = prepare('ok', table)
        self.assertEqual(ok['case_id'], f'{task}-t9-0')


class TestCaseSource(unittest.TestCase):
    """c4_d12_cases: which hidden cases an evaluation uses; no silent fallback."""

    def setUp(self):
        from caesrbench.agentpod.tasks import c4_d12_cases as m
        self.m = m
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d12e-src-')
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.saved = (m.PIN_FILE, m.WORKSPACE, m.REPO, os.environ.pop(m.SOURCE_ENV, None))
        self.addCleanup(self.restore)
        m.WORKSPACE = m.REPO = self.tmp
        m.PIN_FILE = self.tmp / 'pins.json'
        (self.tmp / 'tables').mkdir()
        (self.tmp / 'tables/D12.1.json').write_text('{}')
        self.pins({'D12.1': {'file': 'D12.1.json', 'sha256': 'b' * 64}, 'D12.2': {'file': 'D12.2.json', 'sha256': 'c' * 64}})

    def restore(self):
        m = self.m
        m.PIN_FILE, m.WORKSPACE, m.REPO, env = self.saved
        os.environ.pop(m.SOURCE_ENV, None)
        if env is not None:
            os.environ[m.SOURCE_ENV] = env

    def pins(self, tables, **kw):
        data = {'schema': 'caesrbench-agentpod/c4-d12-case-tables/1', 'tag': 'v3', 'directory': 'tables',
                'tables': tables}
        data.update(kw)
        self.m.PIN_FILE.write_text(json.dumps(data))

    def test_sources(self):
        m = self.m
        want = {'path': str(self.tmp / 'tables/D12.1.json'), 'sha256': 'b' * 64, 'tag': 'v3'}
        self.assertEqual(m.case_table('D12.1'), want)                # the default is the table
        self.assertEqual(m.case_table('D12.1', 'table'), want)
        self.assertIsNone(m.case_table('D12.1', 'release'))
        os.environ[m.SOURCE_ENV] = 'release'
        self.assertIsNone(m.case_table('D12.1'))
        self.assertEqual(m.case_table('D12.1', 'table'), want)       # the argument wins over the environment
        os.environ[m.SOURCE_ENV] = 'newest'
        with self.assertRaises(ValueError):
            m.case_table('D12.1')

    def test_no_silent_fallback(self):
        m = self.m
        with self.assertRaises(FileNotFoundError):                   # pinned, but not on this machine
            m.case_table('D12.2')
        with self.assertRaises(ValueError):                          # not pinned
            m.case_table('D12.3')
        os.symlink(self.tmp / 'tables/D12.1.json', self.tmp / 'tables/D12.2.json')
        with self.assertRaises(FileNotFoundError):                   # a link is not a table
            m.case_table('D12.2')
        self.pins({'D12.1': {'file': '../D12.1.json', 'sha256': 'b' * 64}})
        with self.assertRaises(ValueError):
            m.case_table('D12.1')
        self.pins({}, schema='other')
        with self.assertRaises(ValueError):
            m.case_table('D12.1')

    def test_tracked_pin_file(self):
        """The tracked pins name five tables; the file carries no case values."""
        data = json.loads(self.saved[0].read_text())
        self.assertEqual(sorted(data['tables']), list(TASKS))
        for pin in data['tables'].values():
            self.assertEqual(set(pin), {'file', 'sha256'})
            self.assertRegex(pin['sha256'], r'^[0-9a-f]{64}$')
        self.assertNotIn('parameters', json.dumps(data))
        self.assertTrue(data['directory'].startswith('.cache/'))     # never a tracked path


@unittest.skipUnless(HAVE_RELEASES, 'C4 D12 releases not present')
class TestJudgeD122Cost(ReleaseCase):
    def test_cost_cross_check(self):
        frozen = self.program('D12.2')
        records = json.dumps(original_records('D12.2')).encode()
        for name, cost, ok in (('consistent', 150, True), ('inconsistent', 149, False)):
            cases = self.tmp / name
            cases.mkdir()
            for i in range(5):
                prep = self.prepare('D12.2', i, cases)
                f = self.facts('D12.2', result_file=self.result(records))
                f['target']['ledger'] = self.ledger('D12.2', 150, extra={'cost': cost})
                self.call('D12.2', 'd12_case_row', {'facts': dict(f, case_id=prep['case_id']),
                                                     'case_dir': prep['case_dir']})
            out = self.call('D12.2', 'd12_judge', {'program_dir': str(Path(frozen['artifact']).parent),
                                                    'cases_dir': str(cases), 'work_dir': str(self.tmp / f'j-{name}'),
                                                    'program_sha256': frozen['sha256']})
            self.assertEqual(out['ok'], ok, out)
            if not ok:
                self.assertIn('cost ledger', out['error'])
            else:
                self.assertEqual(len(out['cases']), 5)


# =========================================================================== orchestration (fake Pods)
class FakePodEnv:
    def __init__(self, name, log):
        self.pod_name, self.pod_uid, self.pvc_uids = name, 'uid-' + name, {f'{name}-work': 'pvc-' + name}
        self.log, self.files, self.max_transfer_bytes = log, {}, 1 << 30
        self.events = []

    async def exec(self, cmd, cwd=None, env=None, timeout_sec=None, **_):
        self.log.append(('exec', self.pod_name, cmd.split()[0]))
        out = ''
        if cmd.startswith('id -u'):
            out = '1000\n1000\n'
        elif 'sha256sum' in cmd and '/work/submission' in cmd:
            out = ''.join(f'{hashlib.sha256(d).hexdigest()}  ./{n}\n' for n, d in self.files.items()) + \
                ''.join(f'444 ./{n}\n' for n in self.files)
        elif 'probe.py' in cmd:
            good = {'target_port': 'connected', 'target_port_22': 'ConnectionRefusedError',
                    'target_port_7444': 'ConnectionRefusedError', 'external_1.1.1.1_443': 'ConnectionRefusedError',
                    'kubernetes_192.0.2.1_443': 'ConnectionRefusedError', 'dns_example.com': 'gaierror',
                    'session_open': {'status': 404}, 'session_status': {'status': 404},
                    'control_status': {'status': 404}, 'control_open_case': {'status': 404},
                    'rpc_get_time_before_open': {'status': 200, 'reply': {'ok': False, 'error': 'no_session'}}}
            out = 'WB_D12E_PROBE=' + json.dumps(good) + '\n'
        return SimpleNamespace(stdout=out, stderr='', return_code=0)

    async def put_file_bytes(self, path, data, mode=0o644):
        self.log.append(('put', self.pod_name, path))

    async def upload_dir(self, src, target):
        self.log.append(('upload_dir', self.pod_name, target))
        for p in Path(src).rglob('*'):
            if p.is_file():
                self.files[p.relative_to(src).as_posix()] = p.read_bytes()

    async def upload_file(self, src, target):
        self.log.append(('upload_file', self.pod_name, target))

    async def kill_all(self):
        self.log.append(('kill_all', self.pod_name))
        return 0


class FakeTarget:
    instances: list = []
    fail_close_first = False

    def __init__(self, task_id, case_bytes):
        self.task_id, self.case_bytes = task_id, case_bytes
        self.public_token = 't' * 40
        self.info = {'pod': {}}
        self.dir = None
        FakeTarget.instances.append(self)

    async def start(self, run):
        self.run = run
        self.dir = Path(run.run_dir) / 'c4_target'
        self.dir.mkdir(parents=True)
        name = f'wb-ap-{run.run_id}-target'
        self.log.append(('target_start', name))
        spec = {'spec': {'initContainers': [{'name': 'egress-fw', 'env': [{'name': 'WB_EGRESS', 'value': ''}]}]}}
        (self.dir / f'{name}.spec.json').write_text(json.dumps(spec))
        self.env = FakePodEnv(name, self.log)
        self.ip = '192.0.2.7'
        self.info['pod'] = {'name': name, 'uid': self.env.pod_uid}
        run.uids.setdefault('c4_target', {})['pods'] = {name: self.env.pod_uid}
        run.uids['c4_target']['pvcs'] = dict(self.env.pvc_uids)

        async def setup():
            self.log.append(('target_setup_done',))
        self._setup = asyncio.ensure_future(setup())
        return [(self.ip, 7443)]

    async def control(self, op, args=None, timeout=60):
        self.log.append(('control', op))
        if op == 'open_case':
            return {'status': 200, 'reply': {'ok': True, 'ready': True, 'ready_s': 3.0, 'seconds': 1200}}
        if op == 'close':
            led = {'actions': 4, 'resets': 0}
            return {'status': 200, 'reply': {'ok': True, 'finalized': {'ended_by': 'closed_by_harness'},
                                             'record': {'ended_by': 'closed_by_harness', 'ledger': led, 'detail': {},
                                                        'ready_s': 3.0, 'wall_seconds': 10.0}}}
        return {'status': 200, 'reply': {'ok': True}}

    async def _sh(self, cmd, timeout=60):
        return SimpleNamespace(stdout='', stderr='', return_code=0)

    async def stop(self, ended_by=None):
        self.log.append(('target_stop',))
        s = self.dir / 'files/sessions/1'
        s.mkdir(parents=True)
        (s / 'private_cost.json').write_text(json.dumps({'actions': 4, 'resets': 0}))
        (s / 'session.json').write_text(json.dumps({'ended_by': 'closed_by_harness'}))
        c = self.dir / 'files/.collect'
        c.mkdir(parents=True)
        (c / 'interactions.jsonl').write_text(json.dumps({'outcome': 'forwarded', 'request_id': 'a', 'session': 1}) + '\n')
        gone = {f'pod/{self.env.pod_name}={self.env.pod_uid}': True,
                **{f'pvc/{k}={v}': True for k, v in self.env.pvc_uids.items()}}
        return {'all_gone': True, 'confirmed_gone_by_uid': gone}


@unittest.skipUnless(HAVE_RELEASES, 'C4 D12 releases not present')
class TestOrchestration(unittest.TestCase):
    """D12Evaluation with fake Pods: every cluster call replaced; host release calls faked too."""

    def setUp(self):
        from caesrbench.agentpod.tasks import c4_d12_eval as ev
        self.ev = ev
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d12e-orch-')
        self.tmp = Path(self._tmp.name)
        self.log = []
        self.rows = []              # statuses served by the fake d12_case_row, in order
        self.rows_by_case = {}      # case index -> statuses (concurrent cases)
        self.prepare_raises = set()
        self.program_sleep = 0.0
        self.payloads = []          # (command, payload) of every fake host call
        self.table = None           # what the faked c4_d12_cases.case_table returns
        self.table_calls = []
        from caesrbench.agentpod.tasks import c4_d12_cases
        self._cases_mod, self._case_table_saved = c4_d12_cases, c4_d12_cases.case_table

        def case_table(task_id, source=None):
            self.table_calls.append((task_id, source))
            return self.table
        c4_d12_cases.case_table = case_table
        self._env_saved = os.environ.pop(ev.CASES_PARALLEL_ENV, None)
        from caesrbench.agentpod.tasks import c4_d12_efficiency
        self._scoring_saved = os.environ.pop(c4_d12_efficiency.SCORING_ENV, None)
        self.judge_actions = 10     # at or below every reference: efficiency 1, score = the judge's
        self.unconfirmed = set()
        FakeTarget.instances = []
        FakeTarget.log = self.log
        self.saved = {n: getattr(ev, n) for n in ('start_offline_pod', 'pod_ip', 'stop_pod', 'run_limited',
                                                  'copy_out', 'D12CaseTarget', 'c4_host')}
        test = self

        async def start_offline_pod(*, name, egress=(), ph=None, uids=None, env_holder=None, **kw):
            test.log.append(('program_pod_start', name, list(egress)))
            spec = {'spec': {'initContainers': [{'name': 'egress-fw', 'env': [
                {'name': 'WB_EGRESS', 'value': ' '.join(f'{ip},{p}' for ip, p in egress)}]}]}}
            (ph.run_dir / f'{name}.spec.json').write_text(json.dumps(spec))
            env = FakePodEnv(name, test.log)
            uids.setdefault('pods', {})[name] = env.pod_uid
            uids.setdefault('pvcs', {}).update(env.pvc_uids)
            return env

        async def pod_ip(kube, env):
            return '192.0.2.7', 'node-a'

        async def stop_pod(env, kube, run_id):
            test.log.append(('stop_pod', env.pod_name))
            ok = env.pod_name not in test.unconfirmed
            return {'all_gone': ok, 'confirmed_gone_by_uid': {f'pod/{env.pod_name}={env.pod_uid}': ok,
                                                              **{f'pvc/{k}={v}': True for k, v in env.pvc_uids.items()}}}

        async def run_limited(env, argv, *, seconds, cwd='/work', log_dir=None, log_name='command', **_):
            test.log.append(('run_limited', env.pod_name, ' '.join(argv), round(seconds)))
            if test.program_sleep:
                await asyncio.sleep(test.program_sleep)
            test.log.append(('kill_all', env.pod_name))
            return {'exit_code': 0, 'seconds': 2.0, 'timed_out': False, 'leftover_processes_after_kill': 0}

        async def copy_out(env, root, names, dest, **kw):
            test.log.append(('copy_out', env.pod_name, names))
            Path(dest).mkdir(parents=True, exist_ok=True)
            (Path(dest) / names[0]).write_text('[]')
            return {names[0]: {'files': 1, 'bytes': 2}}

        class Host:
            TIMEOUTS = c4_host.TIMEOUTS

            @staticmethod
            def run_entry(rel, command, payload, out_dir, timeout=None):
                Path(out_dir).mkdir(parents=True, exist_ok=False)
                test.log.append(('host', command))
                test.payloads.append((command, payload))
                if command == 'd12_freeze':
                    d = Path(payload['out_dir'])
                    (d / 'program').mkdir(parents=True)
                    (d / 'program/estimator.py').write_text('x = 1\n')
                    return {'ok': True, 'kind': 'directory', 'sha256': 's' * 64, 'path': str(d / 'program'),
                            'artifact': str(d / 'artifact.json'),
                            'deliver': {'source': str(d / 'program'), 'target': '/work/submission', 'type': 'dir'}}
                if command == 'd12_case_prepare':
                    if payload['case_index'] in test.prepare_raises:
                        raise RuntimeError(f'synthetic prepare failure {payload["case_index"]}')
                    d = Path(payload['out_dir'])
                    (d / 'session').mkdir(parents=True)
                    (d / 'session/private_target.json').write_text('{"k": 1}')
                    from caesrbench.agentpod.tasks import d12
                    w = rel.root / d12.WORKERS[payload['task_id']]
                    return {'ok': True, 'case_id': f'{payload["task_id"]}-v2-{payload["case_index"]}',
                            'case_dir': str(d), 'session_dir': str(d / 'session'),
                            'private_target': str(d / 'session/private_target.json'),
                            'private_target_sha256': hashlib.sha256(b'{"k": 1}').hexdigest(),
                            'worker': str(w), 'worker_sha256': hashlib.sha256(w.read_bytes()).hexdigest()}
                if command == 'd12_case_row':
                    idx = int(payload['facts']['case_id'].rsplit('-', 1)[1])
                    if idx in test.rows_by_case:
                        q = test.rows_by_case[idx]
                        status = q.pop(0) if q else 'completed'
                    else:
                        status = test.rows.pop(0) if test.rows else 'completed'
                    test.facts.append(payload['facts'])
                    infra = status == 'infrastructure_error'
                    return {'ok': True, 'row': {'status': status, 'infrastructure_class': infra,
                                                'cleanup_confirmed': payload['facts']['cleanup_confirmed'],
                                                'error': 'x' if infra else None}}
                if command == 'd12_judge':
                    # the judge's report (only the fields the harness's D12 scoring reads)
                    work = Path(payload['work_dir'])
                    work.mkdir(parents=True, exist_ok=True)
                    cases = [{'case_id': f'D12.1-v2-{i}', 'status': 'completed', 'accuracy': 0.125, 'score': 12.5,
                              'actions': test.judge_actions, 'resets': 0, 'cost': test.judge_actions,
                              'records_estimate_marker': 'hidden-estimate-x'} for i in range(5)]
                    (work / 'report.json').write_text(json.dumps(
                        {'task_id': 'D12.1', 'evaluation': {'judgment': {'status': 'completed', 'score': 12.5,
                                                                          'cases': cases}}}))
                    return {'ok': True, 'status': 'completed', 'score': 12.5,
                            'cases': [{'case_id': f'D12.1-v2-{i}', 'status': 'completed', 'score': 12.5}
                                      for i in range(5)]}
                raise AssertionError(command)

        self.facts = []
        ev.start_offline_pod, ev.pod_ip, ev.stop_pod = start_offline_pod, pod_ip, stop_pod
        ev.run_limited, ev.copy_out, ev.D12CaseTarget, ev.c4_host = run_limited, copy_out, FakeTarget, Host
        from caesrbench.agentpod.tasks import d11, d12
        self.saved_mods = {(d11, 'base_materials'): d11.base_materials, (d12, 'prepare_runtime'): d12.prepare_runtime,
                           (d11, 'check_material_sources'): d11.check_material_sources}
        src = self.tmp / 'material-src'
        src.mkdir()

        class M:
            def __init__(self, target):
                self.target, self.sources = target, [SimpleNamespace(path=str(src))]

            def mount(self, host):
                return self
        self.material_overrides = []        # overrides map of every faked base_materials call

        def base_materials(rel, overrides=None):
            test.material_overrides.append(None if overrides is None else dict(overrides))
            return [M('/public'), M('/opt/python')]
        d11.base_materials = base_materials
        d12.prepare_runtime = lambda host, task, names=(): [M('/opt/caesrbench/runtime/bin')]
        d11.check_material_sources = lambda rel, mats: None

    def tearDown(self):
        self._cases_mod.case_table = self._case_table_saved
        os.environ.pop(self.ev.CASES_PARALLEL_ENV, None)
        if self._env_saved is not None:
            os.environ[self.ev.CASES_PARALLEL_ENV] = self._env_saved
        from caesrbench.agentpod.tasks import c4_d12_efficiency
        os.environ.pop(c4_d12_efficiency.SCORING_ENV, None)
        if self._scoring_saved is not None:
            os.environ[c4_d12_efficiency.SCORING_ENV] = self._scoring_saved
        for n, v in self.saved.items():
            setattr(self.ev, n, v)
        for (mod, n), v in self.saved_mods.items():
            setattr(mod, n, v)
        self._tmp.cleanup()

    def evaluate(self, cases=None, name='run', **kw):
        sub = self.tmp / 'sub'
        sub.mkdir(exist_ok=True)
        return asyncio.run(self.ev.D12Evaluation('D12.1', **kw).evaluate(sub, self.tmp / name, cases=cases,
                                                                         order_id='c4-d12e-test', kube=object()))

    def test_d12_scoring_efficiency_default(self):
        """The task score is the harness's efficiency score over the judge's
        accuracy and actions; evidence in d12_scoring.json, nothing of the estimates copied."""
        from caesrbench.agentpod.tasks import c4_d12_efficiency as eff
        self.judge_actions = 100                        # D12.1 reference 50: efficiency 0.5
        out = self.evaluate(name='eff')
        self.assertTrue(out['ok'], out.get('error'))
        t = eff.load_table()
        want = 100 * 0.125 * (0.6 + 0.4 * (t['tasks']['D12.1']['reference'] / 100))
        self.assertAlmostEqual(out['score'], want, places=12)
        self.assertEqual(out['accuracy_only_score'], 12.5)
        self.assertEqual(out['scoring'], {'mode': 'efficiency', 'formula': t['version'],
                                          'table_sha256': t['sha256'], 'evidence': 'd12_scoring.json'})
        ev_file = json.loads((self.tmp / 'eff/d12_scoring.json').read_text())
        self.assertEqual(ev_file['score'], out['score'])
        self.assertEqual([c['actions'] for c in ev_file['cases']], [100] * 5)
        self.assertNotIn('hidden-estimate-x', (self.tmp / 'eff/d12_scoring.json').read_text())
        self.assertNotIn('hidden-estimate-x', (self.tmp / 'eff/evaluation.json').read_text())

    def test_d12_scoring_accuracy_is_unchanged(self):
        from caesrbench.agentpod.tasks import c4_d12_efficiency as eff
        self.judge_actions = 100
        os.environ[eff.SCORING_ENV] = 'accuracy'
        out = self.evaluate(name='acc')
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual(out['score'], 12.5)
        self.assertNotIn('scoring', out)
        self.assertNotIn('accuracy_only_score', out)
        self.assertFalse((self.tmp / 'acc/d12_scoring.json').exists())
        out = self.evaluate(name='acc2', scoring='accuracy')
        self.assertNotIn('scoring', out)

    def test_d12_scoring_errors_leave_no_score(self):
        from caesrbench.agentpod.tasks import c4_d12_efficiency as eff
        os.environ[eff.SCORING_ENV] = 'fancy'           # refused before any Pod
        out = self.evaluate(name='bad-mode')
        self.assertFalse(out['ok'])
        self.assertIsNone(out['score'])
        self.assertEqual(out['pods'], 0)
        os.environ.pop(eff.SCORING_ENV)
        self.judge_actions = -1                         # an action count that is not a count
        out = self.evaluate(name='bad-actions')
        self.assertFalse(out['ok'])
        self.assertIsNone(out['score'])
        self.assertIn('EfficiencyError', out['error'])

    def test_order_egress_and_kill_before_close(self):
        out = self.evaluate(cases=['D12.1-v2-0'])
        self.assertTrue(out['ok'], out.get('error'))
        self.assertTrue(out['partial'])
        self.assertIsNone(out['score'])
        self.assertTrue(out['cleanup_all_gone'])
        names = [e[0] for e in self.log]
        order = ['target_start', 'program_pod_start', 'target_setup_done', 'run_limited', 'kill_all', 'copy_out']
        idx = [names.index(n) for n in order]
        self.assertEqual(idx, sorted(idx), self.log)
        controls = [e[1] for e in self.log if e[0] == 'control']
        self.assertEqual(controls, ['open_case', 'close'])
        self.assertLess(names.index('kill_all'), [i for i, e in enumerate(self.log) if e == ('control', 'close')][0])
        self.assertLess([i for i, e in enumerate(self.log) if e == ('control', 'open_case')][0], names.index('run_limited'))
        start = [e for e in self.log if e[0] == 'program_pod_start'][0]
        self.assertEqual(start[2], [('192.0.2.7', 7443)])
        run = [e for e in self.log if e[0] == 'run_limited'][0]
        self.assertIn('-m caesrbench.tasks.d12_common.submission_runner --task D12.1', run[2])
        self.assertLessEqual(run[3], 1200)
        self.assertEqual(self.facts[0]['target']['rpc_outcomes'], {'forwarded': 1})
        self.assertEqual(out['cases_brief'][0]['case_id'], 'D12.1-v2-0')
        brief = json.dumps(out['cases_brief'])
        self.assertNotIn('"k"', brief)
        copies = [e for e in self.log if e[0] == 'copy_out']
        self.assertEqual(copies, [('copy_out', copies[0][1], ['result.json'])])
        self.assertTrue(copies[0][1].endswith('-program'))

    def test_program_pod_public_overrides(self):
        """The program Pod's /public: the client, the task documents of overrides/<task>/ (TASK.md,
        INTERFACE.md, instruction_config.json) and overrides/<task>.eval/manifest.json,
        nothing else; a missing manifest fails before any Pod."""
        from caesrbench.agentpod.tasks import c4_public_manifest as pm, d12
        out = self.evaluate(cases=['D12.1-v2-0', 'D12.1-v2-3'])
        self.assertTrue(out['ok'], out.get('error'))
        client = d12.CLIENT_PATHS['D12.1']
        want = {client: d12.OVERRIDES / 'D12.1' / client,
                **{rel: d12.OVERRIDES / 'D12.1' / rel for rel in ('TASK.md', 'INTERFACE.md', 'instruction_config.json')},
                'manifest.json': d12.OVERRIDES / 'D12.1.eval' / 'manifest.json'}
        self.assertEqual(self.material_overrides, [want, want])
        for p in want.values():
            self.assertTrue(p.is_file())
        self.assertEqual(json.loads(want['manifest.json'].read_text())['files'][client],
                         hashlib.sha256(want[client].read_bytes()).hexdigest())
        # missing manifest: refused before freezing or any Pod
        self.material_overrides.clear()
        self.log.clear()
        saved = pm.eval_override_path
        pm.eval_override_path = lambda task: self.tmp / 'missing' / 'manifest.json'
        try:
            out = self.evaluate(cases=['0'], name='nomanifest')
        finally:
            pm.eval_override_path = saved
        self.assertFalse(out['ok'])
        self.assertIn('FileNotFoundError', out['error'])
        self.assertIn('manifest.json missing', out['error'])
        self.assertEqual((self.material_overrides, self.log, out['pods']), ([], [], 0))

    def test_full_evaluation_and_retry_bookkeeping(self):
        self.rows = ['completed', 'infrastructure_error', 'completed', 'infrastructure_error', 'infrastructure_error',
                     'infrastructure_error', 'completed']
        out = self.evaluate(name='full')
        # case 1 retried once, case 3 retried once (2 retries used), case 3's second failure is final
        self.assertEqual(out['retries'], 2)
        st = [(b['case_index'], b['status'], b['attempts']) for b in out['cases_brief']]
        self.assertEqual(st, [(0, 'completed', 1), (1, 'completed', 2), (2, 'infrastructure_error', 2),
                              (3, 'infrastructure_error', 1), (4, 'completed', 1)])
        cases = sorted(p.name for p in (self.tmp / 'full/cases').iterdir())
        self.assertIn('case_1.infrastructure-1', cases)
        self.assertIn('case_2.infrastructure-2', cases)
        self.assertEqual(out['score'], 12.5)            # the fake judge; the real one refuses (test above)
        self.assertEqual(out['pods'], 14)

    def test_unconfirmed_uid_is_not_clean(self):
        orig = FakeTarget.start

        async def start(this, run):
            r = await orig(this, run)
            self.unconfirmed.add(f'wb-ap-{run.run_id}-program')
            return r
        FakeTarget.start = start
        try:
            out = self.evaluate(cases=['0'], name='unclean')
        finally:
            FakeTarget.start = orig
        self.assertFalse(out['cleanup_all_gone'])
        self.assertFalse(self.facts[0]['cleanup_confirmed'])

    def test_case_source_reaches_prepare_and_judge(self):
        # the release's published cases: no table in any host call
        out = self.evaluate(name='release')
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['case_source'], out['case_table_sha256']), ('release', None))
        self.assertEqual(self.table_calls, [('D12.1', None)])
        self.assertTrue(all('case_table' not in pl for _, pl in self.payloads))
        # the pinned private table: handed to case preparation and to the judge, to nothing else
        self.payloads.clear()
        self.table = {'path': str(self.tmp / 'private-tables/D12.1.json'), 'sha256': 'a' * 64, 'tag': 'v3'}
        out = self.evaluate(name='table')
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['case_source'], out['case_table_sha256']), ('table', 'a' * 64))
        want = {'path': self.table['path'], 'sha256': 'a' * 64}
        by = {}
        for command, pl in self.payloads:
            by.setdefault(command, []).append(pl.get('case_table'))
        self.assertEqual(by['d12_case_prepare'], [want] * 5)
        self.assertEqual(by['d12_judge'], [want])
        self.assertEqual(set(by['d12_freeze'] + by['d12_case_row']), {None})
        # the table's path and contents appear nowhere in the evaluation record
        text = (self.tmp / 'table/evaluation.json').read_text()
        self.assertNotIn('private-tables', text)
        # nothing from the tables' directory may become program-Pod material
        e = self.ev.D12Evaluation('D12.1')
        e.rel, e.run_dir, e._case_table = SimpleNamespace(root=self.tmp / 'rel'), self.tmp / 'r', want
        bad = SimpleNamespace(target='/x', sources=[SimpleNamespace(path=str(self.tmp / 'private-tables/D12.2.json'))])
        with self.assertRaises(AssertionError):
            e._check_program_sources([bad])
        # case names of any table version are accepted for a partial evaluation
        self.assertEqual(e._indices(['D12.1-v3-4', 'D12.1-v2-1', '0']), [0, 1, 4])
        with self.assertRaises(ValueError):
            e._indices(['D12.2-v3-0'])

    def test_invalid_program_and_source_assertions(self):
        ev = self.ev
        e = ev.D12Evaluation('D12.1')
        e.rel = SimpleNamespace(root=self.tmp / 'rel')
        e.run_dir = self.tmp / 'r'
        bad = SimpleNamespace(target='/x', sources=[SimpleNamespace(path=str(self.tmp / 'rel/private/D12.1.json'))])
        with self.assertRaises(AssertionError):
            e._check_program_sources([bad])
        bad = SimpleNamespace(target='/x', sources=[SimpleNamespace(path=str(self.tmp / 'r/cases/case_0/session'))])
        with self.assertRaises(AssertionError):
            e._check_program_sources([bad])
        self.assertEqual(ev.probe_verdict({'target_port': 'connected'})['ok'], False)

    def test_interaction_facts(self):
        rows = [{'outcome': 'forwarded', 'request_id': 'a'}, {'outcome': 'invalid_request', 'reason': 'malformed json',
                                                              'relay_protocol': True},
                {'outcome': 'invalid_request', 'reason': 'op must be a string', 'relay_protocol': False},
                {'outcome': 'forwarded', 'request_id': 'wb-probe-reset'}, {'kind': 'session', 'op': 'control_close'}]
        f = self.ev.interaction_facts(rows)
        self.assertEqual(f['rpc_outcomes'], {'forwarded': 1, 'invalid_request': 2})
        self.assertEqual(f['protocol_error']['rows'], 1)
        self.assertEqual(f['forwarded_by_old_relay']['rows'], 1)

    # ------------------------------------------------------------ concurrent cases
    def counting(self, parallel=None):
        """An evaluation whose run_case records how many cases are active at once."""
        ev, state = self.ev, {'active': 0, 'max': 0, 'starts': [], 'ends': []}

        class Counting(ev.D12Evaluation):
            async def run_case(this, i, case_dir, attempt):
                state['active'] += 1
                state['max'] = max(state['max'], state['active'])
                state['starts'].append((i, attempt))
                try:
                    await asyncio.sleep(0.05)
                    return await ev.D12Evaluation.run_case(this, i, case_dir, attempt)
                finally:
                    state['active'] -= 1
                    state['ends'].append((i, attempt))
        e = Counting('D12.1') if parallel is None else Counting('D12.1', parallel)
        return e, state

    def run_eval(self, e, name, cases=None):
        sub = self.tmp / 'sub'
        sub.mkdir(exist_ok=True)
        return asyncio.run(e.evaluate(sub, self.tmp / name, cases=cases, order_id='c4-off-b-test', kube=object()))

    def tree(self, name, rid):
        root = self.tmp / name
        return sorted(str(p.relative_to(root)).replace(rid, 'RID') for p in root.rglob('*'))

    def assert_all_stopped(self):
        starts = [e[1] for e in self.log if e[0] == 'program_pod_start']
        stops = [e[1] for e in self.log if e[0] == 'stop_pod']
        self.assertEqual(sorted(starts), sorted(stops))
        self.assertEqual(sum(1 for e in self.log if e[0] == 'target_start'),
                         sum(1 for e in self.log if e[0] == 'target_stop'))

    def test_parallel_one_unchanged(self):
        e1, s1 = self.counting()
        out1 = self.run_eval(e1, 'seq-default')
        os.environ[self.ev.CASES_PARALLEL_ENV] = '1'
        e2, s2 = self.counting(parallel=4)        # the environment overrides the constructor
        out2 = self.run_eval(e2, 'seq-env')
        for out, s in ((out1, s1), (out2, s2)):
            self.assertTrue(out['ok'], out.get('error'))
            self.assertEqual(out['cases_parallel'], 1)
            self.assertEqual(s['max'], 1)
            self.assertEqual(s['starts'], [(i, 0) for i in range(5)])
            self.assertEqual(s['ends'], s['starts'])
            self.assertEqual([r['case_index'] for r in out['case_times']], list(range(5)))
            for a, b in zip(out['case_times'], out['case_times'][1:]):
                self.assertLessEqual(a['end_s'], b['start_s'])
        self.assertEqual(self.tree('seq-default', e1.rid), self.tree('seq-env', e2.rid))
        strip = ('timings', 'pods_dir')
        self.assertEqual([{k: v for k, v in b.items() if k not in strip} for b in out1['cases_brief']],
                         [{k: v for k, v in b.items() if k not in strip} for b in out2['cases_brief']])
        self.assertEqual(set(out1) ^ set(out2), set())

    def test_parallel_three_of_five(self):
        e0, _ = self.counting()
        self.run_eval(e0, 'seq')
        self.facts.clear()
        e, s = self.counting(parallel=3)
        out = self.run_eval(e, 'par')
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual((out['cases_parallel'], out['score'], out['retries'], out['pods']), (3, 12.5, 0, 10))
        self.assertEqual(s['max'], 3)
        self.assertEqual(sorted(s['starts']), [(i, 0) for i in range(5)])
        self.assertEqual([b['case_index'] for b in out['cases_brief']], list(range(5)))
        self.assertEqual([b['case_id'] for b in out['cases_brief']], [f'D12.1-v2-{i}' for i in range(5)])
        judged = ('score', 'judged_status')         # added to the briefs after the file (as sequential)
        self.assertEqual(json.loads((self.tmp / 'par/cases_brief.json').read_text()),
                         json.loads(json.dumps([{k: v for k, v in b.items() if k not in judged}
                                                for b in out['cases_brief']], default=str)))
        self.assertEqual([r['case_index'] for r in out['case_times']], list(range(5)))
        overlap = [(a, b) for a in out['case_times'] for b in out['case_times']
                   if a['case_index'] < b['case_index'] and a['start_s'] < b['end_s'] and b['start_s'] < a['end_s']]
        self.assertTrue(overlap)
        # judge after every case: the judge call is the last host call
        self.assertEqual([x for x in self.log if x[0] == 'host'][-1], ('host', 'd12_judge'))
        self.assertTrue(out['cleanup_all_gone'])
        self.assert_all_stopped()
        self.assertEqual(self.tree('seq', e0.rid), self.tree('par', e.rid))      # same files, same places
        for i in range(5):
            facts = json.loads((self.tmp / f'par/pods/case_{i}_a0/facts.json').read_text())
            self.assertEqual(facts['case_id'], f'D12.1-v2-{i}')
            self.assertTrue((self.tmp / f'par/cases/case_{i}/session/private_target.json').is_file())
            rec = json.loads((self.tmp / f'par/pods/case_{i}_a0/case_record.json').read_text())
            self.assertIn(f'-{e.rid}-c{i}a0-program', rec['program_pod']['name'])
            self.assertIn(f'-{e.rid}-c{i}a0-target', rec['target_pod']['name'])
        names = [x[1] for x in self.log if x[0] in ('program_pod_start', 'target_start')]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(out['uids']['pods']), 10)

    def test_parallel_shared_retry_budget(self):
        self.rows_by_case = {i: ['infrastructure_error'] for i in range(4)}
        e, s = self.counting(parallel=5)
        out = self.run_eval(e, 'retry')
        self.assertEqual(s['max'], 5)
        self.assertEqual(out['retries'], 2)
        attempts = {b['case_index']: (b['status'], b['attempts']) for b in out['cases_brief']}
        self.assertEqual(sorted(attempts), list(range(5)))
        self.assertEqual(sum(1 for st, n in attempts.values() if n == 2 and st == 'completed'), 2)
        self.assertEqual(sum(1 for st, n in attempts.values() if n == 1 and st == 'infrastructure_error'), 2)
        self.assertEqual(attempts[4], ('completed', 1))
        kept = sorted(p.name for p in (self.tmp / 'retry/cases').iterdir() if '.infrastructure-' in p.name)
        self.assertEqual(sorted(k.rsplit('-', 1)[1] for k in kept), ['1', '2'])
        self.assertEqual(len([x for x in s['starts'] if x[1] == 1]), 2)
        for i, att in s['starts']:
            if att == 1:        # a retry starts only after its failed attempt ended (cleanup confirmed)
                self.assertLess(s['ends'].index((i, 0)), s['starts'].index((i, 1)))
        self.assertEqual(out['pods'], 14)
        self.assertTrue(out['cleanup_all_gone'])
        self.assert_all_stopped()

    def test_parallel_case_raises_others_cleaned(self):
        self.prepare_raises = {1}
        self.program_sleep = 0.2
        e, s = self.counting(parallel=2)
        out = self.run_eval(e, 'raise')
        self.assertFalse(out['ok'])
        self.assertIsNone(out['score'])
        self.assertIn('case 1', out['error'])
        self.assertIn('synthetic prepare failure 1', out['error'])
        self.assertNotIn('judge', out)
        self.assertEqual([b['case_index'] for b in out['cases_brief']], [0])
        self.assertEqual(out['cases_skipped_after_error'], [2, 3, 4])
        self.assertEqual(s['active'], 0)
        self.assertTrue(out['cleanup_all_gone'])
        self.assert_all_stopped()
        self.assertEqual(out['pods'], 2)
        self.assertEqual([r['case_index'] for r in out['case_times']], [0, 1])
        self.assertIn('error', out['case_times'][1])
        self.assertTrue((self.tmp / 'raise/evaluation.json').is_file())

    def test_parallel_cancelled_cleans_up(self):
        self.program_sleep = 30.0
        e, s = self.counting(parallel=3)
        sub = self.tmp / 'sub'
        sub.mkdir(exist_ok=True)

        async def main():
            t = asyncio.create_task(e.evaluate(sub, self.tmp / 'cancel', order_id='c4-off-b-test', kube=object()))
            for _ in range(500):
                if sum(1 for x in self.log if x[0] == 'run_limited') >= 3:
                    break
                await asyncio.sleep(0.01)
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t
        asyncio.run(main())
        self.assertEqual(sum(1 for x in self.log if x[0] == 'run_limited'), 3)
        self.assertEqual(s['active'], 0)
        self.assertEqual(len([x for x in self.log if x[0] == 'program_pod_start']), 3)
        self.assert_all_stopped()
        self.assertEqual(len(e.created['pods']), 6)
        self.assertTrue(self.ev.all_created_confirmed(e.created, e.cleanups))
        self.assertTrue(all(c.get('all_gone') for c in e.cleanups))

    def test_cases_parallel_setting(self):
        ev, env = self.ev, self.ev.CASES_PARALLEL_ENV
        self.assertEqual(ev.cases_parallel_setting(), 1)
        self.assertEqual(ev.cases_parallel_setting(4), 4)
        for raw, want in (('1', 1), ('5', 5), (' 3 ', 3), ('2\n', 2)):
            os.environ[env] = raw
            self.assertEqual(ev.cases_parallel_setting(4), want, raw)
        for raw in ('0', '6', '10', '-1', '1.5', 'abc', '', ' ', '05', '+2', '3x'):
            os.environ[env] = raw
            with self.assertRaises(ValueError, msg=raw):
                ev.cases_parallel_setting()
        os.environ.pop(env)
        for bad in (0, 6, True, 2.0, '2', None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                ev.cases_parallel_setting(bad)
        os.environ[env] = '7'
        out = self.evaluate(name='bad-env')
        self.assertFalse(out['ok'])
        self.assertIn(env, out['error'])
        self.assertTrue(out['cleanup_all_gone'])
        self.assertEqual(out['pods'], 0)
        self.assertEqual(self.log, [])


class TestCaseTargetEvidence(unittest.TestCase):
    """``target_valid`` of the case-mode companion (no development deadline exists)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d12e-tv-')
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def companion(self, cls, name, ended_by='closed_by_harness', deadline=123.4, failure=False):
        c = cls('D12.1', b'{}') if cls.__name__ == 'D12CaseTarget' else cls('D12.1')
        c.dir = self.tmp / name
        s = c.dir / 'files' / 'sessions' / '1'
        s.mkdir(parents=True)
        (s / 'feedback.json').write_text(json.dumps({'ok': True, 'session': 1, 'state': 'closed', 'ended_by': ended_by,
                                                     'actions': 1, 'resets': 0, 'wall_seconds': 3.0, 'seconds': 600}))
        (s / 'session.json').write_text(json.dumps({'session': 1, 'ended_by': ended_by, 'mode': 'case',
                                                    'deadline_monotonic': deadline, 'infrastructure_failure': failure,
                                                    'ledger': {'actions': 1}}))
        if failure:
            (s / 'infrastructure_failure.json').write_text('{}')
        (c.dir / 'files' / '.collect').mkdir(parents=True)
        rows = [{'time': 1.0, 'op': 'reset', 'outcome': 'forwarded', 'session': 1, 'reply_ok': False,
                 'reply_error': 'reset_disabled'},
                {'time': 2.0, 'outcome': 'invalid_request', 'session': 1, 'reason': 'malformed json',
                 'relay_protocol': True}]
        (c.dir / 'files' / '.collect' / 'interactions.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
        c.env = object()
        c.info['status_at_stop'] = {'ready': True}
        return c

    def test_case_mode_target_valid(self):
        from caesrbench.agentpod.tasks import c4_d12_eval as ev
        from caesrbench.agentpod.tasks.c4_target_d12 import C4RehearsalCompanion
        for ended_by in ('closed_by_harness', 'finish', 'deadline'):
            c = self.companion(ev.D12CaseTarget, 'ok-' + ended_by, ended_by=ended_by)
            out = c.evidence()
            self.assertTrue(out['target_valid'], out.get('case_target_check'))
            self.assertIsNone(c.deadline_set_at)
            self.assertEqual(out['interactions']['unexpected_keys'], [])
        for name, kw in (('failure', dict(failure=True)), ('target-failure', dict(ended_by='target_failure')),
                         ('no-deadline', dict(deadline=None))):
            c = self.companion(ev.D12CaseTarget, name, **kw)
            self.assertFalse(c.evidence()['target_valid'], name)
        c = self.companion(ev.D12CaseTarget, 'no-session')
        shutil.rmtree(c.dir / 'files' / 'sessions')
        self.assertFalse(c.evidence()['target_valid'])
        # development mode unchanged: the development deadline decides; case-mode keys stay unexpected
        dev = self.companion(C4RehearsalCompanion, 'dev')
        self.assertFalse(dev.evidence()['target_valid'])
        dev.deadline_set_at = 1.0
        out = dev.evidence()
        self.assertEqual(out['interactions']['unexpected_keys'], ['reason', 'relay_protocol'])
        self.assertFalse(out['target_valid'])


if __name__ == '__main__':
    unittest.main()
