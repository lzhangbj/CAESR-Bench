"""Python syntax gate, submission check hook, bytecode never taken, caesrbench-check.

Model-free; the session tests use ``LocalEnv`` of :mod:`test_agentpod_session` (a temp directory
is the container, commands run locally).
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from caesrbench.agentpod import instruction, submit_checks as sc
from caesrbench.agentpod.session import run_session

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agentpod_session import LocalEnv, good_validator  # noqa: E402

GUEST = Path(sc.__file__).resolve().parent / "guest"
_spec = importlib.util.spec_from_file_location("wb_syntax_check_under_test", GUEST / "wb_syntax_check.py")
checker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checker)

# LocalEnv maps /work only in controller commands; the agent tells caesrbench-check where it is.
CHECK = "CAESRBENCH_SUBMISSION_DIR=$PWD/submission caesrbench-check"
GOOD = "def f(x):\n    return x + 1\n"
BROKEN = "def f(x):\n    y = 1\n      return y\n"          # line 3: unexpected indent


def tree(root: Path, files: dict) -> Path:
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return root


class PatternTests(unittest.TestCase):
    PATHS = ["a.py", "pkg/b.py", "pkg/sub/c.py", "estimator.py", "x.txt", "pkg/estimator.py"]

    def matched(self, pattern):
        return [p for p in self.PATHS if sc.pattern_match(p, pattern)]

    def test_semantics(self):
        self.assertEqual(self.matched("*.py"), ["a.py", "estimator.py"])
        self.assertEqual(self.matched("**/*.py"), ["a.py", "pkg/b.py", "pkg/sub/c.py", "estimator.py",
                                                   "pkg/estimator.py"])
        self.assertEqual(self.matched("estimator.py"), ["estimator.py"])
        self.assertEqual(self.matched("pkg/*.py"), ["pkg/b.py", "pkg/estimator.py"])
        self.assertEqual(self.matched("pkg/**/*.py"), ["pkg/b.py", "pkg/sub/c.py", "pkg/estimator.py"])
        self.assertEqual(self.matched("**/estimator.py"), ["estimator.py", "pkg/estimator.py"])
        self.assertEqual(self.matched("?.py"), ["a.py"])

    def test_checker_and_controller_agree(self):
        with tempfile.TemporaryDirectory() as d:
            root = tree(Path(d), {p: GOOD for p in self.PATHS})
            for pattern in ("*.py", "**/*.py", "estimator.py", "pkg/*.py", "pkg/**/*.py", "**/estimator.py"):
                res = checker.check(str(root), [pattern], 100, 1 << 20)
                self.assertEqual(sorted(res["hashes"]), sorted(self.matched(pattern)), pattern)
                # the controller's digest of the same files equals the checker's
                opt = sc.normalize_python({"interpreter": "/opt/p", "files": [pattern]})
                host = [{"path": p, "bytes": 1, "sha256": h} for p, h in res["hashes"].items()]
                host.append({"path": "x.txt", "bytes": 1, "sha256": "0" * 64})
                self.assertEqual(sc.host_digest(host, opt)[0], res["digest"], pattern)

    def test_top_level_pattern_does_not_read_the_tree(self):
        with tempfile.TemporaryDirectory() as d:
            root = tree(Path(d), {"main.py": GOOD, "vendor/pkg/tests/bad.py": BROKEN})
            self.assertEqual(checker.check(str(root), ["*.py"], 100, 1 << 20)["status"], "ok")
            res = checker.check(str(root), ["**/*.py"], 100, 1 << 20)
            self.assertEqual(res["status"], "errors")
            # the same tree as a warning set
            res = checker.check(str(root), ["*.py"], 100, 1 << 20, ["**/*.py"])
            self.assertEqual([(f["path"], f.get("warn")) for f in res["files"]], [("vendor/pkg/tests/bad.py", True)])
            self.assertEqual((res["checked"], res["checked_warn_only"]), (2, 1))
            self.assertEqual(checker._depth(["*.py"]), 1)
            self.assertIsNone(checker._depth(["*.py", "**/*.py"]))


class CheckerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wb-s16-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_errors_encoding_links_and_pycache(self):
        root = tree(self.tmp / "s", {
            "ok.py": GOOD, "bom.py": b"\xef\xbb\xbfx = 1\n", "latin.py": b"# -*- coding: latin-1 -*-\ns = '\xe9'\n",
            "broken.py": BROKEN, "badutf8.py": b"s = '\xff\xfe'\n", "nul.py": b"x = 1\x00\n",
            "__pycache__/hidden.py": BROKEN, "notes.txt": BROKEN})
        (root / "link.py").symlink_to(root / "broken.py")
        res = checker.check(str(root), ["**/*.py"], 100, 1 << 20)
        by = {f["path"]: f for f in res["files"]}
        self.assertEqual(sorted(res["hashes"]), ["badutf8.py", "bom.py", "broken.py", "latin.py", "nul.py", "ok.py"])
        self.assertEqual(sorted(by), ["badutf8.py", "broken.py", "nul.py"])      # failing files only
        self.assertEqual(by["broken.py"]["error"]["type"], "IndentationError")
        self.assertEqual(by["broken.py"]["error"]["line"], 3)
        self.assertFalse(by["badutf8.py"]["ok"])
        self.assertFalse(by["nul.py"]["ok"])
        self.assertEqual(res["status"], "errors")
        self.assertEqual(len(res["hashes"]["ok.py"]), 64)
        self.assertFalse(list(root.rglob("*.pyc")))         # nothing written

    def test_limits(self):
        root = tree(self.tmp / "s", {"a.py": GOOD, "b.py": "x = 1\n" * 100})
        self.assertEqual(checker.check(str(root), ["*.py"], 1, 1 << 20)["status"], "too_many_files")
        res = checker.check(str(root), ["*.py"], 10, 100)
        big = next(f for f in res["files"] if f["path"] == "b.py")
        self.assertEqual(big["error"]["type"], "TooLarge")
        import hashlib
        self.assertEqual(big["sha256"], hashlib.sha256((root / "b.py").read_bytes()).hexdigest())

    def test_main_output_and_human(self):
        root = tree(self.tmp / "s", {"a.py": BROKEN})
        code = sc.checker_text()
        out = subprocess.run([sys.executable, "-I", "-B", "-S", "-c", code, str(root), '["*.py"]', "10", "1000"],
                             capture_output=True, text=True, cwd="/")
        line = next(l for l in out.stdout.splitlines() if l.startswith(sc.MARK))
        self.assertEqual(json.loads(line[len(sc.MARK):])["status"], "errors")
        out = subprocess.run([sys.executable, "-I", "-B", "-S", str(GUEST / "wb_syntax_check.py"), str(root),
                              '["*.py"]', "10", "1000", "--human"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 1)
        self.assertIn("a.py:3: IndentationError", out.stdout)


class LaunchTests(unittest.TestCase):
    """The controller's interpreter guard (``LAUNCH_SH``) run locally."""

    def run_launch(self, py, root, env=None):
        argv = sc.syntax_argv(sc.normalize_python({"interpreter": py, "files": ["*.py"]}), str(root))
        return subprocess.run(argv, capture_output=True, text=True, env={**os.environ, **(env or {})})

    def test_runs_and_refuses(self):
        with tempfile.TemporaryDirectory() as d:
            root = tree(Path(d) / "s", {"a.py": GOOD})
            out = self.run_launch(sys.executable, root)
            self.assertIn(sc.MARK, out.stdout)
            out = self.run_launch("/nonexistent/python3", root)
            self.assertIn("WB_PY_MISSING", out.stdout)
            # as a non-root user, an interpreter that user owns or can write is refused
            fake = Path(d) / "bin"
            fake.mkdir()
            (fake / "id").write_text("#!/bin/sh\necho 1000\n")
            (fake / "id").chmod(0o755)
            mine = Path(d) / "py"
            mine.symlink_to(sys.executable)
            if os.getuid() == 0 or Path(sys.executable).resolve().stat().st_uid == os.getuid():
                out = self.run_launch(str(mine), root, env={"PATH": f"{fake}:{os.environ['PATH']}"})
                self.assertIn("WB_PY_REFUSED", out.stdout)


