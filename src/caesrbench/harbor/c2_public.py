"""Versioned C2 public identities, not admission or a replacement scientific ABI.

Only pinned public files are copied. Historical readiness is a source fact; no
runtime payload, private scorer, media rebuild or model qualification runs here.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import re
import shutil

from .c1_public import (_bytes, _deadline, _inventory, _plain,
                        _normalize_public_manifest, _refresh_public_manifest)
from .schema import ContractError, FileIdentity, TaskBinding, TaskProfile, digest, relative_path

VERSION = 'harbor-c2-public-v1'
RELEASE = 'c2-release-20261105-r2'
ROOT_PINS = {
    'release.json': '4e6d84caa29f7a27bf73aa8393bbee2251d6f80451ad17c784d0b135544483ad',
    'source_manifest.json': '42d249e39660e7b9c2daf2210d8dba799af34eeaea6ffb763786ee19add046a4',
    'controller_manifest.json': '8cb4e369eb6b96e984a90b6313de7d1a02cc481db73e3c7494524a947caf4a3e',
}
# Reviewed selected-release metadata pins, not hashes discovered from guest input.
PUBLIC_METADATA = {
    'D4.1': ('maintenance_manifest.json', '06fcf8149fc5a694f321d9e1f395e9c1748682de5f3ac15f348a94dad6bf8e25'),
    'D4.2': ('maintenance_manifest.json', '1e962851c49d2045e734a7d930fd182d12a544065335c82b3624d9fee20bb405'),
    'D4.3': ('maintenance_manifest.json', '312f2cc6bfc51973f1fb9f4e004997f655dbfaac3b217251014b0f945ed7be8c'),
    'D4.4': ('maintenance_manifest.json', '27805f01b2ceef985c33be70b27b1d4a40da933c587d3fb1655682735223aacd'),
    'D4.5': ('maintenance_manifest.json', '7b95bbed4c86d0edc116bee1cbc40b1834fd86d6e5b11bd3ed81d6f2bb5f83c3'),
    'D5.1': ('maintenance_manifest.json', '4ac6353701a8c7b8521e3c3a365c903a5d25f432c8b309ec527314823d84892c'),
    'D5.2': ('maintenance_manifest.json', 'e24be25510034c0b6bd97201710015f715e57e06808fdfc77df821e40d4f11bc'),
    'D5.3': ('maintenance_manifest.json', '539d0800a2139ac5e63a843f9c9be9a6f2c50f7d46aa8f64450d070d5b0576e0'),
    'D5.4': ('maintenance_manifest.json', '961ccc0c19d1496214a7fe5930604b4258501174920a46a56cc1dd9267f40fee'),
    'D5.5': ('maintenance_manifest.json', '496bc17963488964038b43cb5f07d30205b3de5e0e0c3aae1eaab15a1ac17698'),
    'D6.1': ('package/manifest.json', 'b094dafdd68c33e73b71fad92635050138dc5cbcc54ab822caeb25d42d16311a'),
    'D6.2': ('public_manifest.json', '7adda3ed053a467bb038103f0d94d23bfe6a9d03239cdef03ab20678467b148d'),
    'D6.3': ('public_manifest.json', '4337a4f4fe476e490cc8ead5d591959796c6aea228a3e47d388a64d0d4e4fbb9'),
    'D6.4': ('public_manifest.json', 'bf4ad612d17ac695157f7e5b9b98a23a691c9a4402dda4ab1285799337475096'),
    'D6.5': ('release-r2/manifest.json', 'ad08826d9f9ed68ce788688123d205577d0b368da0fac6a0c8521b53551efee6'),
}
PACKAGED = {'D4.1','D4.2','D4.5','D5.1','D6.1'}


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class C2SourceIdentity:
    """Trusted pins; alternate pins are explicit maintainer/test inputs only."""
    root_files: tuple[FileIdentity, ...]
    public_metadata: tuple[FileIdentity, ...]

    def __post_init__(self):
        for key in ('root_files', 'public_metadata'):
            entries = tuple(getattr(self, key))
            if len({f.path for f in entries}) != len(entries):
                raise ContractError('Duplicate C2 source pin')
            object.__setattr__(self, key, entries)


SELECTED_C2_IDENTITY = C2SourceIdentity(
    tuple(FileIdentity(p,h) for p,h in ROOT_PINS.items()),
    tuple(FileIdentity('tasks/'+t+'/'+p,h) for t,(p,h) in PUBLIC_METADATA.items()))


def _target(profile):
    if profile.task_id not in PUBLIC_METADATA or profile.data['category'] != 'C2':
        raise ContractError('Expected one of the fifteen C2 task profiles')
    if profile.data.get('case_count') != 12:
        raise ContractError('C2 public contracts preserve the twelve original formal cases')
    dev = [s for s in profile.stages if s.data['kind']=='development']
    if len(dev)!=1 or dev[0].data['active_seconds'] != 3600:
        raise ContractError('C2 development requires the fixed 3600-second target')
    if profile.data.get('limits',{}).get('submission_bytes') != 5*1024**3:
        raise ContractError('C2 preserves the original 5 GiB submission contract')


def _source(root, profile, identity):
    root = _plain(root)
    if not isinstance(identity,C2SourceIdentity) or {f.path for f in identity.root_files} != set(ROOT_PINS):
        raise ContractError('Explicit complete C2 root pins required')
    for f in identity.root_files:
        f.verify(root)
    release = json.loads((root/'release.json').read_text())
    if release.get('release') != RELEASE:
        raise ContractError('Wrong selected C2 release')
    rows = [r for r in release['tasks'] if r['task']==profile.task_id]
    if len(rows)!=1:
        raise ContractError('Selected C2 task must be unique')
    row=rows[0]; base='tasks/'+profile.task_id
    public=base+('/package/public' if profile.task_id in PACKAGED else
                 '/release-r2/public' if profile.task_id=='D6.5' else '/public')
    if row['root'] != base or row['public'] != public:
        raise ContractError('Selected C2 public boundary changed')
    meta_path=base+'/'+PUBLIC_METADATA[profile.task_id][0]
    matches=[f for f in identity.public_metadata if f.path==meta_path]
    if len(matches)!=1:
        raise ContractError('Task public metadata pin missing')
    matches[0].verify(root)
    metadata=json.loads((root/meta_path).read_text())
    task=profile.task_id
    if task.startswith('D4.'):
        expected=metadata['public_sha256']
    elif task.startswith('D5.'):
        expected=metadata['public']
    elif task=='D6.1':
        expected={p.removeprefix('public/'):h for p,h in metadata['files'].items() if p.startswith('public/')}
    elif task=='D6.5':
        expected=metadata['public_files']
    else:
        expected=metadata
    if not expected or not {'TASK.md','contract.json','corpus.json'} <= expected.keys():
        raise ContractError('Incomplete selected C2 public inventory')
    for p,h in expected.items():
        relative_path(p)
        FileIdentity(public+'/'+p,h).verify(root)
    if _inventory(root/public) != expected:
        raise ContractError('C2 source public contains undeclared or missing files')
    admission=FileIdentity(row['admission'],row['admission_sha256'])
    if not admission.path.startswith(base+'/'):
        raise ContractError('C2 historical admission escaped task boundary')
    admission.verify(root)
    historical=json.loads((root/admission.path).read_text())
    declared=historical.get('identity',{})
    if declared.get('task',declared.get('task_id')) != task:
        raise ContractError('Historical admission task mismatch')
    bound=declared.get('maintenance_manifest_sha256')
    if bound is not None and bound != matches[0].sha256:
        raise ContractError('Historical admission/public metadata disagreement')
    if task=='D6.1' and declared.get('package_sha256')!=matches[0].sha256:
        raise ContractError('D6.1 historical package identity mismatch')
    contract=json.loads((root/public/'contract.json').read_text())
    corpus=json.loads((root/public/'corpus.json').read_text())
    if contract.get('task_id')!=task or corpus.get('task_id')!=task or corpus.get('core_case_count')!=12:
        raise ContractError('Public contract/corpus task or original case count mismatch')
    if contract.get('submission',{}).get('check_policy',{}).get('max_bytes') != 5*1024**3:
        raise ContractError('Source submission contract differs from the original 5 GiB tier')
    return root,row,expected,dict(public_metadata=dict(path=matches[0].path,sha256=matches[0].sha256),
        admission=dict(path=admission.path,sha256=admission.sha256),
        historical_admission_passed=historical.get('passed'),
        verification_scope='public_identity_and_historical_admission_identity_only',
        original_runtime_requalified=False)


def _stages(profile):
    # Do not publish source provenance, private case IDs or whole profile data.
    keys=('stage_id','kind','role','active_seconds','resources','resource_group','budget_scope',
          'shared_scope_limit_seconds','concurrency','depends_on','inner_limits','algorithm_device',
          'requires_previous_resource_release')
    from .d5_time_policy import is_current
    if profile.task_id.startswith('D5.') and is_current(profile):
        keys += ('compiler_subprocess_seconds',)
    if profile.data.get('execution_resource_revision') == 'harbor-d6-execution-20261109-v1':
        keys += ('execution_limits', 'resource_semantics')
    return {s.stage_id:{k:deepcopy(s.data[k]) for k in keys if k in s.data}
            for s in profile.stages if s.data['kind'] not in ('prepare','transfer','cleanup','summary')}


def _legacy_stage(stage):
    r=stage['resources']
    return dict(cpu=r['cpu_limit'],ram_gib=None if r['memory_limit_mib'] is None else r['memory_limit_mib']/1024,
        gpu=r['gpu_count'],storage_gib=None if r['workspace_mib'] is None else r['workspace_mib']/1024,
        runtime_gib=None if r['runtime_mib'] is None else r['runtime_mib']/1024,
        seconds=stage['active_seconds'],budget_scope=stage['budget_scope'],
        shared_scope_limit_seconds=stage.get('shared_scope_limit_seconds'),
        inner_limits=deepcopy(stage.get('inner_limits',{})))


def _revised_budget(profile):
    """Only explicit new identities opt into revised public explanations."""
    from .d5_time_policy import is_current
    if not (profile.task_id.startswith('D5.') and is_current(profile)):
        return None
    stages = _stages(profile)
    value = dict(revision=profile.data['profile'],
        execution_seconds=stages['execution']['active_seconds'],
        judge_seconds=stages['judge']['active_seconds'],
        case_chain_slots=profile.data['topology']['case_chain_slots'],
        resource_time='Stage and subprocess ceilings consume the original scope; retries do not reset it.',
        interface_validity='Original submission, output, callback and file limits remain in force.',
        scoring='Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.')
    if profile.task_id in ('D5.2', 'D5.5'):
        compile_stage = 'gate_compile' if profile.task_id == 'D5.2' else 'compile'
        value.update(compiler_subprocess_seconds=stages[compile_stage]['compiler_subprocess_seconds'],
            shared_scope_limit_seconds=stages[compile_stage]['shared_scope_limit_seconds'],
            shared_scope=('public gate compile and rollout' if profile.task_id == 'D5.2'
                          else 'per-case compile and execution'),
            rollout_uses_remaining_scope=True)
    if profile.task_id == 'D5.4':
        value['learner_limits'] = deepcopy(stages['execution']['inner_limits']['learner'])
        value['public_run_seconds'] = 'min(1200, remaining active development seconds)'
    return value


def _budget_prose(profile):
    policy = _revised_budget(profile)
    if policy is None:
        return ''
    text = (f"\nHarbor budget revision {policy['revision']}: execution has 1200 seconds per case; "
            f"judging has 600 seconds per case; case-chain concurrency is {policy['case_chain_slots']}. ")
    if profile.task_id in ('D5.2', 'D5.5'):
        text += (f"The compiler subprocess has a 600-second ceiling. {policy['shared_scope'].capitalize()} "
                 "share one 1200-second scope, including wrapper overhead; rollout receives only its "
                 "remaining time. Retries never renew that scope. ")
    if profile.task_id == 'D5.2':
        text += 'After the public validity gate passes, the same fixed plugin serves all twelve serial probes. '
    if profile.task_id == 'D5.4':
        text += ('The learner wall and CPU limits are 1200 seconds; public runs use min(1200, remaining '
                 'active development seconds). The 500000 support-call, 2 GiB learner memory, '
                 '64 MiB writable scratch, 128-file and 16 MiB single-file limits remain in force. ')
    return text + ' '.join(policy[key] for key in ('resource_time', 'interface_validity', 'scoring')) + '\n'


def _policy(profile, contract, budget, corpus):
    stages=_stages(profile)
    contract=deepcopy(contract);budget=deepcopy(budget);corpus=deepcopy(corpus)
    # Keep task_version, metric, physical clock, callback and output ABI unchanged.
    contract.update(schema=VERSION,publication_version=VERSION,harbor_stages=stages,
                    harbor_runtime_qualified=False)
    contract.setdefault('lifecycle',{})['development_seconds']=3600
    contract.setdefault('common_time_policy',{}).update(formal_seconds=3600,
        elapsed_reminder_seconds=1200,remaining_warning_seconds=600,retries_reset_deadline=False,
        extra_five_minute_warning=False)
    contract['stages']={alias:_legacy_stage(stages[stage]) for alias,stage in
        [('development','development'),('simulation','execution'),('scoring','judge')]}
    budget.update(publication_version=VERSION,task_id=profile.task_id,target_profile_sha256=profile.sha256,
        development_seconds=3600,submission_deadline_utc=None,submission_bytes=5*1024**3,
        harbor_stages=stages,harbor_runtime_qualified=False,official_run=False,
        agent_time_policy='periodic-20m-final-10m-v1',reminder_interval_seconds=1200,
        finalization_warning_seconds=600,retries_reset_deadline=False,extra_five_minute_warning=False,
        evaluation_seconds_per_case=stages['execution']['active_seconds'],
        scoring_seconds_per_case=stages['judge']['active_seconds'])
    for key,stage,timing in [('agent_dev','development','active_seconds'),
                            ('simulation','execution','seconds_per_case'),('scoring','judge','seconds_per_case')]:
        value=_legacy_stage(stages[stage]);value[timing]=value.pop('seconds');budget[key]=value
    revised = _revised_budget(profile)
    if revised is not None:
        contract['harbor_budget_policy'] = deepcopy(revised)
        budget['harbor_budget_policy'] = revised
    corpus['formal_development_seconds']=3600
    return contract,budget,corpus


def _instructions(text,profile):
    # Replace explicit budget prose only, never physical data/parameter values.
    text=re.sub(r'6000(?= active seconds| active development seconds| seconds(?: total development| including model| \(100 minutes\))| s total|-second (?:development )?deadline)', '3600',text)
    text=text.replace('Formal development is 6000 seconds','Formal development is 3600 seconds')
    text=text.replace('100 minutes / 3600 active seconds','60 minutes / 3600 active seconds')
    text=text.replace('3600 active seconds (100 minutes)','3600 active seconds (60 minutes)')
    text=text.replace('3600 seconds (100 minutes)','3600 seconds (60 minutes)')
    for old,new in (
        ('6000 seconds development','3600 seconds development'),
        ('6000-second development session','3600-second development session'),
        ('6000 total development seconds','3600 total development seconds'),
        ('开发预算最多 6000 秒','开发预算最多 3600 秒'),
        ('总开发时间为 6000 s','总开发时间为 3600 s'),
        ('总开发时间 6000 秒','总开发时间 3600 秒'),
        ('Queuing is included for D5.5 deadline-only development; other controllers keep their declared phase accounting.',
         'Shared controller queue/setup budgets are separate from active development.'),
    ):
        text=text.replace(old,new)
    text=re.sub(r'(?m)^(\| Agent development \|[^\n]*)100 min',r'\g<1>60 min',text)
    seconds=next(s.data['active_seconds'] for s in profile.stages if s.stage_id=='execution')
    text=text.replace('Frozen evaluation execution has 2400 seconds per case',
                      f'Frozen evaluation execution has {seconds} seconds per case')
    if profile.task_id=='D5.3':
        text=text.replace('1800 seconds per isolated replay',f'{seconds} seconds per isolated replay')
        text=text.replace('隔离回放每案例最多 1800 秒',f'隔离回放每案例最多 {seconds} 秒')
    if _revised_budget(profile) is not None:
        if profile.task_id == 'D5.4':
            text = text.replace('900-second and 500000-support-call limits',
                                '1200-second wall/CPU and 500000-support-call limits')
            text = text.replace('900 s wall time', '1200 s wall time')
            text = text.replace('900 CPU seconds', '1200 CPU seconds')
            text = text.replace('original 900-second/500000-support-call protocol limits',
                                '1200-second wall/CPU and 500000-support-call protocol limits')
        if profile.task_id == 'D5.5':
            text = text.replace('单案例上限 600 s', '单案例编译与执行共用 1200 s，编译器上限 600 s')
            text = text.replace('编译、准备、传输、评分和渲染分开计时',
                                '编译与执行共用同一期限；准备、传输、评分和渲染另行计时')
            text = text.replace('包含模型、排队、编译、运行和工具',
                                '包含模型、编译、运行和工具；排队与准备预算独立')
    return text


@dataclass(frozen=True)
class PreparedC2Public:
    directory: Path
    receipt_sha256: str

    @property
    def public(self):
        return self.directory/'public'

    def receipt(self):
        FileIdentity('public_binding.json',self.receipt_sha256).verify(_plain(self.directory))
        return json.loads((self.directory/'public_binding.json').read_text())

    def public_files(self,prefix='public'):
        relative_path(prefix)
        return tuple(FileIdentity(prefix+'/'+p,h) for p,h in sorted(self.receipt()['public_files'].items()))


def prepare_public(release_root,destination,profile:TaskProfile,*,source_identity=SELECTED_C2_IDENTITY):
    _target(profile)
    root,row,expected,source=_source(release_root,profile,source_identity)
    destination=_plain(destination)
    if destination.exists() or destination.is_relative_to(root) or root.is_relative_to(destination):
        raise ContractError('C2 output must be absent and disjoint from frozen source')
    destination.mkdir(parents=True,mode=0o700);public=destination/'public';public.mkdir(mode=0o700)
    changes={}
    try:
        for name,h in expected.items():
            target=public/name;target.parent.mkdir(parents=True,exist_ok=True)
            source_path=root/row['public']/name
            shutil.copyfile(source_path,target)
            # Native public toolchains include executables (e.g. D5.2 uipc).
            # Retain ordinary permissions, never propagate setuid/setgid bits.
            target.chmod(source_path.stat().st_mode & 0o777)
            FileIdentity(name,h).verify(public)
        def update(name,raw):
            path=public/name;before=_sha(path.read_bytes()) if path.exists() else None
            if before != _sha(raw):
                path.write_bytes(raw);changes[name]=dict(source_sha256=before,target_sha256=_sha(raw))
        original={name:json.loads((public/name).read_text()) if (public/name).exists() else {}
                  for name in ('contract.json','budget.json','corpus.json')}
        migrated=_policy(profile,original['contract.json'],original['budget.json'],original['corpus.json'])
        for name,value in zip(('contract.json','budget.json','corpus.json'),migrated):update(name,_bytes(value))
        for name in expected:
            if '/' not in name and name.endswith('.md'):
                text=_instructions((public/name).read_text(),profile)
                if name in ('TASK.md','TASK_DETAILS.md','SDK.md','DEVELOPMENT.md','PROMPT.md'):
                    notice = ('\nHarbor publication: active development is 3600 seconds. The trusted controller provides the '
                        'fixed deadline and elapsed 20/40/50-minute notices. Retries do not reset it. '
                        'budget.json and contract.json/harbor_stages are authoritative for outer resources and stage '
                        'deadlines; older resource tables describe source allocations. Original physical clocks, '
                        'submission ABI and inner learner/support limits remain in force. This public identity alone '
                        'does not qualify a runtime or authorize execution.\n')
                    if _revised_budget(profile) is not None:
                        notice = notice.replace('submission ABI and inner learner/support limits remain in force.',
                                                'submission ABI remain in force; revised time limits are specified below.')
                    text += notice + _budget_prose(profile)
                update(name,text.encode())
        if (public/'public_manifest.json').exists():
            manifest=_inventory(public);manifest.pop('public_manifest.json');update('public_manifest.json',_bytes(manifest))
        files=_inventory(public)
        _source(root,profile,source_identity)
        receipt=dict(schema_version=VERSION,task_id=profile.task_id,profile_sha256=profile.sha256,
            source_release=RELEASE,source_root_pins={f.path:f.sha256 for f in source_identity.root_files},
            source=source,source_public_prefix=row['public'],source_public_files=expected,
            public_files=files,prepared_public_sha256=digest(files),changes=changes,original_public_policy=original,
            public_executable_bits={name:(public/name).stat().st_mode & 0o111 for name in files},
            profile_blockers=profile.blockers(),harbor_runtime_qualified=False,official_run=False,
            generator_sha256=_sha(Path(__file__).read_bytes()))
        raw=_bytes(receipt);(destination/'public_binding.json').write_bytes(raw);(destination/'public_binding.json').chmod(0o600)
        package=PreparedC2Public(destination,_sha(raw));verify_public(package,profile);return package
    except BaseException:
        shutil.rmtree(destination);raise


def verify_public(package,profile,*,trusted_deadline_utc=None):
    if profile.task_id != 'D5.4':
        if trusted_deadline_utc is not None:
            return _verify_public(package,profile,trusted_deadline_utc=trusted_deadline_utc)
        from .verification import shared_static_result
        package.receipt()
        return shared_static_result('shared.c2-public-v1',
            [str(package.directory),package.receipt_sha256,profile.sha256],
            lambda:_verify_public(package,profile,trusted_deadline_utc=None))
    from .verification import published_result
    package.receipt()  # Small descriptor remains freshly checked.
    return published_result('d54-public', [str(package.directory),package.receipt_sha256,profile.sha256,trusted_deadline_utc],
        lambda:_verify_public(package,profile,trusted_deadline_utc=trusted_deadline_utc))


def _verify_public(package,profile,*,trusted_deadline_utc=None):
    _target(profile);receipt=package.receipt()
    if receipt['schema_version']!=VERSION or receipt['task_id']!=profile.task_id or receipt['profile_sha256']!=profile.sha256:
        raise ContractError('C2 publication/profile identity mismatch')
    actual=_inventory(_plain(package.public));path=package.public/'budget.json';raw=path.read_bytes();budget=json.loads(raw)
    if {name:(package.public/name).stat().st_mode & 0o111 for name in actual} != receipt['public_executable_bits']:
        raise ContractError('C2 public executable permissions changed')
    if raw!=_bytes(budget):raise ContractError('Noncanonical C2 budget')
    if trusted_deadline_utc is not None:_deadline(trusted_deadline_utc)
    if budget.get('submission_deadline_utc')!=trusted_deadline_utc:raise ContractError('Trusted fixed deadline mismatch')
    normalized=dict(actual);budget['submission_deadline_utc']=None;normalized['budget.json']=_sha(_bytes(budget))
    normalized=_normalize_public_manifest(package.public,actual,normalized)
    if normalized!=receipt['public_files'] or digest(normalized)!=receipt['prepared_public_sha256']:
        raise ContractError('C2 public bytes changed outside the trusted deadline')
    if budget['development_seconds']!=3600 or budget['harbor_stages']!=_stages(profile):
        raise ContractError('C2 stage policy differs from target')
    return dict(passed=True,prepared_public_sha256=digest(normalized),actual_public_sha256=digest(actual),
                deadline_utc=trusted_deadline_utc,harbor_runtime_qualified=False,official_run=False)


def publish_deadline(package,profile,deadline_utc):
    """Write a disposable session copy once; preserve canonical binding installation."""
    _deadline(deadline_utc);verify_public(package,profile)
    path=package.public/'budget.json';budget=json.loads(path.read_text());budget['submission_deadline_utc']=deadline_utc
    path.write_bytes(_bytes(budget))
    _refresh_public_manifest(package.public,_inventory(package.public))
    return verify_public(package,profile,trusted_deadline_utc=deadline_utc)


def replace_public_binding(binding:TaskBinding,profile:TaskProfile,package:PreparedC2Public,*,
                           source_public_prefix:str,target_public_prefix='public'):
    """Replace canonical public identities; preserve private/runtime/case declarations."""
    binding.validate_identity(profile);verify_public(package,profile);receipt=package.receipt()
    old=relative_path(source_public_prefix)+'/';new=relative_path(target_public_prefix)+'/'
    expected={f.path.removeprefix(old):f.sha256 for f in binding.public_files if f.path.startswith(old)}
    if len(expected)!=len(binding.public_files) or expected!=receipt['source_public_files']:
        raise ContractError('Binding public inventory differs from selected C2 source')
    mapping={old+p:new+p for p in expected};added=set(receipt['public_files'])-set(expected)
    allowlists={}
    for stage,paths in binding.stage_inputs.items():
        changed=[mapping.get(p,p) for p in paths]
        if stage=='development' or any(old+n in paths for n in ('TASK.md','contract.json','budget.json')):
            changed.extend(new+n for n in sorted(added))
        allowlists[stage]=tuple(dict.fromkeys(changed))
    result=replace(binding,public_files=package.public_files(target_public_prefix),stage_inputs=allowlists,
                   entrypoints={s:mapping.get(p,p) for s,p in binding.entrypoints.items()})
    result.validate_identity(profile);return result
