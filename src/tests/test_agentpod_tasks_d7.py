"""D7.1-D7.5 online single-episode tasks for the agent-in-Pod harness. Model-free, no cluster."""
from __future__ import annotations

import asyncio
import copy
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from caesrbench import site_config
from types import SimpleNamespace

from caesrbench.agentpod import instruction, sim_pod
from caesrbench.agentpod.tasks import c3_online, d7, registry
from caesrbench.agentpod.tasks.c3_online import (OnlineC3Task, OnlineResultCheck, OnlineSimCompanion,
                                                 WorldResultError, check_world_result, read_world_result)

REPO = Path(__file__).resolve().parents[2]
TASKS_DIR = REPO / 'src/caesrbench/agentpod/tasks'
OVERRIDES = TASKS_DIR / 'overrides'
FAKE = TASKS_DIR / 'c3_fake_online.py'
SCRIPTS = {name: TASKS_DIR / f'c3_fake_d7_{name}.json' for name in ('finish', 'wfinish', 'deadline')}
TIDS = ('D7.1', 'D7.2', 'D7.3', 'D7.4', 'D7.5')
LEGACY = site_config.ARCHIVE_ROOT / 'c3_legacy/D7'
LEGACY_RUNS = {'d71-overlay-r3-training-agent-v1': ('D7.1', 15.0), 'd71-overlay-r5-training-agent-v1': ('D7.1', 15.0),
               'd72-overlay-r5-training-agent-v1': ('D7.2', 0.0), 'd73-overlay-r6-training-agent-v1': ('D7.3', 0.0),
               'd74-overlay-r7-training-agent-v1': ('D7.4', 20.0), 'd75-overlay-r7-training-agent-v1': ('D7.5', 20.0)}
PROFILES = {'D7.1': 'd71-mixer-quick-service-dev-v1', 'D7.2': 'd72-g1-getup-online-dev-v3',
            'D7.3': 'd73-bdouble-checkpoints-online-dev-v4', 'D7.4': 'd74-fetch-recovery-online-dev-v2',
            'D7.5': 'd75-g1-table-tennis-online-dev-v12'}
HAVE_REC = all(p.is_dir() for p in d7.PREPARED.values())

FORBIDDEN_TASK = re.compile(r'Reminders|20, 40 and 50|3600-second|3600 s|submit tool|submit 工具|initial time notice|'
                            r'mailbox')
FORBIDDEN_MD = re.compile(r'Reminders|20, 40 and 50|20,40|20/40|每 ?20 分钟|每经过 20 分钟|3600|6000|submit tool|'
                          r'submit 工具|initial time notice|mailbox|inspect_image|gVisor|finish/submit|or submit|'
                          r'\(or submit\)|budget\.json (?:wall|的实际)|\bPIL\b')
# sentences of the originals that had to change (rules 1-4)
OLD_STATEMENT = re.compile(r'budget\.json|[Rr]emind|提醒|3600|6000|submit|inspect_image|crop is|gVisor|`process` tool|'
                           r'Polling uses byte offsets|Time notices|background processes do not persist|foreground terminal commands|'
                           r'Do not rely on background child processes|inside the guest|'
                           # D7.1 stated its old efficiency reference step count (the
                           # sentence is removed; tests/test_agentpod_c3_reference_not_disclosed.py)
                           r'参考时长尺度为 100 秒仿真时间（5000 actions），不是回合硬上限。|'
                           # D7.2's image example used PIL, which the agent runtime does not have
                           r'from PIL import Image|Image\.fromarray')


def public_dir(tid):
    return d7.PREPARED[tid] / 'task/package/public'


def sentences(text):
    return [s for s in re.split(r'(?<=[.!?])\s+|(?<=。)', text) if s.strip()]


def legacy_result(tid):
    good = {'task_id': tid, 'profile': PROFILES[tid], 'mode': 'online', 'valid': True, 'episode_id': 'e' * 32,
            'termination_reason': 'finish', 'score': 15.0, 'success': False, 'control_ticks': 4508}
    return good


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='d7test-'))

    def tearDown(self):
        shutil.rmtree(self.tmp)


