"""Model-free tests for the classification of agent CLI exits and the provider-error restart
rule (no model calls; the session tests use the local fake environment and the fake agent)."""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

from caesrbench.agentpod import conformance
from caesrbench.agentpod import exit_class as xc
from caesrbench.agentpod.session import provider_error_text, run_session

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agentpod_session import CLI_EXIT_SUB, SECRET, LocalEnv, good_validator  # noqa: E402

# ---------------------------------------------------------------- real error texts (trimmed)

# Seen: Claude Code 2.1.322, claude-fable-5-2, a D5.1 run (org id replaced).
CLAUDE_429_TEXT = ("API Error: Request rejected (429) · This request would exceed your organization's rate "
                   "limit of 4,000,000 input tokens per minute (org: ORG, model: claude-fable-5-2). For details, "
                   "refer to: https://docs.claude.com/en/api/rate-limits.")


def claude_stream(text, status, label, retries=(2000, 1206, 5000), is_error=True):
    """Claude Code stream-json tail: api_retry events, the API-error assistant line, the result."""
    lines = [json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}})]
    for i, ms in enumerate(retries, 1):
        lines.append(json.dumps({"type": "system", "subtype": "api_retry", "attempt": i,
                                 "max_retries": 10, "retry_delay_ms": ms, "error_status": status,
                                 "error": label}))
    lines.append(json.dumps({"type": "assistant", "message": {"model": "<synthetic>", "content": [
        {"type": "text", "text": text}]}, "error": label, "is_api_error_message": True,
        "api_error_status": status}))
    lines.append(json.dumps({"type": "result", "subtype": "success", "is_error": is_error,
                             "terminal_reason": "api_error", "api_error_status": status, "result": text}))
    return "\n".join(lines) + "\n"


# Seen: Gemini CLI 0.68.0 retry lines (phase-two D2.3 compliance run, stderr).
GEMINI_RETRY_503 = ('Attempt 2 failed with status 503. Retrying with backoff... _ApiError: {"error":{"message":"'
                    '{\\n  \\"error\\": {\\n    \\"code\\": 503,\\n    \\"message\\": \\"This model is currently '
                    'experiencing high demand. Spikes in demand are usually temporary. Please try again later.'
                    '\\",\\n    \\"status\\": \\"UNAVAILABLE\\"\\n  }\\n}\\n","code":503,"status":"Service Unavailable"}}\n'
                    '    at throwErrorIfNotOK (file:///opt/caesrbench/cli/gemini/.../chunk-RCB6BI5H.js:267953:24)\n'
                    '  status: 503\n')
GEMINI_RETRY_FETCH = ('Attempt 1 failed. Retrying with backoff... Error: exception TypeError: fetch failed sending '
                      'request\n    at async Models.generateContentStream (file:///opt/.../chunk-RCB6BI5H.js:268812:16)\n')
# Bundle: the top-level handler writes this line and the stack, then exits 1.
GEMINI_FATAL = 'An unexpected critical error occurred:\n'


def gemini_fatal(code, message, status):
    return (GEMINI_FATAL + '_ApiError: {"error":{"message":"{\\n  \\"error\\": {\\n    \\"code\\": ' + str(code)
            + ',\\n    \\"message\\": \\"' + message + '\\",\\n    \\"status\\": \\"' + status
            + '\\"\\n  }\\n}\\n","code":' + str(code) + '}}\n    at throwErrorIfNotOK (file:///opt/...)\n')


def codex_events(kind, message):
    lines = [json.dumps({"type": "turn.started"}),
             json.dumps({"type": "error", "message": "Reconnecting... 1/5"})]
    if kind == "turn.failed":
        lines.append(json.dumps({"type": "turn.failed", "error": {"message": message}}))
    else:
        lines.append(json.dumps({"type": "error", "message": message}))
    return "\n".join(lines) + "\n"


def opencode_error(name, message, status=None):
    data = {"message": message, "isRetryable": status is not None and (status == 429 or status >= 500)}
    if status is not None:
        data["statusCode"] = status
    return (json.dumps({"type": "step_start", "sessionID": "ses_x"}) + "\n"
            + json.dumps({"type": "error", "timestamp": 1, "sessionID": "ses_x",
                          "error": {"name": name, "data": data}}) + "\n")


