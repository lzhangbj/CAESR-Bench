"""a kubelet admission rejection (``OutOfcpu`` etc., no container ran) is a retryable
start failure on another node, in every Pod start path of the agent-in-Pod harness. Model-free;
fake kube objects only (no kubectl, no cluster)."""
from __future__ import annotations

import asyncio
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from caesrbench.agentpod import evaluate_c3_replay as replay
from caesrbench.agentpod import evaluate_common as ec
from caesrbench.agentpod import nodes, podspec, proxy_pod, runner, sim_companion, sim_pod
from caesrbench.agentpod.environment import AgentPodEnvironment
from caesrbench.agentpod.backend_common import ExecOutput, KubeError, admission_rejection
from caesrbench.agentpod.tasks import c3_simstart as ss
from caesrbench.agentpod.tasks_c3 import C3Task

TMP = os.environ.get('TMPDIR') or None

MSG = "Pod was rejected: Node didn't have enough resource: cpu, requested: 8000, used: 61000, capacity: 64000"
REJECTED = {'phase': 'Failed', 'reason': 'OutOfcpu', 'message': MSG}
READY = {'phase': 'Running', 'podIP': '192.0.2.9', 'conditions': [{'type': 'Ready', 'status': 'True'}],
         'initContainerStatuses': [{'name': 'egress-fw', 'state': {'terminated': {'exitCode': 0}}}]}
# Same reason and message, but a container had run (e.g. a kubelet restart re-admitting a running Pod).
STARTED_THEN_REJECTED = dict(REJECTED, containerStatuses=[
    {'name': 'main', 'containerID': 'containerd://abc', 'state': {'terminated': {'exitCode': 137}}}])
TASK_FAILED = {'phase': 'Failed', 'containerStatuses': [
    {'name': 'main', 'containerID': 'containerd://abc', 'state': {'terminated': {'exitCode': 1, 'reason': 'Error'}}}]}
FW_FAILED = {'phase': 'Pending', 'initContainerStatuses': [
    {'name': 'egress-fw', 'state': {'terminated': {'exitCode': 13, 'reason': 'Error'}}},
    {'name': 'prep', 'state': {'waiting': {'reason': 'PodInitializing'}}}]}


