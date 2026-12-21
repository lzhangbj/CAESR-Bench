"""Model-free tests: the session loop never waits on a trace pull; trace pulls take
a directory tree in one stream; non-trace paths are excluded and recorded; the loop watchdog."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from caesrbench.agentpod import cli_adapters as ca
from caesrbench.agentpod import trace
from caesrbench.agentpod.environment import DOWNLOAD_LIST, _member_parts, safe_extract
from caesrbench.agentpod.session import run_session

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agentpod_session import LocalEnv, good_validator  # noqa: E402


class StreamEnv(LocalEnv):
    """LocalEnv with ``download_paths`` running the real ``DOWNLOAD_LIST`` script locally (tar over
    a pipe into :func:`safe_extract`). ``calls`` counts every exec and stream, like kubectl execs."""

    def __init__(self, root: Path):
        super().__init__(root)
        self.calls = 0
        self.block_listing = False
        self.listings = 0

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        self.calls += 1
        if "WB_LIST_END" in command:
            self.listings += 1
            if self.block_listing:
                await asyncio.Event().wait()          # a pull that never ends
        return await super().exec(command, cwd, env, timeout_sec, user)

    async def download_file(self, source_path, target_path):
        self.calls += 1
        return await super().download_file(source_path, target_path)

    async def download_paths(self, source_dir, rel_paths, target_dir, *, max_bytes=None, max_members=None,
                             timeout_sec=None):
        self.calls += 1
        rels = ["/".join(_member_parts(r)) for r in rel_paths]
        names: list = []

        def run():
            p = subprocess.Popen(["sh", "-c", DOWNLOAD_LIST, "wb", str(self.host(source_dir))],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            data = "".join(f"./{r}\n" for r in rels).encode()

            def feed():           # as kube.exec_stream_out: stdin from a thread (no pipe deadlock)
                p.stdin.write(data)
                p.stdin.close()
            threading.Thread(target=feed, daemon=True).start()
            res = safe_extract(p.stdout, Path(target_dir), max_bytes=max_bytes or (1 << 30),
                               max_members=max_members or 100000, names=names)
            rc = p.wait()
            res.update(names=names, rc=rc)
            return res
        return await asyncio.to_thread(run)


def hang_script(env, name):
    (env.root / "opt/caesrbench" / name).write_text(json.dumps({"steps": [{"op": "hang"}]}))
    return [sys.executable, "/opt/caesrbench/fake_agent.py", f"/opt/caesrbench/{name}", "--log-dir", "/logs/agent"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wb-ap-s13-"))
        self.env = StreamEnv(self.tmp / "container")
        self.evidence = self.tmp / "evidence"

    def tearDown(self):
        asyncio.run(self.env.kill_all())
        shutil.rmtree(self.tmp, ignore_errors=True)

    def events(self):
        return [json.loads(x) for x in (self.evidence / "events.jsonl").read_text().splitlines()]

    def first(self, name):
        return next(e for e in self.events() if e["event"] == name)


class BlockedPullTests(Base):
    def test_pull_blocking_forever_does_not_hold_the_session(self):
        """Every pull hangs: the kill, the restart, the reminder and the deadline still come on time,
        rounds are abandoned and recorded, result.json is written, cleanup runs."""
        self.env.block_listing = True
        calls = []

        def resume(code, message):
            calls.append(code)
            return hang_script(self.env, "b.json")
        t = time.monotonic()
        res = asyncio.run(run_session(
            self.env, hang_script(self.env, "a.json"), {}, 8, good_validator, self.evidence, resume,
            poll_interval=0.2, ack_grace=0.5, remind_lead=4, trace_interval=0.5, trace_round_seconds=1.0,
            final_trace_seconds=1.0, diagnostic_kill_cli_at=1.5))
        wall = time.monotonic() - t
        self.assertLess(wall, 8 + 6, wall)
        self.assertEqual((res["ended_by"], res["exit_reason"], res["error"]), ("deadline", "deadline", None))
        kill = self.first("diagnostic_cli_kill")
        self.assertTrue(1.5 <= kill["mono"] < 3.0, kill["mono"])
        self.assertEqual(calls, [137])
        self.assertLess(self.first("early_exit_resumed")["mono"], 4.0)
        self.assertTrue(4.0 <= self.first("remind_mark_set")["mono"] < 5.5)
        self.assertTrue(8.0 <= self.first("session_ended")["mono"] < 9.5)
        names = [e["event"] for e in self.events()]
        self.assertGreaterEqual(names.count("trace_round_abandoned"), 2)
        self.assertEqual(res["trace"]["final"]["status"], "abandoned")
        self.assertGreaterEqual(res["trace"]["abandoned"], 2)
        self.assertEqual(res["processes_stopped"]["why"], "deadline")
        self.assertTrue((self.evidence / "result.json").is_file())
        rounds = [json.loads(x) for x in (self.evidence / "trace_rounds.jsonl").read_text().splitlines()]
        self.assertTrue(rounds and rounds[-1]["final"] and rounds[-1]["status"] == "abandoned")
        # never two rounds at once: listings started <= rounds recorded
        self.assertLessEqual(self.env.listings, len(rounds))
        self.assertEqual(self.env.alive(), [])

    def test_final_pull_timeout_does_not_fail_or_delay_a_finish(self):
        self.env.block_listing = True
        (self.env.root / "opt/caesrbench/f.json").write_text(json.dumps({"steps": [
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "submit", "stop_if_accepted": False}, {"op": "finish"}, {"op": "hang"}]}))
        argv = [sys.executable, "/opt/caesrbench/fake_agent.py", "/opt/caesrbench/f.json", "--log-dir", "/logs/agent"]
        t = time.monotonic()
        res = asyncio.run(run_session(self.env, argv, {}, 60, good_validator, self.evidence, None,
                                      poll_interval=0.2, ack_grace=1.0, final_trace_seconds=1.5))
        self.assertLess(time.monotonic() - t, 15)
        self.assertEqual((res["ended_by"], res["error"], res["failure"]), ("finish", None, None))
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        self.assertEqual(res["trace"]["final"]["status"], "abandoned")
        self.assertIn("trace_pull_failed", [e["event"] for e in self.events()])


class StreamPullTests(Base):
    def make_tree(self, n=5000, excluded=300):
        logs = self.env.root / "logs/agent"
        for i in range(n):
            d = logs / "tree" / f"d{i % 50:02d}"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"f{i:05d}.json").write_text(json.dumps({"i": i}) + "\n")
        snap = logs / "opencode/xdg-data/opencode/snapshot/global/abc/objects"
        for i in range(excluded):
            d = snap / f"{i % 16:02x}"
            d.mkdir(parents=True, exist_ok=True)
            (d / f"obj{i}").write_bytes(b"x" * 100)
        (logs / "opencode/xdg-data/opencode/opencode.db").write_bytes(b"db" * 1000)
        os.symlink("/etc/passwd", logs / "tree" / "link")
        os.mkfifo(logs / "tree" / "fifo")

    def test_5000_files_in_a_bounded_number_of_execs(self):
        self.make_tree()
        before = self.env.calls
        res = asyncio.run(trace.pull(self.env, self.evidence))
        self.assertEqual(self.env.calls - before, 2, res)          # one listing, one tar stream
        self.assertEqual((res["execs"], res["fetched"], res["listed"], res["errors"]), (2, 5001, 5001, []))
        local = self.evidence / "agent_logs"
        self.assertTrue((local / "tree/d07/f00007.json").is_file())
        self.assertTrue((local / "opencode/xdg-data/opencode/opencode.db").is_file())
        self.assertFalse((local / "opencode/xdg-data/opencode/snapshot").exists())
        self.assertFalse((local / "tree/link").exists() or (local / "tree/fifo").exists())
        self.assertEqual(res["excluded"], [{"path": "opencode/xdg-data/opencode/snapshot", "files": 300,
                                            "bytes": res["excluded"][0]["bytes"]}])
        self.assertGreaterEqual(res["excluded"][0]["bytes"], 300 * 100)
        rec = json.loads((self.evidence / trace.EXCLUDED).read_text())
        self.assertEqual(rec["opencode/xdg-data/opencode/snapshot"]["files"], 300)
        # incremental: nothing changed -> listing only; one change -> one file
        again = asyncio.run(trace.pull(self.env, self.evidence))
        self.assertEqual((again["fetched"], again["execs"]), (0, 1))
        p = self.env.root / "logs/agent/tree/d03/f00003.json"
        p.write_text("changed and longer\n")
        third = asyncio.run(trace.pull(self.env, self.evidence))
        self.assertEqual(third["fetched"], 1)
        self.assertEqual((local / "tree/d03/f00003.json").read_text(), "changed and longer\n")

    def test_round_budget_defers_and_redacts(self):
        logs = self.env.root / "logs/agent"
        (logs / "big.bin").write_bytes(b"k" * 5000)
        fake = "sk-" + "x" * 28  # obviously fake, built at run time
        (logs / "small.txt").write_text(f"token {fake} here\n")
        res = asyncio.run(trace.pull(self.env, self.evidence, [fake], max_bytes=1000))
        self.assertEqual((res["fetched"], res["deferred"], res["deferred_bytes"]), (1, 1, 5000))
        self.assertEqual(res["deferred_paths"], ["big.bin"])
        self.assertEqual((self.evidence / "agent_logs/small.txt").read_text(), "token [REDACTED] here\n")
        res2 = asyncio.run(trace.pull(self.env, self.evidence, max_bytes=10000))
        self.assertEqual((res2["fetched"], res2["deferred"]), (1, 0))

    def test_exclusions_per_route_and_refusals(self):
        self.assertEqual(trace.exclusions_for("opencode"), ("opencode/xdg-data/opencode/snapshot",))
        self.assertEqual(trace.exclusions_for("codex"), ())
        self.assertEqual(trace.exclusions_for("fake"), trace.DEFAULT_EXCLUDE)
        for bad in ("../x", "a b", "x;rm"):
            with self.assertRaises(ValueError):
                trace.listing_script([bad])

    def test_session_pulls_in_background_and_records_rounds(self):
        self.make_tree(n=500, excluded=20)
        (self.env.root / "opt/caesrbench/s.json").write_text(json.dumps({"steps": [
            {"op": "write", "path": "submission/answer.txt", "text": "42\n"},
            {"op": "sleep", "seconds": 1.5},
            {"op": "submit", "stop_if_accepted": False}, {"op": "finish"}, {"op": "hang"}]}))
        argv = [sys.executable, "/opt/caesrbench/fake_agent.py", "/opt/caesrbench/s.json", "--log-dir", "/logs/agent"]
        res = asyncio.run(run_session(self.env, argv, {}, 60, good_validator, self.evidence, None,
                                      poll_interval=0.2, ack_grace=1.0, trace_interval=0.5))
        self.assertEqual(res["ended_by"], "finish")
        tr = res["trace"]
        self.assertEqual(tr["final"]["status"], "ok")
        self.assertGreaterEqual(tr["completed"], 2)
        self.assertEqual(tr["excluded"][0]["files"], 20)
        self.assertTrue((self.evidence / "agent_logs/tree/d01/f00001.json").is_file())
        self.assertTrue((self.evidence / "agent_logs/fake-agent.jsonl").is_file())


class SlowEnv(StreamEnv):
    """Polls hang (until kill_all) once ``hang_from`` has passed."""
    hang_from = None

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        if self.hang_from is not None and time.monotonic() >= self.hang_from and "submit.request" in command:
            await asyncio.Event().wait()
        return await super().exec(command, cwd, env, timeout_sec, user)

    async def kill_all(self):
        self.hang_from = None
        return await super().kill_all()


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wb-ap-s13w-"))
        self.env = SlowEnv(self.tmp / "container")
        self.evidence = self.tmp / "evidence"

    def tearDown(self):
        asyncio.run(self.env.kill_all())
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_stall_logged_and_taken_over_after_deadline(self):
        self.env.hang_from = time.monotonic() + 1.0
        t = time.monotonic()
        res = asyncio.run(run_session(self.env, hang_script(self.env, "w.json"), {}, 2, good_validator,
                                      self.evidence, None, poll_interval=0.2, ack_grace=0.5,
                                      watchdog_seconds=1.0, final_trace_seconds=2.0))
        self.assertLess(time.monotonic() - t, 10)
        ev = [json.loads(x) for x in (self.evidence / "events.jsonl").read_text().splitlines()]
        names = [e["event"] for e in ev]
        stall = ev[names.index("loop_stalled")]
        self.assertEqual(stall["step"], "poll")
        take = ev[names.index("watchdog_takeover")]
        self.assertTrue(2.0 <= take["mono"] < 4.0, take)
        self.assertEqual(res["ended_by"], "deadline")
        self.assertEqual(res["watchdog_takeover"]["step"], "poll")
        self.assertTrue(res["loop_stalls"])
        self.assertLess(names.index("watchdog_takeover"), names.index("session_ended"))


class OpenCodeConfigTests(unittest.TestCase):
    def test_snapshot_off(self):
        self.assertIs(ca.opencode_config("fireworks-ai/accounts/fireworks/models/kimi-k3")["snapshot"], False)


if __name__ == "__main__":
    unittest.main()