class ReadOnlyMountTests(unittest.TestCase):
    """The ``ro`` helper of ``LAUNCH_SH``: the longest mount point containing the path decides."""

    def test_ro_helper(self):
        text = sc.LAUNCH_SH
        helper = text[text.index("ro() {"):text.index("for p in")]
        ro_mounts = [l.split()[4] for l in Path("/proc/self/mountinfo").read_text().splitlines()
                     if "ro" in l.split()[5].split(",")]
        def ro(path):
            return subprocess.run(["sh", "-c", helper + 'ro "$1"', "t", path]).returncode == 0
        self.assertFalse(ro(str(Path(tempfile.gettempdir()) / "x")))
        if ro_mounts:
            self.assertTrue(ro(ro_mounts[0] + "/below" if ro_mounts[0] != "/" else "/x"))


class OptionTests(unittest.TestCase):
    def test_normalize_python(self):
        n = sc.normalize_python({"interpreter": "/opt/caesrbench/runtime/bin/python3"})
        self.assertEqual((n["files"], n["warn_files"]), (["**/*.py"], []))
        self.assertTrue(n["mandatory"])
        self.assertEqual((n["timeout_sec"], n["max_files"]), (120, 20000))
        n = sc.normalize_python({"interpreter": "/opt/p", "files": ["*.py"], "warn_files": ["**/*.py"],
                                 "timeout_sec": 300})
        self.assertEqual((n["warn_files"], n["timeout_sec"]), (["**/*.py"], 300))
        self.assertIsNone(sc.normalize_python(None))
        for bad in ({"interpreter": "python3"}, {"interpreter": "/work/venv/bin/python"},
                    {"interpreter": "/tmp/p"}, {"interpreter": "/opt/../work/p"},
                    {"interpreter": "/opt/p", "files": []}, {"interpreter": "/opt/p", "files": "*.py"},
                    {"interpreter": "/opt/p", "files": ["/abs.py"]}, {"interpreter": "/opt/p", "files": ["../x.py"]},
                    {"interpreter": "/opt/p", "mandatory": "yes"}, {"interpreter": "/opt/p", "other": 1},
                    {"interpreter": "/opt/p", "timeout_sec": 0}, {"interpreter": "/opt/p", "warn_files": "*.py"}):
            with self.assertRaises((ValueError, TypeError), msg=bad):
                sc.normalize_python(bad)

    def test_normalize_check(self):
        n = sc.normalize_check(["/opt/python/bin/python3", "/public/check.py"])
        self.assertEqual(n, [{"argv": ["/opt/python/bin/python3", "/public/check.py"], "name": "python3",
                              "timeout_sec": 180, "tail_lines": 20}])
        self.assertEqual(sc.normalize_check({"argv": ["make"], "name": "build", "timeout_sec": 30})[0]["name"], "build")
        several = sc.normalize_check([{"argv": ["/opt/cuda/bin/nvcc", "x.cu"], "name": "build", "timeout_sec": 120},
                                      ["/usr/bin/g++", "-c", "c.cpp"]])
        self.assertEqual([(c["name"], c["timeout_sec"]) for c in several], [("build", 120), ("g++", 180)])
        for bad in ([], {"argv": []}, {"argv": "make"}, {"argv": ["make"], "x": 1}, {"argv": ["m"], "name": "a/b"},
                    [["a"], ["a"]], [["a"], 3]):
            with self.assertRaises((ValueError, TypeError), msg=bad):
                sc.normalize_check(bad)

    def test_taskspec_and_spectask(self):
        from caesrbench.agentpod.run import SpecTask
        from caesrbench.agentpod.tasks.spec import Material, TaskSpec
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "pub").mkdir()
            (d / "pub" / "TASK.md").write_text("Do it.")
            base = dict(task_id="D9.9", materials=[Material.dir(d / "pub", "/public")], env={},
                        instruction_path=d / "pub" / "TASK.md", validate=lambda p: (True, "ok"))
            plain = TaskSpec(**base)
            self.assertIsNone(plain.submission_python)
            self.assertIsNone(SpecTask(plain, d).submission_python)
            gated = TaskSpec(**base, submission_python={"interpreter": "/opt/py/bin/python3", "files": ["*.py"]},
                             submission_check=["/opt/py/bin/python3", "/public/c.py"])
            t = SpecTask(gated, d)
            self.assertEqual(t.submission_python["files"], ["*.py"])
            self.assertEqual(t.submission_check[0]["argv"][1], "/public/c.py")
            self.assertIs(t.keep_submission_bytecode, False)
            self.assertIs(SpecTask(TaskSpec(**base, keep_submission_bytecode=True), d).keep_submission_bytecode, True)
            # every submission copy is kept unless the task says otherwise.
            self.assertIs(plain.keep_all_submissions, True)
            self.assertIs(SpecTask(plain, d).keep_all_submissions, True)
            self.assertIs(SpecTask(TaskSpec(**base, keep_all_submissions=False), d).keep_all_submissions, False)
            with self.assertRaises(TypeError):
                TaskSpec(**base, keep_all_submissions=1)
            with self.assertRaises(ValueError):
                TaskSpec(**{**base, "validate": None}, has_submission=False,
                         submission_python={"interpreter": "/opt/p"})
            with self.assertRaises(ValueError):
                TaskSpec(**base, submission_python={"interpreter": "/work/p"})
            # instruction: gate sentences only with the option; ACCEPTED meaning everywhere
            plain_text = t_text = None
            plain_text = SpecTask(plain, d).instruction(3600, 600)
            t_text = t.instruction(3600, 600)
            self.assertIn(instruction.ACCEPTED_MEANS, plain_text)
            self.assertNotIn("caesrbench-check", plain_text)
            self.assertIn(instruction.ACCEPTED_MEANS_SYNTAX, t_text)
            self.assertNotIn(instruction.ACCEPTED_MEANS, t_text)
            # SpecTask passes the copy info to a validator that takes it
            seen = []
            two = TaskSpec(**{**base, "validate": lambda p, info: (seen.append(info) or True, "ok")})
            self.assertEqual(SpecTask(two, d).validate(d, {"skipped": []}), (True, "ok"))
            self.assertEqual(seen, [{"skipped": []}])
            self.assertEqual(SpecTask(plain, d).validate(d, {"skipped": []}), (True, "ok"))


