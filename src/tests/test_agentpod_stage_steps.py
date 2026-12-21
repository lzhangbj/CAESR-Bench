"""steps inside an evaluation stage, ``_stage_result.json``, shared node exclusion,
directories in bounded copies, materials at arbitrary container paths. Model-free, no cluster."""
from __future__ import annotations

import asyncio
import io
import json
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from caesrbench.agentpod import evaluate_common as ec
from caesrbench.agentpod import materials as mat
from caesrbench.agentpod import nodes
from caesrbench.agentpod import podspec, proxy_pod, sim_pod
from caesrbench.agentpod.environment import safe_extract
from caesrbench.agentpod.backend_common import ExecOutput
from caesrbench.agentpod.runtime_layout import Source
from caesrbench.agentpod.tasks.spec import Material, Resources


class _Res:
    def __init__(self, stdout='', stderr='', return_code=0):
        self.stdout, self.stderr, self.return_code = stdout, stderr, return_code


class _Env:
    """Fake offline Pod: records the order of file writes and commands; ``rcs`` maps a
    command substring to an exit code; time advances ``run`` per command."""

    def __init__(self, rcs=None, run=2.0):
        self.rcs, self.run = rcs or {}, run
        self.calls, self.files, self.clock = [], {}, 0.0
        self.pod_name, self.pod_uid, self.pvc_uids = 'p', 'u', {}

    async def put_file_bytes(self, path, data, mode=0o644):
        self.calls.append(('put', path))
        self.files[path] = data

    async def exec(self, command, cwd=None, env=None, timeout_sec=None):
        self.calls.append(('exec', command, timeout_sec, dict(env or {})))
        if command.startswith('mkdir -p') or command.startswith('[ -e'):
            return _Res()
        self.clock += self.run
        for key, rc in self.rcs.items():
            if key in command:
                if rc == 124:
                    return _Res(stderr='Command timed out after 1 seconds', return_code=124)
                return _Res(stdout='out ' + key, stderr='err ' + key, return_code=rc)
        return _Res(stdout='ok', stderr='')

    async def kill_all(self):
        return 0

    async def download_file(self, src, dst):
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        Path(dst).write_text('{"ok": 1}')
        return {'files': 1, 'bytes': 9, 'skipped': []}


def _run_chain(stages, d, envs, shared=None):
    """run_stages with fake Pods; returns (overview, list of start kwargs)."""
    started, it = [], iter(envs)

    async def start(**kw):
        started.append(kw)
        return next(it)

    async def stop(e, kube, rid):
        return {'all_gone': True}
    clock = lambda: sum(e.clock for e in envs)  # noqa: E731
    with mock.patch.object(ec, 'start_offline_pod', start), mock.patch.object(ec, 'stop_pod', stop), \
            mock.patch.object(ec.time, 'monotonic', clock), \
            mock.patch.object(nodes, 'exclusion_details', return_value={'nodes': ['x']}):
        out = asyncio.run(ec.run_stages(stages, Path(d) / 'run', shared_seconds=shared, order_id='t',
                                        kube=mock.Mock()))
    return out, started


