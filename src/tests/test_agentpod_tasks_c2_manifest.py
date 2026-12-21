"""A hash manifest the agent sees lists the sha256 of the
DELIVERED files, never the frozen hash of a file that an override replaces; the trusted side keeps the frozen one.

Model-free, no cluster. For every C2 task (D4.1-D6.5) of this tree:
- every delivered JSON file of the development ``/public`` that records sha256 of public files ("manifest":
  ``{"rel": sha}``, ``{"rel": {"sha256": ..}}`` or ``{"path": rel, "sha256": ..}``) gives each overridden file
  the override's sha256, and every other listed file the value of the frozen manifest;
- no delivered text file carries the sha256/sha1/md5 of a frozen file an override replaces (unless those bytes
  are still delivered under another name, where the hash is truthful);
- a generated manifest override differs from the frozen manifest only in those hash values (same layout);
- the D5.1 execution ``/public`` alias gets its own manifest matching its override set;
- host checks and the judge keep verifying the FROZEN manifest.
Generator: ``.cache/harbor/agentpod/c2-manifest/scripts/gen_manifest.py --wt <tree>``. Skips when the C2
sources are not on this host.
"""
from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from caesrbench import site_config

import pytest

from caesrbench.agentpod.tasks import registry

TASK_IDS = tuple(f'D{f}.{n}' for f in (4, 5, 6) for n in range(1, 6))
LOOP = site_config.C2_LOOP
pytestmark = pytest.mark.skipif(not LOOP.is_dir(), reason='C2 sources not on this host')
OVERRIDES = Path(registry.TASKS_DIR) / 'overrides'
TEXTMAX = 4 << 20
HEX64 = re.compile(r'[0-9a-f]{64}')
# Manifests that are generated overrides of frozen files (development; D5.1 also the execution variant).
GENERATED = {'D4.1': ('public_manifest.json',), 'D5.1': ('public_manifest.json',),
             'D6.1': ('public_manifest.json',)}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@lru_cache(maxsize=None)
def public(task: str):
    """``(frozen root, {rel: override host file}, frozen rels)`` of the development /public."""
    spec = registry.get_task(task)
    (mat,) = [m for m in spec.materials if m.target == '/public']
    (root,) = [Path(s.path) for s in mat.sources if s.kind in ('dir', 'tree')]
    rels = frozenset(p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() and not p.is_symlink())
    return root, {k: Path(v) for k, v in mat.overrides.items()}, rels


def entries(obj, rels):
    """``(rel, value)`` of every manifest entry naming a file of ``rels``."""
    def norm(p):
        if isinstance(p, str):
            for pre in ('', '/public/', 'public/'):
                if p.startswith(pre) and p[len(pre):] in rels:
                    return p[len(pre):]
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            r = norm(k)
            if r and isinstance(v, str) and HEX64.fullmatch(v):
                yield r, v
            elif r and isinstance(v, dict) and isinstance(v.get('sha256'), str):
                yield r, v['sha256']
        pk = next((k for k in ('path', 'file', 'relative_path', 'name') if norm(obj.get(k))), None)
        if pk and isinstance(obj.get('sha256'), str) and HEX64.fullmatch(obj['sha256']):
            yield norm(obj[pk]), obj['sha256']
        for v in obj.values():
            yield from entries(v, rels)
    elif isinstance(obj, list):
        for v in obj:
            yield from entries(v, rels)


def delivered(task: str) -> dict:
    root, ov, rels = public(task)
    out = {r: root / r for r in rels if r not in ov}
    out.update({r: p for r, p in ov.items()})
    return out


def manifests(task: str) -> dict:
    """``{rel: (delivered bytes, frozen bytes or None)}`` of delivered JSON files with manifest entries."""
    root, ov, rels = public(task)
    names = rels | set(ov)
    out = {}
    for r, p in delivered(task).items():
        if not r.endswith('.json') or not p.is_file() or p.stat().st_size > TEXTMAX:
            continue
        b = p.read_bytes()
        try:
            obj = json.loads(b)
        except ValueError:
            continue
        if any(True for _ in entries(obj, names)):
            out[r] = (b, (root / r).read_bytes() if r in rels else None)
    return out


def check_manifest(task: str, raw: bytes, frozen: bytes | None, ov: dict, self_rel: str) -> list:
    root, _, rels = public(task)
    names = rels | set(ov)
    base = dict(entries(json.loads(frozen), names)) if frozen is not None else {}
    bad = []
    for r, v in entries(json.loads(raw), names):
        if r == self_rel:
            continue
        if r in ov:
            if v != sha(Path(ov[r]).read_bytes()):
                bad.append(f'{r}: not the override sha256')
        elif r in base and v != base[r]:
            bad.append(f'{r}: differs from the frozen manifest although not overridden')
    return bad


@pytest.mark.parametrize('task', TASK_IDS)
def test_delivered_manifests_list_delivered_hashes(task):
    _, ov, _ = public(task)
    for r, (raw, frozen) in manifests(task).items():
        assert check_manifest(task, raw, frozen, ov, r) == [], (task, r)


