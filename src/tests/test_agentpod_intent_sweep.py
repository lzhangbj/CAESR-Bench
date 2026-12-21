"""intent records before every create request, and the leftover sweep in every cleanup
(by intended name, and by this run's label AND name prefix; UID-precondition deletes; a failed sweep
is never clean). Model-free; in-memory fake kube objects only (no kubectl, no cluster)."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from caesrbench.agentpod import evaluate_common as ec
from caesrbench.agentpod import nodes, proxy_pod, runner, sim_companion, sim_pod
from caesrbench.agentpod import sweep as sw
from caesrbench.agentpod.backend_common import ExecOutput, KubeError
from caesrbench.agentpod.tasks_c3 import C3Task

try:
    from tests import test_agentpod_admission_retry as base
except ImportError:  # run from src/tests
    import test_agentpod_admission_retry as base

TMP = os.environ.get('TMPDIR') or None
READY = base.READY
LABEL = ec.RUN_LABEL
NO_GLOBAL_EXCLUSION = base.NO_GLOBAL_EXCLUSION


class LabelKube(base.FakeKube):
    """FakeKube whose ``get pods,pvc -l`` honours the selector. ``land_then_fail``: names whose
    create lands on the server but the client sees an error. ``get_pod_fails``: names whose next
    ``get_pod`` raises (defeats the creator's own recovery, so only the sweep can find it).
    ``block``: names whose create waits for ``release`` (to cancel the caller meanwhile)."""

    def __init__(self, plan, *, land_then_fail=(), get_pod_fails=(), block=(), list_rc=0):
        super().__init__(plan)
        self.land_then_fail, self.get_pod_fails = set(land_then_fail), set(get_pod_fails)
        self.block, self.release, self.list_rc = set(block), threading.Event(), list_rc
        self.intent_seen_before_create: list = []
        self.intent_files: list = []

    def apply(self, spec):
        name = spec['metadata']['name']
        for f in self.intent_files:   # the intent must already be on disk
            self.intent_seen_before_create.append(
                any(json.loads(l).get('name') == name for l in Path(f).read_text().splitlines()))
        if name in self.block:
            self.release.wait(10)
        uid = super().apply(spec)
        if name in self.land_then_fail:
            raise KubeError('create: connection reset by peer (the object was created)')
        return uid

    create = apply

    def get_pod(self, name):
        if name in self.get_pod_fails:
            self.get_pod_fails.discard(name)
            raise KubeError('get pod: i/o timeout')
        return super().get_pod(name)

    def add_foreign(self, name, labels):
        self.pods[name] = {'metadata': {'name': name, 'uid': f'{name}-uid', 'labels': dict(labels)},
                           'spec': {'nodeName': 'n'}, 'status': {}}

    def run(self, args, **kw):
        if args[:2] == ['get', 'pods,pvc'] and '-l' in args:
            if self.list_rc:
                return ExecOutput(self.list_rc, b'', b'Unable to connect to the server')
            sel = args[args.index('-l') + 1]
            if ' in (' in sel:
                key, vals = sel.split(' in (')
                values = set(vals.rstrip(')').split(','))
            else:
                key, _, v = sel.partition('=')
                values = {v}
            names = [f'pod/{n}' for n, p in self.pods.items() if p['metadata'].get('labels', {}).get(key) in values]
            for claim, (_puid, owner) in self.pvcs.items():
                pod = next((p for p in self.pods.values() if p['metadata']['uid'] == owner), None)
                if pod is None or pod['metadata'].get('labels', {}).get(key) in values:
                    names.append(f'persistentvolumeclaim/{claim}')
            return ExecOutput(0, '\n'.join(names).encode(), b'')
        return super().run(args, **kw)


def sim_spec(name, run_id):
    with NO_GLOBAL_EXCLUSION:
        return sim_pod.build_sim_pod(name=name, order_id='s9h', labels={LABEL: run_id}, cpu='1', memory='1Gi',
                                     gpu_count=0, node_selector=None, active_deadline_seconds=100)


def no_settle():
    return mock.patch.object(sw, 'SETTLE_SEC', 0.0)


# --------------------------------------------------------------------------- the sweep itself
class SweepTests(unittest.TestCase):
    RUN = 'r9h-abc'
    NAME = 'wb-ap-r9h-abc-replay'

    def test_interrupted_create_found_by_name_and_deleted_by_uid(self):
        kube = LabelKube({self.NAME: [('n1', READY)]})
        intents = sw.Intents()
        rec = intents.record(sim_spec(self.NAME, self.RUN))
        kube.apply(sim_spec(self.NAME, self.RUN))            # landed; the creator never saw the UID
        with no_settle():
            out = asyncio.run(sw.sweep(kube, intents, label_key=LABEL, label_values=[self.RUN], prefix=self.NAME))
        self.assertEqual(rec['claims'], [f'{self.NAME}-{sim_pod.WORK_VOLUME}'])
        self.assertEqual(out['status'], 'clean')
        rows = {(r['kind'], r['name']): r for r in out['found_by_sweep']}
        self.assertEqual(rows[('pod', self.NAME)]['source'], 'intent_name')
        self.assertTrue(rows[('pod', self.NAME)]['gone'])
        self.assertIn(('delete', 'pod', self.NAME, f'{self.NAME}-uid-1'), kube.calls)   # UID precondition
        self.assertEqual(kube.pods, {})
        self.assertEqual(kube.pvcs, {})

    def test_label_and_prefix_both_required(self):
        kube = LabelKube({self.NAME: [('n1', READY)]})
        intents = sw.Intents()
        rec = intents.record(sim_spec(self.NAME, self.RUN))
        intents.outcome(rec, state='created', uid=kube.apply(sim_spec(self.NAME, self.RUN)))   # uid known, left
        kube.add_foreign('wb-ap-someone-else', {LABEL: self.RUN})          # our label, not our prefix
        kube.add_foreign(f'{self.NAME}-x', {LABEL: 'another-run'})        # our prefix, not our label
        out = asyncio.run(sw.sweep(kube, intents, label_key=LABEL, label_values=[self.RUN], prefix=self.NAME))
        self.assertEqual(out['status'], 'clean')
        self.assertEqual({r['source'] for r in out['found_by_sweep']}, {'label_and_prefix'})
        self.assertIn('pod/wb-ap-someone-else', out['ignored_other_prefix'])
        self.assertEqual(set(kube.pods), {'wb-ap-someone-else', f'{self.NAME}-x'})       # untouched
        self.assertFalse([c for c in kube.calls if c[0] == 'delete' and 'someone' in c[2]])

    def test_failures_are_unknown_never_clean(self):
        kube = LabelKube({}, list_rc=1)
        out = asyncio.run(sw.sweep(kube, [], label_key=LABEL, label_values=[self.RUN], prefix=self.NAME))
        self.assertEqual((out['status'], out['clean']), ('unknown', False))
        kube = LabelKube({})
        kube.get_uid = mock.Mock(side_effect=KubeError('forbidden'))
        intents = sw.Intents()
        intents.record(sim_spec(self.NAME, self.RUN))
        with no_settle():
            out = asyncio.run(sw.sweep(kube, intents, label_key=LABEL, label_values=[self.RUN], prefix=self.NAME))
        self.assertEqual((out['status'], out['clean']), ('unknown', False))
        for prefix in ('', 'wb-ap-', 'other-x', 'wb-ap-r'):
            out = asyncio.run(sw.sweep(LabelKube({}), [], label_key=LABEL, label_values=[self.RUN], prefix=prefix))
            self.assertEqual(out['status'], 'unknown', prefix)
        out = asyncio.run(sw.sweep(LabelKube({}), [], label_key=LABEL, label_values=[], prefix=self.NAME))
        self.assertEqual(out['status'], 'unknown')

    def test_nothing_left_is_clean(self):
        out = asyncio.run(sw.sweep(LabelKube({}), [], label_key=LABEL, label_values=[self.RUN], prefix=self.NAME))
        self.assertEqual((out['status'], out['found_by_sweep']), ('clean', []))

    def test_delete_not_confirmed_is_not_clean(self):
        kube = LabelKube({self.NAME: [('n1', READY)]})
        kube.apply(sim_spec(self.NAME, self.RUN))
        kube.confirm_gone = lambda *a, **k: False
        out = asyncio.run(sw.sweep(kube, [], label_key=LABEL, label_values=[self.RUN], prefix=self.NAME))
        self.assertEqual(out['status'], 'not_clean')

    def test_create_records_intent_first_and_waits_when_cancelled(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            path = Path(d) / sw.INTENT_FILE
            kube = LabelKube({self.NAME: [('n1', READY)]}, block={self.NAME})
            kube.intent_files.append(path)
            intents = sw.Intents(path)

            async def go():
                t = asyncio.ensure_future(sw.create(kube.apply, sim_spec(self.NAME, self.RUN), intents, role='replay'))
                await asyncio.sleep(0.05)
                t.cancel()                                  # SIGINT under asyncio.run cancels the main task
                await asyncio.sleep(0.05)
                self.assertFalse(t.done())                  # still waiting for the in-flight create
                kube.release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await t
            asyncio.run(go())
            self.assertEqual(kube.intent_seen_before_create, [True])
            rows = [json.loads(l) for l in path.read_text().splitlines()]
            self.assertEqual([r['event'] for r in rows], ['intent', 'outcome'])
            self.assertEqual(rows[0]['claims'], [f'{self.NAME}-{sim_pod.WORK_VOLUME}'])
            self.assertEqual(rows[0]['labels'][LABEL], self.RUN)
            self.assertEqual((rows[1]['state'], rows[1]['uid_seen'], rows[1]['create_finished']),
                             ('interrupted', f'{self.NAME}-uid-1', True))
            self.assertEqual(intents.unresolved(), intents.records)          # still swept by name
            recs = sw.read_intents(path)
            self.assertEqual(recs[0]['state'], 'interrupted')
            with no_settle():
                res = asyncio.run(sw.sweep_file(kube, path, label_key=LABEL))
            self.assertTrue(res['clean'])
            self.assertEqual(kube.pods, {})


# --------------------------------------------------------------------------- agent / evaluation Pods
class OfflinePodTests(unittest.TestCase):
    NAME = 'wb-ap-s9h-r1-judge'

    def start(self, d, kube):
        def loader_running(k, pod, uid, timeout):
            return {}
        with NO_GLOBAL_EXCLUSION, mock.patch.object(ec.mat, 'wait_loader_running', loader_running), \
                mock.patch.object(ec.mat, 'load', lambda *a, **k: []):
            ph = ec.Phases(Path(d))
            holder: dict = {}
            uids: dict = {}
            try:
                env = asyncio.run(ec.start_offline_pod(name=self.NAME, order_id='s9h', run_id='r1-judge', mounts=[],
                                                       materials_size='1Gi', kube=kube, ph=ph, uids=uids,
                                                       start_timeout_sec=5, env_holder=holder))
                err = None
            except BaseException as exc:  # noqa: BLE001
                env, err = holder['env'], exc
            with no_settle():
                out = asyncio.run(ec.stop_pod(env, kube, 'r1-judge'))
            return env, err, out

    def test_create_error_after_server_created(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            kube = LabelKube({self.NAME: [('n1', READY)]}, land_then_fail={self.NAME}, get_pod_fails={self.NAME})
            env, err, out = self.start(d, kube)
            self.assertIsInstance(err, ec.PodStartFailed)
            self.assertIsNone(env.pod_uid)                        # the UID table never had it
            self.assertTrue(out['all_gone'])
            found = {(r['kind'], r['name']) for r in out['sweep']['found_by_sweep']}
            self.assertIn(('pod', self.NAME), found)
            self.assertEqual(kube.pods, {})
            self.assertEqual(kube.pvcs, {})
            rows = [json.loads(l) for l in (Path(d) / sw.INTENT_FILE).read_text().splitlines()]
            self.assertEqual((rows[0]['event'], rows[0]['name']), ('intent', self.NAME))
            self.assertEqual(rows[1]['state'], 'create_failed')

    def test_cancelled_while_create_in_flight(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            kube = LabelKube({self.NAME: [('n1', READY)]}, block={self.NAME}, get_pod_fails={self.NAME})
            with NO_GLOBAL_EXCLUSION:
                ph = ec.Phases(Path(d))
            holder: dict = {}

            async def go():
                with mock.patch.object(ec.mat, 'wait_loader_running', lambda *a: {}), \
                        mock.patch.object(ec.mat, 'load', lambda *a, **k: []), NO_GLOBAL_EXCLUSION:
                    t = asyncio.ensure_future(ec.start_offline_pod(
                        name=self.NAME, order_id='s9h', run_id='r1-judge', mounts=[], materials_size='1Gi',
                        kube=kube, ph=ph, uids={}, start_timeout_sec=5, env_holder=holder))
                    await asyncio.sleep(0.1)
                    t.cancel()
                    threading.Timer(0.2, kube.release.set).start()
                    with self.assertRaises(asyncio.CancelledError):
                        await t
                with no_settle():
                    return await ec.stop_pod(holder['env'], kube, 'r1-judge')
            out = asyncio.run(go())
            self.assertTrue(out['all_gone'])
            self.assertIn(('pod', self.NAME), {(r['kind'], r['name']) for r in out['sweep']['found_by_sweep']})
            self.assertEqual(kube.pods, {})

    def test_sweep_failure_is_not_clean_and_foreign_prefix_untouched(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            kube = LabelKube({self.NAME: [('n1', READY)]}, land_then_fail={self.NAME}, get_pod_fails={self.NAME})
            kube.get_uid = mock.Mock(side_effect=KubeError('Unable to connect to the server'))
            env, err, out = self.start(d, kube)
            self.assertEqual(out['sweep']['status'], 'unknown')
            self.assertFalse(out['all_gone'])
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            kube = LabelKube({self.NAME: [('n1', READY)]})
            kube.add_foreign('wb-ap-not-this-run', {LABEL: 'r1-judge'})
            env, err, out = self.start(d, kube)
            self.assertIsNone(err)
            self.assertIn('wb-ap-not-this-run', kube.pods)               # never deleted on the label alone
            self.assertIn('pod/wb-ap-not-this-run', out['sweep']['ignored_other_prefix'])

    def test_normal_run_unchanged(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            kube = LabelKube({self.NAME: [('n1', READY)]})
            env, err, out = self.start(d, kube)
            self.assertIsNone(err)
            self.assertTrue(out['all_gone'])
            self.assertEqual((out['sweep']['status'], out['sweep']['found_by_sweep']), ('clean', []))
            self.assertEqual(out['sweep']['looked_up_by_name'], [])        # its UID was recorded
            rows = [json.loads(l) for l in (Path(d) / sw.INTENT_FILE).read_text().splitlines()]
            self.assertEqual([(r['event'], r.get('state')) for r in rows], [('intent', 'intended'),
                                                                           ('outcome', 'created')])


# --------------------------------------------------------------------------- proxy Pod (runner)
class ProxyTests(unittest.TestCase):
    def run_dev(self, d, kube_kw):
        with NO_GLOBAL_EXCLUSION, no_settle(), \
                mock.patch.object(runner.uuid, 'uuid4', return_value=SimpleNamespace(hex='abcdef12')):
            name = proxy_pod.pod_name('s9h-abcdef')
            kube = LabelKube({name: [('n1', {'phase': 'Running', 'podIP': '192.0.2.123'})]}, **kube_kw(name))
            with mock.patch.object(runner, 'AgentPodEnvironment', base._FakeEnv), \
                    mock.patch.object(runner.pp, 'start_proxy', lambda *a: 'digest'), \
                    mock.patch.object(runner.pp, 'fetch_log', lambda *a, **k: []), \
                    mock.patch.object(runner.pp.time, 'sleep', lambda s: None):
                out = asyncio.run(runner.run_development(base._Task(), runner.AgentSpec(name='fake', argv=['true']),
                                                         seconds=60, order_id='s9h', run_dir=Path(d) / 'run',
                                                         kube=kube, start_timeout_sec=5))
        return out, kube, name, Path(d) / 'run'

    def test_proxy_create_error_after_server_created(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            out, kube, name, run_dir = self.run_dev(d, lambda n: {'land_then_fail': {n}})
            self.assertIn('connection reset', out['error'])
            cleanup = json.loads((run_dir / 'cleanup.json').read_text())
            self.assertEqual([(r['name'], r['gone']) for r in cleanup['sweep']['found_by_sweep']], [(name, True)])
            self.assertTrue(out['cleanup_all_gone'])
            self.assertEqual(kube.pods, {})
            rows = [json.loads(l) for l in (run_dir / sw.INTENT_FILE).read_text().splitlines()]
            self.assertEqual((rows[0]['name'], rows[0]['role']), (name, 'proxy'))

    def test_normal_proxy_and_sweep_failure(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            out, kube, name, run_dir = self.run_dev(d, lambda n: {})
            cleanup = json.loads((run_dir / 'cleanup.json').read_text())
            self.assertEqual((cleanup['sweep']['status'], cleanup['sweep']['found_by_sweep']), ('clean', []))
            self.assertTrue(out['cleanup_all_gone'])
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            out, kube, name, run_dir = self.run_dev(d, lambda n: {'list_rc': 1})
            cleanup = json.loads((run_dir / 'cleanup.json').read_text())
            self.assertEqual(cleanup['sweep']['status'], 'unknown')
            self.assertFalse(out['cleanup_all_gone'])


# --------------------------------------------------------------------------- C3 simulator companion
class SimCompanionTests(unittest.TestCase):
    def run_start(self, d, **kube_kw):
        task = C3Task(sim_exclude_nodes=())
        task.context = lambda: {'profile': 'p', 'contract_sha256': 'c'}
        c = sim_companion.SimCompanion(task, preflight_timeout=None)
        kube = LabelKube({'wb-ap-r1-sim': [('n1', READY)]}, **kube_kw)
        kube.add_foreign('wb-ap-r1-agent', {LABEL: 'r1'})      # same run label, the runner's: not the companion's
        run = SimpleNamespace(run_dir=Path(d), run_id='r1', order_id='s9h', uids={}, kube=kube, label_key=LABEL,
                              active_deadline_seconds=100, start_timeout_sec=5, pod_times=lambda pod: {},
                              phase=lambda name: base._Phase(), log=lambda ev, **kw: None)

        async def go():
            try:
                return await c.start(run)
            except BaseException as exc:  # noqa: BLE001
                return exc
            finally:
                if getattr(c, '_setup', None) is not None:
                    c._setup.cancel()
        with mock.patch.object(sim_companion.sim_pod, 'SimPod', lambda *a, **k: SimpleNamespace()), \
                mock.patch('caesrbench.agentpod.nodes.excluded_nodes', lambda *a, **k: []):
            out = asyncio.run(go())
            c.sim = None
            with no_settle():
                stop = asyncio.run(c.stop())
        return c, kube, out, stop

    def test_create_error_after_server_created(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            c, kube, out, stop = self.run_start(d, land_then_fail={'wb-ap-r1-sim'})
            self.assertIsInstance(out, KubeError)
            self.assertTrue(stop['all_gone'])
            self.assertEqual([r['name'] for r in stop['sweep']['found_by_sweep'] if r['kind'] == 'pod'],
                             ['wb-ap-r1-sim'])
            self.assertEqual(set(kube.pods), {'wb-ap-r1-agent'})            # the other prefix is untouched
            self.assertTrue((Path(d) / 'sim_intents.jsonl').is_file())

    def test_normal(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            c, kube, out, stop = self.run_start(d)
            self.assertEqual(out, [('192.0.2.9', sim_pod.FRONT_PORT)])
            self.assertTrue(stop['all_gone'])
            self.assertEqual(stop['sweep']['found_by_sweep'], [])
            self.assertEqual(set(kube.pods), {'wb-ap-r1-agent'})

    def test_sweep_failure(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            c, kube, out, stop = self.run_start(d, list_rc=1)
            self.assertFalse(stop['all_gone'])


# --------------------------------------------------------------------------- C3 replay evaluation Pod
class ReplayTests(unittest.TestCase):
    def test_create_error_after_server_created(self):
        class Kube(LabelKube):
            def apply(self, spec):
                self.plan.setdefault(spec['metadata']['name'], [('n1', READY)])
                self.land_then_fail.add(spec['metadata']['name'])
                return super().apply(spec)
        with tempfile.TemporaryDirectory(dir=TMP) as d, no_settle():
            kube = Kube({})
            ov = self._eval(d, kube)
            self.assertIn('connection reset', ov['error'])
            self.assertIsNone(ov['cleanup']['uids']['pod'])               # the UID table never had it
            self.assertTrue(ov['cleanup_all_gone'])
            found = ov['cleanup']['sweep']['found_by_sweep']
            self.assertEqual({r['kind'] for r in found}, {'pod', 'pvc'})
            self.assertTrue(all(r['gone'] for r in found))
            self.assertEqual(kube.pods, {})
            self.assertTrue((Path(d) / 'out' / sw.INTENT_FILE).is_file())

    def _eval(self, d, kube):
        from caesrbench.agentpod import evaluate_c3_replay as replay
        task = SimpleNamespace(
            task_id='D8.1', runtime_root=Path(d),
            context=lambda: {'profile': 'p', 'effective_contract': {}, 'contract_sha256': 'c'},
            budget=lambda: {'harbor_execution': {'stages': {'replay': {'resources': {
                'cpu_limit': 2, 'memory_limit_mib': 1024, 'gpu_count': 0}}}}})

        def freeze(task_id, source, out, contract):
            (out / 'frozen').mkdir(parents=True)
            (out / 'frozen' / 'freeze.json').write_text('{}')
            return {'receipt': {'files': {}}, 'replay_count': 1}
        with NO_GLOBAL_EXCLUSION, mock.patch.object(replay, 'freeze_on_host', freeze):
            return asyncio.run(replay.evaluate(Path(d), Path(d) / 'out', task=task, order_id='s9h', kube=kube,
                                               start_timeout_sec=5))


if __name__ == '__main__':
    unittest.main()
