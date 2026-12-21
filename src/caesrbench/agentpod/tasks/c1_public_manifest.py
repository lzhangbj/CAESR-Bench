"""Delivered ``public_manifest.json`` of the C1 tasks whose /public lists file hashes (D3.1-D3.5).

Rule: a hash list the agent can read must give, for every file that
an override replaces in the development Pod, the hash of the file that is actually DELIVERED. The
frozen ``public/public_manifest.json`` of the D3 packages is a flat ``{relative path: sha256}`` of
the frozen public tree (itself excluded), so its entries for ``TASK.md``, ``budget.json`` and
``interface/README.md`` are wrong in the Pod. This module derives the override
``tasks/overrides/<task>/public_manifest.json``: the frozen manifest with exactly those entries
replaced, every other entry and the file format (``json.dumps(indent=2)`` + newline) unchanged.
The trusted side keeps using the frozen original (evaluation mounts the frozen /public).

    python3 -m caesrbench.agentpod.tasks.c1_public_manifest [--check | --write]

``--check`` (default) exits 1 when a committed override differs from what this module derives;
``--write`` regenerates the five files. Run ``--write`` after changing any D3 override file.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

MANIFEST = 'public_manifest.json'
TASKS = ('D3.1', 'D3.2', 'D3.3', 'D3.4', 'D3.5')
OVERRIDES = Path(__file__).resolve().parent / 'overrides'


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def frozen_public(task_id: str) -> Path:
    """The frozen /public directory the development Pod mounts for ``task_id``."""
    from caesrbench.agentpod.tasks import d3, d3_component, d3_separate
    if task_id in d3.ROWS:
        return Path(d3.ROWS[task_id].public)
    if task_id in d3_component.ROWS:
        return Path(d3_component.ROWS[task_id].public)
    if task_id == 'D3.4':
        return Path(d3_separate.ROW.public)
    raise KeyError(task_id)


def override_files(task_id: str) -> dict:
    """``{relative path: file}`` of the task's override files, the manifest itself excluded."""
    root = OVERRIDES / task_id
    return {p.relative_to(root).as_posix(): p for p in sorted(root.rglob('*'))
            if p.is_file() and p.relative_to(root).as_posix() != MANIFEST}


def derive(task_id: str) -> tuple[str, dict]:
    """(text of the delivered manifest, {relative path: (frozen sha, delivered sha)} of changed entries)."""
    public = frozen_public(task_id)
    text = (public / MANIFEST).read_text()
    frozen = json.loads(text)
    if text != json.dumps(frozen, indent=2) + '\n' or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in frozen.items()):
        raise ValueError(f'{task_id}: frozen {MANIFEST} is not a flat indent-2 path->sha256 map')
    delivered, changed = dict(frozen), {}
    for rel, path in override_files(task_id).items():
        if rel not in frozen:
            raise ValueError(f'{task_id}: override {rel} is not listed in the frozen {MANIFEST}')
        if _sha(public / rel) != frozen[rel]:
            raise ValueError(f'{task_id}: frozen {rel} does not match the frozen {MANIFEST}')
        new = _sha(path)
        if new != frozen[rel]:
            delivered[rel] = new
            changed[rel] = (frozen[rel], new)
    return json.dumps(delivered, indent=2) + '\n', changed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--write', action='store_true', help='regenerate the override manifests')
    ap.add_argument('--check', action='store_true', help='compare only (default)')
    args = ap.parse_args(argv)
    bad = 0
    for task in TASKS:
        text, changed = derive(task)
        target = OVERRIDES / task / MANIFEST
        current = target.read_text() if target.is_file() else None
        state = 'ok' if current == text else ('missing' if current is None else 'differs')
        if args.write and current != text:
            target.write_text(text)
            state = 'written'
        elif current != text:
            bad += 1
        print(f'{task}: {state}; entries replaced: {sorted(changed)}')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
