"""Model-free tests for the runner pieces: materials volume, loader rules, D2.3 wiring, runner teardown."""
import asyncio
import copy
import io
import json
import os
import stat
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from caesrbench.agentpod import materials as mat
from caesrbench.agentpod import podspec, runner
from caesrbench.agentpod.backend_common import ExecOutput
from caesrbench.agentpod.runtime_layout import Mount, Source
from caesrbench.agentpod.tasks_d23 import D23Task

TMP = os.environ.get('WB_TEST_TMP')


def build(**kw):
    mounts = [Mount('public', '/public', True, ()), mat.tools_mount(),
              Mount('vendor', '/opt/vendor', True, (), aliases=('/usr/local/lib/python3.10/dist-packages',))]
    args = dict(name='wb-ap-test-x', order_id='test', materials=mat.pod_materials(mounts, '2Gi'),
                memory_mounts={'/dev/shm': 64}, gpu_count=1, node_selector={'gpu': 'h100'})
    args.update(kw)
    return podspec.build_agent_pod(**args)


class MaterialsPodTests(unittest.TestCase):
    def test_materials_pod_is_clean(self):
        pod = build()
        self.assertEqual(podspec.check_agent_pod(pod), [])
        s = pod['spec']
        self.assertEqual([c['name'] for c in s['initContainers']], ['egress-fw', 'prep', 'loader'])
        fw, prep, loader = s['initContainers']
        self.assertIn({'name': 'WB_MATERIAL_DIRS', 'value': 'public wb-bin vendor'}, prep['env'])
        self.assertEqual([(m['name'], m['mountPath']) for m in prep['volumeMounts']],
                         [('work', '/work'), ('work', '/logs'), ('materials', '/m')])
        self.assertNotIn('volumeMounts', fw)
        self.assertEqual(loader['securityContext']['runAsUser'], 1000)
        self.assertEqual(loader['securityContext']['capabilities'], {'drop': ['ALL']})
        self.assertEqual([m['name'] for m in loader['volumeMounts']], ['materials'])
        main = s['containers'][0]
        mounts = {m['mountPath']: m for m in main['volumeMounts']}
        for path in ('/public', '/opt/caesrbench/bin', '/opt/vendor', '/usr/local/lib/python3.10/dist-packages'):
            self.assertTrue(mounts[path]['readOnly'])
            self.assertEqual(mounts[path]['name'], 'materials')
        self.assertEqual(mounts['/usr/local/lib/python3.10/dist-packages']['subPath'], 'vendor')
        self.assertNotIn('readOnly', mounts['/dev/shm'])
        self.assertEqual(main['resources']['limits']['nvidia.com/gpu'], '1')
        self.assertEqual(s['nodeSelector'], {'gpu': 'h100'})
        vols = {v['name']: v for v in s['volumes']}
        self.assertEqual(vols['materials']['ephemeral']['volumeClaimTemplate']['spec']['resources'],
                         {'requests': {'storage': '2Gi'}})
        self.assertEqual(vols['mem0']['emptyDir'], {'medium': 'Memory', 'sizeLimit': '64Mi'})

    def test_bad_subdir_or_path(self):
        with self.assertRaises(ValueError):
            build(materials={'size': '1Gi', 'mounts': [('../x', '/public')]})
        with self.assertRaises(ValueError):
            build(materials={'size': '1Gi', 'mounts': [('x', 'public')]})

    def test_loader_violations(self):
        loader = lambda p: p['spec']['initContainers'][-1]
        main = lambda p: p['spec']['containers'][0]
        cases = [
            (lambda p: loader(p)['securityContext'].__setitem__('runAsUser', 0), 'uid 1000'),
            (lambda p: loader(p)['securityContext']['capabilities'].__setitem__('add', ['CHOWN']), 'loader'),
            (lambda p: loader(p)['volumeMounts'].append({'name': 'work', 'mountPath': '/work'}),
             'may mount only'),
            (lambda p: p['spec']['initContainers'].append(copy.deepcopy(loader(p)) | {'name': 'extra'}),
             'init containers must be'),
            (lambda p: p['spec']['initContainers'].reverse(), 'init containers must be'),
            (lambda p: p['spec']['initContainers'].pop(), 'go together'),
            (lambda p: [m.pop('readOnly') for m in main(p)['volumeMounts'] if m['mountPath'] == '/public'],
             'read-only'),
            (lambda p: p['spec']['volumes'].__setitem__(-1, {'name': 'mem0', 'emptyDir': {}}), 'read-only'),
        ]
        for mutate, needle in cases:
            with self.subTest(needle=needle):
                pod = build()
                mutate(pod)
                errs = podspec.check_agent_pod(pod)
                self.assertTrue(any(needle in e for e in errs), (needle, errs))

    def test_firewall_prepares_material_dirs(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            d = Path(d)
            (d / 'bin').mkdir()
            for tool in ('iptables', 'ip6tables', 'chown'):
                p = d / 'bin' / tool
                p.write_text(f'#!/bin/sh\necho "{tool} $*" >> "{d}/log"\n')
                p.chmod(0o755)
            (d / 'work').mkdir()
            (d / 'm').mkdir()
            (d / 'logs').mkdir()
            # Placeholders first: the temp path itself may contain '/m' (e.g. /mnt/...).
            script = (podspec.FIREWALL_SCRIPT.replace('/work', '@W@').replace('/logs', '@L@')
                      .replace('/m', '@M@').replace('@W@', str(d / 'work'))
                      .replace('@L@', str(d / 'logs')).replace('@M@', str(d / 'm')))
            env = {'PATH': f'{d}/bin:/usr/bin:/bin', 'WB_EGRESS': '',
                   'WB_MATERIAL_DIRS': 'public wb-bin'}
            r = subprocess.run(['sh', '-c', script], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((d / 'm' / 'public').is_dir() and (d / 'm' / 'wb-bin').is_dir())
            self.assertIn(f'chown 1000:1000 {d}/m/wb-bin', (d / 'log').read_text())


class MaterialsTransferTests(unittest.TestCase):
    def test_tar_dir_modes_and_no_links(self):
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            d = Path(d)
            (d / 'src' / 'sub').mkdir(parents=True)
            (d / 'src' / 'tool').write_text('#!/bin/sh\n')
            (d / 'src' / 'tool').chmod(0o700)
            (d / 'src' / 'sub' / 'a.txt').write_text('a')
            (d / 'src' / 'sub' / 'a.txt').chmod(0o600)
            os.symlink('/etc/passwd', d / 'src' / 'link')
            buf = io.BytesIO()
            mat._tar_dir(d / 'src')(buf)
            buf.seek(0)
            with tarfile.open(fileobj=buf) as tf:
                members = {m.name: m for m in tf.getmembers()}
            self.assertEqual(set(members), {'tool', 'sub/a.txt'})
            self.assertEqual(members['tool'].mode, 0o755)
            self.assertEqual(members['sub/a.txt'].mode, 0o644)
            self.assertEqual(members['tool'].uid, 0)

    def test_tools_and_cli_mounts(self):
        tools = mat.tools_mount()
        self.assertEqual(tools.target, '/opt/caesrbench/bin')
        names = {p.name for p in tools.sources[0].path.iterdir()}
        self.assertTrue({'caesrbench-submit', 'caesrbench-time', 'reminder.sh'} <= names)
        cli = mat.cli_mount('fake', '/x')
        self.assertEqual((cli.name, cli.target), ('cli-fake', '/opt/caesrbench/cli/fake'))

    def test_load_streams_then_marks(self):
        calls = []

        class K:
            def exec_stream_in(self, pod, argv, writer, *, timeout, container):
                buf = io.BytesIO()
                writer(buf)
                calls.append((container, argv, len(buf.getvalue())))
                return ExecOutput(0, b'', b'')

            def exec(self, pod, argv, *, container, timeout):
                calls.append((container, argv, 0))
                if '/m/.loading' in argv[-1]:       # loading starts once the slot is held
                    return ExecOutput(0, b'LOADING\n', b'')
                return ExecOutput(0, b'1\twb-bin\nMARKED\n', b'')
        steps = mat.load(K(), 'pod', [mat.tools_mount()])
        self.assertEqual(calls[0][0], 'loader')
        self.assertIn('/m/.loading', calls[0][1][2])
        self.assertEqual(calls[1][0], 'loader')
        self.assertIn('/m/wb-bin', calls[1][1][2])
        self.assertGreater(calls[1][2], 0)
        self.assertIn('/m/.loaded', calls[-1][1][2])
        self.assertEqual(steps[-1]['kind'], 'marker')


PUBLISHED = D23Task().published


@unittest.skipUnless(PUBLISHED.is_dir(), 'kept D2.3 package not present')
class D23Tests(unittest.TestCase):
    def test_validate_reject_and_accept(self):
        from caesrbench.runtime.d2_reconstruction_submission import seal_package
        task = D23Task()
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            d = Path(d)
            ok, reason = task.validate(d)
            self.assertFalse(ok)
            self.assertIn('reconstruction.json and summary.md are required', reason)
            (d / 'reconstruction.json').write_text('{}')
            (d / 'summary.md').write_text('x')
            ok, _ = task.validate(d)
            self.assertFalse(ok)  # no manifest yet
            seal_package(d, 'D2.3')
            ok, reason = task.validate(d)
            self.assertTrue(ok, reason)
            (d / 'extra.txt').write_text('late writer')
            self.assertFalse(task.validate(d)[0])

    def test_instruction_and_resources(self):
        task = D23Task()
        text = task.instruction(3600, 600)
        self.assertIn('caesrbench-time', text)
        self.assertIn('caesrbench-submit', text)
        self.assertIn('/work/submission', text)
        self.assertIn('stop every background process', text)
        self.assertTrue(text.rstrip().endswith((task.public_dir / 'TASK.md').read_text().rstrip()))
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            mounts = task.prepare(Path(d))
            kw = task.pod_kwargs()
            self.assertEqual((kw['cpu'], kw['memory'], kw['gpu_count']), ('8', '64Gi', 1))
            self.assertEqual(kw['memory_mounts'], {'/dev/shm': 1024})
            self.assertIn('LD_LIBRARY_PATH', task.container_env())
            pod = podspec.build_agent_pod(
                name='wb-ap-t-agent', order_id='t', egress=[('192.0.2.1', 3128)],
                env=task.container_env(),
                materials=mat.pod_materials([*mounts, mat.tools_mount()], task.materials_size()), **kw)
            self.assertEqual(podspec.check_agent_pod(pod), [])


class _FakeEnv:
    instances = []

    def __init__(self, *, order_id, pod_spec, kube, **kw):
        self.pod_spec, self.kube = pod_spec, kube
        self.pod_name = pod_spec['metadata']['name']
        self.pod_uid = None
        self.pvc_uids = {}
        self.events = []
        self.before_ready = None
        self.stopped = 0
        _FakeEnv.instances.append(self)

    async def start(self):
        self.pod_uid = 'agent-uid'
        self.pvc_uids = {self.pod_name + '-work': 'pvc-1'}
        await self.before_ready(self)

    def record_pvcs(self):
        return self.pvc_uids

    async def stop(self, delete=True):
        self.stopped += 1
        self.events.append({'event': 'deleted', 'uid': self.pod_uid, 'confirmed': True})


class _FakeKube:
    def __init__(self):
        self.gone = []

    def confirm_gone(self, name, uid, kind='pod', timeout=0):
        self.gone.append((kind, name, uid))
        return True

    def run(self, args, **kw):
        return ExecOutput(0, b'', b'')

    def get_pod(self, name):
        return {'metadata': {}, 'spec': {}}


class _FailingTask:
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

    async def warmup(self, env, run_dir):
        raise RuntimeError('warmup exploded')

    def validate(self, path):
        return False, 'no'


class RunnerTeardownTests(unittest.TestCase):
    def test_failure_still_tears_down_everything(self):
        _FakeEnv.instances.clear()
        kube = _FakeKube()
        deleted = []
        with tempfile.TemporaryDirectory(dir=TMP) as d, \
                mock.patch.object(runner, 'AgentPodEnvironment', _FakeEnv), \
                mock.patch.object(runner.pp, 'create_proxy_pod', lambda spec, k: 'proxy-uid'), \
                mock.patch.object(runner.pp, 'wait_running', lambda *a: '192.0.2.123'), \
                mock.patch.object(runner.pp, 'start_proxy', lambda *a: 'digest'), \
                mock.patch.object(runner.pp, 'fetch_log', lambda *a: []), \
                mock.patch.object(runner.pp, 'delete_proxy_pod',
                                  lambda name, uid, k: deleted.append((name, uid)) or True), \
                mock.patch.object(runner.mat, 'wait_loader_running', lambda *a: {}), \
                mock.patch.object(runner.mat, 'load', lambda *a, **k: [{'kind': 'marker'}]):
            agent = runner.AgentSpec(name='fake', argv=['true'])
            out = asyncio.run(runner.run_development(_FailingTask(), agent, seconds=60,
                                                     run_dir=Path(d) / 'run', kube=kube))
            run_dir = Path(d) / 'run'
            self.assertFalse(out['ok'])
            self.assertIn('warmup exploded', out['error'])
            self.assertTrue(out['cleanup_all_gone'])
            env = _FakeEnv.instances[0]
            self.assertEqual(env.stopped, 1)
            self.assertEqual(len(deleted), 1)
            self.assertIn(('pvc', env.pod_name + '-work', 'pvc-1'), kube.gone)
            cleanup = json.loads((run_dir / 'cleanup.json').read_text())
            self.assertTrue(cleanup['all_gone'])
            uids = json.loads((run_dir / 'uids.json').read_text())
            self.assertEqual(uids['proxy_pod'], 'proxy-uid')
            self.assertEqual(uids['agent_pod'], 'agent-uid')
            spec = json.loads((run_dir / 'agent_pod.json').read_text())
            self.assertEqual(spec['spec']['initContainers'][0]['env'][0]['value'], '192.0.2.123,3128')
            self.assertEqual(podspec.check_agent_pod(spec), [])
            proxy = json.loads((run_dir / 'proxy_pod.json').read_text())
            self.assertEqual(proxy['metadata']['labels'][podspec.LABEL_KEY], 's1d')
            phases = [json.loads(l) for l in (run_dir / 'phases.jsonl').read_text().splitlines()]
            self.assertTrue(any(p['event'] == 'phase_end' and p['phase'] == 'warmup' and not p['ok']
                                for p in phases))
            with self.assertRaises(FileExistsError):
                asyncio.run(runner.run_development(_FailingTask(), agent, seconds=60, run_dir=run_dir,
                                                   kube=kube))


class _Companion:
    name = 'sim'

    def __init__(self, fail_start=False, gone=True, secret='ctl-' + 'Q9' * 16):
        self.calls, self.fail_start, self.gone, self.secret = [], fail_start, gone, secret
        self.mounts = [Mount('c3sim', '/opt/caesrbench/sim', True, ())]

    async def start(self, run):
        self.calls.append(('start', run.run_id, run.label_key))
        run.uids['sim_pod'] = 'sim-uid'
        (run.run_dir / 'leak.txt').write_text('token ' + self.secret)
        if self.fail_start:
            raise RuntimeError('sim never scheduled')
        return [('192.0.2.99', 7443)]

    async def agent_created(self, name, uid, workspace):
        self.calls.append(('agent_created', uid, workspace))

    async def on_clock_start(self, epoch):
        self.calls.append(('clock', epoch))

    async def stop(self):
        self.calls.append(('stop',))
        return {'all_gone': self.gone}

    def evidence(self):
        return {'calls': len(self.calls)}

    def secret_values(self):
        return [self.secret]


class RunnerCompanionTests(unittest.TestCase):
    def run_with(self, companion):
        _FakeEnv.instances.clear()
        d = tempfile.mkdtemp(dir=TMP)
        self.addCleanup(lambda: __import__('shutil').rmtree(d, ignore_errors=True))
        with mock.patch.object(runner, 'AgentPodEnvironment', _FakeEnv), \
                mock.patch.object(runner.pp, 'create_proxy_pod', lambda spec, k: 'proxy-uid'), \
                mock.patch.object(runner.pp, 'wait_running', lambda *a: '192.0.2.123'), \
                mock.patch.object(runner.pp, 'start_proxy', lambda *a: 'digest'), \
                mock.patch.object(runner.pp, 'fetch_log', lambda *a: []), \
                mock.patch.object(runner.pp, 'delete_proxy_pod', lambda *a: True), \
                mock.patch.object(runner.mat, 'wait_loader_running', lambda *a: {}), \
                mock.patch.object(runner.mat, 'load', lambda *a, **k: [{'kind': 'marker'}]):
            agent = runner.AgentSpec(name='fake', argv=['true'])
            out = asyncio.run(runner.run_development(_FailingTask(), agent, seconds=60, run_dir=Path(d) / 'run',
                                                     kube=_FakeKube(), companions=[companion]))
        return out, Path(d) / 'run'

    def test_companion_addresses_mounts_and_stop(self):
        comp = _Companion()
        out, run_dir = self.run_with(comp)
        self.assertIn('warmup exploded', out['error'])
        self.assertEqual([c[0] for c in comp.calls], ['start', 'agent_created', 'stop'])
        self.assertEqual(comp.calls[1], ('agent_created', 'agent-uid', _FakeEnv.instances[0].pod_name + '-work'))
        spec = json.loads((run_dir / 'agent_pod.json').read_text())
        self.assertEqual(spec['spec']['initContainers'][0]['env'][0]['value'], '192.0.2.123,3128 192.0.2.99,7443')
        env = {e['name']: e['value'] for e in spec['spec']['containers'][0]['env']}
        self.assertEqual(env['NO_PROXY'], 'localhost,127.0.0.1,192.0.2.99')
        mounts = {m['mountPath'] for m in spec['spec']['containers'][0]['volumeMounts']}
        self.assertIn('/opt/caesrbench/sim', mounts)
        self.assertTrue(out['cleanup_all_gone'])
        self.assertEqual(out['companions'], {'sim': {'calls': 3}})
        cleanup = json.loads((run_dir / 'cleanup.json').read_text())
        self.assertEqual(cleanup['companions'], {'sim': {'all_gone': True}})
        self.assertEqual(json.loads((run_dir / 'uids.json').read_text())['sim_pod'], 'sim-uid')
        # the companion's secret is scanned for and redacted like the agent key
        self.assertEqual(out['key_scan_run_dir']['files'], {'leak.txt': 1})
        self.assertNotIn(comp.secret, (run_dir / 'leak.txt').read_text())

    def test_companion_failures_reach_cleanup(self):
        comp = _Companion(fail_start=True)
        out, run_dir = self.run_with(comp)
        self.assertIn('sim never scheduled', out['error'])
        self.assertEqual([c[0] for c in comp.calls], ['start', 'stop'])
        self.assertEqual(_FakeEnv.instances, [])              # no agent Pod without its egress
        out, _ = self.run_with(_Companion(gone=False))
        self.assertFalse(out['cleanup_all_gone'])


class _LeakyTask(_FailingTask):
    """prepare() leaves the secret in a host file; warmup still fails."""
    secret = ''

    def prepare(self, host_dir):
        Path(host_dir).mkdir(parents=True, exist_ok=True)
        (Path(host_dir) / 'leak.txt').write_text('x ' + self.secret + ' y')
        return []


class RunnerKeyScanTests(unittest.TestCase):
    def test_run_dir_scanned_at_end(self):
        secret = 'sk-test-' + 'Zq7' * 8
        task = _LeakyTask()
        task.secret = secret
        with tempfile.TemporaryDirectory(dir=TMP) as d, \
                mock.patch.object(runner, 'AgentPodEnvironment', _FakeEnv), \
                mock.patch.object(runner.pp, 'create_proxy_pod', lambda spec, k: 'proxy-uid'), \
                mock.patch.object(runner.pp, 'wait_running', lambda *a: '192.0.2.123'), \
                mock.patch.object(runner.pp, 'start_proxy', lambda *a: 'digest'), \
                mock.patch.object(runner.pp, 'fetch_log', lambda *a: []), \
                mock.patch.object(runner.pp, 'delete_proxy_pod', lambda *a: True), \
                mock.patch.object(runner.mat, 'wait_loader_running', lambda *a: {}), \
                mock.patch.object(runner.mat, 'load', lambda *a, **k: [{'kind': 'marker'}]):
            seen = []

            def configure(spec, proxy_url, cenv):
                seen.append(proxy_url)
                spec.env = {'KEY': secret, 'HOME': '/work/home'}
                spec.secret_env = ('KEY',)
            agent = runner.AgentSpec(name='x', argv=['true'], configure=configure, info={'model': 'm'})
            out = asyncio.run(runner.run_development(task, agent, seconds=60, run_dir=Path(d) / 'run',
                                                     kube=_FakeKube()))
            run_dir = Path(d) / 'run'
            self.assertEqual(seen, ['http://192.0.2.123:3128'])
            self.assertFalse(out['ok'])
            self.assertEqual(out['failure'], 'secret_in_evidence')
            self.assertEqual(out['key_scan_run_dir']['files'], {'host/leak.txt': 1})
            self.assertEqual(out['agent_info']['secret_env_names'], ['KEY'])
            for p in run_dir.rglob('*'):
                if p.is_file():
                    self.assertNotIn(secret.encode(), p.read_bytes(), str(p))
            self.assertEqual(json.loads((run_dir / 'run.json').read_text())['failure'], 'secret_in_evidence')
            self.assertNotIn(secret, repr(agent))


# ----------------------------------------------------------------
class _OkTask(_FailingTask):
    has_submission = False

    async def warmup(self, env, run_dir):
        return {'skipped': True}


class _Env6g(_FakeEnv):
    log: list = []

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        from types import SimpleNamespace
        return SimpleNamespace(return_code=0, stdout='{}', stderr='')

    async def put_file_bytes(self, path, data):
        pass

    async def kill_all(self):
        _Env6g.log.append(('kill_all',))
        return 0


class _Kube6g(_FakeKube):
    def exec(self, pod, argv, *, container=None, timeout=None):
        return ExecOutput(0, b'END\n', b'')


class _Comp6g:
    def __init__(self, name, *, end=None, legacy=False):
        self.name, self.end, self.legacy = name, end, legacy
        self.stop_args = None

    async def start(self, run):
        return []

    async def on_clock_start(self, epoch):
        pass

    def end_requested(self):
        if isinstance(self.end, Exception):
            raise self.end
        return self.end

    def evidence(self):
        return {}


class _StopWithEndedBy(_Comp6g):
    async def stop(self, ended_by=None):
        _Env6g.log.append(('stop', self.name))
        self.stop_args = {'ended_by': ended_by}
        return {'all_gone': True}


class _LegacyStop(_Comp6g):
    async def stop(self):
        _Env6g.log.append(('stop', self.name))
        self.stop_args = {}
        return {'all_gone': True}


class RunnerS6gTests(unittest.TestCase):
    def run_with(self, companions, session, task=None):
        _FakeEnv.instances.clear()
        _Env6g.log = []
        d = tempfile.mkdtemp(dir=TMP)
        self.addCleanup(lambda: __import__('shutil').rmtree(d, ignore_errors=True))
        self.session_kwargs = {}

        async def fake_session(env, argv, agent_env, seconds, validate, run_dir, resume, **kw):
            self.session_kwargs = kw
            return await session(kw)
        with mock.patch.object(runner, 'AgentPodEnvironment', _Env6g), \
                mock.patch.object(runner, 'run_session', fake_session), \
                mock.patch.object(runner.pp, 'create_proxy_pod', lambda spec, k: 'proxy-uid'), \
                mock.patch.object(runner.pp, 'wait_running', lambda *a: '192.0.2.123'), \
                mock.patch.object(runner.pp, 'start_proxy', lambda *a: 'digest'), \
                mock.patch.object(runner.pp, 'fetch_log', lambda *a: []), \
                mock.patch.object(runner.pp, 'delete_proxy_pod', lambda *a: True), \
                mock.patch.object(runner.mat, 'wait_loader_running', lambda *a: {}), \
                mock.patch.object(runner.mat, 'load', lambda *a, **k: [{'kind': 'marker'}]):
            agent = runner.AgentSpec(name='fake', argv=['true'])
            out = asyncio.run(runner.run_development(task or _OkTask(), agent, seconds=60,
                                                     run_dir=Path(d) / 'run', kube=_Kube6g(),
                                                     companions=companions))
        return out, Path(d) / 'run'

    def test_companion_end_hook_stop_ended_by_and_kill_first(self):
        a = _StopWithEndedBy('sim', end=RuntimeError('watch failed'))
        b = _LegacyStop('watch', end='world_ended')
        seen = []

        async def session(kw):
            fn = kw['end_requested']
            seen.extend([fn(), fn()])
            return {'exit_reason': 'companion', 'ended_by': 'companion', 'error': None, 'failure': None,
                    'has_submission': False, 'final': None, 'submissions': [],
                    'companion_end': {'companion': seen[0][0], 'reason': seen[0][1]}}
        out, run_dir = self.run_with([a, b], session)
        self.assertEqual(seen, [('watch', 'world_ended')] * 2)
        self.assertIs(self.session_kwargs['has_submission'], False)
        self.assertIs(out['has_submission'], False)
        self.assertIs(json.loads((run_dir / 'run.json').read_text())['has_submission'], False)
        self.assertTrue(out['ok'], out.get('error'))
        self.assertEqual(out['session']['ended_by'], 'companion')
        self.assertEqual(out['session']['companion_end'], {'companion': 'watch', 'reason': 'world_ended'})
        # the failing hook is recorded once and counts as None
        self.assertEqual(list(out['companion_end_errors']), ['sim'])
        phases = [json.loads(l) for l in (run_dir / 'phases.jsonl').read_text().splitlines()]
        self.assertEqual(sum(p['event'] == 'companion_end_requested_error' for p in phases), 1)
        self.assertEqual(a.stop_args, {'ended_by': 'companion'})
        self.assertEqual(b.stop_args, {})
        self.assertEqual(_Env6g.log[0], ('kill_all',))
        self.assertEqual(sorted(_Env6g.log[1:]), [('stop', 'sim'), ('stop', 'watch')])
        self.assertEqual(out['agent_processes_before_companion_stop']['confirmed'], True)
        self.assertEqual(out['firewall']['mode'], podspec.resolve_fw_mode())
        spec = json.loads((run_dir / 'agent_pod.json').read_text())
        fw = [c for c in spec['spec']['initContainers'] if c['name'] == podspec.FIREWALL_CONTAINER][0]
        self.assertEqual(out['firewall']['image'], fw['image'])

    def test_ended_by_passed_for_each_path(self):
        for ended_by, exit_reason, want in (('finish', 'finish', 'finish'), ('cli_exit', 'agent_exit', 'cli_exit'),
                                            ('deadline', 'deadline', 'deadline'), (None, 'error', None),
                                            ('finish', 'error', None)):
            with self.subTest(ended_by=ended_by, exit_reason=exit_reason):
                c = _StopWithEndedBy('sim')

                async def session(kw, ended_by=ended_by, exit_reason=exit_reason):
                    self.assertIsNone(kw['end_requested']())    # no hook returns a string here
                    return {'exit_reason': exit_reason, 'ended_by': ended_by, 'error': None}
                out, _ = self.run_with([c], session)
                self.assertEqual(c.stop_args, {'ended_by': want})
                self.assertEqual(_Env6g.log, [('kill_all',), ('stop', 'sim')])

    def test_session_crash_and_warmup_failure_still_kill_first(self):
        c = _StopWithEndedBy('sim')

        async def session(kw):
            raise asyncio.CancelledError()
        out, _ = self.run_with([c], session)
        self.assertTrue(out.get('interrupted'))
        self.assertEqual(c.stop_args, {'ended_by': None})
        self.assertEqual(_Env6g.log, [('kill_all',), ('stop', 'sim')])
        c = _StopWithEndedBy('sim')
        out, _ = self.run_with([c], session, task=_FailingTask())
        self.assertIn('warmup exploded', out['error'])
        self.assertIs(out['has_submission'], True)
        self.assertEqual(_Env6g.log, [('kill_all',), ('stop', 'sim')])
        self.assertEqual(c.stop_args, {'ended_by': None})

    def test_no_kill_when_agent_pod_never_started(self):
        c = _StopWithEndedBy('sim')
        with mock.patch.object(_Env6g, 'start', side_effect=RuntimeError('no node')):
            out, _ = self.run_with([c], None)
        self.assertEqual(_Env6g.log, [('stop', 'sim')])
        self.assertEqual(out['agent_processes_before_companion_stop']['skipped'], 'agent Pod not ready')


class RealAgentSpecTests(unittest.TestCase):
    def test_credentials_from_yaml_only(self):
        from caesrbench.agentpod import run_d23
        secret = 'sk-ant-test-' + 'Wm4' * 8
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            y = Path(d) / 'api_key.yaml'
            y.write_text(f'ANTHROPIC_API_KEY: {secret}\nOTHER: x\n')
            with mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-env-' + 'a' * 20}):
                with self.assertRaises(run_d23.CredentialError) as cm:
                    run_d23.real_agent_spec('codex', credential_file=y)
            self.assertNotIn(secret, str(cm.exception))
            rc = run_d23.main(['--agent', 'codex', '--credential-file', str(y), '--run-dir', str(Path(d) / 'r')])
            self.assertEqual(rc, 2)
            self.assertFalse((Path(d) / 'r').exists())
            spec = run_d23.real_agent_spec('claude', credential_file=y)
            self.assertEqual(spec.allowed_hosts, ['api.anthropic.com'])
            self.assertEqual(spec.info['model'], 'claude-opus-5-5')
            self.assertEqual(spec.version_argv, ['/opt/caesrbench/cli/claude/bin/claude', '--version'])
            self.assertEqual(spec.secret_values(), [secret])
            spec.configure(spec, 'http://192.0.2.9:3128', {'PATH': '/work/venv/bin:/usr/bin'})
            self.assertEqual(spec.secret_env, ('ANTHROPIC_API_KEY',))
            self.assertEqual(spec.env['ANTHROPIC_API_KEY'], secret)
            self.assertEqual(spec.env['PATH'], '/opt/caesrbench/cli/claude/bin:/work/venv/bin:/usr/bin')
            self.assertNotIn(secret, ' '.join(spec.argv))
            self.assertEqual(spec.resume_min_remaining, 120)
            y.write_text(f'OPENAI_API_KEY: {secret}\n')
            codex = run_d23.real_agent_spec('codex', credential_file=y)
            self.assertEqual(codex.allowed_hosts, ['api.openai.com'])
            self.assertEqual(codex.info['model'], 'gpt-6.1-sol')
            codex.configure(codex, 'http://192.0.2.9:3128', {})
            self.assertEqual(codex.secret_env, ('CODEX_API_KEY',))

    def test_instruction_override_sentence(self):
        try:        # reads the D2.3 task text from an old prepared package (where it exists)
            text = D23Task().instruction(1200, 600)
        except FileNotFoundError as exc:
            self.skipTest(f'D2.3 prepared package not on this machine: {exc.filename}')
        pre, task = text.split('# Task', 1)
        self.assertIn('overrides anything in the task text below about periodic time notices, '
                      'internet/documentation access, or that an accepted submission ends development', pre)
        self.assertIn('An accepted submission does not end the session', pre)
        self.assertIn('you may end the session earlier with `caesrbench-finish`', pre)
        self.assertIn('20.0 minutes of active time (1200 seconds)', pre)

class FinishLeadTests(unittest.TestCase):
    """who gets the no-early-end restriction."""

    def test_resolve(self):
        r = runner.resolve_finish_lead
        self.assertIsNone(r('auto', agent_name='claude', remind_lead=600, has_submission=True))   # off by default
        self.assertEqual(r(600, agent_name='claude', remind_lead=600, has_submission=True), 600.0)
        self.assertIsNone(r('auto', agent_name='fake', remind_lead=600, has_submission=True))
        self.assertEqual(r(120, agent_name='fake', remind_lead=600, has_submission=True), 120.0)
        self.assertIsNone(r(None, agent_name='claude', remind_lead=600, has_submission=True))
        self.assertIsNone(r('auto', agent_name='claude', remind_lead=600, has_submission=False))
        self.assertIsNone(r(120, agent_name='fake', remind_lead=600, has_submission=False))

    def test_run_entry_flags(self):
        from caesrbench.agentpod import run as run_mod
        seen = {}

        async def fake_run_task(spec, agent, **kw):
            seen.update(kw)
            return {'ok': True, 'cleanup_all_gone': True}
        with tempfile.TemporaryDirectory(dir=TMP) as d:
            script = Path(d) / 's.json'
            script.write_text('{"steps": []}')
            for extra, want in (([], 'auto'), (['--allow-early-finish'], None), (['--finish-lead', '120'], 120.0)):
                with mock.patch.object(run_mod, 'run_task', fake_run_task), \
                        mock.patch.object(run_mod, 'get_task', lambda tid: mock.Mock(dev_seconds=60)), \
                        mock.patch('builtins.print'):
                    rc = run_mod.main(['--task', 'X', '--agent', 'fake', '--script', str(script),
                                       '--run-dir', str(Path(d) / f'r{len(extra)}')] + extra)
                self.assertEqual(rc, 0)
                self.assertEqual(seen['finish_lead'], want)
            with self.assertRaises(SystemExit), mock.patch('sys.stderr'):
                run_mod.main(['--task', 'X', '--agent', 'fake', '--script', str(script), '--run-dir',
                              str(Path(d) / 'rx'), '--allow-early-finish', '--finish-lead', '5'])

    def test_legacy_task_instruction_turns_it_off(self):
        self.assertFalse(runner._instruction_takes_finish_lead(lambda seconds, lead: ''))
        self.assertTrue(runner._instruction_takes_finish_lead(lambda seconds, lead, finish_lead=None: ''))


if __name__ == '__main__':
    unittest.main()