class FakeKube:
    """In-memory Pods and PVCs. Attempt n of a Pod name lands on ``plan[name][n-1]`` = (node, status)."""

    def __init__(self, plan: dict):
        self.plan = plan
        self.pods: dict = {}
        self.pvcs: dict = {}        # claim -> (pvc uid, owner pod uid)
        self.creates: list = []
        self.calls: list = []
        self.count: dict = {}
        self.namespace = 'ns1'

    def apply(self, spec):
        name = spec['metadata']['name']
        if name in self.pods:
            raise KubeError('AlreadyExists')
        n = self.count[name] = self.count.get(name, 0) + 1
        node, status = self.plan[name][n - 1]
        uid = f'{name}-uid-{n}'
        pod = copy.deepcopy(spec)
        pod['metadata']['uid'] = uid
        pod['spec']['nodeName'] = node
        pod['status'] = copy.deepcopy(status)
        self.pods[name] = pod
        self.creates.append(copy.deepcopy(spec))
        for v in spec['spec'].get('volumes') or []:
            if 'ephemeral' in v:
                self.pvcs[f'{name}-{v["name"]}'] = (f'pvc-{uid}', uid)
        return uid

    create = apply

    def get_pod(self, name):
        return copy.deepcopy(self.pods.get(name))

    def get_uid(self, name, kind='pod'):
        if kind == 'pod':
            p = self.pods.get(name)
            return p['metadata']['uid'] if p else None
        v = self.pvcs.get(name)
        return v[0] if v else None

    def owned_pvc_uid(self, claim, pod_uid):
        v = self.pvcs.get(claim)
        return v[0] if v and v[1] == pod_uid else None

    def delete(self, name, uid, kind='pod'):
        self.calls.append(('delete', kind, name, uid))
        if kind != 'pod':
            v = self.pvcs.get(name)
            if v and v[0] == uid:
                del self.pvcs[name]
            return bool(v)
        p = self.pods.get(name)
        if p is None:
            return False
        if p['metadata']['uid'] != uid:
            raise KubeError('uid differs; refusing to delete')
        del self.pods[name]
        for claim, (_puid, owner) in list(self.pvcs.items()):
            if owner == uid:
                del self.pvcs[claim]
        return True

    def confirm_gone(self, name, uid, kind='pod', timeout=0, interval=0):
        self.calls.append(('gone', kind, name, uid))
        return self.get_uid(name, kind) != uid

    def wait_ready(self, name, timeout, interval=0):
        p = self.get_pod(name)
        if p is None:
            raise KubeError(f'pod {name} disappeared')
        st = p['status']
        if st.get('phase') in ('Failed', 'Succeeded'):
            raise KubeError(f'pod {name} ended in phase {st["phase"]}: {st.get("reason", "")}')
        for cs in st.get('initContainerStatuses') or []:
            term = (cs.get('state') or {}).get('terminated')
            if term and term.get('exitCode'):
                raise KubeError(f'init container {cs["name"]} failed')
        if {c['type']: c['status'] for c in st.get('conditions') or []}.get('Ready') == 'True':
            return p
        raise KubeError(f'pod {name} not ready after {timeout}s')

    def recover_created(self, manifest, label_key):
        return None

    def logs(self, name, container, limit_bytes=65536):
        return ''

    def run(self, args, **kw):
        if args[:2] == ['get', 'pvc']:
            v = self.pvcs.get(args[2])
            return ExecOutput(0, f'{v[0]} {v[1]}'.encode(), b'') if v else ExecOutput(1, b'', b'NotFound')
        if args[:2] == ['get', 'pods,pvc']:
            return ExecOutput(0, '\n'.join(f'pod/{n}' for n in self.pods).encode(), b'')
        return ExecOutput(0, b'', b'')


def notin(spec: dict) -> set:
    out = set()
    for t in spec['spec']['affinity']['nodeAffinity']['requiredDuringSchedulingIgnoredDuringExecution'][
            'nodeSelectorTerms']:
        for e in t['matchExpressions']:
            if e['key'] == nodes.HOSTNAME_KEY and e['operator'] == 'NotIn':
                out |= set(e['values'])
    return out


NO_GLOBAL_EXCLUSION = mock.patch.object(nodes, 'exclusion_details', return_value={'nodes': ['bad-0']})


# --------------------------------------------------------------------------- recognition
class RecognitionTests(unittest.TestCase):
    def pod(self, st, node='n1'):
        return {'spec': {'nodeName': node}, 'status': st}

    def test_admission_reasons(self):
        for reason in ('OutOfcpu', 'OutOfmemory', 'OutOfpods', 'OutOfephemeral-storage', 'OutOfnvidia.com/gpu',
                       'NodeAffinity', 'NodeShutdown'):
            got = admission_rejection(self.pod(dict(REJECTED, reason=reason)))
            self.assertTrue(got and got.startswith(f'kubelet admission rejection {reason}: Pod was rejected'), reason)
        shutdown = {'phase': 'Failed', 'reason': 'NodeShutdown',
                    'message': 'Pod was rejected: Pod was rejected as the node is shutting down.'}
        self.assertIsNotNone(admission_rejection(self.pod(shutdown)))

    def test_not_admission(self):
        cases = [
            dict(REJECTED, reason='Terminated',
                 message='Pod was terminated in response to imminent node shutdown.'),
            dict(REJECTED, reason='Evicted', message='The node was low on resource: memory.'),
            dict(REJECTED, reason='DeadlineExceeded'),
            dict(REJECTED, reason='UnexpectedAdmissionError'),
            dict(REJECTED, reason='OutOf'),
            dict(REJECTED, message='node did not have enough cpu'),       # not the kubelet rejectPod message
            dict(REJECTED, phase='Pending'),
            STARTED_THEN_REJECTED,
            dict(REJECTED, initContainerStatuses=[{'name': 'egress-fw', 'state': {'running': {}}}]),
            dict(REJECTED, containerStatuses=[{'name': 'main', 'restartCount': 1, 'state': {'waiting': {}}}]),
            TASK_FAILED, READY, FW_FAILED]
        for st in cases:
            self.assertIsNone(admission_rejection(self.pod(st)), st)
        self.assertIsNone(admission_rejection(self.pod(REJECTED, node=None)))   # never bound to a node
        self.assertIsNone(admission_rejection(None))
        # a container waiting (never created) does not block the retry
        waiting = dict(REJECTED, containerStatuses=[{'name': 'main', 'state': {'waiting': {'reason': 'x'}}}])
        self.assertIsNotNone(admission_rejection(self.pod(waiting)))


