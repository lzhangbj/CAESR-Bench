"""D9.1-D9.5 development-phase task definitions for the agent-in-Pod harness.

Model-free, no cluster. Parts that need the prepared packages (``REC/prepared/D9``) or the legacy
accepted artifacts are skipped when those are absent. Nothing is imported or executed from REC:
the packaged simulator sources are copied into a temporary directory first.
"""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import fields
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import instruction, sim_pod
from caesrbench.agentpod.tasks import d9, registry
from caesrbench.agentpod.tasks.c3_policy_dev import (CONTRACT_FILE, VALIDATE_POLICY, PolicyC3Task,
                                                     validate_policy)

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / 'src'
TASKS_DIR = REPO / 'src/caesrbench/agentpod/tasks'
OVERRIDES = TASKS_DIR / 'overrides'
PUBLIC_CHECK = TASKS_DIR / 'c3_d9_public_check.py'
FAKE_SCRIPT = TASKS_DIR / 'c3_fake_d9.json'
FAKE_DEMO = TASKS_DIR / 'c3_fake_policy_demo.py'
TIDS = d9.TIDS
PROFILES = {'D9.1': 'd91-inhand-policy', 'D9.2': 'd92-load-passage-policy', 'D9.3': 'd93-docking-policy',
            'D9.4': 'd94-slung-load-policy', 'D9.5': 'd95-absolem-policy'}
LEGACY = site_config.ARCHIVE_ROOT / 'c3_legacy/D9'
LEGACY_RUNS = {'d91-overlay-r2-training-agent-v1': 'D9.1', 'd91-overlay-r5-training-agent-v1': 'D9.1',
               'd92-overlay-r8-training-agent-v1': 'D9.2', 'd93-overlay-r8-training-agent-v1': 'D9.3',
               'd94-overlay-r8-training-agent-v1': 'D9.4', 'd95-overlay-r8-training-agent-v1': 'D9.5'}
HAVE_REC = all((d9.PREPARED[t] / 'package/package/public/task.json').is_file() for t in TIDS)
HAVE_LEGACY = all((LEGACY / r / 'harness/freeze/accepted/artifact').is_dir() for r in LEGACY_RUNS)
PY = sys.executable

FORBIDDEN_MD = re.compile(r'Reminders every|every 20 minutes|20, 40 and 50|3600-second|3600 s|3600 seconds|'
                          r'initial time notice|[Hh]ost submit|[Nn]o automatic submission|there is no automatic|'
                          r'no automatic (best|fallback)|ends development|mailbox|submit early|'
                          r'automatically selected|Time notices|run_status|stop_run|run_policy\(|[Cc]oding tool|'
                          r'`public_check`|policy runner|max_wall_seconds|'
                          # numbers of the originals that differed from what is enforced
                          r'3000 final actions|240 simulation seconds')
FORBIDDEN_INSTR = re.compile(r'Reminders every|20, 40 and 50|6000 s|3600-second|[Hh]ost submit')
# sentences of the originals that had to change
OLD_STATEMENT = re.compile(r'wall-clock budget|wall-time budget|Reminders every|reminders (occur )?every|Time notices|'
                           r'3600|[Ee]xplicitly submit|explicit submit|[Nn]o automatic|automatic submission|'
                           r'ends development|submit early|No valid (explicit )?submission|Invalid submissions may be|'
                           r'Correct failed validation|automatically selected|budget\.json and initial time notice|'
                           r'run_policy|run_status|stop_run|policy runner|max_wall_seconds|'
                           r'manual actions cannot run concurrently|To test from the initial state|^max_steps counts|'
                           r'explain that\s+judgment|3000 final actions|240 simulation seconds|'
                           # only the three hidden cases are scored
                           r'plus three hidden|6 total final|including dev\.|[Aa]ll six|six-case (mean|score)|'
                           r'3 public dev \+ 3 hidden|these three and three|all three hidden')
# D9.5 sentences that had to change: terrain checkpoints become historical
# credit, the D9.5-only fault rule is removed, scoring V5, and all six cases are verified traversable
D95_RULE_STATEMENT = re.compile(r'final one-second window\.|all final 21 control boundaries|No historical checkpoint latch|'
                                r'cannot earn success or efficiency|scoring V4 candidate|not solution-qualified|'
                                r'checkpoint validity and revocation|No new historical terrain credit|'
                                r'still satisfying its final window|no historical credit or extra terminal condition')
# statements that the public cases are scored / the score is a six-case mean
SIX_CASE_SCORING = re.compile(r'plus three hidden|6 total final|3 public dev \+ 3 hidden|(on|uses) all six|'
                              r'All six are|mean of all six|six-case (mean|score)|report six rows|dev/hidden|'
                              r'these three and three|all three development and all three hidden|'
                              r'(maintainer )?group means|including dev\b', re.I)
PUBLIC_NOT_SCORED = 'Those three are for development self-tests only and are not scored'
STATED_HORIZON = re.compile(r'(\d+) (?:actual )?actions \((?:at most )?(\d+) (?:s |simulat\w+ seconds)')
RUN_POLICY = re.compile(r'run_policy|run_status|stop_run|policy runner')
RUN_POLICY_SCRIPT = TASKS_DIR / 'c3_d9_run_policy.py'


def public_dir(tid):
    return d9.PREPARED[tid] / 'package/package/public'


def sentences(text):
    return [s for s in re.split(r'(?<=[.!?])\s+|\n\s*\n', text) if s.strip()]


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    saved, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = saved
    return mod


def contract_for(tid):
    """The run's effective contract (prepared context) or, without REC, a synthetic one of the right shape."""
    if HAVE_REC:
        return PolicyC3Task(task_id=tid, prepared=d9.PREPARED[tid]).context()['effective_contract']
    from caesrbench.tasks.c3_common.effective_contract import EffectiveContract
    value = {f.name: None for f in fields(EffectiveContract)}
    value.update(task_id=tid, profile=PROFILES[tid], mode='policy', content_version='test',
                 protocol_version='c3-runtime-v5', control_dt_s=0.02, physics_dt_s=0.002, batch_max_actions=20,
                 active_stage_seconds=3600, final_max_actions=8000, final_evaluation_seconds=1200,
                 automatic_success_end=False, artifact_kind='policy_program', allow_reset=True,
                 feedback_defaults={}, scoring={}, submission_limits={}, budget={})
    return value


def public_limits(tid):
    if HAVE_REC:
        return load_module(PUBLIC_CHECK, 'wb_d9_pc_limits')._load_public(public_dir(tid))
    return dict(profile=PROFILES[tid], task_id=tid, entries=20000, file_bytes=256 * 1024 ** 2,
                tree_bytes=1024 ** 3)


def real_validate(directory, profile, contract, scratch):
    """``D9PolicyAdapter.validate_submission`` (the repository's original functions)."""
    from caesrbench.tasks.c3_common.effective_contract import ExplicitContractContext
    from caesrbench.tasks.c3_common.policy_runner import validate_manifest
    from caesrbench.tasks.c3_common.wave1_lifecycle import freeze_tree, verify_frozen_tree
    ctx = ExplicitContractContext.from_dict(contract)
    try:
        validate_manifest(directory, profile)
        with tempfile.TemporaryDirectory(dir=scratch) as t:
            freeze_tree(directory, Path(t) / 'f', profile=profile, context=ctx)
            verify_frozen_tree(Path(t) / 'f', profile, require_identity=True, context=ctx)
        return True, ''
    except (ValueError, OSError, UnicodeError) as exc:
        return False, str(exc)


class FakeSim:
    """Stands in for :class:`sim_pod.SimPod` in :func:`validate_policy`: a directory as the Pod's
    filesystem and the host Python with ``pythonpath`` instead of the service runtime."""

    def __init__(self, root: Path, pythonpath: Path):
        self.root, self.pythonpath = Path(root), Path(pythonpath)
        self.calls = []

    def path(self, p: str) -> Path:
        return self.root / p.lstrip('/')

    def upload_tree(self, source, dest, skip=(), timeout=1800, *, slot=None):
        self.calls.append(('upload', dest))
        target = self.path(dest)
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target, symlinks=True,
                        ignore=lambda d, names: [n for n in names if n == '__pycache__'])
        return {}

    def put_private(self, path, data, mode='600'):
        self.calls.append(('put', path))
        self.path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path(path).write_bytes(data)

    def exec(self, argv, *, stdin=None, timeout=120):
        self.calls.append(('exec', argv[0]))
        i = argv.index('-c')
        args = [str(self.path(a)) if a.startswith(sim_pod.PRIVATE) else a for a in argv[i + 2:]]
        self.path(sim_pod.PRIVATE + '/tmp').mkdir(parents=True, exist_ok=True)
        env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'PYTHONPATH': str(self.pythonpath),
               'PYTHONDONTWRITEBYTECODE': '1', 'TMPDIR': str(self.path(sim_pod.PRIVATE + '/tmp')), 'LC_ALL': 'C'}
        return subprocess.run([PY, '-c', argv[i + 1], *args], capture_output=True, env=env, timeout=timeout)


# ---------------------------------------------------------------------------------------------- variants
def _meta(**change):
    def f(d):
        m = json.loads((d / 'submission.json').read_text())
        for k, v in change.items():
            if v is _DELETE:
                m.pop(k, None)
            else:
                m[k] = v
        (d / 'submission.json').write_text(json.dumps(m))
    return f


_DELETE = object()


