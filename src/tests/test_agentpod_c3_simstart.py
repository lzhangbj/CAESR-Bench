"""start-up stall detection, bad-node file, diagnostics, front deadline in
remaining seconds. Model-free, no cluster."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from caesrbench.agentpod import sim_companion, tasks_c3
from caesrbench.agentpod.sim_companion import SimCompanion, front_status_consistency, interaction_stats
from caesrbench.agentpod.tasks import c3_simstart as ss
from caesrbench.agentpod.tasks_c3 import C3Task

# Tests must never append to the machine's real pre-flight log.
_LOG_DIR = tempfile.TemporaryDirectory(prefix='wb-c3-preflight-log-')
ss.PREFLIGHT_LOG = Path(_LOG_DIR.name) / 'c3-preflight-log.jsonl'


class Out:
    def __init__(self, rc=0, stdout=b'', stderr=b''):
        self.returncode, self.stdout, self.stderr = rc, stdout, stderr


class FakeSim:
    """``statuses``: list of (ready, report, now) returned by successive status reads."""

    def __init__(self, statuses, alive=True, diag=b'### nvidia-smi\nok\n', diag_raises=False):
        self.statuses, self.alive_, self.diag, self.diag_raises = list(statuses), alive, diag, diag_raises
        self.execs = []

    def exec(self, argv, *, stdin=None, timeout=120):
        self.execs.append((list(argv), timeout))
        if argv[0] == '/usr/bin/python3':
            ready, report, now = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            return Out(stdout=b'noise\nWB_STARTUP=' + json.dumps({'now': now, 'ready': ready,
                                                                   'report': report}).encode() + b'\n')
        if self.diag_raises:
            raise RuntimeError('kubectl exec failed')
        return Out(stdout=self.diag)

    def alive(self, label):
        return self.alive_

    def log_tail(self, label, limit=8000):
        return 'tail'


def running(stage, started, limit):
    return {'status': 'running', 'stage': stage, 'stage_started': started, 'stage_limit_s': limit, 'rows': []}


class Verdict(unittest.TestCase):
    def test_verdict(self):
        self.assertIsNone(ss.startup_verdict(None, 10))
        self.assertIsNone(ss.startup_verdict(running('first_render', 100.0, 240), 100 + 240 + 30))
        v = ss.startup_verdict(running('first_render', 100.0, 240), 100 + 240 + 30.5)
        self.assertEqual((v['stage'], v['status'], v['limit'], v['category']),
                         ('first_render', 'running', 240, 'stage_overrun'))
        self.assertAlmostEqual(v['seconds'], 270.5)
        f = ss.startup_verdict({'status': 'failed', 'stage': 'scene', 'stage_limit_s': 120, 'failure_elapsed_s': 3.0,
                                'category': 'implementation', 'error': 'boom'}, 0)
        self.assertEqual((f['status'], f['category'], f['seconds']), ('failed', 'implementation', 3.0))
        self.assertIsNone(ss.startup_verdict({'status': 'passed', 'stage': 'initial_observation',
                                              'stage_started': 0, 'stage_limit_s': 1}, 10 ** 6))

    def test_exception(self):
        e = ss.SimStartupStalled('first_render', 'host-ak', 271.2, 240)
        self.assertIn('host-ak', str(e))
        self.assertTrue(e.node_suspect)
        self.assertEqual(e.record()['seconds'], 271.2)
        self.assertFalse(ss.SimStartupStalled('scene', 'n', 1, 120, status='failed',
                                              category='implementation').node_suspect)
        self.assertTrue(ss.SimStartupStalled('first_render', 'n', 1, 120, status='failed',
                                             category='gpu_context').node_suspect)


class Waiting(unittest.TestCase):
    def wait(self, sim, timeout=100):
        clock = [0.0]
        logs = []
        out = ss.wait_ready_watching(sim, '/r', timeout, 'server', node='n1', interval=1,
                                     log=lambda ev, **kw: logs.append((ev, kw)),
                                     clock=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))
        return out, logs

    def test_ready(self):
        sim = FakeSim([(None, running('scene', 0, 120), 1), (None, running('first_render', 2, 240), 30),
                       ('ready', running('initial_observation', 40, 240), 41)])
        out, logs = self.wait(sim)
        self.assertEqual(out, b'ready')
        self.assertEqual([kw['stage'] for _, kw in logs], ['scene', 'first_render'])
        argv, timeout = sim.execs[0]
        self.assertEqual((argv[0], argv[3:], timeout), ('/usr/bin/python3', ['/r', ss.PRIVATE + '/startup.json'], 30))

    def test_stall_raises_with_node(self):
        sim = FakeSim([(None, running('first_render', 5, 240), 100), (None, running('first_render', 5, 240), 280)])
        with self.assertRaises(ss.SimStartupStalled) as cm:
            self.wait(sim, timeout=1500)
        e = cm.exception
        self.assertEqual((e.stage, e.node, e.limit, round(e.seconds)), ('first_render', 'n1', 240, 275))

    def test_failed_status_raises(self):
        rep = {'status': 'failed', 'stage': 'first_render', 'stage_limit_s': 240, 'category': 'gpu_context',
               'error': 'EGL_BAD_ALLOC', 'failure_elapsed_s': 4.0}
        with self.assertRaises(ss.SimStartupStalled) as cm:
            self.wait(FakeSim([(None, rep, 9)], alive=False))
        self.assertEqual((cm.exception.status, cm.exception.category), ('failed', 'gpu_context'))

    def test_exit_and_timeout_as_before(self):
        with self.assertRaises(RuntimeError) as cm:
            self.wait(FakeSim([(None, None, 1)], alive=False))
        self.assertNotIsInstance(cm.exception, ss.SimStartupStalled)
        with self.assertRaises(TimeoutError):
            self.wait(FakeSim([(None, running('scene', 0, 10 ** 6), 1)]), timeout=5)

    def test_real_status_script(self):
        # The Pod-side script itself (run locally with this Python).
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as d:
            rep = Path(d) / 'startup.json'
            rep.write_text(json.dumps(running('scene', 1.0, 120)))
            out = subprocess.run([sys.executable, '-c', ss.STATUS_SCRIPT, str(Path(d) / 'ready'), str(rep)],
                                 capture_output=True, check=True).stdout.decode()
            v = json.loads(out.split('WB_STARTUP=', 1)[1])
            self.assertIsNone(v['ready'])
            self.assertEqual(v['report']['stage'], 'scene')
            self.assertLessEqual(abs(v['now'] - time.monotonic()), 5)


class BadNodes(unittest.TestCase):
    def test_file_and_union(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'sub' / 'bad.jsonl'
            self.assertEqual(ss.local_bad_nodes(p), ())
            row = ss.record_bad_node('node-a', task='D8.2', stage='first_render', seconds=271.23, run_id='r1', path=p)
            self.assertEqual((row['node'], row['seconds'], row['run_id']), ('node-a', 271.2, 'r1'))
            ss.record_bad_node('node-b', task='D8.1', stage='first_render', seconds=1, run_id='r2', path=p)
            ss.record_bad_node('node-a', task='D8.1', stage='first_render', seconds=1, run_id='r3', path=p)
            with p.open('a') as f:
                f.write('garbage\n{"no": "node"}\n')
            self.assertEqual(ss.local_bad_nodes(p), ('node-a', 'node-b'))
            versioned = Path(d) / 'excluded.txt'
            versioned.write_text('# c\nhost-ak  # why\n\nnode-b\n')
            with mock.patch.object(ss, 'BAD_NODES_LOCAL', p), mock.patch.object(tasks_c3, 'SIM_BAD_NODES_FILE', versioned):
                # the local record is evidence only (the stall follows GPUs, not nodes): not merged
                self.assertEqual(tasks_c3.sim_bad_nodes(), ('host-ak', 'node-b'))


class Diagnostics(unittest.TestCase):
    def test_capture_bounded_and_never_raises(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / 'simulator' / 'stall_diagnostics.txt'
            sim = FakeSim([], diag=b'x' * 1000)
            rec = ss.capture_diagnostics(sim, dest, max_bytes=100)
            self.assertEqual((rec['rc'], rec['bytes'], dest.read_bytes()), (0, 100, b'x' * 100))
            argv, timeout = sim.execs[0]
            self.assertEqual((argv[0], timeout), ('sh', ss.DIAG_SECONDS))
            self.assertIn('head -c 100', argv[2])
            for word in ('nvidia-smi --query-gpu=index,uuid,temperature.gpu,utilization.gpu,memory.used',
                         '--query-compute-apps=pid,used_memory', 'cputimes', 'tail -n 50', 'startup.json'):
                self.assertIn(word, argv[4])
            rec = ss.capture_diagnostics(FakeSim([], diag_raises=True), Path(d) / 'other.txt')
            self.assertIn('kubectl exec failed', rec['error'])
            self.assertFalse((Path(d) / 'other.txt').exists())


class CompanionStall(unittest.TestCase):
    def companion(self, d, sim):
        c = SimCompanion(C3Task())
        events = []
        c.run = SimpleNamespace(run_dir=Path(d), run_id='run-1', uids={}, log=lambda ev, **kw: events.append((ev, kw)))
        c.sim, c.node = sim, 'host-ak'
        c.events = events
        return c

    def test_stall_diagnostics_and_bad_node(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / 'bad.jsonl'
            sim = FakeSim([(None, running('first_render', 0, 240), 300)])
            c = self.companion(d, sim)
            with mock.patch.object(ss, 'BAD_NODES_LOCAL', bad), \
                    self.assertRaises(ss.SimStartupStalled) as cm:
                asyncio.run(c._wait_server_ready('/r'))
            self.assertIn('host-ak', str(cm.exception))
            self.assertEqual(ss.local_bad_nodes(bad), ('host-ak',))
            stall = c.info['startup_stall']
            self.assertEqual((stall['stage'], stall['node'], stall['bad_node_record']['run_id']),
                             ('first_render', 'host-ak', 'run-1'))
            self.assertEqual((Path(d) / 'simulator' / 'stall_diagnostics.txt').read_bytes(), sim.diag)
            self.assertIn('sim_startup_stalled', [e for e, _ in c.events])

    def test_diagnostic_failure_keeps_error_and_task_failure_not_recorded(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / 'bad.jsonl'
            rep = {'status': 'failed', 'stage': 'scene', 'stage_limit_s': 120, 'category': 'implementation',
                   'error': 'KeyError', 'failure_elapsed_s': 1.0}
            c = self.companion(d, FakeSim([(None, rep, 5)], diag_raises=True))
            with mock.patch.object(ss, 'BAD_NODES_LOCAL', bad), \
                    self.assertRaises(ss.SimStartupStalled):
                asyncio.run(c._wait_server_ready('/r'))
            self.assertIn('error', c.info['startup_stall']['diagnostics'])
            self.assertFalse(bad.exists())


class FrontDeadline(unittest.TestCase):
    def test_on_clock_start_sends_remaining_seconds(self):
        sent = []

        class Sim:
            def control(self, request, timeout=150):
                sent.append((request, time.time()))
                return {'ok': True, 'deadline_epoch': request['deadline_epoch'], 'deadline_source': 'seconds',
                        'set_with_seconds_left': request['seconds'], 'deadline_monotonic': 5.0, 'time_left_s': 1.0}
        import contextlib
        import tempfile
        from types import SimpleNamespace
        from caesrbench.agentpod import podspec

        @contextlib.contextmanager
        def phase(name):
            yield

        async def agent_probe(*args, **kwargs):
            return {'rc': 0, 'ok': True, 'uid': podspec.AGENT_UID}
        c = SimCompanion(C3Task(), control_probe_at=())
        c.sim, c.identity = Sim(), {}
        # on_clock_start activates the server first and probes from the agent Pod last; both are
        # covered in test_agentpod_sim_c3 and replaced here, this test is about the front deadline.
        c._probe_env = object()
        c._activate = lambda deadline_epoch: {'reply_ok': True}
        c._agent_probe = agent_probe
        deadline = time.time() + 1234.5

        async def go():
            await c.on_clock_start(deadline)
            await asyncio.gather(*c._clock_tasks)
        with tempfile.TemporaryDirectory() as d:
            c.run = SimpleNamespace(run_dir=Path(d), uids={}, log=lambda e, **f: None, phase=phase)
            asyncio.run(go())
        req, at = sent[0]
        self.assertEqual((req['op'], req['deadline_epoch']), ('__front_deadline', deadline))
        self.assertAlmostEqual(req['seconds'], deadline - at, delta=0.5)
        fd = c.info['front_deadline']
        self.assertEqual((fd['deadline_source'], fd['sent_seconds']), ('seconds', round(req['seconds'], 3)))
        self.assertIn('round_trip_ms', fd)
        self.assertEqual(c.control_log[0]['time_left_s'], 1.0)

    def test_consistency_statistics(self):
        log = [{'op': '__front_status', 'utc': 1000.0, 'ms': 400.0, 'time_left_s': 200.3},
               {'op': '__front_status', 'utc': 1100.0, 'ms': 300.0, 'time_left_s': 100.1},
               {'op': '__harbor_prepare', 'utc': 1100.0, 'ms': 300.0},
               {'op': 'x', 'utc': 1300.0, 'time_left_s': 0.0}]
        self.assertEqual(front_status_consistency(log, 1200.0),
                         {'n': 2, 'min_s': 0.1, 'max_s': 0.3, 'max_round_trip_ms': 400.0})
        self.assertIsNone(front_status_consistency(log, None))
        rows = [{'role': 'agent', 'op': 'step', 'utc': 1.0, 'time_left_s': 100.0, 'mono': 50.0},
                {'role': 'agent', 'op': 'step', 'utc': 2.0, 'time_left_s': 89.99, 'mono': 60.02},
                {'role': 'agent', 'op': 'step', 'utc': 3.0, 'time_left_s': 0.0, 'mono': 900.0}]
        self.assertEqual(interaction_stats(rows, None)['time_left_plus_mono_spread_s'], 0.01)



class Preflight(unittest.TestCase):
    def test_argv_and_result(self):
        argv = ss.preflight_argv(90, ['--gpu-backend', 'opengl'])
        self.assertEqual(argv[:2], ['env', '-i'])
        self.assertIn('__EGL_VENDOR_LIBRARY_FILENAMES=' + ss.NATIVE + '/egl_vendor.json', argv)
        i = argv.index('/bin/sh')
        self.assertEqual(argv[i + 3:], ['wb', ss.PREFLIGHT_DIR, '90', ss.NATIVE + '/bin/blender', ss.PREFLIGHT_EXPR,
                                        '--gpu-backend', 'opengl'])
        self.assertIn('timeout -s KILL "$t"', argv[i + 2])

        class Sim:
            def __init__(self, text, raises=False):
                self.text, self.raises, self.calls = text, raises, []

            def exec(self, argv, timeout=120):
                self.calls.append(timeout)
                if self.raises:
                    raise RuntimeError('exec broke')
                return Out(stdout=self.text.encode())
        ok = ss.preflight_render(Sim('Fra:1\nWB_RENDER_OK BLENDER_EEVEE_NEXT 16.6\nWB_GPU=GPU-1\n'), 90)
        self.assertEqual((ok['ok'], ok['gpu_uuid'], ok['render_line']), (True, 'GPU-1', 'WB_RENDER_OK BLENDER_EEVEE_NEXT 16.6'))
        bad = ss.preflight_render(Sim('Rendering 1 / 8 samples\nKilled\nWB_GPU=GPU-2\n'), 90)
        self.assertEqual((bad['ok'], bad['gpu_uuid'], bad['reason']), (False, 'GPU-2', 'render failed'))
        err = ss.preflight_render(Sim('', raises=True), 90)
        self.assertEqual((err['ok'], err['exec_error']), (False, 'RuntimeError: exec broke'))

    def test_shell_part_runs_locally(self):
        # The shell wrapper with a stand-in "blender" (prints the OK line after its args).
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / 'blender'
            fake.write_text('#!/bin/sh\necho "args: $*"\necho WB_RENDER_OK X 0.1\n')
            fake.chmod(0o755)
            argv = ss.preflight_argv(5, ['--extra'])
            i = argv.index('/bin/sh')
            sh = argv[i:]
            sh[sh.index(ss.PREFLIGHT_DIR)] = str(Path(d) / 'pf')
            sh[sh.index(ss.NATIVE + '/bin/blender')] = str(fake)
            out = subprocess.run(sh, capture_output=True, text=True).stdout
            self.assertIn('--background --factory-startup --disable-autoexec --extra --python-exit-code 2', out)
            self.assertIn('WB_RENDER_OK X 0.1', out)
            self.assertTrue((Path(d) / 'pf' / 'glcache').is_dir())



class _Phase:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class RetryKube:
    def __init__(self, nodes):
        self.nodes, self.calls, self.n = list(nodes), [], 0

    def apply(self, spec):
        self.n += 1
        self.calls.append(('apply', spec['metadata']['name'], spec))
        return f'uid-{self.n}'

    def wait_ready(self, name, timeout):
        return {'metadata': {}, 'spec': {'nodeName': self.nodes.pop(0)}, 'status': {'podIP': f'192.0.2.{self.n}'}}

    def get_uid(self, name, kind):
        return f'{kind}-{name}'

    def delete(self, name, uid, kind):
        self.calls.append(('delete', name, uid, kind))
        return True

    def confirm_gone(self, name, uid, kind, timeout):
        self.calls.append(('gone', name, uid, kind))
        return True

    def run(self, args, **kw):          # the label sweep's listing: nothing left
        from caesrbench.agentpod.backend_common import ExecOutput
        return ExecOutput(0, b'', b'')


class PreflightLog(unittest.TestCase):
    def test_every_preflight_is_logged_and_logging_never_raises(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'log.jsonl'
            sim = SimpleNamespace(name='pod-1', node='node-x')
            ss.log_preflight(sim, {'ok': True, 'seconds': 18.2, 'gpu_uuid': 'GPU-a', 'timeout_s': 75}, path=p)
            ss.log_preflight(sim, {'ok': False, 'seconds': 84.5, 'gpu_uuid': 'GPU-b', 'timeout_s': 75,
                                   'reason': 'killed at the time limit'}, path=p)
            rows = [json.loads(x) for x in p.read_text().splitlines()]
            self.assertEqual([(r['pod'], r['node'], r['gpu_uuid'], r['ok']) for r in rows],
                             [('pod-1', 'node-x', 'GPU-a', True), ('pod-1', 'node-x', 'GPU-b', False)])
            ss.log_preflight(sim, {'ok': True}, path=Path(d) / 'log.jsonl' / 'not-a-dir')   # must not raise


class StartRetry(unittest.TestCase):
    def run_start(self, d, nodes, results, *, env=None, retries=2, preflight=ss.PREFLIGHT_SECONDS,
                  start_timeout=10):
        results = list(results)

        class Sim:
            def __init__(self, kube, name, uid, runtime, *, skip_site=None):
                self.name = name

            def upload_runtime(self, log=None):
                return [{'dest': '/runtime'}]

            def preflight_render(self, timeout):
                ok = results.pop(0)
                return {'ok': ok, 'seconds': 20.0 if ok else 76.0, 'timeout_s': timeout, 'gpu_uuid': 'GPU-x',
                        'reason': None if ok else 'killed at the time limit'}

            def exec(self, argv, timeout=120):
                return Out(stdout=b'diag ' + self.name.encode())

        task = C3Task(sim_exclude_nodes=('old-bad',))
        task.context = lambda: {'profile': 'p', 'contract_sha256': 'c'}
        c = SimCompanion(task, preflight_retries=retries, preflight_timeout=preflight)
        kube = RetryKube(nodes)
        events = []
        run = SimpleNamespace(run_dir=Path(d), run_id='r1', order_id='c3-ss', uids={}, kube=kube, label_key='lbl',
                              active_deadline_seconds=100, start_timeout_sec=start_timeout, pod_times=lambda pod: {},
                              phase=lambda name: _Phase(), log=lambda ev, **kw: events.append((ev, kw)))

        async def go():
            try:
                return await c.start(run)
            finally:
                if c._setup is not None:
                    c._setup.cancel()
        with mock.patch.object(sim_companion.sim_pod, 'SimPod', Sim), \
                mock.patch('caesrbench.agentpod.nodes.excluded_nodes', lambda *a, **k: ['host-aj']), \
                mock.patch.object(ss, 'BAD_NODES_LOCAL', Path(d) / 'bad.jsonl'), \
                mock.patch.dict('os.environ', env or {}, clear=False):
            try:
                out = asyncio.run(go())
            except ss.SimPreflightFailed as exc:
                out = exc
        return c, kube, run, out

    def test_retry_on_other_node(self):
        with tempfile.TemporaryDirectory() as d:
            c, kube, run, out = self.run_start(d, ['bad-a', 'good-b'], [False, True])
            self.assertEqual(out, [('192.0.2.2', 7443)])
            applies = [x for x in kube.calls if x[0] == 'apply']
            self.assertEqual([a[1] for a in applies], ['wb-ap-r1-sim', 'wb-ap-r1-sim2'])
            notin = [e for t in applies[1][2]['spec']['affinity']['nodeAffinity'][
                'requiredDuringSchedulingIgnoredDuringExecution']['nodeSelectorTerms'] for e in t['matchExpressions']
                if e['key'] == 'kubernetes.io/hostname']
            self.assertTrue(any({'old-bad', 'bad-a'} <= set(e['values']) for e in notin))
            self.assertIn(('delete', 'wb-ap-r1-sim', 'uid-1', 'pod'), kube.calls)
            self.assertIn(('gone', 'wb-ap-r1-sim-ws', 'pvc-wb-ap-r1-sim-ws', 'pvc'), kube.calls)
            self.assertEqual(run.uids['sim_pod'], 'uid-2')
            self.assertEqual(run.uids['sim_attempts'], [{'pod': 'wb-ap-r1-sim', 'uid': 'uid-1', 'pvc': 'wb-ap-r1-sim-ws',
                                                         'pvc_uid': 'pvc-wb-ap-r1-sim-ws'}])
            att = c.info['sim_attempts']
            self.assertEqual([(a['node'], a['preflight']['ok']) for a in att], [('bad-a', False), ('good-b', True)])
            self.assertTrue(att[0]['cleanup']['pod_gone'])
            self.assertEqual(ss.local_bad_nodes(Path(d) / 'bad.jsonl'), ('bad-a',))
            self.assertEqual((Path(d) / 'simulator/preflight_diagnostics_1.txt').read_bytes(), b'diag wb-ap-r1-sim')
            self.assertTrue(c._runtime_uploaded)
            # stop() confirms the earlier attempt again
            c.sim = None
            stop = asyncio.run(c.stop())
            self.assertTrue(stop['all_gone'])
            self.assertIn('pod/wb-ap-r1-sim', stop['confirmed_gone_by_uid'])
            self.assertIn('pod/wb-ap-r1-sim2', stop['confirmed_gone_by_uid'])

    def test_all_attempts_fail_and_pin_hook(self):
        with tempfile.TemporaryDirectory() as d:
            c, kube, run, out = self.run_start(d, ['host-aj', 'n2', 'n3'], [False, False, False],
                                               env={ss.FIRST_NODE_ENV: 'host-aj'})
            self.assertIsInstance(out, ss.SimPreflightFailed)
            self.assertEqual(out.nodes, ['host-aj', 'n2', 'n3'])
            applies = [x[2] for x in kube.calls if x[0] == 'apply']
            self.assertEqual(applies[0]['spec']['nodeSelector']['kubernetes.io/hostname'], 'host-aj')
            for e in [e for t in applies[0]['spec']['affinity']['nodeAffinity'][
                    'requiredDuringSchedulingIgnoredDuringExecution']['nodeSelectorTerms'] for e in t['matchExpressions']]:
                if e['key'] == 'kubernetes.io/hostname':
                    self.assertNotIn('host-aj', e['values'])
            self.assertNotIn('kubernetes.io/hostname', applies[1]['spec'].get('nodeSelector', {}))
            self.assertEqual(len(run.uids['sim_attempts']), 3)
            self.assertEqual(len([x for x in kube.calls if x[0] == 'delete']), 3)

    def test_retries_stop_at_the_start_up_budget(self):
        # no further attempt once the time spent exceeds the run's start-up limit (here: at once)
        with tempfile.TemporaryDirectory() as d:
            c, kube, run, out = self.run_start(d, ['n1', 'n2', 'n3', 'n4'], [False, False, False, False],
                                               retries=5, start_timeout=1e-9)
            self.assertIsInstance(out, ss.SimPreflightFailed)
            self.assertEqual(out.nodes, ['n1'])
            self.assertEqual(len([x for x in kube.calls if x[0] == 'apply']), 1)
            self.assertEqual(len([x for x in kube.calls if x[0] == 'delete']), 1)
            self.assertEqual(c.info['sim_start_budget_exhausted']['attempts_made'], 1)

    def test_no_preflight_keeps_old_flow(self):
        with tempfile.TemporaryDirectory() as d:
            c, kube, run, out = self.run_start(d, ['n1'], [], preflight=None)
            self.assertEqual(out, [('192.0.2.1', 7443)])
            self.assertFalse(c._runtime_uploaded)          # uploaded later by _setup_service
            self.assertNotIn('sim_attempts', c.info)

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
