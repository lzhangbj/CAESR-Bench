"""Current D5.2 paths and shared policy; no model calls or I/O on import."""

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "doc/release/task_spec/D5.2"
MODEL = "claude-opus-5-5"
ACTIVE_SECONDS = 6000
MAX_ATTEMPTS = 2
from caesrbench.tasks.c2_common.release import runtime_path
RUNTIME = runtime_path('D5.2', ROOT)
PROBES = ROOT / "artifacts/d5_2/challenge_20261023"
LATEST_PILOT = ROOT / "artifacts/d5_2/pilot_time_20261023"


def read(path):
    return Path(path).read_text(encoding="utf-8")


def read_json(path):
    return json.loads(read(path))


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    os.replace(temporary, path)


def public_binding():
    return read_json(SPEC / "CURRENT_PUBLIC_PACKAGE.json")