# ---------------------------------------------------------------------------- result checks
class CheckWorldResultTests(unittest.TestCase):
    @unittest.skipUnless(LEGACY.is_dir(), 'legacy D7 records not on this host')
    def test_legacy_records(self):
        for run, (tid, score) in LEGACY_RUNS.items():
            with self.subTest(run):
                base = LEGACY / run / 'development'
                result = read_world_result(base / 'handoff/outputs/world-result.json')
                term = json.loads((base / 'terminal.json').read_text())
                # terminal.json is the old controller's summary ({reason, last_complete_action, ...}), not the
                # __terminate terminal; the old decode compared its reason and last action with the result.
                self.assertEqual(term['reason'], result['termination_reason'])
                self.assertEqual(term['last_complete_action'], result['control_ticks'])
                for terminal in (None, copy.deepcopy(result)):
                    out = check_world_result(result, terminal, task_id=tid, profile=PROFILES[tid])
                    self.assertTrue(out['ok'], out['problems'])
                    self.assertEqual((out['status'], out['score'], out['termination_reason'], out['success']),
                                     ('evaluated', score, 'finish', False))
                    self.assertEqual(out['control_ticks'], result['control_ticks'])

    def test_negative_table(self):
        tid = 'D7.1'
        cases = {
            'valid_false': (dict(valid=False), 'infrastructure_error'),
            'valid_missing': (dict(valid=None), 'infrastructure_error'),
            'reason_not_allowed': (dict(termination_reason='agent_fault'), 'infrastructure_error'),
            'no_episode': (dict(episode_id=None), 'incomplete'),
            'no_reason': (dict(termination_reason=''), 'incomplete'),
            'score_nan': (dict(score=math.nan), 'rejected'),
            'score_101': (dict(score=101), 'rejected'),
            'score_negative': (dict(score=-0.5), 'rejected'),
            'score_bool': (dict(score=True), 'rejected'),
            'score_string': (dict(score='15'), 'rejected'),
            'score_none': (dict(score=None), 'rejected'),
            'success_int': (dict(success=1), 'rejected'),
            'success_none': (dict(success=None), 'rejected'),
            'ticks_negative': (dict(control_ticks=-1), 'rejected'),
            'ticks_bool': (dict(control_ticks=True), 'rejected'),
            'wrong_task': (dict(task_id='D7.2'), 'rejected'),
            'wrong_profile': (dict(profile='d71-other'), 'rejected'),
            'wrong_mode': (dict(mode='offline'), 'rejected'),
        }
        for name, (change, status) in cases.items():
            with self.subTest(name):
                r = dict(legacy_result(tid), **change)
                out = check_world_result(r, None, task_id=tid, profile=PROFILES[tid])
                self.assertFalse(out['ok'])
                self.assertEqual(out['status'], status)
                self.assertIsNone(out['score'])
                self.assertIsNone(out['success'])
                self.assertTrue(out['problems'])
        r = legacy_result(tid)
        other = dict(r, score=0.0)
        out = check_world_result(r, other, task_id=tid, profile=PROFILES[tid])
        self.assertEqual((out['ok'], out['status']), (False, 'rejected'))
        self.assertFalse(check_world_result([r], None, task_id=tid, profile=PROFILES[tid])['ok'])

    def invalid(self, tid, fault, reason='simulator_failure'):
        r = dict(legacy_result(tid), valid=False, status='invalid', score=None, success=False,
                 termination_reason=reason)
        if fault is not None:
            r['fault'] = fault
        return r

    def test_invalid_episode_numerical_guard_is_agent_invalid(self):
        """the task's numerical guard text in the world result's fault -> agent_invalid."""
        guards = {'D7.2': ('RuntimeError', 'Numerical fault; not a scored physical failure', 'numerical_guard'),
                  'D7.3': ('FloatingPointError', 'MuJoCo warning or non-finite state', 'numerical_guard'),
                  'D7.4': ('RuntimeError', 'nonfinite qvel', 'nonfinite_state'),
                  'D7.5': ('RuntimeError', 'ball_speed_outside_validated_envelope', 'speed_envelope')}
        for tid, (typ, msg, kind) in guards.items():
            with self.subTest(tid):
                r = self.invalid(tid, {'type': typ, 'message': msg, 'completed_tick': 7, 'qpos': [None]})
                out = check_world_result(r, dict(r), task_id=tid, profile=PROFILES[tid])
                self.assertFalse(out['ok'])
                self.assertEqual(out['status'], 'agent_invalid')
                self.assertEqual((out['invalid_cause']['cause'], out['invalid_cause']['kind'],
                                  out['invalid_cause']['stage']), ('agent', kind, 'online_episode'))
                self.assertIn(msg, out['invalid_cause']['basis'])
                self.assertIsNone(out['score'])

    def test_invalid_episode_without_guard_text_stays_infrastructure(self):
        cases = {'D7.1': (None, 'invalid'),                                   # D7.1 keeps no fault text
                 'D7.3': ({'type': 'RuntimeError', 'message': 'Trusted service ended an invalid run'},
                          'simulator_failure'),
                 'D7.4': ({'type': 'RuntimeError', 'message': 'renderer returned an invalid depth frame'},
                          'simulator_failure'),
                 'D7.2': ({'type': 'RuntimeError', 'message': 'Numerical fault; not a scored physical failure'},
                          'finish'),                                          # guard text but not a fault end
                 'D7.5': ({'type': 'RuntimeError', 'message': 'invalid_simulation: TimeoutError'}, 'simulator_failure')}
        for tid, (fault, reason) in cases.items():
            with self.subTest(tid):
                out = check_world_result(self.invalid(tid, fault, reason), None, task_id=tid, profile=PROFILES[tid])
                self.assertEqual(out['status'], 'infrastructure_error')
                self.assertNotIn('invalid_cause', out)
        # identity checks come first, unchanged
        r = dict(self.invalid('D7.5', {'type': 'RuntimeError', 'message': 'invalid_simulation'}), task_id='D7.4')
        out = check_world_result(r, None, task_id='D7.5', profile=PROFILES['D7.5'])
        self.assertEqual(out['status'], 'rejected')
        self.assertNotIn('invalid_cause', out)

    def test_limits_and_edges(self):
        tid = 'D7.4'
        for reason in ('stage_timeout', 'resource_limit'):
            r = dict(legacy_result(tid), termination_reason=reason)
            out = check_world_result(r, dict(r), task_id=tid, profile=PROFILES[tid])
            self.assertEqual((out['ok'], out['status'], out['score']), (True, 'resource_limit', 15.0))
        for reason in ('success', 'finish', 'agent_stop'):
            out = check_world_result(dict(legacy_result(tid), termination_reason=reason, success=reason == 'success'),
                                     None, task_id=tid, profile=PROFILES[tid])
            self.assertEqual(out['status'], 'evaluated')
        for score in (0, 100, 0.0, 100.0):
            out = check_world_result(dict(legacy_result(tid), score=score), None, task_id=tid, profile=PROFILES[tid])
            self.assertTrue(out['ok'])
            self.assertIsInstance(out['score'], float)


class ReadWorldResultTests(Tmp):
    def test_read(self):
        p = self.tmp / 'world-result.json'
        p.write_text(json.dumps(legacy_result('D7.1')))
        self.assertEqual(read_world_result(p)['score'], 15.0)
        link = self.tmp / 'link.json'
        link.symlink_to(p)
        with self.assertRaises(WorldResultError):
            read_world_result(link)
        with self.assertRaises(WorldResultError):
            read_world_result(self.tmp)
        with self.assertRaises(WorldResultError):
            read_world_result(self.tmp / 'missing.json')
        big = self.tmp / 'big.json'
        big.write_text('{"a": "' + 'x' * (1 << 20) + '"}')
        with self.assertRaises(WorldResultError):
            read_world_result(big)
        self.assertEqual(read_world_result(big, max_bytes=2 << 20)['a'][:1], 'x')
        for name, text in (('dup', '{"score": 1, "score": 2}'), ('nested_dup', '{"a": {"b": 1, "b": 1}}'),
                           ('nan', '{"score": NaN}'), ('inf', '{"score": Infinity}'), ('list', '[1]'),
                           ('bad', '{"score": '), ('empty', '')):
            with self.subTest(name):
                f = self.tmp / f'{name}.json'
                f.write_text(text)
                with self.assertRaises(WorldResultError):
                    read_world_result(f)


