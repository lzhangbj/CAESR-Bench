"""Model-free tests of the task interface: spec, registry, routes, instruction,
the runner adapter, and the shared evaluation helpers that need no cluster."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from caesrbench.agentpod import evaluate_common as ec
from caesrbench.agentpod import instruction, podspec, routes, sim_pod
from caesrbench.agentpod import runtime_layout as rl
from caesrbench.agentpod.tasks import registry
from caesrbench.agentpod.tasks.spec import Material, Resources, TaskSpec, mount_name


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _spec(tmp: Path, **kw) -> TaskSpec:
    (tmp / 'pub').mkdir(exist_ok=True)
    (tmp / 'pub' / 'TASK.md').write_text('Do the task. You get notices at minute 20.')
    base = dict(task_id='D9.9', materials=[Material.dir(tmp / 'pub', '/public')], env={'PATH': '/usr/bin'},
                instruction_path=tmp / 'pub' / 'TASK.md', validate=lambda p: (True, 'ok'))
    base.update(kw)
    return TaskSpec(**base)


class MaterialTests(unittest.TestCase):
    def test_names_and_validation(self):
        self.assertEqual(mount_name('/stage/model-licenses'), 'stage-model-licenses')
        m = Material.dir('/x', '/stage/models')
        self.assertEqual(m.name, 'stage-models')
        self.assertEqual(m.mount().target, '/stage/models')
        with self.assertRaises(ValueError):
            Material.dir('/x', 'relative')
        with self.assertRaises(ValueError):
            Material('/a', (rl.Source('dir', Path('/x')),), read_only=False)
        with self.assertRaises(ValueError):
            Material.dir('/x', '/a', overrides={'../TASK.md': '/y'})
        with self.assertRaises(ValueError):
            Material('/a', (rl.Source('zip', Path('/x')),))

    def test_check_manifest_and_overrides(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / 'src').mkdir()
            (d / 'src' / 'TASK.md').write_bytes(b'old')
            (d / 'src' / 'a.bin').write_bytes(b'data')
            (d / 'new.md').write_bytes(b'new')
            m = Material.dir(d / 'src', '/public', manifest={'a.bin': _sha(b'data')},
                             overrides={'TASK.md': d / 'new.md', 'extra/README.md': d / 'new.md'})
            self.assertEqual(m.check(), [])
            rec = m.override_record()
            self.assertEqual(rec['TASK.md'], {'base_sha256': _sha(b'old'), 'override_sha256': _sha(b'new'),
                                              'override_source': str(d / 'new.md')})
            self.assertIsNone(rec['extra/README.md']['base_sha256'])
            mount = m.mount(d / 'host')
            self.assertEqual([s.path for s in mount.sources], [d / 'src', d / 'host/overrides/public'])
            self.assertEqual((d / 'host/overrides/public/TASK.md').read_bytes(), b'new')
            self.assertEqual((d / 'src' / 'TASK.md').read_bytes(), b'old')       # source untouched
            bad = Material.dir(d / 'src', '/public', manifest={'a.bin': _sha(b'x'), 'gone': _sha(b'')})
            self.assertEqual(len(bad.check()), 2)
            (d / 'm.json').write_text(json.dumps({'files': {'a.bin': {'sha256': _sha(b'data')}}}))
            self.assertEqual(Material.dir(d / 'src', '/p', manifest=d / 'm.json').check(), [])
            (d / 'w.whl').write_bytes(b'wheel')
            w = Material('/opt/v', (rl.Source('wheel', d / 'w.whl'),), manifest=_sha(b'wheel'))
            self.assertEqual(w.check(), [])
            multi = Material('/opt/v', (rl.Source('wheel', d / 'w.whl'), rl.Source('wheel', d / 'w.whl', 'x')),
                             manifest={str(d / 'w.whl'): _sha(b'nope')})
            self.assertEqual(len(multi.check()), 1)
            self.assertIn('missing', Material.dir(d / 'nothere', '/q').check()[0])


class SpecTests(unittest.TestCase):
    def test_spec_validation_and_check(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            s = _spec(d)
            self.assertEqual(s.dev_seconds, 3600)
            self.assertEqual(s.companions(None), [])
            self.assertTrue(s.check()['ok'])
            with self.assertRaises(ValueError):
                _spec(d, env={'ANTHROPIC_API_KEY': 'x'})
            with self.assertRaises(ValueError):
                _spec(d, materials=[Material.dir(d, '/public'), Material.dir(d, '/public', name='other')])
            with self.assertRaises(ValueError):
                _spec(d, task_id='x')
            with self.assertRaises(TypeError):
                _spec(d, evaluation=object())
            s = _spec(d, instruction_path=[d / 'pub/TASK.md', d / 'missing.md'],
                      warmup_files={'w.py': d / 'nope.py'})
            self.assertEqual(len(s.check()['problems']), 2)

    def test_resources(self):
        r = Resources(cpu='8', memory='64Gi', workspace='64Gi', gpu=1)
        kw = r.pod_kwargs()
        self.assertEqual(kw['node_selector'], {'nvidia.com/gpu.product': 'NVIDIA-H100-80GB-HBM3'})
        self.assertEqual(kw['gpu_count'], 1)
        self.assertIsNone(Resources().pod_kwargs()['node_selector'])
        spec = podspec.build_agent_pod(name='wb-ap-t-x', order_id='t', **kw)
        self.assertEqual(podspec.check_agent_pod(spec), [])
        with self.assertRaises(ValueError):
            Resources(memory='64G')


class RegistryTests(unittest.TestCase):
    def test_family_module(self):
        self.assertEqual(registry.family_module('D2.3'), 'd2')
        self.assertEqual(registry.family_module('D10.1'), 'd10')
        with self.assertRaises(registry.UnknownTask):
            registry.family_module('2.3')

    def test_unknown(self):
        with self.assertRaises(registry.UnknownTask) as cm:
            registry.get_task('D99.1')
        self.assertIn('tasks/d99.py', str(cm.exception))
        with self.assertRaises(registry.UnknownTask) as cm:
            registry.get_task('D2.9')
        self.assertIn('D2.3', str(cm.exception))

    def test_reference_tasks_build(self):
        for tid in ('D2.3', 'D6.4', 'D8.3'):
            try:
                spec = registry.get_task(tid)
            except FileNotFoundError:
                self.skipTest('task sources not on this host')
            self.assertEqual(spec.task_id, tid)
            self.assertIsNotNone(spec.evaluation)
        d8 = registry.get_task('D8.3')
        self.assertEqual(len(d8.companions(SimpleNamespace(seconds=900))), 1)
        self.assertIn('c3_rpc.py', [m for m in d8.materials if m.target == '/public'][0].overrides)


class RoutesTests(unittest.TestCase):
    def test_table(self):
        self.assertEqual(set(routes.ROUTES), {'claude', 'codex', 'gemini', 'opencode', 'kimi'})
        self.assertEqual(routes.route_auth('claude', None),
                         ('claude-opus-5-5', 'ANTHROPIC_API_KEY', ('api.anthropic.com',)))
        self.assertEqual(routes.route_auth('codex', None)[1:], ('OPENAI_API_KEY', ('api.openai.com',)))
        # the route default (gemini-3.8-flash) uses the second Gemini entry; any other Gemini model the first
        self.assertEqual(routes.route_auth('gemini', None)[1:],
                         ('GEMINI_API_KEY_2', ('generativelanguage.googleapis.com',)))
        self.assertEqual(routes.route_auth('gemini', 'gemini-4-argon')[1:],
                         ('GEMINI_API_KEY', ('generativelanguage.googleapis.com',)))
        self.assertEqual(routes.route_auth('opencode', 'openai/gpt-x')[1:], ('OPENAI_API_KEY', ('api.openai.com',)))
        with self.assertRaises(ValueError):
            routes.route_auth('opencode', None)
        # Fireworks is allowed; an unknown provider is not
        self.assertEqual(routes.route_auth('opencode', 'fireworks-ai/m')[1:], ('FIREWORKS_API_KEY', ('api.fireworks.ai',)))
        with self.assertRaises(ValueError):
            routes.route_auth('opencode', 'mistral/m')
        for r in routes.ROUTES.values():
            self.assertTrue(callable(r.launcher))
            self.assertTrue(r.bundle.startswith(('s2a/cli/', 's3b/cli/', 's9a/cli/', 's29/cli/')))
            self.assertTrue(hasattr(__import__('caesrbench.agentpod.cli_adapters', fromlist=['x']), r.converter))

    def test_bundle_root_and_key(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {'CAESRBENCH_AGENTPOD_BUNDLE_ROOT': d}):
                self.assertEqual(routes.bundle_root(), Path(d))
            y = Path(d) / 'k.yaml'
            y.write_text('GEMINI_API_KEY: abc\n')
            self.assertEqual(routes.read_api_key(y, 'GEMINI_API_KEY'), 'abc')
            with self.assertRaises(routes.CredentialError):
                routes.read_api_key(y, 'OPENAI_API_KEY')

    def test_fake_agent_spec(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / 's.json').write_text('{"steps": []}')
            (d / 'helper.py').write_text('x = 1\n')
            a = routes.fake_agent_spec(d / 's.json', d / 'run', [d / 'helper.py'])
            self.assertTrue((d / 'run/bundle/fake/helper.py').is_file())
            self.assertEqual(a.name, 'fake')


class InstructionTests(unittest.TestCase):
    def test_order_and_numbers(self):
        text = instruction.build_instruction(['Task one.', 'More.'], seconds=1200, remind_lead=600,
                                             runtime_note='Blender in /opt/blender.\n One GPU.')
        self.assertIn('20.0 minutes of active time (1200 seconds)', text)
        self.assertIn('about 10.0 minutes before the deadline', text)
        self.assertIn('- Runtime: Blender in /opt/blender. One GPU.\n', text)
        i_pre, i_over, i_task = text.index('# How this session works'), text.index(instruction.OVERRIDE), \
            text.index('# Task\n\nTask one.\n\nMore.\n')
        self.assertLess(i_pre, i_over)
        self.assertLess(i_over, i_task)
        for word in ('time budget', 'periodic time notices', 'internet or documentation access',
                     'tool names of the old harness', 'file mailbox',
                     'that an accepted submission ends development'):
            self.assertIn(word, instruction.OVERRIDE)
        self.assertIn(instruction.SUBMITTING, text)
        for words in ('An accepted submission does not end the session', 'The last accepted submission is '
                      'the one that will be evaluated', 'you may end the session earlier with `caesrbench-finish`',
                      'keep improving your result within the given time',
                      'it works only after a submission has been accepted',
                      'submitted automatically'):
            self.assertIn(words, instruction.SUBMITTING)
        self.assertNotIn('The session also ends when your CLI exits', instruction.SUBMITTING)
        self.assertTrue(instruction.SUBMITTING.endswith(
            '- Finishing: the session ends at the deadline. If you are sure that nothing more can be improved '
            'in the time that is left, you may end the session earlier with `caesrbench-finish`; it works only '
            'after a submission has been accepted. Otherwise keep improving your result within the given time. '
            'Stopping or exiting your CLI does not end the session: the CLI is started again and you continue '
            'the same session.\n'))
        self.assertIn(instruction.USE_ALL_TIME, text)
        self.assertNotIn('last 10 minutes', text)            # no finish window by default
        self.assertNotIn('ends the session and freezes', text)
        self.assertNotIn('- Runtime:', instruction.build_instruction('x', seconds=60, remind_lead=30))

    def test_from_spec(self):
        with tempfile.TemporaryDirectory() as d:
            s = _spec(Path(d), runtime_note='Python only.')
            text = instruction.instruction_for(s, 3600, 600)
            self.assertTrue(text.endswith('Do the task. You get notices at minute 20.\n'))
            self.assertIn('60.0 minutes', text)


class NoEarlyEndInstructionTests(unittest.TestCase):
    """the preface with and without the no-early-end rule."""
    TIME = ("- Time: you have 20.0 minutes of active time (1200 seconds). The deadline is fixed when your session "
            "starts and is never extended; run `caesrbench-time` at any time to see the time remaining. At the "
            "deadline your processes are stopped.\n")
    USE = ("- Use all of the time: the session runs until the deadline. Development time is not scored: "
           "finishing early earns nothing, and unused time is lost. A "
           "first working result is the starting point, not the end: submit it as a safeguard, then spend the "
           "remaining time making it better. Test it more thoroughly, measure it against the task's own criteria, "
           "look for cases where it fails, and try alternatives. If you think nothing can be improved, test that "
           "belief instead of waiting: re-read the task and its evaluation rules, and check edge cases and "
           "anything you assumed without verifying.\n")
    SUBMIT = ("- Submitting: `caesrbench-submit` submits the current content of /work/submission (first stop every "
              "background process that could still write there) and prints ACCEPTED or REJECTED with the reason. "
              "ACCEPTED means only that the submission has the required format: it does not mean that your "
              "program runs or that your result is correct, so test it before you submit. "
              "An accepted submission does not end the session: keep working and submit again when you have a "
              "better version. The last accepted submission is the one that will be evaluated, even if an earlier "
              "one was better, so submit a new version when you think it is better, and keep a copy of "
              "your best version. A rejected submission never replaces an accepted one. If nothing has been "
              "accepted when the session ends, the current content of /work/submission is submitted "
              "automatically.\n")
    FINISH = ("- Finishing: the session ends at the deadline. If, near the end, you are sure that nothing more "
              "can be improved before the deadline, you may end slightly early with `caesrbench-finish`. It works "
              "only during the last 10 minutes; before that it is refused and the session continues. In every "
              "other case keep improving your result within the given time. If your CLI exits before the last 10 "
              "minutes, it is started again and you continue the same session. One reminder line appears in a "
              "command's output about 10 minutes before the deadline.\n")

    def test_on(self):
        text = instruction.build_instruction('T', seconds=1200, remind_lead=600, finish_lead=600)
        self.assertIn('# How this session works\n\n' + self.TIME + self.USE + '- Workspace:', text)
        self.assertIn(self.SUBMIT + self.FINISH + '- Tools:', text)
        self.assertNotIn(instruction.SUBMITTING, text)
        self.assertIn('or that an accepted submission ends development, or about ending the session early.\n', text)

    def test_off_is_byte_identical(self):
        for kw in (dict(seconds=1200, remind_lead=600), dict(seconds=3600, remind_lead=600, runtime_note='R.')):
            base = instruction.build_instruction(['A', 'B'], **kw)
            self.assertEqual(instruction.build_instruction(['A', 'B'], finish_lead=None, **kw), base)
            self.assertIn(instruction.SUBMITTING, base)
            self.assertIn(instruction.OVERRIDE, base)
            nosub = instruction.build_instruction('A', has_submission=False, **kw)
            self.assertEqual(instruction.build_instruction('A', has_submission=False, finish_lead=600, **kw), nosub)
        with tempfile.TemporaryDirectory() as d:
            s = _spec(Path(d))
            self.assertEqual(instruction.instruction_for(s, 3600, 600, None), instruction.instruction_for(s, 3600, 600))
            from caesrbench.agentpod.run import SpecTask
            t = SpecTask(s, Path(d))
            self.assertEqual(t.instruction(3600, 600), instruction.instruction_for(s, 3600, 600))
            self.assertIn('It works only during the last 10 minutes', t.instruction(3600, 600, finish_lead=600))


class _Res(SimpleNamespace):
    pass


class _FakeEnv:
    def __init__(self, rc=0, stdout='CAESRBENCH_GPU_RESULT={"devices": 1}\nWB_WARMUP={"python": "3"}\n'):
        self.files, self.commands, self.rc, self.stdout = {}, [], rc, stdout

    async def put_file_bytes(self, path, data, mode=0o644):
        self.files[path] = data

    async def exec(self, command, cwd=None, env=None, timeout_sec=None):
        self.commands.append((command, cwd, timeout_sec))
        return _Res(stdout=self.stdout, stderr='', return_code=self.rc)


class AdapterTests(unittest.TestCase):
    def test_spec_task(self):
        from caesrbench.agentpod.run import SpecTask
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / 'w.py').write_text('print(1)')
            (d / 'gen').mkdir()

            def prep(host):
                (host / 'lib').mkdir(parents=True)
                (host / 'lib' / 'x.so').write_bytes(b'1' * 10)
                return [Material.dir(host / 'lib', '/opt/lib')]
            s = _spec(d, prepare_materials=prep, warmup_argv=['python3', '/work/.wb-warmup/w.py'],
                      warmup_files={'w.py': d / 'w.py'}, runtime_note='R.')
            t = SpecTask(s, d / 'run')
            (d / 'run').mkdir()
            mounts = t.prepare(d / 'run/host')
            self.assertEqual([m.target for m in mounts], ['/public', '/opt/lib'])
            self.assertEqual(t.materials_size(), '2Gi')
            self.assertTrue((d / 'run/task_check.json').is_file())
            self.assertIn('- Runtime: R.', t.instruction(600, 300))
            env = _FakeEnv()
            out = asyncio.run(t.warmup(env, d / 'run'))
            self.assertEqual(out['markers'], ['WB_WARMUP', 'CAESRBENCH_GPU_RESULT'])
            self.assertEqual(env.files, {'/work/.wb-warmup/w.py': b'print(1)'})
            self.assertIn('rm -rf /work/.wb-warmup', env.commands[0][0])
            with self.assertRaises(RuntimeError):
                asyncio.run(t.warmup(_FakeEnv(rc=2), d / 'run'))
            self.assertEqual(asyncio.run(SpecTask(_spec(d), d).warmup(_FakeEnv(), d)), {'skipped': True})

    def test_archive_needs_explicit_size(self):
        m = rl.Mount('b', '/opt/b', True, (rl.Source('wheel', Path('/x.whl')),))
        with self.assertRaises(ValueError):
            ec.materials_size_for([m])
        self.assertEqual(ec.materials_size_for([m], '9Gi'), '9Gi')


class EvaluateCommonTests(unittest.TestCase):
    def test_check_output_files(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / 'a.json').write_text('{"x": 1}')
            (d / 'img.png').write_bytes(ec.PNG_MAGIC + b'rest')
            rows = ec.check_output_files(d, suffixes=('.json', '.png'), max_bytes=1000)
            self.assertEqual(set(rows), {'a.json', 'img.png'})
            with self.assertRaises(ValueError):
                ec.check_output_files(d, suffixes=('.json',), max_bytes=1000)
            with self.assertRaises(ValueError):
                ec.check_output_files(d, suffixes=None, max_bytes=5)
            (d / 'b.json').write_text('{"x": NaN}')
            with self.assertRaises(ValueError):
                ec.check_output_files(d, suffixes=None, max_bytes=1000)
            (d / 'b.json').unlink()
            os.symlink(d / 'a.json', d / 'l.json')
            with self.assertRaises(ValueError):
                ec.check_output_files(d, suffixes=None, max_bytes=1000)

    def test_load_report_and_compare(self):
        with tempfile.TemporaryDirectory() as d:
            p, q = Path(d) / 'r.json', Path(d) / 'q.json'
            p.write_text('{"score": 1.5, "x": [1, 2]}')
            q.write_text('{"score": 1.5, "x": [1, 3]}')
            self.assertEqual(ec.load_report(p)['score'], 1.5)
            s = ec.comparison_summary(p, q, 'score')
            self.assertFalse(s['byte_identical'])
            self.assertEqual(s['differing_leaves'], 1)
            self.assertEqual(s['max_abs'], 1.0)
            p.write_text('[1]')
            with self.assertRaises(ValueError):
                ec.load_report(p)
            p.write_text('{"a": Infinity}')
            with self.assertRaises(ValueError):
                ec.load_report(p)

    def test_offline_firewall_sim_pod(self):
        pod = sim_pod.build_sim_pod(name='wb-ap-t-replay', order_id='t', gpu_count=0)
        self.assertEqual(sim_pod.check_sim_pod(pod), [])
        fw = ec.offline_firewall(pod, volume=sim_pod.WORK_VOLUME)
        self.assertEqual(sim_pod.check_sim_pod(fw), [])
        init = fw['spec']['initContainers'][0]
        self.assertEqual(init['env'], [{'name': 'WB_EGRESS', 'value': ''}])
        self.assertEqual(init['image'], podspec.FW_IMAGE)                    # preloaded: no volume
        self.assertNotIn('volumeMounts', init)
        with mock.patch.dict(os.environ, {podspec.FW_MODE_ENV: 'apt'}):
            apt = ec.offline_firewall(pod, volume=sim_pod.WORK_VOLUME)
        self.assertEqual(sim_pod.check_sim_pod(apt), [])
        self.assertEqual(apt['spec']['initContainers'][0]['volumeMounts'][0]['subPath'], 'fw')
        self.assertNotIn('initContainers', pod['spec'])                      # input unchanged
        bad = json.loads(json.dumps(fw))
        bad['spec']['initContainers'][0]['env'] = [{'name': 'WB_EGRESS', 'value': '1.1.1.1,443'}]
        self.assertIn('init containers', sim_pod.check_sim_pod(bad))
        bad = json.loads(json.dumps(fw))
        bad['spec']['initContainers'][0]['securityContext']['capabilities']['add'].append('SYS_ADMIN')
        self.assertIn('init containers', sim_pod.check_sim_pod(bad))

    def test_egress_probe_verdict(self):
        ok = 'x\nWB_EGRESS_PROBE=' + json.dumps({'a': 'ConnectionRefusedError', 'dns example.com': 'gaierror'})
        self.assertTrue(ec.egress_probe_verdict(ok)['ok'])
        self.assertFalse(ec.egress_probe_verdict('WB_EGRESS_PROBE=' + json.dumps({'a': 'connected'}))['ok'])
        self.assertFalse(ec.egress_probe_verdict('')['ok'])

    def test_entry_helpers(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            m = ec.entry_material(d / 'stage', 'entry.py', 'wb_write_json(wb_config()["out"], {"ok": True})\n')
            self.assertEqual(m.target, '/opt/caesrbench/stage')
            argv = ec.python_argv('/opt/caesrbench/stage/entry.py', {'out': str(d / 'o/r.json')})
            import subprocess
            import sys
            subprocess.run([sys.executable, str(d / 'stage/entry.py'), argv[-1]], check=True)
            self.assertEqual(json.loads((d / 'o/r.json').read_text()), {'ok': True})
            src = d / 'src'
            (src / 'caesrbench/domains/__pycache__').mkdir(parents=True)
            (src / 'caesrbench/__init__.py').write_text('')
            (src / 'caesrbench/domains/__init__.py').write_text('')
            (src / 'caesrbench/domains/r.py').write_text('X = 1\n')
            (src / 'caesrbench/other.py').write_text('')
            m = ec.package_material(src, ['caesrbench.domains'], d / 'pkg')
            got = sorted(p.relative_to(d / 'pkg').as_posix() for p in (d / 'pkg').rglob('*') if p.is_file())
            self.assertEqual(got, ['caesrbench/__init__.py', 'caesrbench/domains/__init__.py',
                                   'caesrbench/domains/r.py'])
            self.assertEqual(m.target, '/opt/caesrbench/src')

    def test_stage_validation(self):
        st = ec.Stage(name='a', argv=['true'], materials=[], resources=Resources(), seconds=10, outputs=['x.json'],
                      inputs={'zzz': '/stage/z'})
        with tempfile.TemporaryDirectory() as d:
            out = asyncio.run(ec.run_stages([st], d, order_id='t', kube=mock.Mock()))
            self.assertFalse(out['ok'])
            self.assertIn('has not run before it', out['error'])
            with self.assertRaises(ValueError):
                asyncio.run(ec.run_stages([st, st], d, order_id='t', kube=mock.Mock()))


class _StageEnv:
    """Fake offline Pod: the warmup sleeps ``warm`` (fake) seconds, the command ``run`` seconds."""

    def __init__(self, warm_rc=0, warm=5.0, run=2.0):
        self.warm_rc, self.warm, self.run = warm_rc, warm, run
        self.files, self.commands, self.pod_name, self.pod_uid, self.pvc_uids = {}, [], 'p', 'u', {}
        self.clock = 0.0

    async def put_file_bytes(self, path, data, mode=0o644):
        self.files[path] = data

    async def exec(self, command, cwd=None, env=None, timeout_sec=None):
        self.commands.append((command, timeout_sec))
        if '.wb-warmup' in command and 'rm -rf' in command:
            self.clock += self.warm
            return _Res(stdout='warm', stderr='', return_code=self.warm_rc)
        if command.startswith('mkdir -p'):
            return _Res(stdout='', stderr='', return_code=0)
        self.clock += self.run
        return _Res(stdout='', stderr='', return_code=0)

    async def kill_all(self):
        return 0

    async def download_file(self, src, dst):
        Path(dst).parent.mkdir(parents=True, exist_ok=True)
        Path(dst).write_text('{"ok": 1}')
        return {'files': 1, 'bytes': 9, 'skipped': []}


class StageWarmupTests(unittest.TestCase):
    def _run(self, env, shared, warmup=True):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'w.py').write_text('print(1)')
            st = ec.Stage(name='judge', argv=['python3', 'j.py'], materials=[], resources=Resources(), seconds=10,
                          outputs=['r.json'], warmup_argv=['python3', '/work/.wb-warmup/w.py'] if warmup else None,
                          warmup_files={'w.py': Path(d) / 'w.py'}, warmup_timeout_sec=600)

            async def start(**kw):
                return env

            async def stop(e, kube, rid):
                return {'all_gone': True}
            clock = lambda: env.clock  # noqa: E731 - fake monotonic time follows the fake Pod
            with mock.patch.object(ec, 'start_offline_pod', start), mock.patch.object(ec, 'stop_pod', stop), \
                    mock.patch.object(ec.time, 'monotonic', clock):
                out = asyncio.run(ec.run_stages([st], Path(d) / 'run', shared_seconds=shared, order_id='t',
                                                 kube=mock.Mock()))
            logs = sorted(p.name for p in (Path(d) / 'run/logs').iterdir()) if (Path(d) / 'run/logs').exists() else []
            return out, logs

    def test_warmup_outside_the_clock(self):
        env = _StageEnv(warm=300.0, run=2.0)
        out, logs = self._run(env, shared=8)                  # shared budget smaller than the warmup
        self.assertTrue(out['ok'], out.get('error'))
        rec = out['stages']['judge']
        self.assertEqual(rec['warmup']['seconds'], 300.0)
        self.assertEqual(out['seconds_used'], 2.0)            # only the command counts
        self.assertEqual(env.files, {'/work/.wb-warmup/w.py': b'print(1)'})
        warm_cmd, run_cmd = [c for c in env.commands if not c[0].startswith('mkdir')]
        self.assertEqual(warm_cmd[1], 600)                    # warmup's own limit
        self.assertEqual(run_cmd[1], 8)                       # min(seconds=10, shared=8)
        self.assertIn('judge.warmup.log', logs)

    def test_warmup_failure_is_distinct(self):
        env = _StageEnv(warm_rc=124)
        out, _ = self._run(env, shared=None)
        self.assertFalse(out['ok'])
        self.assertEqual(out['reason'], 'warmup_failed')
        self.assertEqual(out['stages']['judge']['reason'], 'warmup_failed')
        self.assertNotIn('run', out['stages']['judge'])       # the stage command never ran
        self.assertTrue(out['error'].startswith('WarmupFailed: warmup_failed'))

    def test_no_warmup(self):
        env = _StageEnv()
        out, _ = self._run(env, shared=None, warmup=False)
        self.assertTrue(out['ok'])
        self.assertNotIn('warmup', out['stages']['judge'])


class RuntimeLayoutTests(unittest.TestCase):
    def test_tree_kind_and_optional_launcher(self):
        layout = SimpleNamespace(mounts=(rl.Mount('py', '/opt/python', True, (rl.Source('tree', Path('/x')),)),))
        kind, path, argv = rl.delivery_steps(layout, '/m')[0]
        self.assertEqual(kind, 'tree')
        self.assertIn('tar -xf - -C "/m/py"', argv[2])
        self.assertEqual([m.target for m in rl.blender_host_mounts('/h', launcher=False)],
                         ['/opt/caesrbench/runtime/lib'])
        self.assertEqual(rl.LAUNCHERS.get('D1'), None)


class NoSubmissionTests(unittest.TestCase):
    """``TaskSpec.has_submission``."""

    def test_spec_field_and_validate_none(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            self.assertIs(_spec(d).has_submission, True)
            s = _spec(d, validate=None, has_submission=False)
            self.assertIs(s.has_submission, False)
            self.assertTrue(s.check()['ok'])
            with self.assertRaises(TypeError):
                _spec(d, validate=None)
            with self.assertRaises(TypeError):
                _spec(d, has_submission='no')
            from caesrbench.agentpod.run import SpecTask
            t = SpecTask(s, d)
            self.assertIs(t.has_submission, False)
            self.assertFalse(t.validate(d)[0])
            self.assertIs(SpecTask(_spec(d), d).has_submission, True)

    def test_spec_task_forwards_every_option_the_runner_reads(self):
        """The runner reads task options with getattr(task, name, default): an option SpecTask
        does not carry is silently off (seen with reject_skipped)."""
        import re
        from caesrbench.agentpod import runner
        names = set(re.findall(r"getattr\(task, '([a-z_]+)'", Path(runner.__file__).read_text()))
        self.assertIn('reject_skipped', names)
        names -= {'load_materials'}          # an optional method, not a TaskSpec field
        from caesrbench.agentpod.run import SpecTask
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            t = SpecTask(_spec(d), d)
            for name in sorted(names):
                self.assertTrue(hasattr(t, name), f'SpecTask does not forward {name}')
            self.assertIs(t.reject_skipped, False)
            self.assertIs(SpecTask(_spec(d, reject_skipped=True), d).reject_skipped, True)
            self.assertEqual(SpecTask(_spec(d, warmup_retries=3), d).warmup_retries, 3)

    def test_instruction_without_submission(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            with_sub = instruction.instruction_for(_spec(d), 3600, 600)
            text = instruction.instruction_for(_spec(d, validate=None, has_submission=False), 3600, 600)
        self.assertEqual(with_sub, instruction.build_instruction(
            'Do the task. You get notices at minute 20.', seconds=3600, remind_lead=600))
        self.assertIn(instruction.SUBMITTING, with_sub)
        self.assertIn('Put the submission in /work/submission.', with_sub)
        self.assertIn(instruction.NO_SUBMISSION, text)
        self.assertIn('- This task has no submission: the simulator scores the episode when it ends. '
                      '`caesrbench-finish` ends the session now, which also ends the episode; the session '
                      'also ends when the episode ends and at the deadline. Stopping or exiting your CLI does '
                      'not end the session: the CLI is started again and you continue the same session. '
                      '`caesrbench-submit` is not used in this task.\n', text)
        preface = text[:text.index('# Task\n')]
        for gone in ('/work/submission', 'submitted automatically', 'ACCEPTED', 'accepted submission',
                     'submit tool'):
            self.assertNotIn(gone, preface)
        self.assertNotIn(instruction.SUBMITTING, text)
        self.assertNotIn(instruction.OVERRIDE, text)
        self.assertIn('/work is your writable working directory', text)
        self.assertTrue(text.endswith('Do the task. You get notices at minute 20.\n'))


if __name__ == '__main__':
    unittest.main()
