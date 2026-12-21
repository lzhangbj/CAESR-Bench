"""Model-free tests for the D8 replay evaluation: host freeze and report checks."""
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import evaluate_c3_replay as ev
from caesrbench.agentpod.tasks_c3 import REC, C3Task

TASK = C3Task()
HAVE_PREPARED = (TASK.package / 'context.json').is_file()
LEGACY = site_config.ARCHIVE_ROOT / 'c3_legacy/D8'
LEGACY_RUNS = {'D8.1': 'd81-overlay-r2-training-agent-v1', 'D8.3': 'd83-overlay-r4-training-agent-v1'}
D81_FREEZE_SHA = 'f118646b621173102a6e0aa6d2437f2780fea9652292b22e8922b904c123151f'
# Python files that leave a marker (and fail) if anything imports or runs them
TRAPS = ('json.py', 'numpy.py', 'caesrbench.py', 'submission.py', 'd8_submission.py', 'interface.py',
         'sitecustomize.py', 'usercustomize.py', '__init__.py', '__main__.py')
TRAP = "open({marker!r}, 'a').write(__name__ + '\\n')\nraise RuntimeError('submission code was imported')\n"


def _contract(task_id):
    """The package's effective contract, read as data (``context.json``)."""
    return C3Task(task_id=task_id, prepared=REC / f'prepared/D8/{task_id}-r1').context()['effective_contract']


def _submission(d: Path, rows: int = 3, extra: bool = True) -> Path:
    from caesrbench.harbor.tasks.d8 import task_spec
    spec = task_spec('D8.3', ev.REPO)
    sub = d / 'sub'
    sub.mkdir()
    row = spec.validate_action(spec.action_dict([0.0] * spec.action_size))
    (sub / 'submission.json').write_text(json.dumps({'schema_version': 'c3-plan-v2',
                                                     'profile': 'd83-deadstick-offline-dev-v5',
                                                     'actions': 'actions.json'}))
    (sub / 'actions.json').write_text(json.dumps({'control_dt_s': spec.control_dt_s,
                                                  'columns': spec.action_columns,
                                                  'actions': [list(row)] * rows}))
    if extra:
        (sub / 'notes.txt').write_text('not part of the submission')
    return sub


