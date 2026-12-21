"""simulator source overlays (``tasks/c3_sim_overlay.py``), their upload by
``SimPod``/``FinalSimPod``, the D9 driver's ``simulator_failure_request``, the D9 ``step_failed``
classification and the record note. Model-free, no cluster (fake Kube objects only)."""
from __future__ import annotations

import difflib
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from caesrbench import site_config
from types import SimpleNamespace
from unittest import mock

from caesrbench.agentpod import sim_pod
from caesrbench.agentpod.backend_common import KubeError
from caesrbench.agentpod.tasks import c3_invalid
from caesrbench.agentpod.tasks import c3_official as co
from caesrbench.agentpod.tasks import c3_policy_driver as drv
from caesrbench.agentpod.tasks import c3_policy_eval as ev
from caesrbench.agentpod.tasks import c3_sim_overlay as so

try:
    from tests import c3_offline
except ImportError:  # run as a plain script from src/tests
    import c3_offline

SRC = Path(__file__).resolve().parents[1]
TASKS = SRC / 'caesrbench/tasks'
REC = site_config.PUBLICATION_RECOVERY / 'prepared'
D9_REL = 'caesrbench/tasks/c3_common/d9_gateway.py'
D71_REL = 'caesrbench/tasks/d7_1_tool_assembly/interface_mixer_quick.py'
P = sim_pod.PRIVATE


def setUpModule():
    c3_offline.enter()


def tearDownModule():
    c3_offline.leave()


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def make_set(root: Path, name: str, files: dict, *, frozen: dict | None = None, version='r1', doc_extra=None,
             raw_text=None) -> None:
    """``files``: rel -> new bytes; ``frozen``: rel -> the frozen bytes it replaces (default b'old')."""
    d = root / name
    (d / 'files').mkdir(parents=True, exist_ok=True)
    entries = {}
    for rel, data in files.items():
        f = d / 'files' / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        entries[rel] = {'replaces_sha256': sha((frozen or {}).get(rel, b'old')), 'sha256': sha(data)}
    doc = {'files': entries, 'reason': 'test', 'schema': so.SCHEMA, 'set': name, 'version': version,
           **(doc_extra or {})}
    (d / 'overlay.json').write_text(raw_text if raw_text is not None else so.canonical(doc))


def make_source(root: Path, files: dict) -> Path:
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    return root


