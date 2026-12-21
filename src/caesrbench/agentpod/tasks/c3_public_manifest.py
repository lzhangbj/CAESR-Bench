"""``/public/manifest.json`` of the C3 tasks (D7-D9) with the hashes of the files the agent gets.

The prepared public package of every C3 task carries ``manifest.json`` (``files``: name -> sha256).
The agent's ``/public`` is that package with some files replaced (``tasks/overrides/<task>/``, the
network ``c3_rpc.py``), so the frozen manifest lists the hash of the *original* of each replaced
file. Rule (coordination 2026-11-12): in the agent's ``/public``, a manifest's hash of a replaced
file is the hash of the file that is delivered. This module builds that manifest; the result is
kept as ``tasks/overrides/<task>/manifest.json`` and delivered like every other override. Files
that are delivered in addition to the package (``public_check.py``, ``run_policy.py``) were never
listed and stay unlisted. The trusted side keeps using the frozen originals.

Regenerate after any change to an override or to the network ``c3_rpc.py``::

    python -m caesrbench.agentpod.tasks.c3_public_manifest            # writes the 15 files
    python -m caesrbench.agentpod.tasks.c3_public_manifest --check    # exit 1 when one is stale

Reads files only; no cluster, no simulator.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

NAME = 'manifest.json'


def _modules() -> dict:
    from caesrbench.agentpod.tasks import d7, d8, d9
    return {**{t: (d7, 'task/package/public') for t in d7.PREPARED},
            **{t: (d8, 'task/package/public') for t in d8.PREPARED},
            **{t: (d9, 'package/package/public') for t in d9.PREPARED}}


def task_ids() -> tuple:
    return tuple(sorted(_modules()))


def public_dir(task_id: str) -> Path:
    mod, rel = _modules()[task_id]
    return Path(mod.PREPARED[task_id]) / rel


def override_path(task_id: str) -> Path:
    mod, _ = _modules()[task_id]
    return Path(mod.OVERRIDES) / task_id / NAME


def delivered_overrides(task_id: str) -> dict:
    """``{public name: host file}`` of the files that replace or add to the package in the agent's
    ``/public`` (the task module's own ``public_overrides``), without the manifest itself."""
    from caesrbench.agentpod.tasks_c3 import NET_RPC
    mod, _ = _modules()[task_id]
    return {k: Path(v) for k, v in mod.public_overrides(task_id, NET_RPC).items() if k != NAME}


def dumps(manifest: dict) -> bytes:
    """The serialisation of the frozen manifests: sorted keys, compact, one trailing newline."""
    return json.dumps(manifest, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode() + b'\n'


def build(task_id: str) -> bytes:
    """The manifest for the agent's ``/public`` of ``task_id``: the frozen one with the hash of every
    listed, replaced file set to the hash of its replacement. Raises when the frozen manifest is not
    in the expected form (then nothing may be generated from it)."""
    raw = (public_dir(task_id) / NAME).read_bytes()
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or not isinstance(manifest.get('files'), dict) or dumps(manifest) != raw:
        raise ValueError(f'{task_id}: frozen {NAME} is not a sorted compact object with a "files" map')
    for name, path in delivered_overrides(task_id).items():
        if name in manifest['files']:
            manifest['files'][name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return dumps(manifest)


def main(argv=None) -> int:
    check = '--check' in (sys.argv[1:] if argv is None else argv)
    stale = []
    for task_id in task_ids():
        want, path = build(task_id), override_path(task_id)
        if not path.is_file() or path.read_bytes() != want:
            stale.append(task_id)
            if not check:
                path.write_bytes(want)
    print(('stale: ' if check else 'written: ') + (' '.join(stale) or 'none'))
    return 1 if check and stale else 0


if __name__ == '__main__':
    raise SystemExit(main())