def variants(tid):
    """name -> (mutation, expected validity); expectation identical for both validators."""
    out = {
        'missing_summary': (lambda d: (d / 'summary.md').unlink(), False),
        'summary_is_dir': (lambda d: ((d / 'summary.md').unlink(), (d / 'summary.md').mkdir()), False),
        'missing_submission_json': (lambda d: (d / 'submission.json').unlink(), False),
        'submission_json_not_object': (lambda d: (d / 'submission.json').write_text('[]'), False),
        'submission_json_invalid': (lambda d: (d / 'submission.json').write_text('{"schema_version": '), False),
        'wrong_schema': (_meta(schema_version='c3-policy-v1'), False),
        'wrong_profile': (_meta(profile='d90-nothing-policy'), False),
        'command_not_list': (_meta(command='python3 /submission/policy.py'), False),
        'command_empty': (_meta(command=[]), False),
        'command_empty_first': (_meta(command=['', '/submission/policy.py']), False),
        'command_non_string': (_meta(command=['python3', 7]), False),
        'command_outside_submission': (_meta(command=['python3', '/work/policy.py']), False),
        'command_dotdot': (_meta(command=['python3', '/submission/../submission/policy.py']), False),
        'command_target_missing': (_meta(command=['python3', '/submission/nope.py']), False),
        'command_target_is_dir': (lambda d: ((d / 'pkg').mkdir(), _meta(command=['python3', '/submission/pkg'])(d)),
                                  False),
        'symlink': (lambda d: (d / 'link.py').symlink_to('policy.py'), False),
        'dangling_symlink': (lambda d: (d / 'gone.py').symlink_to('nowhere.py'), False),
        'hardlink': (lambda d: os.link(d / 'policy.py', d / 'hard.py'), False),
        'reserved_receipt': (lambda d: (d / 'freeze_receipt.json').write_text('{}'), False),
        'backslash_name': (lambda d: (d / 'a\\b.py').write_text('x'), False),
        # sparse: both validators refuse on the size before reading (no 256 MiB written)
        'file_too_big': (lambda d: os.truncate(_touch(d / 'big.bin'), 256 * 1024 ** 2 + 1), False),
        'ok_extra_files': (lambda d: ((d / 'lib').mkdir(), (d / 'lib' / 'util.py').write_text('X = 1\n'),
                                      (d / 'notes.txt').write_text('n')), True),
        'ok_nested_receipt_name': (lambda d: ((d / 'sub').mkdir(), (d / 'sub' / 'freeze_receipt.json').write_text('{}')),
                                   True),
        'ok_nested_entry': (lambda d: ((d / 'pkg').mkdir(), (d / 'pkg' / 'main.py').write_text('pass\n'),
                                       _meta(command=['python3', '-u', '/submission/pkg/main.py'])(d)), True),
    }
    if tid == 'D9.2':
        out.update({
            'd92_observation_not_object': (_meta(observation=[]), False),
            'd92_observation_unknown_key': (_meta(observation={'cameras': ['head_left'], 'fps': 5}), False),
            'd92_observation_period_zero': (_meta(observation={'camera_every_ticks': 0}), False),
            'd92_observation_period_bool': (_meta(observation={'camera_every_ticks': True}), False),
            'd92_observation_bad_camera': (_meta(observation={'cameras': ['nose']}), False),
            'd92_observation_duplicate_camera': (_meta(observation={'cameras': ['head_left', 'head_left']}), False),
            'ok_d92_observation_absent': (_meta(observation=_DELETE), True),
            'ok_d92_observation_empty_cameras': (_meta(observation={'camera_every_ticks': 3000, 'cameras': []}), True),
        })
    else:   # only D9.2 has observation options; the original ignores the field elsewhere
        out['ok_observation_ignored'] = (_meta(observation={'camera_every_ticks': 0}), True)
    return out


def _touch(p):
    p.write_bytes(b'')
    return p


# ---------------------------------------------------------------------------------------------- tests
class StaticTests(unittest.TestCase):
    def test_registry_and_lazy_evaluation(self):
        self.assertEqual(sorted(d9.TASKS), list(TIDS))
        tree = ast.parse((TASKS_DIR / 'd9.py').read_text())
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        self.assertFalse([n for n in top if 'c3_policy_eval' in ast.dump(n)])
        ev = d9.LazyPolicyEvaluation('D9.1', Path('/nonexistent'))
        self.assertTrue(asyncio.iscoroutinefunction(ev.evaluate))

    def test_public_check_standalone(self):
        tree = ast.parse(PUBLIC_CHECK.read_text())
        mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        mods |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertEqual(mods, {'json', 'os', 'stat', 'sys', 'pathlib'})

    def test_fake_deadline_script(self):
        """one accepted submission, then observe polling until the deadline; no finish."""
        script = json.loads((TASKS_DIR / 'c3_fake_d9_deadline.json').read_text())
        ops = [s['op'] for s in script['steps']]
        self.assertEqual(ops.count('submit'), 1)
        self.assertNotIn('finish', ops)
        self.assertEqual(ops[-1], 'hang')
        cmds = [s.get('cmd', '') for s in script['steps']]
        self.assertLess(ops.index('run', ops.index('message') + 2), ops.index('submit'))
        self.assertTrue(cmds[-2].endswith('c3_fake_deadline_poll.py d9'))
        for name in re.findall(r'/opt/caesrbench/cli/fake/([\w.]+)', ' '.join(cmds)):
            self.assertTrue((TASKS_DIR / name).is_file(), name)

    def test_poll_server_remaining(self):
        import importlib.util as iu
        spec = iu.spec_from_file_location('c3_fake_deadline_poll', TASKS_DIR / 'c3_fake_deadline_poll.py')
        mod = iu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.server_remaining({'observation': {'budget': {'remaining_seconds': 3.5}}}), 3.5)
        self.assertIsNone(mod.server_remaining({'observation': None}))
        self.assertIsNone(mod.server_remaining({'ok': False}))

    def test_fake_script(self):
        script = json.loads(FAKE_SCRIPT.read_text())
        self.assertEqual(script['exit_code'], 0)
        ops = [s['op'] for s in script['steps']]
        self.assertEqual(ops.count('submit'), 3)
        self.assertEqual(ops[-1], 'finish')
        self.assertTrue(all(s.get('stop_if_accepted') is False for s in script['steps'] if s['op'] == 'submit'))
        self.assertTrue(set(ops) <= {'message', 'run', 'write', 'submit', 'finish'})
        self.assertIn('run_policy.py', FAKE_DEMO.read_text())
        first = ops.index('submit')
        self.assertEqual([s for s in script['steps'][:first] if s['op'] == 'write'][-1]['text'], '{}')
        cmds = ' '.join(s.get('cmd', '') for s in script['steps'])
        for name in re.findall(r'/opt/caesrbench/cli/fake/([\w.]+)', cmds):
            self.assertTrue((TASKS_DIR / name).is_file(), name)
        demo = FAKE_DEMO.read_text()
        compile(demo, FAKE_DEMO.name, 'exec')
        self.assertNotIn('caesrbench', [n.split('.')[0] for n in re.findall(r'^\s*(?:from|import) ([\w.]+)', demo, re.M)])

    def test_fake_demo_builds_a_valid_submission_from_templates(self):
        demo = load_module(FAKE_DEMO, 'wb_d9_fake_demo')
        self.assertEqual(demo.example_action_fields("print(client.action(**{'a': [1.0, 2], 'b': [0]}))"),
                         {'a': [1.0, 2], 'b': [0]})
        self.assertIsNone(demo.example_action_fields('print(1)'))


@unittest.skipUnless(HAVE_REC, 'prepared D9 packages not on this host')
class RegistryTests(unittest.TestCase):
    def test_specs(self):
        for tid in TIDS:
            with self.subTest(tid):
                before = 'caesrbench.agentpod.tasks.c3_policy_eval' in sys.modules
                spec = registry.get_task(tid)
                self.assertEqual('caesrbench.agentpod.tasks.c3_policy_eval' in sys.modules, before)
                self.assertEqual(spec.task_id, tid)
                self.assertIsInstance(spec.evaluation, d9.LazyPolicyEvaluation)
                self.assertEqual((spec.evaluation.task_id, Path(spec.evaluation.prepared)), (tid, d9.PREPARED[tid]))
                pub = [m for m in spec.materials if m.target == '/public'][0]
                self.assertEqual(Path(pub.sources[0].path), public_dir(tid))
                for name in ('c3_rpc.py', 'TASK.md', 'AGENT_INSTRUCTIONS.md', 'INTERFACE.md', 'budget.json',
                             'public_check.py', 'run_policy.py'):
                    self.assertIn(name, pub.overrides)
                self.assertEqual(pub.overrides['public_check.py'], PUBLIC_CHECK)
                self.assertEqual(pub.overrides['run_policy.py'], RUN_POLICY_SCRIPT)
                self.assertEqual(spec.instruction_paths, [OVERRIDES / tid / 'TASK.md',
                                                          OVERRIDES / tid / 'AGENT_INSTRUCTIONS.md'])
                chk = spec.check()
                self.assertTrue(chk['ok'], chk['problems'])
                self.assertIsNone(chk['overrides']['/public']['public_check.py']['base_sha256'])
                self.assertEqual(spec.dev_resources.gpu, 1)
                self.assertIn('c3-d9dev', spec.notes)

    def test_instruction(self):
        for tid in TIDS:
            with self.subTest(tid):
                text = instruction.instruction_for(registry.get_task(tid), 1200, 600)
                for s in ('caesrbench-submit', 'caesrbench-finish', 'public_check.py', 'reset(case=...)',
                          'policy program', '/public/run_policy.py'):
                    self.assertIn(s, text)
                self.assertIsNone(FORBIDDEN_INSTR.search(text))
                self.assertNotIn('ends development', text.split(instruction.TASK_HEADER, 1)[1])

    def test_missing_override_text_is_an_error(self):
        with self.assertRaises(FileNotFoundError):
            d9.instruction_paths('D9.9')


