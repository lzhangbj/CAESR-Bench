"""Model-free tests for agentpod session/trace/fake agent.

``LocalEnv`` stands in for ``AgentPodEnvironment``: a temp directory is the
container filesystem (``/work``, ``/opt/caesrbench``, ``/logs/agent`` mapped
below it), commands run with subprocess as the current user.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest

from caesrbench.agentpod import fake_agent, trace
from caesrbench.agentpod.session import NO_SUBMISSION_YET_TEXT, run_session

AGENTPOD = Path(fake_agent.__file__).resolve().parent
SECRET = "sk-" + "x" * 30  # obviously fake, built at run time
# cli_exit_text: the message a restarted CLI gets.
CLI_EXIT_HEAD = r"^Your CLI exited, but the session has not ended: (\d+ min )?\d+ s remain\. "
CLI_EXIT_SUB = re.compile(CLI_EXIT_HEAD + r"Processes you left running are still running\. "
                          r"If you stopped because you see nothing more to improve, make sure a "
                          r"submission has been accepted with caesrbench-submit and then end the session with "
                          r"caesrbench-finish\. Otherwise continue working on the task\.$")
CLI_EXIT_NOSUB = re.compile(CLI_EXIT_HEAD + r"The episode is still running, and so are processes you left "
                            r"running\. If you want to end the episode and the session, use caesrbench-finish\. "
                            r"Otherwise continue working on the task\.$")
_MAPPED = re.compile(r"(?<![\w.\-/])(/work|/opt/caesrbench|/logs/agent)(?=[/\s'\";:]|$)")


class LocalEnv:
    """Async subset of the AgentPodEnvironment API used by session/trace."""

    def __init__(self, root: Path):
        self.root = root
        self.marker = f"WB_LOCALENV={root}"
        for sub in ("work", "opt/caesrbench/bin", "logs/agent"):
            (root / sub).mkdir(parents=True, exist_ok=True)
        for name in ("caesrbench-submit", "caesrbench-finish", "caesrbench-time", "reminder.sh"):
            shutil.copy2(AGENTPOD / "guest" / name, root / "opt/caesrbench/bin" / name)
        shutil.copy2(AGENTPOD / "fake_agent.py", root / "opt/caesrbench/fake_agent.py")
        self.commands: list[str] = []

    def map(self, text: str) -> str:
        return _MAPPED.sub(lambda m: str(self.root) + m.group(1), text)

    def host(self, path: str) -> Path:
        return Path(self.map(path))

    def _run(self, command, env, timeout_sec):
        self.commands.append(command)
        full = {**os.environ, **(env or {}), "WB_LOCALENV": str(self.root),
                "CAESRBENCH_CONTROL_DIR": str(self.root / "work/.caesrbench"),
                "CAESRBENCH_SUBMIT_POLL": "0.1"}
        res = subprocess.run(["bash", "-c", self.map(command)], cwd=self.root / "work", env=full,
                             capture_output=True, text=True, timeout=timeout_sec)
        return SimpleNamespace(stdout=res.stdout, stderr=res.stderr, return_code=res.returncode)

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        return await asyncio.to_thread(self._run, command, env, timeout_sec)

    async def put_file_bytes(self, path, data):
        p = self.host(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    async def download_file(self, source_path, target_path):
        shutil.copy2(self.host(source_path), target_path)

    async def download_dir(self, source_dir, target_dir):
        shutil.copytree(self.host(source_dir), target_dir, dirs_exist_ok=True)

    def alive(self) -> list[int]:
        pids = []
        for d in Path("/proc").iterdir():
            if not d.name.isdigit() or int(d.name) == os.getpid():
                continue
            try:
                if self.marker.encode() in (d / "environ").read_bytes().split(b"\0"):
                    stat = (d / "stat").read_text()
                    if stat.rsplit(")", 1)[1].split()[0] != "Z":
                        pids.append(int(d.name))
            except OSError:
                continue
        return pids

    async def kill_all(self):
        for _ in range(5):
            pids = self.alive()
            if not pids:
                return
            for pid in pids:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
            await asyncio.sleep(0.05)


def good_validator(path: Path):
    f = path / "answer.txt"
    if not f.exists():
        return False, "answer.txt is missing"
    if f.read_text().strip() != "42":
        return False, f"answer.txt says {f.read_text().strip()!r}, expected a number that checks out"
    return True, "answer verified"


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wb-ap-session-"))
        self.env = LocalEnv(self.tmp / "container")
        self.evidence = self.tmp / "evidence"
        self.scripts = 0

    def tearDown(self):
        asyncio.run(self.env.kill_all())
        shutil.rmtree(self.tmp, ignore_errors=True)

    def argv(self, steps, exit_code=0):
        self.scripts += 1
        name = f"script{self.scripts}.json"
        (self.env.root / "opt/caesrbench" / name).write_text(
            json.dumps({"steps": steps, "exit_code": exit_code}))
        return [sys.executable, "/opt/caesrbench/fake_agent.py", f"/opt/caesrbench/{name}",
                "--log-dir", "/logs/agent"]

    def run_session(self, steps, seconds=20, **kw):
        kw.setdefault("poll_interval", 0.2)
        kw.setdefault("remind_lead", 600)
        kw.setdefault("ack_grace", 2.0)
        agent_env = kw.pop("agent_env", {"FAKE_API_KEY": SECRET})
        resume = kw.pop("resume", None)
        validate = kw.pop("validate", good_validator)
        return asyncio.run(run_session(self.env, self.argv(steps), agent_env, seconds, validate,
                                       self.evidence, resume, **kw))

    def events(self):
        return [json.loads(l) for l in (self.evidence / "events.jsonl").read_text().splitlines()]

    def copies(self):
        return sorted(p.name for p in (self.evidence / "submissions").iterdir() if p.is_dir())

    def fake_log(self):
        p = self.evidence / "agent_logs" / "fake-agent.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines()]

    def wait_for_first_poll(self) -> str:
        """Agent step command that returns once the session's first routine poll has completed.

        The poll's cost is not fixed (it scans /proc, which on a busy host running
        LocalEnv takes tenths of a second), so a fixed sleep cannot place a request between two polls.
        Used with ``poll_interval`` above the budget: there is then exactly one poll before the
        deadline, and a request made after it is seen only by the poll after the end."""
        orig = self.env.exec
        gate = self.env.root / "work/.caesrbench/test-first-poll-done"

        async def exec_(command, *a, **k):
            res = await orig(command, *a, **k)
            if "submit.request" in command and "submit.claimed" in command:   # the routine poll
                gate.parent.mkdir(parents=True, exist_ok=True)
                gate.touch()
            return res
        self.env.exec = exec_
        return "while [ ! -f .caesrbench/test-first-poll-done ]; do sleep 0.05; done"

    def assert_no_secret(self):
        for p in self.evidence.rglob("*"):
            if p.is_file():
                self.assertNotIn(SECRET.encode(), p.read_bytes(), str(p))
        for c in self.env.commands:
            self.assertNotIn(SECRET, c)

    def test_explicit_accepted_submit(self):
        res = self.run_session([
            {"op": "run", "cmd": 'test -n "$FAKE_API_KEY" && echo key-present'},
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "message", "text": "Done, submitting."},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "finish"},
            {"op": "hang"},
        ])
        self.assertEqual(res["exit_reason"], "finish")
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        self.assertEqual(res["submission"]["mode"], "explicit")
        self.assertTrue(res["submission"]["valid"])
        self.assertEqual(len(res["attempts"]), 1)
        self.assertLess(res["wall_seconds"], 10)
        self.assertEqual((self.evidence / res["submission"]["path"] / "answer.txt").read_text(), "42\n")
        log = self.fake_log()
        self.assertIn("key-present", log[1]["stdout"])
        submit = [r for r in log if r["event"] == "submit"][0]
        self.assertEqual(submit["code"], 0)
        self.assertIn("ACCEPTED", submit["stdout"])
        self.assertIn("The session is still running", submit["stdout"])
        finish = [r for r in log if r["event"] == "finish"][0]
        self.assertEqual(finish["code"], 0)
        self.assertIn("this ends the session", finish["stdout"])
        self.assertIn("last accepted submission #1 is final", finish["stdout"])
        self.assertIn("the session has ended", finish["stdout"])
        self.assertEqual(self.env.alive(), [])
        summary = json.loads((self.evidence / "summary.json").read_text())
        self.assertEqual(summary["format"], "caesrbench-fake-agent")
        self.assertEqual(summary["final_message"], "Done, submitting.")
        self.assertEqual(summary["submission_mode"], "explicit")
        self.assertEqual(summary["ended_by"], "finish")
        ev = self.events()
        self.assertTrue(all("mono" in e and "utc" in e for e in ev))
        self.assertEqual([e["mono"] for e in ev], sorted(e["mono"] for e in ev))
        self.assertIsNone(res["reminder"]["mark_set_utc"])
        self.assert_no_secret()

    def test_rejected_then_repaired(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "41\n"},
            {"op": "submit"},
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "submit"},
            {"op": "hang"},
        ], keep_all_submissions=False)   # copies removed: option off
        self.assertEqual(res["submission"]["mode"], "explicit")
        self.assertTrue(res["submission"]["valid"])
        self.assertEqual([a["valid"] for a in res["attempts"]], [False, True])
        self.assertEqual(res["ended_by"], "cli_exit")   # the fake agent exits after ACCEPTED
        self.assertEqual(res["final"], {"source": "explicit", "n": 2})
        self.assertEqual(self.copies(), ["02-explicit"])   # the rejected copy is not kept
        first = [r for r in self.fake_log() if r["event"] == "submit"][0]
        self.assertEqual(first["code"], 1)
        self.assertIn("REJECTED: answer.txt says '41'", first["stdout"])
        self.assertIn("submit again before the deadline", first["stdout"])
        self.assert_no_secret()

    def test_agent_exit_without_submit_auto_submits(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "run", "cmd": "sleep 300", "background": True},
            {"op": "exit", "code": 7},
        ])
        self.assertEqual(res["exit_reason"], "agent_exit")
        self.assertEqual(res["ended_by"], "cli_exit")
        self.assertEqual(res["final"], {"source": "auto_exit", "n": 1})
        self.assertEqual(res["submission"]["mode"], "auto_exit")
        self.assertTrue(res["submission"]["valid"])
        self.assertEqual(res["agent_runs"][0]["exit_code"], 7)
        self.assertEqual(self.env.alive(), [])  # background writer ended too
        self.assert_no_secret()

    def test_agent_exit_restarted_then_finish_or_limit(self):
        calls = []
        second = self.argv([{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                            {"op": "submit", "stop_if_accepted": False}, {"op": "finish"}, {"op": "hang"}])

        def resume(code):
            calls.append(code)
            return second

        res = self.run_session([{"op": "exit", "code": 3}], resume=resume)
        self.assertEqual(calls, [3])
        self.assertTrue(res["resumed"])
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual(res["submission"]["mode"], "explicit")
        self.assertEqual(len(res["agent_runs"]), 2)

        # every exit is restarted up to the limit (default 3), then the content is auto-submitted
        calls.clear()
        shutil.rmtree(self.evidence)
        third = self.argv([{"op": "exit", "code": 0}])

        async def resume_async(code):
            calls.append(code)
            return third

        res = self.run_session([{"op": "exit", "code": 5}], resume=resume_async)
        self.assertEqual(calls, [5, 0, 0])
        self.assertEqual(len(res["agent_runs"]), 4)
        self.assertEqual((res["ended_by"], res["early_exit_reason"], res["early_exit_resumes"]),
                         ("cli_exit", "resume_limit", 3))
        self.assertEqual(res["submission"]["mode"], "auto_exit")
        self.assertTrue(res["submission"]["valid"])  # answer.txt left by the previous run
        self.assert_no_secret()

    def test_deadline_with_hanging_agent(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "41\n"},
            {"op": "run", "cmd": "while :; do date >> /dev/null; sleep 0.1; done", "background": True},
            {"op": "hang"},
        ], seconds=2.5)
        self.assertEqual(res["exit_reason"], "deadline")
        self.assertEqual(res["ended_by"], "deadline")
        self.assertEqual(res["final"], {"source": "auto_deadline", "n": 1})
        self.assertEqual(res["submission"]["mode"], "auto_deadline")
        self.assertFalse(res["submission"]["valid"])
        self.assertGreaterEqual(res["submission"]["at_seconds"], 2.5)
        self.assertLess(res["wall_seconds"], 6)
        self.assertEqual(self.env.alive(), [])
        self.assertEqual(res["reminder"]["enabled"], False)  # budget <= lead
        self.assertIn("processes_ended", [e["event"] for e in self.events()])
        self.assert_no_secret()

    def test_reminder_mark_and_shown(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "sleep", "seconds": 1.6},
            {"op": "run", "cmd": "true"},
            {"op": "run", "cmd": "true"},
            {"op": "submit"},
        ], seconds=3, remind_lead=2)
        rem = res["reminder"]
        self.assertTrue(rem["enabled"])
        self.assertAlmostEqual(rem["mark_set_seconds"], 1.0, delta=0.5)
        self.assertIsNotNone(rem["shown_utc"])
        runs = [r for r in self.fake_log() if r["event"] == "run"]
        # the text carries the actual reminder lead of this session (a few seconds here)
        self.assertRegex(runs[0]["stderr"], r"^About [0-9.]+ minutes remain\. Make sure you have submitted at "
                                            r"least once with caesrbench-submit before the deadline\.\n$")
        self.assertEqual(runs[1]["stderr"], "")
        self.assertEqual(res["submission"]["mode"], "explicit")

    def test_submit_after_deadline_ignored(self):
        # One poll before the deadline (poll_interval > budget); the request made after it
        # is seen only by the poll after the deadline and must be ignored.
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "run", "cmd": self.wait_for_first_poll()},
            {"op": "submit"},
            {"op": "hang"},
        ], seconds=4, poll_interval=60.0)
        names = [e["event"] for e in self.events()]
        self.assertIn("submit_ignored_after_deadline", names)
        self.assertNotIn("submit_response", names)
        self.assertEqual(res["submission"]["mode"], "auto_deadline")
        self.assertEqual(len(res["attempts"]), 1)
        self.assertEqual(self.env.alive(), [])
        self.assert_no_secret()

    # ---- submitting and finishing are separate -------------------------
    def test_accepted_then_submit_again_final_is_second(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "write", "path": "submission/notes.txt", "text": "v2\n"},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "finish"},
            {"op": "hang"},
        ], keep_all_submissions=False)   # copies removed: option off
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual(res["final"], {"source": "explicit", "n": 2})
        self.assertEqual(res["submission"]["path"], "submissions/02-explicit")
        subs = res["submissions"]
        self.assertEqual([(x["n"], x["accepted"]) for x in subs], [(1, True), (2, True)])
        self.assertEqual(set(subs[0]), {"n", "at_sec", "accepted", "reason", "sha256", "bytes",
                                        "syntax_check", "submission_check", "dropped_bytecode"})
        self.assertEqual((subs[0]["bytes"], subs[1]["bytes"]), (3, 6))
        self.assertNotEqual(subs[0]["sha256"], subs[1]["sha256"])
        self.assertEqual(self.copies(), ["02-explicit"])   # one accepted copy on disk
        self.assertEqual((self.evidence / "submissions/02-explicit/notes.txt").read_text(), "v2\n")
        first = json.loads((self.evidence / "submissions/01-explicit.files.json").read_text())
        self.assertEqual([f["path"] for f in first["files"]], ["answer.txt"])
        self.assertEqual(first["sha256"], subs[0]["sha256"])
        self.assertEqual(res["attempts"][0]["removed"], "superseded")
        self.assertEqual([r["code"] for r in self.fake_log() if r["event"] == "submit"], [0, 0])
        self.assertEqual(self.env.alive(), [])

    def test_accepted_then_rejected_final_stays_first(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "write", "path": "submission/answer.txt", "text": "41\n"},
            {"op": "submit"},
            {"op": "finish"},
        ], keep_all_submissions=False)   # copies removed: option off
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        self.assertEqual([x["accepted"] for x in res["submissions"]], [True, False])
        self.assertEqual(self.copies(), ["01-explicit"])
        self.assertEqual((self.evidence / res["submission"]["path"] / "answer.txt").read_text(), "42\n")
        log = self.fake_log()
        second = [r for r in log if r["event"] == "submit"][1]
        self.assertEqual(second["code"], 1)
        self.assertIn("earlier accepted submission #1 still stands", second["stdout"])
        finish = [r for r in log if r["event"] == "finish"][0]
        self.assertIn("last accepted submission #1 is final", finish["stdout"])
        self.assertEqual(len(res["attempts"]), 2)   # finish did not submit again

    # ---- every submission copy is kept (default) -----------------------------
    def test_keep_all_default_every_copy_kept_final_last_accepted(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "41\n"},
            {"op": "submit"},                                            # 1 rejected
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "submit", "stop_if_accepted": False},                 # 2 accepted
            {"op": "write", "path": "submission/notes.txt", "text": "v3\n"},
            {"op": "submit", "stop_if_accepted": False},                 # 3 accepted (final)
            {"op": "write", "path": "submission/answer.txt", "text": "40\n"},
            {"op": "submit"},                                            # 4 rejected, after the final
            {"op": "finish"},
            {"op": "hang"},
        ])
        self.assertIs(res["keep_all_submissions"], True)
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual([a["valid"] for a in res["attempts"]], [False, True, True, False])
        self.assertEqual(res["final"], {"source": "explicit", "n": 3})       # last ACCEPTED, not the later rejected
        self.assertEqual(res["submission"]["path"], "submissions/03-explicit")
        self.assertTrue(res["submission"]["valid"])
        self.assertEqual(self.copies(), ["01-explicit", "02-explicit", "03-explicit", "04-explicit"])
        self.assertEqual([a["kept"] for a in res["attempts"]], [True, True, True, True])
        self.assertFalse([a for a in res["attempts"] if "removed" in a])
        self.assertNotIn("submission_copy_removed", [e["event"] for e in self.events()])
        sub = self.evidence / "submissions"
        self.assertEqual((sub / "01-explicit/answer.txt").read_text(), "41\n")
        self.assertEqual((sub / "02-explicit/answer.txt").read_text(), "42\n")
        self.assertFalse((sub / "02-explicit/notes.txt").exists())
        self.assertEqual((sub / "03-explicit/notes.txt").read_text(), "v3\n")
        self.assertEqual((sub / "04-explicit/answer.txt").read_text(), "40\n")
        for n in range(1, 5):                                            # every copy matches its file list
            listing = json.loads((sub / f"0{n}-explicit.files.json").read_text())
            self.assertEqual(listing["sha256"], res["attempts"][n - 1]["sha256"])
        finish = [r for r in self.fake_log() if r["event"] == "finish"][0]
        self.assertIn("last accepted submission #3 is final", finish["stdout"])
        self.assert_no_secret()

    def test_keep_all_off_records_setting_and_removes(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "write", "path": "submission/answer.txt", "text": "41\n"},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "write", "path": "submission/b.txt", "text": "b"},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "finish"},
            {"op": "hang"},
        ], keep_all_submissions=False)
        self.assertIs(res["keep_all_submissions"], False)
        self.assertEqual(res["final"], {"source": "explicit", "n": 3})
        self.assertEqual(self.copies(), ["03-explicit"])
        self.assertEqual([(a["kept"], a.get("removed")) for a in res["attempts"]],
                         [(False, "superseded"), (False, "rejected"), (True, None)])

    def test_keep_all_auto_submission_after_rejected(self):
        # Nothing accepted: the deadline's automatic submission is final; the rejected explicit copy stays.
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "41\n"},
            {"op": "submit"},
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "hang"},
        ], seconds=3)
        self.assertEqual(res["final"], {"source": "auto_deadline", "n": 2})
        self.assertEqual(self.copies(), ["01-explicit", "02-auto_deadline"])
        self.assertEqual([a["kept"] for a in res["attempts"]], [True, True])

    def test_finish_without_accepted_refused_nothing_submitted(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "finish"},
            {"op": "hang"},
        ], seconds=3)
        self.assertEqual(res["ended_by"], "deadline")      # the refused finish did not end the session
        self.assertEqual(res["finish_refused_no_submission"], 1)
        self.assertEqual(res["final"], {"source": "auto_deadline", "n": 1})
        self.assertTrue(res["submission"]["valid"])
        self.assertEqual(len(res["attempts"]), 1)          # only the automatic submission at the deadline
        finish = [r for r in self.fake_log() if r["event"] == "finish"][0]
        self.assertEqual(finish["code"], 5)
        self.assertEqual(finish["stdout"].strip().splitlines()[-1], NO_SUBMISSION_YET_TEXT)
        self.assertNotIn("the session has ended", finish["stdout"])
        ev = self.events()
        names = [e["event"] for e in ev]
        refused = [e for e in ev if e["event"] == "finish_refused_no_submission"]
        self.assertEqual([e["n"] for e in refused], [1])
        self.assertNotIn("finish_request", names)
        self.assertLess(names.index("session_ended"), names.index("submission_taken"))
        self.assertEqual(self.env.alive(), [])

    def test_finish_refused_after_rejected_submit(self):
        res = self.run_session([{"op": "finish"}, {"op": "submit"}, {"op": "finish"}, {"op": "exit", "code": 0}])
        self.assertEqual(res["finish_refused_no_submission"], 2)   # a rejected submission does not count
        self.assertEqual(res["ended_by"], "cli_exit")
        self.assertEqual(res["final"], {"source": "auto_exit", "n": 2})
        self.assertFalse(res["submission"]["valid"])
        # keep_all_submissions is on by default: the rejected explicit copy stays on the host.
        self.assertEqual(self.copies(), ["01-explicit", "02-auto_exit"])
        self.assertEqual([r["code"] for r in self.fake_log() if r["event"] == "finish"], [5, 5])

    def test_cli_exit_with_accepted_resume_failed_keeps_accepted(self):
        calls = []

        def resume(code):
            calls.append(code)
            return None
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "write", "path": "submission/answer.txt", "text": "41\n"},
            {"op": "exit", "code": 0},
        ], resume=resume)
        self.assertEqual(calls, [0])                 # restart attempted even with an accepted submission
        self.assertFalse(res["resumed"])
        self.assertEqual((res["early_exit"], res["early_exit_reason"]), (True, "resume_failed"))
        self.assertEqual(res["ended_by"], "cli_exit")
        self.assertEqual(res["exit_reason"], "agent_exit")
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        self.assertEqual(len(res["attempts"]), 1)   # the newer, unsubmitted content is ignored
        self.assertEqual((self.evidence / res["submission"]["path"] / "answer.txt").read_text(), "42\n")

    def test_deadline_keeps_accepted_ignores_newer_content(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "write", "path": "submission/answer.txt", "text": "41\n"},
            {"op": "run", "cmd": "while :; do date >> /dev/null; sleep 0.1; done", "background": True},
            {"op": "hang"},
        ], seconds=3)
        self.assertEqual(res["ended_by"], "deadline")
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        self.assertEqual(len(res["attempts"]), 1)
        self.assertEqual((self.evidence / res["submission"]["path"] / "answer.txt").read_text(), "42\n")
        self.assertEqual(self.env.alive(), [])
        names = [e["event"] for e in self.events()]
        self.assertLess(names.index("processes_ended"), names.index("session_end"))

    def test_finish_after_deadline_ignored(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "run", "cmd": self.wait_for_first_poll()},   # see test_submit_after_deadline_ignored
            {"op": "finish"},
            {"op": "hang"},
        ], seconds=4, poll_interval=60.0)
        names = [e["event"] for e in self.events()]
        self.assertIn("finish_ignored_after_deadline", names)
        self.assertNotIn("finish_response", names)
        self.assertEqual(res["ended_by"], "deadline")
        self.assertEqual(res["final"], {"source": "auto_deadline", "n": 1})
        self.assertEqual(self.env.alive(), [])

    def test_requests_after_finish_ignored(self):
        # Both requests in the same poll: the submit is served, the finish ends the
        # session; a submit request left afterwards is ignored.
        ctl = self.env.host("/work/.caesrbench")
        cmd = ('echo 42 > submission/answer.txt; '
               'echo \'{"nonce": "aaa"}\' > .caesrbench/submit.request; '
               'echo \'{"nonce": "bbb"}\' > .caesrbench/finish.request')
        orig = LocalEnv.kill_all

        async def kill_then_request(env_self):
            await orig(env_self)
            (ctl / "submit.request").write_text('{"nonce": "ccc"}\n')
        self.env.kill_all = kill_then_request.__get__(self.env)
        res = self.run_session([{"op": "run", "cmd": cmd}, {"op": "hang"}], ack_grace=0.5)
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        self.assertEqual(len(res["attempts"]), 1)
        self.assertIn("submit_ignored_after_end", [e["event"] for e in self.events()])

    def test_secret_redacted_even_if_agent_prints_it(self):
        res = self.run_session([
            {"op": "run", "cmd": 'echo "$FAKE_API_KEY"; echo "$FAKE_API_KEY" >&2'},
            {"op": "run", "cmd": 'printf "{\\"nonce\\": \\"%s\\"}" "$FAKE_API_KEY" > .caesrbench/submit.request'},
            {"op": "sleep", "seconds": 0.6},
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "submit"},
        ])
        self.assertEqual(res["submission"]["mode"], "explicit")
        self.assertIn("[REDACTED]", (self.evidence / "agent_logs/fake-agent.jsonl").read_text())
        self.assert_no_secret()


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wb-ap-trace-"))
        self.env = LocalEnv(self.tmp / "container")
        self.evidence = self.tmp / "evidence"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_incremental_pull_and_claude_summary(self):
        logs = self.env.root / "logs/agent"
        lines = [
            {"type": "system", "subtype": "init", "session_id": "s"},
            {"type": "assistant", "message": {"id": "m1", "content": [
                {"type": "text", "text": "Looking."}, {"type": "tool_use", "id": "t1", "name": "Bash"}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1"}]}},
            {"type": "assistant", "message": {"id": "m2", "content": [
                {"type": "tool_use", "id": "t2", "name": "Write"}]}},
            {"type": "assistant", "message": {"id": "m2", "content": [
                {"type": "tool_use", "id": "t3", "name": "Bash"}]}},
            {"type": "assistant", "message": {"id": "m3", "content": [{"type": "text", "text": "All done."}]}},
        ]
        (logs / "claude-code.txt").write_text("\n".join(json.dumps(l) for l in lines[:3]) + "\n")
        (logs / "sub").mkdir()
        (logs / "sub" / "notes.bin").write_bytes(b"\0" * 10)
        first = asyncio.run(trace.pull(self.env, self.evidence))
        self.assertEqual((first["listed"], first["fetched"]), (2, 2))
        again = asyncio.run(trace.pull(self.env, self.evidence))
        self.assertEqual(again["fetched"], 0)
        with (logs / "claude-code.txt").open("a") as fh:
            fh.write("\n".join(json.dumps(l) for l in lines[3:]) + "\n")
        third = asyncio.run(trace.pull(self.env, self.evidence))
        self.assertEqual(third["fetched"], 1)
        s = trace.summarise(self.evidence)
        self.assertEqual(s["format"], "claude-code")
        self.assertEqual((s["steps"], s["tool_calls"], s["final_message"]), (3, 3, "All done."))
        with (logs / "claude-code.txt").open("a") as fh:
            fh.write(json.dumps({"type": "result", "result": "Final answer.", "num_turns": 3}) + "\n")
        asyncio.run(trace.pull(self.env, self.evidence))
        self.assertEqual(trace.summarise(self.evidence)["final_message"], "Final answer.")
        self.assertTrue((self.evidence / "summary.json").exists())

    def test_unknown_format_and_missing_dir(self):
        shutil.rmtree(self.env.root / "logs/agent")
        self.assertEqual(asyncio.run(trace.pull(self.env, self.evidence))["listed"], 0)
        (self.env.root / "logs/agent").mkdir()
        (self.env.root / "logs/agent/out.log").write_text("plain text\n")
        asyncio.run(trace.pull(self.env, self.evidence))
        s = trace.summarise(self.evidence)
        self.assertEqual(s["format"], "unknown")
        self.assertEqual(s["files"], [{"path": "out.log", "bytes": 11}])
        self.assertIsNone(s["steps"])


class SecretHandlingTests(SessionTests):
    """redact only secret_env values; key scan of copied submissions; resume threshold."""

    def test_only_secret_env_values_redacted(self):
        plain = "/work/home/plain-value-visible"
        res = self.run_session([
            {"op": "run", "cmd": 'echo "$PLAIN_DIR"; echo "$FAKE_API_KEY"'},
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "submit"},
        ], agent_env={"FAKE_API_KEY": SECRET, "PLAIN_DIR": plain}, secret_env=("FAKE_API_KEY",))
        self.assertEqual(res["submission"]["mode"], "explicit")
        self.assertIsNone(res["failure"])
        logs = "".join(p.read_text() for p in (self.evidence / "agent_logs").rglob("*") if p.is_file())
        self.assertIn(plain, logs)
        self.assertIn("[REDACTED]", logs)
        self.assert_no_secret()

    def test_unknown_secret_name_refused(self):
        with self.assertRaises(ValueError):
            self.run_session([{"op": "submit"}], secret_env=("NOPE",))

    def test_secret_in_submission_fails_run_and_is_redacted(self):
        res = self.run_session([
            {"op": "run", "cmd": 'mkdir -p submission/sub && echo "42" > submission/answer.txt && '
                                 'echo "k=$FAKE_API_KEY $FAKE_API_KEY" > submission/sub/leak.txt'},
            {"op": "submit"},
        ], secret_env=("FAKE_API_KEY",))
        self.assertEqual(res["failure"], "secret_in_evidence")
        scan = res["key_scans"][0]
        self.assertEqual(scan["hits"], 2)
        self.assertEqual(scan["files"], {"sub/leak.txt": 2})
        leak = next((self.evidence / "submissions").rglob("leak.txt"))
        self.assertEqual(leak.read_text(), "k=[REDACTED] [REDACTED]\n")
        self.assertNotIn(SECRET, (self.evidence / "events.jsonl").read_text())
        self.assert_no_secret()

    def test_resume_skipped_when_too_little_time_left(self):
        calls = []

        def resume(code):
            calls.append(code)
            return None
        res = self.run_session([{"op": "message", "text": "bye"}], seconds=20, resume=resume,
                               resume_min_remaining=60)
        self.assertEqual(calls, [])
        self.assertFalse(res["resumed"])
        self.assertEqual((res["early_exit"], res["early_exit_reason"]), (True, "too_little_time"))
        self.assertEqual(res["submission"]["mode"], "auto_exit")
        self.assertIn("resume_skipped", [e["event"] for e in self.events()])

    def test_on_clock_start_gets_exact_deadline_before_agent(self):
        seen = []

        async def on_clock_start(epoch):
            # deadline.json is already in place, the agent has not started yet
            seen.append((epoch, json.loads(self.env.host("/work/.caesrbench/deadline.json").read_text()),
                         self.env.host("/logs/agent/agent-1.stdout").exists()))
        t0 = time.time()
        res = self.run_session([{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                                {"op": "submit"}, {"op": "hang"}], seconds=20, on_clock_start=on_clock_start)
        self.assertEqual(res["submission"]["mode"], "explicit")
        (epoch, deadline, agent_started), = seen
        self.assertIsInstance(epoch, float)
        self.assertLess(abs(epoch - (t0 + 20)), 2.0)
        self.assertEqual(deadline["deadline_epoch"], int(epoch))
        self.assertFalse(agent_started)
        names = [e["event"] for e in self.events()]
        self.assertLess(names.index("clock_start_notified"), names.index("agent_started"))

    def test_on_clock_start_failure_stops_before_agent(self):
        def boom(epoch):
            raise RuntimeError("front refused")
        res = self.run_session([{"op": "submit"}], seconds=20, on_clock_start=boom)
        self.assertEqual(res["exit_reason"], "error")
        self.assertIn("front refused", res["error"])
        self.assertEqual(res["agent_runs"], [])


class S6gSessionTests(unittest.TestCase):
    """tasks without submission and the companion end hook."""
    setUp = SessionTests.setUp
    tearDown = SessionTests.tearDown
    argv = SessionTests.argv
    run_session = SessionTests.run_session
    events = SessionTests.events
    fake_log = SessionTests.fake_log
    assert_no_secret = SessionTests.assert_no_secret

    def copies(self):
        root = self.evidence / "submissions"
        return sorted(p.name for p in root.iterdir()) if root.exists() else []

    def test_no_submission_submit_refused_then_finish(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "submit"},
            {"op": "finish"},
            {"op": "hang"},
        ], validate=None, has_submission=False)
        self.assertEqual((res["ended_by"], res["exit_reason"]), ("finish", "finish"))
        self.assertIs(res["has_submission"], False)
        self.assertIsNone(res["final"])
        self.assertEqual(res["submissions"], [])
        self.assertEqual(res["attempts"], [])
        self.assertEqual(res["submit_requests_refused"], 1)
        self.assertIsNone(res["submission"]["mode"])
        self.assertEqual(self.copies(), [])
        log = self.fake_log()
        submit = [r for r in log if r["event"] == "submit"][0]
        self.assertEqual(submit["code"], 4)
        self.assertTrue(submit["stdout"].strip().splitlines()[-1].startswith("NO SUBMISSION:"))
        self.assertIn("use caesrbench-finish to end the session", submit["stdout"])
        finish = [r for r in log if r["event"] == "finish"][0]
        self.assertEqual(finish["code"], 0)
        self.assertIn("This task has no submission", finish["stdout"])
        self.assertEqual(res["finish_refused_no_submission"], 0)   # served at once, nothing accepted
        names = [e["event"] for e in self.events()]
        self.assertIn("submit_refused_no_submission", names)
        self.assertNotIn("submission_taken", names)
        self.assertNotIn("submit_request", names)
        self.assertEqual(self.env.alive(), [])
        self.assert_no_secret()

    def test_no_submission_cli_exit_restarted_no_auto(self):
        called = []
        res = self.run_session([{"op": "write", "path": "submission/a.txt", "text": "x"}],
                               validate=None, has_submission=False,
                               resume=lambda code: called.append(code) or ["true"])
        self.assertEqual((res["ended_by"], res["exit_reason"]), ("cli_exit", "agent_exit"))
        self.assertEqual(called, [0, 0, 0])            # restarted up to the default limit
        self.assertTrue(res["resumed"])
        self.assertEqual((res["early_exit_reason"], res["early_exit_resumes"]), ("resume_limit", 3))
        self.assertIsNone(res["final"])
        self.assertEqual(res["submissions"], [])
        self.assertEqual(self.copies(), [])

    def test_no_submission_deadline_and_reminder_text(self):
        res = self.run_session([
            {"op": "sleep", "seconds": 1.6},
            {"op": "run", "cmd": "true"},
            {"op": "run", "cmd": "true"},
            {"op": "hang"},
        ], seconds=3, remind_lead=2, validate=None, has_submission=False)
        self.assertEqual(res["ended_by"], "deadline")
        self.assertIsNone(res["final"])
        self.assertEqual(self.copies(), [])
        self.assertIsNotNone(res["reminder"]["shown_utc"])
        runs = [r for r in self.fake_log() if r["event"] == "run"]
        self.assertEqual(runs[0]["stderr"], "About 10 minutes remain. The session ends at the deadline.\n")
        self.assertEqual(runs[1]["stderr"], "")
        self.assertEqual(self.env.alive(), [])

    def test_validate_required_with_submission(self):
        with self.assertRaises(ValueError):
            self.run_session([{"op": "exit"}], validate=None)

    def test_companion_end_auto_submits_when_nothing_accepted(self):
        asked = []

        def end_requested():
            # Counted, not timed: a poll's cost varies with the host (/proc scan).
            asked.append(1)
            return ("sim", "world_ended") if len(asked) >= 3 else None
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "hang"},
        ], end_requested=end_requested)
        self.assertEqual((res["ended_by"], res["exit_reason"]), ("companion", "companion"))
        self.assertEqual(res["companion_end"]["companion"], "sim")
        self.assertEqual(res["companion_end"]["reason"], "world_ended")
        self.assertEqual(res["final"], {"source": "auto_finish", "n": 1})
        self.assertTrue(res["submission"]["valid"])
        self.assertEqual(len(asked), 3)    # asked every poll iteration, and the first answer ends it
        ev = self.events()
        names = [e["event"] for e in ev]
        end = [e for e in ev if e["event"] == "companion_end_requested"][0]
        self.assertEqual((end["companion"], end["reason"]), ("sim", "world_ended"))
        # processes are ended before the automatic submission is copied
        self.assertLess(names.index("processes_ended"), names.index("submission_taken"))
        self.assertEqual(res["processes_stopped"]["why"], "companion")
        self.assertEqual(self.env.alive(), [])

    def test_companion_end_without_submission_task(self):
        res = self.run_session([{"op": "hang"}], validate=None, has_submission=False,
                               end_requested=lambda: "episode over")
        self.assertEqual(res["ended_by"], "companion")
        self.assertEqual(res["companion_end"]["companion"], None)
        self.assertIsNone(res["final"])
        self.assertEqual(self.copies(), [])
        self.assertEqual(self.env.alive(), [])

    def test_end_requested_error_recorded_once(self):
        def boom():
            raise RuntimeError("watcher broke")
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "sleep", "seconds": 1.0},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "finish"},
            {"op": "hang"},
        ], end_requested=boom)
        self.assertEqual(res["ended_by"], "finish")
        errs = [e for e in self.events() if e["event"] == "end_requested_error"]
        self.assertEqual(len(errs), 1)
        self.assertIn("watcher broke", errs[0]["error"])
        self.assertIsNone(res["companion_end"])
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})


class ScanTests(unittest.TestCase):
    def test_scan_and_redact_counts_only(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "a").mkdir()
            (root / "a/x.bin").write_bytes(b"\0" + SECRET.encode() * 3)
            (root / "clean.txt").write_text("nothing")
            (root / "link").symlink_to(root / "a/x.bin")
            out = trace.scan_and_redact(root, [SECRET, "short"])
            self.assertEqual(out, {"files_scanned": 2, "hits": 3, "files": {"a/x.bin": 3}})
            self.assertNotIn(SECRET, json.dumps(out))
            self.assertEqual((root / "a/x.bin").read_bytes(), b"\0" + b"[REDACTED]" * 3)
            self.assertEqual(trace.scan_and_redact(root, [SECRET])["hits"], 0)

class SkippedEntriesTests(SessionTests):
    """What the copy of /work/submission left out (links, special files) reaches the validator."""

    STEPS = [{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
             {"op": "submit", "stop_if_accepted": False}, {"op": "finish"}, {"op": "hang"}]

    def setUp(self):
        super().setUp()
        plain = self.env.download_dir

        async def download_dir(source_dir, target_dir):
            await plain(source_dir, target_dir)
            return {"files": 1, "dirs": 1, "bytes": 3, "skipped": ["./b/link", "./a.sock"]}
        self.env.download_dir = download_dir

    def test_one_argument_validator_unchanged(self):
        res = self.run_session(self.STEPS)
        att = res["attempts"][0]
        self.assertTrue(att["valid"])
        self.assertEqual(att["skipped_count"], 2)
        listing = json.loads((self.evidence / att["skipped"]).read_text())
        self.assertEqual(listing, ["./a.sock", "./b/link"])

    def test_two_argument_validator_gets_the_list(self):
        seen = []

        def validate(path, info):
            seen.append(info)
            return (not info["skipped"], "links are not allowed" if info["skipped"] else "ok")
        res = self.run_session(self.STEPS, validate=validate)
        self.assertEqual(seen[0]["skipped"], ["./a.sock", "./b/link"])
        self.assertEqual((seen[0]["files"], seen[0]["bytes"]), (1, 3))
        self.assertFalse(res["attempts"][0]["valid"])
        self.assertEqual(res["attempts"][0]["reason"], "links are not allowed")

    def test_reject_skipped_option(self):
        called = []

        def validate(path):
            called.append(path)
            return True, "ok"
        res = self.run_session(self.STEPS, validate=validate, reject_skipped=True)
        self.assertEqual(called, [])
        self.assertFalse(res["attempts"][0]["valid"])
        self.assertIn("2 symbolic link(s)", res["attempts"][0]["reason"])
        self.assertIn("./b/link", res["attempts"][0]["reason"])
        submit = [r for r in self.fake_log() if r["event"] == "submit"][0]
        self.assertIn("REJECTED", submit["stdout"])


class NoEarlyEndTests(unittest.TestCase):
    """the agent may not end the session before the last ``finish_lead`` seconds."""
    setUp, tearDown, argv = SessionTests.setUp, SessionTests.tearDown, SessionTests.argv
    run_session, events, fake_log = SessionTests.run_session, SessionTests.events, SessionTests.fake_log

    def deadline_json(self):
        return json.loads((self.env.root / "work/.caesrbench/deadline.json").read_text())

    def test_finish_refused_then_served_inside_window(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "finish"},
            {"op": "run", "cmd": "caesrbench-time"},
            {"op": "sleep", "seconds": 5.5},
            {"op": "run", "cmd": "true"},
            {"op": "finish"},
            {"op": "hang"},
        ], seconds=9, finish_lead=3, remind_lead=3)
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        self.assertEqual(res["finish_lead"], 3.0)
        self.assertEqual(res["finish_refused_early"], 1)
        self.assertEqual((res["early_exit_resumes"], res["early_exit"], res["early_exit_reason"]), (0, False, None))
        log = self.fake_log()
        first, second = [r for r in log if r["event"] == "finish"]
        self.assertEqual(first["code"], 5)
        self.assertNotIn("this ends the session now", first["stdout"])
        self.assertEqual(first["stdout"].strip().splitlines()[-1],
                         "NOT YET: the session runs until the deadline and cannot be ended now. Your last "
                         "accepted submission (#1) stays in effect. Keep checking and improving your result; "
                         "submit again if you think the new version is better.")
        self.assertEqual(second["code"], 0)
        self.assertIn("the session has ended", second["stdout"])
        runs = [r for r in log if r["event"] == "run"]
        self.assertNotIn("finishing possible", runs[0]["stdout"])      # no countdown to the finish window
        self.assertIn("About 0.1 minutes remain. Make sure you have submitted at least once with "
                      "caesrbench-submit before the deadline.", runs[1]["stderr"])
        self.assertNotIn("caesrbench-finish", runs[1]["stderr"])
        ev = [e for e in self.events() if e["event"] == "finish_refused_early"]
        self.assertEqual(len(ev), 1)
        self.assertGreater(ev[0]["remaining_seconds"], 3)
        self.assertIn("finish_epoch", self.deadline_json())
        self.assertEqual(self.deadline_json()["deadline_epoch"] - self.deadline_json()["finish_epoch"], 3)

    def test_not_yet_without_accepted_submission(self):
        res = self.run_session([{"op": "finish"}, {"op": "hang"}], seconds=4, finish_lead=2, remind_lead=600)
        finish = [r for r in self.fake_log() if r["event"] == "finish"][0]
        self.assertEqual(finish["code"], 5)
        self.assertIn("Nothing has been accepted yet: submit with caesrbench-submit.", finish["stdout"])
        self.assertEqual(res["ended_by"], "deadline")
        self.assertEqual(res["final"]["source"], "auto_deadline")

    def test_cli_exit_resumed_with_message_up_to_limit(self):
        calls = []

        def resume(code, message=None):
            calls.append((code, message))
            return self.argv([{"op": "exit", "code": 7}])
        res = self.run_session([{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                                {"op": "submit", "stop_if_accepted": False}, {"op": "exit", "code": 3}],
                               seconds=40, finish_lead=20, resume=resume, early_exit_resumes=2)
        self.assertEqual([c for c, _ in calls], [3, 7])
        for _, msg in calls:
            self.assertRegex(msg, r"^Your CLI exited, but the session has not ended: it runs until the deadline, "
                                  r"and (\d+ min )?\d+ s remain\. Continue working on the task\. Your last accepted "
                                  r"submission \(#1\) stays in effect\. Keep checking and improving your result; "
                                  r"submit again with caesrbench-submit if you think the new version is better\. Run "
                                  r"caesrbench-time to see the time remaining\.$")
        self.assertEqual(res["ended_by"], "cli_exit")
        self.assertEqual(len(res["agent_runs"]), 3)
        self.assertEqual((res["early_exit_resumes"], res["early_exit"], res["early_exit_reason"]),
                         (2, True, "resume_limit"))
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        self.assertTrue(res["resumed"])
        self.assertEqual([e["count"] for e in self.events() if e["event"] == "early_exit_resumed"], [1, 2])
        self.assertLess(res["wall_seconds"], 20)

    def test_one_argument_resume_and_resume_failed(self):
        calls = []

        def resume(code):
            calls.append(code)
            return self.argv([{"op": "exit", "code": 1}]) if len(calls) == 1 else None
        res = self.run_session([{"op": "exit", "code": 0}], seconds=40, finish_lead=20, resume=resume)
        self.assertEqual(calls, [0, 1])
        self.assertEqual((res["early_exit_resumes"], res["early_exit_reason"]), (1, "resume_failed"))
        self.assertTrue(res["early_exit"])
        self.assertEqual(res["final"]["source"], "auto_exit")

    def test_no_resume_function(self):
        res = self.run_session([{"op": "exit", "code": 0}], seconds=40, finish_lead=20)
        self.assertEqual(res["ended_by"], "cli_exit")
        self.assertEqual((res["early_exit"], res["early_exit_reason"], res["early_exit_resumes"]),
                         (True, "no_resume", 0))
        self.assertLess(res["wall_seconds"], 15)

    def test_exit_inside_window_gets_cli_exit_text(self):
        calls = []

        def resume(code, message=None):
            calls.append(message)
            return None
        res = self.run_session([{"op": "sleep", "seconds": 2.5}, {"op": "exit", "code": 0}], seconds=6,
                               finish_lead=4, resume=resume)
        self.assertEqual(len(calls), 1)           # inside the window: the general restart message
        self.assertRegex(calls[0], CLI_EXIT_SUB)
        self.assertEqual((res["early_exit"], res["early_exit_reason"], res["early_exit_resumes"]),
                         (True, "resume_failed", 0))
        self.assertFalse(res["resumed"])

    def test_no_submission_task_is_exempt(self):
        res = self.run_session([{"op": "finish"}, {"op": "hang"}], seconds=30, finish_lead=20, validate=None,
                               has_submission=False)
        self.assertEqual(res["ended_by"], "finish")
        self.assertIsNone(res["finish_lead"])
        self.assertEqual(res["finish_refused_early"], 0)
        self.assertNotIn("finish_epoch", self.deadline_json())

    def test_finish_lead_none_is_unchanged(self):
        res = self.run_session([{"op": "run", "cmd": "caesrbench-time"},
                                {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                                {"op": "submit", "stop_if_accepted": False}, {"op": "finish"}, {"op": "hang"}],
                               seconds=30)
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual((res["finish_lead"], res["finish_refused_early"], res["early_exit_resumes"],
                          res["early_exit"], res["early_exit_reason"]), (None, 0, 0, False, None))
        self.assertNotIn("finish_epoch", self.deadline_json())
        log = self.fake_log()
        self.assertNotIn("finishing possible", log[1]["stdout"])
        self.assertIn("this ends the session now", [r for r in log if r["event"] == "finish"][0]["stdout"])

    def test_seconds_within_finish_lead(self):
        res = self.run_session([{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                                {"op": "submit", "stop_if_accepted": False}, {"op": "finish"}, {"op": "hang"}],
                               seconds=5, finish_lead=10)
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual(res["finish_refused_early"], 0)
        self.assertNotIn("finish_epoch", self.deadline_json())

    def test_texts(self):
        from caesrbench.agentpod import session as s
        self.assertEqual(s.duration_text(2292), "38 min 12 s")
        self.assertEqual(s.duration_text(45.4), "45 s")
        self.assertEqual(s.minutes_text(600), "10")
        self.assertEqual(s.not_yet_text(2892, 600, None),
                         "NOT YET: the session runs until the deadline and cannot be ended now. Nothing has "
                         "been accepted yet: submit with caesrbench-submit. Keep checking and improving your "
                         "result; submit again if you think the new version is better.")
        self.assertEqual(s.remind_text_finish(600),
                         "About 10 minutes remain. Make sure you have submitted at least once with "
                         "caesrbench-submit before the deadline.")
        for text in (s.not_yet_text(2892, 600, 3), s.early_exit_text(2892, 600, 3), s.remind_text_finish(600)):
            self.assertNotIn("last 10 minutes", text)        # nothing that names the finish window
            self.assertNotIn("until then", text)


class FinishOnlyTests(unittest.TestCase):
    """caesrbench-finish (after an accepted submission) is the only early end;
    a CLI exit is restarted with cli_exit_text."""
    setUp, tearDown, argv = SessionTests.setUp, SessionTests.tearDown, SessionTests.argv
    run_session, events, fake_log = SessionTests.run_session, SessionTests.events, SessionTests.fake_log
    copies = S6gSessionTests.copies

    def test_finish_refused_then_served_after_submit(self):
        res = self.run_session([
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "finish"},
            {"op": "submit", "stop_if_accepted": False},
            {"op": "finish"},
            {"op": "hang"},
        ])
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        self.assertEqual(res["finish_refused_no_submission"], 1)
        self.assertEqual(len(res["attempts"]), 1)
        first, second = [r for r in self.fake_log() if r["event"] == "finish"]
        self.assertEqual(first["code"], 5)
        self.assertEqual(first["stdout"].strip().splitlines()[-1], NO_SUBMISSION_YET_TEXT)
        self.assertEqual(second["code"], 0)
        self.assertIn("last accepted submission #1 is final", second["stdout"])
        names = [e["event"] for e in self.events()]
        # nothing was copied out at the refusal
        self.assertLess(names.index("finish_refused_no_submission"), names.index("submit_request"))
        self.assertLess(names.index("submit_request"), names.index("submission_taken"))
        self.assertEqual(names.count("submission_taken"), 1)
        self.assertLess(res["wall_seconds"], 10)

    def test_cli_exit_with_accepted_restarted_then_finish(self):
        calls = []

        def resume(code, message):
            calls.append((code, message))
            return self.argv([{"op": "finish"}, {"op": "hang"}])
        res = self.run_session([{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                                {"op": "submit"}], resume=resume)   # exits 0 after ACCEPTED
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], 0)
        self.assertRegex(calls[0][1], CLI_EXIT_SUB)
        self.assertEqual(res["ended_by"], "finish")
        self.assertTrue(res["resumed"])
        self.assertEqual((res["early_exit_resumes"], res["early_exit"], res["early_exit_reason"]), (1, False, None))
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        self.assertEqual(len(res["agent_runs"]), 2)
        self.assertEqual([r["code"] for r in self.fake_log() if r["event"] == "finish"], [0])

    def test_restart_limit_reached(self):
        calls = []

        def resume(code, message):
            calls.append(code)
            return self.argv([{"op": "exit", "code": 9}])
        res = self.run_session([{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                                {"op": "exit", "code": 4}], resume=resume, early_exit_resumes=2)
        self.assertEqual(calls, [4, 9])
        self.assertEqual(len(res["agent_runs"]), 3)
        self.assertEqual((res["ended_by"], res["early_exit"], res["early_exit_reason"], res["early_exit_resumes"]),
                         ("cli_exit", True, "resume_limit", 2))
        self.assertTrue(res["resumed"])
        self.assertEqual(res["final"], {"source": "auto_exit", "n": 1})
        self.assertTrue(res["submission"]["valid"])
        end = [e for e in self.events() if e["event"] == "early_exit_end"]
        self.assertEqual([e["reason"] for e in end], ["resume_limit"])

    def test_no_resume_function(self):
        res = self.run_session([{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                                {"op": "submit", "stop_if_accepted": False}, {"op": "exit", "code": 0}])
        self.assertEqual((res["ended_by"], res["early_exit"], res["early_exit_reason"], res["early_exit_resumes"]),
                         ("cli_exit", True, "no_resume", 0))
        self.assertFalse(res["resumed"])
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        self.assertEqual(len(res["attempts"]), 1)

    def test_resume_min_remaining_skips_restart(self):
        calls = []

        def resume(code, message):
            calls.append(code)
            return self.argv([{"op": "hang"}])
        res = self.run_session([{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                                {"op": "submit"}], seconds=20, resume=resume, resume_min_remaining=60)
        self.assertEqual(calls, [])
        self.assertFalse(res["resumed"])
        self.assertEqual((res["ended_by"], res["early_exit"], res["early_exit_reason"], res["early_exit_resumes"]),
                         ("cli_exit", True, "too_little_time", 0))
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        skipped = [e for e in self.events() if e["event"] == "resume_skipped"]
        self.assertEqual(len(skipped), 1)
        self.assertEqual(skipped[0]["min_remaining"], 60.0)

    def test_no_submission_finish_at_once(self):
        res = self.run_session([{"op": "finish"}, {"op": "hang"}], validate=None, has_submission=False)
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual(res["finish_refused_no_submission"], 0)
        self.assertEqual([r["code"] for r in self.fake_log() if r["event"] == "finish"], [0])
        self.assertIsNone(res["final"])
        self.assertLess(res["wall_seconds"], 10)

    def test_no_submission_cli_exit_restarted_with_its_wording(self):
        calls = []

        def resume(code, message):
            calls.append(message)
            return self.argv([{"op": "finish"}, {"op": "hang"}])
        res = self.run_session([{"op": "exit", "code": 2}], validate=None, has_submission=False, resume=resume)
        self.assertEqual(len(calls), 1)
        self.assertRegex(calls[0], CLI_EXIT_NOSUB)
        self.assertNotIn("submi", calls[0])
        self.assertEqual(res["ended_by"], "finish")
        self.assertTrue(res["resumed"])
        self.assertEqual(res["early_exit_resumes"], 1)
        self.assertIsNone(res["final"])
        self.assertEqual(self.copies(), [])


class ContainerClockTests(unittest.TestCase):
    """deadline.json carries the deadline in container-clock terms (node clocks can differ)."""

    def test_offset(self):
        from caesrbench.agentpod.session import container_clock_offset as off
        r = off("1794380423.500000000\n", 1794380400.0, 1794380401.0)      # 23 s ahead
        self.assertEqual(r["applied_seconds"], 23)
        self.assertAlmostEqual(r["measured_seconds"], 23.0, places=3)
        self.assertEqual(off("noise\n1794380380.5\n", 1794380400.0, 1794380401.0)["applied_seconds"], -20)
        self.assertEqual(off("1794380401.2\n", 1794380400.0, 1794380401.0)["applied_seconds"], 0)   # noise
        self.assertEqual(off("1794380423.%N\n", 1794380400.0, 1794380401.0)["applied_seconds"], 22)  # no %N
        for out, a, b in (("", 1.0, 2.0), ("ok\n", 1.0, 2.0),
                          ("1794390000.0\n", 1794380400.0, 1794380401.0),       # implausible
                          ("1794380430.0\n", 1794380400.0, 1794380420.0)):      # too slow
            r = off(out, a, b)
            self.assertEqual(r["applied_seconds"], 0)
            self.assertIn("note", r)


if __name__ == "__main__":
    unittest.main()