class StepValidationTests(unittest.TestCase):
    def test_stage_with_steps_needs_no_argv_and_zero_seconds(self):
        s = [ec.Step('one', ['true'], 5)]
        st = ec.Stage(name='a', materials=[], resources=Resources(), outputs=['r.json'], steps=s)
        self.assertEqual(st.timed_seconds(), 5.0)
        with self.assertRaises(ValueError):
            ec.Stage(name='a', argv=['true'], resources=Resources(), steps=s)
        with self.assertRaises(ValueError):
            ec.Stage(name='a', seconds=10, resources=Resources(), steps=s)
        with self.assertRaises(ValueError):
            ec.Stage(name='a', resources=Resources(), steps=[])
        with self.assertRaises(ValueError):
            ec.Stage(name='a', resources=Resources(), steps=[ec.Step('x', ['a'], 1), ec.Step('x', ['b'], 1)])
        with self.assertRaises(ValueError):       # no argv and no steps
            ec.Stage(name='a', resources=Resources())
        with self.assertRaises(ValueError):
            ec.Stage(name='a', argv=['t'], resources=Resources(), seconds=1, outputs=[ec.STAGE_RESULT])
        # Positional construction as before still works.
        st = ec.Stage('judge', ['t'], [], Resources(), 10, ['r.json'])
        self.assertIsNone(st.steps)

    def test_late_file_paths(self):
        ec.Step('s', ['t'], 1, late_files={'/work/in/x.json': 'f', '/tmp/y': 'f'})
        for bad in ('/etc/x', 'work/x', '/work/../etc/x', '/work/.caesrbench/exec/x', '/workx/a', '/work//a'):
            with self.assertRaises(ValueError, msg=bad):
                ec.Step('s', ['t'], 1, late_files={bad: 'f'})
        with self.assertRaises(ValueError):
            ec.Step('s', ['t'], 0)


