"""Exact D5.5 installed binding and original canonical public reconstruction."""
from dataclasses import replace
from pathlib import Path
import shutil
import tempfile
from .artifact_backend import _plain,_sha
from .c2_public import PreparedC2Public
from .schema import ContractError,FileIdentity
from .tasks.d5_artifact import _unique
from .tasks.d5_bridge import D5RegisteredAdapter

LEGACY='tasks/D5.5/native-bootstrap-contract.json'
MODULES=('d55_native_backend','d55_native_binding','d55_native_provider','d55_native_prepare',
    'd55_native_supervisor','d55_native_guest','d55_native_transport','d55_native_projection',
    'd55_native_plan','d55_native_owner','owner_messages','scoring_dependencies')


def implementation_files():
    return tuple(FileIdentity('src/caesrbench/harbor/'+name+'.py',_sha(Path(__file__).with_name(name+'.py'))) for name in MODULES)


def bind_native(registered,binding):
    if type(registered) is not D5RegisteredAdapter or binding.task_id!='D5.5':raise ContractError('Exact original D5.5 adapter required')
    task=registered.task;row=task._row(binding)
    original=next(f for f in row['public_files'] if f['path']==row['public_root']+'/contract.json')
    files=(*implementation_files(),FileIdentity(LEGACY,original['sha256']))
    inputs=dict(binding.stage_inputs);inputs['judge']=tuple(sorted(set(inputs['judge'])|{f.path for f in files}))
    result=replace(binding,private_files=_unique((*binding.private_files,*files)),stage_inputs=inputs)
    result.validate_identity(task.profiles['D5.5']);task._bindings['D5.5']=result;return result


def bootstrap_files(manifest):
    selected={manifest['release_manifest']['path']:manifest['release_manifest']['sha256'],
        manifest['selector']['path']:manifest['selector']['sha256']}
    for row in manifest['tasks'].values():
        wanted={row['public_root']+'/contract.json',*(row['task_root']+'/'+n for n in ('corpus.json','cases.json','references.json'))}
        selected.update({f['path']:f['sha256'] for f in (*row['public_files'],*row['private_files'])
            if f['path'] in wanted or f['path'].startswith('assets/runtimes/')})
        if not wanted<=selected.keys():raise ContractError('Original D5.5 bootstrap inventory incomplete')
    return selected


def _installed_adapter(root,binding,profile,manifest,public):
    if binding.task_id!='D5.5' or type(public) is not PreparedC2Public:raise ContractError('Exact D5.5 binding/public required')
    root=_plain(root);selected=bootstrap_files(manifest);original=manifest['tasks']['D5.5']['public_root']+'/contract.json'
    with tempfile.TemporaryDirectory(prefix='harbor-d55-native-metadata-') as temporary:
        metadata=_plain(temporary)
        for name,sha in selected.items():
            source=LEGACY if name==original else name;identity=FileIdentity(source,sha);identity.verify(root)
            target=metadata/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(root/source,target)
            FileIdentity(name,sha).verify(metadata);identity.verify(root)
        registered=D5RegisteredAdapter(metadata,manifest);registered.task.root=root
    old=next(b for b in registered.bindings() if b.task_id=='D5.5')
    rebuilt=bind_native(registered,registered.bind_public(old,public))
    if rebuilt!=binding:raise ContractError('Installed D5.5 binding differs from original reconstructed adapter')
    binding.verify(root,profile);return registered


def installed_adapter(root,binding,profile,manifest,public):
    from .tasks.d5_bridge import published_installed_adapter
    return published_installed_adapter(root,binding,profile,manifest,public,
        lambda: _installed_adapter(root,binding,profile,manifest,public))
