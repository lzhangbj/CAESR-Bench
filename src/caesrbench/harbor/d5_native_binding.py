"""Reopen original D5.1/D5.3 bindings after canonical public publication."""
from dataclasses import replace
import shutil
from pathlib import Path
import tempfile

from .artifact_backend import _plain,_sha
from .c2_public import PreparedC2Public
from .d5_native_runtime import TASKS
from .schema import ContractError,FileIdentity
from .tasks.d5_artifact import _unique
from .tasks.d5_bridge import D5RegisteredAdapter

MODULES=('d5_native_runtime','d5_native_worker','d5_native_guest','d5_native_install',
         'd53_native_worker','d5_native_backend','d5_native_binding','d5_native_provider','d5_native_prepare','d5_native_plan')


def legacy_path(task):
    if task not in TASKS:raise ContractError('Exact ordinary D5 task required')
    return 'tasks/'+task+'/native-bootstrap-contract.json'


def implementation_files():
    return tuple(FileIdentity('src/caesrbench/harbor/'+name+'.py',
        _sha(Path(__file__).with_name(name+'.py'))) for name in MODULES)


def bind_native(registered,binding):
    if type(registered) is not D5RegisteredAdapter or binding.task_id not in TASKS:
        raise ContractError('Exact original ordinary D5 adapter required')
    task=registered.task;row=task._row(binding)
    original=next(f for f in row['public_files'] if f['path']==row['public_root']+'/contract.json')
    files=(*implementation_files(),FileIdentity(legacy_path(binding.task_id),original['sha256']))
    inputs=dict(binding.stage_inputs);inputs['judge']=tuple(sorted(set(inputs['judge'])|{f.path for f in files}))
    result=replace(binding,private_files=_unique((*binding.private_files,*files)),stage_inputs=inputs)
    result.validate_identity(task.profiles[binding.task_id]);task._bindings[binding.task_id]=result
    return result


def bootstrap_files(manifest,task):
    """Small exact metadata view; no runtime payload or private reference copies."""
    if task not in TASKS:raise ContractError('Exact original ordinary D5 task required')
    selected={manifest['release_manifest']['path']:manifest['release_manifest']['sha256'],
              manifest['selector']['path']:manifest['selector']['sha256']}
    for row in manifest['tasks'].values():
        wanted={row['public_root']+'/contract.json',*(row['task_root']+'/'+n for n in ('corpus.json','cases.json','references.json'))}
        selected.update({f['path']:f['sha256'] for f in (*row['public_files'],*row['private_files'])
            if f['path'] in wanted or f['path'].startswith('assets/runtimes/')})
        if not wanted<=selected.keys():raise ContractError('Original D5 bootstrap inventory incomplete')
    return selected


def reconstruct_registered(root,manifest,task):
    root=_plain(root);selected=bootstrap_files(manifest,task)
    original=manifest['tasks'][task]['public_root']+'/contract.json'
    with tempfile.TemporaryDirectory(prefix='harbor-d5-native-metadata-') as temporary:
        metadata=_plain(temporary)
        for name,sha in selected.items():
            source=legacy_path(task) if name==original else name
            identity=FileIdentity(source,sha);identity.verify(root)
            target=metadata/name;target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(root/source,target);FileIdentity(name,sha).verify(metadata);identity.verify(root)
        registered=D5RegisteredAdapter(metadata,manifest);registered.task.root=root
    return registered


def _installed_adapter(root,binding,profile,manifest,public):
    if binding.task_id not in TASKS:raise ContractError('Exact ordinary D5 binding required')
    if type(public) is not PreparedC2Public:raise ContractError('Exact canonical D5 public package required')
    registered=reconstruct_registered(root,manifest,binding.task_id)
    old=next(b for b in registered.bindings() if b.task_id==binding.task_id)
    rebuilt=bind_native(registered,registered.bind_public(old,public))
    if rebuilt!=binding:raise ContractError('Installed D5 binding differs from original reconstructed adapter')
    binding.verify(root,profile)
    return registered


def installed_adapter(root,binding,profile,manifest,public):
    from .tasks.d5_bridge import published_installed_adapter
    return published_installed_adapter(root,binding,profile,manifest,public,
        lambda: _installed_adapter(root,binding,profile,manifest,public))