@unittest.skipUnless(HAVE_REC, 'prepared D9 packages not on this host')
class ConfigTests(unittest.TestCase):
    ROLES = {r: dict(role=r, uid=r + '-uid', workload_uid='pod/' + r + '-uid', worker=r + '-pod',
                     workspace_id=r + '-ws') for r in ('agent', 'simulator')}

    def test_bridge_server_front(self):
        from caesrbench.tasks.c3_common.harbor_bridge import POLICY_SCHEMA, TASK_SCHEMA
        for tid in TIDS:
            with self.subTest(tid):
                task = PolicyC3Task.development_budget(task_id=tid, prepared=d9.PREPARED[tid])
                self.assertEqual(task.case_id, 'dev_1')
                self.assertEqual(task.package, d9.PREPARED[tid] / 'package/package')
                ctx = task.context()
                self.assertEqual(ctx['profile'], PROFILES[tid])
                bridge = task.bridge_config(ctx, session_id='s' * 32, request_sha256='a' * 64, roles=self.ROLES)
                self.assertEqual(bridge['schema'], POLICY_SCHEMA if tid == 'D9.1' else TASK_SCHEMA)
                self.assertEqual((bridge['session_mode'], bridge['case_id'], bridge['active_seconds']),
                                 ('development', 'dev_1', 3600))
                feedback = json.loads((public_dir(tid) / 'feedback.json').read_text())
                self.assertEqual(task.feedback_config(), feedback)
                server = task.server_config(ctx, bridge)
                self.assertEqual((server['stage'], server['seconds']), ('development', 3600))
                self.assertEqual(server['feedback_config'], feedback)
                self.assertEqual(server['startup']['representative_case'], 'dev_1')
                self.assertEqual((server['startup']['task_id'], server['startup']['profile']), (tid, PROFILES[tid]))
                front = task.front_config(ctx, session_id='s' * 32, public_token='p' * 64, control_token='c' * 64)
                self.assertEqual(front['feedback_config'], feedback)
                self.assertTrue(front['shared_d9'])

    def test_feedback_mismatch_is_an_error(self):
        task = PolicyC3Task(task_id='D9.3', prepared=d9.PREPARED['D9.3'])
        real = task.context

        def ctx():
            value = real()
            value['effective_contract'] = dict(value['effective_contract'],
                                               feedback_defaults={'task_success': False})
            return value
        task.context = ctx
        with self.assertRaisesRegex(ValueError, 'feedback_defaults'):
            task.feedback_config()


@unittest.skipUnless(HAVE_REC, 'prepared D9 packages not on this host')
class TextOverrideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.changes = json.loads((REPO / '.cache/harbor/agentpod/c3-d9dev/changes_d9.json').read_text()) \
            if (REPO / '.cache/harbor/agentpod/c3-d9dev/changes_d9.json').is_file() else None

    def test_markdown(self):
        for tid in TIDS:
            mds = sorted((OVERRIDES / tid).glob('*.md'))
            self.assertTrue({'TASK.md', 'AGENT_INSTRUCTIONS.md', 'INTERFACE.md'} <= {p.name for p in mds})
            self.assertIn('caesrbench-finish', (OVERRIDES / tid / 'AGENT_INSTRUCTIONS.md').read_text())
            for p in mds:
                with self.subTest(f'{tid}/{p.name}'):
                    new = p.read_text()
                    self.assertIsNone(FORBIDDEN_MD.search(new), FORBIDDEN_MD.search(new))
                    orig_text = (public_dir(tid) / p.name).read_text()
                    orig = sentences(orig_text)
                    kept = set(sentences(new))
                    changed = [s for s in orig if s not in kept]
                    self.assertEqual([s for s in changed if not (OLD_STATEMENT.search(s) or (
                        tid == 'D9.5' and D95_RULE_STATEMENT.search(s)))], [])
                    # the old run_policy tool sentences now name the script
                    if RUN_POLICY.search(orig_text):
                        self.assertIn('run_policy.py', new)

    def test_hidden_only_scoring_text(self):
        """no Markdown the agent gets says that the public cases are scored or that
        the score is a six-case mean; every AGENT_INSTRUCTIONS.md says the public three are not scored."""
        for tid in TIDS:
            ai = (OVERRIDES / tid / 'AGENT_INSTRUCTIONS.md').read_text()
            self.assertIn(PUBLIC_NOT_SCORED, ai)
            self.assertIn('the final score is the arithmetic mean of three hidden cases, equally weighted', ai)
            self.assertIn('the 3 public dev cases are for development self-tests only and are not scored',
                          (OVERRIDES / tid / 'INTERFACE.md').read_text())
            names = ({p.relative_to(public_dir(tid)).as_posix() for p in public_dir(tid).rglob('*.md')}
                     | {p.relative_to(OVERRIDES / tid).as_posix() for p in (OVERRIDES / tid).rglob('*.md')})
            self.assertIn('EVALUATION.md', names)
            for name in sorted(names):
                eff = OVERRIDES / tid / name
                text = (eff if eff.is_file() else public_dir(tid) / name).read_text()
                with self.subTest(f'{tid}/{name}'):
                    self.assertIsNone(SIX_CASE_SCORING.search(text), SIX_CASE_SCORING.search(text))
                    # the pattern covers every replaced original sentence about the final cases
                    if eff.is_file() and (public_dir(tid) / name).is_file():
                        kept = set(sentences(text))
                        for s in sentences((public_dir(tid) / name).read_text()):
                            if s not in kept and re.search(r'six|hidden', s, re.I):
                                self.assertRegex(s, SIX_CASE_SCORING)
            # each task's EVALUATION.md (now an override for all five) states hidden-only scoring
            self.assertRegex((OVERRIDES / tid / 'EVALUATION.md').read_text(), r'three hidden case')
            self.assertRegex((OVERRIDES / tid / 'EVALUATION.md').read_text(), r'not scored')
            # scene.json (a frozen, program-read file) still describes the earlier six-case rule in
            # ``family.aggregate`` (D9.1-D9.4; D9.4 also ``family.final_case_count``): the text says so
            family = json.loads((public_dir(tid) / 'scene.json').read_text()).get('family') or {}
            ev = (OVERRIDES / tid / 'EVALUATION.md').read_text()
            self.assertEqual('aggregate' in family, tid != 'D9.5')
            self.assertEqual('final_case_count' in family, tid == 'D9.4')
            self.assertEqual('scoring follows this file' in ev, 'aggregate' in family)
            self.assertEqual('`family.aggregate`' in ev, 'aggregate' in family)
            self.assertEqual('`family.final_case_count`' in ev, 'final_case_count' in family)

    def test_original_md_without_old_statements_not_overridden(self):
        for tid in TIDS:
            for p in public_dir(tid).glob('*.md'):
                if not (OVERRIDES / tid / p.name).exists():
                    self.assertIsNone(re.search(r'3000 final actions|240 simulation seconds|'
                                                r'Reminders every|reminders (occur )?every|ends development|'
                                                r'submit early|No valid|[Nn]o automatic submission|3600 s', p.read_text()), p)

    def test_stated_final_horizon_is_the_enforced_one(self):
        """Where the Markdown the agent gets states the final action limit or its simulated duration,
        the numbers are the contract's (``final_max_actions``, times ``control_dt_s``)."""
        for tid in TIDS:
            contract = json.loads((public_dir(tid) / 'contract.json').read_text())
            limit, dt = contract['final_max_actions'], contract['control_dt_s']
            self.assertEqual(json.loads((OVERRIDES / tid / 'budget.json').read_text())['final_case_ticks'], limit)
            horizons = 0
            for p in public_dir(tid).glob('*.md'):
                eff = OVERRIDES / tid / p.name
                text = (eff if eff.exists() else p).read_text()
                for m in re.finditer(r'(\d+) final actions', text):
                    self.assertEqual(int(m.group(1)), limit, f'{tid}/{p.name}: {m.group(0)}')
                for m in STATED_HORIZON.finditer(text):
                    horizons += 1
                    self.assertEqual(int(m.group(1)), limit, f'{tid}/{p.name}: {m.group(0)}')
                    self.assertAlmostEqual(int(m.group(2)), limit * dt, places=6, msg=f'{tid}/{p.name}: {m.group(0)}')
            self.assertGreaterEqual(horizons, 1, tid)

    def test_budget(self):
        for tid in TIDS:
            with self.subTest(tid):
                raw = (OVERRIDES / tid / 'budget.json').read_bytes()
                new, old = json.loads(raw), json.loads((public_dir(tid) / 'budget.json').read_text())
                self.assertEqual(json.dumps(new, sort_keys=True, separators=(',', ':')).encode() + b'\n', raw)
                self.assertNotIn('reminder_elapsed_seconds', new['harbor_execution'])
                self.assertEqual(new['harbor_execution'].pop('reminder_remaining_seconds'), [600])
                old['harbor_execution'].pop('reminder_elapsed_seconds')
                self.assertEqual(new, old)

    def test_change_record(self):
        if self.changes is None:
            self.skipTest('change record not in this checkout')
        # Later edit (no session end before the last 10 minutes): the sentence allowing an
        # early end was removed and the finish sentence now points to the preface.
        finish_old = '`caesrbench-finish` ends the session.'
        finish_new = ('`caesrbench-finish` ends the session (when it may be used is stated in the Finishing '
                      'paragraph at the top of these instructions).')
        for c in self.changes['changes']:
            text = (OVERRIDES / c['file']).read_text()
            self.assertNotIn(c['old'], text)
            if 'end the session early' in c['new']:
                self.assertNotIn('end the session early', text)
                continue
            # Later edit (finish-only rule): the auto-submission sentence no longer lists
            # the ways the session can end.
            self.assertIn(c['new'].replace(finish_old, finish_new).replace(
                'If the session ends (`caesrbench-finish`, your process exits, or the deadline) without',
                'If the session ends without'), text)
        rewritten = {(r['file'], r['old']) for r in self.changes['run_policy_rewrite']}
        for p in self.changes['pending_run_policy']:
            tid, name = p['file'].split('/')
            path = OVERRIDES / tid / name if (OVERRIDES / tid / name).is_file() else public_dir(tid) / name
            if (p['file'], p['text']) in rewritten:
                self.assertNotIn(p['text'], path.read_text())
            else:
                self.assertIn(p['text'], path.read_text())
        for r in self.changes['run_policy_rewrite']:
            self.assertIn(r['new'], (OVERRIDES / r['file']).read_text())
            self.assertRegex(r['new'], r'run_policy\.py|--max-steps')


