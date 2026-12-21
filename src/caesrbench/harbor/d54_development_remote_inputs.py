"""Exact original facade public/private inputs, physically on support-work.

The full installed binding is verified by the controller before projection.
The support process rehashes the complete selected immutable projection before
constructing its original PilotSession. No candidate package or post truth is
manufactured here, and no guest receives this whole support-private tree.
"""
from .d5_time_policy import EXECUTION_SECONDS
from dataclasses import dataclass
import json
from pathlib import Path
import time

from . import d54_native_install as installer
from .d54_native_tools import FACADE_SOURCES
from .d54_native_policy import SOURCE_ROOT,SOURCE_PINS
from .schema import ContractError,FileIdentity,canonical_bytes,digest

SCHEMA='harbor-d54-support-facade-inputs-v1'
CASES=('B0_matched','D2_pitch','D3_sway','D5_twist','T1_combo','T2_replant')
PUBLIC='tasks/D5.4/public/'


def mapping(context):
    if (type(context) is not dict or context.get('schema')!='harbor-d54-development-context-v2'
            or context.get('public_cases')!=list(CASES) or context.get('development_seconds')!=3600
            or context.get('rollout_seconds')!=EXECUTION_SECONDS or set(CASES)&set(context.get('post_cases',[]))
            or context.get('candidate_snapshot_is_acceptance') is not False
            or context.get('private_inputs_exposed_to_facade') is not False
            or context.get('private_inputs_mounted_in_learner') is not False):
        raise ContractError('Exact original D54 support-facade context required')
    result={};public={};private={}
    for group,rows in ((public,context.get('public_files')),(private,context.get('private_files'))):
        if type(rows) is not list:raise ContractError('D54 support-facade source inventory missing')
        for row in rows:
            if type(row) is not dict or set(row)!={'path','sha256'}:raise ContractError('D54 source inventory row changed')
            f=FileIdentity(**row)
            if f.path in group:raise ContractError('Repeated D54 source inventory member')
            group[f.path]=f.sha256
    if public.keys()&private.keys() or not public or any(not name.startswith(PUBLIC) for name in public):
        raise ContractError('D54 public/private namespaces overlap')
    expected={**{SOURCE_ROOT+n:sha for n,sha in SOURCE_PINS},**dict(FACADE_SOURCES)}
    if any(private.get(name)!=sha for name,sha in expected.items()):raise ContractError('Original D54 source bytes changed')
    expected_refs={case:dict(trajectory='assets/references/D5.4/'+case+'/reference.npz') for case in CASES}
    if context.get('references')!=expected_refs:raise ContractError('D54 original six development truths changed')
    for name in (context.get('model'),context.get('atlas'),context.get('config'),*(r['trajectory'] for r in expected_refs.values())):
        if name not in private:raise ContractError('D54 required private source missing')
    if (context['model']!='assets/scoring/D5.4-model/scene.xml'
            or context['atlas']!='assets/scoring/D5.4-atlas/atlas.npz'
            or context['config']!='tasks/D5.4/scoring_config.json'):
        raise ContractError('D54 private source namespaces changed')
    for name,sha in FACADE_SOURCES:result['source/'+name]=dict(source=name,sha256=sha)
    for name,sha in public.items():result['package/public/'+name.removeprefix(PUBLIC)]=dict(source=name,sha256=sha)
    for name,sha in private.items():result['private/package/'+name]=dict(source=name,sha256=sha)
    return dict(sorted(result.items()))


def validate(value):
    keys={'schema','binding_sha256','context_sha256','context','mapping','inventory','workspace_owner',
        'control_protection_bytes','private_guest_mounts','activity_started'}
    if (type(value) is not dict or set(value)!=keys or value['schema']!=SCHEMA
            or digest(value['context'])!=value['context_sha256']
            or value['context'].get('binding_sha256')!=value['binding_sha256']
            or value['mapping']!=mapping(value['context']) or value['workspace_owner']!='support-work'
            or value['control_protection_bytes']!=256*1024**2
            or value['private_guest_mounts']!=[] or value['activity_started'] is not False):
        raise ContractError('D54 support-facade immutable descriptor changed')
    inventory=value['inventory']
    if type(inventory) is not dict or set(inventory)!={'files','directories','bytes','allocated_bytes'}:
        raise ContractError('Exact D54 support-facade inventory required')
    if set(inventory['files'])!=set(value['mapping']) or any(
            inventory['files'][name].get('sha256')!=row['sha256'] for name,row in value['mapping'].items()):
        raise ContractError('D54 support-facade projected input mapping changed')
    expected={p.as_posix() for name in value['mapping'] for p in Path(name).parents if p!=Path('.')}
    if inventory['directories']!=sorted(expected):raise ContractError('D54 support-facade directory inventory changed')
    return value


def _read(path):
    if path.stat().st_size>4*1024**2:raise ContractError('D54 facade descriptor exceeds fixed4MiB control protection')
    return installer._json(path.read_bytes())


def verify_tree(directory,value,*,end):
    validate(value)
    return installer._verify(installer._plain(directory),value['inventory'],end)


