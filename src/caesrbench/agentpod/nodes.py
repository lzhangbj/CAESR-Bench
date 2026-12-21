"""Shared node exclusion for every Pod the agentpod code builds.

``excluded_nodes()`` = the names in the exclusion file (:data:`EXCLUDED_FILE`)
plus the nodes that are currently NotReady or report DiskPressure (read with ``kubectl get
nodes`` when the service account may; otherwise the file alone). Cached for 60 s.
``apply_exclusion(pod, names)`` adds a required ``kubernetes.io/hostname NotIn`` term to
every node-selector term of the Pod (kept next to any exclusion or selector the caller set)
and records the list in the annotation :data:`ANNOTATION`; without a cluster scheduler (Docker,
one host) the recorded list is empty and the Pod gets no node affinity.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from caesrbench import site_config

# The list is infrastructure state, not benchmark content: it is read from the workspace even when
# the code runs from a source snapshot of a fixed commit (which may not carry the file at all).
_REL = Path('doc') / 'harbor_migration' / 'agentpod' / 'EXCLUDED_NODES.txt'
WORKSPACE = site_config.WORKSPACE
EXCLUDED_FILE = (WORKSPACE / _REL if (WORKSPACE / _REL).is_file()
                 else Path(__file__).resolve().parents[3] / _REL)
HOSTNAME_KEY = 'kubernetes.io/hostname'
ANNOTATION = 'caesrbench-agentpod/excluded-nodes'
CACHE_SECONDS = 60.0
QUERY_TIMEOUT_SEC = 20.0
_NODE_JSONPATH = ('{range .items[*]}{.metadata.name}{" "}{range .status.conditions[*]}'
                  '{.type}={.status}{","}{end}{"\\n"}{end}')

_lock = threading.Lock()
_cache: dict = {}          # {'t': monotonic, 'details': dict}


def file_nodes(path: Path | None = None) -> list[str]:
    """Node names in the exclusion file (missing file: none)."""
    p = Path(path or EXCLUDED_FILE)
    if not p.is_file():
        return []
    out = []
    for line in p.read_text().splitlines():
        name = line.split('#', 1)[0].strip()
        if name and name not in out:
            out.append(name)
    return out


def parse_conditions(text: str) -> dict[str, list[str]]:
    """``{node: [reasons]}`` for NotReady / DiskPressure nodes from the jsonpath listing."""
    bad: dict[str, list[str]] = {}
    for line in text.splitlines():
        name, _, conds = line.strip().partition(' ')
        if not name:
            continue
        c = dict(x.split('=', 1) for x in conds.split(',') if '=' in x)
        reasons = []
        if c.get('Ready') != 'True':
            reasons.append('NotReady')
        if c.get('DiskPressure') == 'True':
            reasons.append('DiskPressure')
        if reasons:
            bad[name] = reasons
    return bad


def _query(kube) -> tuple[str, dict]:
    if kube is None:
        from caesrbench.agentpod.backend import get_backend
        kube = get_backend()
    try:
        out = kube.run(['get', 'nodes', '-o', f'jsonpath={_NODE_JSONPATH}'], timeout=QUERY_TIMEOUT_SEC)
        if out.returncode != 0:
            err = bytes(out.stderr or b'').decode(errors='replace')
            if 'forbidden' in err.lower():
                return 'forbidden (file only)', {}
            return f'error rc={out.returncode}: {err.strip()[:200]} (file only)', {}
        return 'ok', parse_conditions(bytes(out.stdout).decode(errors='replace'))
    except Exception as exc:  # noqa: BLE001 - any failure falls back to the file
        return f'error {type(exc).__name__}: {str(exc)[:200]} (file only)', {}


def exclusion_details(kube=None) -> dict:
    """``{'nodes', 'file', 'cluster', 'cluster_query', 'utc'}``; cached for 60 s. Without a cluster
    scheduler (Docker: one host, no nodes to avoid) the list is empty and nothing is read."""
    from caesrbench.agentpod.backend import scheduler_present
    if not scheduler_present(kube):
        return {'file': [], 'cluster': {}, 'cluster_query': 'no scheduler (single-host backend)', 'nodes': [],
                'utc': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}
    with _lock:
        hit = _cache.get('details')
        if hit is not None and time.monotonic() - _cache['t'] < CACHE_SECONDS:
            return {**hit, 'nodes': list(hit['nodes'])}
        listed = file_nodes()
        status, cluster = _query(kube)
        details = {'file': listed, 'cluster': cluster, 'cluster_query': status,
                   'nodes': sorted(set(listed) | set(cluster)),
                   'utc': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}
        _cache.update(t=time.monotonic(), details=details)
        return {**details, 'nodes': list(details['nodes'])}


def excluded_nodes(kube=None) -> list[str]:
    """Sorted node names no agentpod Pod may use (file plus NotReady/DiskPressure nodes)."""
    return exclusion_details(kube)['nodes']


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def apply_exclusion(pod: dict, names) -> dict:
    """Add ``hostname NotIn names`` to every required node-selector term of ``pod`` (in
    place; returns it) and record the names in the Pod annotation. Existing terms,
    expressions and ``nodeSelector`` are kept, so caller exclusions are ANDed with these."""
    from caesrbench.agentpod.backend import scheduler_present
    if not scheduler_present():      # one host (Docker): no node to avoid, nothing is excluded
        names = []
    names = sorted({str(n) for n in names})
    meta = pod.setdefault('metadata', {})
    meta.setdefault('annotations', {})[ANNOTATION] = ','.join(names)
    if not names:
        return pod
    spec = pod.setdefault('spec', {})
    req = (spec.setdefault('affinity', {}).setdefault('nodeAffinity', {})
           .setdefault('requiredDuringSchedulingIgnoredDuringExecution', {}))
    terms = req.setdefault('nodeSelectorTerms', [])
    if not terms:
        terms.append({'matchExpressions': []})
    expr = {'key': HOSTNAME_KEY, 'operator': 'NotIn', 'values': names}
    for term in terms:
        exprs = term.setdefault('matchExpressions', [])
        if expr not in exprs:
            exprs.append(dict(expr, values=list(names)))
    return pod


def applied(pod: dict) -> list[str]:
    """The exclusion list recorded on a built Pod (empty when none)."""
    v = ((pod.get('metadata') or {}).get('annotations') or {}).get(ANNOTATION, '')
    return [n for n in v.split(',') if n]


def add_excluded(pod: dict, names) -> dict:
    """Extend the Pod's recorded exclusion (:func:`applied`) by ``names`` (in place; returns it).
    The hostname ``NotIn`` expressions whose values the new list covers are replaced by one with
    the merged list; other expressions (e.g. a caller's own term) are kept."""
    merged = sorted({*applied(pod), *(str(n) for n in names if n)})
    terms = (((pod.get('spec') or {}).get('affinity') or {}).get('nodeAffinity') or {}).get(
        'requiredDuringSchedulingIgnoredDuringExecution', {}).get('nodeSelectorTerms') or []
    for term in terms:
        term['matchExpressions'] = [
            e for e in term.get('matchExpressions') or []
            if not (e.get('key') == HOSTNAME_KEY and e.get('operator') == 'NotIn'
                    and set(e.get('values') or []) <= set(merged))]
    return apply_exclusion(pod, merged)