class PublicCheckTests(unittest.TestCase):
    """public_check.py versus the original functions (manifest + bounded freeze + identity)."""

    @classmethod
    def setUpClass(cls):
        cls.pc = load_module(PUBLIC_CHECK, 'wb_d9_public_check')
        cls.tmp = Path(tempfile.mkdtemp(prefix='d9pc-'))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def check(self, tid, directory):
        try:
            return True, self.pc.check(directory, public_limits(tid))
        except Exception as exc:  # noqa: BLE001 -- as main(): any error is a rejection
            return False, str(exc)

    def artifacts(self):
        if not HAVE_LEGACY:
            self.skipTest('legacy D9 artifacts not on this host')
        return [(run, tid, LEGACY / run / 'harness/freeze/accepted/artifact') for run, tid in LEGACY_RUNS.items()]

    def test_legacy_accepted_and_variants(self):
        for run, tid, art in self.artifacts():
            contract = contract_for(tid)
            ok, why = real_validate(art, PROFILES[tid], contract, self.tmp)
            self.assertTrue(ok, (run, why))
            ok, out = self.check(tid, art)
            self.assertTrue(ok, (run, out))
            self.assertEqual(out[2], PROFILES[tid])
            self.assertEqual(out[0], len([p for p in art.iterdir()]))
            for name, (mutate, expected) in variants(tid).items():
                with self.subTest(run=run, variant=name):
                    d = self.tmp / f'{run}-{name}'
                    shutil.copytree(art, d)
                    mutate(d)
                    real, why = real_validate(d, PROFILES[tid], contract, self.tmp)
                    mine, out = self.check(tid, d)
                    self.assertEqual(real, expected, why)
                    self.assertEqual(mine, expected, out)
                    shutil.rmtree(d)

    def test_cli_in_a_public_copy(self):
        """``python3 -I public_check.py DIR`` next to the public files, as in the agent Pod."""
        run, tid, art = self.artifacts()[2]
        pub = self.tmp / 'public'
        pub.mkdir()
        if HAVE_REC:
            for n in ('task.json', 'contract.json'):
                shutil.copy(public_dir(tid) / n, pub / n)
        else:
            (pub / 'task.json').write_text(json.dumps({'task_id': tid, 'profile': PROFILES[tid]}))
        shutil.copy(PUBLIC_CHECK, pub / 'public_check.py')
        p = subprocess.run([PY, '-I', str(pub / 'public_check.py'), str(art)], capture_output=True, text=True,
                           timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual((out['valid'], out['correctness_evaluated'], out['profile']), (True, False, PROFILES[tid]))
        self.assertIn('caesrbench-submit', out['note'])
        self.assertEqual(set(out), {'valid', 'files', 'bytes', 'profile', 'correctness_evaluated', 'note'})
        p = subprocess.run([PY, '-I', str(pub / 'public_check.py'), str(self.tmp / 'nope')],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)['valid'], False)
        self.assertFalse(list(pub.rglob('__pycache__')))


class ValidatorScriptTests(unittest.TestCase):
    """:func:`validate_policy` (the simulator-side script) with a fake simulator Pod: the repository
    sources (``context=`` keyword) and, when REC is present, a copy of each task's packaged simulator
    sources (which predate that keyword)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='d9val-'))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def packaged_src(self, tid):
        """Copy of the task's packaged simulator sources needed by the validator (never run in place)."""
        dest = self.tmp / f'src-{tid}'
        if dest.exists():
            return dest
        src = d9.PREPARED[tid] / 'runtime/services/development_simulator/src/caesrbench'
        for rel in ('__init__.py', 'tasks/__init__.py', 'tasks/c3_common', 'runtime'):
            s, t = src / rel, dest / 'caesrbench' / rel
            t.parent.mkdir(parents=True, exist_ok=True)
            if s.is_dir():
                shutil.copytree(s, t, ignore=shutil.ignore_patterns('__pycache__'))
            else:
                shutil.copy(s, t)
        if (src / 'tasks/d9_2_load_passage').is_dir():
            (dest / 'caesrbench/tasks/d9_2_load_passage').mkdir()
            for n in ('__init__.py', 'observation_options.py'):
                shutil.copy(src / 'tasks/d9_2_load_passage' / n, dest / 'caesrbench/tasks/d9_2_load_passage' / n)
        return dest

    def run_table(self, tid, art, pythonpath, tag, table=True):
        sim = FakeSim(self.tmp / f'pod-{tag}', pythonpath)
        ctx = {'profile': PROFILES[tid], 'effective_contract': contract_for(tid)}
        ok, reason = validate_policy(sim, art, ctx, 0)
        self.assertTrue(ok, (tag, reason))
        self.assertRegex(reason, r'^%s: policy submission accepted \(\d+ files, \d+ bytes\)$' % PROFILES[tid])
        self.assertIn(('put', CONTRACT_FILE), sim.calls)
        for n, (name, (mutate, expected)) in enumerate(variants(tid).items() if table else (), start=1):
            # the host copy and the upload never carry hard links; a 256 MiB upload copy is not wanted here
            if name in ('hardlink', 'file_too_big'):
                continue
            with self.subTest(tag=tag, variant=name):
                d = self.tmp / f'{tag}-{name}'
                shutil.copytree(art, d)
                mutate(d)
                ok, reason = validate_policy(sim, d, ctx, n)
                self.assertEqual(ok, expected, reason)
                shutil.rmtree(d)
        shutil.rmtree(sim.root)

    def legacy(self):
        if not HAVE_LEGACY:
            self.skipTest('legacy D9 artifacts not on this host')
        return [(run, tid, LEGACY / run / 'harness/freeze/accepted/artifact') for run, tid in LEGACY_RUNS.items()]

    def test_repository_sources(self):
        seen = set()
        for run, tid, art in self.legacy():
            self.run_table(tid, art, SRC, f'repo-{run}', table=tid not in seen)
            seen.add(tid)

    @unittest.skipUnless(HAVE_REC, 'prepared D9 packages not on this host')
    def test_packaged_sources(self):
        seen = set()
        for run, tid, art in self.legacy():
            self.run_table(tid, art, self.packaged_src(tid), f'pkg-{run}', table=tid not in seen)
            seen.add(tid)

    def test_script_failure_is_not_a_verdict(self):
        sim = FakeSim(self.tmp / 'pod-fail', SRC)
        d = self.tmp / 'empty'
        d.mkdir()
        ctx = {'profile': 'd91-inhand-policy', 'effective_contract': {'profile': 'd91-inhand-policy'}}
        with self.assertRaisesRegex(RuntimeError, 'contract'):
            validate_policy(sim, d, ctx, 0)
        self.assertIn('VALIDATE=', VALIDATE_POLICY)