# --------------------------------------------------------------------------- agent / evaluation Pods (env.start)
def make_env(kube, **kw):
    with NO_GLOBAL_EXCLUSION:
        return AgentPodEnvironment(order_id='s9g', name='wb-ap-s9g-env', kube=kube, ready_timeout_sec=5,
                                   delete_timeout_sec=1, **kw)


class EnvironmentStartTests(unittest.TestCase):
    NAME = 'wb-ap-s9g-env'

    def test_rejected_then_ready_on_second_node(self):
        kube = FakeKube({self.NAME: [('node-a', REJECTED), ('node-b', READY)]})
        env = make_env(kube)
        asyncio.run(env.start())
        self.assertEqual(env.pod_uid, f'{self.NAME}-uid-2')
        a1, a2 = env.start_attempts
        self.assertEqual((a1['node'], a1['outcome'], a1['cause'], a1['retry'], a1['retried'], a1['deleted']),
                         ('node-a', 'failed', 'admission_rejected', True, True, True))
        self.assertIn('kubelet admission rejection OutOfcpu', a1['reason'])
        self.assertEqual(a1['excluded_node'], 'node-a')
        self.assertIn(f'{self.NAME}-work', a1['pvc_uids'])
        self.assertEqual((a2['node'], a2['outcome']), ('node-b', 'ready'))
        first, second = kube.creates
        self.assertNotIn('node-a', notin(first))
        self.assertEqual(notin(second), {'bad-0', 'node-a'})
        self.assertEqual(podspec.check_agent_pod(second), [])
        # the old Pod and its PVC were confirmed gone by UID before the second create
        i_gone = kube.calls.index(('gone', 'pod', self.NAME, f'{self.NAME}-uid-1'))
        self.assertLess(i_gone, len(kube.calls))
        self.assertIn(('gone', 'pvc', f'{self.NAME}-work', f'pvc-{self.NAME}-uid-1'), kube.calls)
        gone = asyncio.run(ec.earlier_attempts_gone(env, kube))
        self.assertTrue(gone and all(gone.values()))

    def test_rejected_on_every_attempt(self):
        kube = FakeKube({self.NAME: [(f'node-{c}', REJECTED) for c in 'abcd']})
        env = make_env(kube)
        with self.assertRaises(KubeError):
            asyncio.run(env.start())
        self.assertEqual([a['node'] for a in env.start_attempts], ['node-a', 'node-b', 'node-c'])
        self.assertTrue(all(a['outcome'] == 'failed' and a['deleted'] and a['cause'] == 'admission_rejected'
                            for a in env.start_attempts))
        self.assertEqual([bool(a.get('retried')) for a in env.start_attempts], [True, True, False])
        self.assertEqual(len(kube.creates), 3)
        self.assertEqual(notin(kube.creates[2]), {'bad-0', 'node-a', 'node-b'})
        self.assertIn('OutOfcpu', env.start_failure['pod_status'])
        self.assertEqual(kube.pods, {})

    def test_started_container_is_not_retried(self):
        for status in (STARTED_THEN_REJECTED, TASK_FAILED):
            kube = FakeKube({self.NAME: [('node-a', status), ('node-b', READY)]})
            env = make_env(kube)
            with self.assertRaises(KubeError):
                asyncio.run(env.start())
            self.assertEqual(len(kube.creates), 1)
            self.assertFalse(env.start_attempts[0]['retry'])
            self.assertIsNone(env.start_attempts[0]['cause'])
            self.assertEqual(kube.pods, {})            # still deleted, as before

    def test_init_failure_unchanged_and_count_shared(self):
        kube = FakeKube({self.NAME: [('node-a', FW_FAILED), ('node-b', READY)]})
        env = make_env(kube)
        asyncio.run(env.start())
        self.assertEqual(env.start_attempts[0]['cause'], 'init_failure')
        self.assertIn('egress-fw', env.start_attempts[0]['reason'])
        # init failure and admission rejection share the START_RETRIES budget (3 attempts in total)
        kube = FakeKube({self.NAME: [('node-a', FW_FAILED), ('node-b', REJECTED), ('node-c', FW_FAILED),
                                     ('node-d', READY)]})
        env = make_env(kube)
        with self.assertRaises(KubeError):
            asyncio.run(env.start())
        self.assertEqual([a['cause'] for a in env.start_attempts], ['init_failure', 'admission_rejected', 'init_failure'])
        self.assertEqual(len(kube.creates), 3)

    def test_start_offline_pod_retries(self):
        name = 'wb-ap-s9g-eval-judge'
        kube = FakeKube({name: [('node-a', REJECTED), ('node-b', READY)]})

        def loader_running(k, pod, uid, timeout):
            if (k.get_pod(pod)['status'].get('phase')) == 'Failed':
                raise KubeError(f'pod {pod} ended in phase Failed')
            return {}
        with tempfile.TemporaryDirectory(dir=TMP) as d, NO_GLOBAL_EXCLUSION, \
                mock.patch.object(ec.mat, 'wait_loader_running', loader_running), \
                mock.patch.object(ec.mat, 'load', lambda *a, **k: []):
            ph = ec.Phases(Path(d))
            uids: dict = {}
            env = asyncio.run(ec.start_offline_pod(name=name, order_id='s9g', run_id='r1', mounts=[],
                                                   materials_size='1Gi', kube=kube, ph=ph, uids=uids,
                                                   start_timeout_sec=5))
            self.assertEqual(env.pod_uid, f'{name}-uid-2')
            self.assertEqual(uids['pods'][name], f'{name}-uid-2')
            self.assertEqual([a['outcome'] for a in env.start_attempts], ['failed', 'ready'])
            self.assertIn('node-a', notin(kube.creates[1]))
            # the evaluation Pod keeps an empty egress list on the replacement
            fw = [c for c in kube.creates[1]['spec']['initContainers'] if c['name'] == podspec.FIREWALL_CONTAINER][0]
            self.assertEqual(fw['env'][0], {'name': 'WB_EGRESS', 'value': ''})
            out = asyncio.run(ec.stop_pod(env, kube, 'r1'))
            self.assertTrue(out['all_gone'])
            self.assertIn(f'pod/{name}={name}-uid-1', out['confirmed_gone_by_uid'])


