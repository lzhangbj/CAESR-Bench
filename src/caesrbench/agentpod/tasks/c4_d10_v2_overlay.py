"""D10 second version ("v2"), part C: the overlay of one frozen D10 release. Stdlib only; no secrets; never writes under the frozen tree.

    python3 -B -m caesrbench.agentpod.tasks.c4_d10_v2_overlay --task D10.N --cases CASES_DIR \\
        --recordings REC_DIR --out V2/overlay/D10.N [--frozen REL] [--case-tables DIR] [--link]
    python3 -B -m caesrbench.agentpod.tasks.c4_d10_v2_overlay --task D10.N --cases CASES_DIR \\
        --finalize V2/releases/D10.N [--case-tables DIR]
    python3 -B -m caesrbench.agentpod.tasks.c4_d10_v2_overlay --task D10.N --cases CASES_DIR \\
        --recordings REC_DIR --single-case K --out V3/overlay/D10.N [--frozen REL] [--link]
    python3 -B -m caesrbench.agentpod.tasks.c4_d10_v2_overlay --task D10.N --cases CASES_DIR \\
        --recordings REC_DIR --single-case K --count-hidden --code-patch PATCH.json --out V4/overlay/D10.N

Count-hidden mode (``--count-hidden``, single-case only, requires ``--code-patch``): the
hidden case is unchanged (three changed fields), but nothing the agent reads states
how many fields changed. In addition to the single-case overlay it holds:
* the patched copies of the files of the reviewed code patch (``tasks/c4_d10_count_patch.json``),
  made from the frozen bytes by its exact ``edits`` (each ``old`` once) and checked against its
  ``frozen_sha256``/``patched_sha256``; the release builder must get the same ``--code-patch``;
* every copy of the task's ``field_contract.json`` with ``"record_count": null`` (key order and
  format kept); the contract identity changes and the index row, the manifest
  ``field_contract_sha256``, ``instruction_config.json`` ``contract_sha256`` and the case truth
  follow it, as for D10.1/D10.3; the case table is checked by the PATCHED contract code;
* the public data files that state the count, with the statement removed (:data:`COUNT_DROPS`,
  :data:`COUNT_PY_EDITS`, D10.1 ``manifest.json`` ``changed_field_count``; no reader in the
  public tree or in ``controller/`` uses these keys) and every ``submission_template.json``
  reduced to its first placeholder record.

Single-case mode (``--single-case K``): only
``CASES_DIR/case_K.json`` and ``REC_DIR/case_K/`` are read. Case K's changed-world recordings REPLACE
the frozen changed-world recordings at their frozen paths (exactly the frozen file set, sidecars
included, same ffprobe comparison); ``remove.txt`` is empty; there is no ``cases/`` directory; the
original-world recordings stay frozen. Regenerated: the hash manifest, the changed-world hashes in
D10.2 ``evidence/manifest.json`` (``videos.new.sha256``) and D10.4 ``video_manifest.json``
(``sha256``); every descriptive total and every other per-recording fact keeps the frozen value
(the ffprobe comparison and the D10.3 PNG frame count make them true for the replacement). D10.1's
33-parameter model/contract and D10.3's thrust floors, the index row and ``instruction_config.json``
``contract_sha256`` are as in the three-case mode; D10.1 ``task_contract`` is the v2 version.
``private/D10.N.json`` is case K (case id ``D10.N-v2-case-K``) in the release's one-case format,
bound to the overlay's public manifest, contract and model; no case tables are written. The release
builder recomputes the same manifest from the applied tree, so the binding is correct as generated
(the builder's re-pin finds nothing to change in it; the tests check this on built trees).

``CASES_DIR/case_<k>.json`` (k = 1, 2, 3) holds ``parameters`` = {key: new value}, three entries; a
key is a contract identity in any of the forms ``element/field``, ``element.field``,
``element:change_type:field``, the binding key (mapping), the vector index (vector), the attribute
(``parameters`` model attribute), an alias ``element/field``, or a field name that is unique in the
contract. ``REC_DIR/case_<k>/`` holds exactly the changed-world recording files at the frozen public
relative paths, ``REC_DIR/original/`` exactly the original-world recording files (a top-level
``render_report.json`` in any of them is ignored and never published). An incomplete or extended
directory is refused before anything is written.

Output (overlay format):``OUT/files/<release path>``, ``OUT/remove.txt``,
``OUT/overlay.json``. Besides, the three hidden case tables ``case_<k>.json`` (mode 0600) in the
release's own case-file format go to ``--case-tables`` (default ``OUT/../../case-tables/D10.N``);
the overlay's ``private/D10.N.json`` is case 1.

What the overlay changes, per task (all paths below the public package unless noted):
* the changed-world recordings move to ``cases/case_<k>/<frozen relative path>``; the frozen ones
  are removed (``CHANGED`` below);
* the original-world recordings (``TASKS[...]['original']``, sidecars included) are REPLACED at
  their own paths by ``REC_DIR/original/<frozen relative path>`` (the v2 re-render; required, unless
  ``--allow-frozen-original`` keeps the frozen ones); their hashes in D10.2 ``evidence/manifest.json``
  and D10.4 ``video_manifest.json`` follow; every video passes the same ffprobe comparison;
* metadata that lists or describes them is regenerated: the public hash manifest (every task),
  D10.2 ``evidence/manifest.json``, D10.3 ``manifest.json`` ``recordings``, D10.4
  ``video_manifest.json``, D10.5 ``evidence_manifest.json`` ``videos``; D10.1 ``manifest.json``
  ``video_count`` and ``task_contract`` (``D101_TASK_VERSION``). Changed-world entries carry the
  case number (``case`` or ``case_<k>`` keys). Descriptive totals stay true: D10.2/D10.3
  ``pair_count`` = sequences x cases, D10.3 ``duration_sum_s.changed`` summed over the cases, and
  a ``case_count`` key (3) next to them;
* D10.1 contract ``task_version`` = ``D101_TASK_VERSION`` (the draft's placeholder is replaced);
* D10.1: the 33-entry contract (public floor ``D101_FLOOR``) at every copy the release keeps (public
  top level, public ``src/``, release ``src/``, ``controller/``); the 33-parameter model source
  (``model.py``, ``runtime.py``, ``identities.py``) in the public ``src/`` only (release ``src/`` and
  ``controller/`` keep the frozen code: see :func:`d101_inputs`); ``original_parameters.json`` and
  ``original.xml`` (public top level);
* D10.3: precision floor ``D103_THRUST_FLOOR`` for the four rotor thrust fields in every contract
  copy and in ``precision_scales.json``;
* D10.1/D10.3 (contract changed): ``instruction_config.json`` ``contract_sha256`` (only that key;
  ``c4_instructions.verify_documents`` compares it with the trusted contract), the hash manifest's
  ``field_contract_sha256``;
* the interface index ``doc/release/task_spec/C4_CURRENT_INTERFACES.json``: the task row's
  ``contract_sha256``, ``archive_binding.contract_sha256``, ``archive_binding.manifest_sha256``
  (and for D10.1 ``field_count``, ``task_version``). The index's own pin (static_config) and every
  other release pin are re-pinned by the release builder (part A).

Binding of a case table to the public tree (``runtime/c4_agent_inputs.load_cases``/``validate_cases``):
``public_manifest_sha256`` = sha256 of the new public hash manifest file; each case's ``truth`` is
the release's ``bindings.snapshot`` payload with ``contract_sha256`` (canonical contract sha),
``model_sha256`` (``c4_field_delivery.model_fingerprint`` of the new public tree), ``task_version``
and ``case_id``. All are computed here from the overlay; ``--finalize`` recomputes them from a
built tree in case the builder changed any of those files.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod.tasks.c4_release import DEFAULT_RELEASES

TASK_IDS = ('D10.1', 'D10.2', 'D10.3', 'D10.4', 'D10.5')
CASES = (1, 2, 3)
CASE_FILE_VERSION = 'c4-agent-cases-v1'
REPORT_NAME = 'render_report.json'           # renderer's per-case receipt; never published
D101_DRAFT = site_config.WORKSPACE / '.cache/harbor/agentpod/c4-d10regen/work/D10.1'
# v2 public floor: hidden changes are at least 1.1*ln 1.15,
# i.e. more than 3 floors
D101_FLOOR = 0.045
D101_MODEL_FILES = ('model.py', 'runtime.py', 'identities.py')
D101_PARAMETERS = 33
# Final v2 contract version; the draft carries a '-draft' placeholder.
D101_TASK_VERSION = 'd101-short-contract-v2-33-parameters'
D101_DRAFT_TASK_VERSION = 'd101-short-contract-v2-33-parameters-draft'
D103_THRUST_FLOOR = 0.001
D103_THRUST = tuple((f'rotor_{i}', 'property', 'thrust_coefficient') for i in range(1, 5))
INDEX = 'doc/release/task_spec/C4_CURRENT_INTERFACES.json'
MODEL_NAMES = ('model.py', 'model_v3.py', 'parameters.py', 'inertia.py', 'physics.py')   # model_fingerprint

# Frozen changed-world recordings and original-world recordings (public-relative regex; every
# sidecar of a recording, e.g. camera json and the D10.3 PNG frames, included) and their exact counts.
TASKS = {
    'D10.1': dict(manifest='manifest.json', key='sha256', changed=r'records/\d\d/new/[^/]+', count=6,
                  original=r'records/\d\d/old/[^/]+', original_count=6),
    'D10.2': dict(manifest='package_manifest.json', key='files', changed=r'evidence/s\d\d_new_ego\.mp4', count=3,
                  original=r'evidence/s\d\d_old_ego\.mp4', original_count=3),
    'D10.3': dict(manifest='manifest.json', key='files', changed=r'evidence/seq_\d\d/changed/.+', count=1406,
                  original=r'evidence/seq_\d\d/original/.+', original_count=1406),
    'D10.4': dict(manifest='manifest.json', key='files', changed=r'sequence_\d\d/new_[^/]+', count=9,
                  original=r'sequence_\d\d/old_[^/]+', original_count=9),
    'D10.5': dict(manifest='package_manifest.json', key='files', changed=r'evidence/s\d\d_changed_[^/]+', count=12,
                  original=r'evidence/s\d\d_original_[^/]+', original_count=12),
}
MODULES = {'D10.1': 'd10_1_workbench', 'D10.2': 'd10_2_sweeper_v5', 'D10.3': 'd10_3_airflow_v3',
           'D10.4': 'd10_4_offroad', 'D10.5': 'd10_5_softgripper_v5'}


# Count-hidden mode: public JSON keys that state the number of changed fields (dropped; each must
# hold 3 in the frozen file) and public-only Python data edits (each ``old`` exactly once).
COUNT_DROPS = {'D10.2': (('schema.json', 'changed_field_count'),),
               'D10.3': (('fields.json', 'count'),),
               'D10.4': (('schema_contract.json', 'record_count'),),
               'D10.5': (('schema.json', 'record_count'),)}
COUNT_MANIFEST_DROP = {'D10.1': 'changed_field_count'}
COUNT_PY_EDITS = {'D10.2': (('caesrbench/tasks/d10_2_sweeper_v5/schema.py', "'changed_field_count':3,", ''),),
                  'D10.3': (('sdk/contract.py', 'count=3,', ''),),
                  'D10.5': (('caesrbench/tasks/d10_5_softgripper_v5/schema.py', "'record_count':3,", ''),)}
TEMPLATE = 'submission_template.json'


class OverlayError(RuntimeError):
    pass


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_file(path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def dump(value, newline=True) -> bytes:
    """The frozen packages' JSON style (indent 2, non-ASCII kept)."""
    return (json.dumps(value, indent=2, ensure_ascii=False) + ('\n' if newline else '')).encode()