# ---------------------------------------------------------------------------- companion (no cluster)
class FakeSim:
    def __init__(self, result=None, audit_bytes=None, present_after=0, fail_first=0):
        self.files = {}
        self.result = result
        self.present_after, self.fail_first = present_after, fail_first
        self.checks = 0
        self.controls, self.collects = [], []
        self.audit_bytes = audit_bytes
        if result is not None and present_after == 0:
            self.files['world-result.json'] = json.dumps(result).encode()

    def _out(self, rc=0, stdout=b''):
        return SimpleNamespace(returncode=rc, stdout=stdout, stderr=b'')

    def sh(self, script, *args, stdin=None, timeout=120):
        if 'WB_PRESENT' in script:
            self.checks += 1
            if self.checks <= self.fail_first:
                return self._out(1, b'')
            if self.result is not None and self.checks > self.present_after:
                self.files['world-result.json'] = json.dumps(self.result).encode()
            return self._out(0, b'WB_PRESENT\n' if self.files.get('world-result.json') else b'WB_ABSENT\n')
        if 'WB_SIZE' in script:
            if self.audit_bytes is None:
                return self._out(0, b'WB_ABSENT\n')
            data = self.files.setdefault('world-audit.json', b'{"actions": []}')
            sha = hashlib.sha256(data).hexdigest()
            return self._out(0, f'WB_SIZE {self.audit_bytes}\n{sha}  {args[0]}\n'.encode())
        raise AssertionError(script)

    def control(self, request, timeout=150):
        self.controls.append(request)
        if request['op'] == '__terminate':
            term = dict(self.result, termination_reason=request['reason'])
            self.files['world-result.json'] = json.dumps(term).encode()
            return {'ok': True, 'terminal': term}
        return {'ok': True, 'deadline_epoch': request.get('deadline_epoch'), 'set_with_seconds_left': 1}

    def collect(self, dest, names=(), max_bytes=256 << 20):
        self.collects.append((tuple(names), max_bytes))
        present = [n for n in names if n in self.files]
        if not present:
            raise RuntimeError('collect failed (rc=2): tar: empty archive')
        if sum(len(self.files[n]) for n in present) > max_bytes:
            raise RuntimeError('download exceeded')
        for n in present:
            (Path(dest) / n).parent.mkdir(parents=True, exist_ok=True)
            (Path(dest) / n).write_bytes(self.files[n])
        return sorted(str(p.relative_to(dest)) for p in Path(dest).rglob('*') if p.is_file())


class FakeKube:
    def __init__(self):
        self.calls = []

    def get_uid(self, name, kind):
        self.calls.append(('get_uid', name, kind))
        return 'pvc-uid'

    def delete(self, name, uid, kind):
        self.calls.append(('delete', name, uid, kind))
        return True

    def confirm_gone(self, name, uid, kind, timeout):
        self.calls.append(('confirm_gone', name, uid, kind))
        return True


