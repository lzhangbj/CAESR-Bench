"""D8.1-D8.5 task definitions for the agent-in-Pod harness. Model-free, no cluster."""
from __future__ import annotations

import ast
import importlib.util
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import instruction
from caesrbench.agentpod.tasks import d8, registry

REPO = Path(__file__).resolve().parents[2]
TASKS_DIR = REPO / 'src/caesrbench/agentpod/tasks'
OVERRIDES = TASKS_DIR / 'overrides'
PUBLIC_CHECK = TASKS_DIR / 'c3_d8_public_check.py'
FAKE_SCRIPT = TASKS_DIR / 'c3_fake_d8.json'
TIDS = ('D8.1', 'D8.2', 'D8.3', 'D8.4', 'D8.5')
LEGACY = site_config.ARCHIVE_ROOT / 'c3_legacy/D8'
HAVE_REC = (d8.REC / 'prepared/D8').is_dir()

# The originals of D8.1 and D8.4 state a final replay service limit of 6000 s; the enforced limit is the
# task's ``C3Task.replay_seconds`` (D8.1 7100 s, D8.4 2000 s, the others 1200 s =
# ``evaluate_c3_replay.REPLAY_SECONDS``), stated in the overrides and their budget.json; "6000 s" appears
# nowhere in the Markdown the agent gets. The frozen contract.json keeps final_evaluation_seconds 1200.
FORBIDDEN_MD = re.compile(r'Reminders every|every 20 minutes|20, 40 and 50|6000 s|3600-second|3600 s|initial time '
                          r'notice|[Hh]ost submit|[Nn]o automatic (final )?submission|mailbox|ends development')
FORBIDDEN_INSTR = re.compile(r'Reminders every|20, 40 and 50|6000 s|3600-second|[Hh]ost submit')
# sentences of the originals that the overrides change
OLD_STATEMENT = re.compile(r'budget\.json|Reminders every|Time notices|3600|public_check|[Hh]ost submit|'
                           r'[Nn]o automatic|ends development|get_time reports the active budget|'
                           r'without accepted explicit submit|submit early|No valid explicit submission|Successful submission freezes|未显式提交|'
                           r'explain that\s+judgment|service limit 6000 s|服务墙钟上限 6000 s|replay service limit is 6000 s|'
                           r'share one 1200-second deadline')
SERVICE_LIMIT = re.compile(r'(?:service limit(?: is)?|服务墙钟上限)\s*(\d+)|share one (\d+)-second deadline')
CONTRACT_NOTE = ('The `final_evaluation_seconds` entry of contract.json states an earlier limit; the replay limit '
                 'follows this file.')
# D8.4: the last checkpoint (unhook and clear) was shown reachable (a legal 1155-action sequence,
# replayed locally twice and once in a cluster replay Pod), so the two public statements that the
# qualification is pending are no longer given to the agent.
QUALIFICATION_SENTENCE = ('This conservative condition cannot mistake an unloaded pin still enclosed by the hook for '
                          'detachment; qualification must verify its margin on a legal complete trajectory.')
REPLAY_KEYS = (('final_evaluation_seconds',), ('harbor_execution', 'final_seconds'),
               ('harbor_execution', 'stages', 'replay', 'active_seconds'))


def public_dir(tid):
    return d8.PREPARED[tid] / 'task/package/public'


def sentences(text):
    # English sentences, and Chinese ones ending in '。' (D8.1 EVALUATION.md); compared without the
    # surrounding white space (an English sentence after a '。' takes the following paragraph break)
    return [s.strip() for s in re.split(r'(?<=[.!?])\s+|(?<=。)', text) if s.strip()]