@pytest.mark.parametrize('task', TASK_IDS)
def test_no_delivered_file_carries_a_replaced_frozen_hash(task):
    root, ov, rels = public(task)
    files = delivered(task)
    needles = []
    for r, p in ov.items():
        if r not in rels:
            continue
        ob = (root / r).read_bytes()
        if ob == p.read_bytes():
            continue
        if any(x != r and q.stat().st_size == len(ob) and q.read_bytes() == ob for x, q in files.items()):
            continue                     # the frozen bytes are still public under another name (D4.1 note below)
        needles += [(r, h(ob).hexdigest().encode()) for h in (hashlib.sha256, hashlib.sha1, hashlib.md5)]
    hits = []
    for x, q in files.items():
        if not needles or not q.is_file() or q.stat().st_size > TEXTMAX:
            continue
        b = q.read_bytes()
        if b'\0' in b[:4096]:
            continue
        low = b.lower()
        hits += [(x, r) for r, n in needles if n in low]
    assert hits == []


@pytest.mark.parametrize('task', sorted(GENERATED))
def test_generated_manifest_differs_from_frozen_only_in_hashes(task):
    root, ov, rels = public(task)
    for r in GENERATED[task]:
        assert r in ov and ov[r] == OVERRIDES / task / r          # delivered to the development /public
        variants = [(ov[r], ov)]
        if task == 'D5.1':
            from caesrbench.agentpod.tasks import d5
            ex = d5.execution_public_overrides()
            assert ex[r] == OVERRIDES / task / '_execution' / r
            variants.append((ex[r], ex))
        frozen = (root / r).read_bytes()
        fobj = json.loads(frozen)
        for path, stage_ov in variants:
            raw = path.read_bytes()
            obj = json.loads(raw)
            assert (json.dumps(obj, indent=2) + '\n').encode() == raw     # the frozen layout
            assert list(obj) == list(fobj)                              # key order
            changed = {k for k in obj if obj[k] != fobj[k]}
            replaced = {k for k in stage_ov if k in fobj and k != r
                        and sha(Path(stage_ov[k]).read_bytes()) != fobj[k]}
            assert changed == replaced, (task, path)
            assert check_manifest(task, raw, frozen, stage_ov, r) == []


def test_d51_execution_manifest_matches_the_execution_override_set():
    from caesrbench.agentpod.tasks import d5
    ex = d5.execution_public_overrides()
    assert set(ex) == {*d5.METRIC_TEXT_FILES, 'public_manifest.json'}
    dev = public('D5.1')[1]
    for n in d5.METRIC_TEXT_FILES:
        assert ex[n] == dev[n]                                          # same bytes as development
    obj = json.loads(ex['public_manifest.json'].read_bytes())
    root = public('D5.1')[0]
    frozen = json.loads((root / 'public_manifest.json').read_bytes())
    for n in set(dev) - set(ex):                                        # development-only overrides
        if n in frozen:
            assert obj[n] == frozen[n]


def test_d54_index_files_list_the_delivered_demo_task_files():
    root, ov, _ = public('D5.4')
    for name in ('inputs.json', 'observations.json'):
        listed = dict(entries(json.loads(ov[name].read_bytes()), set(ov) | {'demos/B0_matched/task.json'}))
        demos = [r for r in ov if r.startswith('demos/') and r.endswith('/task.json')]
        assert demos and all(listed[r] == sha(ov[r].read_bytes()) != sha((root / r).read_bytes()) for r in demos)


@pytest.mark.parametrize('task', sorted(GENERATED))
def test_trusted_side_keeps_the_frozen_manifest(task):
    """Host Material checks and the recorded evaluation rows pin the FROZEN public_manifest.json."""
    root, ov, _ = public(task)
    spec = registry.get_task(task)
    (mat,) = [m for m in spec.materials if m.target == '/public']
    frozen_sha = sha((root / 'public_manifest.json').read_bytes())
    assert sha(ov['public_manifest.json'].read_bytes()) != frozen_sha
    host = mat._manifest_dict()
    assert host.get('public_manifest.json') == frozen_sha                # base tree check before launch
    rec = mat.override_record()['public_manifest.json']
    assert rec['base_sha256'] == frozen_sha
    ev = spec.evaluation
    inv = json.loads(ev.path('invocations').read_bytes())
    guests = {'/public/public_manifest.json', '/stage/package/public/public_manifest.json',
              f'/package/tasks/{task}/package/public/public_manifest.json'}
    pins = []

    def walk(n):
        if isinstance(n, dict):
            if 'stage_id' in n and 'data_plan' in n and 'inputs' in n:
                shas = {f['path']: f['sha256'] for f in n['inputs']}
                pins.extend((n['stage_id'], shas[i['path']]) for i in n['data_plan']['inputs']
                            if i['source'] == 'static' and i['guest_path'] in guests)
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)
    walk(inv)
    assert pins and {s for _, s in pins} == {frozen_sha}
    assert {st for st, _ in pins} == {'execution', 'judge'}