class CompanionTests(Tmp):
    def companion(self, tid='D7.1', **sim_kw):
        task = OnlineC3Task(task_id=tid, prepared=self.tmp / 'nowhere')
        c = OnlineSimCompanion(task, control_probe_at=())
        events = []
        c.run = SimpleNamespace(run_dir=self.tmp, uids={}, log=lambda event, **f: events.append((event, f)))
        c.kube = FakeKube()
        c.sim = FakeSim(result=dict(legacy_result(tid)), **sim_kw)
        c.identity = {'protocol_version': 'harbor-c3-runtime-v1', 'contract_sha256': 'c' * 64}
        c.ctx = {'profile': PROFILES[tid]}
        c.name_, c.uid = 'wb-ap-x-sim', 'pod-uid'
        c.events = events
        return c

    def test_reason_per_ended_by(self):
        want = {'finish': 'finish', 'cli_exit': 'finish', 'deadline': 'stage_timeout', None: 'infrastructure_error',
                'error': 'infrastructure_error'}
        status = {'finish': 'evaluated', 'stage_timeout': 'resource_limit',
                  'infrastructure_error': 'infrastructure_error'}
        for ended_by, reason in want.items():
            with self.subTest(ended_by=ended_by):
                c = self.companion(present_after=10 ** 6)
                out = asyncio.run(c.stop(ended_by=ended_by))
                terms = [r for r in c.sim.controls if r['op'] == '__terminate']
                self.assertEqual([r['reason'] for r in terms], [reason])
                on = c.info['online']
                self.assertEqual(on['terminate'], {'sent': True, 'reason': reason, 'ok': True})
                self.assertEqual(on['ended_by'], ended_by)
                self.assertEqual(on['terminal']['termination_reason'], reason)
                self.assertEqual(on['result_check']['status'], status[reason])
                self.assertEqual(on['result_check']['ok'], reason != 'infrastructure_error')
                self.assertTrue(out['all_gone'])
                self.assertEqual(json.loads((self.tmp / 'online_result.json').read_text()), on)
                self.assertIn(('delete', 'wb-ap-x-sim', 'pod-uid', 'pod'), c.kube.calls)

    def test_no_terminate_when_world_ended(self):
        # flag set by the watcher
        c = self.companion()
        c._mark_ended()
        self.assertEqual(c.end_requested(), 'world_ended')
        asyncio.run(c.stop('companion'))
        self.assertEqual(c.sim.controls, [])
        on = c.info['online']
        self.assertFalse(on['terminate']['sent'])
        self.assertIsNone(on['terminal'])
        self.assertTrue(on['world_ended_seen_utc'])
        self.assertEqual((on['result_check']['ok'], on['result_check']['score']), (True, 15.0))
        # file found by the final check in stop()
        c = self.companion()
        self.assertIsNone(c.end_requested())
        asyncio.run(c.stop('deadline'))
        self.assertEqual(c.sim.controls, [])
        self.assertTrue(c.info['online']['world_ended_at_stop'])
        self.assertEqual(c.info['online']['result_check']['status'], 'evaluated')

    def test_stop_without_argument(self):
        c = self.companion(present_after=10 ** 6)
        asyncio.run(c.stop())
        self.assertEqual(c.info['online']['terminate']['reason'], 'infrastructure_error')
        self.assertIsNone(c.info['online']['ended_by'])

    def test_agent_processes_record_before_terminate(self):
        # no phases.jsonl: unknown (None); __terminate still sent and the fact recorded
        c = self.companion(present_after=10 ** 6)
        asyncio.run(c.stop('finish'))
        on = c.info['online']
        self.assertIsNone(on['agent_processes_confirmed_stopped'])
        self.assertTrue(on['terminate']['sent'])
        self.assertTrue(on['terminate_without_confirmed_agent_stop'])
        self.assertIn('terminate_without_confirmed_agent_stop', [e for e, _ in c.events])
        for confirmed, remaining in ((True, 0), (False, 2)):
            with self.subTest(confirmed=confirmed):
                (self.tmp / 'phases.jsonl').write_text(
                    json.dumps({'event': 'phase_end', 't': 1}) + '\n'
                    + json.dumps({'event': c3_online.AGENT_STOP_EVENT, 't': 2, 'utc': 'u', 'remaining': 9,
                                  'confirmed': False}) + '\n'
                    + json.dumps({'event': c3_online.AGENT_STOP_EVENT, 't': 3, 'utc': 'u',
                                  'remaining': remaining, 'confirmed': confirmed}) + '\nnot json\n')
                c = self.companion(present_after=10 ** 6)
                asyncio.run(c.stop('finish'))
                on = c.info['online']
                self.assertIs(on['agent_processes_confirmed_stopped'], confirmed)
                self.assertEqual(on['agent_processes_before_stop'],
                                 {'utc': 'u', 'remaining': remaining, 'confirmed': confirmed})
                self.assertEqual([r['op'] for r in c.sim.controls], ['__terminate'])
                self.assertIs(on['terminate_without_confirmed_agent_stop'], not confirmed)

    def test_audit_over_copy_limit_recorded_not_copied(self):
        c = self.companion(audit_bytes=c3_online.AUDIT_COPY_MAX_BYTES + 1)
        asyncio.run(c.stop('finish'))
        audit = c.info['online']['audit']
        self.assertEqual((audit['bytes'], audit['copied']), (c3_online.AUDIT_COPY_MAX_BYTES + 1, False))
        self.assertEqual(len(audit['sha256']), 64)
        self.assertNotIn(('world-audit.json',), [n for n, _ in c.sim.collects])
        self.assertFalse((self.tmp / 'simulator/world-audit.json').exists())
        self.assertEqual(c.sim.collects[0], (('world-result.json',), 1 << 20))
        c = self.companion(audit_bytes=1000)
        asyncio.run(c.stop('finish'))
        self.assertTrue(c.info['online']['audit']['copied'])
        self.assertTrue((self.tmp / 'simulator/world-audit.json').is_file())

    def test_result_missing_or_oversized(self):
        c = self.companion(present_after=10 ** 6)
        c.sim.result = dict(c.sim.result, blob='x' * (1 << 20))
        out = asyncio.run(c.stop('finish'))
        self.assertIn('collect_result_error', out)
        self.assertEqual(c.info['online']['result_check']['status'], 'missing_result')
        self.assertFalse(c.info['online']['result_check']['ok'])

    def test_watcher(self):
        c = self.companion(present_after=2, fail_first=1)
        self.assertIsNone(c.end_requested())

        async def go():
            t = asyncio.create_task(c._watch(interval=0.01))
            await asyncio.wait_for(t, 5)
        asyncio.run(go())
        self.assertEqual(c.end_requested(), 'world_ended')
        self.assertEqual(c.watch_errors, 1)
        self.assertIn('world_watch_error', [e for e, _ in c.events])

    def test_watcher_started_on_clock_and_cancelled_by_stop(self):
        import contextlib
        c = self.companion(present_after=10 ** 6)

        @contextlib.contextmanager
        def phase(name):
            yield

        async def agent_probe(*args, **kwargs):
            return {'rc': 0, 'ok': True, 'uid': 1000}
        # Activation and the agent-side probe are covered by the next test; here only the watcher.
        c.run.phase = phase
        c._probe_env = object()
        c._activate = lambda deadline_epoch: {'reply_ok': True}
        c._agent_probe = agent_probe

        async def go():
            await c.on_clock_start(1e10)
            self.assertIsNotNone(c._watcher)
            await asyncio.sleep(0)
            await c.stop('finish')
            await asyncio.sleep(0)
            return c._watcher
        w = asyncio.run(go())
        self.assertTrue(w.done())

    def test_activation_at_clock_start_then_watcher(self):
        """before_clock only probes (``not_started``); on_clock_start sends
        __harbor_prepare + __activate with the session's remaining seconds, probes again, then
        the D7 watcher starts."""
        import contextlib
        import time as _time
        c = self.companion(present_after=10 ** 6)
        c.ctx.update(protocol_version='harbor-c3-runtime-v1', contract_sha256='c' * 64)
        c.bridge = {'session_id': 's', 'request_sha256': 'r'}
        phases = []

        @contextlib.contextmanager
        def phase(name):
            phases.append(name)
            yield
        c.run.phase = phase
        base_control = c.sim.control

        def control(request, timeout=150):
            if request['op'] == '__harbor_prepare':
                c.sim.controls.append(request)
                return {'ok': True, 'sample': {'remote_monotonic': 1.0}}
            if request['op'] == '__activate':
                c.sim.controls.append(request)
                rem = request['harbor_activation']['remaining_at_receipt']
                return {'ok': True, 'remaining_seconds': rem - 0.01, 'deadline_monotonic': 1.0 + rem}
            return base_control(request, timeout)
        c.sim.control = control

        class Env:
            async def put_file_bytes(self, path, data):
                pass

            async def exec(self, cmd, cwd=None, timeout_sec=None):
                if 'sdk_probe_pre.py' in cmd:
                    out = 'WB_SDK_PRE_PROBE=' + json.dumps({'ok': False, 'error_code': 'not_started', 'uid': 1000})
                else:
                    out = 'WB_SDK_PROBE=' + json.dumps({'ok': True, 'uid': 1000})
                return SimpleNamespace(return_code=0, stdout=out, stderr='')

        async def ready():
            return None

        async def go():
            c._setup = asyncio.create_task(ready())
            await c.before_clock(Env())
            self.assertEqual(c.sim.controls, [])
            self.assertIsNone(c._watcher)
            await c.on_clock_start(_time.time() + 200)
            self.assertIsNotNone(c._watcher)
            await c.stop('finish')
        asyncio.run(go())
        ops = [r['op'] for r in c.sim.controls]
        self.assertEqual(ops[:2], ['__harbor_prepare', '__activate'])
        self.assertAlmostEqual(c.info['activation']['remaining_at_receipt_sent'], 200, delta=1)
        self.assertFalse(c.info['activation']['sim_clock_capped'])
        self.assertIn('sim_activate', phases)
        self.assertTrue(c.info['agent_sdk_probe']['after_activation']['ok'])

    def test_validate(self):
        ok, why = self.companion().validate(self.tmp)
        self.assertFalse(ok)
        self.assertIn('no submission', why)