def load_public_check():
    spec = importlib.util.spec_from_file_location('wb_test_public_check', PUBLIC_CHECK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def legacy_artifact(tid):
    hits = sorted(LEGACY.glob(f'd8{tid[-1]}-overlay-*-training-agent-v1/harness/freeze/accepted/artifact'))
    return hits[0] if hits else None


def real_validate(tid, directory):
    """The original fixed-sequence validator (``Submission.read``) through the Harbor D8 helper;
    ``wave1_profiles.submission_module`` needs mujoco/jsbsim, absent on this host."""
    from caesrbench.harbor.tasks.d8 import validate_submission
    return validate_submission(tid, Path(directory), root=REPO)


@unittest.skipUnless(HAVE_REC, 'prepared D8 packages not on this host')
class RegistryTests(unittest.TestCase):
    def test_specs(self):
        for tid in TIDS:
            with self.subTest(tid):
                spec = registry.get_task(tid)
                self.assertEqual(spec.task_id, tid)
                self.assertEqual(Path(spec.evaluation.prepared), d8.PREPARED[tid])
                self.assertEqual(spec.evaluation.task_id, tid)
                pub = [m for m in spec.materials if m.target == '/public'][0]
                self.assertEqual(Path(pub.sources[0].path), public_dir(tid))
                for name in ('c3_rpc.py', 'TASK.md', 'AGENT_INSTRUCTIONS.md', 'INTERFACE.md', 'budget.json',
                             'public_check.py'):
                    self.assertIn(name, pub.overrides)
                self.assertEqual(pub.overrides['public_check.py'], PUBLIC_CHECK)
                self.assertEqual(spec.instruction_paths, [OVERRIDES / tid / 'TASK.md',
                                                          OVERRIDES / tid / 'AGENT_INSTRUCTIONS.md'])
                chk = spec.check()
                self.assertTrue(chk['ok'], chk['problems'])
                self.assertIn('public_check.py', chk['overrides']['/public'])
                self.assertIsNone(chk['overrides']['/public']['public_check.py']['base_sha256'])
                self.assertRegex(spec.notes, r'c3-d81?code')

    def test_instruction(self):
        for tid in TIDS:
            with self.subTest(tid):
                text = instruction.instruction_for(registry.get_task(tid), 1200, 600)
                self.assertIn('caesrbench-submit', text)
                self.assertIn('public_check.py', text)
                self.assertIn('caesrbench-finish', text)
                self.assertIsNone(FORBIDDEN_INSTR.search(text))
                task_part = text.split(instruction.TASK_HEADER, 1)[1]
                self.assertNotIn('ends development', task_part)

    def test_no_syntax_gate_and_preface_unchanged(self):
        """D8 submissions are data -- no syntax gate, bytecode dropped as by
        default, and the preface is byte for byte the one without the gate."""
        for tid in TIDS:
            with self.subTest(tid):
                spec = registry.get_task(tid)
                self.assertIsNone(spec.submission_python)
                self.assertIsNone(spec.submission_check)
                self.assertIs(spec.keep_submission_bytecode, False)
                texts = [p.read_text() for p in spec.instruction_paths]
                for fl in (None, 600):
                    text = instruction.instruction_for(spec, 1200, 600, fl)
                    self.assertEqual(text, instruction.build_instruction(
                        texts, seconds=1200, remind_lead=600, runtime_note=spec.runtime_note,
                        has_submission=True, finish_lead=fl, syntax_check=False))
                    self.assertIn(instruction.ACCEPTED_MEANS, text)
                    self.assertNotIn(instruction.ACCEPTED_MEANS_SYNTAX, text)
                    self.assertNotIn('caesrbench-check', text)
                self.assertIn(instruction.SUBMITTING, instruction.instruction_for(spec, 1200, 600))

    def test_missing_override_text_is_an_error(self):
        with self.assertRaises(FileNotFoundError):
            d8.instruction_paths('D8.9')


@unittest.skipUnless(HAVE_REC, 'prepared D8 packages not on this host')
class TextOverrideTests(unittest.TestCase):
    def test_markdown(self):
        for tid in TIDS:
            mds = sorted((OVERRIDES / tid).glob('*.md'))
            self.assertTrue({'TASK.md', 'AGENT_INSTRUCTIONS.md', 'INTERFACE.md'} <= {p.name for p in mds})
            self.assertIn('caesrbench-finish', (OVERRIDES / tid / 'AGENT_INSTRUCTIONS.md').read_text())
            for p in mds:
                with self.subTest(f'{tid}/{p.name}'):
                    new = p.read_text()
                    self.assertIsNone(FORBIDDEN_MD.search(new), FORBIDDEN_MD.search(new))
                    orig = sentences((public_dir(tid) / p.name).read_text())
                    kept = set(sentences(new))
                    changed = [s for s in orig if s not in kept]
                    # every changed sentence is one of the harness statements the overrides replace
                    # (D8.4 EVALUATION.md: plus the one sentence that announced a pending qualification)
                    self.assertEqual([s for s in changed if not OLD_STATEMENT.search(s)],
                                     [QUALIFICATION_SENTENCE] if (tid, p.name) == ('D8.4', 'EVALUATION.md') else [])
                    # The target is >= 90 % unchanged; the required replacements alone change up to
                    # 9 of ~60 sentences of AGENT_INSTRUCTIONS.md (about 85 %), so the floor here is 80 %.
                    self.assertGreaterEqual(1 - len(changed) / len(orig), 0.80)

    def test_original_md_without_old_statements_not_overridden(self):
        for tid in TIDS:
            for p in public_dir(tid).glob('*.md'):
                if not (OVERRIDES / tid / p.name).exists():
                    self.assertIsNone(re.search(r'6000 s|Reminders every|[Hh]ost submit|without accepted explicit submit|'
                                                r'ends development|budget\.json \(default|submit early|No valid explicit submission|'
                                                r'Successful submission freezes', p.read_text()), p)

    def test_replay_service_limit_in_the_text_is_the_enforced_one(self):
        from caesrbench.agentpod import evaluate_c3_replay
        from caesrbench.agentpod.tasks_c3 import C3Task
        stated = {}
        for tid in TIDS:
            limit = C3Task(task_id=tid).replay_seconds
            self.assertEqual(limit, {'D8.1': 7100, 'D8.4': 2000}.get(tid, evaluate_c3_replay.REPLAY_SECONDS))
            budget = json.loads((OVERRIDES / tid / 'budget.json').read_text())
            self.assertEqual(budget['final_evaluation_seconds'], limit)
            # the frozen contract keeps the original 1200 s
            self.assertEqual(json.loads((public_dir(tid) / 'contract.json').read_text())['final_evaluation_seconds'], 1200)
            for p in sorted(public_dir(tid).glob('*.md')):  # the Markdown the agent gets: override, else original
                eff = OVERRIDES / tid / p.name
                text = (eff if eff.exists() else p).read_text()
                self.assertNotIn('6000 s', text, f'{tid}/{p.name}')
                for m in SERVICE_LIMIT.finditer(text):
                    stated.setdefault(tid, []).append(int(m.group(1) or m.group(2)))
                    self.assertEqual(int(m.group(1) or m.group(2)), limit, f'{tid}/{p.name}: {m.group(0)}')
                # the note on contract.json: only in EVALUATION.md of the two tasks with another limit
                self.assertEqual(CONTRACT_NOTE in text, p.name == 'EVALUATION.md' and limit != 1200, f'{tid}/{p.name}')
        # every place that states the replay limit (AGENT_INSTRUCTIONS, EVALUATION, INTERFACE in name order)
        self.assertEqual(stated['D8.1'], [7100, 7100, 7100])
        self.assertEqual(stated['D8.4'], [2000, 2000])
        for tid in ('D8.2', 'D8.3', 'D8.5'):
            self.assertTrue(stated[tid] and set(stated[tid]) == {1200}, tid)

    def test_budget(self):
        for tid in TIDS:
            with self.subTest(tid):
                raw = (OVERRIDES / tid / 'budget.json').read_bytes()
                new, old = json.loads(raw), json.loads((public_dir(tid) / 'budget.json').read_text())
                self.assertEqual(json.dumps(new, sort_keys=True, separators=(',', ':')).encode() + b'\n', raw)
                self.assertNotIn('reminder_elapsed_seconds', new['harbor_execution'])
                self.assertEqual(new['harbor_execution'].pop('reminder_remaining_seconds'), [600])
                old['harbor_execution'].pop('reminder_elapsed_seconds')
                # D8.1 and D8.4: the replay limit keys state the task's replay_seconds
                from caesrbench.agentpod.tasks_c3 import C3Task
                limit = C3Task(task_id=tid).replay_seconds
                for keys in REPLAY_KEYS:
                    n, o = new, old
                    for k in keys[:-1]:
                        n, o = n[k], o[k]
                    self.assertEqual(o[keys[-1]], 1200)
                    self.assertEqual(n[keys[-1]], limit)
                    if limit != 1200:
                        n[keys[-1]] = 1200
                self.assertEqual(new, old)


class D84QualificationTextTests(unittest.TestCase):
    """D8.4: the agent's scene.json has no ``qualification_pending`` key and EVALUATION.md no longer says that
    qualification must still verify the hook-clearance margin; everything else is the frozen text."""
    SCENE = OVERRIDES / 'D8.4' / 'scene.json'

    def test_no_pending_qualification_statement(self):
        self.assertNotIn('qualification', self.SCENE.read_text())
        self.assertNotIn('qualification_pending', json.loads(self.SCENE.read_text()))
        text = (OVERRIDES / 'D8.4' / 'EVALUATION.md').read_text()
        self.assertNotIn('qualification must', text)
        self.assertIn('This conservative condition cannot mistake an unloaded pin still enclosed by the hook for '
                      'detachment.', text)

    def test_delivered_as_public_override(self):
        self.assertEqual(d8.public_overrides('D8.4', Path('rpc'))['scene.json'], self.SCENE)

    @unittest.skipUnless(HAVE_REC, 'prepared D8 packages not on this host')
    def test_scene_equals_frozen_original_without_the_key(self):
        raw = (public_dir('D8.4') / 'scene.json').read_text()
        frozen = json.loads(raw)
        self.assertEqual(frozen.pop('qualification_pending'),
                         ['complete reference trajectory and independent replay',
                          'full-trajectory performance and maximum-length service cost',
                          'new-version agent validation'])
        text = self.SCENE.read_text()
        self.assertEqual(json.loads(text), frozen)
        self.assertEqual(text, json.dumps(frozen, indent=2, ensure_ascii=False) + '\n')
        self.assertEqual(raw, json.dumps(json.loads(raw), indent=2, ensure_ascii=False) + '\n')
        self.assertEqual(len(raw.splitlines()) - len(text.splitlines()), 5)

    @unittest.skipUnless(HAVE_REC, 'prepared D8 packages not on this host')
    def test_the_removed_sentence_is_the_frozen_one(self):
        self.assertIn(QUALIFICATION_SENTENCE, (public_dir('D8.4') / 'EVALUATION.md').read_text())


class D85CandidateKeyTests(unittest.TestCase):
    """D8.5: the complete task was shown reachable (a legal 900-action sequence, all six
    checkpoints, replayed twice locally and once in a cluster replay Pod with identical trace hashes), so
    the agent's scene.json no longer labels the goal bounds and two thresholds as candidates: the keys
    ``building.goal.bounds_candidate_m`` and ``candidate_parameters`` are named ``bounds_m`` and
    ``parameters``; every value and everything else is the frozen text."""
    SCENE = OVERRIDES / 'D8.5' / 'scene.json'

    def test_no_candidate_label(self):
        text = self.SCENE.read_text()
        self.assertNotIn('candidate', text)
        scene = json.loads(text)
        self.assertEqual(scene['building']['goal']['bounds_m'], [2.7, 3.7, -1.0, 1.0])
        self.assertEqual(scene['parameters'], {'open_angle_deg': 30, 'torso_speed_m_s': 0.02})

    def test_delivered_as_public_override(self):
        self.assertEqual(d8.public_overrides('D8.5', Path('rpc'))['scene.json'], self.SCENE)

    @unittest.skipUnless(HAVE_REC, 'prepared D8 packages not on this host')
    def test_scene_equals_frozen_original_with_two_keys_renamed(self):
        raw = (public_dir('D8.5') / 'scene.json').read_text()
        self.assertEqual(raw.count('candidate'), 2)
        self.assertEqual(self.SCENE.read_text(),
                         raw.replace('"bounds_candidate_m": [', '"bounds_m": [')
                            .replace('"candidate_parameters": {', '"parameters": {'))
        # nothing the agent gets refers to the old key names
        for p in sorted(public_dir('D8.5').iterdir()):
            if p.name != 'scene.json' and p.suffix in ('.md', '.json', '.py') and p.stat().st_size < 4_000_000:
                eff = OVERRIDES / 'D8.5' / p.name
                text = (eff if eff.exists() else p).read_text()
                self.assertNotIn('bounds_candidate_m', text, p.name)
                self.assertNotIn('candidate_parameters', text, p.name)


class DoorwayRuleTextTests(unittest.TestCase):
    """D8.5: the crossing rule itself is unchanged (it equals the
    published ex/ey formulas); EVALUATION.md now says that it applies to the whole chassis extent from the first
    overlap with the wall slab, so a crossing corrected while entering can be void."""

    def test_d85_states_the_whole_chassis_condition(self):
        paragraphs = (OVERRIDES / 'D8.5' / 'EVALUATION.md').read_text().split('\n\n')
        at = [i for i, par in enumerate(paragraphs) if 'the swept crossing must stay inside the doorway' in par]
        self.assertEqual(len(at), 1)
        added = paragraphs[at[0] + 1]
        self.assertTrue(added.startswith('The doorway condition applies to the whole chassis, not only to the part '
                                         'inside the wall:'), added)
        for piece in ('from the first instant any part of the chassis x-extent [x−ex, x+ex] overlaps a wall slab',
                      'the whole chassis y-extent [y−ey, y+ey] (ex and ey as defined below) must lie within the opening',
                      'including the part of the chassis that is still outside the slab',
                      'Align the chassis before entering',
                      'A voided crossing can be attempted again only after the entire chassis is upstream'):
            self.assertIn(piece, added)
        # the formulas the sentence points to are still stated below it
        rest = '\n\n'.join(paragraphs[at[0] + 2:])
        self.assertIn('ex=0.36|cos ψ|+0.30|sin ψ| and ey=0.36|sin ψ|+0.30|cos ψ|', rest)
        self.assertIn('inclusive at y=±0.5 m', rest)

    def test_only_d85_has_it(self):
        for tid in TIDS:
            if tid != 'D8.5' and (OVERRIDES / tid / 'EVALUATION.md').exists():
                self.assertNotIn('The doorway condition applies', (OVERRIDES / tid / 'EVALUATION.md').read_text())


class PublicCheckSourceTests(unittest.TestCase):
    def test_standalone(self):
        tree = ast.parse(PUBLIC_CHECK.read_text())
        mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertEqual(mods, {'importlib.util', 'json', 'sys', 'pathlib'})

    def test_fake_script(self):
        script = json.loads(FAKE_SCRIPT.read_text())
        self.assertEqual(script['exit_code'], 0)
        ops = [s['op'] for s in script['steps']]
        # rejected, accepted, changed and accepted again, then caesrbench-finish ends the session
        self.assertEqual(ops.count('submit'), 3)
        self.assertEqual(ops[-2:], ['submit', 'finish'])
        self.assertTrue(set(ops) <= {'message', 'run', 'write', 'submit', 'finish'})
        cmds = ' '.join(s.get('cmd', '') for s in script['steps'])
        for name in re.findall(r'/opt/caesrbench/cli/fake/([\w.]+)', cmds):
            self.assertTrue((TASKS_DIR / name).is_file(), name)
        public = set(re.findall(r'/public/([\w.]+)', cmds))
        self.assertTrue(public)
        for tid in TIDS:
            if not HAVE_REC:
                break
            for name in public:
                self.assertTrue((OVERRIDES / tid / name).is_file() or (public_dir(tid) / name).is_file()
                                or name in ('public_check.py', 'c3_rpc.py'), (tid, name))
        demo = (TASKS_DIR / 'c3_fake_demo.py').read_text()
        compile(demo, 'c3_fake_demo.py', 'exec')
        self.assertNotIn('caesrbench', [n.split('.')[0] for n in re.findall(r'^\s*(?:from|import) ([\w.]+)', demo, re.M)])

    def test_fake_deadline_script(self):
        """a valid submission is built but never submitted (the deadline auto-submits
        it); observe polling until the deadline; no finish."""
        script = json.loads((TASKS_DIR / 'c3_fake_d8_deadline.json').read_text())
        ops = [s['op'] for s in script['steps']]
        self.assertNotIn('submit', ops)
        self.assertNotIn('finish', ops)
        self.assertEqual(ops[-1], 'hang')
        cmds = [s.get('cmd', '') for s in script['steps']]
        self.assertIn('c3_fake_demo.py', ' '.join(cmds))
        self.assertTrue(cmds[-2].endswith('c3_fake_deadline_poll.py d8'))
        for name in re.findall(r'/opt/caesrbench/cli/fake/([\w.]+)', ' '.join(cmds)):
            self.assertTrue((TASKS_DIR / name).is_file(), name)
        poll = (TASKS_DIR / 'c3_fake_deadline_poll.py').read_text()
        compile(poll, 'c3_fake_deadline_poll.py', 'exec')
        self.assertNotIn('caesrbench', [n.split('.')[0] for n in re.findall(r'^\s*(?:from|import) ([\w.]+)', poll, re.M)])


@unittest.skipUnless(HAVE_REC, 'prepared D8 packages not on this host')
class PublicCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pc = load_public_check()
        cls.tmp = Path(tempfile.mkdtemp(prefix='d8pc-'))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def pub(self, tid):
        return self.pc._load_public(public_dir(tid))

    def check(self, tid, directory):
        try:
            return True, self.pc.check(directory, self.pub(tid))[0]
        except Exception as exc:  # noqa: BLE001 -- as main(): any error is a rejection
            return False, str(exc)

    def test_cli_in_a_public_copy(self):
        """``python3 -I public_check.py DIR`` next to the public files, as in the agent Pod."""
        tid = 'D8.3'
        art = legacy_artifact(tid)
        if art is None:
            self.skipTest('legacy artifacts not on this host')
        pub = self.tmp / 'public'
        pub.mkdir()
        for n in ('task.json', 'interface.json', 'contract.json', 'budget.json', 'c3_interface.py'):
            shutil.copy(public_dir(tid) / n, pub / n)
        shutil.copy(PUBLIC_CHECK, pub / 'public_check.py')
        p = subprocess.run([sys.executable, '-I', str(pub / 'public_check.py'), str(art)], capture_output=True,
                           text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual((out['valid'], out['correctness_evaluated']), (True, False))
        self.assertIn('caesrbench-submit', out['note'])
        p = subprocess.run([sys.executable, '-I', str(pub / 'public_check.py'), str(self.tmp / 'nope')],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)['valid'], False)

    def test_legacy_and_broken(self):
        for tid in TIDS:
            art = legacy_artifact(tid)
            if art is None:
                self.skipTest('legacy artifacts not on this host')
            real = real_validate(tid, art)
            self.assertTrue(real.valid, real.reasons)
            plan = json.loads((art / 'actions.json').read_text())
            real_rows = len(plan['actions'])
            ok, rows = self.check(tid, art)
            self.assertEqual((ok, rows), (True, real_rows), tid)
            cap = self.pub(tid)['max_rows']
            spec = self.pub(tid)['spec']
            # an exact-cap submission is still valid for both
            for name, mutate in self.variants(plan, cap, spec).items():
                with self.subTest(tid=tid, variant=name):
                    d = self.tmp / f'{tid}-{name}'
                    shutil.copytree(art, d)
                    mutate(d)
                    real = real_validate(tid, d)
                    ok, why = self.check(tid, d)
                    expected = name.startswith('ok_')
                    self.assertEqual(real.valid, expected, real.reasons)
                    self.assertEqual(ok, expected, why)
                    shutil.rmtree(d)

    def test_d81_stricter_plan_rules(self):
        """D8.1's own validator rejects what the shared D8.2-D8.5 one tolerates; public_check follows each."""
        art1, art3 = legacy_artifact('D8.1'), legacy_artifact('D8.3')
        if art1 is None or art3 is None:
            self.skipTest('legacy artifacts not on this host')
        for tid, art in (('D8.1', art1), ('D8.3', art3)):
            text = (art / 'actions.json').read_text()
            plan = json.loads(text)
            body = json.dumps(plan)
            dt = json.dumps(plan['control_dt_s'])
            cases = {
                'extra_plan_key': json.dumps(dict(plan, note='x')),
                'duplicate_key': '{"control_dt_s": %s, ' % dt + body[1:],
                'trailing_data': body + ' {}',
            }
            strict = {'extra_plan_key': True, 'duplicate_key': True, 'trailing_data': True}
            lenient = {'extra_plan_key': False, 'duplicate_key': False, 'trailing_data': True}
            want_reject = strict if tid == 'D8.1' else lenient
            for name, content in cases.items():
                with self.subTest(tid=tid, case=name):
                    d = self.tmp / f'strict-{tid}-{name}'
                    shutil.copytree(art, d)
                    (d / 'actions.json').write_text(content)
                    real = real_validate(tid, d)
                    ok, why = self.check(tid, d)
                    self.assertEqual(real.valid, not want_reject[name], real.reasons)
                    self.assertEqual(ok, not want_reject[name], why)
                    shutil.rmtree(d)

    @staticmethod
    def variants(plan, cap, spec):
        def write_plan(**change):
            def f(d):
                p = dict(plan, **change)
                (d / 'actions.json').write_text(json.dumps(p))
            return f

        def meta(**change):
            def f(d):
                m = json.loads((d / 'submission.json').read_text())
                m.update(change)
                (d / 'submission.json').write_text(json.dumps(m))
            return f

        rows = plan['actions']
        cols = list(plan['columns'])
        hi = spec.actions[0].high[0]
        return {
            'missing_actions': lambda d: (d / 'actions.json').unlink(),
            'wrong_profile': meta(profile='d80-nothing'),
            'wrong_schema_version': meta(schema_version='c3-plan-v1'),
            'column_renamed': write_plan(columns=['renamed'] + cols[1:]),
            'row_too_short': write_plan(actions=[rows[0][:-1]] + rows[1:]),
            'nan_cell': write_plan(actions=[[math.nan] + rows[0][1:]] + rows[1:]),
            'string_cell': write_plan(actions=[['0.0'] + rows[0][1:]] + rows[1:]),
            'bool_cell': write_plan(actions=[[True] + rows[0][1:]] + rows[1:]),
            'out_of_bounds': write_plan(actions=[[hi + 1.0] + rows[0][1:]] + rows[1:]),
            'over_cap': write_plan(actions=(rows * (cap // len(rows) + 2))[:cap + 1]),
            'empty_rows': write_plan(actions=[]),
            'wrong_control_dt': write_plan(control_dt_s=plan['control_dt_s'] * 2),
            'oversized_summary': lambda d: (d / 'summary.md').write_bytes(b'x' * 65537),
            'summary_is_dir': lambda d: ((d / 'summary.md').unlink(), (d / 'summary.md').mkdir()),
            'actions_symlink': lambda d: ((d / 'actions.json').rename(d / 'real.json'),
                                          (d / 'actions.json').symlink_to('real.json')),
            'reserved_actions_name': meta(actions='summary.md'),
            'path_actions_name': meta(actions='sub/actions.json'),
            'ok_exact_cap': write_plan(actions=(rows * (cap // len(rows) + 1))[:cap]),
            'ok_no_summary': lambda d: (d / 'summary.md').unlink(),
            'ok_extra_file': lambda d: (d / 'notes.txt').write_text('extra files are ignored'),
            'ok_summary_at_limit': lambda d: (d / 'summary.md').write_bytes(b'x' * 65536),
        }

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