class Tmp(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.sets = self.tmp / 'sets'
        self.src = make_source(self.tmp / 'src', {'a/x.py': b'old', 'b/y.py': b'old'})

    def tearDown(self):
        self._td.cleanup()


class Validation(Tmp):
    def test_good_sets(self):
        make_set(self.sets, 'S1', {'a/x.py': b'new x'})
        make_set(self.sets, 'S2', {'b/y.py': b'new y'}, version='r2')
        ov = so.resolve(('S1', 'S2'), self.src, self.sets)
        self.assertEqual([(f.set, f.rel, f.data) for f in ov.files], [('S1', 'a/x.py', b'new x'),
                                                                      ('S2', 'b/y.py', b'new y')])
        self.assertEqual(ov.note(), 'sim overlay: S1@r1, S2@r2')
        e = ov.evidence()
        self.assertEqual(e['sets'], [{'set': 'S1', 'version': 'r1'}, {'set': 'S2', 'version': 'r2'}])
        self.assertEqual(e['files'][0], {'set': 'S1', 'path': 'a/x.py', 'replaces_sha256': sha(b'old'),
                                         'sha256': sha(b'new x'), 'bytes': 5})
        self.assertFalse(so.resolve((), self.src, self.sets))
        self.assertEqual(so.resolve((), self.src, self.sets).note(), '')

    def test_frozen_hash_mismatch(self):
        make_set(self.sets, 'S1', {'a/x.py': b'new'}, frozen={'a/x.py': b'something else'})
        with self.assertRaisesRegex(so.OverlayError, r'S1: a/x.py: frozen file sha256 .* differs from replaces_sha256'):
            so.resolve(('S1',), self.src, self.sets)

    def test_path_missing_in_frozen_source(self):
        make_set(self.sets, 'S1', {'c/z.py': b'new'})
        with self.assertRaisesRegex(so.OverlayError, r'c/z.py: not a regular file in the frozen source'):
            so.resolve(('S1',), self.src, self.sets)

    def test_two_sets_same_path(self):
        make_set(self.sets, 'S1', {'a/x.py': b'one'})
        make_set(self.sets, 'S2', {'a/x.py': b'two'})
        with self.assertRaisesRegex(so.OverlayError, r'a/x.py is replaced by both set S1 and set S2'):
            so.resolve(('S1', 'S2'), self.src, self.sets)

    def test_bad_format(self):
        cases = {
            'not canonical': dict(raw_text=json.dumps({'files': {}, 'reason': 'r', 'schema': so.SCHEMA,
                                                        'set': 'S1', 'version': 'r1'})),
            'set name': dict(doc_extra={'set': 'Other'}),
            'schema': dict(doc_extra={'schema': 'v0'}),
            'version': dict(doc_extra={'version': '1'}),
            'empty files': dict(doc_extra={'files': {}}),
            'extra key': dict(doc_extra={'extra': 1}),
            'bad path': dict(doc_extra={'files': {'../x.py': {'replaces_sha256': 'a' * 64, 'sha256': 'b' * 64}}}),
        }
        for what, kw in cases.items():
            with self.subTest(what=what):
                root = self.tmp / what.replace(' ', '_')
                make_set(root, 'S1', {'a/x.py': b'new'}, **kw)
                with self.assertRaises(so.OverlayError):
                    so.resolve(('S1',), self.src, root)
        # overlay file differs from its declared sha256
        make_set(self.sets, 'S1', {'a/x.py': b'new'})
        (self.sets / 'S1/files/a/x.py').write_bytes(b'changed')
        with self.assertRaisesRegex(so.OverlayError, r'overlay file sha256 .* differs from overlay.json'):
            so.resolve(('S1',), self.src, self.sets)

    def test_missing_set_directory(self):
        with self.assertRaisesRegex(so.OverlayError, r'overlay set S9: directory .* missing'):
            so.resolve(('S9',), self.src, self.sets)


class RepositorySets(unittest.TestCase):
    def test_task_sets_and_their_directories(self):
        self.assertEqual(so.sets_for('D7.1'), ('D7.1',))
        for t in ('D9.1', 'D9.2', 'D9.3', 'D9.4'):
            self.assertEqual(so.sets_for(t), ('D9',))
        for t in ('D7.2', 'D7.5', 'D8.1', 'D8.3', 'D10.1', 'nope'):
            self.assertEqual(so.sets_for(t), ())
        # every set named by the table exists in this checkout, read from the running code's directory
        self.assertEqual(so.ROOT, Path(so.__file__).resolve().parent / 'sim_overlays')
        for sets in so.TASK_SETS.values():
            for s in sets:
                self.assertTrue((so.ROOT / s / 'overlay.json').is_file(), s)
                so.load_set(s)

    def test_d95_mapping_waits_for_the_d95_order(self):
        """Pinned: until sim_overlays/D9.5 (the parallel order) is merged, D9.5 uses ('D9',); after
        the merge this test fails until TASK_SETS['D9.5'] is changed to ('D9', 'D9.5')."""
        if (so.ROOT / 'D9.5').is_dir():
            self.assertEqual(so.sets_for('D9.5'), ('D9', 'D9.5'))
        else:
            self.assertEqual(so.sets_for('D9.5'), ('D9',))

    @unittest.skipUnless((so.ROOT / 'D9.5').is_dir(), 'sim_overlays/D9.5 comes with the D9.5 order (not merged yet)')
    def test_d95_final_mapping(self):
        self.assertEqual(so.sets_for('D9.5'), ('D9', 'D9.5'))
        so.resolve(so.sets_for('D9.5'), REC / 'D9/D9.5-r2/runtime/services/development_simulator/src')

    def _diff(self, frozen: bytes, new: bytes) -> tuple[int, int]:
        lines = list(difflib.unified_diff(frozen.decode().splitlines(), new.decode().splitlines(), lineterm='', n=0))
        added = [ln for ln in lines if ln.startswith('+') and not ln.startswith('+++')]
        removed = [ln for ln in lines if ln.startswith('-') and not ln.startswith('---')]
        return added, removed

    def test_d9_overlay_differs_only_by_the_audit_entry(self):
        new = (so.ROOT / 'D9/files' / D9_REL).read_bytes()
        frozen = (TASKS / 'c3_common/d9_gateway.py').read_bytes()     # identical to the frozen package
        added, removed = self._diff(frozen, new)
        self.assertEqual(removed, [])
        self.assertEqual(len(added), 2)
        self.assertIn("self.audit.append(dict(op='step_failed',tick=self.tick+1,episode_id=self.episode_id,action=row,",
                      added[0])
        self.assertIn('error_type=type(exc).__name__,error=str(exc)[:1000]))', added[1])
        self.assertNotIn(b'traceback', new)
        doc = so.load_set('D9')
        self.assertEqual(doc['files'][D9_REL]['replaces_sha256'], sha(frozen))

    def test_d71_overlay_differs_only_by_the_fault(self):
        new = (so.ROOT / 'D7.1/files' / D71_REL).read_bytes()
        frozen = (TASKS / 'd7_1_tool_assembly/interface_mixer_quick.py').read_bytes()
        added, removed = self._diff(frozen, new)
        self.assertEqual(len(removed), 2)
        self.assertEqual(len(added), 5)
        self.assertTrue(all('fault' in a or 'except BaseException as exc' in a for a in added), added)
        self.assertEqual(so.load_set('D7.1')['files'][D71_REL]['replaces_sha256'], sha(frozen))

    @unittest.skipUnless(REC.is_dir(), 'frozen packages not on this machine')
    def test_frozen_packages_match(self):
        for n in range(1, 6):
            for svc in sorted((REC / f'D9/D9.{n}-r2/runtime/services').iterdir()):
                if svc.name == 'development_simulator' or svc.name.startswith('final_simulator__'):
                    ov = so.resolve(('D9',), svc / 'src')
                    self.assertEqual(ov.note(), 'sim overlay: D9@r1')
        so.resolve(('D7.1',), REC / 'c3-runtime-refresh/D7.1-r1/services/development_simulator/src')


# ------------------------------------------------------------------------------------------ SimPod
class FakeKube:
    """Records exec/exec_stream_in; keeps files written by put_private; answers the read-back."""

    def __init__(self, corrupt: bool = False):
        self.calls, self.files, self.corrupt = [], {}, corrupt

    def exec(self, name, argv, *, stdin=None, timeout=None, container=None):
        self.calls.append(('exec', list(argv)))
        out = b''
        if argv[:2] == ['sh', '-c'] and 'mv "$1.tmp" "$1"' in argv[2]:
            self.files[argv[4]] = stdin
        elif argv[:2] == ['sh', '-c'] and 'sha256sum' in argv[2]:
            root, rels = argv[4], argv[5:]
            out = ''.join(f'{sha(self.files[root + "/" + r] + (b"x" if self.corrupt else b""))}  {r}\n'
                          for r in rels).encode()
        return SimpleNamespace(returncode=0, stdout=out, stderr=b'')

    def exec_stream_in(self, name, argv, writer, *, timeout=None, container=None):
        self.calls.append(('stream', list(argv)))
        return SimpleNamespace(returncode=0, stdout=b'', stderr=b'')


def stream(dest):
    return ('stream', ['sh', '-c', f'mkdir -p {dest} && tar -xf - -C {dest} --no-same-owner'])


# the command sequence of upload_runtime before this order (pinned literally)
BASE = [stream('/runtime'), stream('/runtime/public'), stream(P + '/src'), stream(P + '/site-packages'),
        stream(P + '/blender'), stream('/workspace/session/c3-native')]
SIM_MKDIR = ('exec', ['sh', '-c', f'mkdir -p {P}/tmp {P}/front && chmod 700 {P} {P}/front', 'wb'])
FINAL_MKDIR = ('exec', ['sh', '-c', f'mkdir -p {P}/tmp && chmod 700 {P}', 'wb'])


class Upload(Tmp):
    def run_upload(self, pod):
        with mock.patch('caesrbench.agentpod.load_slots.load_slot') as slot:
            slot.return_value.__enter__.return_value = SimpleNamespace(evidence=lambda: {})
            return pod.upload_runtime()

    def runtime(self, service='development_simulator'):
        rt = self.tmp / 'rt'
        make_source(rt / f'services/{service}/src', {'a/x.py': b'old', 'b/y.py': b'old'})
        return rt

    def test_without_overlay_the_commands_are_unchanged(self):
        kube = FakeKube()
        out = self.run_upload(sim_pod.SimPod(kube, 'wb-ap-x', 'u', self.runtime()))
        self.assertEqual(kube.calls, BASE + [SIM_MKDIR])
        self.assertEqual([r.get('kind') for r in out], [None] * 6 + ['load_slot'])
        kube = FakeKube()
        self.run_upload(ev.FinalSimPod(kube, 'wb-ap-x', 'u', self.runtime('final_simulator__test_1'), 'test_1'))
        self.assertEqual(kube.calls, BASE + [FINAL_MKDIR])

    def test_with_overlay_writes_and_reads_back(self):
        make_set(self.sets, 'S1', {'a/x.py': b'new x', 'b/y.py': b'new y'})
        for cls, kw, mk, svc in ((sim_pod.SimPod, {}, SIM_MKDIR, 'development_simulator'),
                                 (ev.FinalSimPod, {'case': 'test_1'}, FINAL_MKDIR, 'final_simulator__test_1')):
            with self.subTest(cls=cls.__name__), mock.patch.object(so, 'ROOT', self.sets):
                kube = FakeKube()
                pod = cls(kube, 'wb-ap-x', 'u', self.runtime(svc), overlay_sets=('S1',), **kw)
                out = self.run_upload(pod)
                self.assertEqual(kube.calls[:7], BASE + [mk])
                extra = kube.calls[7:]
                self.assertEqual(len(extra), 3)            # two whole-file writes, one read-back
                self.assertEqual([c[1][4] for c in extra[:2]], [P + '/src/a/x.py', P + '/src/b/y.py'])
                self.assertEqual(extra[2][1][4:], [P + '/src', 'a/x.py', 'b/y.py'])
                self.assertEqual(kube.files[P + '/src/a/x.py'], b'new x')
                recs = [r for r in out if r.get('kind') == 'sim_overlay']
                self.assertEqual([(r['set'], r['path'], r['pod_sha256'] == r['sha256'] == sha(d))
                                  for r, d in zip(recs, (b'new x', b'new y'))],
                                 [('S1', 'a/x.py', True), ('S1', 'b/y.py', True)])
                self.assertEqual(recs[0]['replaces_sha256'], sha(b'old'))

    def test_frozen_mismatch_refuses_before_any_upload(self):
        make_set(self.sets, 'S1', {'a/x.py': b'new'}, frozen={'a/x.py': b'not the frozen file'})
        with mock.patch.object(so, 'ROOT', self.sets):
            kube = FakeKube()
            with self.assertRaises(so.OverlayError):
                self.run_upload(sim_pod.SimPod(kube, 'wb-ap-x', 'u', self.runtime(), overlay_sets=('S1',)))
            self.assertEqual(kube.calls, [])

    def test_read_back_mismatch_fails(self):
        make_set(self.sets, 'S1', {'a/x.py': b'new'})
        with mock.patch.object(so, 'ROOT', self.sets):
            with self.assertRaisesRegex(KubeError, 'overlay read-back sha256 differs'):
                self.run_upload(sim_pod.SimPod(FakeKube(corrupt=True), 'wb-ap-x', 'u', self.runtime(),
                                               overlay_sets=('S1',)))

    def test_tasks_hand_their_sets(self):
        from caesrbench.agentpod.tasks_c3 import C3Task
        self.assertEqual(C3Task(task_id='D8.3').sim_overlay_sets(), ())
        self.assertEqual(C3Task(task_id='D9.4').sim_overlay_sets(), ('D9',))
        self.assertEqual(C3Task(task_id='D7.1').sim_overlay_sets(), ('D7.1',))
        self.assertEqual(ev.PolicyCaseEvaluation('D9.4').task().sim_overlay_sets(), ('D9',))


# ------------------------------------------------------------------------------------------ driver
class DriverFailureRecord(unittest.TestCase):
    CFG = dict(case='test_1', session_id='s' * 32, protocol_version='harbor-c3-runtime-v1',
               contract_sha256='c' * 64, server_host='127.0.0.1', server_port=9443, tls_dir='/nonexistent')
    GENERIC = 'Simulator or transport failure; run invalid. Full diagnostics are maintainer-only.'

    def channel(self, replies):
        class Client:
            stream = None

            def call(self, request):
                return replies.pop(0)

            def close(self):
                pass
        return drv.SimulatorChannel(dict(self.CFG), deadline=time.monotonic() + 100, client=Client())

    def test_first_failure_recorded(self):
        fail = {'ok': False, 'error': {'code': 'simulator_failure', 'message': self.GENERIC},
                'requested_actions': 3, 'executed_actions': 1}
        ch = self.channel([{'ok': True}, dict(fail), dict(fail, executed_actions=0)])
        ch('step', episode_id='e1', expected_tick=0, action={'a': [0.0]})
        self.assertIsNone(ch.failure)
        with self.assertRaises(drv.SimulatorFailure):
            ch('execute', episode_id='e1', expected_tick=1, actions=[{'a': [1.0]}] * 3, run_remaining=3)
        with self.assertRaises(drv.SimulatorFailure):
            ch('step', episode_id='e1', expected_tick=2, action={'a': [2.0]})
        self.assertEqual(ch.failure, {'op': 'execute', 'episode_id': 'e1', 'expected_tick': 1,
                                      'actions': [{'a': [1.0]}] * 3, 'run_remaining': 3,
                                      'error': fail['error'], 'requested_actions': 3, 'executed_actions': 1})

    def test_main_writes_it_into_case_json(self):
        ch = self.channel([{'ok': False, 'error': {'code': 'simulator_failure', 'message': self.GENERIC},
                            'requested_actions': 1, 'executed_actions': 0}])

        def run_case(channel, mailbox, **kw):
            channel('step', episode_id='e1', expected_tick=5, action={'a': [0.5]})
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            cfg = dict(self.CFG, profile='d94-slung-load-policy', report=str(d / 'case.json'),
                       ready=str(d / 'ready.json'), go=str(d / 'go.json'), policy_host='127.0.0.1', policy_port=1)
            (d / 'cfg.json').write_text(json.dumps(cfg))
            with mock.patch.object(drv, 'policy_options', return_value={'shared_d9': True, 'options': {},
                                                                         'observation_options': {}}), \
                    mock.patch.object(drv, '_wait_go', return_value={'deadline_monotonic': time.monotonic() + 100}), \
                    mock.patch.object(drv, 'SimulatorChannel', return_value=ch), \
                    mock.patch.object(drv, 'NetMailbox', return_value=SimpleNamespace(
                        close=lambda: None, events=[], cancel_requested=False)), \
                    mock.patch.object(drv, 'run_policy_case', side_effect=run_case):
                drv.main(['--config', str(d / 'cfg.json')])
            report = json.loads((d / 'case.json').read_text())
        self.assertEqual(report['status'], 'infrastructure_error')
        self.assertEqual(report['simulator_failure_request']['expected_tick'], 5)
        self.assertEqual(report['simulator_failure_request']['action'], {'a': [0.5]})
        self.assertEqual(report['simulator_failure_request']['executed_actions'], 0)


# ------------------------------------------------------------------------------------------ host side
GENERIC_ERR = 'SimulatorFailure: Simulator or transport failure; run invalid. Full diagnostics are maintainer-only.'


def d9_eval(tmp: Path, audits: dict, *, statuses=None) -> tuple[dict, Path]:
    """evaluation.json-like dict and an eval dir with ``cases/<c>/simulator/world-audit.json``."""
    statuses = statuses or {}
    cases = {}
    for c in ('test_1', 'test_2', 'test_3'):
        st = statuses.get(c, 'infrastructure_error' if c in audits else 'scored')
        cases[c] = {'status': st, 'check': {'status': st, **({'error': GENERIC_ERR} if st != 'scored' else {})}}
        if c in audits:
            p = tmp / 'cases' / c / 'simulator' / 'world-audit.json'
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps({'actions': [], 'audit': audits[c], 'history': []}))
    return {'ok': False, 'cleanup_all_gone': True, 'cases': cases}, tmp