# ---------------------------------------------------------------------------- task definition
class OnlineTaskTests(Tmp):
    def test_runtime_root_and_manifest(self):
        rt = self.tmp / 'runtime'
        rt.mkdir()
        (rt / 'manifest.json').write_text('{"files": {}}')
        sha = hashlib.sha256((rt / 'manifest.json').read_bytes()).hexdigest()
        prep = self.tmp / 'prep'
        prep.mkdir()
        (prep / 'static-config.json').write_text(json.dumps({'runtime': {'directory': str(rt), 'manifest_sha256': sha}}))
        task = OnlineC3Task(task_id='D7.3', prepared=prep)
        self.assertEqual(task.runtime_root, rt)
        self.assertEqual(task.case_id, 'live_episode')
        self.assertEqual(task.check_runtime(), [])
        (rt / 'manifest.json').write_text('{"files": {"x": 1}}')
        self.assertIn('differs', task.check_runtime()[0])
        shutil.rmtree(rt)
        self.assertIn('missing', task.check_runtime()[0])
        (prep / 'static-config.json').write_text('{}')
        self.assertIn('unreadable', task.check_runtime()[0])

    def test_has_submission_handling(self):
        if d7.has_submission_field():
            self.skipTest('TaskSpec.has_submission present; covered by the registry test')
        ok, why = d7.no_submission(self.tmp)
        self.assertFalse(ok)
        self.assertIn('no submission', why)

    @unittest.skipUnless(HAVE_REC, 'prepared D7 packages not on this host')
    def test_registry(self):
        for tid in TIDS:
            with self.subTest(tid):
                spec = registry.get_task(tid)
                self.assertEqual(spec.task_id, tid)
                self.assertIsInstance(spec.evaluation, OnlineResultCheck)
                self.assertEqual(Path(spec.evaluation.prepared), d7.PREPARED[tid])
                pub = [m for m in spec.materials if m.target == '/public'][0]
                self.assertEqual(Path(pub.sources[0].path), public_dir(tid))
                for name in ('c3_rpc.py', 'TASK.md', 'AGENT_INSTRUCTIONS.md', 'INTERFACE.md', 'budget.json'):
                    self.assertIn(name, pub.overrides)
                self.assertNotIn('public_check.py', pub.overrides)
                self.assertEqual(spec.instruction_paths, [OVERRIDES / tid / 'TASK.md',
                                                          OVERRIDES / tid / 'AGENT_INSTRUCTIONS.md'])
                task = OnlineC3Task(task_id=tid, prepared=d7.PREPARED[tid])
                py = [m for m in spec.materials if m.target == '/opt/python'][0]
                self.assertEqual(Path(py.sources[0].path), task.runtime_root / 'payload/base_runtime/opt/python')
                self.assertIn('no submission file', spec.runtime_note)
                self.assertFalse(spec.validate(self.tmp)[0])
                if d7.has_submission_field():
                    self.assertIs(spec.has_submission, False)
                comp = spec.companions(SimpleNamespace(run_dir=self.tmp, seconds=900))
                self.assertEqual(len(comp), 1)
                self.assertIsInstance(comp[0], OnlineSimCompanion)
                self.assertEqual(comp[0].control_probe_at, (60.0, 600.0))
                self.assertEqual(comp[0].task.case_id, 'live_episode')
                chk = spec.check()
                if task.runtime_root.is_dir():
                    self.assertTrue(chk['ok'], chk['problems'])
                    self.assertEqual(set(chk['overrides']['/public']),
                                     {'c3_rpc.py'} | {p.name for p in (OVERRIDES / tid).iterdir()})
                else:
                    self.assertFalse(chk['ok'])
                    self.assertTrue(any('runtime directory missing' in p for p in chk['problems']))

    @unittest.skipUnless(HAVE_REC, 'prepared D7 packages not on this host')
    def test_d71_spec_check(self):
        task = OnlineC3Task(task_id='D7.1', prepared=d7.PREPARED['D7.1'])
        if not task.runtime_root.is_dir():
            self.skipTest('D7.1 runtime not restored')
        self.assertEqual(task.check_runtime(), [])
        chk = d7.online_spec('D7.1').check()
        self.assertTrue(chk['ok'], chk['problems'])

    @unittest.skipUnless(HAVE_REC, 'prepared D7 packages not on this host')
    def test_instruction(self):
        for tid in TIDS:
            with self.subTest(tid):
                text = instruction.instruction_for(registry.get_task(tid), 1200, 600)
                task_part = text.split(instruction.TASK_HEADER, 1)[1]
                self.assertIsNone(FORBIDDEN_TASK.search(task_part), FORBIDDEN_TASK.search(task_part))
                self.assertIn('caesrbench-finish', task_part)
                self.assertIn('Client.finish()', text)

    @unittest.skipUnless(HAVE_REC, 'prepared D7 packages not on this host')
    def test_no_syntax_gate_and_preface_unchanged(self):
        """D7 has no submission, so no submit-time syntax gate; the preface is byte for byte the
        no-submission one."""
        for tid in TIDS:
            with self.subTest(tid):
                spec = registry.get_task(tid)
                self.assertIsNone(spec.submission_python)
                self.assertIsNone(spec.submission_check)
                texts = [p.read_text() for p in spec.instruction_paths]
                for fl in (None, 600):
                    text = instruction.instruction_for(spec, 1200, 600, fl)
                    self.assertEqual(text, instruction.build_instruction(
                        texts, seconds=1200, remind_lead=600, runtime_note=spec.runtime_note,
                        has_submission=spec.has_submission, finish_lead=fl, syntax_check=False))
                    self.assertIn(instruction.NO_SUBMISSION, text)
                    self.assertNotIn(instruction.ACCEPTED_MEANS_SYNTAX, text)
                    self.assertNotIn('caesrbench-check', text)