# --------------------------------------------------------------------------- raw Pods (helper)
class RawHelperTests(unittest.TestCase):
    NAME = 'wb-ap-s9g-raw'

    def spec(self):
        with NO_GLOBAL_EXCLUSION:
            return sim_pod.build_sim_pod(name=self.NAME, order_id='s9g', labels={'l': 'r'}, cpu='1', memory='1Gi',
                                         gpu_count=0, node_selector=None, active_deadline_seconds=100)

    def test_helper(self):
        kube = FakeKube({self.NAME: [('node-a', REJECTED), ('node-b', TASK_FAILED)]})
        spec = self.spec()
        attempts: list = []
        logged = []
        uid = kube.apply(spec)
        pvc = f'{self.NAME}-{sim_pod.WORK_VOLUME}'
        ok = asyncio.run(ec.retry_rejected_raw_pod(kube, name=self.NAME, uid=uid, spec=spec, check=sim_pod.check_sim_pod,
                                                   attempts=attempts, started=0.0, exc=KubeError('ended'),
                                                   pvc_uids={pvc: None}, log=lambda ev, **f: logged.append(ev)))
        self.assertTrue(ok)
        self.assertEqual(attempts[0]['pvc_uids'], {pvc: f'pvc-{uid}'})
        self.assertTrue(attempts[0]['deleted'] and attempts[0]['retried'])
        self.assertEqual(logged, ['start_attempt', 'start_retry'])
        self.assertIn('node-a', notin(spec))
        uid2 = kube.apply(spec)
        ok = asyncio.run(ec.retry_rejected_raw_pod(kube, name=self.NAME, uid=uid2, spec=spec, check=sim_pod.check_sim_pod,
                                                   attempts=attempts, started=0.0, exc=KubeError('ended'),
                                                   pvc_uids={pvc: None}))
        self.assertFalse(ok)                              # a container ran: not retried, not deleted here
        self.assertFalse(attempts[1]['retry'] or attempts[1]['deleted'])
        self.assertIn(self.NAME, kube.pods)

    def test_refused_when_spec_check_fails(self):
        kube = FakeKube({self.NAME: [('node-a', REJECTED)]})
        spec = self.spec()
        uid = kube.apply(spec)
        attempts: list = []
        ok = asyncio.run(ec.retry_rejected_raw_pod(kube, name=self.NAME, uid=uid, spec=spec,
                                                   check=lambda s: ['privileged'], attempts=attempts, started=0.0,
                                                   exc=KubeError('x')))
        self.assertFalse(ok)
        self.assertEqual(attempts[0]['retry_refused'], 'privileged')


