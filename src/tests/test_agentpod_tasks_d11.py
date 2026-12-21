"""D11.1-D11.5 on the agent-in-Pod harness. Model-free, no cluster.

Needs the published C4 releases (``CAESRBENCH_C4_RELEASES`` or the default path); skipped when
they are absent. Legacy comparisons also need ``<archive root>/c4_legacy``.
``CAESRBENCH_C4_ENTRY`` (tests only) points :mod:`c4_host` at another ``c4_entry.py``.
unittest (this host has no pytest); runs under pytest too. Temporary directories go to TMPDIR.
"""
from __future__ import annotations

import asyncio
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

# Host rule: temporary files never go to the system temporary directory.
if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

from caesrbench.agentpod.tasks import c4_host, c4_release, c4_target, d10, d11

if os.environ.get('CAESRBENCH_C4_ENTRY'):
    c4_host.ENTRY = Path(os.environ['CAESRBENCH_C4_ENTRY']).resolve()

TASKS = tuple(d11.MODULES)
RELEASES = c4_release.releases_root()
HAVE_RELEASES = all((RELEASES / f'{t}.descriptor.json').is_file() for t in TASKS)
# Old-harness runs with an accepted submission and a completed score (f-d112-s1/-s2: cancelled,
# f-d115-m1: infrastructure_error, no accepted submission).
LEGACY_RUNS = {'f-d111-m1': 'D11.1', 'f-d112-m1': 'D11.2', 'f-d112-s3': 'D11.2', 'f-d113-m1': 'D11.3',
               'f-d114-m1': 'D11.4'}


def legacy_run(run: str) -> Path | None:
    p = d10.LEGACY / run / 'trials/c4/verifier/c4/run'
    return p if (p / 'development/accepted.json').is_file() else None


def stage(base: Path, data: bytes) -> Path:
    sub = base / 'submission'
    sub.mkdir(parents=True, exist_ok=True)
    (sub / 'diagnosis.json').write_bytes(data)
    return sub