class InstructionTests(unittest.TestCase):
    def test_texts(self):
        self.assertEqual(instruction.ACCEPTED_MEANS,
                         "ACCEPTED means only that the submission has the required format: it does not mean that "
                         "your program runs or that your result is correct, so test it before you submit. ")
        self.assertEqual(instruction.ACCEPTED_MEANS_SYNTAX,
                         "`caesrbench-submit` also checks that the Python files of your submission compile; if one "
                         "does not, the submission is REJECTED and the reason names the file and line. ACCEPTED "
                         "means only that the format is valid and the Python files compile: it does not mean that "
                         "your program runs or that your result is correct, so test it before you submit. "
                         "`caesrbench-check` runs the same Python check without submitting. ")
        for fl in (None, 600):
            plain = instruction.build_instruction("T", seconds=3600, remind_lead=600, finish_lead=fl)
            gated = instruction.build_instruction("T", seconds=3600, remind_lead=600, finish_lead=fl,
                                                  syntax_check=True)
            self.assertIn("with the reason. " + instruction.ACCEPTED_MEANS + "An accepted submission", plain)
            self.assertIn("with the reason. " + instruction.ACCEPTED_MEANS_SYNTAX + "An accepted submission", gated)
            self.assertEqual(gated.replace(instruction.ACCEPTED_MEANS_SYNTAX, instruction.ACCEPTED_MEANS), plain)
        nosub = instruction.build_instruction("T", seconds=3600, remind_lead=600, has_submission=False,
                                              syntax_check=True)
        self.assertNotIn("ACCEPTED", nosub)


