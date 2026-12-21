"""Versioned C3 public packages built only from pinned release bytes.

This module deliberately does not call wave1_package.build_public: that function
constructs a World even with initial rendering disabled. External runtime payload
is never silently installed or declared qualified by this static exporter.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import shutil

from . import RUNTIME_CONTRACT_VERSION
from .c3_contract import C3ContractContext, PROTOCOL_VERSION, check_profile
from .schema import ContractError, FileIdentity, TaskBinding, TaskProfile, canonical_bytes, digest

VERSION = 'harbor-c3-public-v1'
RELEASE_MANIFEST = FileIdentity('RELEASE_MANIFEST.json',
    '4fa5b6af7be11910b59e2849950a167b0df084a37a83b20c209d086ebab216d6')


# Exact budget phrases only. A numeric action horizon (e.g. D8.2/D9.3's
# 6000 actions), physical duration, geometry and scoring parameters are untouched.
_BUDGET_PHRASES = (
    ('6000 active wall seconds', '3600 active wall seconds'),
    ('6000-second active wall budget', '3600-second active wall budget'),
    ('active wall budget is 6000 seconds', 'active wall budget is 3600 seconds'),
    ('6000 秒 active wall-time', '3600 秒 active wall-time'),
    ('6000 s（100 分钟）', '3600 s（60 分钟）'),
    ('6000 秒（100 分钟）', '3600 秒（60 分钟）'),
    ('wall-time budget (default 6000 s)', 'wall-time budget (default 3600 s)'),
    ('Development budget is budget.json (default 6000 s)', 'Development budget is budget.json (default 3600 s)'),
    ('wall-clock budget, normally 6000 s', 'wall-clock budget, normally 3600 s'),
    ('total 6000 s wall-clock budget', 'total 3600 s wall-clock budget'),
    ('a 6000 s wall-clock budget', 'a 3600 s wall-clock budget'),
    ('100 minutes of active development (6000 seconds)', '60 minutes of active development (3600 seconds)'),
    ('process wall ceiling is 6000 s', 'process wall ceiling is 1200 s'),
    ('policy process lifetime to 6000 s', 'policy process lifetime to 1200 s'),
    ('6000 s per-case infrastructure deadline', '1200 s per-case infrastructure deadline'),
    ('per-case wall ceiling 6000 s', 'per-case wall ceiling 1200 s'),
    ('6000 policy wall seconds', '1200 policy wall seconds'),
    ('6000 second policy wall limit', '1200 second policy wall limit'),
    ('service limit is 1800 wall-clock seconds', 'service limit is 1200 wall-clock seconds'),
    ('service limit 1800 s', 'service limit 1200 s'),
    ('replay service wall limit: 1800 s', 'replay service wall limit: 1200 s'),
    ('Reminders at 20,40,60,80 and 90', 'Reminders at 20,40 and 50'),
    ('20/40/60/80/90 minutes', '20/40/50 minutes'),
    ('20/40/60/80 分钟和剩余 10 分钟提醒', '20/40 分钟和剩余 10 分钟提醒'),
    ('6000 秒包括思考、代码、工具、传输、渲染及仿真', '3600 秒包括思考、代码、工具、传输、渲染及仿真'),
)


def _budget_prose(text):
    for old, new in _BUDGET_PHRASES:
        text = text.replace(old, new)
    return text


def _published_budget_fields(public, task):
    edits = {'D7.4': [('scene.json', ('budget','active_seconds'), 6000, 3600)],
             'D9.2': [('scene.json', ('timing','dev_wall_seconds'), 6000, 3600)]}.get(task, [])
    if task == 'D8.2':
        edits = [(n, ('scoring','thresholds',k), old, new)
                 for n in ('scene.json','goal.json','task.json')
                 for k,old,new in [('active_seconds',6000,3600),('replay_seconds',1800,1200)]]
    for name, path, old, new in edits:
        file = public / name
        value = json.loads(file.read_text())
        cursor = value
        for key in path[:-1]:
            cursor = cursor[key]
        if cursor.get(path[-1]) != old:
            raise ContractError('Unexpected published C3 budget field')
        cursor[path[-1]] = new
        write(file, value)
    if task == 'D9.5':
        for name in ('scene.json','goal.json'):
            file = public / name
            value = json.loads(file.read_text())
            value['terminal_conditions'] = [_budget_prose(x) for x in value['terminal_conditions']]
            write(file, value)
    for name in ('TASK.md','INTERFACE.md','EVALUATION.md','AGENT_INSTRUCTIONS.md'):
        path = public / name
        if path.exists():
            original = path.read_text()
            updated = _budget_prose(original)
            if task == 'D9.3' and name == 'TASK.md':
                # Correct the legacy prose conversion in the new export only:
                # 6000 actions at the unchanged 0.1 s control period = 600 s.
                updated = updated.replace('6000 actions (240 simulation seconds)',
                                          '6000 actions (600 simulation seconds)')
            if updated != original:
                path.write_text(updated)


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inventory(root: Path):
    root = Path(root)
    if not root.is_dir() or root.is_symlink():
        raise ContractError('Expected regular public directory')
    out = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():
            raise ContractError('Symlink in public package')
        if path.is_file():
            out[path.relative_to(root).as_posix()] = sha(path)
        elif not path.is_dir():
            raise ContractError('Nonregular public member')
    return out


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical_bytes(value) + b'\n')


def _copy(root, member, target):
    member.verify(root)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(root) / member.path, target)
    if sha(target) != member.sha256:
        raise ContractError('Copy hash mismatch')


@dataclass(frozen=True)
class PreparedC3Public:
    directory: Path
    receipt_sha256: str

    @property
    def public(self):
        return self.directory / 'public'

    @property
    def context(self):
        return C3ContractContext.from_dict(json.loads((self.directory / 'context.json').read_text()))

    def receipt(self):
        path = self.directory / 'public_binding.json'
        if sha(path) != self.receipt_sha256:
            raise ContractError('C3 package receipt changed')
        return json.loads(path.read_text())

    def verify(self, profile):
        return verify_public(self, profile)


def prepare_public(source_root: Path, destination: Path, profile: TaskProfile, *,
                   source_manifest: FileIdentity = RELEASE_MANIFEST) -> PreparedC3Public:
    """Create a fresh static package; source_root is the selected C3 release root.

    A nondefault manifest is an explicit trusted source selection (useful for
    fixtures); its complete public allowlist and effective contract are verified.
    """
    check_profile(profile)
    source_root, destination = Path(source_root), Path(destination)
    if destination.exists() or destination.is_symlink():
        raise ContractError('C3 destination must be fresh')
    source_manifest.verify(source_root)
    manifest = json.loads((source_root / source_manifest.path).read_text())
    task, source_profile = profile.task_id, profile.data['profile']
    if manifest.get('schema') != 'c3-source-release-v1' or manifest.get('profiles', {}).get(task) != source_profile:
        raise ContractError('C3 release/profile mismatch')
    prefix = f'public/{task}/'
    selected = {p[len(prefix):]: row['sha256'] for p, row in manifest['files'].items() if p.startswith(prefix)}
    if inventory(source_root / prefix) != selected:
        raise ContractError('C3 source public files differ from selected release')
    required = {'contract.json','budget.json','task.json','c3_client.py','AGENT_INSTRUCTIONS.md','manifest.json'}
    if not required <= selected.keys():
        raise ContractError('Incomplete frozen C3 public package')
    original = json.loads((source_root / prefix / 'contract.json').read_text())
    historical_manifest = json.loads((source_root / prefix / 'manifest.json').read_text())
    if historical_manifest.get('files') != {n: h for n, h in selected.items() if n != 'manifest.json'}:
        raise ContractError('C3 frozen public manifest mismatch')
    source = dict(manifest=dict(path=source_manifest.path, sha256=source_manifest.sha256),
        release_id=manifest.get('release_id'), public_prefix=prefix, public_files=selected,
        contract_sha256=original.get('contract_sha256'))
    context = C3ContractContext.create(original, profile, source=source)
    destination.mkdir(parents=True)
    public = destination / 'public'
    public.mkdir()
    for name, value in selected.items():
        _copy(source_root, FileIdentity(prefix + name, value), public / name)
    contract = context.contract
    write(public / 'contract.json', {**contract.public(), 'contract_sha256': contract.digest})
    write(public / 'budget.json', contract.budget)
    task_data = json.loads((public / 'task.json').read_text())
    if task_data.get('contract_sha256') != original['contract_sha256']:
        raise ContractError('C3 task/source contract mismatch')
    task_data.update(protocol_version=contract.protocol_version, contract_sha256=contract.digest)
    task_data['sdk']['revision'] = VERSION
    write(public / 'task.json', task_data)
    # Exact SDK protocol edit; geometry/action checks and handshake logic remain.
    client = (public / 'c3_client.py').read_text()
    token = "self.identity['protocol_version'] != 'c3-runtime-v5'"
    if client.count(token) != 1:
        raise ContractError('Unrecognized frozen SDK protocol check')
    client = client.replace(token, f"self.identity['protocol_version'] != '{PROTOCOL_VERSION}'")
    if 'Client.get_time =' not in client and 'def get_time(' not in client:
        client += "\n# Harbor SDK convenience; the verified RPC preserves the original deadline.\ndef _harbor_get_time(self):\n    return self.rpc.call('get_time')\nClient.get_time = _harbor_get_time\n"
    (public / 'c3_client.py').write_text(client)
    text = (public / 'AGENT_INSTRUCTIONS.md').read_text()
    marker = 'Generated current contract (c3-runtime-v5):'
    if text.count(marker) != 1:
        raise ContractError('Unrecognized generated contract instruction')
    # Replace only the generated contract paragraph, preserving original goals.
    start = text.index(marker)
    end = text.find('\n', start)
    if end < 0:
        end = len(text)
    from caesrbench.tasks.c3_common.effective_contract import instructions
    paragraph = instructions(source_profile, context=context.native).split('Generated current contract (', 1)[1]
    text = text[:start] + 'Generated current contract (' + paragraph + text[end:]
    text += ('\nHarbor run timing: development has one fixed 3600-second active deadline. '
        'Time notices occur after 20, 40 and 50 elapsed minutes; get_time never extends it. '
        'Queue, setup, transfer and cleanup use separate controller limits.\n')
    if context.mode == 'replay':
        text += 'All required final replays share one 1200-second deadline.\n'
    elif context.mode == 'policy':
        text += ('Each final case has one 1200-second deadline including reset, first frame, initialization '
                 'and callbacks. Initialization is at most 60 seconds and each callback at most 10 seconds, '
                 'both clipped to the original case deadline.\n')
    (public / 'AGENT_INSTRUCTIONS.md').write_text(text)
    _published_budget_fields(public, task)
    original_public_manifest = dict(historical_manifest)
    original_public_manifest.update(schema_version=VERSION,
        files={n: h for n, h in inventory(public).items() if n != 'manifest.json'})
    write(public / 'manifest.json', original_public_manifest)
    current = inventory(public)
    context = C3ContractContext.create(original, profile, source=source,
        public_files=tuple(FileIdentity(n, h) for n, h in current.items()))
    write(destination / 'context.json', context.data)
    changed = [n for n in selected if selected[n] != current[n]]
    allowed = {'contract.json','budget.json','task.json','c3_client.py','AGENT_INSTRUCTIONS.md','manifest.json',
               'TASK.md','INTERFACE.md','EVALUATION.md','scene.json','goal.json'}
    if not set(changed) <= allowed or set(current) != set(selected):
        raise ContractError('C3 public export changed an undeclared member')
    receipt = dict(version=VERSION, task_id=task, profile_sha256=profile.sha256,
        context_sha256=context.sha256, context_file_sha256=sha(destination / 'context.json'),
        source=source, public_files=current, changed_files=changed,
        profile_blockers=profile.blockers(), runtime_qualified=False,
        model_calls=0, pod_calls=0, gpu_calls=0, worlds_constructed=0)
    write(destination / 'public_binding.json', receipt)
    result = PreparedC3Public(destination, sha(destination / 'public_binding.json'))
    result.verify(profile)
    return result


def verify_public(prepared: PreparedC3Public, profile: TaskProfile):
    receipt = prepared.receipt()
    if (receipt.get('version') != VERSION or receipt.get('task_id') != profile.task_id or
        receipt.get('profile_sha256') != profile.sha256 or receipt.get('runtime_qualified') is not False or
        receipt.get('profile_blockers') != profile.blockers()):
        raise ContractError('C3 package/profile mismatch')
    if sha(prepared.directory / 'context.json') != receipt['context_file_sha256']:
        raise ContractError('C3 package context changed')
    context = prepared.context
    if context.sha256 != receipt['context_sha256']:
        raise ContractError('C3 context identity mismatch')
    context.verify(profile=profile, public_root=prepared.public)
    if inventory(prepared.public) != receipt['public_files']:
        raise ContractError('C3 package files changed')
    contract = json.loads((prepared.public / 'contract.json').read_text())
    if contract != {**context.contract.public(), 'contract_sha256': context.contract.digest}:
        raise ContractError('C3 public/native contract mismatch')
    return dict(passed=True, context_sha256=context.sha256, contract_sha256=context.contract.digest,
                runtime_qualified=False, profile_blockers=profile.blockers())


def materialize_binding(prepared: PreparedC3Public, source_root: Path, source_binding: TaskBinding,
                        destination: Path, profile: TaskProfile, *, runtime_files: tuple[FileIdentity, ...],
                        entrypoints: dict[str, str], stage_inputs: dict[str, tuple[str, ...]],
                        runtime_root: Path | None = None) -> TaskBinding:
    """Copy exact selected private/runtime files and new public bytes into a fresh root.

    Callers explicitly select runtime descriptors/manifests, not implicit giant
    installations. A descriptor may refer to external payload; that is an input
    dependency, not dependency-closure or resource qualification. All declared
    binding files are materialized and byte-verifiable at the returned root.
    Stage allowlists are explicit; this helper never grants all private files to
    a worker on the basis of a role name.
    """
    prepared.verify(profile)
    source_root, destination = Path(source_root), Path(destination)
    runtime_root = source_root if runtime_root is None else Path(runtime_root)
    if destination.exists() or destination.is_symlink():
        raise ContractError('C3 binding destination must be fresh')
    if source_binding.task_id != profile.task_id or source_binding.profile_sha256 != profile.sha256:
        raise ContractError('C3 source binding/profile mismatch')
    public = tuple(FileIdentity('public/' + n, h) for n, h in prepared.receipt()['public_files'].items())
    context_file = FileIdentity('metadata/c3_context.json', sha(prepared.directory / 'context.json'))
    runtime_paths = {f.path for f in runtime_files}
    private = tuple(f for f in source_binding.private_files if f.path not in runtime_paths) + (context_file,)
    binding = TaskBinding(profile.task_id, profile.sha256, source_binding.source_commit,
        source_binding.selector, source_binding.release_manifest, public, private, entrypoints,
        runtime_files=runtime_files, case_ids=prepared.context.case_ids,
        stage_inputs=stage_inputs, runtime_contract_version=RUNTIME_CONTRACT_VERSION)
    prepared.context.verify(profile=profile, binding=binding)
    for name in ('development','policy'):
        if name in stage_inputs and not set(stage_inputs[name]) <= {f.path for f in public}:
            raise ContractError('C3 untrusted agent/policy side may only mount public static inputs')
    originals = {f.path:f for f in (source_binding.selector, source_binding.release_manifest, *private[:-1])}
    for f in originals.values():
        f.verify(source_root)
    for f in runtime_files:
        f.verify(runtime_root)
    destination.mkdir(parents=True)
    for f in originals.values():
        _copy(source_root, f, destination / f.path)
    for f in runtime_files:
        _copy(runtime_root, f, destination / f.path)
    for f in public:
        _copy(prepared.directory, f, destination / f.path)
    _copy(prepared.directory, FileIdentity('context.json', context_file.sha256), destination / context_file.path)
    binding.verify(destination, profile)
    write(destination / 'binding.json', binding.to_dict())
    return binding