# --------------------------------------------------------------------------- proxy Pod (runner)
class _FakeEnv:
    def __init__(self, *, order_id, pod_spec, kube, **kw):
        self.pod_spec, self.pod_name, self.pod_uid = pod_spec, pod_spec['metadata']['name'], None
        self.pvc_uids, self.events, self.before_ready = {}, [], None

    async def start(self):
        raise KubeError('agent Pod start stops this test')

    async def stop(self, delete=True):
        pass


class _Task:
    task_id = 'T.1'

    def prepare(self, host_dir):
        return []

    def instruction(self, seconds, lead):
        return 'do it'

    def materials_size(self):
        return '1Gi'

    def pod_kwargs(self):
        return {}

    def container_env(self):
        return {}

    def validate(self, path):
        return False, 'no'


class ProxyTests(unittest.TestCase):
    def run_dev(self, d, plan):
        with NO_GLOBAL_EXCLUSION, mock.patch.object(runner.uuid, 'uuid4', return_value=SimpleNamespace(hex='abcdef12')):
            name = proxy_pod.pod_name('s9g-abcdef')
            kube = FakeKube({name: plan})
            with mock.patch.object(runner, 'AgentPodEnvironment', _FakeEnv), \
                    mock.patch.object(runner.pp, 'start_proxy', lambda *a: 'digest'), \
                    mock.patch.object(runner.pp, 'fetch_log', lambda *a, **k: []), \
                    mock.patch.object(runner.pp.time, 'sleep', lambda s: None):
                out = asyncio.run(runner.run_development(_Task(), runner.AgentSpec(name='fake', argv=['true']),
                                                         seconds=60, order_id='s9g', run_dir=Path(d) / 'run',
                                                         kube=kube, start_timeout_sec=5))
        return out, kube, name, Path(d) / 'run'

    def test_rejected_then_ready(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            proxy_ready = {'phase': 'Running', 'podIP': '192.0.2.123'}
            out, kube, name, run_dir = self.run_dev(d, [('node-a', REJECTED), ('node-b', proxy_ready)])
            self.assertIn('agent Pod start stops this test', out['error'])   # got past the proxy
            a1, a2 = out['proxy_start_attempts']
            self.assertEqual((a1['node'], a1['cause'], a1['retried'], a1['deleted']),
                             ('node-a', 'admission_rejected', True, True))
            self.assertEqual(a2['outcome'], 'ready')
            self.assertEqual(len(kube.creates), 2)
            self.assertIn('node-a', notin(kube.creates[1]))
            self.assertEqual(proxy_pod.check_proxy_pod(kube.creates[1]), [])
            uids = json.loads((run_dir / 'uids.json').read_text())
            self.assertEqual((uids['proxy_pod'], uids['proxy_pod_earlier']), (f'{name}-uid-2', [f'{name}-uid-1']))
            self.assertTrue((run_dir / 'proxy_pod.attempt-2.json').is_file())
            cleanup = json.loads((run_dir / 'cleanup.json').read_text())
            self.assertTrue(cleanup['confirmed_gone_by_uid'][f'pod/{name}={name}-uid-1'])
            self.assertTrue(out['cleanup_all_gone'])
            phases = [json.loads(l) for l in (run_dir / 'phases.jsonl').read_text().splitlines()]
            self.assertIn('start_retry', [p['event'] for p in phases])
            self.assertNotIn('clock_start', [p['event'] for p in phases])

    def test_rejected_every_time(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            out, kube, name, run_dir = self.run_dev(d, [(f'node-{c}', REJECTED) for c in 'abcd'])
            self.assertIn('pod_start_failed', out['error'])
            self.assertIn('OutOfcpu', out['error'])
            self.assertEqual(len(out['proxy_start_attempts']), 3)
            self.assertEqual(len(kube.creates), 3)
            self.assertTrue(out['cleanup_all_gone'])

    def test_task_container_failure_not_retried(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            out, kube, name, run_dir = self.run_dev(d, [('node-a', TASK_FAILED), ('node-b', {})])
            self.assertEqual(len(kube.creates), 1)
            self.assertFalse(out['proxy_start_attempts'][0]['retry'])
            self.assertTrue(out['cleanup_all_gone'])


# --------------------------------------------------------------------------- C3 simulator companion Pod
class _Phase:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class SimCompanionTests(unittest.TestCase):
    def run_start(self, d, plan, env=None):
        task = C3Task(sim_exclude_nodes=('old-bad',))
        task.context = lambda: {'profile': 'p', 'contract_sha256': 'c'}
        c = sim_companion.SimCompanion(task, preflight_timeout=None)
        kube = FakeKube({'wb-ap-r1-sim': plan})
        run = SimpleNamespace(run_dir=Path(d), run_id='r1', order_id='s9g', uids={}, kube=kube, label_key='lbl',
                              active_deadline_seconds=100, start_timeout_sec=5, pod_times=lambda pod: {},
                              phase=lambda name: _Phase(), log=lambda ev, **kw: None)

        async def go():
            try:
                return await c.start(run)
            finally:
                if getattr(c, '_setup', None) is not None:
                    c._setup.cancel()
        with mock.patch.object(sim_companion.sim_pod, 'SimPod', lambda *a, **k: SimpleNamespace()), \
                mock.patch('caesrbench.agentpod.nodes.excluded_nodes', lambda *a, **k: []), \
                mock.patch.dict('os.environ', env or {}, clear=False):
            try:
                out = asyncio.run(go())
            except ec.PodStartFailed as exc:
                out = exc
        return c, kube, run, out

    def test_rejected_then_ready(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            c, kube, run, out = self.run_start(d, [('node-a', REJECTED), ('node-b', READY)])
            self.assertEqual(out, [('192.0.2.9', sim_pod.FRONT_PORT)])
            a1, a2 = c.info['sim_start_attempts']['wb-ap-r1-sim']
            self.assertEqual((a1['node'], a1['retried'], a2['outcome']), ('node-a', True, 'ready'))
            self.assertEqual(notin(kube.creates[1]), {'old-bad', 'node-a'})
            self.assertEqual(run.uids['sim_pod'], 'wb-ap-r1-sim-uid-2')
            self.assertEqual(run.uids['sim_attempts'][0]['uid'], 'wb-ap-r1-sim-uid-1')
            self.assertEqual(c._earlier[0]['pvc_uid'], 'pvc-wb-ap-r1-sim-uid-1')
            c.sim = None
            stop = asyncio.run(c.stop())
            self.assertTrue(stop['all_gone'])

    def test_rejected_every_time_and_pinned(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            c, kube, run, out = self.run_start(d, [(f'node-{x}', REJECTED) for x in 'abcd'])
            self.assertIsInstance(out, ec.PodStartFailed)
            self.assertIn('OutOfcpu', out.message)
            self.assertEqual(len(kube.creates), 3)
        with tempfile.TemporaryDirectory(dir=TMP) as d:   # the pinned test node is never swapped for another
            c, kube, run, out = self.run_start(d, [('pin-me', REJECTED), ('node-b', READY)],
                                               env={ss.FIRST_NODE_ENV: 'pin-me'})
            self.assertIsInstance(out, ec.PodStartFailed)
            self.assertEqual(len(kube.creates), 1)

    def test_task_container_failure_not_retried(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            c, kube, run, out = self.run_start(d, [('node-a', STARTED_THEN_REJECTED), ('node-b', READY)])
            self.assertIsInstance(out, ec.PodStartFailed)
            self.assertEqual(len(kube.creates), 1)


# --------------------------------------------------------------------------- C3 replay evaluation Pod
class ReplayTests(unittest.TestCase):
    def run_eval(self, d, statuses):
        out_dir = Path(d) / 'out'
        task = SimpleNamespace(
            task_id='D8.1', runtime_root=Path(d),
            context=lambda: {'profile': 'p', 'effective_contract': {}, 'contract_sha256': 'c'},
            budget=lambda: {'harbor_execution': {'stages': {'replay': {'resources': {
                'cpu_limit': 2, 'memory_limit_mib': 1024, 'gpu_count': 0}}}}})

        def freeze(task_id, source, out, contract):
            (out / 'frozen').mkdir(parents=True)
            (out / 'frozen' / 'freeze.json').write_text('{}')
            return {'receipt': {'files': {}}, 'replay_count': 1}

        class Sim:
            def __init__(self, *a, **k):
                pass

            def exec(self, *a, **k):
                raise RuntimeError('stop after the Pod start')

        class LazyKube(FakeKube):
            def apply(self, spec):
                self.plan.setdefault(spec['metadata']['name'], statuses)
                return super().apply(spec)
        kube = LazyKube({})
        with NO_GLOBAL_EXCLUSION, mock.patch.object(replay, 'freeze_on_host', freeze), \
                mock.patch.object(replay.sim_pod, 'SimPod', Sim):
            ov = asyncio.run(replay.evaluate(Path(d), out_dir, task=task, order_id='s9g', kube=kube,
                                             start_timeout_sec=5))
        return ov, kube, out_dir

    def test_rejected_then_ready(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            ov, kube, out_dir = self.run_eval(d, [('node-a', REJECTED), ('node-b', READY)])
            self.assertIn('stop after the Pod start', ov['error'])
            a1, a2 = ov['start_attempts']
            self.assertEqual((a1['cause'], a1['retried'], a2['outcome'], a2['node']),
                             ('admission_rejected', True, 'ready', 'node-b'))
            self.assertIn('node-a', notin(kube.creates[1]))
            self.assertEqual(sim_pod.check_sim_pod(kube.creates[1]), [])
            self.assertTrue(ov['cleanup']['all_gone'])
            self.assertTrue(ov['cleanup']['earlier_attempts_gone'])
            self.assertTrue(all(ov['cleanup']['earlier_attempts_gone'].values()))

    def test_rejected_every_time(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            ov, kube, out_dir = self.run_eval(d, [(f'node-{c}', REJECTED) for c in 'abcd'])
            self.assertEqual(ov['reason'], 'pod_start_failed')
            self.assertIn('OutOfcpu', ov['pod_start_failed']['message'])
            self.assertEqual(len(ov['start_attempts']), 3)
            self.assertEqual(len(kube.creates), 3)
            self.assertTrue(ov['cleanup']['all_gone'])

    def test_task_container_failure_not_retried(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            ov, kube, out_dir = self.run_eval(d, [('node-a', TASK_FAILED), ('node-b', READY)])
            self.assertEqual(ov['reason'], 'pod_start_failed')
            self.assertEqual(len(kube.creates), 1)
            self.assertTrue(ov['cleanup']['all_gone'])


if __name__ == '__main__':
    unittest.main()