class ClassifyTests(unittest.TestCase):
    def cls(self, route, code, out="", err=""):
        return xc.classify_exit(route, code, out, err)

    def assert_class(self, got, cls, kind=None, status=None):
        self.assertEqual(got["exit_class"], cls, got)
        if kind is not None:
            self.assertEqual(got["kind"], kind, got)
        if status is not None:
            self.assertEqual(got["status"], status, got)

    # exit codes alone
    def test_exit_zero_is_finished_turn_whatever_the_text(self):
        for route in ("claude", "codex", "gemini", "opencode", None):
            self.assert_class(self.cls(route, 0, claude_stream(CLAUDE_429_TEXT, 429, "rate_limit")),
                              xc.FINISHED_TURN)

    def test_signal_and_unknown_codes_are_other(self):
        self.assert_class(self.cls("claude", 137, claude_stream(CLAUDE_429_TEXT, 429, "rate_limit")), xc.OTHER,
                          "signal")
        self.assert_class(self.cls("claude", None, claude_stream(CLAUDE_429_TEXT, 429, "rate_limit")), xc.OTHER)
        self.assert_class(self.cls("claude", 1), xc.OTHER)

    # Claude Code
    def test_claude_429_seen(self):
        got = self.cls("claude", 1, claude_stream(CLAUDE_429_TEXT, 429, "rate_limit",
                                                  retries=(7000, 3000, 3000, 4600, 9600)))
        self.assert_class(got, xc.PROVIDER_ERROR, "rate_limit", 429)
        self.assertEqual(got["source"], "claude_record")
        self.assertTrue(got["signal"].startswith("API Error: Request rejected (429)"))
        self.assertEqual(got["cli_retry"], {"attempts": 5, "wait_seconds": 27.2, "max_retries": 10})

    def test_claude_retry_sequence_is_the_last_one(self):
        out = (claude_stream("API Error: Request rejected (429)", 429, "rate_limit", retries=(1000, 2000))
               + json.dumps({"type": "system", "subtype": "api_retry", "attempt": 1, "retry_delay_ms": 3000}) + "\n"
               + claude_stream(CLAUDE_429_TEXT, 429, "rate_limit", retries=(4000,)))
        self.assertEqual(self.cls("claude", 1, out)["cli_retry"]["wait_seconds"], 4.0)

    def test_claude_overload_5xx_network(self):
        self.assert_class(self.cls("claude", 1, claude_stream("API Error: Repeated 529 Overloaded errors", 529,
                                                              "server_error")), xc.PROVIDER_ERROR, "overload", 529)
        self.assert_class(self.cls("claude", 1, claude_stream(
            'API Error: 500 {"type":"error","error":{"type":"api_error","message":"Internal server error"}}',
            500, "server_error")), xc.PROVIDER_ERROR, "server_error", 500)
        self.assert_class(self.cls("claude", 1, claude_stream("API Error: Unable to connect to API (ECONNRESET)",
                                                              None, "unknown")), xc.PROVIDER_ERROR, "network")

    def test_claude_auth_and_billing(self):
        self.assert_class(self.cls("claude", 1, claude_stream("Invalid API key · Fix external API key", 401,
                                                              "invalid_request")), xc.AUTH_ERROR, "auth", 401)
        self.assert_class(self.cls("claude", 1, claude_stream("Failed to authenticate. API Error: 403", 403,
                                                              "authentication_failed")), xc.AUTH_ERROR, "auth")
        self.assert_class(self.cls("claude", 1, claude_stream(
            "Credit balance is too low", 400, "billing_error")), xc.AUTH_ERROR, "billing")

    def test_claude_400_and_crash_are_other(self):
        self.assert_class(self.cls("claude", 1, claude_stream(
            "API Error: 400 due to tool use concurrency issues.", 400, "invalid_request")), xc.OTHER)
        # a crash without an API-error record: stdout tool output mentioning 429 is not read
        out = json.dumps({"type": "user", "message": {"content": "HTTP 429 rate limit in my test"}}) + "\n"
        self.assert_class(self.cls("claude", 1, out, "TypeError: x is not a function\n"), xc.OTHER)

    # Gemini CLI
    def test_gemini_final_503_after_seen_retries(self):
        err = GEMINI_RETRY_503 * 3 + gemini_fatal(503, "This model is currently experiencing high demand.",
                                                  "UNAVAILABLE")
        got = self.cls("gemini", 1, "", err)
        self.assert_class(got, xc.PROVIDER_ERROR, "overload", 503)
        self.assertEqual(got["source"], "gemini_record")

    def test_gemini_400_invalid_argument_is_other(self):
        err = GEMINI_RETRY_503 + gemini_fatal(400, "Request contains an invalid argument.", "INVALID_ARGUMENT")
        self.assert_class(self.cls("gemini", 1, "", err), xc.OTHER, status=400)

    def test_gemini_429_network_auth(self):
        self.assert_class(self.cls("gemini", 1, "", gemini_fatal(
            429, "You exceeded your current quota, please check your plan and billing details.",
            "RESOURCE_EXHAUSTED")), xc.PROVIDER_ERROR, "rate_limit", 429)
        self.assert_class(self.cls("gemini", 1, "", GEMINI_FATAL + "TypeError: fetch failed sending request\n"),
                          xc.PROVIDER_ERROR, "network")
        self.assert_class(self.cls("gemini", 1, "", gemini_fatal(
            400, "API key not valid. Please pass a valid API key.", "INVALID_ARGUMENT")), xc.AUTH_ERROR, "auth")
        self.assert_class(self.cls("gemini", 41, "", "Error authenticating: ...\n"), xc.AUTH_ERROR, "auth")

    def test_gemini_without_fatal_line_reads_stderr_tail(self):
        self.assert_class(self.cls("gemini", 1, "model text mentions 503", GEMINI_RETRY_FETCH), xc.PROVIDER_ERROR,
                          "network")
        self.assert_class(self.cls("gemini", 1, "model text mentions 503", "SyntaxError: bad\n"), xc.OTHER)

    # Codex
    def test_codex(self):
        self.assert_class(self.cls("codex", 1, codex_events("turn.failed",
                                                            "exceeded retry limit, last status: 429 Too Many Requests")),
                          xc.PROVIDER_ERROR, "rate_limit", 429)
        self.assert_class(self.cls("codex", 1, codex_events("turn.failed",
                                                            "exceeded retry limit, last status: 500 Internal Server Error")),
                          xc.PROVIDER_ERROR, "server_error", 500)
        self.assert_class(self.cls("codex", 1, codex_events(
            "error", "stream disconnected before completion: error sending request for url "
                     "(https://api.openai.com/v1/responses)")), xc.PROVIDER_ERROR, "network")
        self.assert_class(self.cls("codex", 1, codex_events(
            "turn.failed", "We’re currently experiencing high demand, which may cause temporary errors.")),
            xc.PROVIDER_ERROR, "overload")
        self.assert_class(self.cls("codex", 1, codex_events(
            "turn.failed", "unexpected status 401 Unauthorized: Incorrect API key provided")), xc.AUTH_ERROR, "auth",
            401)
        self.assert_class(self.cls("codex", 1, codex_events(
            "turn.failed", "Quota exceeded. Check your plan and billing details.")), xc.AUTH_ERROR, "billing")
        # stderr tracing lines about the models list are not the exit's cause
        self.assert_class(self.cls("codex", 1, json.dumps({"type": "turn.started"}) + "\n",
                                   "ERROR codex_models_manager::manager: failed to refresh available models: "
                                   "Connection failed: error sending request\nthread 'main' panicked at x\n"),
                          xc.PROVIDER_ERROR)   # the tail is all there is: classified on stderr (documented)

    # OpenCode
    def test_opencode(self):
        self.assert_class(self.cls("opencode", 1, opencode_error("APIError", "Too Many Requests", 429)),
                          xc.PROVIDER_ERROR, "rate_limit", 429)
        self.assert_class(self.cls("opencode", 1, opencode_error("APIError", "Provider is overloaded")),
                          xc.PROVIDER_ERROR, "overload")
        self.assert_class(self.cls("opencode", 1, opencode_error("APIError", "Unauthorized", 401)), xc.AUTH_ERROR)
        self.assert_class(self.cls("opencode", 1, opencode_error("ProviderAuthError", "bad key")), xc.AUTH_ERROR)
        self.assert_class(self.cls("opencode", 1, opencode_error("UnknownError", "fetch failed")),
                          xc.PROVIDER_ERROR, "network")
        self.assert_class(self.cls("opencode", 1, opencode_error("APIError", "context too long", 400)), xc.OTHER)

    def test_proxy_403_is_not_auth_and_keys_are_redacted(self):
        self.assert_class(self.cls(None, 1, "", "Error: tunnel CONNECT refused by proxy (status: 403)\n"), xc.OTHER)
        fake = "sk-" + "ant-" + "abcdefghijklmnop" + "0123456789"   # built here: no key-shaped literal in the file
        got = self.cls(None, 1, "", f"API Error: 401 Invalid API key {fake}\n")
        self.assert_class(got, xc.AUTH_ERROR)
        self.assertNotIn("abcdefghijklmnop", got["signal"])

    def test_never_raises(self):
        for out in ("", "{", "{\"type\": \"result\", \"api_error_status\": \"x\"}", b"\xff\xfe", None):
            for route in ("claude", "codex", "gemini", "opencode", None, "weird"):
                self.assertIn(self.cls(route, 1, out, out)["exit_class"], xc.CLASSES)


