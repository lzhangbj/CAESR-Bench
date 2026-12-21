#!/usr/bin/env python3
"""Conformance check of one agent-in-Pod run directory; see
``src/caesrbench/agentpod/conformance.py``.

    python3 scripts/agentpod_conformance.py RUN_DIR [--expect-model M] [--expect-effort E]

One PASS/FAIL/NOT-EXERCISED line per item, then a JSON summary; exit 0 only if nothing FAILs.
"""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from caesrbench.agentpod.conformance import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main())