# ---------------------------------------------------------------------------------------------- run_policy.py
STUB_CLIENT = r"""
import json, os
import numpy as np

LOG = os.environ['STUB_LOG']
CAP = 3


def _log(op, fields):
    with open(LOG, 'a') as fh:
        fh.write(json.dumps({'op': op, 'pid': os.getpid(), 'keys': sorted(fields)}) + '\n')


class _Sim:
    def __init__(self):
        self.tick = int(os.environ.get('STUB_START_TICK', '3'))
        self.terminal_at = int(os.environ.get('STUB_TERMINAL', '1000'))
        self.episode, self.case, self.done = 'ep-1', 'dev_1', False

    def obs(self):
        return {'tick': self.tick, 'episode_id': self.episode, 'time_s': self.tick * 0.02,
                'joint': np.arange(3.0) + self.tick,
                'cameras': {'cam': {'tick': self.tick, 'rgb': np.full((2, 2, 3), self.tick % 255, np.uint8)}},
                'feedback': {'terminated': self.done, 'can_continue': not self.done}}

    def result(self):
        return {'tick': self.tick, 'terminated': self.done, 'can_continue': not self.done, 'success': False,
                'case': self.case}

    def call(self, op, **f):
        _log(op, f)
        base = {'time_left_s': 500.0}
        if op.startswith('_'):
            return dict(base, ok=False, error={'code': 'forbidden', 'message': 'Private control operation'})
        if op == 'get_time':
            return dict(base, ok=True, remaining_seconds=500.0)
        if op == 'observe':
            return dict(base, ok=True, observation=self.obs(), case_file={'name': self.case, 'profile': 'stub'})
        if op == 'reset':
            if f.get('case') not in ('dev_1', 'dev_2', 'dev_3'):
                return dict(base, ok=False, error={'code': 'case', 'message': 'Unknown permitted case'})
            self.case, self.tick, self.done, self.episode = f['case'], 0, False, 'ep-' + f['case']
            return dict(base, ok=True, observation=self.obs(), case_file={'name': self.case, 'profile': 'stub'})
        if op == 'end_episode':
            return dict(base, ok=True, terminal=self.result(), observation=self.obs())
        if op in ('step', 'execute'):
            if self.done:
                return dict(base, ok=False, error={'code': 'episode_terminal', 'message': 'stopped'})
            if f.get('episode_id') != self.episode or f.get('expected_tick') != self.tick:
                return dict(base, ok=False, error={'code': 'stale_tick', 'message': 'Episode/tick changed'})
            rows = [f.get('action')] if op == 'step' else f.get('actions')
            if not isinstance(rows, list) or not 1 <= len(rows) <= CAP:
                return dict(base, ok=False, error={'code': 'invalid_action', 'message': 'Expected 1..3 actions'})
            for r in rows:
                if not isinstance(r, dict) or set(r) != {'u'} or not isinstance(r['u'], (int, float)):
                    return dict(base, ok=False, error={'code': 'invalid_action', 'message': 'bad action'})
            n, reason = 0, None
            for r in rows[:f.get('run_remaining', len(rows))]:
                self.tick += 1
                n += 1
                if self.tick >= self.terminal_at:
                    self.done, reason = True, 'fell'
                    break
            if not reason and n < len(rows):
                reason = 'max_steps'
            out = dict(base, ok=True, observation=self.obs(), requested_actions=len(rows), executed_actions=n,
                       stop_reason=reason)
            if self.done:
                out['terminal'] = self.result()
            return out
        return dict(base, ok=False, error={'code': 'operation', 'message': 'Unknown operation'})

    def close(self):
        pass


class Client:
    def __init__(self, *a, **k):
        self.task = {'task_id': 'D9.9', 'profile': 'stub', 'mode': 'policy'}
        self.rpc = _Sim()
"""

POLICY = r"""
import json, os, sys, time, subprocess
MODE = %r
pids = os.environ.get('STUB_PIDS')
if pids:
    kid = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])
    with open(pids, 'a') as fh:
        fh.write('%%d %%d\n' %% (os.getpid(), kid.pid))
acts = 0
for line in sys.stdin:
    msg = json.loads(line)
    op = msg['op']
    if op == 'init':
        assert msg['public_root'] and isinstance(msg['case'], dict)
        out = {'ready': True}
    elif op == 'act':
        rgb = msg['observation']['cameras']['cam']['rgb']
        assert os.path.isfile(rgb['path']) and rgb['shape'] == [2, 2, 3], rgb
        acts += 1
        if MODE == 'stop' and acts > 2:
            out = {'stop': True}
        elif MODE == 'batch':
            out = {'action': [{'u': 0.1}, {'u': 0.2}]}
        elif MODE == 'bigbatch':
            out = {'action': [{'u': 0.1}] * 5}
        elif MODE == 'slow':
            time.sleep(3)
            out = {'action': {'u': 0.0}}
        elif MODE == 'crash':
            sys.stderr.write('policy boom: deliberate crash\n')
            sys.stderr.flush()
            sys.exit(3)
        elif MODE == 'malformed':
            sys.stdout.write('not json\n')
            sys.stdout.flush()
            continue
        elif MODE == 'badaction':
            out = {'action': {'v': 1}}
        else:
            out = {'action': {'u': 0.0}}
    elif op == 'terminal':
        with open(os.environ['STUB_TERMINAL_LOG'], 'a') as fh:
            fh.write(json.dumps({'stop_reason': msg['stop_reason'], 'result': msg['result']}) + '\n')
        out = {'ack': True}
    else:
        break
    sys.stdout.write(json.dumps(out) + '\n')
    sys.stdout.flush()
"""


def _gone(pid):
    try:
        state = Path(f'/proc/{pid}/stat').read_text().rpartition(')')[2].split()[0]
    except OSError:
        return True
    return state in ('Z', 'X')


GONE_WAIT_SECONDS = 10.0


def _gone_within(pid, seconds):
    """True as soon as ``pid`` is gone (or a zombie); False when it is still there after ``seconds``."""
    end = time.monotonic() + seconds
    while True:
        if _gone(pid):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)


