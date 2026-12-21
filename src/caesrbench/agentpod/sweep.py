"""Intent records and the leftover sweep for Pods the agentpod code creates.

Before a create request is sent, :class:`Intents` records the intended object: the Pod name, the
names of its ephemeral claims and its labels (``intents.jsonl`` in the run directory, appended and
fsynced before the request goes out). :func:`create` runs the (blocking) create call in a thread
and, when the caller is cancelled (SIGINT under ``asyncio.run``) while the call is in flight, waits
for the call to end (bounded) and records its outcome before passing the cancellation on, so the
``kubectl`` process has finished before any cleanup looks for the object.

:func:`sweep` runs at the end of every cleanup: it looks up by name every intended object that has
no recorded UID, and lists the objects carrying this run's label value whose name also starts with
this run's name prefix (both must hold; an object with the label but another name is never touched).
Everything found is deleted with a UID precondition taken from the lookup, confirmed gone and
recorded in ``found_by_sweep``. ``status`` is ``clean`` only when the sweep ran without a kubectl
failure and everything it found is confirmed gone; ``unknown`` (a lookup or listing failed) and
``not_clean`` are never clean.

A process killed outright (SIGKILL, or SIGTERM without a handler) runs no cleanup at all; its
``intents.jsonl`` is the trace, and ``python -m caesrbench.agentpod.sweep --intents <file>`` sweeps
from it afterwards (same rules: by name, then by run label AND name prefix).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from caesrbench.agentpod.backend import get_backend
from caesrbench.agentpod.backend_common import PodBackend, KubeError

INTENT_FILE = 'intents.jsonl'
NAME_PREFIX = 'wb-ap-'
CREATE_WAIT_SEC = 120.0       # how long a cancelled caller waits for its in-flight create call
SETTLE_SEC = 5.0              # second lookup after an interrupted/failed create (server may lag)
KIND_ALIASES = {'pod': 'pod', 'pods': 'pod', 'persistentvolumeclaim': 'pvc', 'persistentvolumeclaims': 'pvc',
                'pvc': 'pvc'}


def _utc() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


class Intents:
    """Intended Pods (and their claims) of one run. ``path``: the evidence file (None: memory only)."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else None
        self.records: list[dict] = []

    def _append(self, row: dict) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, 'a') as f:
            f.write(json.dumps(row, sort_keys=True, default=str) + '\n')
            f.flush()
            os.fsync(f.fileno())

    def record(self, manifest: dict, *, role: str | None = None) -> dict:
        """Record the intent to create ``manifest`` (call before the create request)."""
        meta = manifest.get('metadata') or {}
        name = meta['name']
        claims = [f'{name}-{v["name"]}' for v in (manifest.get('spec') or {}).get('volumes') or []
                  if 'ephemeral' in v]
        rec = {'utc': _utc(), 'kind': 'pod', 'name': name, 'claims': claims,
               'labels': dict(meta.get('labels') or {}), 'role': role, 'state': 'intended', 'uid': None}
        self.records.append(rec)
        self._append({'event': 'intent', **rec})
        return rec

    def outcome(self, rec: dict, **fields) -> None:
        rec.update(fields)
        self._append({'event': 'outcome', 'utc': _utc(), 'name': rec['name'], **fields})

    def unresolved(self) -> list[dict]:
        """Intents without a recorded UID (create interrupted, failed or never answered)."""
        return [r for r in self.records if not r.get('uid')]