class OutcomeTests(unittest.TestCase):
    OPT = sc.normalize_python({"interpreter": "/opt/p/bin/python3", "files": ["**/*.py"]})

    def result(self, hashes, failing=(), opt=None, warn_only=0):
        opt = opt or self.OPT
        bad = list(failing)
        data = {"status": "errors" if bad else "ok", "checked": len(hashes), "checked_warn_only": warn_only,
                "files": bad, "digest": checker.tree_digest(hashes.items()), "hashes": hashes}
        return sc.MARK + json.dumps(data)

    def host(self, hashes):
        return [{"path": p, "bytes": 1, "sha256": h} for p, h in hashes.items()]

    def test_many_errors_shown_five(self):
        hashes = {f"m{i}.py": "x" * 64 for i in range(8)}
        bad = [{"path": f"m{i}.py", "ok": False, "error": {"type": "SyntaxError", "line": i + 1,
                                                            "message": "invalid syntax"}} for i in range(8)]
        rec = sc.syntax_outcome(self.OPT, 0, self.result(hashes, bad), "", self.host(hashes), "direct", 0.1)
        self.assertEqual(rec["status"], "failed")
        self.assertEqual(rec["reject"].count("SyntaxError"), 5)
        self.assertIn("8 of 8 file(s) do not compile: m0.py:1: SyntaxError: invalid syntax;", rec["reject"])
        self.assertTrue(rec["reject"].endswith("(and 3 more)"))

    def test_warnings_do_not_reject(self):
        opt = sc.normalize_python({"interpreter": "/opt/p", "files": ["*.py"], "warn_files": ["**/*.py"]})
        hashes = {"main.py": "1" * 64, "vendor/t1.py": "2" * 64, "vendor/t2.py": "3" * 64}
        bad = [{"path": p, "ok": False, "warn": True, "error": {"type": "SyntaxError", "line": 2, "message": "bad"}}
               for p in ("vendor/t1.py", "vendor/t2.py")]
        rec = sc.syntax_outcome(opt, 0, self.result(hashes, bad, opt, warn_only=2), "", self.host(hashes), "d", 0.1)
        self.assertEqual((rec["status"], rec["reject"], rec["checked_strict"]), ("passed", None, 1))
        self.assertEqual(rec["warning"], "WARNING: 2 Python file(s) outside the checked set do not compile: "
                                         "vendor/t1.py:2: SyntaxError: bad; vendor/t2.py:2: SyntaxError: bad")
        bad.append({"path": "main.py", "ok": False, "error": {"type": "IndentationError", "line": 4,
                                                              "message": "unexpected indent"}})
        rec = sc.syntax_outcome(opt, 0, self.result(hashes, bad, opt, warn_only=2), "", self.host(hashes), "d", 0.1)
        self.assertEqual(rec["reject"], "Python syntax check failed: 1 of 1 file(s) do not compile: "
                                        "main.py:4: IndentationError: unexpected indent")
        self.assertIsNotNone(rec["warning"])

    def test_changed_and_extra_files(self):
        hashes = {"a.py": "1" * 64}
        rec = sc.syntax_outcome(self.OPT, 0, self.result(hashes), "", self.host({"a.py": "2" * 64}), "direct", 0.1)
        self.assertEqual(rec["status"], "changed")
        self.assertIn("changed while it was being taken (a.py)", rec["reject"])
        rec = sc.syntax_outcome(self.OPT, 0, self.result(hashes), "",
                                self.host({**hashes, "b.py": "3" * 64, "c.txt": "4" * 64}), "direct", 0.1)
        self.assertEqual(rec["changed"], ["b.py"])
        rec = sc.syntax_outcome(self.OPT, 0, self.result(hashes), "", self.host(hashes), "direct", 0.1)
        self.assertEqual((rec["status"], rec["reject"], rec["checked"]), ("passed", None, 1))

    def test_tool_failures_and_limits(self):
        rec = sc.syntax_outcome(self.OPT, 91, "WB_PY_MISSING /opt/p/bin/python3\n", "", [], "direct", 0.1)
        self.assertEqual(rec["status"], "error")
        self.assertIn("could not be run (WB_PY_MISSING /opt/p/bin/python3); this is not a problem in your "
                      "submission", rec["reject"])
        opt = dict(self.OPT, mandatory=False)
        rec = sc.syntax_outcome(opt, 91, "WB_PY_MISSING x\n", "", [], "direct", 0.1)
        self.assertEqual((rec["status"], rec["reject"]), ("skipped", None))
        self.assertIn("could not be run", rec["reason"])
        rec = sc.syntax_outcome(self.OPT, 124, "", "", [], "direct", 120)
        self.assertEqual((rec["status"], rec["limit"]), ("limit", "time"))
        self.assertEqual(rec["reject"], "the Python syntax check did not finish within its time limit of 120 s")
        rec = sc.syntax_outcome(self.OPT, 0, sc.MARK + json.dumps({"status": "too_many_files", "count": 25000}),
                                "", [], "direct", 1)
        self.assertEqual((rec["status"], rec["limit"]), ("limit", "files"))
        self.assertEqual(rec["reject"], "25000 files match the Python syntax check, more than its file-count "
                                        "limit of 20000")

    def test_hook_outcome(self):
        opt = sc.normalize_check({"argv": ["/x/check"], "name": "zipcheck", "tail_lines": 2})[0]
        rec = sc.hook_outcome(opt, 0, "line1\nline2\nWB_HOOK_RC=0\n", "", "direct", 0.2)
        self.assertEqual((rec["status"], rec["reject"]), ("passed", None))
        rec = sc.hook_outcome(opt, 0, "a\nb\nc\nWB_HOOK_RC=2\n", "", "direct", 0.2)
        self.assertEqual(rec["reject"], "zipcheck check failed (exit 2): b | c")
        rec = sc.hook_outcome(opt, 0, "WB_HOOK_RC=0 forged\nWB_HOOK_RC=1\n", "", "direct", 0.2)
        self.assertEqual(rec["status"], "failed")
        rec = sc.hook_outcome(opt, 0, "slow\nWB_HOOK_RC=124\n", "", "direct", 0.2)
        self.assertEqual(rec["status"], "limit")
        rec = sc.hook_outcome(opt, 1, "", "boom", "direct", 0.2)
        self.assertEqual(rec["status"], "error")
        self.assertIn("could not be run (boom)", rec["reject"])

    def test_hook_script_locally(self):
        opt = sc.normalize_check({"argv": [sys.executable, "-c", "import sys\nfor i in range(50): print(i)\n"
                                           "sys.stdout.write('last-no-newline'); sys.exit(4)"], "tail_lines": 3,
                                  "name": "build"})[0]
        argv = sc.hook_argv(opt)
        out = subprocess.run([a.replace("cd /work ||", "cd / ||") for a in argv], capture_output=True, text=True)
        rec = sc.hook_outcome(opt, out.returncode, out.stdout, out.stderr, "local", 0.1)
        self.assertEqual(rec["reject"], "build check failed (exit 4): 48 | 49 | last-no-newline")
        self.assertEqual(rec["rc"], 4)
        self.assertEqual(rec["output_tail"], ["48", "49", "last-no-newline"])


