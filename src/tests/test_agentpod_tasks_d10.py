"""D10.1-D10.5 on the agent-in-Pod harness. Model-free, no cluster.

Needs the published C4 releases (``CAESRBENCH_C4_RELEASES`` or the default path); skipped
when they are absent. Legacy comparisons also need ``<archive root>/c4_legacy``.
unittest (this host has no pytest); runs under pytest too. Temporary directories go to TMPDIR.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

# Host rule: temporary files never go to the system temporary directory.
if not os.environ.get('TMPDIR'):
    _tmp = Path(__file__).resolve().parents[2] / '.cache/harbor/agentpod/c4-test-tmp'
    _tmp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(_tmp)

from caesrbench.agentpod.tasks import c4_host, c4_release, d10

TASKS = ('D10.1', 'D10.2', 'D10.3', 'D10.4', 'D10.5')
RELEASES = c4_release.releases_root()
HAVE_RELEASES = all((RELEASES / f'{t}.descriptor.json').is_file() for t in TASKS)
LEGACY_RUNS = {'D10.1': 'f-d101-m1', 'D10.2': 'f-d102-m1', 'D10.3': 'f-d103-m1', 'D10.4': 'f-d104-m1',
               'D10.5': 'f-d105-s1'}


def legacy_run(run: str) -> Path | None:
    p = d10.LEGACY / run / 'trials/c4/verifier/c4/run'
    return p if (p / 'development/accepted.json').is_file() else None


def stage(base: Path, task: str, data: bytes, name: str | None = None) -> Path:
    sub = base / 'submission'
    sub.mkdir(parents=True, exist_ok=True)
    (sub / (name or d10.SUBMISSION_FILES[task])).write_bytes(data)
    return sub


def fake_release(base: Path, task: str, verified: dict, *, bad_sha: bool = False) -> None:
    root = base / task
    root.mkdir(parents=True)
    vdata = json.dumps(verified).encode()
    (root / 'verified.json').write_bytes(vdata)
    meta = {'task_id': task, 'root': str(root), 'verified_sha256': hashlib.sha256(vdata).hexdigest()}
    (root / 'release.json').write_text(json.dumps(meta))
    sha = hashlib.sha256((root / 'release.json').read_bytes()).hexdigest()
    (base / f'{task}.descriptor.json').write_text(json.dumps(
        {'path': str(root / 'release.json'), 'sha256': '0' * 64 if bad_sha else sha}))


@unittest.skipUnless(HAVE_RELEASES, 'C4 D10 releases not present')
class D10Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix='test-d10-')
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def need_legacy(self, run: str) -> Path:
        p = legacy_run(run)
        if p is None:
            self.skipTest(f'legacy run {run} not present')
        return p

    # ----------------------------------------------------------------------- releases
    def test_release_checks(self):
        for t in TASKS:
            r = c4_release.release(t)
            self.assertTrue(r.python.is_file() and r.public.is_dir() and r.private_cases.is_file())
            self.assertEqual(r.static_config['task_id'], t)
            for p in (r.public, r.python_tree, r.cuda, r.private_cases):
                self.assertTrue(p.is_relative_to(r.root))
            m = r.manifest(r.rel(r.public))
            self.assertIn('check_submission.py', m)
            self.assertIn('field_contract.json', m)

    def test_release_rejects_tampering(self):
        real = c4_release.release('D10.1')
        fake_release(self.tmp / 'a', 'D10.1', real.verified(), bad_sha=True)
        with self.assertRaisesRegex(c4_release.ReleaseError, 'descriptor'):
            c4_release.release('D10.1', self.tmp / 'a')
        tampered = {'files': {}, 'static_config': {'task_id': 'D10.2', 'c4_publication': {'task_id': 'D10.2'}}}
        fake_release(self.tmp / 'b', 'D10.1', tampered)
        with self.assertRaisesRegex(c4_release.ReleaseError, 'task_id'):
            c4_release.release('D10.1', self.tmp / 'b')
        fake_release(self.tmp / 'c', 'D10.1', real.verified())      # roots still name the real release
        with self.assertRaisesRegex(c4_release.ReleaseError, 'repository_root'):
            c4_release.release('D10.1', self.tmp / 'c')

    # ----------------------------------------------------------------------- specs
    def test_specs_build_without_private_sources(self):
        for task in TASKS:
            with self.subTest(task=task):
                spec = d10.TASKS[task]()
                rel = c4_release.release(task)
                self.assertEqual({m.target for m in spec.materials},
                                 {'/public', '/opt/python', '/opt/blender', '/opt/caesrbench/cuda-seed'})
                host = self.tmp / task
                generated = spec.prepare_materials(host)
                self.assertEqual({m.target for m in generated},
                                 {'/opt/caesrbench/runtime/lib', '/opt/caesrbench/runtime/bin'})
                for m in [*spec.materials, *generated]:
                    for p in [Path(s.path) for s in m.sources] + [Path(x) for x in m.overrides.values()]:
                        for bad in ('private', 'controller', 'src', 'doc'):
                            self.assertFalse(p.resolve().is_relative_to(rel.root / bad), (m.target, p))
                        self.assertFalse(p.resolve().is_relative_to(d10.LEGACY))
                self.assertEqual(sorted(p.name for p in (host / 'lib').iterdir()), ['libICE.so.6', 'libSM.so.6'])
                for name in ('python', 'python3', 'public-check'):
                    self.assertTrue(os.stat(host / 'bin' / name).st_mode & 0o111)
                self.assertEqual((spec.dev_resources.gpu, spec.dev_resources.materials_size), (1, '8Gi'))
                self.assertTrue(spec.env['PATH'].startswith('/opt/caesrbench/runtime/bin:'))
                self.assertEqual(spec.warmup_argv[-1], task)
                self.assertTrue(spec.warmup_files['c4_d10_warmup.py'].is_file())
                self.assertEqual(spec.instruction_path, d10.OVERRIDES / task / 'TASK.md')
                for rel_path, src in spec.materials[0].overrides.items():
                    self.assertIn(rel_path, d10.OVERRIDE_NAMES + d10.OVERRIDE_SOURCES.get(task, ())
                                  + (d10.PUBLIC_MANIFESTS[task],))
                    self.assertTrue(Path(src).is_file())

    def test_forbidden_material_source_is_refused(self):
        rel = c4_release.release('D10.1')
        with self.assertRaises(AssertionError):
            d10.check_material_sources(rel, [d10.Material.dir(rel.root / 'private', '/x')])

    def test_spec_check_one_task(self):
        spec = d10.TASKS['D10.2']()
        if not Path(spec.instruction_path).is_file():        # TASK.md may be absent
            stand_in = self.tmp / 'TASK.md'
            stand_in.write_text('stand-in\n')
            spec.instruction_path = stand_in
        check = spec.check()
        self.assertTrue(check['ok'], check['problems'][:5])

    def test_launchers_text(self):
        for t in TASKS:
            texts = d10.launchers(t)
            py = texts['python3']
            self.assertEqual(texts['python'], py)
            for line in ('export PYTHONHOME=/opt/python', 'export PYTHONPATH=/public/src:/public/sdk:/public:/work',
                         'export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1',
                         'exec /opt/python/bin/python3.12 "$@"', '/opt/caesrbench/runtime/lib', 'GPU-*',
                         '/work/.cache/wb-gpu-uuid', 'nvidia-smi --query-gpu=uuid --format=csv,noheader'):
                self.assertIn(line, py)
            check = texts['public-check']
            self.assertIn(f'/work/submission/{d10.SUBMISSION_FILES[t]}', check)
            self.assertIn('format only; no correctness feedback', check)
            for name, text in texts.items():
                f = self.tmp / f'{t}-{name}'
                f.write_text(text)
                self.assertEqual(subprocess.run(['sh', '-n', str(f)]).returncode, 0)

    def test_warmup_script_compiles_under_release_python(self):
        rel = c4_release.release('D10.1')
        res = subprocess.run([str(rel.python), '-I', '-B', '-c', 'import sys; compile(sys.stdin.read(), "w", "exec")'],
                             input=d10.WARMUP_SCRIPT.read_text(), text=True, env={}, capture_output=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    # ----------------------------------------------------------------------- validation
    def test_validate_legacy_accepted_and_template(self):
        for task in TASKS:
            with self.subTest(task=task):
                run = self.need_legacy(LEGACY_RUNS[task])
                sub = stage(self.tmp / task / 'ok', task, (run / 'development/accepted.json').read_bytes())
                (sub / 'notes.txt').write_text('ignored')
                self.assertEqual(d10.validate_d10(task, sub), (True, d10.ACCEPTED))
                template = c4_release.release(task).public / 'submission_template.json'
                evidence = self.tmp / task / 'evidence'
                ok, reason = d10.validate_d10(task, stage(self.tmp / task / 'tpl', task, template.read_bytes()),
                                              evidence_dir=evidence)
                self.assertFalse(ok)
                self.assertIn('Unknown public field identity', reason)
                self.assertNotIn('Traceback', reason)
                self.assertTrue(list(evidence.glob('call-*/call/host_call.json')))

    def test_validate_rejects_link_and_missing(self):
        run = self.need_legacy(LEGACY_RUNS['D10.2'])
        real = self.tmp / 'real.json'
        real.write_bytes((run / 'development/accepted.json').read_bytes())
        sub = self.tmp / 'submission'
        sub.mkdir()
        (sub / 'diagnosis.json').symlink_to(real)
        ok, reason = d10.validate_d10('D10.2', sub)
        self.assertFalse(ok)
        self.assertIn('regular file', reason)
        ok, reason = d10.validate_d10('D10.2', self.tmp / 'empty')
        self.assertFalse(ok)
        self.assertIn('missing', reason)
        ok, _ = d10.validate_d10('D10.1', stage(self.tmp / 'w', 'D10.1', real.read_bytes(), 'diagnosis.json'))
        self.assertFalse(ok)                                   # D10.1 expects submission.json

    def test_entry_refuses_without_dont_write_bytecode(self):
        rel = c4_release.release('D10.1')
        (self.tmp / 'in.json').write_text(json.dumps({'release': str(rel.root), 'task_id': 'D10.1',
                                                      'file': '/dev/null'}))
        # pycache_prefix keeps any start-up bytecode of the interpreter out of the release tree
        res = subprocess.run([str(rel.python), '-I', '-X', f'pycache_prefix={self.tmp / "pyc"}', str(c4_host.ENTRY),
                              'validate', str(self.tmp / 'in.json'), str(self.tmp / 'out.json')],
                             env={}, cwd=self.tmp, capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('without -B', res.stderr)
        self.assertFalse((self.tmp / 'out.json').exists())

    def test_host_error_is_raised_not_invalid(self):
        rel = c4_release.release('D10.1')
        with self.assertRaises(c4_host.C4HostError):
            c4_host.run_entry(rel, 'validate', {'release': str(rel.root), 'task_id': 'D10.9', 'file': '/dev/null'},
                              self.tmp / 'call')

    # ----------------------------------------------------------------------- evaluation
    def test_evaluate_reproduces_legacy_d10_1(self):
        run = self.need_legacy('f-d101-m1')
        old = json.loads((run / 'report.json').read_text())
        sub = stage(self.tmp, 'D10.1', (run / 'development/accepted.json').read_bytes())
        res = asyncio.run(d10.D10Evaluation('D10.1').evaluate(sub, self.tmp / 'run'))
        self.assertTrue(res['ok'] and res['cleanup_all_gone'], res.get('error'))
        self.assertEqual(res['pods'], 0)
        self.assertEqual(res['score'], old['score'])
        new = json.loads(Path(res['report']).read_text())
        self.assertEqual(new['evaluation']['judgment'], old['evaluation']['judgment'])
        self.assertEqual(new['inputs'], old['inputs'])
        self.assertEqual(json.loads((self.tmp / 'run/evaluation.json').read_text())['score'], old['score'])

    def test_evaluate_missing_file_is_not_ok(self):
        (self.tmp / 'sub').mkdir()
        res = asyncio.run(d10.D10Evaluation('D10.3').evaluate(self.tmp / 'sub', self.tmp / 'run'))
        self.assertFalse(res['ok'])
        self.assertIsNone(res['score'])
        self.assertIn('missing', res['error'])



@unittest.skipUnless(HAVE_RELEASES, 'C4 D10 releases not present')
class TestStaleWordingOverride(unittest.TestCase):
    """the agent no longer reads the old harness's time notices in D10.1."""

    def test_d101_agent_time_override_changes_texts_only(self):
        import ast
        rel = d10.release('D10.1')
        name = 'src/caesrbench/runtime/agent_time.py'
        base = (rel.public / name).read_text()
        over = d10.override_files('D10.1')[name].read_text()
        for word in ('6000 seconds', 'every 20 minutes', 'get_time', 'public_check', 'Development budget'):
            self.assertIn(word, base.replace('DEFAULT_AGENT_SECONDS = 6000', '6000 seconds'))
        for word in ('every 20 minutes', 'get_time', 'public_check', 'Development budget', 'Development time remaining'):
            self.assertNotIn(word, over.split('"""', 2)[2])           # outside the module note
        self.assertIn('caesrbench-time', over)

        def shape(text):
            # what the module defines, without its message texts: module constants, and every
            # function, class and method with its arguments
            tree = ast.parse(text)
            consts = {n.targets[0].id: ast.literal_eval(n.value) for n in tree.body
                      if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
            defs = sorted((n.name, ast.dump(n.args)) for n in ast.walk(tree)
                          if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
            classes = sorted(n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef))
            keys = sorted(k.arg for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, 'id', '') == 'dict'
                          for k in n.keywords)
            return consts, defs, classes, keys
        self.assertEqual(shape(base), shape(over))
        # every line that differs is a message text (or the module note)
        import difflib
        changed = [l[1:] for l in difflib.unified_diff(base.splitlines(), over.splitlines(), lineterm='', n=0)
                   if l[:1] in '+-' and l[:3] not in ('+++', '---')]
        self.assertTrue(changed)
        for line in changed:
            self.assertTrue(('\'' in line or '"' in line or not line.strip() or line.lstrip()[:1].isalpha()
                             and 'def ' not in line and 'class ' not in line and '=' not in line.split('\'')[0].replace('+=', '')),
                            line)
        ns = {}
        exec(compile(over, name, 'exec'), ns)                          # our own file: runs as shipped
        budget = ns['AgentTimeBudget'](100.0, clock=lambda: 0.0)
        first = budget.context()['notices'][0]
        self.assertIn('not the session deadline', first)
        self.assertIn('caesrbench-submit', first)
        self.assertEqual(ns['DEFAULT_AGENT_SECONDS'], 6000)            # values untouched
        self.assertEqual(sorted(d10.OVERRIDE_SOURCES), ['D10.1'])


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


# The tests of this module use the frozen release form of D10 (D10 v2 has its own module,
# test_agentpod_tasks_d10_v2): selected through the source variable while the module runs.
_D10_SOURCE = {}


def setUpModule():
    _no_cluster_on()
    from caesrbench.agentpod.tasks import c4_d10_cases
    _D10_SOURCE['saved'] = os.environ.get(c4_d10_cases.SOURCE_ENV)
    os.environ[c4_d10_cases.SOURCE_ENV] = 'release'


def tearDownModule():
    _no_cluster_off()
    from caesrbench.agentpod.tasks import c4_d10_cases
    os.environ.pop(c4_d10_cases.SOURCE_ENV, None)
    if _D10_SOURCE.get('saved') is not None:
        os.environ[c4_d10_cases.SOURCE_ENV] = _D10_SOURCE['saved']


if __name__ == '__main__':
    unittest.main()