class StepRunTests(unittest.TestCase):
    def test_steps_late_file_order_and_stage_result(self):
        with tempfile.TemporaryDirectory() as d:
            late = Path(d) / 'late.json'
            late.write_text('{"k": 2}')
            a = ec.Stage(name='a', materials=[], resources=Resources(), outputs=['r.json'],
                         steps=[ec.Step('prep', ['python3', 'prep.py'], 30, env={'X': '1'}),
                                ec.Step('main', ['python3', 'main.py'], 40,
                                        late_files={'/work/late/in.json': late})])
            b = ec.Stage(name='b', argv=['python3', 'judge.py'], materials=[], resources=Resources(),
                         seconds=10, outputs=['s.json'], inputs={'a': '/stage/a'})
            ea, eb = _Env(run=3.0), _Env()
            out, started = _run_chain([a, b], d, [ea, eb], shared=100)
            self.assertTrue(out['ok'], out.get('error'))
            seq = [c[0] if c[0] == 'put' else c[1].split()[0] + ' ' + c[1].split()[-1]
                   for c in ea.calls if not (c[0] == 'exec' and c[1].startswith('mkdir'))]
            self.assertEqual(seq, ['python3 prep.py', 'put', 'python3 main.py'])   # late file just before
            self.assertEqual(ea.files, {'/work/late/in.json': b'{"k": 2}'})
            execs = [c for c in ea.calls if c[0] == 'exec' and 'python3' in c[1]]
            self.assertEqual([c[2] for c in execs], [30, 40])
            self.assertEqual(execs[0][3], {'X': '1'})
            rec = out['stages']['a']
            self.assertEqual([s['name'] for s in rec['steps']], ['prep', 'main'])
            self.assertEqual([s['exit_code'] for s in rec['steps']], [0, 0])
            self.assertEqual(rec['steps'][1]['late_files']['/work/late/in.json']['bytes'], 8)
            self.assertIn('stdout_tail', rec['steps'][0])
            self.assertIn('stderr_tail', rec['steps'][0])
            self.assertEqual(out['seconds_used'], 8.0)      # 3 + 3 (stage a steps) + 2 (stage b)
            # Stage b gets a's outputs and _stage_result.json in one read-only mount.
            m = [m for m in started[1]['mounts'] if m.target == '/stage/a'][0]
            self.assertTrue(m.read_only)
            self.assertEqual(len(m.sources), 2)
            res = json.loads((m.sources[1].path / ec.STAGE_RESULT).read_text())
            self.assertEqual(res, {
                'schema': ec.STAGE_RESULT_SCHEMA, 'stage': 'a', 'ok': True, 'exit_code': 0, 'timed_out': False,
                'reason': None, 'failed_step': None, 'seconds': 6.0,
                'steps': [{'name': 'prep', 'ran': True, 'exit_code': 0, 'timed_out': False, 'seconds': 3.0,
                           'allow_failure': False, 'reason': None},
                          {'name': 'main', 'ran': True, 'exit_code': 0, 'timed_out': False, 'seconds': 3.0,
                           'allow_failure': False, 'reason': None}],
                'outputs': [{'path': 'r.json', 'bytes': 9}]})
            self.assertTrue((m.sources[0].path / 'r.json').is_file())

    def test_failures_and_shared_budget(self):
        with tempfile.TemporaryDirectory() as d:
            st = ec.Stage(name='a', materials=[], resources=Resources(), outputs=['r.json'], allow_failure=True,
                          steps=[ec.Step('soft', ['python3', 'soft.py'], 10, allow_failure=True),
                                 ec.Step('hard', ['python3', 'hard.py'], 10),
                                 ec.Step('never', ['python3', 'never.py'], 10)])
            nxt = ec.Stage(name='b', argv=['true'], resources=Resources(), seconds=5, inputs={'a': '/stage/a'})
            e = _Env(rcs={'soft.py': 3, 'hard.py': 124})
            out, started = _run_chain([st, nxt], d, [e, _Env()])
            rec = out['stages']['a']
            self.assertFalse(rec['ok'])
            self.assertEqual(rec['reason'], 'time_limit')
            self.assertEqual(rec['failed_step'], 'hard')
            self.assertEqual([(s['name'], s['ran'], s['exit_code'], s['reason']) for s in rec['steps']],
                             [('soft', True, 3, 'command_failed'), ('hard', True, 124, 'time_limit'),
                              ('never', False, None, 'skipped')])
            self.assertEqual(rec['steps'][0]['stdout_tail'], 'out soft.py')
            self.assertFalse(any('never.py' in c[1] for c in e.calls if c[0] == 'exec'))
            self.assertTrue(out['stages']['b']['ok'])           # stage allow_failure: chain continues
            m = [m for m in started[1]['mounts'] if m.target == '/stage/a'][0]
            res = json.loads((m.sources[1].path / ec.STAGE_RESULT).read_text())
            self.assertEqual((res['ok'], res['exit_code'], res['timed_out'], res['failed_step']),
                             (False, 124, True, 'hard'))
        with tempfile.TemporaryDirectory() as d:   # shared budget: second step gets the rest, third none
            st = ec.Stage(name='a', materials=[], resources=Resources(), outputs=['r.json'],
                          steps=[ec.Step('one', ['python3', 'one.py'], 10),
                                 ec.Step('two', ['python3', 'two.py'], 10),
                                 ec.Step('three', ['python3', 'three.py'], 10)])
            e = _Env(run=4.0)
            out, _ = _run_chain([st], d, [e], shared=8)
            limits = [c[2] for c in e.calls if c[0] == 'exec' and 'python3' in c[1]]
            self.assertEqual(limits, [8, 4])
            rec = out['stages']['a']
            self.assertEqual(rec['steps'][2]['reason'], 'shared_budget_exhausted')
            self.assertFalse(out['ok'])
            self.assertEqual(rec['reason'], 'time_limit')

    def test_late_file_into_read_only_mount_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            sub = Path(d) / 'sub'
            sub.mkdir()
            (sub / 'a.txt').write_text('a')
            late = Path(d) / 'late'
            late.write_text('x')
            st = ec.Stage(name='a', materials=[Material.dir(sub, '/work/submission')], resources=Resources(),
                          outputs=['r.json'],
                          steps=[ec.Step('one', ['true'], 5, late_files={'/work/submission/x': late})])
            e = _Env()
            out, _ = _run_chain([st], d, [e])
            self.assertFalse(out['ok'])
            self.assertIn('read-only mount', out['error'])
            self.assertEqual(e.files, {})

    def test_stage_without_steps_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            st = ec.Stage(name='a', argv=['python3', 'x.py'], materials=[], resources=Resources(), seconds=7,
                          outputs=['r.json'])
            e = _Env()
            out, _ = _run_chain([st], d, [e], shared=5)
            self.assertTrue(out['ok'])
            self.assertNotIn('steps', out['stages']['a'])
            self.assertEqual([c[2] for c in e.calls if c[0] == 'exec' and 'x.py' in c[1]], [5])
            self.assertEqual(out['stages']['a']['run']['exit_code'], 0)