def canonical_bytes(value) -> bytes:       # c4_common.field_contract.canonical_bytes
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()


def case_id(task, k):
    return f'{task}-v2-case-{k}'


# --------------------------------------------------------------------------- frozen release
class Frozen:
    """Read-only view of ``REL/D10.N`` through its ``verified.json`` (hashes of every file)."""

    def __init__(self, releases: Path, task: str):
        self.task, self.root = task, Path(releases) / task
        meta = json.loads((self.root / 'release.json').read_text())
        raw = (self.root / 'verified.json').read_bytes()
        if meta.get('task_id') != task or sha_bytes(raw) != meta['verified_sha256']:
            raise OverlayError(f'{self.root}: release.json/verified.json mismatch')
        self.verified = json.loads(raw)
        self.files = self.verified['files']
        self.pub = self.verified['static_config']['c4_publication']['public']['path']
        if self.pub != f'artifacts/c4/current/{task}/public':
            raise OverlayError(f'{task}: unexpected public path {self.pub}')
        prefix = self.pub + '/'
        self.public = {k[len(prefix):]: v for k, v in self.files.items() if k.startswith(prefix)}

    def read(self, rel: str) -> bytes:
        data = (self.root / rel).read_bytes()
        if sha_bytes(data) != self.files[rel]:
            raise OverlayError(f'{self.root / rel}: differs from verified.json')
        return data

    def json(self, rel: str):
        return json.loads(self.read(rel))

    def public_json(self, rel: str):
        return self.json(f'{self.pub}/{rel}')


