"""Model-free tests for the C3 simulator Pod wiring: Pod specs, staging, configs."""
import io
import json
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from caesrbench.agentpod import materials as mat
from caesrbench.agentpod import podspec, sim_pod
from caesrbench.agentpod.runtime_layout import Mount, Source
from caesrbench.agentpod import tasks_c3
from caesrbench.agentpod.tasks_c3 import REC, C3Task

TASK = C3Task()
HAVE_PREPARED = (TASK.package / 'context.json').is_file()
ROLES = {'agent': dict(role='agent', uid='a', workload_uid='pod/a', worker='wa', workspace_id='pa'),
         'simulator': dict(role='simulator', uid='s', workload_uid='pod/s', worker='ws', workspace_id='ps')}
SESSION_FIELDS = ('session_mode', 'case_id', 'active_seconds')


class SimPodSpec(unittest.TestCase):
    def test_spec_is_clean(self):
        pod = sim_pod.build_sim_pod(name='wb-ap-s5-x-sim', order_id='s5', labels={'run': 'x'},
                                    node_selector=sim_pod.H100_SELECTOR)
        self.assertEqual(sim_pod.check_sim_pod(pod), [])
        s = pod['spec']
        c = s['containers'][0]
        self.assertFalse(s['automountServiceAccountToken'])
        self.assertFalse(s['enableServiceLinks'])
        self.assertEqual(s['preemptionPolicy'], 'Never')
        self.assertTrue(s['priorityClassName'])        # the queue's priority class (site configuration)
        self.assertEqual(c['resources']['limits']['nvidia.com/gpu'], '1')
        self.assertEqual(c['ports'][0]['containerPort'], sim_pod.FRONT_PORT)
        self.assertNotIn('hostPort', c['ports'][0])
        self.assertIn({'name': 'NVIDIA_DRIVER_CAPABILITIES', 'value': 'compute,utility,graphics'}, c['env'])
        self.assertEqual(pod['metadata']['labels'][podspec.LABEL_KEY], 's5')

    def test_exclude_nodes(self):
        pod = sim_pod.build_sim_pod(name='wb-ap-s5-x-sim', order_id='s5', exclude_nodes=('bad-node',))
        terms = pod['spec']['affinity']['nodeAffinity']['requiredDuringSchedulingIgnoredDuringExecution']
        self.assertIn({'key': 'kubernetes.io/hostname', 'operator': 'NotIn', 'values': ['bad-node']},
                      terms['nodeSelectorTerms'][0]['matchExpressions'])
        self.assertEqual(sim_pod.check_sim_pod(pod), [])

    def test_violations(self):
        for mutate, needle in (
                (lambda p: p['spec'].__setitem__('automountServiceAccountToken', True), 'service-account'),
                (lambda p: p['spec'].__setitem__('hostNetwork', True), 'hostNetwork'),
                (lambda p: p['spec']['containers'][0]['securityContext'].__setitem__('privileged', True), 'privilege'),
                (lambda p: p['spec']['volumes'].append({'name': 'h', 'hostPath': {'path': '/'}}), 'volume'),
                (lambda p: p['spec']['containers'][0]['ports'][0].__setitem__('hostPort', 7443), 'hostPort')):
            pod = sim_pod.build_sim_pod(name='wb-ap-s5-x-sim', order_id='s5')
            mutate(pod)
            self.assertTrue(any(needle in e for e in sim_pod.check_sim_pod(pod)), needle)
        with self.assertRaises(ValueError):
            sim_pod.build_sim_pod(name='other-sim', order_id='s5')

    def test_tar_writer_skips_and_keeps_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'lib/site/torch').mkdir(parents=True)
            (root / 'lib/site/torch/big.so').write_bytes(b'x')
            (root / 'lib/site/numpy').mkdir()
            (root / 'lib/site/numpy/a.py').write_text('a')
            (root / 'bin').mkdir()
            (root / 'bin/python').write_text('#!')
            (root / 'bin/python').chmod(0o555)
            (root / 'bin/__pycache__').mkdir()
            (root / 'bin/__pycache__/x.pyc').write_bytes(b'')
            buf = io.BytesIO()
            sim_pod.tar_writer(root, ('lib/site/torch',))(buf)
            buf.seek(0)
            with tarfile.open(fileobj=buf) as tf:
                names = {m.name: m for m in tf.getmembers()}
            self.assertEqual(set(names), {'lib/site/numpy/a.py', 'bin/python'})
            self.assertEqual(names['bin/python'].mode & 0o777, 0o555)
            self.assertEqual(names['bin/python'].uid, 0)

    def test_python_argv_uses_original_loader(self):
        argv = sim_pod.python_argv('-m', 'x')
        self.assertEqual(argv[:3], [sim_pod.NATIVE + '/lib/ld-linux-x86-64.so.2', '--library-path',
                                    sim_pod.NATIVE + '/lib:/runtime/opt/lib:/usr/lib/x86_64-linux-gnu'])
        # the host driver directory (NVIDIA Container Toolkit) comes last, in the loader and the environment
        self.assertEqual(sim_pod.service_env()['LD_LIBRARY_PATH'], argv[2])
        self.assertEqual(sim_pod.service_env()['PYTHONHOME'], '/runtime/opt/python')


