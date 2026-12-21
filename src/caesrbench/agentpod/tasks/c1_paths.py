"""Fixed host location of the C1 source packages (shared by tasks/d1*.py, d2.py, d3*.py).

The kept old-harness packages that the C1 task definitions point at live in the
workspace's ``.cache/harbor`` directory. That directory is not part of a source
snapshot (``git archive <commit>`` into a cache directory), so its path must not be
derived from where this code happens to be: a run started from a snapshot would look
for the packages inside the snapshot. Same reasoning as ``load_slots.WORKSPACE``.

``CAESRBENCH_AGENTPOD_C1_CACHE`` overrides the directory (for another machine or a
restored copy). Without it: the fixed workspace path if it exists on this machine,
else the directory next to this code (a plain checkout elsewhere).
"""
from __future__ import annotations

import os
from pathlib import Path
from caesrbench import site_config

ENV_CACHE = 'CAESRBENCH_AGENTPOD_C1_CACHE'
WORKSPACE = site_config.WORKSPACE
CODE_ROOT = Path(__file__).resolve().parents[4]     # src/caesrbench/agentpod/tasks/<this>


def cache_root() -> Path:
    """``<workspace>/.cache/harbor``: where the kept C1 packages and old run evidence are."""
    override = os.environ.get(ENV_CACHE)
    if override:
        return Path(override)
    base = WORKSPACE if (WORKSPACE / '.cache/harbor').is_dir() else CODE_ROOT
    return base / '.cache/harbor'


CACHE = cache_root()