class RunPolicyTests(unittest.TestCase):
    """``/public/run_policy.py`` end to end against a stub ``c3_client`` (reply shapes of ``d9_gateway``)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='d9rp-'))
        self.pub = self.tmp / 'public'
        self.pub.mkdir()
        shutil.copy(RUN_POLICY_SCRIPT, self.pub / 'run_policy.py')
        (self.pub / 'c3_client.py').write_text(STUB_CLIENT)
        (self.pub / 'interface.json').write_text(json.dumps({'batch_max_actions': 3}))
        (self.pub / 'budget.json').write_text(json.dumps({'policy_limits': {'init_s': 10, 'callback_s': 1,
                                                                            'lifetime_s': 60}}))
        self.env = dict(os.environ, WB_RUN_POLICY_STATE=str(self.tmp / 'state'), STUB_LOG=str(self.tmp / 'ops.jsonl'),
                        STUB_PIDS=str(self.tmp / 'pids.txt'), STUB_TERMINAL_LOG=str(self.tmp / 'terminal.jsonl'),
                        PYTHONDONTWRITEBYTECODE='1',
                        # the trial launchers exec this host Python instead of
                        # /opt/python/bin/python (absent here); its own stdlib home stands in for /opt/python
                        WB_RUN_POLICY_INTERPRETER=PY, WB_RUN_POLICY_PYTHONHOME=sys.base_prefix)

    def tearDown(self):
        for line in (self.tmp / 'pids.txt').read_text().splitlines() if (self.tmp / 'pids.txt').exists() else []:
            for pid in map(int, line.split()):
                if not _gone(pid):
                    os.kill(pid, 9)
        shutil.rmtree(self.tmp)

    def policy(self, mode, name='sub'):
        d = self.tmp / name
        d.mkdir()
        (d / 'policy.py').write_text(POLICY % mode)
        (d / 'submission.json').write_text(json.dumps({'schema_version': 'c3-policy-v2', 'profile': 'stub',
                                                      'command': ['python3', '/submission/policy.py']}))
        return d

    def cli(self, *args, env=None, timeout=60):
        p = subprocess.run([PY, str(self.pub / 'run_policy.py'), *map(str, args)], capture_output=True, text=True,
                           env=dict(self.env, **(env or {})), timeout=timeout, cwd=str(self.tmp))
        try:
            out = json.loads(p.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            out = {'_stdout': p.stdout, '_stderr': p.stderr}
        return p.returncode, out

    def ops(self):
        return [json.loads(l)['op'] for l in (self.tmp / 'ops.jsonl').read_text().splitlines()]

    def assert_no_policy_left(self):
        """Every process the policy recorded is gone. ``run_policy.py`` ends the policy's process group
        with SIGKILL (``_kill_group``); delivery is asynchronous for processes that are not its children,
        so a killed process can still be listed for a moment after the command has returned (seen once in
        about six full runs on a busy host). Wait for the exit, bounded: a process that was
        never killed is still there after ``GONE_WAIT_SECONDS`` and fails as before."""
        lines = (self.tmp / 'pids.txt').read_text().splitlines()
        self.assertTrue(lines)
        for line in lines:
            for pid in map(int, line.split()):
                self.assertTrue(_gone_within(pid, GONE_WAIT_SECONDS),
                                f'process {pid} left behind (still there after {GONE_WAIT_SECONDS} s)')

    def test_gone_within_waits_for_a_killed_process_and_reports_a_live_one(self):
        """The bounded wait itself: a process killed just now counts as gone once it has exited; one that
        nobody kills is reported after the bound (so a process really left behind still fails)."""
        p = subprocess.Popen([PY, '-c', 'import time; time.sleep(60)'])
        try:
            self.assertFalse(_gone_within(p.pid, 0.3))          # alive: reported, after the bound
            started = time.monotonic()
            p.kill()                                            # asynchronous, as in run_policy._kill_group
            self.assertTrue(_gone_within(p.pid, GONE_WAIT_SECONDS))
            self.assertLess(time.monotonic() - started, GONE_WAIT_SECONDS)
        finally:
            p.kill()
            p.wait(10)
        self.assertTrue(_gone_within(p.pid, 0.0))               # reaped: gone at once

    def test_stop_with_terminal_notification(self):
        rc, out = self.cli('run', self.policy('stop'))
        self.assertEqual(rc, 0, out)
        self.assertEqual(out['status'], 'stopped')
        self.assertEqual((out['start_tick'], out['episode_tick'], out['executed_steps'], out['callbacks']), (3, 5, 2, 3))
        self.assertEqual(out['terminal'], {'tick': 5, 'terminated': False, 'can_continue': True, 'success': False,
                                           'case': 'dev_1'})
        self.assertTrue(out['terminal_notification_delivered'])
        self.assertIsNotNone(out['timing']['init_s'])
        self.assertIn('slowest_callback_s', out['timing'])
        self.assertNotIn('score', json.dumps(out))
        note = json.loads((self.tmp / 'terminal.jsonl').read_text())
        self.assertEqual(note['stop_reason'], 'stopped')
        self.assertFalse([o for o in self.ops() if o.startswith('_')])
        self.assertEqual(set(self.ops()), {'observe', 'step', 'end_episode'})
        self.assert_no_policy_left()

    def test_case_and_batch_and_max_steps(self):
        rc, out = self.cli('run', self.policy('batch'), '--case', 'dev_2', '--max-steps', 5)
        self.assertEqual(out['status'], 'max_steps', out)
        self.assertEqual((out['start_tick'], out['episode_tick'], out['executed_steps']), (0, 5, 5))
        self.assertEqual(out['terminal']['case'], 'dev_2')
        self.assertEqual(self.ops()[:2], ['reset', 'observe'])
        self.assertIn('execute', self.ops())
        self.assert_no_policy_left()

    def test_world_terminal(self):
        rc, out = self.cli('run', self.policy('forever'), env={'STUB_TERMINAL': '6'})
        self.assertEqual(out['status'], 'world_terminal', out)
        self.assertEqual(out['terminal']['tick'], 6)
        self.assertTrue(out['terminal']['terminated'])
        self.assert_no_policy_left()

    def test_faults(self):
        cases = {'slow': 'policy_timeout', 'crash': 'policy_crash', 'malformed': 'policy_protocol_error',
                 'bigbatch': 'policy_protocol_error', 'badaction': 'policy_protocol_error'}
        for mode, kind in cases.items():
            with self.subTest(mode):
                (self.tmp / 'ops.jsonl').unlink(missing_ok=True)
                rc, out = self.cli('run', self.policy(mode, name='sub-' + mode))
                self.assertEqual(rc, 0, out)
                self.assertEqual((out['status'], out['fault']['kind']), ('policy_fault', kind), out)
                self.assertIsNotNone(out['terminal'])       # end_episode report of where it stands
                self.assertNotIn('terminal_notification_error', out)
                if mode == 'crash':
                    self.assertIn('deliberate crash', out['fault']['stderr'])
                    self.assertEqual(out['fault']['exit_code'], 3)
                self.assert_no_policy_left()

    def test_start_status_stop_and_one_at_a_time(self):
        rc, out = self.cli('start', self.policy('forever'))
        self.assertEqual((rc, out['started']), (0, True), out)
        rc, again = self.cli('start', self.policy('forever', name='other'))
        self.assertEqual((rc, again.get('refused')), (1, True), again)
        rc, again = self.cli('run', self.tmp / 'other')
        self.assertEqual((rc, again.get('refused')), (1, True), again)
        for _ in range(100):
            rc, st = self.cli('status')
            if st.get('steps', 0) >= 3:
                break
            time.sleep(0.1)
        self.assertEqual(st['state'], 'running', st)
        self.assertGreaterEqual(st['steps'], 3)
        rc, st = self.cli('stop')
        self.assertEqual(st['state'], 'finished', st)
        self.assertEqual(st['result']['status'], 'user_stop')
        self.assertTrue(st['result']['terminal_notification_delivered'])
        self.assertEqual(json.loads((self.tmp / 'terminal.jsonl').read_text())['stop_reason'], 'user_stop')
        rc, st = self.cli('status')
        self.assertEqual(st['state'], 'finished')
        self.assert_no_policy_left()
        rc, out = self.cli('run', self.tmp / 'other', '--max-steps', 1)    # the lock is free again
        self.assertEqual(out['status'], 'max_steps', out)
        rc, st = self.cli('stop')
        self.assertFalse(st['stopped'])

    def test_bad_arguments(self):
        rc, out = self.cli('run', self.tmp / 'missing')
        self.assertEqual((rc, out.get('refused')), (1, True))
        rc, out = self.cli('run', self.policy('stop'), '--case', 'heldout_1')
        self.assertEqual(out['status'], 'simulator_error', out)
        self.assertFalse((self.tmp / 'pids.txt').exists())      # no policy was started

    def test_script_imports(self):
        tree = ast.parse(RUN_POLICY_SCRIPT.read_text())
        mods = {n.module.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        mods |= {a.name.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertNotIn('caesrbench', mods)
        self.assertTrue(mods <= {'argparse', 'fcntl', 'json', 'os', 'signal', 'subprocess', 'sys', 'time', 'uuid',
                                 'pathlib', 'numpy', 'c3_client'}, mods)
        self.assertNotRegex(RUN_POLICY_SCRIPT.read_text(), r"sim\('__|call\('__")


def _load_run_policy():
    """The script as a module (it puts its own directory first on sys.path; that entry is removed)."""
    before = list(sys.path)
    spec = importlib.util.spec_from_file_location('wb_test_run_policy', RUN_POLICY_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    saved = {k: os.environ.pop(k) for k in ('WB_RUN_POLICY_INTERPRETER', 'WB_RUN_POLICY_PYTHONHOME')
             if k in os.environ}
    try:
        spec.loader.exec_module(mod)
    finally:
        os.environ.update(saved)
        sys.path[:] = before
    return mod


HELPER_IMPORT = 'import wb_helper_mod\nassert wb_helper_mod.VALUE == 1\n'
ENV_DUMP = r"""
import json, os, sys
with open(os.environ['STUB_ENV_DUMP'], 'w') as fh:
    json.dump({'env': dict(os.environ), 'sys_path': sys.path, 'cwd': os.getcwd(), 'executable': sys.executable,
               'dont_write_bytecode': sys.flags.dont_write_bytecode}, fh)