async def create(call, manifest: dict, intents: Intents | None, *, role: str | None = None,
                 wait_sec: float | None = None) -> str:
    """Record the intent, then run ``call(manifest)`` (blocking create returning the UID) in a
    thread. If the caller is cancelled meanwhile, the call is waited for (``wait_sec``, shielded),
    its outcome recorded, and the cancellation re-raised."""
    wait_sec = CREATE_WAIT_SEC if wait_sec is None else float(wait_sec)
    rec = intents.record(manifest, role=role) if intents is not None else None
    fut = asyncio.ensure_future(asyncio.to_thread(call, manifest))
    try:
        uid = await asyncio.shield(fut)
    except asyncio.CancelledError:
        outcome = {'state': 'interrupted'}
        try:
            uid = await asyncio.wait_for(asyncio.shield(fut), wait_sec)
            # the caller never received this UID, so the intent stays unresolved: swept by name
            outcome.update(uid_seen=uid, create_finished=True)
        except BaseException as exc:  # noqa: BLE001 - recorded; the cancellation goes on
            outcome.update(create_finished=fut.done(), error=f'{type(exc).__name__}: {exc}'[:300])
        if rec is not None:
            intents.outcome(rec, **outcome)
        raise
    except BaseException as exc:
        if rec is not None:
            intents.outcome(rec, state='create_failed', error=f'{type(exc).__name__}: {exc}'[:300])
        raise
    if rec is not None:
        intents.outcome(rec, state='created', uid=uid)
    return uid


def _norm_kind(kind: str) -> str:
    return KIND_ALIASES.get(kind.split('.', 1)[0].lower(), kind)


async def sweep(kube: PodBackend, intents, *, label_key: str, label_values, prefix: str,
                delete_timeout_sec: float = 180.0, settle_sec: float | None = None) -> dict:
    """Find and delete what this run may have left (see module doc). ``intents``: an
    :class:`Intents` or a list of intent records. Returns ``{'status', 'clean', 'found_by_sweep',
    'ignored_other_prefix', 'errors', ...}``."""
    records = intents.records if isinstance(intents, Intents) else list(intents or [])
    settle_sec = SETTLE_SEC if settle_sec is None else float(settle_sec)
    values = sorted({str(v) for v in label_values if v})
    out: dict = {'utc': _utc(), 'prefix': prefix, 'label': {label_key: values}, 'found_by_sweep': [],
                 'ignored_other_prefix': [], 'errors': [], 'looked_up_by_name': []}
    # A prefix of this run only: never the shared name prefix alone, never empty.
    if not prefix or not prefix.startswith(NAME_PREFIX) or len(prefix) <= len(NAME_PREFIX) + 2 or not values:
        out['errors'].append(f'sweep refused: prefix {prefix!r} / label values {values!r} not specific to a run')
        out.update(status='unknown', clean=False)
        return out
    found: dict = {}      # (kind, name) -> {'uid', 'source'}

    async def by_name():
        for r in records:
            if r.get('uid'):
                continue
            for kind, name in [('pod', r['name'])] + [('pvc', c) for c in r.get('claims') or []]:
                if not name.startswith(prefix):
                    out['ignored_other_prefix'].append(f'{kind}/{name}')
                    continue
                if (kind, name) not in out['looked_up_by_name']:
                    out['looked_up_by_name'].append((kind, name))
                try:
                    uid = await asyncio.to_thread(kube.get_uid, name, kind)
                except Exception as exc:  # noqa: BLE001 - unknown, never clean
                    out['errors'].append(f'get {kind}/{name}: {type(exc).__name__}: {exc}'[:300])
                    continue
                if uid:
                    found.setdefault((kind, name), {'uid': uid, 'source': 'intent_name'})

    async def by_label():
        sel = f'{label_key}={values[0]}' if len(values) == 1 else f'{label_key} in ({",".join(values)})'
        try:
            listed = await asyncio.to_thread(kube.run, ['get', 'pods,pvc', '-l', sel, '-o', 'name'])
        except Exception as exc:  # noqa: BLE001
            out['errors'].append(f'list -l {sel}: {type(exc).__name__}: {exc}'[:300])
            return
        if listed.returncode != 0:
            out['errors'].append(f'list -l {sel} failed (rc={listed.returncode}): '
                                 + bytes(listed.stderr or b'').decode(errors='replace')[:200])
            return
        for line in bytes(listed.stdout or b'').decode(errors='replace').split():
            kind, _, name = line.partition('/')
            if not name:
                out['errors'].append(f'unreadable listing line {line[:100]!r}')
                continue
            kind = _norm_kind(kind)
            if kind not in ('pod', 'pvc'):
                continue
            if not name.startswith(prefix):     # the label alone is never enough
                out['ignored_other_prefix'].append(f'{kind}/{name}')
                continue
            if (kind, name) in found:
                continue
            try:
                uid = await asyncio.to_thread(kube.get_uid, name, kind)
            except Exception as exc:  # noqa: BLE001
                out['errors'].append(f'get {kind}/{name}: {type(exc).__name__}: {exc}'[:300])
                continue
            if uid:
                found[(kind, name)] = {'uid': uid, 'source': 'label_and_prefix'}

    await by_name()
    if any(r.get('state') != 'created' and not r.get('uid') for r in records) and settle_sec > 0:
        await asyncio.sleep(settle_sec)    # an interrupted create may land on the server a moment later
        await by_name()
    await by_label()
    # Pods first (their PVCs follow by garbage collection), then PVCs; UID precondition each.
    for (kind, name), info in sorted(found.items(), key=lambda kv: kv[0][0] != 'pod'):
        row = {'kind': kind, 'name': name, 'uid': info['uid'], 'source': info['source']}
        try:
            row['deleted'] = await asyncio.to_thread(kube.delete, name, info['uid'], kind)
        except Exception as exc:  # noqa: BLE001 - confirmed below
            row['delete_error'] = f'{type(exc).__name__}: {exc}'[:300]
        try:
            row['gone'] = bool(await asyncio.to_thread(kube.confirm_gone, name, info['uid'], kind, delete_timeout_sec))
        except Exception as exc:  # noqa: BLE001
            row['gone'] = False
            row['confirm_error'] = f'{type(exc).__name__}: {exc}'[:300]
        out['found_by_sweep'].append(row)
    out['looked_up_by_name'] = [f'{k}/{n}' for k, n in out['looked_up_by_name']]
    out['ignored_other_prefix'] = sorted(set(out['ignored_other_prefix']))
    if out['errors']:
        out['status'] = 'unknown'
    elif all(r['gone'] for r in out['found_by_sweep']):
        out['status'] = 'clean'
    else:
        out['status'] = 'not_clean'
    out['clean'] = out['status'] == 'clean'
    return out