def field_contract_module(frozen: Frozen):
    """The release's own stdlib-only ``c4_common.field_contract`` (loaded by path, no bytecode)."""
    path = frozen.root / 'src/caesrbench/tasks/c4_common/field_contract/__init__.py'
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(f'_c4_d10_v2_fc_{frozen.task.replace(".", "_")}', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def module_from_source(source: bytes, name: str, origin: str):
    """A stdlib-only module executed from ``source`` (no bytecode written)."""
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_loader(name, loader=None, origin=origin)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        exec(compile(source, origin, 'exec'), module.__dict__)
    finally:
        sys.modules.pop(name, None)
    return module


def code_patch_files(frozen: Frozen, patch_path) -> dict:
    """``{release path: patched bytes}`` of every copy listed by the code patch, made from the frozen
    bytes by the patch's exact edits and checked against both of its hashes."""
    from caesrbench.agentpod.tasks import c4_d10_v2_build as builder
    try:
        patch = builder.load_code_patch(patch_path, frozen.task, frozen.files, frozen.pub)
    except builder.BuildError as exc:
        raise OverlayError(str(exc)) from exc
    entries = json.loads(Path(patch_path).read_bytes())['files']
    out = {}
    for rel, (fsha, psha) in patch['copies'].items():
        entry = [e for e in entries if e['frozen_sha256'] == fsha and e['patched_sha256'] == psha]
        if len(entry) != 1:
            raise OverlayError(f'{rel}: no unique code patch entry')
        text = frozen.read(rel).decode('utf-8')
        for edit in entry[0]['edits']:
            if text.count(edit['old']) != 1:
                raise OverlayError(f'{rel}: a code patch edit does not match exactly once')
            text = text.replace(edit['old'], edit['new'])
        data = text.encode('utf-8')
        if sha_bytes(data) != psha:
            raise OverlayError(f'{rel}: patched bytes do not have the patch\'s patched_sha256')
        out[rel] = data
    return dict(files=out, name=patch['name'], sha256=patch['sha256'])


def path_order(keys, frozen_keys):
    """Order of a hash-manifest map: the frozen map's own (plain or per-component) sort."""
    if list(frozen_keys) == sorted(frozen_keys):
        return sorted(keys)
    split = lambda k: k.split('/')
    if list(frozen_keys) == sorted(frozen_keys, key=split):
        return sorted(keys, key=split)
    raise OverlayError('unknown hash-manifest order')


# --------------------------------------------------------------------------- cases
def key_index(contract) -> dict:
    """{accepted key form: contract identity}; ambiguous forms map to None."""
    out = {}

    def add(name, k):
        name = str(name)
        out[name] = k if out.get(name, k) == k else None

    names = {}
    for f in contract['fields']:
        k = (f['element'], f['change_type'], f['field'])
        names.setdefault(f['field'], set()).add(k)
        for form in (f'{f["element"]}/{f["field"]}', f'{f["element"]}.{f["field"]}', ':'.join(k)):
            add(form, k)
        b = f['binding']
        if b['kind'] == 'mapping':
            add(b['key'], k)
        elif b['kind'] == 'vector':
            add(b['index'], k)
        elif b['kind'] == 'model_attribute' and b.get('element') == 'parameters':
            add(b['attribute'], k)
        for a in f.get('aliases', []):
            add(f'{a[0]}/{a[2]}', k)
    for name, ks in names.items():
        if len(ks) == 1:
            add(name, next(iter(ks)))
    return out


def load_case(path: Path, contract, fc) -> list:
    """Canonical truth records (contract field order) of one case file."""
    data = json.loads(path.read_text())
    params = data.get('parameters') if isinstance(data, dict) else None
    if not isinstance(params, dict) or len(params) != 3:
        raise OverlayError(f'{path}: "parameters" must hold exactly three entries')
    index, fields = key_index(contract), {(f['element'], f['change_type'], f['field']): f for f in contract['fields']}
    chosen = {}
    for name, value in params.items():
        k = index.get(str(name))
        if k is None:
            raise OverlayError(f'{path}: a parameter key is unknown or ambiguous in the contract')
        if k in chosen:
            raise OverlayError(f'{path}: two parameter keys name the same field')
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise OverlayError(f'{path}: a value is not a finite number')
        if float(value) == fields[k]['original']:
            raise OverlayError(f'{path}: a value equals its original')
        chosen[k] = float(value)
    order = list(fields)
    records = [dict(element=k[0], change_type=k[1], field=k[2], estimate=chosen[k])
               for k in sorted(chosen, key=order.index)]
    checked = fc.validate_records(records, fc.FieldContract(contract))
    if not checked.valid:
        raise OverlayError(f'{path}: the case is not a valid set of contract records ({checked.errors[0]["code"]})')
    return checked.canonical_records


def model_fingerprint(public: dict) -> str:
    """``c4_field_delivery.model_fingerprint`` over ``{public relative path: sha256}``."""
    files = {p: h for p, h in public.items() if p.endswith('.py') and p.rsplit('/', 1)[-1] in MODEL_NAMES}
    if not files:
        raise OverlayError('public physical model inventory missing')
    return sha_bytes(canonical_bytes(files))


def case_table(task, k, records, contract, contract_sha, model_sha, manifest_sha) -> bytes:
    payload = dict(task_id=task, task_version=contract['task_version'], contract_sha256=contract_sha,
                   model_sha256=model_sha, case_id=case_id(task, k), records=records)
    truth = dict(payload, snapshot_sha256=sha_bytes(canonical_bytes(payload)))
    return dump(dict(version=CASE_FILE_VERSION, task_id=task, public_manifest_sha256=manifest_sha,
                     cases=[dict(id=case_id(task, k), truth=truth)]))


def write_private(path: Path, data: bytes):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    if tmp.exists():
        tmp.unlink()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
    os.replace(tmp, path)
    path.chmod(0o600)


# --------------------------------------------------------------------------- recordings
def probe(path) -> dict:
    """Stream facts that the regenerated metadata restates from the frozen file."""
    out = subprocess.run(['ffprobe', '-v', 'error', '-count_packets', '-select_streams', 'v:0', '-show_entries',
                          'stream=codec_name,width,height,pix_fmt,r_frame_rate,nb_read_packets', '-of', 'json',
                          str(path)], capture_output=True, text=True, timeout=120, env={'PATH': '/usr/bin:/bin'})
    if out.returncode:
        raise OverlayError(f'ffprobe failed on {path}: {out.stderr[-500:]}')
    return json.loads(out.stdout)['streams'][0]


def check_set(frozen: Frozen, d: Path, expected: list, label: str, *, video_probe: bool, facts: dict) -> dict:
    """``{rel: (path, sha256)}`` after checking ``d`` holds exactly ``expected`` (frozen relative paths),
    regular files only; with ``video_probe`` each video's stream facts must equal the frozen file's."""
    if d.is_symlink() or not d.is_dir():
        raise OverlayError(f'{d}: {label} recording directory missing')
    got = set()
    for p in d.rglob('*'):
        rel = p.relative_to(d).as_posix()
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            raise OverlayError(f'{p}: links and special files are refused')
        if p.is_file() and rel != REPORT_NAME:
            got.add(rel)
    if got != set(expected):
        missing, extra = sorted(set(expected) - got), sorted(got - set(expected))
        raise OverlayError(f'{d}: not the frozen {label} file set ({len(missing)} missing, e.g. {missing[:5]}; '
                           f'{len(extra)} extra, e.g. {extra[:5]})')
    out = {}
    for rel in expected:
        path = d / rel
        out[rel] = (path, sha_file(path))
        if video_probe and rel.endswith('.mp4'):
            if rel not in facts:
                facts[rel] = probe(frozen.root / frozen.pub / rel)
            got_facts = probe(path)
            if got_facts != facts[rel]:
                raise OverlayError(f'{path}: stream {got_facts} differs from the frozen {facts[rel]}')
    return out


def check_recordings(frozen: Frozen, rec_dir: Path, changed: list, *, video_probe: bool) -> dict:
    """``{(k, rel): (path, sha256)}`` after checking each case holds exactly the frozen changed set."""
    out, facts = {}, {}
    for k in CASES:
        for rel, v in check_set(frozen, rec_dir / f'case_{k}', changed, 'changed-world', video_probe=video_probe,
                                facts=facts).items():
            out[(k, rel)] = v
    return out


# --------------------------------------------------------------------------- task metadata
def meta_d101(frozen, recs, changed, put, ctx):
    """D10.1 lists its recordings only in the hash manifest; ``video_count`` counts the video files."""
    def update(m):
        if m.get('video_count') != sum(1 for p in frozen.public if p.startswith('records/') and p.endswith('.mp4')):
            raise OverlayError('D10.1 manifest video_count differs from the frozen video files')
        m['video_count'] += (len(CASES) - 1) * len(changed)
        if m.get('task_contract') != 'd101-short-contract-v1':
            raise OverlayError('D10.1 manifest task_contract is not the frozen contract version')
        m['task_contract'] = D101_TASK_VERSION
    ctx['manifest_extra'] = update


def meta_d102(frozen, recs, changed, put, ctx):
    rel = 'evidence/manifest.json'
    raw = frozen.read(f'{frozen.pub}/{rel}')
    data = json.loads(raw)
    seen = 0
    for seq, row in data['sequences'].items():
        old_new = row['videos']['new']
        name = f'evidence/{old_new["ego"]}'
        if name not in changed or old_new.get('sha256') != frozen.public[name]:
            raise OverlayError(f'D10.2 evidence/manifest.json: unexpected changed-world entry for {seq}')
        old_row = row['videos']['old']
        old_name = f'evidence/{old_row["ego"]}'
        if old_row.get('sha256') != frozen.public.get(old_name):
            raise OverlayError(f'D10.2 evidence/manifest.json: unexpected original-world entry for {seq}')
        old_row['sha256'] = ctx['original'].get(old_name, old_row['sha256'])
        row['videos']['new'] = {f'case_{k}': dict(old_new, ego=f'../cases/case_{k}/{name}', sha256=recs[(k, name)][1])
                                for k in CASES}
        seen += 1
    if seen != len(changed) or data.get('pair_count') != seen:
        raise OverlayError('D10.2 evidence/manifest.json does not list every changed-world recording')
    data['pair_count'] = seen * len(CASES)      # original/changed pairs: sequences x cases
    data['case_count'] = len(CASES)
    put(rel, dump(data, newline=raw.endswith(b'\n')))


def _case_rows(rows, is_changed, path_key, rel_of, recs, hash_key=None, extra_paths=()):
    """Frozen order of the unchanged rows, then the changed rows once per case (with ``case``)."""
    keep = [r for r in rows if not is_changed(r)]
    old = [r for r in rows if is_changed(r)]
    new = []
    for k in CASES:
        for r in old:
            row = dict(r)
            for key in (path_key, *extra_paths):
                row[key] = f'cases/case_{k}/{row[key]}'
            if hash_key:
                row[hash_key] = recs[(k, rel_of(r))][1]
            new.append({**{'case': k}, **row})
    return keep + new, old


def meta_d103(frozen, recs, changed, put, ctx):
    def update(m):
        rows, old = _case_rows(m['recordings'], lambda r: r['world'] == 'changed', 'video', lambda r: r['video'], recs)
        if sorted(r['video'] for r in old) != sorted(p for p in changed if p.endswith('.mp4')):
            raise OverlayError('D10.3 manifest recordings do not match the changed-world videos')
        for r in m['recordings']:
            if r['world'] == 'original':
                frames = sum(1 for p in frozen.public if p.startswith(r['video'][:-len('.mp4')] + '/')
                             and p.endswith('.png'))
                if frames != r['frame_count']:
                    raise OverlayError(f'D10.3 {r["video"]}: {frames} PNG frames, manifest says {r["frame_count"]}')
        for r in old:   # the PNG frames are the authoritative evidence: their count is the frame count
            frames = sum(1 for p in changed if p.startswith(r['video'][:-len('.mp4')] + '/') and p.endswith('.png'))
            if frames != r['frame_count']:
                raise OverlayError(f'D10.3 {r["video"]}: {frames} PNG frames, manifest says {r["frame_count"]}')
        m['recordings'] = rows
        # pairs are (sequence, case); durations sum over every changed-world recording of every case
        if m.get('pair_count') != len(old) or set(m.get('duration_sum_s', {})) != {'original', 'changed'}:
            raise OverlayError('D10.3 manifest pair_count/duration_sum_s not as frozen')
        if round(sum(r['duration_s'] for r in old), 6) != m['duration_sum_s']['changed']:
            raise OverlayError('D10.3 manifest changed duration sum differs from its recordings')
        m['pair_count'] = len(old) * len(CASES)
        m['duration_sum_s']['changed'] = round(sum(r['duration_s'] for r in old) * len(CASES), 6)
        m['case_count'] = len(CASES)
    ctx['manifest_extra'] = update


def meta_d104(frozen, recs, changed, put, ctx):
    rel = 'video_manifest.json'
    raw = frozen.read(f'{frozen.pub}/{rel}')
    rows, old = _case_rows(json.loads(raw), lambda r: r['world'] == 'new', 'video', lambda r: r['video'], recs, 'sha256')
    for r in rows:
        if r['world'] == 'old':
            if r['sha256'] != frozen.public.get(r['video']):
                raise OverlayError(f'D10.4 video_manifest.json: unexpected original-world entry {r["video"]}')
            r['sha256'] = ctx['original'].get(r['video'], r['sha256'])
    if sorted(r['video'] for r in old) != sorted(changed) or any(r['sha256'] != frozen.public[r['video']] for r in old):
        raise OverlayError('D10.4 video_manifest.json does not match the changed-world videos')
    put(rel, dump(rows, newline=raw.endswith(b'\n')))


def meta_d105(frozen, recs, changed, put, ctx):
    rel = 'evidence_manifest.json'
    raw = frozen.read(f'{frozen.pub}/{rel}')
    data = json.loads(raw)
    rows, old = _case_rows(data['videos'], lambda r: r['world'] == 'changed', 'path', lambda r: r['path'], recs,
                           extra_paths=('camera',))
    if sorted([r['path'] for r in old] + [r['camera'] for r in old]) != sorted(changed):
        raise OverlayError('D10.5 evidence_manifest.json does not list exactly the changed-world files')
    data['videos'] = rows
    put(rel, dump(data, newline=raw.endswith(b'\n')))


META = {'D10.1': meta_d101, 'D10.2': meta_d102, 'D10.3': meta_d103, 'D10.4': meta_d104, 'D10.5': meta_d105}


# --------------------------------------------------------------------------- contracts
def contract_copies(frozen: Frozen) -> list:
    """Release paths of every copy of the task's field contract (all equal bytes in the frozen tree)."""
    module = MODULES[frozen.task]
    # embedded public package as in c4_field_delivery.verify_field_binding
    pkg = {'D10.1': f'src/caesrbench/tasks/{module}', 'D10.3': 'sdk', 'D10.4': 'sdk'}.get(
        frozen.task, f'caesrbench/tasks/{module}')
    paths = [f'{frozen.pub}/field_contract.json', f'{frozen.pub}/{pkg}/field_contract.json',
             f'src/caesrbench/tasks/{module}/field_contract.json',
             f'controller/caesrbench/tasks/{module}/field_contract.json']
    found = sorted(p for p in frozen.files if p.endswith('/field_contract.json') and
                   (p.startswith(frozen.pub + '/') or f'/tasks/{module}/' in p))
    if sorted(paths) != found or len({frozen.files[p] for p in paths}) != 1:
        raise OverlayError(f'{frozen.task}: contract copies {found} are not the expected equal set {sorted(paths)}')
    return paths


def d101_inputs(frozen: Frozen, draft: Path) -> dict:
    """``{release path: bytes}`` of the D10.1 model/contract change, from the drafts (checked)."""
    module = MODULES['D10.1']
    model_src = draft / 'model_v2/src/caesrbench/tasks' / module
    public_draft = draft / 'public_v2_draft'
    frozen_src = f'{frozen.pub}/src/caesrbench/tasks/{module}'
    # model_v2 differs from the frozen public source in exactly the model files and the contract.
    for p in sorted((draft / 'model_v2/src').rglob('*')):
        if p.is_file():
            rel = f'{frozen.pub}/src/{p.relative_to(draft / "model_v2/src").as_posix()}'
            same = frozen.files.get(rel) == sha_file(p)
            if not same and p.name not in (*D101_MODEL_FILES, 'field_contract.json'):
                raise OverlayError(f'D10.1 draft: unexpected change in {p}')
    for name in D101_MODEL_FILES:
        a, b = model_src / name, public_draft / 'src/caesrbench/tasks' / module / name
        if b.exists() and a.read_bytes() != b.read_bytes():
            raise OverlayError(f'D10.1 draft: {name} differs between model_v2 and public_v2_draft')
    contract = json.loads((public_draft / 'field_contract.json').read_text())
    originals = json.loads((public_draft / 'original_parameters.json').read_text())
    if (len(contract['fields']) != D101_PARAMETERS or len(originals) != D101_PARAMETERS
            or [f['binding']['attribute'] for f in contract['fields']] != list(originals)
            or any(f['original'] != originals[f['field']] or f['element'] != 'parameters' for f in contract['fields'])):
        raise OverlayError('D10.1 draft: contract, originals and the 33 parameters disagree')
    if contract['task_version'] != D101_DRAFT_TASK_VERSION:
        raise OverlayError('D10.1 draft: unexpected task_version')
    contract['task_version'] = D101_TASK_VERSION
    for f in contract['fields']:
        f['precision_scale'] = D101_FLOOR
        if f['precision_units'] != 'log-ratio':
            raise OverlayError('D10.1 draft: a floor is not log-ratio')
    out = {'contract': contract}
    # The model source is replaced in the public package only. The release-root ``src/`` mirror must
    # stay byte-equal to ``controller/`` (``c4_publication._check_mirror``) and the builder keeps
    # controller code byte-identical, so both keep the frozen ``.py`` files; no validation or judging
    # code imports them (judging reads the contract JSON, which IS replaced in every copy).
    for name in D101_MODEL_FILES:
        out[f'{frozen_src}/{name}'] = (model_src / name).read_bytes()
    out[f'{frozen.pub}/original_parameters.json'] = (public_draft / 'original_parameters.json').read_bytes()
    out[f'{frozen.pub}/original.xml'] = (public_draft / 'original.xml').read_bytes()
    return out


# --------------------------------------------------------------------------- build
def _contract_part(task, frozen, fc, files, put, draft, count_hidden=False):
    """D10.1 model/contract and D10.3 floors (both modes); ``count_hidden``: ``record_count`` null in
    every copy. Returns ``(contract, contract sha256)``."""
    pub = frozen.pub
    # contract (and D10.1 model)
    raw_contract = frozen.read(f'{pub}/field_contract.json')
    contract = json.loads(raw_contract)
    contract_changed = task in ('D10.1', 'D10.3') or count_hidden
    if count_hidden and task not in ('D10.1', 'D10.3') and dump(contract) != raw_contract:
        raise OverlayError(f'{task}: the frozen contract format is not reproduced')
    if task == 'D10.1':
        d101 = d101_inputs(frozen, Path(draft))
        contract = d101.pop('contract')
        for path, data in d101.items():
            if path.startswith(pub + '/'):
                put(path[len(pub) + 1:], data)
            else:
                files[path] = data
    if task == 'D10.3':
        for f in contract['fields']:
            if (f['element'], f['change_type'], f['field']) in D103_THRUST:
                f['precision_scale'] = D103_THRUST_FLOOR
        scales = frozen.public_json('precision_scales.json')
        hit = 0
        for row in scales['fields']:
            if (row['element'], 'property', row['field']) in D103_THRUST:
                row['scale'], hit = D103_THRUST_FLOOR, hit + 1
        if hit != 4:
            raise OverlayError('D10.3 precision_scales.json does not list the four thrust fields')
        put('precision_scales.json', dump(scales))
    if count_hidden:
        if contract.get('record_count') != 3 or isinstance(contract.get('record_count'), bool):
            raise OverlayError(f'{task}: contract record_count is not 3')
        contract['record_count'] = None
    contract_obj = fc.FieldContract(contract)
    contract_sha = contract_obj.sha256
    if contract_changed:
        text = dump(contract)
        for path in contract_copies(frozen):
            if path.startswith(pub + '/'):
                put(path[len(pub) + 1:], text)
            else:
                files[path] = text
        raw = frozen.read(f'{pub}/instruction_config.json')
        config = json.loads(raw)
        config['contract_sha256'] = contract_sha
        text = dump(config, newline=raw.endswith(b'\n'))
        if count_hidden and task not in ('D10.1', 'D10.3'):
            from caesrbench.agentpod.tasks import c4_d10_v2_build as builder
            text = builder.dump_like(config, builder.json_format(raw))
        put('instruction_config.json', text)

    return contract, contract_sha


def _manifest_and_index(task, frozen, contract, contract_sha, files, public, put, ctx):
    """Hash manifest over the finished public tree and the interface index row; returns the manifest sha."""
    pub, spec = frozen.pub, TASKS[task]
    mname, mkey = spec['manifest'], spec['key']
    raw = frozen.read(f'{pub}/{mname}')
    manifest = json.loads(raw)
    frozen_keys = list(manifest[mkey])
    if set(frozen_keys) != set(frozen.public) - {mname}:
        raise OverlayError(f'{task}: frozen manifest does not cover the frozen public tree')
    if 'field_contract_sha256' in manifest:
        manifest['field_contract_sha256'] = contract_sha
    if 'manifest_extra' in ctx:
        ctx['manifest_extra'](manifest)
    public.pop(mname, None)
    manifest[mkey] = {p: public[p] for p in path_order(public, frozen_keys)}
    manifest_bytes = dump(manifest, newline=raw.endswith(b'\n'))
    files[f'{pub}/{mname}'] = manifest_bytes
    manifest_sha = sha_bytes(manifest_bytes)
    public[mname] = manifest_sha

    # interface index row
    raw = frozen.read(INDEX)
    index = json.loads(raw)
    rows = [r for r in index['tasks'] if r['task_id'] == task]
    if len(rows) != 1:
        raise OverlayError(f'{task}: index row missing')
    row = rows[0]
    row['contract_sha256'] = row['archive_binding']['contract_sha256'] = contract_sha
    row['archive_binding']['manifest_sha256'] = manifest_sha
    if task == 'D10.1':
        row['field_count'], row['task_version'] = len(contract['fields']), contract['task_version']
    files[INDEX] = dump(index, newline=raw.endswith(b'\n'))

    return manifest_sha


def build(task, cases_dir, rec_dir, *, releases=None, draft=D101_DRAFT, video_probe=None,
          allow_frozen_original=False, single_case=None, count_hidden=False, code_patch=None) -> dict:
    """Everything the overlay holds, in memory (recordings by path). No writes.
    ``single_case`` = K selects the single-case overlay (module docstring), optionally count-hidden."""
    if single_case is not None:
        return build_single(task, cases_dir, rec_dir, single_case, releases=releases, draft=draft,
                            video_probe=video_probe, count_hidden=count_hidden, code_patch=code_patch)
    if count_hidden:
        raise OverlayError('count-hidden mode is single-case only')
    if task not in TASKS:
        raise OverlayError(f'unknown task {task!r}')
    frozen = Frozen(Path(releases or DEFAULT_RELEASES), task)
    spec, pub = TASKS[task], frozen.pub
    fc = field_contract_module(frozen)
    changed = sorted(p for p in frozen.public if re.fullmatch(spec['changed'], p))
    if len(changed) != spec['count']:
        raise OverlayError(f'{task}: {len(changed)} frozen changed-world files, expected {spec["count"]}')
    if video_probe is None:
        video_probe = shutil.which('ffprobe') is not None
    recs = check_recordings(frozen, Path(rec_dir), changed, video_probe=video_probe)
    # Original world: re-rendered in the same pipeline as the cases, replacing
    # the frozen files at their own paths. Kept frozen only with allow_frozen_original.
    originals = sorted(p for p in frozen.public if re.fullmatch(spec['original'], p))
    if len(originals) != spec['original_count'] or set(originals) & set(changed):
        raise OverlayError(f'{task}: {len(originals)} frozen original-world files, expected {spec["original_count"]}')
    original_dir = Path(rec_dir) / 'original'
    if original_dir.exists() or original_dir.is_symlink():
        orig = check_set(frozen, original_dir, originals, 'original-world', video_probe=video_probe, facts={})
    elif allow_frozen_original:
        orig = {}
    else:
        raise OverlayError(f'{original_dir}: original-world recordings missing (--allow-frozen-original keeps '
                           'the frozen ones)')

    files, public = {}, dict(frozen.public)        # files: release path -> bytes | Path
    for p in changed:
        del public[p]

    def put(rel_public, data):
        files[f'{pub}/{rel_public}'] = data
        public[rel_public] = sha_bytes(data)

    for (k, rel), (path, digest) in sorted(recs.items()):
        files[f'{pub}/cases/case_{k}/{rel}'] = path
        public[f'cases/case_{k}/{rel}'] = digest
    for rel, (path, digest) in sorted(orig.items()):
        files[f'{pub}/{rel}'] = path
        public[rel] = digest

    contract, contract_sha = _contract_part(task, frozen, fc, files, put, draft)

    # task metadata, then the hash manifest over the finished tree
    ctx = {'original': {rel: digest for rel, (_, digest) in orig.items()}}
    META[task](frozen, recs, changed, put, ctx)
    manifest_sha = _manifest_and_index(task, frozen, contract, contract_sha, files, public, put, ctx)

    # hidden cases
    model_sha = model_fingerprint(public)
    tables = {}
    for k in CASES:
        records = load_case(Path(cases_dir) / f'case_{k}.json', contract, fc)
        tables[k] = case_table(task, k, records, contract, contract_sha, model_sha, manifest_sha)
    files[f'private/{task}.json'] = tables[1]
    return dict(task=task, frozen=frozen, files=files, originals=set(orig), remove=[f'{pub}/{p}' for p in changed], tables=tables,
                public=public, binding=dict(public_manifest_sha256=manifest_sha, contract_sha256=contract_sha,
                                            model_sha256=model_sha, task_version=contract['task_version']))


# --------------------------------------------------------------------------- single-case mode
def single_d101(frozen, recs, changed, put, ctx):
    def update(m):
        if m.get('video_count') != sum(1 for p in frozen.public if p.startswith('records/') and p.endswith('.mp4')):
            raise OverlayError('D10.1 manifest video_count differs from the frozen video files')
        if m.get('task_contract') != 'd101-short-contract-v1':
            raise OverlayError('D10.1 manifest task_contract is not the frozen contract version')
        m['task_contract'] = D101_TASK_VERSION
    ctx['manifest_extra'] = update


def single_d102(frozen, recs, changed, put, ctx):
    rel = 'evidence/manifest.json'
    raw = frozen.read(f'{frozen.pub}/{rel}')
    data = json.loads(raw)
    seen = 0
    for seq, row in data['sequences'].items():
        new = row['videos']['new']
        name = f'evidence/{new["ego"]}'
        if name not in changed or new.get('sha256') != frozen.public[name]:
            raise OverlayError(f'D10.2 evidence/manifest.json: unexpected changed-world entry for {seq}')
        new['sha256'] = recs[name][1]
        seen += 1
    if seen != len(changed) or data.get('pair_count') != seen:
        raise OverlayError('D10.2 evidence/manifest.json does not list every changed-world recording')
    put(rel, dump(data, newline=raw.endswith(b'\n')))


def single_d103(frozen, recs, changed, put, ctx):
    m = frozen.public_json('manifest.json')
    old = [r for r in m['recordings'] if r['world'] == 'changed']
    if sorted(r['video'] for r in old) != sorted(p for p in changed if p.endswith('.mp4')):
        raise OverlayError('D10.3 manifest recordings do not match the changed-world videos')
    for r in old:   # same PNG file set as frozen, so the frozen frame counts stay true
        frames = sum(1 for p in changed if p.startswith(r['video'][:-len('.mp4')] + '/') and p.endswith('.png'))
        if frames != r['frame_count']:
            raise OverlayError(f'D10.3 {r["video"]}: {frames} PNG frames, manifest says {r["frame_count"]}')


def single_d104(frozen, recs, changed, put, ctx):
    rel = 'video_manifest.json'
    raw = frozen.read(f'{frozen.pub}/{rel}')
    rows = json.loads(raw)
    new = [r for r in rows if r['world'] == 'new']
    if sorted(r['video'] for r in new) != sorted(changed) or any(r['sha256'] != frozen.public[r['video']] for r in new):
        raise OverlayError('D10.4 video_manifest.json does not match the changed-world videos')
    for r in new:
        r['sha256'] = recs[r['video']][1]
    put(rel, dump(rows, newline=raw.endswith(b'\n')))


def single_d105(frozen, recs, changed, put, ctx):
    data = frozen.public_json('evidence_manifest.json')
    old = [r for r in data['videos'] if r['world'] == 'changed']
    if sorted([r['path'] for r in old] + [r['camera'] for r in old]) != sorted(changed):
        raise OverlayError('D10.5 evidence_manifest.json does not list exactly the changed-world files')


META_SINGLE = {'D10.1': single_d101, 'D10.2': single_d102, 'D10.3': single_d103, 'D10.4': single_d104,
               'D10.5': single_d105}
TEXT_SUFFIXES = ('.json', '.md', '.txt', '.py', '.xml', '.yaml', '.yml', '.csv', '.toml', '.sh')


def _count_hidden_public(task, frozen, put, ctx):
    """Public data files without the count statement (module docstring, count-hidden mode)."""
    from caesrbench.agentpod.tasks import c4_d10_v2_build as builder
    pub = frozen.pub
    changed = []
    for rel, key in COUNT_DROPS.get(task, ()):
        raw = frozen.read(f'{pub}/{rel}')
        data = json.loads(raw)
        if data.get(key) != 3 or isinstance(data.get(key), bool):
            raise OverlayError(f'{task}: {rel} {key} is not 3')
        fmt = builder.json_format(raw)
        del data[key]
        put(rel, builder.dump_like(data, fmt))
        changed.append(f'{rel}: key {key} dropped')
    for rel, old, new in COUNT_PY_EDITS.get(task, ()):
        text = frozen.read(f'{pub}/{rel}').decode('utf-8')
        if text.count(old) != 1:
            raise OverlayError(f'{task}: {rel}: the count statement is not found exactly once')
        put(rel, text.replace(old, new).encode('utf-8'))
        changed.append(f'{rel}: {old!r} removed')
    raw = frozen.read(f'{pub}/{TEMPLATE}')
    rows = json.loads(raw)
    fmt = builder.json_format(raw)
    if not isinstance(rows, list) or len(rows) != 3 or any(r != rows[0] for r in rows) \
            or set(rows[0]) != {'element', 'change_type', 'field', 'estimate'}:
        raise OverlayError(f'{task}: {TEMPLATE} is not three identical placeholder records')
    put(TEMPLATE, builder.dump_like(rows[:1], fmt))
    changed.append(f'{TEMPLATE}: one placeholder record')
    key = COUNT_MANIFEST_DROP.get(task)
    if key:
        inner = ctx.get('manifest_extra')

        def update(m):
            if inner:
                inner(m)
            if m.get(key) != 3:
                raise OverlayError(f'{task}: manifest {key} is not 3')
            del m[key]
        ctx['manifest_extra'] = update
        changed.append(f'{TASKS[task]["manifest"]}: key {key} dropped')
    return changed


def build_single(task, cases_dir, rec_dir, k, *, releases=None, draft=D101_DRAFT, video_probe=None,
                 count_hidden=False, code_patch=None) -> dict:
    """The single-case overlay of case ``k`` (module docstring; ``count_hidden`` needs
    ``code_patch``). No writes."""
    if task not in TASKS:
        raise OverlayError(f'unknown task {task!r}')
    if k not in CASES:
        raise OverlayError(f'single case must be one of {CASES}, not {k!r}')
    frozen = Frozen(Path(releases or DEFAULT_RELEASES), task)
    spec, pub = TASKS[task], frozen.pub
    if count_hidden and code_patch is None:
        raise OverlayError('count-hidden mode requires the code patch')
    patched = code_patch_files(frozen, code_patch) if count_hidden else None
    if patched:
        source = patched['files']['src/caesrbench/tasks/c4_common/field_contract/__init__.py']
        fc = module_from_source(source, f'_c4_d10_v2_fcp_{task.replace(".", "_")}',
                                str(frozen.root / 'src/caesrbench/tasks/c4_common/field_contract/__init__.py'))
    else:
        fc = field_contract_module(frozen)
    changed = sorted(p for p in frozen.public if re.fullmatch(spec['changed'], p))
    if len(changed) != spec['count']:
        raise OverlayError(f'{task}: {len(changed)} frozen changed-world files, expected {spec["count"]}')
    if video_probe is None:
        video_probe = shutil.which('ffprobe') is not None
    recs = check_set(frozen, Path(rec_dir) / f'case_{k}', changed, 'changed-world', video_probe=video_probe,
                     facts={})
    case_path = Path(cases_dir) / f'case_{k}.json'
    if not case_path.is_file():
        raise OverlayError(f'{case_path}: case file missing')

    files, public = {}, dict(frozen.public)

    def put(rel_public, data):
        files[f'{pub}/{rel_public}'] = data
        public[rel_public] = sha_bytes(data)

    for rel, (path, digest) in sorted(recs.items()):     # replaced at the frozen paths
        files[f'{pub}/{rel}'] = path
        public[rel] = digest

    contract, contract_sha = _contract_part(task, frozen, fc, files, put, draft, count_hidden=count_hidden)
    ctx = {}
    META_SINGLE[task](frozen, recs, changed, put, ctx)
    count_changes = []
    if patched:
        for rel, data in patched['files'].items():
            if rel.startswith(pub + '/'):
                put(rel[len(pub) + 1:], data)
            else:
                files[rel] = data
        count_changes = _count_hidden_public(task, frozen, put, ctx)
    manifest_sha = _manifest_and_index(task, frozen, contract, contract_sha, files, public, put, ctx)

    # no frozen hash of a replaced recording may survive in public metadata (the builder would re-pin
    # it; here the overlay itself must be complete)
    stale = {frozen.public[p] for p in changed if frozen.public[p] != recs[p][1]}
    stale -= set(public.values())                       # identical content elsewhere: ambiguous, not stale
    for rel in sorted(public):
        if not rel.endswith(TEXT_SUFFIXES) or rel in changed:
            continue
        data = files.get(f'{pub}/{rel}')
        text = data if isinstance(data, bytes) else frozen.read(f'{pub}/{rel}') if data is None else data.read_bytes()
        found = set(re.findall(rb'(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])', text))
        if {h.decode() for h in found} & stale:
            raise OverlayError(f'{task}: {rel} still names the frozen hash of a replaced recording')

    model_sha = model_fingerprint(public)
    records = load_case(case_path, contract, fc)
    files[f'private/{task}.json'] = case_table(task, k, records, contract, contract_sha, model_sha, manifest_sha)
    return dict(task=task, frozen=frozen, files=files, originals=set(), remove=[], tables={}, single_case=k,
                recordings={f'{pub}/{p}' for p in changed}, public=public, count_hidden=bool(patched),
                count_changes=count_changes,
                code_patch=None if not patched else dict(name=patched['name'], sha256=patched['sha256']),
                binding=dict(public_manifest_sha256=manifest_sha, contract_sha256=contract_sha,
                             model_sha256=model_sha, task_version=contract['task_version']))


def _clear_out(out: Path, task: str):
    if out.exists():
        if out.is_symlink() or not out.is_dir():
            raise OverlayError(f'{out}: not a directory')
        if any(out.iterdir()):
            try:
                ok = json.loads((out / 'overlay.json').read_text()).get('task') == task
            except (OSError, ValueError):
                ok = False
            if not ok:
                raise OverlayError(f'{out}: not empty and not an overlay of {task}; refusing to replace it')
            shutil.rmtree(out)


def write(plan: dict, out: Path, case_tables: Path | None, *, link=False) -> dict:
    task, frozen = plan['task'], plan['frozen']
    if plan['tables'] and case_tables is None:
        raise OverlayError('case tables need a directory')
    out = Path(out).resolve()
    case_tables = Path(case_tables).resolve() if plan['tables'] else None
    for p in (out, case_tables) if case_tables else (out,):
        if p.is_relative_to(frozen.root.resolve()) or p.is_relative_to(Path(DEFAULT_RELEASES).resolve()):
            raise OverlayError(f'{p}: never written under the frozen releases')
    _clear_out(out, task)
    old_umask = os.umask(0o077)
    try:
        out.mkdir(parents=True, exist_ok=True)
        counts = {}
        for rel, data in sorted(plan['files'].items()):
            dest = out / 'files' / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(data, Path):
                if link:
                    try:
                        os.link(data, dest)
                    except OSError:
                        shutil.copyfile(data, dest)
                else:
                    shutil.copyfile(data, dest)
            else:
                dest.write_bytes(data)
            dest.chmod(0o600 if rel.startswith('private/') else 0o644)
        (out / 'remove.txt').write_text(''.join(p + '\n' for p in plan['remove']))
        for rel in plan['files']:
            cls = 'private' if rel.startswith('private/') else 'recordings' if '/public/cases/case_' in rel \
                or rel in plan.get('recordings', ()) else \
                'original-recordings' if rel[len(frozen.pub) + 1:] in plan['originals'] else \
                'public' if rel.startswith(frozen.pub + '/') else rel.split('/', 1)[0]
            counts[cls] = counts.get(cls, 0) + 1
        mode = (f'single-case overlay (case {plan["single_case"]}), changed-world recordings replaced in place'
                if plan.get('single_case') else f'{len(plan["remove"])} frozen changed-world files removed')
        if plan.get('count_hidden'):
            mode += (f'; count hidden (code patch {plan["code_patch"]["name"]} sha256 {plan["code_patch"]["sha256"]}; '
                     + '; '.join(plan['count_changes']) + ')')
        note = (f'v2 overlay of {task} (c4_d10_v2_overlay): {mode}; '
                f'files by class {json.dumps(counts, sort_keys=True)}; public manifest sha256 '
                f'{plan["binding"]["public_manifest_sha256"]}')
        (out / 'overlay.json').write_text(json.dumps({'task': task, 'note': note}, indent=2) + '\n')
        for k, data in plan['tables'].items():
            write_private(case_tables / f'case_{k}.json', data)
    finally:
        os.umask(old_umask)
    return dict(task=task, out=str(out), case_tables=str(case_tables) if case_tables else None, counts=counts,
                binding=plan['binding'], single_case=plan.get('single_case'),
                count_changes=plan.get('count_changes'))


# --------------------------------------------------------------------------- finalize
def finalize(task, cases_dir, built: Path, case_tables: Path) -> dict:
    """Case tables bound to a BUILT v2 tree (``V2/releases/D10.N``), read from its own files."""
    built = Path(built)
    frozen_like = type('Built', (), {})()
    frozen_like.root, frozen_like.task = built, task
    fc = field_contract_module(frozen_like)
    pub = built / f'artifacts/c4/current/{task}/public'
    spec = TASKS[task]
    manifest_sha = sha_file(pub / spec['manifest'])
    listed = json.loads((pub / spec['manifest']).read_text())[spec['key']]
    public = {}
    for p in pub.rglob('*'):
        if p.is_symlink():
            raise OverlayError(f'{p}: link in the built public tree')
        if p.is_file():
            public[p.relative_to(pub).as_posix()] = sha_file(p)
    if {k: v for k, v in public.items() if k != spec['manifest']} != listed:
        raise OverlayError(f'{built}: public tree differs from its hash manifest')
    contract = json.loads((built / f'src/caesrbench/tasks/{MODULES[task]}/field_contract.json').read_text())
    contract_sha = fc.FieldContract(contract).sha256
    model_sha = model_fingerprint(public)
    tables = {k: case_table(task, k, load_case(Path(cases_dir) / f'case_{k}.json', contract, fc), contract,
                            contract_sha, model_sha, manifest_sha) for k in CASES}
    private = built / f'private/{task}.json'
    if private.read_bytes() != tables[1]:
        raise OverlayError(f'{private}: is not case 1 bound to this tree (rebuild with the regenerated overlay)')
    for k, data in tables.items():
        write_private(Path(case_tables) / f'case_{k}.json', data)
    return dict(task=task, case_tables=str(case_tables), binding=dict(
        public_manifest_sha256=manifest_sha, contract_sha256=contract_sha, model_sha256=model_sha))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--task', required=True, choices=TASK_IDS)
    ap.add_argument('--cases', required=True, type=Path)
    ap.add_argument('--recordings', type=Path)
    ap.add_argument('--out', type=Path)
    ap.add_argument('--frozen', type=Path, default=Path(DEFAULT_RELEASES))
    ap.add_argument('--case-tables', type=Path)
    ap.add_argument('--d101-draft', type=Path, default=D101_DRAFT)
    ap.add_argument('--link', action='store_true', help='hard-link recordings into the overlay when possible')
    ap.add_argument('--allow-frozen-original', action='store_true',
                    help='keep the frozen original-world recordings when REC_DIR has no original/ (tests only)')
    ap.add_argument('--no-probe', action='store_true', help='skip the ffprobe stream comparison')
    ap.add_argument('--finalize', type=Path, help='built v2 release tree: write the case tables from it')
    ap.add_argument('--single-case', type=int, choices=CASES, metavar='K',
                    help='single-case overlay of case K (no case tables, no original/ input)')
    ap.add_argument('--count-hidden', action='store_true',
                    help='with --single-case: do not state the number of changed fields (needs --code-patch)')
    ap.add_argument('--code-patch', type=Path, metavar='PATH', help='reviewed trusted-code patch JSON')
    a = ap.parse_args(argv)
    sys.dont_write_bytecode = True
    if a.count_hidden and (a.single_case is None or a.code_patch is None):
        ap.error('--count-hidden needs --single-case K and --code-patch PATH')
    if a.code_patch is not None and not a.count_hidden:
        ap.error('--code-patch is only for --count-hidden')
    if a.single_case is not None:
        if a.finalize or a.case_tables or a.allow_frozen_original:
            ap.error('--single-case takes none of --finalize, --case-tables, --allow-frozen-original')
        if a.recordings is None or a.out is None:
            ap.error('--recordings and --out are required')
        plan = build(a.task, a.cases, a.recordings, releases=a.frozen, draft=a.d101_draft,
                     video_probe=False if a.no_probe else None, single_case=a.single_case,
                     count_hidden=a.count_hidden, code_patch=a.code_patch)
        res = write(plan, a.out, None, link=a.link)
    elif a.finalize:
        if a.case_tables is None:
            a.case_tables = a.finalize.parent.parent / 'case-tables' / a.task
        res = finalize(a.task, a.cases, a.finalize, a.case_tables)
    else:
        if a.recordings is None or a.out is None:
            ap.error('--recordings and --out are required (or --finalize)')
        if a.case_tables is None:
            a.case_tables = a.out.parent.parent / 'case-tables' / a.task
        plan = build(a.task, a.cases, a.recordings, releases=a.frozen, draft=a.d101_draft,
                     video_probe=False if a.no_probe else None, allow_frozen_original=a.allow_frozen_original)
        res = write(plan, a.out, a.case_tables, link=a.link)
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
