"""Distinct source-bound D54 genuine-development closure; never an acceptance.

The original post binding remains historical. Development installs reconstruct
this explicit extension from original metadata, with no placeholder candidate.
Private source/scorer files stay out of the public development stage.
"""
from dataclasses import replace
from pathlib import Path
import shutil
import tempfile
from .artifact_backend import _plain,_sha
from .c2_public import PreparedC2Public
from .d54_native_binding import bind_native,bootstrap_files,LEGACY
from .schema import ContractError,FileIdentity
from .tasks.d5_artifact import _unique
from .tasks.d5_bridge import D5RegisteredAdapter

MODULES=('d54_published_release','tool_errors','d54_shell_guest','d54_shell_transport','d54_shell_controller','d54_development_archive', 'd54_development_backend', 'd54_development_binding', 'd54_development_budget', 'd54_development_build', 'd54_development_clock', 'd54_development_completion', 'd54_development_context', 'd54_development_controller', 'd54_development_driver', 'd54_development_facade', 'd54_development_history', 'd54_development_imports', 'd54_development_install', 'd54_development_instruction', 'd54_development_mailbox', 'd54_development_owner', 'd54_development_projection', 'd54_development_provider', 'd54_development_remote', 'd54_development_remote_client', 'd54_development_remote_control', 'd54_development_remote_driver', 'd54_development_remote_finish', 'd54_development_remote_inputs', 'd54_development_remote_payload', 'd54_development_remote_projection', 'd54_development_remote_scoring', 'd54_development_remote_server', 'd54_development_remote_validation', 'd54_development_remote_witness', 'd54_development_retire', 'd54_development_science', 'd54_development_scoring_client', 'd54_development_scoring_control', 'd54_development_scoring_owner', 'd54_development_scoring_worker', 'd54_development_submission', 'd54_development_supervisor', 'd54_development_verification', 'd54_development_worker')


def implementation_files():
    return tuple(FileIdentity('src/caesrbench/harbor/'+name+'.py',_sha(Path(__file__).with_name(name+'.py'))) for name in MODULES)


def bind_development(registered,binding):
    if type(registered) is not D5RegisteredAdapter or binding.task_id!='D5.4':
        raise ContractError('Exact original D54 registered adapter required for development')
    original=bind_native(registered,binding);files=implementation_files();inputs=dict(original.stage_inputs)
    inputs['judge']=tuple(sorted(set(inputs['judge'])|{f.path for f in files}))
    result=replace(original,private_files=_unique((*original.private_files,*files)),stage_inputs=inputs)
    result.validate_identity(registered.task.profiles['D5.4']);registered.task._bindings['D5.4']=result
    return result


def _installed_adapter(root,binding,profile,manifest,public):
    if binding.task_id!='D5.4' or type(public) is not PreparedC2Public:
        raise ContractError('Exact D54 genuine development binding/public required')
    root=_plain(root);selected=bootstrap_files(manifest);original=manifest['tasks']['D5.4']['public_root']+'/contract.json'
    with tempfile.TemporaryDirectory(prefix='harbor-d54-development-metadata-') as temporary:
        metadata=_plain(temporary)
        for name,sha in selected.items():
            source=LEGACY if name==original else name;identity=FileIdentity(source,sha);identity.verify(root)
            target=metadata/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(root/source,target)
            FileIdentity(name,sha).verify(metadata);identity.verify(root)
        registered=D5RegisteredAdapter(metadata,manifest);registered.task.root=root
    original=next(b for b in registered.bindings() if b.task_id=='D5.4')
    rebuilt=bind_development(registered,registered.bind_public(original,public))
    if rebuilt!=binding:raise ContractError('D54 genuine binding differs from exact original reconstructed closure')
    binding.verify(root,profile);return registered


def installed_adapter(root,binding,profile,manifest,public):
    from .tasks.d5_bridge import published_installed_adapter
    return published_installed_adapter(root,binding,profile,manifest,public,
        lambda: _installed_adapter(root,binding,profile,manifest,public))