class BytecodeTests(unittest.TestCase):
    def test_drop(self):
        with tempfile.TemporaryDirectory() as d:
            root = tree(Path(d), {"a.py": GOOD, "__pycache__/a.cpython-312.pyc": b"x" * 10,
                                  "pkg/__pycache__/sub/b.pyc": b"y" * 5, "pkg/c.pyo": b"z" * 3, "pkg/d.pyc.txt": "k"})
            got = sc.drop_bytecode(root)
            self.assertEqual(got, {"paths": ["__pycache__/a.cpython-312.pyc", "pkg/__pycache__/sub/b.pyc",
                                             "pkg/c.pyo"], "count": 3, "bytes": 18})
            self.assertEqual(sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()),
                             ["a.py", "pkg/d.pyc.txt"])
            self.assertTrue(sc.is_bytecode("x/__pycache__") and sc.is_bytecode("a.pyc") and not sc.is_bytecode("a.py"))


# ---------------------------------------------------------------- session
class S16Env(LocalEnv):
    def __init__(self, root: Path):
        super().__init__(root)
        for name in ("caesrbench-check", "wb_syntax_check.py"):
            shutil.copy2(GUEST / name, root / "opt/caesrbench/bin" / name)
        self.before_syntax = None

    def _run(self, command, env, timeout_sec):
        if "wb-syntax" in command and self.before_syntax is not None:
            self.before_syntax()
        return super()._run(command, env, timeout_sec)


class DirectEnv(S16Env):
    """Also offers ``exec_argv`` (the direct channel)."""

    def __init__(self, root: Path):
        super().__init__(root)
        self.argv_calls = 0

    async def exec_argv(self, argv, timeout_sec, max_output_bytes=1 << 20):
        self.argv_calls += 1
        mapped = [self.map(a) for a in argv]

        def run():
            res = subprocess.run(mapped, capture_output=True, text=True, timeout=timeout_sec + 5)
            return SimpleNamespace(stdout=res.stdout, stderr=res.stderr, return_code=res.returncode)
        return await asyncio.to_thread(run)


def answer_validator(path: Path, info=None):
    return good_validator(path)


