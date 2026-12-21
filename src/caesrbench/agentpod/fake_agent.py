#!/usr/bin/env python3
"""Scripted stand-in for an agent CLI. Standard library only.

Usage: ``python3 fake_agent.py SCRIPT.json [--log-dir /logs/agent] [--resume-message TEXT]``

``--resume-message``: the agent was started again by the session (the resume
script of :func:`routes.fake_agent_spec`); the message it got is logged as the event
``resume_message`` before the script's steps run.

The script is ``{"steps": [...], "exit_code": 0}``; each step is one of

* ``{"op": "run", "cmd": "...", "pause": 0.5}`` -- run with ``bash -c`` (``sh``
  if bash is missing) in the current directory; ``"background": true``
  starts it without waiting;
* ``{"op": "write", "path": "submission/a.txt", "text": "..."}`` (relative
  paths are relative to the working directory, normally ``/work``);
* ``{"op": "submit"}`` -- run ``caesrbench-submit`` and log its exit code and
  output; ``"stop_if_accepted": true`` (default) exits 0 when accepted
  (``false``: continue with the next step; the session keeps running); in a task
  without submission it gets ``NO SUBMISSION: ...`` (exit 4) and the script continues;
* ``{"op": "finish"}`` -- run ``caesrbench-finish`` (ends the session) and log
  its exit code and output (a task without submission is driven with ``finish``
  alone, no ``submit``);
* ``{"op": "sleep", "seconds": 1.0}``;
* ``{"op": "message", "text": "..."}`` -- an "assistant message";
* ``{"op": "print", "text": "...", "stream": "stderr"}`` -- write ``text`` and a newline to the
  agent's own stdout (default) or stderr, e.g. a CLI's last error line;
* ``{"op": "exit", "code": 3}`` -- exit early;
* ``{"op": "hang"}`` -- sleep forever.

Each step may carry ``"pause"`` (seconds to sleep afterwards). Every action is
logged as one JSON line to ``<log-dir>/fake-agent.jsonl``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone

OUTPUT_LIMIT = 4000


class _Log:
    def __init__(self, log_dir: str):
        os.makedirs(log_dir, exist_ok=True)
        self.fh = open(os.path.join(log_dir, "fake-agent.jsonl"), "a", buffering=1)

    def __call__(self, event: str, **fields) -> None:
        rec = {"agent": "caesrbench-fake-agent", "event": event,
               "utc": datetime.now(timezone.utc).isoformat(), **fields}
        self.fh.write(json.dumps(rec, sort_keys=True) + "\n")
        self.fh.flush()


def _shell() -> list[str]:
    return ["bash", "-c"] if shutil.which("bash") else ["sh", "-c"]


def main(argv: list[str]) -> int:
    args = list(argv)
    log_dir = "/logs/agent"
    if "--log-dir" in args:
        i = args.index("--log-dir")
        log_dir = args[i + 1]
        del args[i:i + 2]
    resume_message = None
    if "--resume-message" in args:
        i = args.index("--resume-message")
        resume_message = args[i + 1]
        del args[i:i + 2]
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    with open(args[0]) as fh:
        script = json.load(fh)
    log = _Log(log_dir)
    log("start", steps=len(script.get("steps", [])), resumed=resume_message is not None)
    if resume_message is not None:
        log("resume_message", text=resume_message)
    for step in script.get("steps", []):
        op = step.get("op")
        if op == "run":
            if step.get("background"):
                proc = subprocess.Popen(_shell() + [step["cmd"]], stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                log("run", cmd=step["cmd"], background=True, pid=proc.pid)
            else:
                res = subprocess.run(_shell() + [step["cmd"]], stdin=subprocess.DEVNULL,
                                     capture_output=True, text=True)
                log("run", cmd=step["cmd"], code=res.returncode,
                    stdout=res.stdout[-OUTPUT_LIMIT:], stderr=res.stderr[-OUTPUT_LIMIT:])
        elif op == "write":
            path = step["path"]
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(step.get("text", ""))
            log("write", path=path, bytes=len(step.get("text", "")))
        elif op == "submit":
            res = subprocess.run(["caesrbench-submit"], stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True)
            log("submit", code=res.returncode, stdout=res.stdout[-OUTPUT_LIMIT:],
                stderr=res.stderr[-OUTPUT_LIMIT:])
            if res.returncode == 0 and step.get("stop_if_accepted", True):
                log("exit", code=0, why="accepted")
                return 0
        elif op == "finish":
            res = subprocess.run(["caesrbench-finish"], stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True)
            log("finish", code=res.returncode, stdout=res.stdout[-OUTPUT_LIMIT:],
                stderr=res.stderr[-OUTPUT_LIMIT:])
        elif op == "sleep":
            time.sleep(float(step.get("seconds", 1)))
        elif op == "message":
            log("message", text=step.get("text", ""))
        elif op == "print":
            stream = sys.stderr if step.get("stream") == "stderr" else sys.stdout
            stream.write(step.get("text", "") + "\n")
            stream.flush()
            log("print", stream="stderr" if stream is sys.stderr else "stdout", bytes=len(step.get("text", "")))
        elif op == "exit":
            code = int(step.get("code", 0))
            log("exit", code=code, why="scripted")
            return code
        elif op == "hang":
            log("hang")
            while True:
                time.sleep(3600)
        else:
            log("unknown_op", op=op)
        if step.get("pause"):
            time.sleep(float(step["pause"]))
    code = int(script.get("exit_code", 0))
    log("exit", code=code, why="end_of_script")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