# ---------------------------------------------------------------------------- text overrides
@unittest.skipUnless(HAVE_REC, 'prepared D7 packages not on this host')
class TextOverrideTests(unittest.TestCase):
    def test_markdown(self):
        for tid in TIDS:
            mds = sorted((OVERRIDES / tid).glob('*.md'))
            self.assertTrue({'TASK.md', 'AGENT_INSTRUCTIONS.md', 'INTERFACE.md'} <= {p.name for p in mds})
            self.assertIn('caesrbench-finish', (OVERRIDES / tid / 'AGENT_INSTRUCTIONS.md').read_text())
            for p in mds:
                with self.subTest(f'{tid}/{p.name}'):
                    new = p.read_text()
                    self.assertIsNone(FORBIDDEN_MD.search(new), FORBIDDEN_MD.search(new))
                    orig = sentences((public_dir(tid) / p.name).read_text())
                    kept = set(sentences(new))
                    changed = [s for s in orig if s not in kept]
                    self.assertTrue(changed)
                    self.assertEqual([s for s in changed if not OLD_STATEMENT.search(s)], [])
                    self.assertGreaterEqual(1 - len(changed) / len(orig), 0.70)

    def test_example_code_imports_only_what_the_agent_runtime_has(self):
        """Python examples in the Markdown the agent gets import only the standard library, the
        packages of the agent runtime (``/opt/python`` site-packages) and the modules in ``/public``."""
        import ast
        seen = {}
        for tid in TIDS:
            task = OnlineC3Task.development_budget(task_id=tid, prepared=d7.PREPARED[tid])
            site = task.runtime_root / 'payload/base_runtime/opt/python/lib/python3.12/site-packages'
            self.assertTrue(site.is_dir(), site)
            have = set(sys.stdlib_module_names) | {p.name.split('.')[0] for p in site.iterdir()}
            have |= {p.stem for p in public_dir(tid).glob('*.py')}
            self.assertIn('numpy', have)
            self.assertNotIn('PIL', have)           # the reason for this test: no image library in the runtime
            for p in public_dir(tid).glob('*.md'):
                eff = OVERRIDES / tid / p.name
                text = (eff if eff.exists() else p).read_text()
                for block in re.findall(r'```python\n(.*?)```', text, re.S):
                    for node in ast.walk(ast.parse(block)):
                        mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                            [node.module] if isinstance(node, ast.ImportFrom) else []
                        for mod in mods:
                            seen.setdefault(tid, set()).add(mod.split('.')[0])
                            self.assertIn(mod.split('.')[0], have, f'{tid}/{p.name}: import {mod}')
        self.assertIn('c3_client', seen['D7.2'])

    def test_d72_image_example_writes_a_valid_png(self):
        """The standard-library PNG writer of D7.2's INTERFACE.md example round-trips an RGB array."""
        import struct
        import zlib
        import numpy as np
        text = (OVERRIDES / 'D7.2/INTERFACE.md').read_text()
        blocks = [b for b in re.findall(r'```python\n(.*?)```', text, re.S) if 'def write_png' in b]
        self.assertEqual(len(blocks), 1)
        head = blocks[0].split('client = Client()')[0].replace('from c3_client import Client, observation_from, rgbd\n', '')
        ns = {}
        exec(compile(head, 'D7.2/INTERFACE.md example', 'exec'), ns)
        rgb = np.random.default_rng(7).integers(0, 256, size=(37, 53, 3), dtype=np.uint8)
        tmp = Path(tempfile.mkdtemp(prefix='d72png-', dir=os.environ.get('TMPDIR') or None))
        self.addCleanup(shutil.rmtree, tmp, True)
        for arr in (rgb, rgb[:, ::-1]):                     # also a non-contiguous view
            ns['write_png'](tmp / 'x.png', arr)
            raw = (tmp / 'x.png').read_bytes()
            self.assertEqual(raw[:8], b'\x89PNG\r\n\x1a\n')
            pos, chunks = 8, []
            while pos < len(raw):
                n, tag = struct.unpack('>I4s', raw[pos:pos + 8])
                data = raw[pos + 8:pos + 8 + n]
                self.assertEqual(struct.unpack('>I', raw[pos + 8 + n:pos + 12 + n])[0], zlib.crc32(tag + data))
                chunks.append((tag, data))
                pos += 12 + n
            self.assertEqual([c[0] for c in chunks], [b'IHDR', b'IDAT', b'IEND'])
            self.assertEqual(struct.unpack('>IIBBBBB', chunks[0][1]), (53, 37, 8, 2, 0, 0, 0))
            rows = np.frombuffer(zlib.decompress(chunks[1][1]), dtype=np.uint8).reshape(37, 1 + 53 * 3)
            self.assertFalse(rows[:, 0].any())              # filter type 0 on every row
            self.assertTrue(np.array_equal(rows[:, 1:].reshape(37, 53, 3), arr))

    def test_unchanged_markdown_has_no_old_statements(self):
        for tid in TIDS:
            for p in public_dir(tid).glob('*.md'):
                if not (OVERRIDES / tid / p.name).exists():
                    self.assertIsNone(FORBIDDEN_MD.search(p.read_text()), p)
                    self.assertIsNone(re.search(r'submit|提醒|[Rr]emind|budget\.json', p.read_text()), p)

    def test_budget(self):
        for tid in TIDS:
            with self.subTest(tid):
                raw = (OVERRIDES / tid / 'budget.json').read_bytes()
                new, old = json.loads(raw), json.loads((public_dir(tid) / 'budget.json').read_text())
                self.assertEqual(json.dumps(new, sort_keys=True, separators=(',', ':')).encode() + b'\n', raw)
                self.assertNotIn('reminder_elapsed_seconds', new['harbor_execution'])
                self.assertEqual(new['harbor_execution'].pop('reminder_remaining_seconds'), [600])
                old['harbor_execution'].pop('reminder_elapsed_seconds')
                self.assertEqual(new, old)