# ---------------------------------------------------------------- session behaviour (fake agent)

class ProviderRestartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wb-ap-s18-"))
        self.env = LocalEnv(self.tmp / "container")
        self.evidence = self.tmp / "evidence"
        self.scripts = 0

    def tearDown(self):
        asyncio.run(self.env.kill_all())
        shutil.rmtree(self.tmp, ignore_errors=True)

    def argv(self, steps, exit_code=0):
        self.scripts += 1
        name = f"script{self.scripts}.json"
        (self.env.root / "opt/caesrbench" / name).write_text(json.dumps({"steps": steps, "exit_code": exit_code}))
        return [sys.executable, "/opt/caesrbench/fake_agent.py", f"/opt/caesrbench/{name}", "--log-dir", "/logs/agent"]

    def run_session(self, steps, seconds=30, **kw):
        kw.setdefault("poll_interval", 0.1)
        kw.setdefault("ack_grace", 1.0)
        resume = kw.pop("resume", None)
        return asyncio.run(run_session(self.env, self.argv(steps), {"FAKE_API_KEY": SECRET}, seconds,
                                       good_validator, self.evidence, resume, **kw))

    def events(self, name=None):
        evs = [json.loads(l) for l in (self.evidence / "events.jsonl").read_text().splitlines()]
        return [e for e in evs if name is None or e["event"] == name]

    def fail_429(self):
        return [{"op": "print", "text": claude_stream(CLAUDE_429_TEXT, 429, "rate_limit", retries=(2000, 3000)).rstrip()},
                {"op": "exit", "code": 1}]

    def test_429_twice_then_works(self):
        calls = []

        def resume(code, message):
            calls.append((code, message))
            if len(calls) < 2:
                return self.argv(self.fail_429())
            return self.argv([{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                              {"op": "submit", "stop_if_accepted": False}, {"op": "finish"}, {"op": "hang"}])
        res = self.run_session(self.fail_429(), resume=resume, cli_route="claude",
                               provider_error_backoff=(0.4, 0.8))
        self.assertEqual([c for c, _ in calls], [1, 1])
        for _, msg in calls:
            self.assertRegex(msg, r"^Your CLI stopped because the model API refused requests for a while "
                                  r"\(a provider-side error, not caused by you\); the session continues and "
                                  r"(\d+ min )?\d+ s remain\. Processes you left running")
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        runs = res["agent_runs"]
        self.assertEqual([r.get("exit_class") for r in runs], ["provider_error", "provider_error", None])
        self.assertEqual([r.get("backoff_seconds") for r in runs[:2]], [0.4, 0.8])
        self.assertGreaterEqual(runs[1]["start_seconds"] - runs[0]["end_seconds"], 0.4)
        self.assertGreaterEqual(runs[2]["start_seconds"] - runs[1]["end_seconds"], 0.8)
        self.assertEqual([r["cli_retry_seconds"] for r in runs[:2]], [5.0, 5.0])
        self.assertEqual(runs[0]["exit_detail"]["status"], 429)
        self.assertEqual((res["early_exit_resumes"], res["early_exit_resumes_counted"], res["provider_error_resumes"],
                          res["provider_error_exits"], res["early_exit"]), (2, 0, 2, 2, False))
        self.assertGreaterEqual(res["provider_error_wait_seconds"], 1.1)
        self.assertEqual(res["provider_error_cli_retry_seconds"], 10.0)
        self.assertAlmostEqual(res["provider_error_lost_seconds"], res["provider_error_wait_seconds"] + 10.0, places=0)
        self.assertEqual(res["exit_classes"], ["provider_error", "provider_error"])
        self.assertIsNone(res["failure"])
        self.assertEqual(len(self.events("provider_error_wait")), 2)
        self.assertEqual(len(self.events("provider_error_wait_done")), 2)
        cl = self.events("agent_exit_classified")
        self.assertEqual([(e["exit_class"], e["status"]) for e in cl], [("provider_error", 429)] * 2)
        # conformance reads the counts
        r = conformance.Run(self.evidence)
        status, detail = conformance.finish_served(r)
        self.assertEqual(status, conformance.PASS)
        self.assertIn("provider-error exits 2", detail)

    def test_provider_errors_until_the_cap(self):
        calls = []

        def resume(code, message):
            calls.append(code)
            return self.argv([{"op": "print", "text": "API Error: Request rejected (429) rate limit"},
                              {"op": "exit", "code": 1}])
        res = self.run_session([{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                                {"op": "print", "text": "API Error: Repeated 529 Overloaded errors", "stream": "stderr"},
                                {"op": "exit", "code": 1}],
                               resume=resume, provider_error_backoff=(0.1,), provider_error_resumes=3,
                               early_exit_resumes=1)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(res["agent_runs"]), 4)
        self.assertEqual((res["ended_by"], res["early_exit"], res["early_exit_reason"]),
                         ("cli_exit", True, "provider_error_limit"))
        self.assertEqual((res["early_exit_resumes"], res["early_exit_resumes_counted"], res["provider_error_resumes"],
                          res["provider_error_exits"]), (3, 0, 3, 4))
        self.assertEqual(res["agent_runs"][0]["exit_detail"]["kind"], "overload")
        self.assertEqual(res["final"]["source"], "auto_exit")
        self.assertIsNone(res["failure"])
        r = conformance.Run(self.evidence)
        self.assertEqual(conformance.finish_served(r)[0], conformance.NOT)
        self.assertEqual(conformance.cli_restarted(r)[0], conformance.PASS)

    def test_auth_error_is_not_restarted(self):
        calls = []

        def resume(code, message):
            calls.append(code)
            return self.argv([{"op": "hang"}])
        res = self.run_session([{"op": "print", "text": "API Error: 401 · Invalid API key · Fix external "
                                                        "API key", "stream": "stderr"}, {"op": "exit", "code": 1}],
                               resume=resume)
        self.assertEqual(calls, [])
        self.assertEqual((res["ended_by"], res["early_exit_reason"], res["failure"]),
                         ("cli_exit", "auth_error", "cli_auth_error"))
        self.assertEqual(res["infra_failure"]["kind"], "cli_auth_error")
        self.assertEqual(res["infra_failure"]["status"], 401)
        self.assertEqual(res["agent_runs"][0]["exit_class"], "auth_error")
        self.assertLess(res["wall_seconds"], 15)
        r = conformance.Run(self.evidence)
        self.assertEqual(conformance.cli_restarted(r)[0], conformance.NOT)
        self.assertEqual(conformance.finish_served(r)[0], conformance.FAIL)

    def test_120_second_rule_applies_after_the_wait(self):
        calls = []

        def resume(code, message):
            calls.append(code)
            return self.argv([{"op": "hang"}])
        steps = [{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                 {"op": "submit", "stop_if_accepted": False},
                 {"op": "print", "text": "Error: fetch failed (ECONNRESET)", "stream": "stderr"},
                 {"op": "exit", "code": 1}]
        t = time.monotonic()
        res = self.run_session(steps, seconds=20, resume=resume, resume_min_remaining=8,
                               provider_error_backoff=(15,))
        self.assertLess(time.monotonic() - t, 12)                   # ended at once, no wait
        self.assertEqual(calls, [])
        self.assertEqual((res["ended_by"], res["early_exit_reason"]), ("cli_exit", "too_little_time"))
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        self.assertEqual(res["provider_error_wait_seconds"], 0.0)
        skipped = self.events("resume_skipped")
        self.assertEqual(skipped[0]["backoff_seconds"], 15.0)
        self.assertLessEqual(skipped[0]["remaining_after_backoff"], 8)
        r = conformance.Run(self.evidence)
        self.assertEqual(conformance.finish_served(r)[0], conformance.NOT)
        self.assertEqual(conformance.cli_restarted(r)[0], conformance.NOT)

    def test_same_exit_restarts_when_the_wait_leaves_enough_time(self):
        calls = []

        def resume(code, message):
            calls.append(code)
            return self.argv([{"op": "finish"}, {"op": "hang"}])
        steps = [{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                 {"op": "submit", "stop_if_accepted": False},
                 {"op": "print", "text": "Error: fetch failed (ECONNRESET)", "stream": "stderr"},
                 {"op": "exit", "code": 1}]
        res = self.run_session(steps, seconds=20, resume=resume, resume_min_remaining=8,
                               provider_error_backoff=(0.3,))
        self.assertEqual(calls, [1])
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual(res["agent_runs"][0]["exit_detail"]["kind"], "network")

    def test_requests_are_served_during_the_wait(self):
        bg = ("sleep 1; echo 42 > submission/answer.txt; caesrbench-submit >/dev/null 2>&1; "
              "caesrbench-finish >/dev/null 2>&1")
        res = self.run_session([{"op": "run", "cmd": bg, "background": True},
                                {"op": "print", "text": "API Error: 503 Service Unavailable", "stream": "stderr"},
                                {"op": "exit", "code": 1}],
                               resume=lambda code, message: self.argv([{"op": "hang"}]),
                               provider_error_backoff=(20,))
        self.assertEqual(res["ended_by"], "finish")
        self.assertEqual(len(res["agent_runs"]), 1)
        self.assertEqual(res["final"], {"source": "explicit", "n": 1})
        cut = self.events("provider_error_wait_cut")
        self.assertEqual(len(cut), 1)
        self.assertLess(res["provider_error_wait_seconds"], 15)
        self.assertEqual(res["agent_runs"][0]["backoff_waited_seconds"], res["provider_error_wait_seconds"])

    def test_exit_code_zero_unchanged(self):
        calls = []

        def resume(code, message):
            calls.append((code, message))
            return self.argv([{"op": "print", "text": "API Error: Request rejected (429)"}, {"op": "exit", "code": 0}])
        res = self.run_session([{"op": "write", "path": "submission/answer.txt", "text": "42\n"},
                                {"op": "submit", "stop_if_accepted": False},
                                {"op": "print", "text": "API Error: Request rejected (429)", "stream": "stderr"},
                                {"op": "exit", "code": 0}], resume=resume, early_exit_resumes=1,
                               provider_error_backoff=(30,))
        self.assertEqual(len(calls), 1)
        self.assertRegex(calls[0][1], CLI_EXIT_SUB)
        self.assertEqual((res["ended_by"], res["early_exit_reason"], res["early_exit_resumes"],
                          res["early_exit_resumes_counted"], res["provider_error_exits"]),
                         ("cli_exit", "resume_limit", 1, 1, 0))
        self.assertEqual(res["exit_classes"], ["finished_turn", "finished_turn"])
        self.assertEqual(self.events("provider_error_wait"), [])
        self.assertLess(res["wall_seconds"], 20)

    def test_other_counts_toward_the_limit(self):
        res = self.run_session([{"op": "print", "text": "Traceback: KeyError", "stream": "stderr"},
                                {"op": "exit", "code": 3}],
                               resume=lambda code, message: self.argv([{"op": "exit", "code": 3}]),
                               early_exit_resumes=2)
        self.assertEqual((res["early_exit_reason"], res["early_exit_resumes_counted"], len(res["agent_runs"])),
                         ("resume_limit", 2, 3))
        self.assertEqual(res["exit_classes"], ["other"] * 3)

    def test_provider_error_without_resume_function(self):
        res = self.run_session([{"op": "print", "text": "API Error: 529 overloaded", "stream": "stderr"},
                                {"op": "exit", "code": 1}], provider_error_backoff=(30,))
        self.assertEqual(res["early_exit_reason"], "no_resume")
        self.assertLess(res["wall_seconds"], 20)

    def test_parameters_checked_and_text(self):
        with self.assertRaises(ValueError):
            self.run_session([{"op": "exit"}], provider_error_backoff=())
        with self.assertRaises(ValueError):
            self.run_session([{"op": "exit"}], provider_error_resumes=-1)
        self.assertTrue(provider_error_text(125, False).endswith(
            "Continue working on the task from where you were. Run caesrbench-time to see the time remaining."))
        self.assertNotIn("caesrbench-finish", provider_error_text(125, True))   # no nudge to end after a provider error


if __name__ == "__main__":
    unittest.main()