def read_intents(path: Path) -> list[dict]:
    """Intent records of an ``intents.jsonl`` (outcomes merged into their intent, in order)."""
    recs: list[dict] = []
    for line in Path(path).read_text().splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get('event') == 'intent':
            recs.append({k: v for k, v in row.items() if k != 'event'})
        elif row.get('event') == 'outcome':
            for r in reversed(recs):
                if r['name'] == row.get('name'):
                    r.update({k: v for k, v in row.items() if k not in ('event', 'utc', 'name')})
                    break
    return recs


async def sweep_file(kube: PodBackend, path: Path, *, label_key: str, prefix: str | None = None) -> dict:
    """After a hard kill: sweep every intent of ``path`` by name (whatever UID was recorded, the
    process did not delete it) and by its run label AND ``prefix`` (default: each intent's name)."""
    recs = [dict(r, uid=None) for r in read_intents(path)]
    results = {}
    groups: dict = {}
    for r in recs:
        value = (r.get('labels') or {}).get(label_key)
        key = (value, prefix or r['name'])
        groups.setdefault(key, []).append(r)
    for (value, pfx), rs in groups.items():
        results[f'{value} {pfx}'] = await sweep(kube, rs, label_key=label_key, label_values=[value], prefix=pfx)
    return {'clean': all(r['clean'] for r in results.values()) if results else True, 'sweeps': results}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--intents', type=Path, required=True, help='intents.jsonl of the interrupted run')
    ap.add_argument('--label-key', default='caesrbench-agentpod-run')
    ap.add_argument('--prefix', default=None, help='name prefix (default: each intended Pod name)')
    args = ap.parse_args(argv)
    t = time.monotonic()
    res = asyncio.run(sweep_file(get_backend(), args.intents, label_key=args.label_key, prefix=args.prefix))
    res['seconds'] = round(time.monotonic() - t, 1)
    print(json.dumps(res, indent=2, sort_keys=True, default=str))
    return 0 if res['clean'] else 1


if __name__ == '__main__':
    sys.exit(main())