# ---------------------------------------------------------------------------- fake agent
class FakeAgentTests(unittest.TestCase):
    def load_fake(self):
        spec = importlib.util.spec_from_file_location('wb_test_c3_fake_online', FAKE)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_scripts(self):
        modes = {}
        for name, path in SCRIPTS.items():
            script = json.loads(path.read_text())
            ops = [s['op'] for s in script['steps']]
            self.assertNotIn('submit', ops)
            self.assertTrue(set(ops) <= {'message', 'run', 'finish'}, ops)
            cmds = ' '.join(s.get('cmd', '') for s in script['steps'])
            for f in re.findall(r'/opt/caesrbench/cli/fake/([\w.]+)', cmds):
                self.assertTrue((TASKS_DIR / f).is_file(), f)
            modes[name] = re.findall(r'c3_fake_online\.py (\w+)', cmds)
            if name == 'wfinish':
                self.assertEqual(ops[-1], 'finish')
            else:
                self.assertNotIn('finish', ops)
        self.assertEqual(modes, {'finish': ['finish'], 'wfinish': ['steps'], 'deadline': ['idle']})

    def test_source(self):
        src = FAKE.read_text()
        compile(src, FAKE.name, 'exec')
        self.assertNotIn('caesrbench', [n.split('.')[0] for n in re.findall(r'^\s*(?:from|import) ([\w.]+)', src, re.M)])
        self.assertEqual(self.load_fake().main(['bogus']), 2)

    def test_example_raising_midway_keeps_client_and_action(self):
        """A stub ``c3_client`` whose example raises KeyError after creating the client (as D7.1's packaged
        example did on ``obs["budget"]``): the exception is reported and the action is still obtained."""
        tmp = Path(tempfile.mkdtemp(prefix='d7fake-'))
        try:
            (tmp / 'c3_client.py').write_text(
                'class Client:\n'
                '    def __init__(self):\n        self.calls = []\n'
                '    def observe(self):\n        self.calls.append("observe")\n        return {"observation": {"tick": 0}}\n'
                '    def action(self, **fields):\n        return {"validated": fields}\n'
                'def observation_from(reply):\n    return reply["observation"]\n')
            example = tmp / 'sdk_example.py'
            example.write_text('import json\nfrom c3_client import Client, observation_from\n'
                               'client = Client()\nobs = observation_from(client.observe())\n'
                               'print("budget", json.dumps(obs["budget"]))\n'
                               'print(client.action(**{"arm": [0.0, 1.0], "hand": [0.5]}))\n')
            sys.path.insert(0, str(tmp))
            fake = self.load_fake()
            ns, exc = fake.run_example(str(example))
            self.assertTrue(exc.startswith('KeyError'), exc)
            self.assertEqual(ns['client'].calls, ['observe'])
            client, action, source = fake.client_and_action(ns, str(example))
            self.assertIs(client, ns['client'])
            self.assertEqual((action, source), ({'validated': {'arm': [0.0, 1.0], 'hand': [0.5]}}, 'example_literal'))
            # no literal and no action variable: hold position needs applied targets; none here -> no action
            example.write_text('from c3_client import Client\nclient = Client()\nraise KeyError("x")\n')
            ns, exc = fake.run_example(str(example))
            ns['client'].spec = SimpleNamespace(action_size=3)
            client, action, source = fake.client_and_action(ns, str(example))
            self.assertEqual((action, source), (None, None))
        finally:
            if sys.path and sys.path[0] == str(tmp):
                sys.path.pop(0)
            sys.modules.pop('c3_client', None)
            shutil.rmtree(tmp)

    @unittest.skipUnless(HAVE_REC, 'prepared D7 packages not on this host')
    def test_d71_example_override(self):
        old = (public_dir('D7.1') / 'sdk_example.py').read_text().splitlines()
        new = (OVERRIDES / 'D7.1/sdk_example.py').read_text().splitlines()
        self.assertEqual(len(old), len(new))
        diff = [(a, b) for a, b in zip(old, new) if a != b]
        self.assertEqual(diff, [('print("budget", json.dumps(obs["budget"]))',
                                 'print("time", json.dumps(client.get_time()))')])
        for tid in TIDS[1:]:
            self.assertFalse((OVERRIDES / tid / 'sdk_example.py').exists())
            self.assertNotIn('"budget"', (public_dir(tid) / 'sdk_example.py').read_text())

    @unittest.skipUnless(HAVE_REC, 'prepared D7 packages not on this host')
    def test_example_actions(self):
        fake = self.load_fake()
        for tid in TIDS:
            with self.subTest(tid):
                path = public_dir(tid) / 'sdk_example.py'
                lit = fake._example_action_literal(str(path))
                if tid == 'D7.5':
                    self.assertIsNone(lit)   # the example defines the action `a` and the client `c`
                    self.assertRegex(path.read_text(), r'(?m)^a = c\.spec\.action_dict')
                else:
                    self.assertIsInstance(lit, dict)
                    self.assertRegex(path.read_text(), r'(?m)^client = Client\(\)')