class _FakeKube:
    def __init__(self, rc=0, stdout=b'', stderr=b''):
        self.out, self.calls = ExecOutput(rc, stdout, stderr), 0

    def run(self, args, stdin=None, timeout=None):
        self.calls += 1
        return self.out


class NodeExclusionTests(unittest.TestCase):
    def setUp(self):
        nodes.clear_cache()
        self.addCleanup(nodes.clear_cache)

    def test_file(self):
        names = nodes.file_nodes()
        # The list grows as nodes are reported; check the format only.
        self.assertTrue(all(n and n == n.strip() and ' ' not in n and '#' not in n for n in names))
        self.assertEqual(len(names), len(set(names)))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'f.txt'
            p.write_text('# c\n a  # why\n\nb\na\n')
            self.assertEqual(nodes.file_nodes(p), ['a', 'b'])
            self.assertEqual(nodes.file_nodes(Path(d) / 'missing'), [])

    def test_cluster_conditions_and_cache(self):
        text = (b'n1 Ready=True,DiskPressure=False,\nn2 Ready=False,DiskPressure=False,\n'
                b'n3 Ready=True,DiskPressure=True,\nn4 Ready=Unknown,\nhost-ae Ready=True,\n')
        k = _FakeKube(stdout=text)
        d = nodes.exclusion_details(k)
        self.assertEqual(d['cluster'], {'n2': ['NotReady'], 'n3': ['DiskPressure'], 'n4': ['NotReady']})
        self.assertEqual(d['cluster_query'], 'ok')
        self.assertEqual(nodes.excluded_nodes(k), sorted(nodes.file_nodes() + ['n2', 'n3', 'n4']))
        self.assertEqual(k.calls, 1)                         # cached
        with mock.patch.object(nodes.time, 'monotonic', return_value=nodes.time.monotonic() + 61):
            nodes.excluded_nodes(k)
        self.assertEqual(k.calls, 2)                         # expired after 60 s

    def test_forbidden_or_error_falls_back_to_file(self):
        d = nodes.exclusion_details(_FakeKube(rc=1, stderr=b'nodes is forbidden: User cannot list'))
        self.assertTrue(d['cluster_query'].startswith('forbidden'))
        self.assertEqual(d['nodes'], sorted(nodes.file_nodes()))
        nodes.clear_cache()
        bad = mock.Mock()
        bad.run.side_effect = OSError('no kubectl')
        self.assertEqual(nodes.excluded_nodes(bad), sorted(nodes.file_nodes()))

    def test_every_builder_applies_it(self):
        shared = ['bad-a', 'bad-b']
        with mock.patch.object(nodes, 'excluded_nodes', return_value=shared):
            agent = podspec.build_agent_pod(name='wb-ap-t-x', order_id='t', node_selector={'k': 'v'},
                                            exclude_nodes=('extra',))
            proxy = proxy_pod.build_proxy_pod('t-1', ['api.anthropic.com'])
            sim = sim_pod.build_sim_pod(name='wb-ap-t-sim', order_id='t', exclude_nodes=('caller-node',))
            offline = ec.offline_firewall(sim, volume=sim_pod.WORK_VOLUME)
        expr = lambda v: {'key': 'kubernetes.io/hostname', 'operator': 'NotIn', 'values': v}  # noqa: E731
        terms = lambda p: p['spec']['affinity']['nodeAffinity'][  # noqa: E731
            'requiredDuringSchedulingIgnoredDuringExecution']['nodeSelectorTerms']
        self.assertIn(expr(['bad-a', 'bad-b', 'extra']), terms(agent)[0]['matchExpressions'])
        self.assertEqual(agent['spec']['nodeSelector'], {'k': 'v'})
        pool_rule = terms(agent)[0]['matchExpressions'][0]          # the site's node-pool rule first
        self.assertEqual((pool_rule['operator'], pool_rule['values']), ('NotIn', ['inference']))
        self.assertEqual(nodes.applied(agent), ['bad-a', 'bad-b', 'extra'])
        self.assertIn(expr(shared), terms(proxy)[0]['matchExpressions'])
        self.assertEqual(nodes.applied(proxy), shared)
        self.assertIn(expr(['caller-node']), terms(sim)[0]['matchExpressions'])   # caller term kept
        self.assertIn(expr(shared), terms(sim)[0]['matchExpressions'])
        self.assertEqual(nodes.applied(sim), ['bad-a', 'bad-b', 'caller-node'])
        self.assertIn(expr(shared), terms(offline)[0]['matchExpressions'])
        self.assertEqual(podspec.check_agent_pod(agent), [])
        self.assertEqual(proxy_pod.check_proxy_pod(proxy), [])

    def test_apply_to_every_term(self):
        pod = {'metadata': {}, 'spec': {'affinity': {'nodeAffinity': {'requiredDuringSchedulingIgnoredDuringExecution': {
            'nodeSelectorTerms': [{'matchExpressions': [{'key': 'a', 'operator': 'In', 'values': ['1']}]},
                                  {'matchFields': []}]}}}}}
        nodes.apply_exclusion(pod, ['z', 'y'])
        for t in pod['spec']['affinity']['nodeAffinity']['requiredDuringSchedulingIgnoredDuringExecution'][
                'nodeSelectorTerms']:
            self.assertIn({'key': nodes.HOSTNAME_KEY, 'operator': 'NotIn', 'values': ['y', 'z']},
                          t['matchExpressions'])
        empty = nodes.apply_exclusion({'metadata': {}, 'spec': {}}, ['n'])
        self.assertEqual(len(empty['spec']['affinity']['nodeAffinity'][
            'requiredDuringSchedulingIgnoredDuringExecution']['nodeSelectorTerms']), 1)