@unittest.skipUnless(HAVE_PREPARED, 'prepared D8.3 package not present')
class HostFreezeTests(unittest.TestCase):
    def test_freeze_copies_only_validated_files(self):
        ctx = TASK.context()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            sub = _submission(d)
            out = d / 'out'
            frozen = ev.freeze_on_host('D8.3', sub, out, ctx['effective_contract'])
            self.assertEqual(sorted(p.name for p in (out / 'accepted').iterdir()), ['actions.json', 'submission.json'])
            self.assertEqual(sorted(p.name for p in (out / 'frozen').iterdir()),
                             ['actions.json', 'freeze.json', 'submission.json'])
            receipt = frozen['receipt']
            self.assertEqual((receipt['rows'], receipt['contract_sha256']), (3, ctx['contract_sha256']))
            self.assertEqual(frozen['replay_count'], 2)
            report = {'schema_version': 'c3-wave1-replay-v1', 'task_id': 'D8.3', 'profile': receipt['profile'],
                      'renderer': None, 'frozen': {'files': receipt['files'], 'rows': 3},
                      'replay_bit_identical': True}
            self.assertEqual(ev.check_report(report, task_id='D8.3', profile=receipt['profile'],
                                             receipt=receipt, count=2), [])
            bad = dict(report, renderer='blender', frozen={'files': {}, 'rows': 3})
            bad.pop('replay_bit_identical')
            self.assertEqual(ev.check_report(bad, task_id='D8.3', profile=receipt['profile'], receipt=receipt,
                                             count=2), ['renderer', 'frozen files/rows', 'replay count (2)'])

    def test_rejected_submission(self):
        ctx = TASK.context()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            sub = _submission(d)
            (sub / 'submission.json').write_text('{"schema_version": "c3-plan-v1"}')
            with self.assertRaises(ValueError):
                ev.freeze_on_host('D8.3', sub, d / 'out', ctx['effective_contract'])

    def test_links_and_bounds_refused(self):
        ctx = TASK.context()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            sub = _submission(d)
            (sub / 'actions.json').rename(d / 'outside.json')
            (sub / 'actions.json').symlink_to(d / 'outside.json')
            with self.assertRaisesRegex(ValueError, 'not a regular file'):
                ev.freeze_on_host('D8.3', sub, d / 'out1', ctx['effective_contract'])
            self.assertFalse((d / 'out1' / 'accepted').exists())
            (sub / 'actions.json').unlink()
            (d / 'outside.json').rename(sub / 'actions.json')
            (sub / 'linked_dir').symlink_to(d, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, 'link in submission'):
                ev.freeze_on_host('D8.3', sub, d / 'out2', ctx['effective_contract'])
            (sub / 'linked_dir').unlink()
            link = d / 'sub_link'
            link.symlink_to(sub, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, 'not a real directory'):
                ev.freeze_on_host('D8.3', link, d / 'out3', ctx['effective_contract'])
            saved = ev.SUBMISSION_COPY_MAX_BYTES
            ev.SUBMISSION_COPY_MAX_BYTES = 50
            try:
                with self.assertRaisesRegex(ValueError, 'exceeds'):
                    ev.freeze_on_host('D8.3', sub, d / 'out4', ctx['effective_contract'])
            finally:
                ev.SUBMISSION_COPY_MAX_BYTES = saved
            frozen = ev.freeze_on_host('D8.3', sub, d / 'out5', ctx['effective_contract'])
            self.assertEqual(frozen['receipt']['rows'], 3)

    def test_submission_code_is_never_imported(self):
        """A fresh interpreter (nothing preloaded) freezes a submission that also carries Python files
        named like the modules the freeze uses; none of them may be imported or run."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            sub = _submission(d, extra=False)
            marker = d / 'imported.txt'
            for name in TRAPS:
                (sub / name).write_text(TRAP.format(marker=str(marker)))
            (sub / 'caesrbench').mkdir()
            (sub / 'caesrbench' / '__init__.py').write_text(TRAP.format(marker=str(marker)))
            code = ('import json, sys\n'
                    'from pathlib import Path\n'
                    'from caesrbench.agentpod import evaluate_c3_replay as ev\n'
                    'from caesrbench.agentpod.tasks_c3 import C3Task\n'
                    'sub, out = Path(sys.argv[1]), Path(sys.argv[2])\n'
                    'r = ev.freeze_on_host("D8.3", sub, out, C3Task().context()["effective_contract"])\n'
                    'mods = [n for n, m in sys.modules.items() if str(getattr(m, "__file__", "") or "")'
                    '.startswith((str(sub.resolve()), str(out.resolve())))]\n'
                    'print(json.dumps({"rows": r["receipt"]["rows"], "mods": mods}))\n')
            env = dict(os.environ, PYTHONPATH=str(ev.REPO / 'src'), PYTHONDONTWRITEBYTECODE='1')
            p = subprocess.run([sys.executable, '-c', code, str(sub), str(d / 'out')], cwd=str(ev.REPO),
                               env=env, capture_output=True, text=True, timeout=300)
            self.assertEqual(p.returncode, 0, p.stderr[-2000:])
            self.assertEqual(json.loads(p.stdout.strip().splitlines()[-1]), {'rows': 3, 'mods': []})
            self.assertFalse(marker.exists())
            self.assertEqual(sorted(x.name for x in (d / 'out' / 'accepted').iterdir()),
                             ['actions.json', 'submission.json'])

    def test_accepted_submission_from_run_dir(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / 'result.json').write_text(json.dumps({'submission': {'valid': True, 'path': 'submissions/02-explicit'}}))
            self.assertEqual(ev.accepted_submission(d), d / 'submissions/02-explicit')
            (d / 'result.json').write_text(json.dumps({'submission': {'valid': False, 'path': 'x'}}))
            with self.assertRaises(ValueError):
                ev.accepted_submission(d)


@unittest.skipUnless((REC / 'prepared/D8').is_dir() and LEGACY.is_dir(), 'prepared packages or legacy runs missing')
class LegacyFreezeTests(unittest.TestCase):
    def freeze(self, task_id):
        run = LEGACY / LEGACY_RUNS[task_id] / 'harness/freeze'
        with tempfile.TemporaryDirectory() as d:
            frozen = ev.freeze_on_host(task_id, run / 'accepted/artifact', Path(d) / 'out', _contract(task_id))
            raw = (Path(d) / 'out/frozen/freeze.json').read_bytes()
        return frozen, raw, (run / 'native/freeze.json').read_bytes()

    def test_d81_byte_identical(self):
        frozen, raw, legacy = self.freeze('D8.1')
        self.assertEqual(hashlib.sha256(raw).hexdigest(), D81_FREEZE_SHA)
        self.assertEqual(raw, legacy)
        self.assertEqual((frozen['replay_count'], frozen['receipt']['rows']), (1, 1108))

    def test_d83_byte_identical(self):
        frozen, raw, legacy = self.freeze('D8.3')
        self.assertEqual(raw, legacy)
        self.assertEqual(frozen['replay_count'], 2)


class CliTests(unittest.TestCase):
    def test_task_is_required(self):
        import contextlib
        import io
        err = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(err):
            ev.main(['--submission', '/nonexistent', '--out', '/nonexistent-out'])
        self.assertIn('--task', err.getvalue())


# --------------------------------------------------------------------------- replay limit per task
class ReplayLimitTests(unittest.TestCase):
    def test_replay_seconds(self):
        want = {'D8.1': 7100, 'D8.2': 1200, 'D8.3': 1200, 'D8.4': 2000, 'D8.5': 1200,
                'D7.1': 1200, 'D7.5': 1200, 'D9.1': 1200, 'D9.4': 1200}
        for tid, limit in want.items():
            self.assertEqual(C3Task(task_id=tid).replay_seconds, limit, tid)
        self.assertEqual(ev.REPLAY_SECONDS, 1200)

    def test_script(self):
        from caesrbench.harbor.c3_native_replay import REPLAY, VARIANT_REPLAY
        self.assertIs(ev.replay_script(REPLAY, 1200), REPLAY)
        self.assertIs(ev.replay_script(VARIANT_REPLAY, 1200), VARIANT_REPLAY)
        for orig, limit in ((REPLAY, 7100), (VARIANT_REPLAY, 2000)):
            new = ev.replay_script(orig, limit)
            self.assertEqual(orig.count('0<remaining<=1200'), 1)
            self.assertEqual(new, orig.replace('0<remaining<=1200', f'0<remaining<={limit}'))
            self.assertNotIn('0<remaining<=1200', new)
            # exactly that one place differs; the contract check keeps 1200
            a, b = orig.split('0<remaining<=1200'), new.split(f'0<remaining<={limit}')
            self.assertEqual(a, b)
            self.assertIn('final_evaluation_seconds!=1200', new)
        for bad in (REPLAY.replace('0<remaining<=1200', 'x'), REPLAY + '\n#0<remaining<=1200'):
            with self.assertRaises(ValueError):
                ev.replay_script(bad, 7100)
        with self.assertRaises(ValueError):
            ev.replay_script(REPLAY, 0)

    def run_eval(self, d, tid, *, with_limit=True):
        """``evaluate`` with fake kube, Pod and clocks (the fakes of test_agentpod_admission_retry);
        stops at the replay helper call. Returns (overview, created Pod spec, helper command, script)."""
        from unittest import mock
        from types import SimpleNamespace
        try:
            from tests.test_agentpod_admission_retry import NO_GLOBAL_EXCLUSION, READY, FakeKube
        except ImportError:  # run as a plain script from src/tests
            from test_agentpod_admission_retry import NO_GLOBAL_EXCLUSION, READY, FakeKube
        from caesrbench.agentpod.backend_common import ExecOutput
        from caesrbench.harbor.c3_pair_run import REMOTE_RUN
        task = SimpleNamespace(
            task_id=tid, runtime_root=Path(d),
            context=lambda: {'profile': 'p', 'effective_contract': {}, 'contract_sha256': 'c'},
            budget=lambda: {'harbor_execution': {'stages': {'replay': {'resources': {
                'cpu_limit': 2, 'memory_limit_mib': 1024, 'gpu_count': 0}}}}})
        if with_limit:
            task.replay_seconds = C3Task(task_id=tid).replay_seconds
        seen = {}

        def freeze(task_id, source, out, contract):
            (out / 'frozen').mkdir(parents=True)
            (out / 'frozen' / 'freeze.json').write_text('{}')
            return {'receipt': {'files': {}}, 'replay_count': 1}

        class Sim:
            def __init__(self, *a, **k):
                pass

            def upload_runtime(self, log):
                return []

            def upload_tree(self, *a, **k):
                return None

            def exec(self, argv, timeout=120, **k):
                if argv[:2] == ['sha256sum', ev.sim_pod.PRIVATE + '/frozen/freeze.json']:
                    return ExecOutput(0, (hashlib.sha256(b'{}').hexdigest() + ' f\n').encode(), b'')
                if argv[-1] == ev.SAMPLE:
                    return ExecOutput(0, b'{"remote_monotonic": 50.0}\n', b'')
                if len(argv) == 4 and argv[2] == REMOTE_RUN:
                    seen['command'], seen['exec_timeout'] = json.loads(argv[3]), timeout
                    return ExecOutput(1, b'', b'stop at the helper')
                return ExecOutput(0, b'WB_EGRESS_PROBE={"x": "refused"}\n', b'')   # the egress probe

        argv_of = ev.sim_pod.python_argv

        def python_argv(*args):
            seen['script'] = args[1]
            return argv_of(*args)
        clock = SimpleNamespace(monotonic=lambda: 1000.0, time=lambda: 5000.0)
        kube = FakeKube({})
        kube.apply = lambda spec, _a=kube.apply: (kube.plan.setdefault(spec['metadata']['name'], [('node-a', READY)]),
                                                 _a(spec))[1]
        with NO_GLOBAL_EXCLUSION, mock.patch.object(ev, 'freeze_on_host', freeze), \
                mock.patch.object(ev.sim_pod, 'SimPod', Sim), mock.patch.object(ev.sim_pod, 'python_argv', python_argv), \
                mock.patch.object(ev, 'time', clock):
            ov = asyncio.run(ev.evaluate(Path(d), Path(d) / 'out', task=task, order_id='rl', kube=kube))
        self.assertIn('stop at the helper', ov['error'])
        self.assertTrue(ov['cleanup_all_gone'])
        self.assertEqual(json.loads((Path(d) / 'out/evaluation.json').read_text())['replay_limit_seconds'],
                         ov['replay_limit_seconds'])
        return ov, kube.creates[0], seen

    def test_evaluate_limits(self):
        from caesrbench.harbor.c3_native_replay import REPLAY, VARIANT_REPLAY
        tmp = os.environ.get('TMPDIR') or None
        # D8.2 (and any task without replay_seconds): the earlier numbers, 1800 + 3 * 1200 etc.
        for tid, with_limit in (('D8.2', True), ('D8.2', False), ('D8.1', True), ('D8.4', True)):
            with self.subTest(tid=tid, with_limit=with_limit), tempfile.TemporaryDirectory(dir=tmp) as d:
                ov, spec, seen = self.run_eval(d, tid, with_limit=with_limit)
                limit = {'D8.1': 7100, 'D8.4': 2000}.get(tid, ev.REPLAY_SECONDS)
                self.assertEqual(ov['replay_limit_seconds'], limit)
                s26 = ev.load_slot_extension_sec(2)     # runtime upload + frozen staging may wait for a slot
                self.assertEqual(spec['spec']['activeDeadlineSeconds'], int(1800 + 3 * limit) + s26)
                self.assertEqual(seen['command']['timeout'], limit)
                self.assertEqual(seen['exec_timeout'], limit + 30)
                self.assertEqual(ov['clock']['expires_unix'], 5000.0 + limit)
                self.assertEqual(ov['clock']['remote_deadline'], 50.0 + limit)
                self.assertEqual(json.loads(seen['command']['argv'][-1])['remote_deadline'], 50.0 + limit)
                orig = REPLAY if tid == 'D8.1' else VARIANT_REPLAY
                if limit == 1200:
                    self.assertIs(seen['script'], orig)
                    self.assertEqual((spec['spec']['activeDeadlineSeconds'], seen['command']['timeout'],
                                      seen['exec_timeout']), (5400 + s26, 1200, 1230))
                else:
                    self.assertEqual(seen['script'], orig.replace('0<remaining<=1200', f'0<remaining<={limit}'))
                if tid == 'D8.1':
                    self.assertEqual((spec['spec']['activeDeadlineSeconds'], seen['command']['timeout'],
                                      seen['exec_timeout']), (23100 + s26, 7100, 7130))
                self.assertIn(seen['script'], seen['command']['argv'])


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