def step_failed(text='RuntimeError: Nonfinite simulator velocity', tick=4):
    typ, _, msg = text.partition(': ')
    return {'op': 'step_failed', 'tick': tick, 'episode_id': 'e1', 'action': [0.0] * 5,
            'error_type': typ, 'error': msg}


OK_STEP = {'op': 'step', 'tick': 3, 'episode_id': 'e1', 'action': [0.0] * 5}


class D9Classification(Tmp):
    def test_guard_in_step_failed_is_agent(self):
        e, d = d9_eval(self.tmp, {'test_2': [OK_STEP, step_failed()]})
        st, score, rule, note, cause = co.classify_evaluation_full('D9.4', e, rc=1, interrupted=False, eval_dir=d)
        self.assertEqual((st, score, rule), ('invalid_submission', None, None))
        self.assertEqual(cause, {'cause': 'agent', 'kind': 'nonfinite_state', 'stage': 'case:test_2',
                                 'basis': 'RuntimeError: Nonfinite simulator velocity'})
        self.assertTrue(note.startswith('agent_invalid: kind=nonfinite_state; stage=case:test_2; '
                                        'RuntimeError: Nonfinite simulator velocity; cleanup_all_gone=True'), note)

    def test_without_step_failed_as_before(self):
        e, d = d9_eval(self.tmp, {'test_2': [OK_STEP]})
        st, _, _, note, cause = co.classify_evaluation_full('D9.4', e, rc=1, interrupted=False, eval_dir=d)
        self.assertEqual((st, cause), ('infra_error', None))
        self.assertTrue(note.startswith('cause not determined: test_2: SimulatorFailure: '), note)
        self.assertEqual(co.classify_evaluation_full('D9.4', e, rc=1, interrupted=False, eval_dir=None)[:4],
                         co.classify_evaluation_full('D9.4', e, rc=1, interrupted=False, eval_dir=d)[:4])

    def test_other_text_or_not_last_or_one_case_not_agent(self):
        for what, audits, task in (
                ('other text', {'test_2': [step_failed('ValueError: Action outside range')]}, 'D9.4'),
                ('not last', {'test_2': [step_failed(), OK_STEP]}, 'D9.4'),
                ('d9.5 no entry', {'test_2': [step_failed()]}, 'D9.5'),
                ('second case undetermined', {'test_1': [step_failed()], 'test_2': [OK_STEP]}, 'D9.4')):
            with self.subTest(what=what):
                tmp = self.tmp / what.replace(' ', '_')
                e, d = d9_eval(tmp, audits)
                if task == 'D9.5':
                    e['cases'] = {k.replace('test', 'hidden'): v for k, v in e['cases'].items()}
                    (d / 'cases/test_2').rename(d / 'cases/hidden_2')
                st, _, _, note, cause = co.classify_evaluation_full(task, e, rc=1, interrupted=False, eval_dir=d)
                self.assertEqual((st, cause), ('infra_error', None), note)
                self.assertIn('cause not determined: ', note)
        # the guard text of the other task: shown in the note
        e, d = d9_eval(self.tmp / 'x', {'test_2': [step_failed('ValueError: Action outside range')]})
        note = co.classify_evaluation_full('D9.4', e, rc=1, interrupted=False, eval_dir=d)[3]
        self.assertIn('test_2: step_failed at tick 4: ValueError: Action outside range', note)

    def test_cleanup_not_confirmed_stays_infra(self):
        e, d = d9_eval(self.tmp, {'test_2': [step_failed()]})
        e['cleanup_all_gone'] = False
        self.assertEqual(co.classify_evaluation_full('D9.4', e, rc=1, interrupted=False, eval_dir=d)[0], 'infra_error')

    def test_d71_fault_from_the_overlay(self):
        wv = {'valid': False, 'termination_reason': 'invalid', 'status': None,
              'fault': {'type': 'RuntimeError', 'message': 'Simulator warning or nonfinite state'}}
        e = {'ok': False, 'status': 'agent_invalid', 'cleanup_all_gone': True, 'world_validity': wv,
             'problems': ['valid is False']}
        st, _, _, note, cause = co.classify_evaluation_full('D7.1', e, rc=0, interrupted=False)
        self.assertEqual((st, cause['kind']), ('invalid_submission', 'numerical_guard'))
        self.assertTrue(note.startswith('agent_invalid: kind=numerical_guard; stage=online_episode; fault RuntimeError: '
                                        'Simulator warning or nonfinite state; termination_reason=invalid'), note)
        # another exception text: undetermined, its text in the note
        wv2 = dict(wv, fault={'type': 'ValueError', 'message': 'Expected finite joint target for every actuator'})
        st, _, _, note, cause = co.classify_evaluation_full('D7.1', dict(e, status='infrastructure_error',
                                                                         world_validity=wv2), rc=0, interrupted=False)
        self.assertEqual((st, cause), ('error', None))
        self.assertIn('ValueError: Expected finite joint target for every actuator', note)
        # no fault (no overlay): as before
        st, _, _, note, cause = co.classify_evaluation_full('D7.1', dict(e, status='infrastructure_error',
                                                                         world_validity=dict(wv, fault=None)),
                                                            rc=0, interrupted=False)
        self.assertEqual((st, cause), ('error', None))
        self.assertIn('no fault field', note)