@unittest.skipUnless(HAVE_RELEASES, 'C4 D11 releases not present')
class D11Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d11-')
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def need_legacy(self, run: str) -> Path:
        p = legacy_run(run)
        if p is None:
            self.skipTest(f'legacy run {run} not present')
        return p

    # ----------------------------------------------------------------------- specs
    def test_specs_build_and_check(self):
        for task in TASKS:
            with self.subTest(task=task):
                spec = d11.TASKS[task]()
                if not Path(spec.instruction_path).is_file():     # TASK.md may be absent here
                    stand_in = self.tmp / f'{task}-TASK.md'
                    stand_in.write_text('stand-in\n')
                    spec.instruction_path = stand_in
                check = spec.check()
                self.assertTrue(check['ok'], check['problems'][:5])
                self.assertEqual({m.target for m in spec.materials},
                                 {'/public', '/opt/python', '/opt/blender', '/opt/caesrbench/cuda-seed'})
                self.assertEqual((spec.dev_resources.gpu, spec.dev_resources.cpu, spec.dev_resources.memory,
                                  spec.dev_resources.workspace, spec.dev_resources.materials_size),
                                 (1, '16', '32Gi', '64Gi', '8Gi'))
                self.assertEqual(spec.dev_seconds, 3600)
                self.assertEqual(spec.warmup_argv[-1], task)
                self.assertIn('FileClient', spec.runtime_note)
                self.assertTrue(spec.runtime_note.startswith(d10.RUNTIME_NOTE))
                comps = spec.companions(SimpleNamespace(run_dir=self.tmp, seconds=1200))
                self.assertEqual([c.name for c in comps], ['c4-target'])
                self.assertIsInstance(spec.evaluation, d11.D11Evaluation)

    def test_instruction_path_is_override_task_md(self):
        for task in TASKS:
            self.assertEqual(d11.TASKS[task]().instruction_path, d11.OVERRIDES / task / 'TASK.md')

    def test_override_file_client_shadows_original(self):
        for task in TASKS:
            with self.subTest(task=task):
                spec = d11.TASKS[task]()
                public = spec.materials[0]
                rel_path = f'src/caesrbench/tasks/{d11.MODULES[task]}/file_client.py'
                self.assertIn(rel_path, public.overrides)
                rec = public.override_record()[rel_path]
                self.assertIsNotNone(rec['base_sha256'], 'the override must replace the original file')
                self.assertNotEqual(rec['base_sha256'], rec['override_sha256'])
                self.assertIn("ENDPOINT = '/opt/caesrbench/sim/endpoint.json'",
                              Path(public.overrides[rel_path]).read_text())
                for name in ('TASK.md', 'INTERFACE.md', 'RUNTIME.md', 'instruction_config.json'):
                    if (d11.OVERRIDES / task / name).is_file():
                        self.assertIn(name, public.overrides)

    def test_no_private_source_in_agent_or_target_materials(self):
        for task in TASKS:
            with self.subTest(task=task):
                spec = d11.TASKS[task]()
                rel = c4_release.release(task)
                generated = spec.prepare_materials(self.tmp / task)
                target = d11.base_materials(rel, overrides=None)
                self.assertEqual(target[0].overrides, {})
                for m in [*spec.materials, *generated, *target]:
                    for p in [Path(s.path) for s in m.sources] + [Path(x) for x in m.overrides.values()]:
                        for bad in ('private', 'controller', 'src', 'doc', 'scripts'):
                            self.assertFalse(p.resolve().is_relative_to(rel.root / bad), (m.target, p))
                        self.assertFalse(p.resolve().is_relative_to(d10.LEGACY))
                text = (self.tmp / task / 'bin' / 'public-check').read_text()
                self.assertIn('/work/submission/diagnosis.json', text)
                self.assertEqual(sorted(p.name for p in (self.tmp / task / 'lib').iterdir()),
                                 ['libICE.so.6', 'libSM.so.6'])
        rel = c4_release.release('D11.1')
        with self.assertRaises(AssertionError):
            d11.check_material_sources(rel, [d11.Material.dir(rel.root / 'scripts', '/x')])

    # ----------------------------------------------------------------------- target_prepare
    def test_target_prepare(self):
        for task in TASKS:
            with self.subTest(task=task):
                rel = c4_release.release(task)
                base = self.tmp / task
                base.mkdir()
                out = c4_host.run_entry(rel, 'target_prepare', {'release': str(rel.root), 'task_id': task,
                                                                'out_dir': str(base / 'priv')},
                                        base / 'call', timeout=300)
                priv = base / 'priv'
                self.assertEqual(stat.S_IMODE(priv.stat().st_mode), 0o700)
                for key in ('private_target', 'snapshot'):
                    p = Path(out[key])
                    self.assertEqual(p.parent, priv)
                    self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
                    self.assertEqual(out[f'{"private_target" if key == "private_target" else "snapshot"}_sha256'],
                                     d11.hashlib.sha256(p.read_bytes()).hexdigest())
                worker = Path(out['worker'])
                self.assertTrue(worker.is_relative_to(rel.root / 'scripts') and worker.name == 'target_worker.py')
                self.assertEqual(out['worker_sha256'], d11.hashlib.sha256(worker.read_bytes()).hexdigest())
                self.assertEqual(out['binding']['constructor_sha256'], out['private_target_sha256'])
                # nothing of the case beyond hashes in the result, stdout or stderr
                params = json.loads(Path(out['private_target']).read_bytes())
                case = json.loads(rel.private_cases.read_bytes())['cases'][0]
                printed = ''.join((base / 'call' / n).read_text() for n in ('out.json', 'stdout.txt', 'stderr.txt'))
                self.assertNotIn(case['id'], printed)
                for value in _leaves(params):
                    if isinstance(value, float) or (isinstance(value, str) and len(value) > 3):
                        self.assertNotIn(json.dumps(value), printed)
                self.assertNotIn(Path(out['private_target']).read_text(), printed)

    def test_target_prepare_refuses_d10(self):
        rel = c4_release.release('D10.1')
        with self.assertRaises(c4_host.C4HostError):
            c4_host.run_entry(rel, 'target_prepare', {'release': str(rel.root), 'task_id': 'D10.1',
                                                      'out_dir': str(self.tmp / 'p')}, self.tmp / 'call',
                              timeout=300)

    # ----------------------------------------------------------------------- validation
    def test_validate_legacy_accepted_and_template(self):
        for run, task in LEGACY_RUNS.items():
            with self.subTest(run=run):
                d = self.need_legacy(run)
                sub = stage(self.tmp / run / 'ok', (d / 'development/accepted.json').read_bytes())
                (sub / 'notes.txt').write_text('ignored')
                self.assertEqual(d11.validate_d11(task, sub), (True, d11.ACCEPTED))
        for task in TASKS:
            with self.subTest(task=task):
                template = c4_release.release(task).public / 'submission_template.json'
                evidence = self.tmp / task / 'evidence'
                ok, reason = d11.validate_d11(task, stage(self.tmp / task / 'tpl', template.read_bytes()),
                                              evidence_dir=evidence)
                self.assertFalse(ok)
                self.assertNotIn('Traceback', reason)
                self.assertTrue(list(evidence.glob('call-*/call/host_call.json')))

    def test_validate_rejects_link_and_missing(self):
        sub = self.tmp / 'submission'
        sub.mkdir()
        (self.tmp / 'real.json').write_text('[]')
        (sub / 'diagnosis.json').symlink_to(self.tmp / 'real.json')
        ok, reason = d11.validate_d11('D11.2', sub)
        self.assertFalse(ok)
        self.assertIn('regular file', reason)
        ok, reason = d11.validate_d11('D11.2', self.tmp / 'empty')
        self.assertFalse(ok)
        self.assertIn('missing', reason)

    # ----------------------------------------------------------------------- evaluation
    def test_evaluate_reproduces_legacy_scores(self):
        table = []
        for run, task in LEGACY_RUNS.items():
            with self.subTest(run=run):
                d = self.need_legacy(run)
                old = json.loads((d / 'report.json').read_text())
                sub = stage(self.tmp / run, (d / 'development/accepted.json').read_bytes())
                res = asyncio.run(d11.D11Evaluation(task).evaluate(sub, self.tmp / run / 'run'))
                self.assertTrue(res['ok'] and res['cleanup_all_gone'], res.get('error'))
                self.assertEqual(res['pods'], 0)
                new = json.loads(Path(res['report']).read_text())
                table.append((run, old['score'], res['score'], old['score'] == res['score']))
                self.assertEqual(res['score'], old['score'])
                self.assertEqual(new['evaluation']['judgment'], old['evaluation']['judgment'])
                self.assertEqual(new['inputs'], old['inputs'])
                self.assertTrue(res['target_binding']['private_field_snapshot_sha256'])
        print('\nD11 legacy score table (run, old, new, identical):')
        for row in table:
            print('  ', *row)

    def test_evaluate_missing_file_is_not_ok(self):
        (self.tmp / 'sub').mkdir()
        res = asyncio.run(d11.D11Evaluation('D11.3').evaluate(self.tmp / 'sub', self.tmp / 'run'))
        self.assertFalse(res['ok'])
        self.assertIsNone(res['score'])
        self.assertIn('missing', res['error'])