"""


class RunPolicySearchPathTests(unittest.TestCase):
    """a trial gives the policy process the evaluation's module search path
    (``/public/sdk:/public:<trial work dir>:<submission dir>``), not the agent's ``/work``."""
    tearDown = RunPolicyTests.tearDown
    cli = RunPolicyTests.cli
    assert_no_policy_left = RunPolicyTests.assert_no_policy_left

    @classmethod
    def setUpClass(cls):
        cls.rp = _load_run_policy()

    def setUp(self):
        RunPolicyTests.setUp(self)
        # a stand-in for the agent's /work: on the agent's own PYTHONPATH (as in the development
        # container, whose environment has PYTHONPATH=/public:/work) and the CLI's working directory
        self.agent_work = self.tmp / 'agentwork'
        self.agent_work.mkdir()
        self.env.update(PYTHONPATH=f'{self.pub}:{self.agent_work}', PYTHONSTARTUP=str(self.tmp / 'startup.py'),
                        PYTHONUSERBASE=str(self.tmp / 'userbase'), PYTHONNOUSERSITE='1',
                        STUB_ENV_DUMP=str(self.tmp / 'env.json'))

    def candidate(self, name, *, helper_in_submission, mode='stop', command=None):
        d = self.agent_work / name
        d.mkdir(parents=True)
        (d / 'policy.py').write_text(HELPER_IMPORT + ENV_DUMP + POLICY % mode)
        (d / 'submission.json').write_text(json.dumps({'schema_version': 'c3-policy-v2', 'profile': 'stub',
                                                      'command': command or ['python3', '/submission/policy.py']}))
        (self.agent_work / 'wb_helper_mod.py').write_text('VALUE = 1\n')     # always present in "/work"
        if helper_in_submission:
            (d / 'wb_helper_mod.py').write_text('VALUE = 1\n')
        return d

    def cli_full(self, *args):
        return subprocess.run([PY, str(self.pub / 'run_policy.py'), *map(str, args)], capture_output=True,
                              text=True, env=self.env, timeout=60, cwd=str(self.agent_work))

    def result_file(self, out):
        return json.loads((self.tmp / 'state' / 'runs' / out['run_id'] / 'result.json').read_text())

    # ---- generated launcher and environment (defaults of the script, no injection)
    def test_launcher_text(self):
        rp = self.rp
        self.assertEqual((rp.INTERPRETER, rp.PYTHONHOME, rp.LD_LIBRARY_PATH),
                         ('/opt/python/bin/python', '/opt/python', '/opt/lib:/usr/lib/x86_64-linux-gnu:/lib/x86_64-linux-gnu'))
        self.assertEqual(rp.LAUNCHER_NAMES, ('python', 'python3'))
        run_work = Path('/work/.run_policy/runs/R/work')
        for sub in ('/work/submission', '/work/cand2'):
            with self.subTest(sub):
                pp = rp.trial_pythonpath(run_work, Path(sub), public='/public')
                self.assertEqual(pp, ['/public/sdk', '/public', str(run_work), sub])
                self.assertNotIn('/work', pp)
                self.assertEqual(sum(p == '/work/submission' for p in pp), sub == '/work/submission')
                text = rp.launcher_text(pp)
                self.assertEqual(text.splitlines(), [
                    '#!/bin/sh',
                    "export PYTHONHOME='/opt/python'",
                    f"export PYTHONPATH='/public/sdk:/public:{run_work}:{sub}'",
                    "export LD_LIBRARY_PATH='/opt/lib:/usr/lib/x86_64-linux-gnu:/lib/x86_64-linux-gnu'",
                    """exec '/opt/python/bin/python' "$@\""""])
                entries = re.search(r"PYTHONPATH='([^']*)'", text).group(1).split(':')
                self.assertNotIn('/work', entries)
        with self.assertRaises(ValueError):
            rp.trial_pythonpath(run_work, Path('/work/a:b'), public='/public')
        # the generated launchers carry the evaluation launcher's names and mode
        d = self.tmp / 'bin'
        rp.write_launchers(d, ['/public/sdk', '/public', '/w', '/s'])
        self.assertEqual(sorted(p.name for p in d.iterdir()), ['python', 'python3'])
        self.assertTrue(all(os.access(p, os.X_OK) for p in d.iterdir()))

    def test_policy_env(self):
        base = {'PATH': '/opt/caesrbench/bin:/opt/caesrbench/runtime/bin:/usr/bin', 'PYTHONPATH': '/public:/work',
                'PYTHONHOME': '/x', 'PYTHONSTARTUP': '/work/s.py', 'PYTHONUSERBASE': '/work/u', 'PYTHONNOUSERSITE': '1',
                'PYTHONSAFEPATH': '1', 'PYTHONDONTWRITEBYTECODE': '1', 'HOME': '/work/home', 'TMPDIR': '/work/tmp',
                'LANG': 'C.UTF-8', 'OMP_NUM_THREADS': '4', 'LD_LIBRARY_PATH': '/elsewhere'}
        env = self.rp.policy_env(base, bin_dir='/R/bin', pythonpath=['/public/sdk', '/public', '/R/work', '/S'],
                                 home='/R/work/home')
        self.assertEqual(env['PATH'], '/R/bin:/opt/caesrbench/bin:/opt/caesrbench/runtime/bin:/usr/bin')
        self.assertEqual({k: v for k, v in env.items() if k.startswith('PYTHON')},
                         {'PYTHONHOME': '/opt/python', 'PYTHONPATH': '/public/sdk:/public:/R/work:/S',
                          'PYTHONDONTWRITEBYTECODE': '1'})
        self.assertEqual((env['LD_LIBRARY_PATH'], env['HOME'], env['TMPDIR'], env['LANG'], env['OMP_NUM_THREADS']),
                         (self.rp.LD_LIBRARY_PATH, '/R/work/home', '/work/tmp', 'C.UTF-8', '4'))
        self.assertEqual(base['PYTHONPATH'], '/public:/work')        # the caller's mapping is not changed

    # ---- end to end with a real policy process
    def test_helper_in_agent_work_fails_as_in_evaluation(self):
        rc, out = self.cli('run', self.candidate('submission', helper_in_submission=False))
        self.assertEqual(rc, 0, out)
        self.assertEqual((out['status'], out['fault']['kind']), ('policy_fault', 'policy_crash'), out)
        self.assertIn("ModuleNotFoundError: No module named 'wb_helper_mod'", out['fault']['stderr'])
        log = (self.tmp / 'state' / 'runs' / out['run_id'] / 'policy-stderr.log').read_text()
        self.assertIn('ModuleNotFoundError', log)
        stored = self.result_file(out)
        self.assertEqual(stored['status'], 'policy_fault')
        self.assertIn('ModuleNotFoundError', stored['fault']['stderr'])
        run_dir = self.tmp / 'state' / 'runs' / out['run_id']
        pub = self.pub.resolve()
        self.assertEqual(stored['pythonpath'], [str(pub / 'sdk'), str(pub), str(run_dir / 'work'),
                                                str((self.agent_work / 'submission').resolve())])
        self.assertEqual(stored['warnings'], [])

    def test_helper_in_submission_succeeds(self):
        for name in ('submission', 'cand2'):
            with self.subTest(name):
                (self.tmp / 'ops.jsonl').unlink(missing_ok=True)
                d = self.candidate(name, helper_in_submission=True)
                rc, out = self.cli('run', d)
                self.assertEqual((rc, out['status']), (0, 'stopped'), out)
                self.assertTrue(out['terminal_notification_delivered'])
                run_dir = self.tmp / 'state' / 'runs' / out['run_id']
                pub = self.pub.resolve()
                want = [str(pub / 'sdk'), str(pub), str(run_dir / 'work'), str(d.resolve())]
                self.assertEqual(out['pythonpath'], want)
                self.assertEqual(self.result_file(out)['pythonpath'], want)
                dump = json.loads((self.tmp / 'env.json').read_text())
                env = dump['env']
                self.assertEqual(env['PATH'].split(':')[0], str(run_dir / 'bin'))
                self.assertEqual(env['PYTHONPATH'], ':'.join(want))
                self.assertEqual({k for k in env if k.startswith('PYTHON')},
                                 {'PYTHONHOME', 'PYTHONPATH', 'PYTHONDONTWRITEBYTECODE'})
                self.assertEqual(env['HOME'], str(run_dir / 'work' / 'home'))
                self.assertEqual(dump['cwd'], str((run_dir / 'work').resolve()))
                self.assertEqual(dump['dont_write_bytecode'], 1)
                self.assertNotIn(str(self.agent_work), dump['sys_path'])
                self.assertIn(str(d.resolve()), dump['sys_path'])
                self.assertFalse((d / '__pycache__').exists())
                self.assert_no_policy_left()

    def test_agent_python_unchanged(self):
        """The CLI's own environment (the agent's python3) still sees the agent's /work."""
        self.candidate('submission', helper_in_submission=False)
        p = subprocess.run([PY, '-c', 'import wb_helper_mod; print(wb_helper_mod.VALUE)'], capture_output=True,
                           text=True, env=self.env, cwd=str(self.agent_work), timeout=60)
        self.assertEqual(p.stdout.strip(), '1', p.stderr)

    def test_development_launcher_warning(self):
        dev = ['/opt/caesrbench/runtime/bin/python3', '/submission/policy.py']
        d = self.candidate('cand_dev', helper_in_submission=True, command=dev)
        rc, out = self.cli('start', d)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(out['warnings']), 1, out)
        self.assertIn('/opt/caesrbench/runtime', out['warnings'][0])
        self.assertIn('evaluation', out['warnings'][0])
        cfg = json.loads((self.tmp / 'state' / 'runs' / out['run_id'] / 'config.json').read_text())
        self.assertEqual(cfg['warnings'], out['warnings'])
        for _ in range(200):          # /opt/caesrbench/runtime is absent on this host: the worker cannot start it
            rc, st = self.cli('status')
            if st.get('state') != 'running':
                break
            time.sleep(0.05)
        self.assertNotEqual(st.get('state'), 'running', st)
        p = self.cli_full('run', d)
        self.assertIn('run_policy.py WARNING: command names /opt/caesrbench/runtime/', p.stderr)
        # "python3" (and the interpreter's own path, present in both places) give no warning
        for cmd in (['python3', '/submission/policy.py'], ['/opt/python/bin/python', '/submission/policy.py']):
            self.assertEqual(self.rp.command_warnings(cmd), [])
        self.assertTrue(self.rp.command_warnings(['sh', '-c', '/opt/caesrbench/runtime/bin/python /submission/p.py']))
        rc, out = self.cli('run', self.candidate('cand_ok', helper_in_submission=True))
        self.assertEqual((out['status'], out['warnings']), ('stopped', []), out)

# ---- structurally off the cluster: no kubectl on PATH in this module
try:
    from tests import c3_offline
except ImportError:  # run as a plain script from src/tests
    import c3_offline


def setUpModule():
    c3_offline.enter()


def tearDownModule():
    c3_offline.leave()


# ---------------------------------------------------------------------------------------------- submit-time syntax gate
SYNTAX_FAKE_SCRIPT = TASKS_DIR / 'c3_fake_d9_syntax.json'
SYNTAX_FAKE_HELPER = TASKS_DIR / 'c3_fake_d9_syntax.py'
GATE = {'interpreter': '/opt/caesrbench/runtime/bin/python3', 'files': ['**/*.py'], 'warn_files': [],
        'mandatory': True, 'timeout_sec': 120, 'max_files': 20000, 'max_file_bytes': 4 << 20}


class _StubSim:
    """A simulator Pod whose validator always accepts (only the message is under test)."""

    def __init__(self):
        self.calls = []

    def upload_tree(self, source, dest, skip=(), timeout=1800, *, slot=None):
        self.calls.append(('upload', dest))

    def put_private(self, path, data, mode='600'):
        self.calls.append(('put', path))

    def exec(self, argv, *, stdin=None, timeout=120):
        from types import SimpleNamespace
        self.calls.append(('exec', argv[0]))
        return SimpleNamespace(stdout=b'WB_VALIDATE={"ok": true, "files": 3, "bytes": 120}\n', stderr=b'',
                               returncode=0)