class SessionTests(unittest.TestCase):
    PY = {"interpreter": sys.executable, "files": ["**/*.py"]}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wb-s16-session-"))
        self.env = S16Env(self.tmp / "container")
        self.evidence = self.tmp / "evidence"
        self.n = 0

    def tearDown(self):
        asyncio.run(self.env.kill_all())
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_steps(self, steps, seconds=30, validate=answer_validator, **kw):
        self.n += 1
        (self.env.root / "opt/caesrbench" / f"s{self.n}.json").write_text(json.dumps({"steps": steps}))
        argv = [sys.executable, "/opt/caesrbench/fake_agent.py", f"/opt/caesrbench/s{self.n}.json",
                "--log-dir", "/logs/agent"]
        kw.setdefault("poll_interval", 0.2)
        kw.setdefault("ack_grace", 2.0)
        return asyncio.run(run_session(self.env, argv, {}, seconds, validate, self.evidence, None, **kw))

    def log(self, event):
        p = self.evidence / "agent_logs" / "fake-agent.jsonl"
        return [r for r in map(json.loads, p.read_text().splitlines()) if r["event"] == event]

    def test_reject_then_fix_and_earlier_accepted_stays(self):
        res = self.run_steps([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "write", "path": "submission/solution.py", "text": GOOD},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "write", "path": "submission/solution.py", "text": BROKEN},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "run", "cmd": CHECK},
            {"op": "write", "path": "submission/solution.py", "text": GOOD},
            {"op": "run", "cmd": CHECK},
            {"op": "finish"}, {"op": "hang"}], submission_python=self.PY)
        subs = self.log("submit")
        self.assertIn("ACCEPTED: submission #1 was accepted. (answer verified; Python syntax check passed "
                      "(1 file(s)))", subs[0]["stdout"])
        self.assertIn("REJECTED: Python syntax check failed: 1 of 1 file(s) do not compile: solution.py:3: "
                      "IndentationError: unexpected indent", subs[1]["stdout"])
        self.assertIn("Your earlier accepted submission #1 still stands", subs[1]["stdout"])
        runs = self.log("run")
        self.assertIn("solution.py:3: IndentationError", runs[0]["stdout"])
        self.assertIn("Python syntax check passed (1 file(s)", runs[1]["stdout"])
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        a1, a2 = res["attempts"]
        self.assertEqual(a1["syntax_check"]["status"], "passed")
        self.assertEqual(a2["syntax_check"]["status"], "failed")
        self.assertEqual(a2["syntax_check"]["errors"], ["solution.py:3: IndentationError: unexpected indent"])
        self.assertEqual(a2["syntax_check"]["channel"], "exec")
        self.assertEqual([s["syntax_check"] for s in res["submissions"]], ["passed", "failed"])
        self.assertTrue((self.evidence / a2["syntax_check"]["record"]).is_file())
        ev = [json.loads(l) for l in (self.evidence / "events.jsonl").read_text().splitlines()]
        self.assertEqual([e["status"] for e in ev if e["event"] == "syntax_check"], ["passed", "failed"])
        self.assertEqual(res["submission_python"]["interpreter"], sys.executable)

    def test_fixed_submission_accepted_and_bytecode_ignored(self):
        res = self.run_steps([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "write", "path": "submission/solution.py", "text": BROKEN},
            {"op": "write", "path": "submission/__pycache__/solution.cpython-312.pyc", "text": "junk"},
            {"op": "write", "path": "submission/old.pyc", "text": "junk"},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "write", "path": "submission/solution.py", "text": GOOD},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "finish"}, {"op": "hang"}], submission_python=self.PY, reject_skipped=True)
        subs = self.log("submit")
        self.assertIn("REJECTED: Python syntax check failed", subs[0]["stdout"])
        self.assertIn("; ignored 2 bytecode file(s)", subs[0]["stdout"])
        self.assertIn("ACCEPTED: submission #2 was accepted. (answer verified; Python syntax check passed "
                      "(1 file(s)); ignored 2 bytecode file(s))", subs[1]["stdout"])
        self.assertEqual(res["final"], {"source": "explicit", "n": 2})
        a = res["attempts"][1]
        self.assertEqual(a["dropped_bytecode"], {"count": 2, "bytes": 8, "paths": [
            "__pycache__/solution.cpython-312.pyc", "old.pyc"]})
        self.assertEqual(a["skipped_count"], 0)
        copy = self.evidence / a["path"]
        self.assertEqual(sorted(p.name for p in copy.rglob("*")), ["answer.txt", "solution.py"])
        manifest = json.loads((self.evidence / a["manifest"]).read_text())
        self.assertEqual([f["path"] for f in manifest["files"]], ["answer.txt", "solution.py"])

    def test_bytecode_rule_without_gate_and_info(self):
        seen = []

        def validate(path, info):
            seen.append(info)
            return good_validator(path)
        res = self.run_steps([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "write", "path": "submission/helper.py", "text": BROKEN},
            {"op": "write", "path": "submission/__pycache__/x.pyc", "text": "abc"},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "run", "cmd": CHECK},
            {"op": "finish"}, {"op": "hang"}], validate=validate)
        self.assertIn("ACCEPTED: submission #1 was accepted. (answer verified; ignored 1 bytecode file(s))",
                      self.log("submit")[0]["stdout"])
        self.assertEqual(self.log("run")[0]["stdout"].strip(),
                         "caesrbench-check: this task's submission is not checked for Python syntax.")
        self.assertNotIn("syntax_check", res["attempts"][0])
        self.assertEqual(seen[0]["dropped_bytecode"]["count"], 1)
        self.assertIsNone(res["submission_python"])

    def test_no_python_files_and_plain_verdict(self):
        res = self.run_steps([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "submit", "stop_if_accepted": False}, {"op": "finish"}, {"op": "hang"}],
            submission_python=self.PY)
        self.assertIn("(answer verified; Python syntax check passed (0 file(s)))", self.log("submit")[0]["stdout"])
        self.assertEqual(res["attempts"][0]["syntax_check"]["checked"], 0)

    def test_hash_mismatch(self):
        sol = self.env.root / "work/submission/solution.py"
        self.env.before_syntax = lambda: sol.write_text(GOOD + "# changed\n")
        res = self.run_steps([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "write", "path": "submission/solution.py", "text": GOOD},
            {"op": "submit", "stop_if_accepted": False}, {"op": "hang"}], seconds=6,
            submission_python=self.PY)
        self.assertIn("REJECTED: the submission changed while it was being taken (solution.py)",
                      self.log("submit")[0]["stdout"])
        self.assertEqual(res["attempts"][0]["syntax_check"]["status"], "changed")

    def test_automatic_submission_with_syntax_error_is_not_accepted(self):
        res = self.run_steps([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "write", "path": "submission/solution.py", "text": BROKEN},
            {"op": "hang"}], seconds=4, submission_python=self.PY)
        self.assertEqual(res["ended_by"], "deadline")
        self.assertEqual(res["final"], {"source": "auto_deadline", "n": 1})
        self.assertFalse(res["submission"]["valid"])
        self.assertIn("solution.py:3: IndentationError", res["submission"]["reason"])

    def test_check_failure_mandatory_and_not(self):
        missing = {"interpreter": "/nonexistent/bin/python3"}
        steps = [{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                 {"op": "write", "path": "submission/solution.py", "text": GOOD},
                 {"op": "submit", "stop_if_accepted": False}, {"op": "hang"}]
        res = self.run_steps(steps, seconds=5, submission_python=missing)
        self.assertIn("REJECTED: the Python syntax check could not be run (WB_PY_MISSING", self.log("submit")[0]["stdout"])
        self.assertIn("this is not a problem in your submission", self.log("submit")[0]["stdout"])
        self.assertEqual(res["attempts"][0]["syntax_check"]["status"], "error")
        self.assertFalse(res["submission"]["valid"])
        self.assertTrue(res["submission_check_unavailable"])   # an infrastructure failure, not an invalid submission
        shutil.rmtree(self.evidence)
        res = self.run_steps(steps, seconds=5, submission_python={**missing, "mandatory": False})
        self.assertIn("ACCEPTED: submission #1 was accepted. (answer verified)", self.log("submit")[-1]["stdout"])
        self.assertEqual(res["attempts"][0]["syntax_check"]["status"], "skipped")
        self.assertFalse(res["submission_check_unavailable"])

    def test_validator_unavailable_is_infrastructure_only_when_it_says_so(self):
        class Gone(RuntimeError):
            infrastructure = True

        def gone(path):
            raise Gone("companion is gone")

        def crash(path):
            raise RuntimeError("crashed on this submission")
        steps = [{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                 {"op": "submit", "stop_if_accepted": False}, {"op": "hang"}]
        res = self.run_steps(steps, seconds=5, validate=gone)
        self.assertTrue(res["attempts"][0]["validator_unavailable"])
        self.assertFalse(res["submission"]["valid"])
        self.assertTrue(res["submission_check_unavailable"])
        shutil.rmtree(self.evidence)
        res = self.run_steps(steps, seconds=5, validate=crash)
        self.assertTrue(res["attempts"][0]["validator_error"])
        self.assertNotIn("validator_unavailable", res["attempts"][0])
        self.assertFalse(res["submission_check_unavailable"])   # a crash must not earn a rerun

    def test_bounds(self):
        slow = self.tmp / "slowpy"
        slow.write_text(f"#!/bin/sh\nexec {sys.executable} -c 'import time; time.sleep(8)'\n")
        slow.chmod(0o755)
        steps = [{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                 {"op": "write", "path": "submission/a.py", "text": GOOD},
                 {"op": "write", "path": "submission/b.py", "text": GOOD},
                 {"op": "submit", "stop_if_accepted": False}, {"op": "hang"}]
        res = self.run_steps(steps, seconds=6, submission_python={**self.PY, "max_files": 1})
        self.assertIn("REJECTED: 2 files match the Python syntax check, more than its file-count limit of 1",
                      self.log("submit")[0]["stdout"])
        shutil.rmtree(self.evidence)
        res = self.run_steps(steps, seconds=12, submission_python={"interpreter": str(slow), "timeout_sec": 1})
        self.assertIn("REJECTED: the Python syntax check did not finish within its time limit of 1 s",
                      self.log("submit")[-1]["stdout"])
        self.assertEqual(res["attempts"][0]["syntax_check"]["status"], "limit")

    def test_hook(self):
        script = ("import sys, zipfile\nok = zipfile.is_zipfile(sys.argv[1])\n"
                  "print('checking', sys.argv[1]); print('estimator.zip is not a zip archive' if not ok else 'fine')\n"
                  "sys.exit(0 if ok else 3)\n")
        hook = [{"argv": [sys.executable, "-c", script, "/work/submission/estimator.zip"], "name": "zipcheck"},
                {"argv": ["sh", "-c", "echo second"], "name": "second", "timeout_sec": 10}]
        steps = [{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                 {"op": "write", "path": "submission/estimator.zip", "text": "not a zip"},
                 {"op": "submit", "stop_if_accepted": False},
                 {"op": "run", "cmd": "cd submission && python3 -c \"import zipfile; zipfile.ZipFile('estimator.zip', 'w').close()\""},
                 {"op": "submit", "stop_if_accepted": False}, {"op": "finish"}, {"op": "hang"}]
        res = self.run_steps(steps, submission_check=hook)
        subs = self.log("submit")
        self.assertIn("REJECTED: zipcheck check failed (exit 3): checking ", subs[0]["stdout"])
        self.assertIn("| estimator.zip is not a zip archive", subs[0]["stdout"])
        self.assertIn("ACCEPTED: submission #2", subs[1]["stdout"])
        self.assertEqual([[c["status"] for c in a["submission_check"]] for a in res["attempts"]],
                         [["failed"], ["passed", "passed"]])
        self.assertTrue(all("seconds" in c for a in res["attempts"] for c in a["submission_check"]))

    def test_warnings_listed_after_verdict_and_nothing_written(self):
        sub = self.env.root / "work/submission"
        res = self.run_steps([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "write", "path": "submission/main.py", "text": "import vendor.lib\n"},
            {"op": "write", "path": "submission/vendor/lib.py", "text": GOOD},
            {"op": "write", "path": "submission/vendor/tests/bad_data.py", "text": BROKEN},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "run", "cmd": CHECK},
            {"op": "finish"}, {"op": "hang"}],
            submission_python={**self.PY, "files": ["*.py"], "warn_files": ["**/*.py"]})
        out = self.log("submit")[0]["stdout"].splitlines()
        i = next(k for k, l in enumerate(out) if l.startswith("ACCEPTED: submission #1 was accepted. (answer verified; "
                                                               "Python syntax check passed (1 file(s)))"))
        self.assertEqual(out[-1], "WARNING: 1 Python file(s) outside the checked set do not compile: "
                                  "vendor/tests/bad_data.py:3: IndentationError: unexpected indent")
        self.assertGreater(len(out) - 1, i)
        self.assertEqual(res["attempts"][0]["warning"], out[-1])
        self.assertEqual(res["attempts"][0]["syntax_check"]["warnings_total"], 1)
        self.assertIn("WARNING (not checked strictly) vendor/tests/bad_data.py:3", self.log("run")[0]["stdout"])
        # the checks (controller and caesrbench-check) created nothing under /work/submission
        self.assertEqual(sorted(p.relative_to(sub).as_posix() for p in sub.rglob("*")),
                         ["answer.txt", "main.py", "vendor", "vendor/lib.py", "vendor/tests",
                          "vendor/tests/bad_data.py"])

    def test_keep_submission_bytecode(self):
        res = self.run_steps([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "write", "path": "submission/__pycache__/x.pyc", "text": "abc"},
            {"op": "submit", "stop_if_accepted": False}, {"op": "finish"}, {"op": "hang"}],
            keep_submission_bytecode=True)
        self.assertIn("ACCEPTED: submission #1 was accepted. (answer verified)\n", self.log("submit")[0]["stdout"])
        a = res["attempts"][0]
        self.assertNotIn("dropped_bytecode", a)
        self.assertTrue((self.evidence / a["path"] / "__pycache__/x.pyc").is_file())
        self.assertIs(res["keep_submission_bytecode"], True)

    def test_format_rejection_gets_file_and_line(self):
        res = self.run_steps([
            {"op": "write", "path": "submission/answer.txt", "text": "41\n"},
            {"op": "write", "path": "submission/solution.py", "text": BROKEN},
            {"op": "submit", "stop_if_accepted": False}, {"op": "hang"}], seconds=5, submission_python=self.PY)
        self.assertIn("REJECTED: answer.txt says '41', expected a number that checks out; Python syntax check failed: "
                      "1 of 1 file(s) do not compile: solution.py:3: IndentationError", self.log("submit")[0]["stdout"])
        self.assertFalse(res["attempts"][0]["valid"])

    def test_direct_channel(self):
        self.env = DirectEnv(self.tmp / "container2")
        res = self.run_steps([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "write", "path": "submission/solution.py", "text": BROKEN},
            {"op": "submit", "stop_if_accepted": False}, {"op": "hang"}], seconds=5,
            submission_python=self.PY)
        self.assertEqual(res["attempts"][0]["syntax_check"]["channel"], "direct")
        self.assertGreaterEqual(self.env.argv_calls, 1)
        self.assertFalse(any("wb-syntax" in c for c in self.env.commands))