@dataclass(frozen=True)
class D54FacadeStaticInputs:
    directory: Path
    receipt_sha256: str

    def verify(self):
        from .verification import published_result
        FileIdentity('facade-inputs.json', self.receipt_sha256).verify(self.directory)
        return published_result('d54-facade', [str(self.directory), self.receipt_sha256], self._verify)

    def _verify(self):
        root=installer._plain(self.directory)
        if {p.name for p in root.iterdir()}!={'tree','facade-inputs.json'}:
            raise ContractError('D54 support input package inventory changed')
        FileIdentity('facade-inputs.json',self.receipt_sha256).verify(root)
        value=validate(_read(root/'facade-inputs.json'))
        verify_tree(root/'tree',value,end=time.monotonic()+3600)
        FileIdentity('facade-inputs.json',self.receipt_sha256).verify(root)
        return value


def prepare(context,binding,package_root,destination):
    # Controller-only imports; the support payload contains no registry/backend
    # imports and cannot reconstruct an alternate binding from ambient sources.
    from .d54_development_context import D54DevelopmentContext
    from .d52_native_projection import copy_file
    if type(context) is not D54DevelopmentContext:raise ContractError('Exact D54 development context required')
    root=installer._plain(package_root);target=installer._plain(destination);data=context.verify(binding,root)
    selected=mapping(data)
    if target.exists() or target.is_relative_to(root) or root.is_relative_to(target):
        raise ContractError('Fresh separate D54 support input projection required')
    target.mkdir(parents=True);tree=target/'tree';tree.mkdir();files={};allocated=0
    for name,row in selected.items():
        copy_file(root,FileIdentity(row['source'],row['sha256']),tree/name)
        info=(tree/name).stat();files[name]=dict(sha256=row['sha256'],bytes=info.st_size,mode=info.st_mode&0o777)
    directories=sorted(p.relative_to(tree).as_posix() for p in tree.rglob('*') if p.is_dir())
    for p in (tree,*tree.rglob('*')):
        info=p.stat();allocated+=max(info.st_blocks*512,4096 if p.is_dir() else ((info.st_size+4095)//4096)*4096)
    value=dict(schema=SCHEMA,binding_sha256=binding.sha256,context_sha256=context.sha256,context=data,mapping=selected,
        inventory=dict(files=files,directories=directories,bytes=sum(r['bytes'] for r in files.values()),allocated_bytes=allocated),
        workspace_owner='support-work',control_protection_bytes=256*1024**2,private_guest_mounts=[],activity_started=False)
    validate(value);receipt=target/'facade-inputs.json';receipt.write_bytes(canonical_bytes(value));receipt.chmod(0o444)
    import hashlib
    context.verify(binding,root);result=D54FacadeStaticInputs(target,hashlib.sha256(receipt.read_bytes()).hexdigest());result.verify();return result


def relocate(stage,*,receipt_sha256,support_work,seconds,support_capacity_bytes):
    """Same-volume relocation removes the monitored incoming writable alias."""
    if type(seconds) not in (int,float) or not 0<seconds<=3600 or type(support_capacity_bytes) is not int or support_capacity_bytes<=0:
        raise ContractError('Explicit D54 setup allowance and original support-work capacity required')
    stage=installer._plain(stage);root=installer._plain(support_work);end=time.monotonic()+seconds
    if stage!=root/'session/work/d54-facade-stage' or (root/'development').exists():
        raise ContractError('D54 facade uses one fresh monitored incoming path')
    FileIdentity('facade-inputs.json',receipt_sha256).verify(stage)
    if {p.name for p in stage.iterdir()}!={'tree','facade-inputs.json'}:raise ContractError('D54 facade staging inventory differs')
    value=validate(_read(stage/'facade-inputs.json'));measured=verify_tree(stage/'tree',value,end=end)
    # The owner separately accounts for retained runtime/staging and mutable
    # history. This local check never pretends the whole volume is free space.
    if measured['allocated_bytes']+256*1024**2>support_capacity_bytes:
        raise ContractError('D54 static inputs/control exceed original support-work allocation')
    if (stage/'tree').stat().st_dev!=root.stat().st_dev:raise ContractError('D54 facade relocation must remain on support-work volume')
    installer._check(end);(stage/'tree').rename(root/'development')
    verify_tree(root/'development',value,end=end)
    FileIdentity('facade-inputs.json',receipt_sha256).verify(stage)
    (stage/'facade-inputs.json').unlink();stage.rmdir();installer._check(end)
    return dict(schema='harbor-d54-support-facade-relocation-v1',inputs_sha256=receipt_sha256,
        context_sha256=value['context_sha256'],measured_static_bytes=measured['allocated_bytes'],
        staging_alias_removed=True,workspace_owner='support-work',activity_started=False,process_started=False)


def original_facade(support_work,value,*,end,clock=time.monotonic):
    from .d54_development_facade import OriginalFacade
    root=installer._plain(support_work);tree=root/'development';verify_tree(tree,value,end=end)
    data=value['context'];private=tree/'private/package'
    config=installer._json((private/data['config']).read_bytes())
    # Only descriptors are passed: no MuJoCo model/array/scorer is constructed.
    result=OriginalFacade(source_root=tree/'source',public_root=tree/'package',output=tree/'work',
        model=str(private/data['model']),atlas=str(private/data['atlas']),config=config,
        references={case:str(private/row['trajectory']) for case,row in data['references'].items()},clock=clock)
    installer._check(end);return result
