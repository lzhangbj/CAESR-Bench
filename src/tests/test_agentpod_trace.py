"""Model-free tests for trace.summarise: Codex exec JSON and Harbor's unified trajectory."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from caesrbench.agentpod import trace

CODEX_STDOUT = [
    {"type": "thread.started", "thread_id": "t-1"},
    {"type": "turn.started"},
    {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": "Looking.\n"}},
    {"type": "item.started", "item": {"id": "item_1", "type": "command_execution", "command": "ls",
                                      "status": "in_progress"}},
    {"type": "item.completed", "item": {"id": "item_1", "type": "command_execution", "command": "ls",
                                        "exit_code": 0, "status": "completed"}},
    {"type": "item.completed", "item": {"id": "item_2", "type": "reasoning", "text": "think"}},
    {"type": "item.completed", "item": {"id": "item_3", "type": "file_change", "changes": []}},
    {"type": "item.completed", "item": {"id": "item_4", "type": "agent_message", "text": "Submitting now.\n"}},
    {"type": "item.started", "item": {"id": "item_5", "type": "command_execution", "command": "caesrbench-submit"}},
]

RESULT = {"wall_seconds": 50.5, "exit_reason": "accepted_submission",
          "submission": {"at_seconds": 48.0, "mode": "explicit", "valid": True}}


def _trajectory(agent: str) -> dict:
    return {"schema_version": "ATIF-v1.7", "session_id": "s", "agent": {"name": agent, "version": "1"},
            "steps": [
                {"step_id": 1, "source": "system", "message": "sys"},
                {"step_id": 2, "source": "user", "message": "task"},
                {"step_id": 3, "source": "agent", "message": "Plan.",
                 "tool_calls": [{"tool_call_id": "a", "function_name": "exec", "arguments": {}},
                                {"tool_call_id": "b", "function_name": "exec", "arguments": {}}]},
                {"step_id": 4, "source": "agent", "message": [{"type": "text", "text": "Done, submitting."}],
                 "tool_calls": [{"tool_call_id": "c", "function_name": "exec", "arguments": {}}]},
                {"step_id": 5, "source": "agent", "message": "", "tool_calls": []},
            ]}


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.ev = Path(self._tmp.name) / "run"
        (self.ev / "agent_logs/sessions").mkdir(parents=True)
        (self.ev / "agent_logs/agent-1.stdout").write_text(
            "not json\n" + "\n".join(json.dumps(r) for r in CODEX_STDOUT) + "\n")
        # Codex rollout records must not be mistaken for another format.
        (self.ev / "agent_logs/sessions/rollout.jsonl").write_text(
            json.dumps({"type": "session_meta", "payload": {}}) + "\n"
            + json.dumps({"type": "response_item", "payload": {"type": "message"}}) + "\n")
        (self.ev / "result.json").write_text(json.dumps(RESULT))

    def tearDown(self):
        self._tmp.cleanup()

    def test_codex_native_logs(self):
        s = trace.summarise(self.ev)
        self.assertEqual((s["format"], s["source"]), ("codex", "agent_logs"))
        # tool items: item_1, item_3, item_5; agent messages: item_0, item_4; reasoning ignored
        self.assertEqual((s["steps"], s["tool_calls"]), (5, 3))
        self.assertEqual(s["final_message"], "Submitting now.")
        self.assertEqual((s["wall_seconds"], s["submit_seconds"], s["exit_reason"], s["submission_mode"]),
                         (50.5, 48.0, "accepted_submission", "explicit"))
        self.assertTrue((self.ev / "summary.json").is_file())

    def test_trajectory_preferred_and_out_dir(self):
        (self.ev / "trajectory.json").write_text(json.dumps(_trajectory("codex")))
        out = Path(self._tmp.name) / "elsewhere"
        s = trace.summarise(self.ev, out)
        self.assertEqual((s["format"], s["source"]), ("codex", "trajectory.json"))
        self.assertEqual((s["steps"], s["tool_calls"], s["final_message"]), (3, 3, "Done, submitting."))
        self.assertEqual(json.loads((out / "summary.json").read_text()), s)
        self.assertFalse((self.ev / "summary.json").exists())

    def test_trajectory_serves_claude_too(self):
        (self.ev / "agent_logs/agent-1.stdout").write_text(json.dumps(
            {"type": "assistant", "message": {"id": "m1", "content": [{"type": "text", "text": "native"}]}}) + "\n")
        self.assertEqual(trace.summarise(self.ev)["format"], "claude-code")
        (self.ev / "trajectory.json").write_text(json.dumps(_trajectory("claude-code")))
        s = trace.summarise(self.ev)
        self.assertEqual((s["format"], s["source"], s["final_message"]), ("claude-code", "trajectory.json",
                                                                         "Done, submitting."))

    def test_broken_trajectory_falls_back(self):
        (self.ev / "trajectory.json").write_text("{not json")
        self.assertEqual(trace.summarise(self.ev)["source"], "agent_logs")
        (self.ev / "trajectory.json").write_text(json.dumps({"steps": "no"}))
        self.assertEqual(trace.summarise(self.ev)["format"], "codex")


if __name__ == "__main__":
    unittest.main()