def _tree(root: Path, n_dirs=56):
    """``n_dirs`` directories (nested, some empty) with a few files."""
    made = 0
    for i in range(8):
        for j in range(6):
            (root / f'd{i}' / f'e{j}').mkdir(parents=True)
            made += 1
            if j % 2 == 0:
                (root / f'd{i}' / f'e{j}' / 'f.txt').write_text(f'{i}{j}')
        made += 1
    assert made == n_dirs
    (root / 'top.json').write_text('{}')


class DirectoryCopyTests(unittest.TestCase):
    def test_copy_tree_bounded_with_56_directories(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / 'src'
            _tree(src)
            files = ec.copy_tree_bounded(src, Path(d) / 'dst', 1 << 20, max_entries=56 + 25)
            self.assertEqual(len(files), 25)
            dirs = [p for p in (Path(d) / 'dst').rglob('*') if p.is_dir()]
            self.assertEqual(len(dirs), 56)
            self.assertTrue((Path(d) / 'dst/d7/e5').is_dir())    # empty directory kept
            with self.assertRaises(ValueError):
                ec.copy_tree_bounded(src, Path(d) / 'dst2', 1 << 20, max_entries=56 + 24)
            with self.assertRaises(ValueError):
                ec.copy_tree_bounded(src, Path(d) / 'dst3', 10)
            os.symlink(src / 'd0', src / 'd7' / 'e5' / 'link')
            with self.assertRaises(ValueError):
                ec.copy_tree_bounded(src, Path(d) / 'dst4', 1 << 20)

    def test_tar_dir_keeps_empty_directories(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / 'src'
            _tree(src)
            buf = io.BytesIO()
            mat._tar_dir(src)(buf)
            buf.seek(0)
            out = Path(d) / 'out'
            out.mkdir()
            r = safe_extract(buf, out, max_bytes=1 << 20)
            self.assertEqual(r['files'], 25)
            self.assertEqual(len([p for p in out.rglob('*') if p.is_dir()]), 56)

    def test_copy_out_directory_tree_bounded(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / 'src'
            _tree(src / 'res')
            os.symlink('/etc/passwd', src / 'linked')

            class E:
                max_transfer_members = 100000

                async def download_dir(self, s, t):
                    buf = io.BytesIO()
                    with tarfile.open(fileobj=buf, mode='w') as tf:
                        tf.add(str(src / s.split('/')[-1]), arcname='.')
                    buf.seek(0)
                    Path(t).mkdir(parents=True, exist_ok=True)
                    return safe_extract(buf, Path(t), max_bytes=self.max_transfer_bytes,
                                        max_members=self.max_transfer_members)

                async def download_file(self, s, t):
                    raise AssertionError

            got = asyncio.run(ec.copy_out(E(), '/work/output', ['res/'], Path(d) / 'o', max_bytes=1 << 20,
                                          max_entries=56 + 25))
            self.assertEqual(got['res/']['files'], 25)
            self.assertEqual(len([p for p in (Path(d) / 'o/res').rglob('*') if p.is_dir()]), 56)
            with self.assertRaises(Exception):
                asyncio.run(ec.copy_out(E(), '/work/output', ['res/'], Path(d) / 'o2', max_bytes=1 << 20,
                                        max_entries=56 + 24))
            (src / 'res' / 'd0' / 'ln').symlink_to('/etc/passwd')
            with self.assertRaises(ValueError):          # links are not followed: error
                asyncio.run(ec.copy_out(E(), '/work/output', ['res/'], Path(d) / 'o3', max_bytes=1 << 20))


class ArbitraryPathTests(unittest.TestCase):
    def test_materials_at_any_path_and_submission_under_work(self):
        with tempfile.TemporaryDirectory() as d:
            models, sub, one = Path(d) / 'models', Path(d) / 'sub', Path(d) / 'cfg.json'
            (models / 'm').mkdir(parents=True)
            (models / 'm' / 'w.bin').write_bytes(b'w')
            sub.mkdir()
            (sub / 'a.py').write_text('')
            one.write_text('{}')
            mats = [Material.dir(models, '/stage/models'),
                    Material('/stage/config', (), overrides={'cfg.json': one}),     # single-file material
                    Material.dir(sub, '/work/submission')]
            mounts = ec._mounts_for(mats, Path(d) / 'host')
            self.assertEqual([m.target for m in mounts], ['/stage/models', '/stage/config', '/work/submission'])
            self.assertEqual(sorted(p.name for p in mounts[1].sources[0].path.iterdir()), ['cfg.json'])
            with mock.patch.object(nodes, 'excluded_nodes', return_value=['n']):
                spec = podspec.build_agent_pod(name='wb-ap-t-y', order_id='t', egress=[],
                                               materials=mat.pod_materials(mounts, ec.materials_size_for(mounts)))
            self.assertEqual(podspec.check_agent_pod(spec), [])
            vm = {m['mountPath']: m for m in spec['spec']['containers'][0]['volumeMounts']}
            for t in ('/stage/models', '/stage/config', '/work/submission'):
                self.assertTrue(vm[t]['readOnly'])
            st = ec.Stage(name='a', argv=['ls', '/work/submission'], materials=mats, resources=Resources(),
                          seconds=5, outputs=['r.json'])
            out, started = _run_chain([st], d, [_Env()])
            self.assertTrue(out['ok'], out.get('error'))
            self.assertEqual([m.target for m in started[0]['mounts']],
                             ['/stage/models', '/stage/config', '/work/submission'])


class LinkedPodTests(unittest.TestCase):
    """explicit egress for ``start_offline_pod``, ``pod_ip``, firewall evidence."""

    class _Env:
        made = []

        def __init__(self, *, order_id, pod_spec, kube, **kw):
            self.pod_spec, self.pod_name = pod_spec, pod_spec['metadata']['name']
            self.pod_uid, self.pvc_uids, self.events = None, {}, []
            LinkedPodTests._Env.made.append(self)

        async def start(self):
            self.pod_uid = 'uid-' + self.pod_name[-1]

    def start(self, d, name, egress=None):
        kube = mock.Mock()
        kube.get_pod.return_value = {'status': {'podIP': '192.0.2.56'}, 'spec': {'nodeName': 'n7'}}
        kw = {} if egress is None else {'egress': egress}
        with mock.patch.object(ec, 'AgentPodEnvironment', self._Env):
            env = asyncio.run(ec.start_offline_pod(name=name, order_id='t', run_id='r', mounts=[],
                                                   materials_size='1Gi', kube=kube, ph=ec.Phases(Path(d)),
                                                   uids={}, **kw))
        return env, kube

    @staticmethod
    def wb_egress(spec):
        fw = [c for c in spec['spec']['initContainers'] if c['name'] == podspec.FIREWALL_CONTAINER][0]
        return fw['env'][0]

    def test_listening_then_connecting_pod(self):
        with tempfile.TemporaryDirectory() as d:
            server, kube = self.start(d, 'wb-ap-t-server')
            self.assertEqual(self.wb_egress(server.pod_spec), {'name': 'WB_EGRESS', 'value': ''})
            ip, node = asyncio.run(ec.pod_ip(kube, server))
            self.assertEqual((ip, node), ('192.0.2.56', 'n7'))
            client, _ = self.start(d, 'wb-ap-t-client', egress=[(ip, 7000)])
            self.assertEqual(self.wb_egress(client.pod_spec), {'name': 'WB_EGRESS', 'value': '192.0.2.56,7000'})
            saved = json.loads((Path(d) / 'wb-ap-t-client.spec.json').read_text())
            self.assertEqual(self.wb_egress(saved)['value'], '192.0.2.56,7000')
            self.assertEqual(podspec.check_agent_pod(saved), [])
            kube.get_pod.return_value = {'status': {}, 'spec': {}}
            with self.assertRaises(RuntimeError):
                asyncio.run(ec.pod_ip(kube, server))

    def test_egress_mismatch_refused_before_create(self):
        real = podspec.build_agent_pod

        def tampered(**kw):
            spec = real(**kw)
            self.wb_egress(spec)['value'] = '192.0.2.99,1'
            return spec
        self._Env.made = []
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ec.podspec, 'build_agent_pod', tampered):
            for egress, needle in (([], 'empty egress'), ([('192.0.2.56', 7000)], 'differs')):
                with self.assertRaisesRegex(RuntimeError, needle):
                    self.start(d, 'wb-ap-t-x', egress=egress)
        self.assertEqual(self._Env.made, [])
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
            self.start(d, 'wb-ap-t-y', egress=[('example.com', 80)])

    def test_firewall_evidence(self):
        for mode in podspec.FW_MODES:
            spec = podspec.build_agent_pod(name='wb-ap-t-x', order_id='t', fw_mode=mode)
            ev = ec.firewall_evidence(spec)
            self.assertEqual(ev['mode'], mode)
            if mode == podspec.FW_MODE_PRELOADED:
                self.assertEqual(ev['image'], podspec.FW_IMAGE)
                self.assertIn('@sha256:', ev['image'])
        self.assertIsNone(ec.firewall_evidence({'spec': {'initContainers': []}}))

    def test_stage_record_has_firewall(self):
        with tempfile.TemporaryDirectory() as d:
            st = ec.Stage(name='a', argv=['python3', 'x.py'], materials=[], resources=Resources(), seconds=7,
                          outputs=['r.json'])
            e = _Env()
            e.pod_spec = podspec.build_agent_pod(name='wb-ap-t-x', order_id='t')
            out, started = _run_chain([st], d, [e])
            self.assertEqual(out['stages']['a']['firewall'], ec.firewall_evidence(e.pod_spec))
            self.assertNotIn('egress', started[0])          # run_stages keeps the empty default
            out, _ = _run_chain([st], d + '/2', [_Env()])
            self.assertIsNone(out['stages']['a']['firewall'])


if __name__ == '__main__':
    unittest.main()