class OverlayFacts(Tmp):
    def test_facts_from_run_and_evaluation(self):
        dev, evd = self.tmp / 'dev', self.tmp / 'eval'
        dev.mkdir()
        evd.mkdir()
        self.assertEqual(co.sim_overlay_facts(dev, evd)['note'], '')
        ov = {'schema': so.SCHEMA, 'sets': [{'set': 'D9', 'version': 'r1'}], 'files': []}
        (dev / 'run.json').write_text(json.dumps({'companions': {'simulator': {'sim_overlay': ov}}}))
        (evd / 'evaluation.json').write_text(json.dumps({'sim_overlay': {
            'test_1': ov, 'test_2': dict(ov, sets=[{'set': 'D9', 'version': 'r1'}, {'set': 'D9.5', 'version': 'r1'}])}}))
        f = co.sim_overlay_facts(dev, evd)
        self.assertEqual(f['note'], 'sim overlay: D9@r1, D9.5@r1')
        self.assertEqual(f['development'], [['D9', 'r1']])
        self.assertEqual(f['sets'], [['D9', 'r1'], ['D9.5', 'r1']])
        self.assertEqual(so.note_of([('D9', 'r1'), ('D9.5', 'r1')]), f['note'])
        self.assertEqual(co.sim_overlay_facts(self.tmp / 'nowhere', None)['sets'], [])


if __name__ == '__main__':
    unittest.main()