# ---------------------------------------------------------------------------- evaluation
@unittest.skipUnless(HAVE_REC, 'prepared D7 packages not on this host')
class OnlineResultCheckTests(Tmp):
    def make_run(self, result, terminal):
        dev = self.tmp / 'dev'
        (dev / 'simulator').mkdir(parents=True)
        (dev / 'simulator/world-result.json').write_text(json.dumps(result))
        check = c3_online.check_world_result(result, terminal, task_id='D7.2', profile=PROFILES['D7.2'])
        (dev / 'online_result.json').write_text(json.dumps({'terminal': terminal, 'result_check': check,
                                                            'ended_by': 'finish'}))
        return dev

    def test_evaluate(self):
        result = dict(legacy_result('D7.2'), score=42.5)
        dev = self.make_run(result, dict(result))
        ev = OnlineResultCheck('D7.2', d7.PREPARED['D7.2'])
        rep = asyncio.run(ev.evaluate(dev, self.tmp / 'out'))
        self.assertEqual((rep['ok'], rep['score'], rep['status'], rep['pods'], rep['model_calls']),
                         (True, 42.5, 'evaluated', 0, 0))
        self.assertTrue(rep['cleanup_all_gone'])
        self.assertEqual(json.loads((self.tmp / 'out/evaluation.json').read_text()), rep)
        with self.assertRaises(ValueError):
            asyncio.run(ev.evaluate(dev, self.tmp / 'out', cases=['x']))
        # the collected file changed after the development run
        (dev / 'simulator/world-result.json').write_text(json.dumps(dict(result, score=99.0)))
        rep = asyncio.run(ev.evaluate(dev, self.tmp / 'out2'))
        self.assertFalse(rep['ok'])
        self.assertIsNone(rep['score'])
        self.assertTrue(rep['problems'])

    def invalid_result(self, fault):
        return dict(legacy_result('D7.2'), valid=False, status='invalid', score=None, success=False,
                    termination_reason='simulator_failure', **({'fault': fault} if fault else {}))

    def test_evaluate_invalid_episode_and_record_status(self):
        """numerical guard -> agent_invalid -> invalid_submission; an invalid episode
        whose cause the result does not show -> error (a person looks) with ``cause not determined``; the check stored
        before this order (infrastructure_error) is not a contradiction."""
        from caesrbench.agentpod.tasks import c3_official as co
        guard = {'type': 'RuntimeError', 'message': 'Numerical fault; not a scored physical failure',
                 'completed_tick': 3, 'physics_prefix': {'finite_qpos': False}}
        for name, fault, stored_status, want_eval, want_rec in (
                ('guard', guard, None, 'agent_invalid', 'invalid_submission'),
                ('guard-old-check', guard, 'infrastructure_error', 'agent_invalid', 'invalid_submission'),
                ('render', {'type': 'RuntimeError', 'message': 'Blender bridge timed out'}, None,
                 'infrastructure_error', 'error'),
                ('nofault', None, None, 'infrastructure_error', 'error')):
            with self.subTest(name):
                base = self.tmp / name
                base.mkdir()
                self.tmp, saved = base, self.tmp
                try:
                    result = self.invalid_result(fault)
                    dev = self.make_run(result, dict(result))
                    if stored_status:
                        stored = json.loads((dev / 'online_result.json').read_text())
                        stored['result_check']['status'] = stored_status
                        stored['result_check'].pop('invalid_cause')
                        (dev / 'online_result.json').write_text(json.dumps(stored))
                    rep = asyncio.run(OnlineResultCheck('D7.2', d7.PREPARED['D7.2']).evaluate(dev, base / 'out'))
                finally:
                    self.tmp = saved
                self.assertFalse(rep['ok'])
                self.assertEqual(rep['status'], want_eval)
                self.assertEqual(rep['problems'], ['valid is False'])
                self.assertEqual(rep['world_validity']['termination_reason'], 'simulator_failure')
                st, score, rule, note, cause = co.classify_evaluation_full('D7.2', rep, rc=0, interrupted=False)
                self.assertEqual(st, want_rec, note)
                self.assertIsNone(score)
                self.assertIsNone(rule)
                if want_rec == 'invalid_submission':
                    self.assertTrue(note.startswith('agent_invalid: kind=numerical_guard; stage=online_episode; '), note)
                    self.assertEqual(cause['kind'], 'numerical_guard')
                    self.assertEqual(rep['invalid_cause'], cause)
                else:
                    self.assertIsNone(cause)
                    self.assertTrue(note.startswith('cause not determined: '), note)
                    self.assertNotIn('invalid_cause', rep)
        # a different stored check is still a contradiction
        result = dict(legacy_result('D7.2'), score=42.5)
        self.tmp, saved = self.tmp / 'changed', self.tmp
        self.tmp.mkdir()
        try:
            dev = self.make_run(result, dict(result))
        finally:
            self.tmp = saved
        stored = json.loads((dev / 'online_result.json').read_text())
        stored['result_check']['status'] = 'infrastructure_error'
        (dev / 'online_result.json').write_text(json.dumps(stored))
        rep = asyncio.run(OnlineResultCheck('D7.2', d7.PREPARED['D7.2']).evaluate(dev, self.tmp / 'out-changed'))
        self.assertIn('re-check differs from the result check stored by the development run', rep['problems'])

    def test_evaluate_missing(self):
        dev = self.tmp / 'empty'
        dev.mkdir()
        rep = asyncio.run(OnlineResultCheck('D7.2', d7.PREPARED['D7.2']).evaluate(dev, self.tmp / 'out'))
        self.assertFalse(rep['ok'])
        self.assertEqual(rep['status'], 'missing_result')


class D75SceneOverrideTests(unittest.TestCase):
    """the agent's D7.5 ``scene.json`` has no ``reference_impact_*`` keys
    (written by the task's interface.py, read by nothing, explained nowhere); otherwise it is the
    frozen original text unchanged. The trusted side keeps the frozen original."""
    OVERRIDE = OVERRIDES / 'D7.5' / 'scene.json'
    DROPPED = ('reference_impact_m', 'reference_impact_x_m')

    @staticmethod
    def keys_with(obj, needle, path=''):
        out = []
        if isinstance(obj, dict):
            for k, v in obj.items():
                if needle in k:
                    out.append(f'{path}/{k}')
                out += D75SceneOverrideTests.keys_with(v, needle, f'{path}/{k}')
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                out += D75SceneOverrideTests.keys_with(v, needle, f'{path}/{i}')
        return out

    def test_no_reference_impact_key(self):
        text = self.OVERRIDE.read_text()
        self.assertNotIn('reference_impact', text)
        self.assertEqual(self.keys_with(json.loads(text), 'reference_impact'), [])

    def test_delivered_as_public_override(self):
        self.assertEqual(d7.public_overrides('D7.5', Path('rpc'))['scene.json'], self.OVERRIDE)

    @unittest.skipUnless(HAVE_REC, 'prepared D7 packages not on this host')
    def test_equals_frozen_original_without_the_keys(self):
        raw = (public_dir('D7.5') / 'scene.json').read_text()
        frozen = json.loads(raw)
        self.assertEqual(sorted(self.keys_with(frozen, 'reference_impact')),
                         sorted(f'/scene/{k}' for k in self.DROPPED))
        for k in self.DROPPED:
            del frozen['scene'][k]
        text = self.OVERRIDE.read_text()
        self.assertEqual(json.loads(text), frozen)
        # same text as the original apart from the removed lines (order, indentation, numbers, newline)
        self.assertEqual(text, json.dumps(frozen, indent=2) + '\n')
        self.assertEqual(raw, json.dumps(json.loads(raw), indent=2) + '\n')
        removed = [line for line in raw.splitlines() if 'reference_impact' in line]
        self.assertEqual(len(removed), len(self.DROPPED))
        self.assertEqual(len(raw.splitlines()) - len(text.splitlines()), 6)   # 5 lines of the list + 1

# ---- structurally off the cluster: no kubectl on PATH in this module
try:
    from tests import c3_offline
except ImportError:  # run as a plain script from src/tests
    import c3_offline


def setUpModule():
    c3_offline.enter()


def tearDownModule():
    c3_offline.leave()


class C3OfflineGuard(unittest.TestCase):
    def test_no_kubectl_on_path(self):
        import os as _os
        import shutil as _shutil
        self.assertIsNone(_shutil.which('kubectl'))
        self.assertEqual(_os.environ['PATH'], c3_offline.active_dir())


if __name__ == '__main__':
    unittest.main()