@unittest.skipUnless(HAVE_PREPARED, 'prepared D8.3 package not present')
class C3TaskWiring(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.ctx = TASK.context()

    def tearDown(self):
        self._tmp.cleanup()

    def test_context(self):
        self.assertEqual(self.ctx['protocol_version'], 'harbor-c3-runtime-v1')
        self.assertEqual(self.ctx['profile'], 'd83-deadstick-offline-dev-v5')
        self.assertEqual(self.ctx['effective_contract']['active_stage_seconds'], 3600)

    def test_stage_swaps_only_the_transport(self):
        ep = {'host': '192.0.2.5', 'port': 7443, 'token': 't' * 64}
        mounts, skips = TASK.stage(self.tmp, ep)
        pub = self.tmp / 'public'
        self.assertEqual(sorted(p.name for p in pub.iterdir()), sorted(p.name for p in TASK.public_dir.iterdir()))
        for p in pub.iterdir():
            if p.name != 'c3_rpc.py':
                self.assertEqual(p.read_bytes(), (TASK.public_dir / p.name).read_bytes(), p.name)
        self.assertIn('load_endpoint', (pub / 'c3_rpc.py').read_text())
        self.assertEqual(json.loads((self.tmp / 'sim/endpoint.json').read_text()), ep)
        self.assertTrue(os.access(self.tmp / 'rtbin/python3', os.X_OK))
        self.assertIn('lib/python3.12/site-packages/torch', skips['c3py'])
        targets = {m.target for m in mounts}
        self.assertEqual(targets, {'/opt/python', '/opt/lib', '/public', '/opt/caesrbench/sim',
                                   '/opt/caesrbench/runtime/bin'})
        pod = podspec.build_agent_pod(name='wb-ap-s5-x-agent', order_id='s5',
                                      egress=[('192.0.2.4', 3128), ('192.0.2.5', 7443)],
                                      env=TASK.container_env(),
                                      materials=mat.pod_materials(mounts + [mat.tools_mount()], TASK.materials_size()),
                                      **TASK.pod_kwargs())
        self.assertEqual(podspec.check_agent_pod(pod), [])
        fw = pod['spec']['initContainers'][0]
        self.assertIn({'name': 'WB_EGRESS', 'value': '192.0.2.4,3128 192.0.2.5,7443'}, fw['env'])
        self.assertNotIn('t' * 64, json.dumps(pod))   # the token travels in materials, not in the spec

    def test_bridge_and_configs(self):
        roles = {'agent': dict(role='agent', uid='a', workload_uid='pod/a', worker='wa', workspace_id='pa'),
                 'simulator': dict(role='simulator', uid='s', workload_uid='pod/s', worker='ws', workspace_id='ps')}
        bridge = TASK.bridge_config(self.ctx, session_id='sess', request_sha256='0' * 64, roles=roles)
        server = TASK.server_config(self.ctx, bridge)
        self.assertEqual((server['seconds'], server['stage'], server['renderer']), (3600, 'development', 'blender'))
        self.assertEqual(server['harbor']['case_id'], 'fixed_scene')
        front = TASK.front_config(self.ctx, session_id='sess', public_token='p' * 64, control_token='c' * 64)
        self.assertEqual(front['port'], sim_pod.FRONT_PORT)
        self.assertEqual(front['request_max_bytes'], 65536)
        bad = dict(roles, simulator=dict(roles['simulator'], worker='wa'))
        with self.assertRaises(ValueError):
            TASK.bridge_config(self.ctx, session_id='sess', request_sha256='0' * 64, roles=bad)


    def test_only_d92_simulator_gets_torch(self):
        from caesrbench.agentpod import sim_pod as sp
        self.assertIsNone(C3Task(task_id='D8.3').sim_skip_site())
        self.assertEqual(C3Task(task_id='D9.2').sim_skip_site(), ())
        self.assertEqual(sp.SimPod(None, 'n', 'u', Path('/x')).skip_site, sp.AGENT_ONLY_SITE)
        self.assertEqual(sp.SimPod(None, 'n', 'u', Path('/x'), skip_site=()).skip_site, ())

    def test_development_budget_and_instruction(self):
        task = C3Task.development_budget()
        self.assertEqual((task.agent_cpu, task.agent_memory, task.agent_gpu, task.agent_workspace),
                         ('16', '32768Mi', 1, '65536Mi'))
        self.assertTrue(task.agent_full_python)
        self.assertEqual((task.sim_cpu, task.sim_memory, task.sim_gpu), ('16', '32768Mi', 1))
        mounts = task.prepare(self.tmp)
        self.assertEqual(task._skips, {})                       # torch/nvidia reach the agent
        self.assertNotIn('/opt/caesrbench/sim', {m.target for m in mounts})
        kw = task.pod_kwargs()
        self.assertEqual(kw['node_selector'], sim_pod.H100_SELECTOR)
        text = task.instruction(1200, 600)
        pre, body = text.split('# Task', 1)
        self.assertIn('20.0 minutes of active time (1200 seconds)', pre)
        self.assertIn('overrides anything in the task text below about periodic time notices, internet '
                      'access, a file mailbox, or that an accepted submission ends development', pre)
        self.assertIn('An accepted submission does not end the session', pre)
        self.assertNotIn('an accepted one ends', pre)
        self.assertIn('you may end the session earlier with `caesrbench-finish`', pre)
        # D8 has no Python syntax gate, its preface keeps the general paragraph
        from caesrbench.agentpod import instruction
        self.assertIn(instruction.SUBMITTING, pre)
        self.assertNotIn(instruction.ACCEPTED_MEANS_SYNTAX, pre)
        self.assertNotIn('caesrbench-check', pre)
        self.assertIn('/opt/caesrbench/sim/endpoint.json', pre)
        self.assertIn('torch (CUDA)', pre)
        self.assertTrue(body.strip().startswith((TASK.public_dir / 'TASK.md').read_text().strip()[:40]))
        with self.assertRaises(RuntimeError):
            task.validate(self.tmp)                             # needs the simulator companion


class BridgeSchemaChoice(unittest.TestCase):
    """Schema per task as ``harbor.c3_native.service_configs`` chooses it (no package needed)."""

    def test_choice(self):
        from caesrbench.tasks.c3_common.harbor_bridge import POLICY_SCHEMA, SCHEMA, TASK_SCHEMA, TASK_SERVICES
        for tid in TASK_SERVICES:
            self.assertEqual(tasks_c3.bridge_schema(tid), TASK_SCHEMA, tid)
            self.assertTrue(tasks_c3.bridge_has_session_fields(tid))
        for tid in ('D7.1', 'D8.1'):
            self.assertEqual(tasks_c3.bridge_schema(tid), SCHEMA, tid)
            self.assertFalse(tasks_c3.bridge_has_session_fields(tid))
        self.assertEqual(tasks_c3.bridge_schema('D9.1'), POLICY_SCHEMA)
        self.assertTrue(tasks_c3.bridge_has_session_fields('D9.1'))


@unittest.skipUnless((REC / 'prepared/D8').is_dir() and (REC / 'prepared/D7').is_dir(), 'prepared packages missing')
class BridgeConfigPerTask(unittest.TestCase):
    """Real packages, read only through ``C3Task.context()``."""

    @staticmethod
    def bridge(tid, package, case_id, **kw):
        task = C3Task(task_id=tid, prepared=REC / 'prepared' / package, case_id=case_id)
        ctx = task.context()
        return ctx, task.bridge_config(ctx, session_id='sess', request_sha256='0' * 64, roles=ROLES, **kw)

    def test_d8_variants_unchanged(self):
        """D8.2-D8.5: byte for byte the config of the previous (TASK_SCHEMA-only) implementation."""
        from caesrbench.tasks.c3_common.harbor_bridge import TASK_SCHEMA
        for tid in ('D8.2', 'D8.3', 'D8.4', 'D8.5'):
            ctx, got = self.bridge(tid, f'D8/{tid}-r1', 'fixed_scene')
            old = dict(schema=TASK_SCHEMA, task_id=tid, profile=ctx['profile'], session_id='sess',
                       request_sha256='0' * 64, context_sha256=ctx['context_sha256'],
                       contract_sha256=ctx['contract_sha256'], effective_contract=ctx['effective_contract'],
                       roles=ROLES, role='simulator', setup_seconds=tasks_c3.SETUP_SECONDS,
                       session_mode='development', case_id='fixed_scene', active_seconds=tasks_c3.ACTIVE_SECONDS)
            self.assertEqual(json.dumps(got), json.dumps(old), tid)

    def test_plain_schema_d81_d71(self):
        from caesrbench.tasks.c3_common.harbor_bridge import SCHEMA
        for tid, package, case in (('D8.1', 'D8/D8.1-r1', 'fixed_scene'), ('D7.1', 'D7/D7.1-r1', 'live_episode')):
            with self.subTest(tid):
                _, b = self.bridge(tid, package, case)
                self.assertEqual(b['schema'], SCHEMA)
                self.assertFalse(set(SESSION_FIELDS) & set(b))
                # explicit defaults are accepted; anything else cannot be expressed in the plain schema
                mode = 'online' if tid == 'D7.1' else 'development'
                self.assertEqual(self.bridge(tid, package, case, session_mode=mode, active_seconds=3600)[1], b)
                with self.assertRaises(ValueError):
                    self.bridge(tid, package, case, active_seconds=1200)

    def test_task_schema_d72(self):
        from caesrbench.tasks.c3_common.harbor_bridge import TASK_SCHEMA
        _, b = self.bridge('D7.2', 'D7/D7.2-r2', 'live_episode')
        self.assertEqual((b['schema'], b['session_mode'], b['case_id'], b['active_seconds']),
                         (TASK_SCHEMA, 'online', 'live_episode', 3600))
        with self.assertRaises(ValueError):          # the server's own check: wrong mode for an online task
            self.bridge('D7.2', 'D7/D7.2-r2', 'live_episode', session_mode='development')


class CompanionPieces(unittest.TestCase):
    def test_interaction_stats(self):
        from caesrbench.agentpod.sim_companion import interaction_stats
        rows = [{'event': 'connected', 'role': 'agent'}, {'event': 'hello_refused'},
                {'role': 'controller', 'op': '__front_deadline', 'utc': 1.0, 'time_left_s': None},
                {'role': 'agent', 'op': 'get_time', 'utc': 1000.0, 'time_left_s': 200.05},
                {'role': 'agent', 'op': 'step', 'utc': 1100.0, 'time_left_s': 99.98},
                {'role': 'agent', 'op': '__terminate', 'utc': 1150.0, 'time_left_s': 50.0, 'error': 'forbidden'}]
        out = interaction_stats(rows, 1200.0)
        self.assertEqual((out['agent_calls'], out['refused_operations'], out['refused_hellos']), (3, 1, 1))
        self.assertEqual((out['connections'], out['controller_messages']), (1, 1))
        self.assertEqual(out['ops'], {'get_time': 1, 'step': 1, '__terminate': 1})
        self.assertEqual(out['time_left_minus_session_left_s'], {'min': -0.02, 'max': 0.05})

    def test_activation_request(self):
        from caesrbench.agentpod.sim_companion import activation_request
        ctx = {'protocol_version': 'p', 'contract_sha256': 'c'}
        r = activation_request(ctx, {'session_id': 's', 'request_sha256': 'r'}, {'x': 1}, 1234.5, 1000)
        self.assertEqual(r['op'], '__activate')
        clock = r['harbor_activation']['clock']
        self.assertEqual((clock['active_seconds'], clock['issued_unix'], clock['expires_unix']), (3600, 1000, 4600))
        self.assertEqual(r['harbor_activation']['remaining_at_receipt'], 1234.5)
        self.assertEqual(set(r['harbor_activation']), {'schema', 'sample', 'clock', 'remaining_at_receipt'})

    def test_activation_remaining(self):
        from caesrbench.agentpod.sim_companion import activation_remaining
        self.assertEqual(activation_remaining(1300.25, 1000.0), (300.25, False))
        self.assertEqual(activation_remaining(4600.0, 1000.0), (3600.0, False))
        self.assertEqual(activation_remaining(9000.0, 1000.0), (3600.0, True))
        for deadline in (1000.0, 999.0):
            with self.assertRaises(ValueError):
                activation_remaining(deadline, 1000.0)

    def test_stop_deletes_and_confirms_by_uid(self):
        import asyncio
        from types import SimpleNamespace
        from caesrbench.agentpod.sim_companion import SimCompanion

        class Kube:
            def __init__(self):
                self.calls = []

            def delete(self, name, uid, kind):
                self.calls.append(('delete', kind, name, uid))
                return True

            def confirm_gone(self, name, uid, kind, timeout):
                self.calls.append(('gone', kind, name, uid))
                return True

            def get_uid(self, name, kind):
                return 'pvc-uid'

        class Sim:
            def control(self, request, timeout=150):
                return {'ok': True, 'terminal': {'reason': 'finish'}}

            def collect(self, dest, **kw):
                return ['front/interactions.jsonl']
        with tempfile.TemporaryDirectory() as d:
            comp = SimCompanion(C3Task())
            kube = Kube()
            comp.run = SimpleNamespace(run_dir=Path(d), uids={}, log=lambda *a, **k: None)
            comp.kube, comp.sim, comp.identity = kube, Sim(), {'protocol_version': 'p'}
            comp.name_, comp.uid, comp.pvc = 'wb-ap-x-sim', 'sim-uid', 'wb-ap-x-sim-ws'
            out = asyncio.run(comp.stop())
            self.assertTrue(out['all_gone'])
            self.assertEqual(out['collected'], ['front/interactions.jsonl'])
            self.assertNotIn('collect_report', out)
            self.assertEqual(kube.calls, [('delete', 'pod', 'wb-ap-x-sim', 'sim-uid'),
                                          ('gone', 'pod', 'wb-ap-x-sim', 'sim-uid'),
                                          ('gone', 'pvc', 'wb-ap-x-sim-ws', 'pvc-uid')])
            self.assertEqual(comp.info['terminal'], {'reason': 'finish'})
            self.assertEqual(comp.secret_values(), [comp.control_token])
            self.assertNotEqual(comp.public_token, comp.control_token)


# ---------------------------------------------------------------------------- clock start
class _ClockSim:
    """Front end + server stand-in: the server's prepare sample and activation follow
    ``harbor_bridge.prepare``/``activate`` on the wall clock (deadline = sample + remaining)."""
    def __init__(self, activate_ok=True, transit=0.0):
        self.controls, self.sample, self.deadline = [], None, None
        self.activate_ok, self.transit = activate_ok, transit

    def control(self, request, timeout=150):
        import time as _t
        self.controls.append(dict(request, _at=_t.time()))
        op = request['op']
        if op == '__harbor_prepare':
            _t.sleep(self.transit)
            if self.sample is None:
                self.sample = {'remote_monotonic': _t.time(), 'nonce': 'n'}
            return {'ok': True, 'sample': dict(self.sample)}
        if op == '__activate':
            if not self.activate_ok:
                return {'ok': False, 'error': {'code': 'activation_invalid', 'message': 'refused'}}
            act = request['harbor_activation']
            assert act['sample'] == self.sample
            self.deadline = self.sample['remote_monotonic'] + act['remaining_at_receipt']
            now = _t.time()
            assert 0 < self.deadline - now <= 3600
            return {'ok': True, 'clock_id': act['clock']['clock_id'], 'remaining_seconds': self.deadline - now,
                    'deadline_monotonic': self.deadline}
        if op == '__front_deadline':
            return {'ok': True, 'deadline_epoch': request['deadline_epoch'], 'deadline_source': 'seconds',
                    'set_with_seconds_left': request['seconds'], 'deadline_monotonic': 1.0}
        return {'ok': True}


class _ProbeEnv:
    """Agent environment stand-in: answers the pre-activation and the post-activation probe."""
    def __init__(self, pre=None, post=None, post_raises=False):
        self.pre = pre if pre is not None else {'ok': False, 'error_code': 'not_started', 'uid': 1000}
        self.post = post if post is not None else {'ok': True, 'uid': 1000, 'time_left_s': 100.0}
        self.post_raises = post_raises
        self.files, self.cmds = [], []

    async def put_file_bytes(self, path, data):
        self.files.append(path)

    async def exec(self, cmd, cwd=None, timeout_sec=None):
        from types import SimpleNamespace
        self.cmds.append((cmd, timeout_sec))
        if 'sdk_probe_pre.py' in cmd:
            return SimpleNamespace(return_code=0, stdout='WB_SDK_PRE_PROBE=' + json.dumps(self.pre), stderr='')
        if self.post_raises:
            raise TimeoutError('exec timed out')
        return SimpleNamespace(return_code=0, stdout='noise\nWB_SDK_PROBE=' + json.dumps(self.post), stderr='')


def clock_companion(d, sim, cls=None):
    import contextlib
    from types import SimpleNamespace
    from caesrbench.agentpod.sim_companion import SimCompanion
    phases, events = [], []

    @contextlib.contextmanager
    def phase(name):
        phases.append(name)
        yield

    c = (cls or SimCompanion)(C3Task(), control_probe_at=())
    c.run = SimpleNamespace(run_dir=Path(d), uids={}, log=lambda e, **f: events.append((e, f)), phase=phase)
    c.sim, c.identity = sim, {'protocol_version': 'p', 'contract_sha256': 'c'}
    c.ctx = {'protocol_version': 'p', 'contract_sha256': 'c', 'profile': 'x'}
    c.bridge = {'session_id': 's', 'request_sha256': 'r'}
    c.phases, c.events = phases, events
    return c


async def _ready():
    return None


class ClockStart(unittest.TestCase):
    def run_both(self, c, env, deadline, *, gather=True):
        import asyncio

        async def go():
            c._setup = asyncio.create_task(_ready())
            out = await c.before_clock(env)
            sent_before = [r['op'] for r in c.sim.controls]
            await c.on_clock_start(deadline)
            if gather:
                await asyncio.gather(*c._clock_tasks)
            return out, sent_before
        return asyncio.run(go())

    def test_activation_moves_from_before_clock_to_clock_start(self):
        import time
        with tempfile.TemporaryDirectory() as d:
            c = clock_companion(d, _ClockSim(transit=0.05))
            env = _ProbeEnv()
            deadline = time.time() + 300.0
            out, sent_before = self.run_both(c, env, deadline)
            self.assertEqual(sent_before, [])                     # nothing sent to the server in before_clock
            self.assertEqual(out['agent_sdk_probe_before_activation']['error_code'], 'not_started')
            ops = [r['op'] for r in c.sim.controls]
            self.assertEqual(ops[:2], ['__harbor_prepare', '__activate'])
            self.assertIn('__front_deadline', ops)
            self.assertLess(c.phases.index('sim_wait_service'), c.phases.index('sim_activate'))
            self.assertLess(c.phases.index('sim_activate'), c.phases.index('sim_agent_sdk_probe'))
            self.assertIn('sdk_probe_pre.py', env.cmds[0][0])
            self.assertIn('sdk_probe.py', env.cmds[1][0])
            self.assertEqual(env.cmds[1][1], 60)                  # post-activation probe timeout
            act = c.info['activation']
            prep, req = c.sim.controls[0], c.sim.controls[1]
            sent = req['harbor_activation']['remaining_at_receipt']
            self.assertAlmostEqual(sent, deadline - act['t_send'], places=6)
            self.assertLessEqual(act['t_send'], prep['_at'])
            clock = req['harbor_activation']['clock']
            self.assertEqual((clock['active_seconds'], clock['issued_unix'], clock['expires_unix'] - clock['issued_unix']),
                             (3600, int(act['t_send']), 3600))
            for key in ('t_send', 'prepare_round_trip_ms', 'activate_round_trip_ms', 'remaining_at_receipt_sent',
                        'remaining_seconds', 'deadline_monotonic', 'host_time_at_reply', 'sim_clock_capped',
                        'server_minus_session_deadline_s', 'server_minus_session_deadline_uncertainty_s'):
                self.assertIn(key, act)
            self.assertFalse(act['sim_clock_capped'])
            self.assertEqual(act['remaining_at_receipt_sent'], sent)
            # the stand-in server's deadline is the session deadline plus the prepare transit (0.05 s)
            self.assertGreaterEqual(c.sim.deadline - deadline, 0.05)
            self.assertAlmostEqual(act['server_minus_session_deadline_s'], c.sim.deadline - deadline,
                                   delta=act['server_minus_session_deadline_uncertainty_s'] + 0.01)
            self.assertGreaterEqual(c.info['clock_start_seconds'], 0.05)
            probes = json.loads((Path(d) / 'sdk_probe.json').read_text())
            self.assertEqual(probes['before_activation']['error_code'], 'not_started')
            self.assertTrue(probes['after_activation']['ok'])
            self.assertEqual(c.info['agent_sdk_probe'], probes)
            self.assertEqual(c.info['front_deadline']['deadline_epoch'], deadline)

    def test_capped_when_session_longer_than_sim_clock(self):
        import time
        with tempfile.TemporaryDirectory() as d:
            c = clock_companion(d, _ClockSim())
            self.run_both(c, _ProbeEnv(), time.time() + 5000.0)
            act = c.info['activation']
            self.assertTrue(act['sim_clock_capped'])
            self.assertEqual(act['remaining_at_receipt_sent'], 3600.0)

    def test_deadline_passed_raises_before_activation(self):
        import time
        with tempfile.TemporaryDirectory() as d:
            c = clock_companion(d, _ClockSim())
            with self.assertRaises(ValueError):
                self.run_both(c, _ProbeEnv(), time.time() - 1.0)
            self.assertEqual([r['op'] for r in c.sim.controls], ['__harbor_prepare'])
            self.assertIn('error', c.info['activation'])
            self.assertIn('clock_start_seconds', c.info)

    def test_activation_refused_raises(self):
        import time
        with tempfile.TemporaryDirectory() as d:
            c = clock_companion(d, _ClockSim(activate_ok=False))
            with self.assertRaises(RuntimeError) as cm:
                self.run_both(c, _ProbeEnv(), time.time() + 300.0)
            self.assertIn('activation refused', str(cm.exception))
            self.assertEqual(c.info['activation']['reply_error']['code'], 'activation_invalid')
            self.assertNotIn('__front_deadline', [r['op'] for r in c.sim.controls])

    def test_pre_probe_accepts_only_not_started(self):
        for pre in ({'ok': True, 'uid': 1000}, {'ok': False, 'error_code': 'deadline_passed', 'uid': 1000},
                    {'ok': False, 'error_code': 'not_started', 'uid': 0},
                    {'ok': None, 'exception': 'ConnectionRefusedError', 'uid': 1000}):
            with self.subTest(pre=pre), tempfile.TemporaryDirectory() as d:
                import asyncio
                c = clock_companion(d, _ClockSim())

                async def go():
                    c._setup = asyncio.create_task(_ready())
                    await c.before_clock(_ProbeEnv(pre=pre))
                with self.assertRaises(RuntimeError):
                    asyncio.run(go())
                self.assertIsNone(c._probe_env)
                self.assertEqual(c.sim.controls, [])
                self.assertIn('before_activation', json.loads((Path(d) / 'sdk_probe.json').read_text()))

    def test_post_probe_failure_raises(self):
        import time
        for env in (_ProbeEnv(post={'ok': False, 'uid': 1000}), _ProbeEnv(post={'ok': True, 'uid': 0}),
                    _ProbeEnv(post_raises=True)):
            with self.subTest(env=env.post), tempfile.TemporaryDirectory() as d:
                c = clock_companion(d, _ClockSim())
                with self.assertRaises(RuntimeError):
                    self.run_both(c, env, time.time() + 300.0, gather=False)
                self.assertTrue(c.info['activation']['reply_ok'])
                self.assertIn('after_activation', json.loads((Path(d) / 'sdk_probe.json').read_text()))
                self.assertIn('clock_start_seconds', c.info)
                for t in c._clock_tasks:
                    t.cancel()

    def test_pre_probe_script_sends_the_sdk_identity(self):
        """The server refuses a request without the package identity (``contract_mismatch``) before
        it checks activation, so the pre-activation probe must send it as the SDK does."""
        import builtins
        import contextlib
        import io as _io
        import sys as _sys
        import types
        from unittest import mock
        from caesrbench.agentpod.sim_companion import SDK_PRE_PROBE
        calls = []

        class Client:
            def call(self, op, **kw):
                calls.append((op, kw))
                ok = {'protocol_version', 'contract_sha256'} <= set(kw)
                code = 'not_started' if ok else 'contract_mismatch'
                return {'ok': False, 'error': {'code': code, 'message': 'm'}, 'time_left_s': None}

            def close(self):
                pass
        task = json.dumps({'protocol_version': 'harbor-c3-runtime-v1', 'contract_sha256': 'c' * 64, 'mode': 'x'})
        real_open = builtins.open

        def fake_open(path, *a, **k):
            return _io.StringIO(task) if path == '/public/task.json' else real_open(path, *a, **k)
        out = _io.StringIO()
        with mock.patch.dict(_sys.modules, {'c3_rpc': types.SimpleNamespace(Client=Client)}), \
                mock.patch('builtins.open', fake_open), contextlib.redirect_stdout(out):
            exec(compile(SDK_PRE_PROBE, 'sdk_probe_pre.py', 'exec'), {'__name__': '__main__'})
        _sys.path[:] = [p for p in _sys.path if p != '/public']
        self.assertEqual(calls, [('get_time', {'protocol_version': 'harbor-c3-runtime-v1',
                                               'contract_sha256': 'c' * 64})])
        line = [x for x in out.getvalue().splitlines() if x.startswith('WB_SDK_PRE_PROBE=')][0]
        self.assertEqual(json.loads(line.split('=', 1)[1])['error_code'], 'not_started')

    def test_without_before_clock_on_clock_start_raises(self):
        import asyncio
        import time
        with tempfile.TemporaryDirectory() as d:
            c = clock_companion(d, _ClockSim())
            with self.assertRaisesRegex(RuntimeError, 'before_clock did not complete'):
                asyncio.run(c.on_clock_start(time.time() + 100))
            self.assertEqual(c.sim.controls, [])
            self.assertEqual(c._clock_tasks, [])
            self.assertIn('error', c.info['activation'])

FAKE_BAD_NODES = {'fake-notready-node': ['NotReady']}
_NODE_PATCH: list = []


# ---- structurally off the cluster: no kubectl on PATH in this module
try:
    from tests import c3_offline
except ImportError:  # run as a plain script from src/tests
    import c3_offline


def setUpModule():
    c3_offline.enter()
    # build_sim_pod/build_agent_pod add the cluster's NotReady/DiskPressure nodes (nodes.excluded_nodes,
    # which runs `kubectl get nodes`); here the node query is replaced by a fixed fake answer.
    from unittest import mock as _mock
    from caesrbench.agentpod import nodes as _nodes
    _nodes.clear_cache()
    _NODE_PATCH.append(_mock.patch.object(_nodes, '_query', return_value=('ok (test fake)', dict(FAKE_BAD_NODES))))
    _NODE_PATCH[-1].start()


def tearDownModule():
    from caesrbench.agentpod import nodes as _nodes
    _NODE_PATCH.pop().stop()
    _nodes.clear_cache()
    c3_offline.leave()


class C3OfflineGuard(unittest.TestCase):
    def test_no_kubectl_on_path(self):
        import os as _os
        import shutil as _shutil
        self.assertIsNone(_shutil.which('kubectl'))
        self.assertEqual(_os.environ['PATH'], c3_offline.active_dir())

    def test_node_exclusion_uses_the_fake_node_query(self):
        from caesrbench.agentpod import nodes as _nodes
        pod = sim_pod.build_sim_pod(name='wb-ap-s5-x-sim', order_id='s5', exclude_nodes=('bad-node',))
        self.assertEqual(_nodes.exclusion_details()['cluster_query'], 'ok (test fake)')
        recorded = pod['metadata']['annotations'][_nodes.ANNOTATION].split(',')
        self.assertIn('fake-notready-node', recorded)
        self.assertIn('bad-node', recorded)
        exprs = pod['spec']['affinity']['nodeAffinity']['requiredDuringSchedulingIgnoredDuringExecution'][
            'nodeSelectorTerms'][0]['matchExpressions']
        self.assertTrue(any('fake-notready-node' in e['values'] for e in exprs if e['operator'] == 'NotIn'))
        self.assertEqual(sim_pod.check_sim_pod(pod), [])


# ---------------------------------------------------------------------------- evidence copy
def _tar(members) -> bytes:
    """``members``: (name, data) or ('link', name, target)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as tf:
        for m in members:
            if m[0] == 'link':
                ti = tarfile.TarInfo(m[1])
                ti.type, ti.linkname = tarfile.SYMTYPE, m[2]
                tf.addfile(ti)
            else:
                ti = tarfile.TarInfo(m[0])
                ti.size = len(m[1])
                tf.addfile(ti, io.BytesIO(m[1]))
    return buf.getvalue()


SHRANK = b'tar: world-audit.json: File shrank by 3702373 bytes; padding with zeros\ncommand terminated with exit code 1\n'
# The one-archive command exactly as it was before the per-file collect (default names).
OLD_COLLECT_SCRIPT = ('cd /workspace/session/c3-private && set -- ; for n in front/interactions.jsonl front.log '
                      'server.log world-result.json world-audit.json world-timing.json world-diagnostics.json '
                      'startup.json rpc-attempts.jsonl; do [ -f "$n" ] && set -- "$@" "$n"; done; tar -cf - "$@"')


class _CollectKube:
    """Fake ``kubectl exec`` for :meth:`SimPod.collect` (no cluster). ``files``: what the Pod holds;
    an archive holding a ``changing`` file fails as GNU tar does; ``archive_failures``: leading
    whole-archive failures; ``forge``: raw archive returned for one file's own copy."""

    def __init__(self, files, changing=(), archive_failures=0, forge=None):
        self.files, self.changing = dict(files), set(changing)
        self.archive_failures, self.forge = archive_failures, dict(forge or {})
        self.calls, self.deleted = [], []
        self.on_exec = None   # called on every exec (a fake clock advances here)

    def exec(self, pod, argv, *, stdin=None, timeout=None, container=None):
        from caesrbench.agentpod.backend_common import ExecOutput
        import shlex
        self.calls.append((pod, list(argv), timeout, container))
        if self.on_exec is not None:
            self.on_exec()
        script, args = argv[2], argv[4:]
        if 'stat -c' in script:
            return ExecOutput(0, ''.join(f'{len(self.files[n])} {n}\n' for n in args if n in self.files).encode(), b'')
        if script.endswith('tar -cf - "$1"'):
            name = args[0]
            if name in self.forge:
                return ExecOutput(0, self.forge[name], b'')
            if name not in self.files:
                return ExecOutput(1, b'', b'')
            if name in self.changing:
                return ExecOutput(1, b'x' * 512, f'tar: {name}: file changed as we read it\n'.encode())
            return ExecOutput(0, _tar([(name, self.files[name])]), b'')
        names = shlex.split(script.split('for n in ', 1)[1].split('; do', 1)[0])
        present = [n for n in names if n in self.files]
        if self.archive_failures > 0 or self.changing & set(present):
            self.archive_failures -= 1
            return ExecOutput(1, b'x' * 1024, SHRANK)
        return ExecOutput(0, _tar([(n, self.files[n]) for n in present]), b'')

    # cleanup side used by SimCompanion.stop
    def get_uid(self, name, kind):
        return 'pvc-uid'

    def delete(self, name, uid, kind):
        self.deleted.append((kind, name, uid))
        return True

    def confirm_gone(self, name, uid, kind, timeout):
        return True


FILES = {'front/interactions.jsonl': b'{"op":"step"}\n', 'server.log': b'log\n', 'world-result.json': b'{}',
         'world-audit.json': b'A' * 5000, 'startup.json': b'{"ok":true}'}


class SimCollect(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self._tmp.name) / 'simulator'
        self.sleeps = []
        self._sleep = mock.patch.object(sim_pod.time, 'sleep', self.sleeps.append)
        self._sleep.start()

    def tearDown(self):
        self._sleep.stop()
        self._tmp.cleanup()

    def _sim(self, kube):
        return sim_pod.SimPod(kube, 'wb-ap-x-sim', 'sim-uid', Path('/x'))

    def test_success_path_command_and_result_unchanged(self):
        for kw in ({}, dict(attempts=3, retry_wait=2.0, per_file=True),
                   dict(attempts=3, retry_wait=2.0, per_file=True, time_limit=600.0)):
            kube = _CollectKube(FILES)
            dest = self.dest / str(len(kw))
            got = self._sim(kube).collect(dest, **kw)
            self.assertEqual(kube.calls, [('wb-ap-x-sim', ['sh', '-c', OLD_COLLECT_SCRIPT, 'wb'], 300, 'sim')])
            self.assertEqual(got, sorted(FILES))
            self.assertEqual((dest / 'world-audit.json').read_bytes(), FILES['world-audit.json'])
        self.assertEqual(self.sleeps, [])

    def test_default_failure_raises_after_one_attempt(self):
        kube = _CollectKube(FILES, archive_failures=1)
        with self.assertRaisesRegex(sim_pod.KubeError, 'collect failed \\(rc=1\\): tar: world-audit.json: File shrank'):
            self._sim(kube).collect(self.dest)
        self.assertEqual(len(kube.calls), 1)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_archive_retried_then_succeeds(self):
        kube = _CollectKube(FILES, archive_failures=1)
        sim = self._sim(kube)
        got = sim.collect(self.dest, attempts=3, retry_wait=2.0, per_file=True)
        self.assertEqual(got, sorted(FILES))
        self.assertEqual([c[1][2] for c in kube.calls], [OLD_COLLECT_SCRIPT] * 2)
        self.assertEqual(self.sleeps, [2.0])
        self.assertEqual((sim.collect_report['method'], sim.collect_report['tar_attempts']), ('tar', 2))
        self.assertIn('File shrank', sim.collect_report['tar_errors'][0])

    def test_changing_file_lost_alone_after_three_archives(self):
        kube = _CollectKube(FILES, changing={'world-audit.json'})
        sim = self._sim(kube)
        got = sim.collect(self.dest, attempts=3, retry_wait=0, per_file=True)
        self.assertEqual(got, sorted(set(FILES) - {'world-audit.json'}))
        r = sim.collect_report
        self.assertEqual((r['method'], r['tar_attempts'], len(r['tar_errors'])), ('per_file', 3, 3))
        self.assertEqual(r['collected'], got)
        self.assertEqual([m['name'] for m in r['missing']], ['world-audit.json'])
        self.assertEqual(r['missing'][0]['bytes'], 5000)
        self.assertIn('file changed as we read it', r['missing'][0]['reason'])
        self.assertEqual(r['absent'], ['front.log', 'world-timing.json', 'world-diagnostics.json',
                                       'rpc-attempts.jsonl'])
        audit_tries = [c for c in kube.calls if c[1][4:] == ['world-audit.json']]
        self.assertEqual(len(audit_tries), 2)               # one retry for the changing file
        self.assertEqual(self.sleeps, [0, 0, 0])            # 2 between archives, 1 before the file retry
        self.assertEqual((self.dest / 'server.log').read_bytes(), b'log\n')
        self.assertFalse((self.dest / 'world-audit.json').exists())
        self.assertEqual([p.name for p in self.dest.iterdir() if p.name.startswith('.collect-')], [])

    def test_everything_fails_raises(self):
        kube = _CollectKube(FILES, changing=set(FILES))
        sim = self._sim(kube)
        with self.assertRaisesRegex(sim_pod.KubeError, 'no file copied'):
            sim.collect(self.dest, attempts=3, retry_wait=0, per_file=True)
        self.assertEqual(sorted(m['name'] for m in sim.collect_report['missing']), sorted(FILES))
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_per_file_extraction_keeps_safety_checks(self):
        forged = {'server.log': _tar([('../evil', b'x')]),
                  'startup.json': _tar([('link', 'startup.json', '/etc/passwd')]),
                  'world-result.json': _tar([('world-result.json', b'{}'), ('extra.json', b'1')])}
        kube = _CollectKube(FILES, changing={'world-audit.json'}, forge=forged)
        sim = self._sim(kube)
        got = sim.collect(self.dest, attempts=3, retry_wait=0, per_file=True)
        self.assertEqual(got, ['front/interactions.jsonl'])
        self.assertEqual(sorted(m['name'] for m in sim.collect_report['missing']),
                         ['server.log', 'startup.json', 'world-audit.json', 'world-result.json'])
        self.assertFalse((self.dest.parent / 'evil').exists())
        self.assertFalse(any(p.is_symlink() for p in self.dest.rglob('*')))

    def test_per_file_size_bound(self):
        kube = _CollectKube(FILES, changing={'front/interactions.jsonl'})
        sim = self._sim(kube)
        got = sim.collect(self.dest, attempts=1, retry_wait=0, per_file=True, max_bytes=100)
        self.assertNotIn('world-audit.json', got)
        audit = [m for m in sim.collect_report['missing'] if m['name'] == 'world-audit.json'][0]
        self.assertIn('TransferLimitError', audit['reason'])
        self.assertEqual(len([c for c in kube.calls if c[1][4:] == ['world-audit.json']]), 1)  # no retry

    def test_time_limit_used_up_during_per_file_copy(self):
        now = [1000.0]

        def advance(seconds):
            now[0] += seconds
        kube = _CollectKube(FILES, changing={'world-audit.json'})
        kube.on_exec = lambda: advance(100.0)          # every command takes 100 s
        self.sleeps.clear()
        sim = self._sim(kube)
        with mock.patch.object(sim_pod, '_clock', lambda: now[0]), \
                mock.patch.object(sim_pod.time, 'sleep', advance):
            got = sim.collect(self.dest, attempts=3, retry_wait=2.0, per_file=True, time_limit=600.0)
        # archives at 0, 102, 204 s; listing at 304 s; interactions at 404 s; server.log at 504 s
        # (timeout = the 96 s left); then the limit is used up and nothing more is sent
        self.assertEqual(got, ['front/interactions.jsonl', 'server.log'])
        self.assertEqual([c[2] for c in kube.calls], [300, 300, 300, 120, 120, 96.0])
        r = sim.collect_report
        self.assertEqual((r['method'], r['tar_attempts'], r['time_limit'], r['time_limit_hit']),
                         ('per_file', 3, 600.0, True))
        self.assertEqual(r['seconds'], 604.0)
        self.assertEqual(r['missing'], [{'name': n, 'reason': 'collect time limit', 'bytes': len(FILES[n])}
                                        for n in ('world-result.json', 'world-audit.json', 'startup.json')])
        self.assertEqual((self.dest / 'server.log').read_bytes(), b'log\n')
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), ['front', 'server.log'])

    def test_time_limit_caps_archive_retries(self):
        now = [0.0]
        kube = _CollectKube(FILES, archive_failures=5)
        kube.on_exec = lambda: now.__setitem__(0, now[0] + 250.0)
        sim = self._sim(kube)
        with mock.patch.object(sim_pod, '_clock', lambda: now[0]):
            with self.assertRaisesRegex(sim_pod.KubeError, 'File shrank'):
                sim.collect(self.dest, attempts=3, retry_wait=0, time_limit=400.0)
        self.assertEqual([c[2] for c in kube.calls], [300, 150.0])   # third attempt: no time left
        self.assertTrue(sim.collect_report['time_limit_hit'])

    def _stop(self, kube):
        import asyncio
        from types import SimpleNamespace
        from caesrbench.agentpod.sim_companion import SimCompanion
        comp = SimCompanion(C3Task())
        comp.run = SimpleNamespace(run_dir=Path(self._tmp.name), uids={}, log=lambda *a, **k: None)
        comp.kube, comp.sim, comp.identity = kube, self._sim(kube), None
        comp.name_, comp.uid, comp.pvc = 'wb-ap-x-sim', 'sim-uid', 'wb-ap-x-sim-ws'
        return asyncio.run(comp.stop())

    def test_stop_records_partial_copy(self):
        kube = _CollectKube(FILES, changing={'world-audit.json'})
        out = self._stop(kube)
        self.assertNotIn('collect_error', out)
        self.assertEqual(out['collected'], sorted(set(FILES) - {'world-audit.json'}))
        r = out['collect_report']
        self.assertEqual((r['method'], r['tar_attempts']), ('per_file', 3))
        self.assertEqual([(m['name'], m['bytes']) for m in r['missing']], [('world-audit.json', 5000)])
        self.assertEqual(self.sleeps, [2.0, 2.0, 2.0])
        self.assertEqual((r['time_limit'], r['time_limit_hit']), (600.0, False))
        self.assertIsInstance(r['seconds'], float)
        self.assertTrue(out['all_gone'])
        self.assertEqual(kube.deleted, [('pod', 'wb-ap-x-sim', 'sim-uid')])
        json.dumps(out)   # goes into run.json

    def test_stop_success_has_no_report(self):
        kube = _CollectKube(FILES)
        out = self._stop(kube)
        self.assertEqual(out['collected'], sorted(FILES))
        self.assertNotIn('collect_report', out)
        self.assertNotIn('collect_error', out)

    def test_stop_everything_fails_keeps_collect_error(self):
        kube = _CollectKube(FILES, changing=set(FILES))
        out = self._stop(kube)
        self.assertIn('no file copied', out['collect_error'])
        self.assertNotIn('collected', out)
        self.assertEqual(len(out['collect_report']['missing']), len(FILES))
        self.assertTrue(out['all_gone'])


if __name__ == '__main__':
    unittest.main()
