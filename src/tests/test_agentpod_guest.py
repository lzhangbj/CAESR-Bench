"""Model-free tests for the agent-in-Pod guest tools."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

GUEST = Path(__file__).resolve().parents[1] / "caesrbench" / "agentpod" / "guest"
REMINDER_PREFIX = "About 10 minutes remain."
REMINDER = ("About 10 minutes remain. Make sure you have submitted at least once with caesrbench-submit "
            "before the deadline.\n")


class GuestToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wb-ap-guest-"))
        self.ctl = self.tmp / ".caesrbench"
        self.ctl.mkdir()
        self.env = {**os.environ, "CAESRBENCH_CONTROL_DIR": str(self.ctl),
                    "CAESRBENCH_SUBMIT_POLL": "0.1"}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_deadline(self, seconds_from_now: int):
        ep = int(time.time()) + seconds_from_now
        utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ep))
        (self.ctl / "deadline.json").write_text(json.dumps(
            {"deadline_utc": utc, "seconds": 3600, "deadline_epoch": ep}))
        return utc

    # ---- caesrbench-time --------------------------------------------------
    def test_time_prints_deadline_and_remaining(self):
        utc = self.write_deadline(3725)
        res = subprocess.run(["sh", str(GUEST / "caesrbench-time")], env=self.env,
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(utc, res.stdout)
        self.assertRegex(res.stdout, r"remaining: 1h 02m 0[0-5]s \(37(2[0-5]) seconds\)")

    def test_time_after_deadline_and_missing_file(self):
        self.write_deadline(-5)
        res = subprocess.run(["sh", str(GUEST / "caesrbench-time")], env=self.env,
                             capture_output=True, text=True)
        self.assertIn("deadline has passed", res.stdout)
        (self.ctl / "deadline.json").unlink()
        res = subprocess.run(["sh", str(GUEST / "caesrbench-time")], env=self.env,
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 2)

    # ---- caesrbench-submit --------------------------------------------------
    def _responder(self, status, reason, wrong_nonce_first=False, kind="submit", extra=None):
        def run():
            req = self.ctl / f"{kind}.request"
            for _ in range(200):
                if req.exists():
                    break
                time.sleep(0.02)
            nonce = json.loads(req.read_text())["nonce"]
            req.unlink()
            resp = self.ctl / f"{kind}.response"
            if wrong_nonce_first:
                resp.write_text(json.dumps({"nonce": "stale", "status": "accepted", "seq": 0,
                                            "reason": "old"}) + "\n")
                time.sleep(0.4)
            tmp = self.ctl / "r.tmp"
            tmp.write_text(json.dumps({"nonce": nonce, "status": status, "seq": 1, **(extra or {}),
                                       "reason": reason}) + "\n")
            tmp.replace(resp)
        t = threading.Thread(target=run)
        t.start()
        return t

    def test_submit_accepted(self):
        self.write_deadline(600)
        t = self._responder("accepted", "all checks passed", wrong_nonce_first=True, extra={"current": 1})
        res = subprocess.run(["sh", str(GUEST / "caesrbench-submit")], env=self.env,
                             capture_output=True, text=True, timeout=20)
        t.join()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("ACCEPTED: submission #1 was accepted. (all checks passed)", res.stdout)
        for words in ("This candidate is now your current submission.", "The session is still running",
                      "you may keep working and run caesrbench-submit again",
                      "The last accepted submission is the one that will be evaluated",
                      "Run caesrbench-finish when you have nothing more to improve"):
            self.assertIn(words, res.stdout)
        self.assertIn("stop them before submitting", res.stdout)
        self.assertFalse((self.ctl / "submit.response").exists())

    def test_submit_rejected_reason_and_repair_note(self):
        self.write_deadline(600)
        t = self._responder("rejected", 'missing file "scene.json"', extra={"current": None})
        res = subprocess.run(["sh", str(GUEST / "caesrbench-submit")], env=self.env,
                             capture_output=True, text=True, timeout=20)
        t.join()
        self.assertEqual(res.returncode, 1)
        self.assertIn('REJECTED: missing file "scene.json"', res.stdout)
        self.assertIn("no submission has been accepted yet", res.stdout)
        self.assertIn("repair it and run caesrbench-submit again before the deadline", res.stdout)

    def test_submit_rejected_earlier_accepted_stands(self):
        self.write_deadline(600)
        t = self._responder("rejected", 'bad "seq": 9 here', extra={"current": 3})
        res = subprocess.run(["sh", str(GUEST / "caesrbench-submit")], env=self.env,
                             capture_output=True, text=True, timeout=20)
        t.join()
        self.assertEqual(res.returncode, 1)
        self.assertIn('REJECTED: bad "seq": 9 here', res.stdout)
        self.assertIn("Your earlier accepted submission #3 still stands", res.stdout)

    # ---- caesrbench-finish --------------------------------------------------
    def test_finish_after_accepted(self):
        self.write_deadline(600)
        t = self._responder("ended", "", wrong_nonce_first=True, kind="finish",
                            extra={"submitted": False, "accepted": True, "seq": 2})
        res = subprocess.run(["sh", str(GUEST / "caesrbench-finish")], env=self.env,
                             capture_output=True, text=True, timeout=20)
        t.join()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("this ends the session now", res.stdout)
        self.assertIn("Your last accepted submission #2 is final and will be evaluated.", res.stdout)
        self.assertTrue(res.stdout.rstrip().endswith("caesrbench-finish: the session has ended."))
        self.assertFalse((self.ctl / "finish.response").exists())

    def test_finish_submits_when_nothing_accepted(self):
        self.write_deadline(600)
        for accepted, words in ((True, "was submitted: ACCEPTED (ok)"),
                                (False, "was submitted: REJECTED: ok")):
            t = self._responder("ended", "ok", kind="finish", extra={"submitted": True, "accepted": accepted})
            res = subprocess.run(["sh", str(GUEST / "caesrbench-finish")], env=self.env,
                                 capture_output=True, text=True, timeout=20)
            t.join()
            self.assertEqual(res.returncode, 0)
            self.assertIn("No submission had been accepted, so the current content of /work/submission "
                          + words, res.stdout)

    def test_finish_gives_up_after_deadline(self):
        self.write_deadline(-31)
        res = subprocess.run(["sh", str(GUEST / "caesrbench-finish")], env=self.env,
                             capture_output=True, text=True, timeout=20)
        self.assertEqual(res.returncode, 3)
        self.assertIn("no answer", res.stderr)

    def test_submit_gives_up_after_deadline(self):
        self.write_deadline(-31)
        res = subprocess.run(["sh", str(GUEST / "caesrbench-submit")], env=self.env,
                             capture_output=True, text=True, timeout=20)
        self.assertEqual(res.returncode, 3)
        self.assertIn("no verdict", res.stderr)

    # ---- reminder.sh --------------------------------------------------------
    def bash_env(self):
        return {**self.env, "BASH_ENV": str(GUEST / "reminder.sh")}

    def test_reminder_silent_without_mark(self):
        res = subprocess.run(["bash", "-euc", "echo ok"], env=self.bash_env(),
                             capture_output=True, text=True)
        self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "ok\n", ""))
        self.assertFalse((self.ctl / "remind.shown").exists())

    def test_reminder_shown_exactly_once_across_concurrent_shells(self):
        (self.ctl / "remind").touch()
        procs = [subprocess.Popen(["bash", "-euc", "echo ok"], env=self.bash_env(),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(40)]
        outs = [p.communicate(timeout=30) for p in procs]
        self.assertTrue(all(p.returncode == 0 for p in procs))
        self.assertTrue(all(o == "ok\n" for o, _ in outs))
        shown = [e for _, e in outs if e.startswith(REMINDER_PREFIX)]
        self.assertEqual(shown, [REMINDER])
        self.assertEqual(sum(e.count("\n") for _, e in outs), 1)
        self.assertRegex((self.ctl / "remind.shown").read_text(), r"^\d{4}-\d\d-\d\dT")
        self.assertEqual(sorted(p.name for p in self.ctl.iterdir()), ["remind", "remind.shown"])
        res = subprocess.run(["bash", "-c", "true"], env=self.bash_env(), capture_output=True, text=True)
        self.assertEqual(res.stderr, "")

    def test_reminder_never_fails_and_leaks_nothing(self):
        (self.ctl / "remind").touch()
        self.ctl.chmod(0o555)  # cannot create remind.shown: stay silent, succeed
        try:
            res = subprocess.run(["bash", "-euc", "echo ok; { declare -p __wb_d __wb_t 2>/dev/null || true; } | wc -l"],
                                 env=self.bash_env(), capture_output=True, text=True)
        finally:
            self.ctl.chmod(0o755)
        self.assertEqual(res.returncode, 0)
        if os.geteuid() != 0:
            self.assertEqual(res.stderr, "")
        self.assertEqual(res.stdout, "ok\n0\n")
        missing = {**self.bash_env(), "CAESRBENCH_CONTROL_DIR": str(self.tmp / "nope")}
        res = subprocess.run(["bash", "-euc", "echo ok"], env=missing, capture_output=True, text=True)
        self.assertEqual((res.returncode, res.stderr), (0, ""))
        res = subprocess.run(["sh", "-euc", f". {GUEST / 'reminder.sh'}; echo ok"], env=missing,
                             capture_output=True, text=True)
        self.assertEqual((res.returncode, res.stdout), (0, "ok\n"))

    def test_reminder_fast_when_idle(self):
        t = time.monotonic()
        for _ in range(20):
            subprocess.run(["sh", "-c", f". {GUEST / 'reminder.sh'}"], env=self.env, check=True)
        per_call = (time.monotonic() - t) / 20
        self.assertLess(per_call, 0.1)


    def test_reminder_not_consumed_by_cli_snapshot_shell(self):
        (self.ctl / "remind").touch()
        for script in ('SNAPSHOT_FILE=/work/home/.claude/shell-snapshots/x.sh; echo ok',
                       '# Snapshot file\necho ok'):
            res = subprocess.run(["bash", "-c", script], env=self.bash_env(), capture_output=True, text=True)
            self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "ok\n", ""))
            self.assertFalse((self.ctl / "remind.shown").exists())
        res = subprocess.run(["bash", "-c", "echo ok"], env=self.bash_env(), capture_output=True, text=True)
        self.assertTrue(res.stderr.startswith(REMINDER_PREFIX))
        self.assertTrue((self.ctl / "remind.shown").exists())

    # ---- tasks without submission ---------------------------------
    def test_submit_no_submission(self):
        self.write_deadline(600)
        t = self._responder("no_submission", "this task has no submission; use caesrbench-finish to end the session")
        res = subprocess.run(["sh", str(GUEST / "caesrbench-submit")], env=self.env,
                             capture_output=True, text=True, timeout=20)
        t.join()
        self.assertEqual(res.returncode, 4, res.stdout + res.stderr)
        last = res.stdout.strip().splitlines()[-1]
        self.assertEqual(last, "NO SUBMISSION: this task has no submission; use caesrbench-finish to end the session")
        self.assertNotIn("ACCEPTED", res.stdout)
        self.assertNotIn("REJECTED", res.stdout)
        self.assertFalse((self.ctl / "submit.response").exists())

    def test_finish_no_submission(self):
        self.write_deadline(600)
        t = self._responder("ended", "", kind="finish",
                            extra={"submitted": False, "accepted": False, "seq": None, "no_submission": True})
        res = subprocess.run(["sh", str(GUEST / "caesrbench-finish")], env=self.env,
                             capture_output=True, text=True, timeout=20)
        t.join()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("This task has no submission", res.stdout)
        self.assertNotIn("is final and will be evaluated", res.stdout)
        self.assertTrue(res.stdout.rstrip().endswith("caesrbench-finish: the session has ended."))

    def test_reminder_text_from_mark_file_once(self):
        text = "About 10 minutes remain. The session ends at the deadline."
        (self.ctl / "remind").write_text(text + "\nsecond line ignored\n")
        procs = [subprocess.Popen(["bash", "-euc", "echo ok; { declare -p __wb_d __wb_t __wb_m 2>/dev/null "
                                   "|| true; } | wc -l"], env=self.bash_env(),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(20)]
        outs = [p.communicate(timeout=30) for p in procs]
        self.assertTrue(all(p.returncode == 0 for p in procs))
        self.assertTrue(all(o == "ok\n0\n" for o, _ in outs))
        self.assertEqual([e for _, e in outs if e], [text + "\n"])
        res = subprocess.run(["sh", "-euc", f". {GUEST / 'reminder.sh'}; echo ok"], env=self.env,
                             capture_output=True, text=True)
        self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "ok\n", ""))

    def test_reminder_unreadable_mark_falls_back_and_never_fails(self):
        mark = self.ctl / "remind"
        mark.write_text("custom\n")
        mark.chmod(0)
        try:
            res = subprocess.run(["sh", "-euc", f". {GUEST / 'reminder.sh'}; echo ok"], env=self.env,
                                 capture_output=True, text=True)
        finally:
            mark.chmod(0o644)
        self.assertEqual((res.returncode, res.stdout), (0, "ok\n"))
        if os.geteuid() != 0:
            self.assertEqual(res.stderr, REMINDER)


class NoEarlyEndGuestTests(unittest.TestCase):
    """refused finish (exit 5); caesrbench-time shows no countdown to the finish window."""
    setUp, tearDown = GuestToolTests.setUp, GuestToolTests.tearDown
    write_deadline, _responder = GuestToolTests.write_deadline, GuestToolTests._responder

    def write_deadline_finish(self, seconds_from_now: int, finish_lead: int):
        ep = int(time.time()) + seconds_from_now
        utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ep))
        (self.ctl / "deadline.json").write_text(json.dumps(
            {"deadline_utc": utc, "seconds": 3600, "deadline_epoch": ep, "finish_epoch": ep - finish_lead}))

    def test_time_never_shows_when_finishing_becomes_possible(self):
        self.write_deadline_finish(3000, 600)
        res = subprocess.run(["sh", str(GUEST / "caesrbench-time")], env=self.env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("remaining:", res.stdout)
        self.assertNotIn("finishing possible", res.stdout)
        self.assertNotIn("finish", res.stdout.lower())
        self.write_deadline_finish(500, 600)
        res = subprocess.run(["sh", str(GUEST / "caesrbench-time")], env=self.env, capture_output=True, text=True)
        self.assertNotIn("finishing possible", res.stdout)
        self.write_deadline(3000)
        res = subprocess.run(["sh", str(GUEST / "caesrbench-time")], env=self.env, capture_output=True, text=True)
        self.assertNotIn("finishing possible", res.stdout)

    def test_finish_refused_prints_message_exit_5(self):
        self.write_deadline_finish(3000, 600)
        msg = 'NOT YET: the session runs until the deadline and cannot be ended now. "x" \\ y'

        def answer():   # as the session writes it: message is the last key
            req = self.ctl / "finish.request"
            for _ in range(200):
                if req.exists():
                    break
                time.sleep(0.02)
            nonce = json.loads(req.read_text())["nonce"]
            req.unlink()
            (self.ctl / "r.tmp").write_text(json.dumps({"nonce": nonce, "status": "refused", "current": 1,
                                                        "message": msg}) + "\n")
            (self.ctl / "r.tmp").replace(self.ctl / "finish.response")
        t = threading.Thread(target=answer)
        t.start()
        res = subprocess.run(["sh", str(GUEST / "caesrbench-finish")], env=self.env,
                             capture_output=True, text=True, timeout=20)
        t.join()
        self.assertEqual(res.returncode, 5, res.stdout + res.stderr)
        self.assertNotIn("this ends the session now", res.stdout)
        self.assertEqual(res.stdout.rstrip().splitlines()[-1], msg)
        self.assertFalse((self.ctl / "finish.response").exists())


if __name__ == "__main__":
    unittest.main()