class GuestCheckTests(unittest.TestCase):
    def test_caesrbench_check(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            ctl, sub = d / "ctl", tree(d / "sub", {"a.py": GOOD, "deep/b.py": BROKEN})
            ctl.mkdir()
            env = {**os.environ, "CAESRBENCH_CONTROL_DIR": str(ctl), "CAESRBENCH_SUBMISSION_DIR": str(sub)}
            out = subprocess.run(["sh", str(GUEST / "caesrbench-check")], env=env, capture_output=True, text=True)
            self.assertEqual((out.returncode, out.stdout),
                             (0, "caesrbench-check: this task's submission is not checked for Python syntax.\n"))
            for files, rc, text in ((["*.py"], 0, "Python syntax check passed (1 file(s)"),
                                    (["**/*.py"], 1, "deep/b.py:3: IndentationError: unexpected indent")):
                opt = sc.normalize_python({"interpreter": sys.executable, "files": files})
                (ctl / sc.CONF_NAME).write_text(sc.conf_text(opt))
                out = subprocess.run(["sh", str(GUEST / "caesrbench-check")], env=env, capture_output=True, text=True)
                self.assertEqual(out.returncode, rc, out.stdout + out.stderr)
                self.assertIn(text, out.stdout)


class ExecArgvTests(unittest.TestCase):
    def test_environment_exec_argv(self):
        from caesrbench.agentpod import environment, podspec
        from caesrbench.agentpod.backend_common import ExecOutput
        calls = []

        class FakeKube:
            def exec(self, pod, argv, timeout=None, container=None, stdin=None):
                calls.append((pod, argv, timeout, container))
                return ExecOutput(0, b"x" * 50, b"", timed_out=len(calls) > 1)
        core = environment._AgentPodCore.__new__(environment._AgentPodCore)
        core.kube, core.pod_name, core.pod_uid = FakeKube(), "wb-ap-x", "uid"
        res = asyncio.run(core.exec_argv(["sh", "-c", "true"], 30, max_output_bytes=10))
        self.assertEqual((res.return_code, res.stdout), (0, "x" * 10))
        self.assertEqual(calls[0], ("wb-ap-x", ["sh", "-c", "true"], 30.0, podspec.MAIN_CONTAINER))
        self.assertEqual(asyncio.run(core.exec_argv(["true"], 5)).return_code, environment.TIMEOUT_RC)


if __name__ == "__main__":
    unittest.main()