def _leaves(obj):
    if isinstance(obj, dict):
        for v in obj.values():
            yield from _leaves(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _leaves(v)
    else:
        yield obj


# --------------------------------------------------------------------------- companion, no cluster
class FakeEnv:
    """Scripted stand-in for an ``AgentPodEnvironment``: records commands and files."""

    def __init__(self, replies):
        self.replies, self.commands, self.files = list(replies), [], {}

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        self.commands.append(command)
        for match, out in self.replies:
            if match in command:
                return SimpleNamespace(stdout=out(command) if callable(out) else out, stderr='', return_code=0)
        return SimpleNamespace(stdout='', stderr='', return_code=0)

    async def put_file_bytes(self, path, data, mode=0o644):
        self.files[path] = (data, mode)


def status_line(code=200, **reply):
    return json.dumps({'status': code, 'reply': {'ok': code == 200, **reply}}) + '\n'


class CompanionHostSideTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d11c-')
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def companion(self, seconds=1200.0):
        c = c4_target.C4TargetCompanion('D11.1', SimpleNamespace(run_dir=self.tmp, seconds=seconds))
        c.dir = Path(tempfile.mkdtemp(prefix='c4_target-', dir=self.tmp))
        c.ph = c4_target.Phases(c.dir)
        c.run = SimpleNamespace(seconds=seconds, log=lambda *a, **k: None,
                                phase=lambda name: c.ph.phase(name))
        return c

    def test_config_endpoint_and_seconds(self):
        c = self.companion()
        self.assertNotEqual(c.public_token, c.control_token)
        self.assertGreaterEqual(len(c.public_token), 40)
        cfg = c4_target.front_config(c.public_token, c.control_token)
        self.assertEqual((cfg['port'], cfg['check_digest'], cfg['work_dir'], cfg['worker_pid_file']),
                         (7443, True, '/work', '/work/.front/worker.pid'))
        mount = c4_target.endpoint_mount(self.tmp / 'host', c4_target.endpoint('192.0.2.123', c.public_token))
        self.assertEqual(mount.target, '/opt/caesrbench/sim')
        data = json.loads((Path(mount.sources[0].path) / 'endpoint.json').read_text())
        self.assertEqual(data, {'url': f'http://192.0.2.123:7443/{c.public_token}/rpc'})
        self.assertNotIn(c.control_token, json.dumps(data))
        self.assertEqual(c4_target.worker_seconds(1200, 600), 3600.0)   # + start wait and load-slot allowance
        self.assertEqual(c4_target.worker_seconds(1200, 600, start_wait_sec=1800), 5400.0)
        self.assertEqual(c.secret_values(), [c.control_token])
        # the front accepts the generated config
        cfg_file = self.tmp / 'cfg.json'
        cfg_file.write_text(json.dumps(cfg))
        from caesrbench.agentpod.tasks import c4_target_front
        self.assertEqual(c4_target_front.load_config(cfg_file)['public_token'], c.public_token)

    def test_deadline_and_control_never_in_argv(self):
        c = self.companion()
        sent = []

        def answer(cmd):
            args = json.loads(cmd.split("'")[-2])
            sent.append(args)
            return status_line(seconds_left=args['remaining_s'])
        real_exec = FakeEnv.exec

        async def slow_status(env, command, **kw):     # the status round trip is 0.2 s
            if command.rstrip().endswith(' status'):
                await asyncio.sleep(0.2)
            return await real_exec(env, command, **kw)
        c.env = FakeEnv([('set_deadline', answer), (' status', status_line(seconds_left=None))])
        c.env.exec = slow_status.__get__(c.env)
        asyncio.run(c.on_clock_start(c4_target.time.time() + 1000))
        self.assertEqual(list(sent[0]), ['remaining_s'])          # never an absolute time
        self.assertTrue(c.env.commands[0].rstrip().endswith(' status'))   # round trip measured first
        fd = c.info['front_deadline']
        self.assertGreaterEqual(fd['status_round_trip_s'], 0.2)
        self.assertTrue(998 < sent[0]['remaining_s'] <= 1000 - fd['status_round_trip_s'])
        self.assertGreaterEqual(fd['exec_round_trip_s'], 0)
        # sent = deadline - (time at send) - measured round trip, so it is that much below the time left
        self.assertLessEqual(fd['remaining_s_sent'] + fd['status_round_trip_s'],
                             fd['host_seconds_left_after'] + fd['exec_round_trip_s'] + 2e-3)
        self.assertFalse(c.faults)
        self.assertTrue(all(c.control_token not in cmd for cmd in c.env.commands))
        self.assertTrue(all('--config /work/.front/config.json' in cmd for cmd in c.env.commands))

    def test_deadline_failure_is_a_fault(self):
        c = self.companion()
        c.env = FakeEnv([('set_deadline', status_line(500))])

        async def go():
            await c.on_clock_start(1.8e9)
            await c._clock_task
        orig = asyncio.sleep

        async def fast(_):
            await orig(0)
        c4_target.asyncio.sleep = fast
        try:
            asyncio.run(go())
        finally:
            c4_target.asyncio.sleep = orig
        self.assertTrue(c.faults and 'RUN INVALID' in c.faults[0]['fault'])
        self.assertFalse(c.evidence()['target_valid'])

    def test_before_clock_probe(self):
        async def done():
            return None
        for rem, ok in ((3000, True), (1000, False)):
            with self.subTest(remaining=rem):
                c = self.companion(seconds=1200)

                async def go():
                    c._setup = asyncio.ensure_future(done())
                    probe = json.dumps({'ok': True, 'uid': 1000, 'remaining_s': rem, 'network_client': True,
                                        'keys': ['ok', 'remaining_s', 'resets', 'total_actions']})
                    env = FakeEnv([('c4_target_probe.py', 'WB_SDK_PROBE=' + probe + '\n')])
                    out = await c.before_clock(env)
                    self.assertIn('/work/.wb-probe/c4_target_probe.py', env.files)
                    self.assertIn('d11_1_inspection_lamp', env.commands[0])
                    return out
                if ok:
                    self.assertEqual(asyncio.run(go())['agent_sdk_probe']['remaining_s'], rem)
                else:
                    with self.assertRaisesRegex(RuntimeError, 'shorter than the session'):
                        asyncio.run(go())

    def test_interaction_stats_and_evidence_shape(self):
        c = self.companion()
        files = c.dir / 'files' / '.collect'
        files.mkdir(parents=True)
        rows = [{'time': 99.0, 'op': 'get_time', 'outcome': 'forwarded', 'remaining_s_after': 2900,
                 'seconds_left': None},
                {'time': 100.0, 'op': 'get_time', 'outcome': 'forwarded', 'remaining_s_after': 1199,
                 'request_bytes': 10, 'request_sha256': 'x', 'request_id': 'a', 'response_bytes': 5, 'wait_s': 0.1,
                 'remaining_s_before': 2900, 'seconds_left': 1199.5},
                {'time': 101.0, 'op': 'reset', 'outcome': 'forwarded', 'remaining_s_after': 1250, 'seconds_left': 1198.0},
                {'time': 102.0, 'outcome': 'invalid_request', 'request_bytes': 3, 'seconds_left': 1197.0}]
        (files / 'interactions.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
        c.deadline_epoch, c.deadline_set_at = 1300.0, 99.0
        c.env = object()
        c.info.update(worker_at_stop={'state': 'running'}, infrastructure_failure=False)
        ev = c.evidence()
        st = ev['interactions']
        self.assertEqual((st['rows'], st['outcomes']['forwarded'], st['remaining_checked'],
                          st['remaining_above_session_left'], st['rows_before_deadline_set']), (4, 3, 2, 1, 1))
        self.assertEqual(st['unexpected_keys'], [])
        self.assertEqual(st['ops']['<none>'], 1)
        json.dumps(ev, sort_keys=True, default=str)          # the runner writes run.json with sort_keys
        self.assertTrue(ev['target_valid'])
        c.info['worker_at_stop'] = {'state': 'died', 'exit_code': 1}
        self.assertFalse(c.evidence()['target_valid'])
        c.info.update(worker_at_stop={'state': 'exited_closed'}, infrastructure_failure=True)
        self.assertFalse(c.evidence()['target_valid'])

    def test_stop_without_start_is_clean(self):
        c = c4_target.C4TargetCompanion('D11.2')
        self.assertEqual(asyncio.run(c.stop(ended_by='finish'))['all_gone'], True)
        self.assertEqual(c.info['ended_by'], 'finish')
        self.assertFalse(c.info['agent_processes_confirmed_ended'])

    def test_stop_reads_agent_process_record(self):
        import inspect
        self.assertIn('ended_by', inspect.signature(c4_target.C4TargetCompanion.stop).parameters)
        c = c4_target.C4TargetCompanion('D11.2')
        (self.tmp / 'phases.jsonl').write_text(json.dumps(
            {'event': 'agent_processes_ended_before_companion_stop', 'remaining': 0, 'confirmed': True}) + '\n')
        c.run = SimpleNamespace(run_dir=self.tmp)
        asyncio.run(c.stop(ended_by='deadline'))
        self.assertTrue(c.info['agent_processes_confirmed_ended'])
        self.assertEqual(c.info['agent_processes_before_stop']['remaining'], 0)

    def test_unknown_task(self):
        with self.assertRaises(ValueError):
            c4_target.C4TargetCompanion('D10.1')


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


if __name__ == '__main__':
    unittest.main()