class SyntaxGateTests(unittest.TestCase):
    """The submit-time Python syntax gate on D9.1-D9.5."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='d9syn-'))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def sub(self, command, name='s'):
        d = self.tmp / name
        d.mkdir()
        (d / 'submission.json').write_text(json.dumps({'schema_version': 'c3-policy-v2', 'profile': 'p',
                                                       'command': command}))
        return d

    def test_declaration_text(self):
        self.assertEqual(d9.SUBMISSION_PYTHON, {'interpreter': '/opt/caesrbench/runtime/bin/python3',
                                                'files': ['**/*.py']})
        from caesrbench.agentpod.tasks_c3 import PYTHON_WRAPPER, RUNTIME_BIN
        self.assertEqual(d9.SUBMISSION_PYTHON['interpreter'], RUNTIME_BIN + '/python3')
        # the launcher runs the evaluation's interpreter
        self.assertIn('exec /opt/python/bin/python "$@"', PYTHON_WRAPPER)

    @unittest.skipUnless(HAVE_REC, 'prepared D9 packages not on this host')
    def test_specs_declare_the_gate(self):
        from caesrbench.agentpod.run import SpecTask
        for tid in TIDS:
            with self.subTest(tid):
                spec = registry.get_task(tid)
                self.assertEqual(spec.submission_python, GATE)
                self.assertIsNone(spec.submission_check)
                self.assertIs(spec.keep_submission_bytecode, False)
                t = SpecTask(spec, self.tmp)
                self.assertEqual(t.submission_python, GATE)
                self.assertIs(t.keep_submission_bytecode, False)
                # the interpreter is the read-only launcher material written by prepare_materials
                mats = spec.prepare_materials(self.tmp / tid)
                self.assertEqual([m.target for m in mats], ['/opt/caesrbench/runtime/bin'])
                self.assertTrue(os.access(self.tmp / tid / 'rtbin' / 'python3', os.X_OK))

    @unittest.skipUnless(HAVE_REC, 'prepared D9 packages not on this host')
    def test_instruction_has_the_syntax_paragraph(self):
        for tid in TIDS:
            with self.subTest(tid):
                spec = registry.get_task(tid)
                texts = [p.read_text() for p in spec.instruction_paths]
                for fl in (None, 600):
                    text = instruction.instruction_for(spec, 1200, 600, fl)
                    kw = dict(seconds=1200, remind_lead=600, runtime_note=spec.runtime_note, finish_lead=fl)
                    self.assertEqual(text, instruction.build_instruction(texts, syntax_check=True, **kw))
                    self.assertIn(instruction.ACCEPTED_MEANS_SYNTAX, text)
                    self.assertNotIn(instruction.ACCEPTED_MEANS, text)
                    # the only difference from the text without the gate is that sentence
                    self.assertEqual(text.replace(instruction.ACCEPTED_MEANS_SYNTAX, instruction.ACCEPTED_MEANS),
                                     instruction.build_instruction(texts, syntax_check=False, **kw))
                self.assertIn(instruction.SUBMITTING_SYNTAX, instruction.instruction_for(spec, 1200, 600))
                # the C3 preface built by C3Task.instruction (tasks_c3.PREFACE) says the same
                pre = PolicyC3Task(task_id=tid, prepared=d9.PREPARED[tid]).instruction(1200, 600)
                self.assertIn(instruction.SUBMITTING_SYNTAX, pre)
                self.assertIn('`caesrbench-check`', pre)

    def test_entry_note(self):
        note = '; entry /submission/run.sh is not a Python file and was not syntax-checked'
        from caesrbench.agentpod.tasks.c3_policy_dev import entry_note
        cases = [(['python3', '/submission/policy.py'], ''),
                 (['python', '/submission/policy.py'], ''),
                 (['/opt/caesrbench/runtime/bin/python3', '-u', '/submission/pkg/main.py'], ''),
                 (['sh', '/submission/run.sh'], note),
                 (['python3', '/submission/run.sh'], note),
                 (['bash', '/submission/main.py'], '; entry /submission/main.py is not a Python file and was '
                                                    'not syntax-checked'),
                 (['python3.12', '/submission/policy.py'], '; entry /submission/policy.py is not a Python file '
                                                            'and was not syntax-checked'),
                 (['sh', '/submission/a\nb.sh'], '; entry /submission/a b.sh is not a Python file and was not '
                                                 'syntax-checked'),
                 ('python3 /submission/policy.py', ''), ([], ''), ([1, 2], '')]
        for i, (command, want) in enumerate(cases):
            with self.subTest(command=command):
                self.assertEqual(entry_note(self.sub(command, f's{i}')), want)
        self.assertEqual(entry_note(self.tmp / 'missing'), '')
        bad = self.tmp / 'badjson'
        bad.mkdir()
        (bad / 'submission.json').write_text('{"command": ')
        self.assertEqual(entry_note(bad), '')
        (bad / 'submission.json').write_text('[]')
        self.assertEqual(entry_note(bad), '')
        link = self.tmp / 'link'
        link.mkdir()
        (link / 'submission.json').symlink_to(self.sub(['sh', '/submission/run.sh'], 'target') / 'submission.json')
        self.assertEqual(entry_note(link), '')                    # never follows a link

    def test_accept_message(self):
        ctx = {'profile': 'd94-slung-load-policy', 'effective_contract': {'profile': 'd94-slung-load-policy'}}
        base = 'd94-slung-load-policy: policy submission accepted (3 files, 120 bytes)'
        ok, reason = validate_policy(_StubSim(), self.sub(['python3', '/submission/policy.py'], 'py'), ctx, 0)
        self.assertEqual((ok, reason), (True, base))              # Python entry: message unchanged
        ok, reason = validate_policy(_StubSim(), self.sub(['sh', '/submission/run.sh'], 'sh'), ctx, 1)
        self.assertEqual((ok, reason), (True, base + '; entry /submission/run.sh is not a Python file and was '
                                                      'not syntax-checked'))

    def test_rejection_message_has_no_entry_note(self):
        class Rejecting(_StubSim):
            def exec(self, argv, *, stdin=None, timeout=120):
                from types import SimpleNamespace
                return SimpleNamespace(stdout=b'WB_VALIDATE={"ok": false, "reason": "summary.md missing"}\n',
                                       stderr=b'', returncode=0)
        ctx = {'profile': 'p', 'effective_contract': {}}
        self.assertEqual(validate_policy(Rejecting(), self.sub(['sh', '/submission/run.sh']), ctx, 0),
                         (False, 'summary.md missing'))

    def test_fake_script(self):
        script = json.loads(SYNTAX_FAKE_SCRIPT.read_text())
        self.assertEqual(script['exit_code'], 0)
        steps = script['steps']
        ops = [s['op'] for s in steps]
        self.assertTrue(set(ops) <= {'message', 'run', 'submit', 'finish'})
        self.assertEqual(ops.count('submit'), 6)
        self.assertEqual(ops.count('finish'), 1)
        self.assertTrue(all(s.get('stop_if_accepted') is False for s in steps if s['op'] == 'submit'))
        cmds = [s.get('cmd', '') for s in steps]
        self.assertEqual(cmds.count('caesrbench-check'), 4)
        for name in re.findall(r'/opt/caesrbench/cli/fake/([\w.]+)', ' '.join(cmds)):
            self.assertTrue((TASKS_DIR / name).is_file(), name)
        marks = [s['text'] for s in steps if s['op'] == 'message' and s['text'].startswith('===')]
        self.assertEqual([m.split()[1:4] for m in marks],
                         [[k, 'STEP', str(i)] for i in range(1, 7) for k in ('BEGIN', 'END')])
        helper_steps = [c.split()[-1] for c in cmds if 'c3_fake_d9_syntax.py' in c]
        self.assertEqual(helper_steps, ['build', 'break', 'restore', 'bad-helper', 'good-helper', 'drop-bytecode',
                                        'shell-entry', 'python-entry'])
        helper = SYNTAX_FAKE_HELPER.read_text()
        self.assertNotIn('caesrbench', [n.split('.')[0] for n in
                                        re.findall(r'^\s*(?:from|import) ([\w.]+)', helper, re.M)])

    def test_fake_helper_steps(self):
        """The helper's steps on a temporary tree: each produces what the cluster run expects."""
        from caesrbench.agentpod import submit_checks
        from caesrbench.agentpod.tasks.c3_policy_dev import entry_note
        h = load_module(SYNTAX_FAKE_HELPER, 'wb_d9_fake_syntax')
        pub = public_dir('D9.4') if HAVE_REC else self.tmp / 'public'
        if not HAVE_REC:
            pub.mkdir()
            (pub / 'policy_template.py').write_text('"""doc"""\nfrom c3_policy_sdk import serve\n'
                                                    'class Policy:\n    def act(self, o):\n        return None\n')
            (pub / 'c3_policy_sdk.py').write_text('def serve(p):\n    pass\n')
            (pub / 'submission_example.json').write_text('{"schema_version": "c3-policy-v2", "profile": "x"}')
            (pub / 'task.json').write_text('{"profile": "d94-slung-load-policy"}')
        h.PUBLIC, h.SUB, h.KEEP = str(pub), str(self.tmp / 'submission'), str(self.tmp / 'keep')
        sub = Path(h.SUB)

        def bad():
            out = []
            for p in sorted(sub.rglob('*.py')):
                if '__pycache__' in p.parts:
                    continue
                try:
                    compile(p.read_bytes(), str(p), 'exec', dont_inherit=True)
                except SyntaxError as exc:
                    out.append(f'{p.relative_to(sub).as_posix()}:{exc.lineno}: {type(exc).__name__}')
            return out
        h.build()
        self.assertEqual(json.loads((sub / 'submission.json').read_text())['command'], h.PY_ENTRY)
        self.assertEqual(bad(), [])
        self.assertEqual(entry_note(sub), '')
        want = h.break_policy()['expect']
        self.assertEqual(bad(), [want])
        h.restore()
        self.assertEqual(bad(), [])
        want = h.bad_helper()['expect']
        self.assertEqual(bad(), [want])
        h.good_helper()
        self.assertEqual(bad(), [])
        self.assertEqual(sorted(p for p in h.files() if submit_checks.is_bytecode(p)),
                         ['__pycache__/policy.cpython-312.pyc', 'stale.pyc'])
        h.drop_bytecode()
        self.assertFalse([p for p in h.files() if submit_checks.is_bytecode(p)])
        self.assertEqual(entry_note(sub), '')
        expect = h.shell_entry()['expect']
        self.assertEqual(entry_note(sub), '; ' + expect)
        h.python_entry()
        self.assertEqual(entry_note(sub), '')


class C3OfflineGuard(unittest.TestCase):
    def test_no_kubectl_on_path(self):
        import os as _os
        import shutil as _shutil
        self.assertIsNone(_shutil.which('kubectl'))
        self.assertEqual(_os.environ['PATH'], c3_offline.active_dir())


if __name__ == '__main__':
    unittest.main()
