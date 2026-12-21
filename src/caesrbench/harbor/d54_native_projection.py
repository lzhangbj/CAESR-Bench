"""Current-case D5.4 learner/support trees; private physics never joins learner."""
from dataclasses import dataclass
import json
from pathlib import Path

from .adapters import StageInvocation
from .d52_native_projection import copy_file
from .d54_native_policy import SOURCE_PINS,SOURCE_ROOT
from .lifecycle import AcceptedArtifact,inventory
from .schema import ContractError,FileIdentity,TaskBinding,digest

EVALUATION_PUBLIC='tasks/D5.4/private/evaluation_bundle/public/'
MODEL='assets/scoring/D5.4-model/'
LEARNER_SHARED=('runner.py','sdk.py','validation.py','model.json','initial_state.json')


@dataclass(frozen=True)
class D54Projection:
    directory: Path
    binding_sha256: str
    accepted_receipt_sha256: str
    case_id: str
    learner_files: tuple[FileIdentity,...]
    support_files: tuple[FileIdentity,...]

    def verify(self):
        if (not self.directory.is_absolute() or self.directory.resolve()!=self.directory
                or any(p.is_symlink() for p in (self.directory,*self.directory.parents))):
            raise ContractError('D5.4 projection path changed')
        for role,files in (('learner',self.learner_files),('support',self.support_files)):
            actual=inventory(self.directory/role,max_bytes=None,max_entries=None)
            if actual!={f.path:f.sha256 for f in files}:
                raise ContractError('D5.4 role projection bytes/inventory changed')
            expected={p.as_posix() for f in files for p in Path(f.path).parents if p!=Path('.')}
            directories={p.relative_to(self.directory/role).as_posix() for p in (self.directory/role).rglob('*') if p.is_dir()}
            if directories!=expected:raise ContractError('D5.4 role directory inventory changed')
            for identity in files:
                path=self.directory/role/identity.path
                info=path.stat()
                if info.st_mode&0o222 or info.st_nlink!=1:
                    raise ContractError('D5.4 role projection is writable or aliased')
        return self.identity

    @property
    def identity(self):
        return dict(schema='harbor-d54-case-projection-v1',binding_sha256=self.binding_sha256,
            accepted_receipt_sha256=self.accepted_receipt_sha256,case_id=self.case_id,
            learner_files=[dict(path=f.path,sha256=f.sha256) for f in self.learner_files],
            support_files=[dict(path=f.path,sha256=f.sha256) for f in self.support_files],
            learner_has_private_physics=False,learner_has_future_cases=False,
            scientific_sources_modified=False)

    @property
    def sha256(self):return digest(self.identity)

    def capacity(self,partition):
        from .d54_split_pod import D54Partition
        if type(partition) is not D54Partition or partition.learner_control_mib!=256:
            raise ContractError('D5.4 native task requires the explicit v2 control partition')
        self.verify();measured={}
        for role in ('learner','support'):
            size=0
            for path in (self.directory/role,*(self.directory/role).rglob('*')):
                info=path.stat();size+=max(info.st_blocks*512,4096 if path.is_dir() else ((info.st_size+4095)//4096)*4096)
            measured[role]=size
        if measured['learner']>partition.input_storage_mib*1024**2:
            raise ContractError('D5.4 immutable learner inputs exceed explicit partition')
        if measured['support']>partition.support_work_mib*1024**2:
            raise ContractError('D5.4 private support projection exceeds explicit partition')
        return dict(measured_projected_allocation_bytes=measured,partition_sha256=partition.sha256,
            learner_scratch_bytes=64*1024**2,control_storage_bytes=256*1024**2,
            runtime_installation_measured=False,hard_disk_quota=False,qualification_passed=False)


def project_execution(binding,invocation,package_root,accepted,destination):
    if (type(binding) is not TaskBinding or binding.task_id!='D5.4' or type(invocation) is not StageInvocation
            or invocation.stage_id!='execution' or invocation.case_key not in binding.case_ids
            or invocation.data_plan is not None or type(accepted) is not AcceptedArtifact):
        raise ContractError('Exact original D5.4 execution and acceptance required')
    case=invocation.case_key
    if not case.isidentifier():raise ContractError('Original D5.4 case identifier required')
    expected=('python','/package/'+EVALUATION_PUBLIC+'runner.py','--case',
        '/package/'+EVALUATION_PUBLIC+f'demos/{case}/task.json','--solution','/submission/solution.py',
        '--socket','/rpc/support.sock','--output','/output/prediction.npz')
    if invocation.argv!=expected or invocation.expected_outputs!=('prediction.npz',):
        raise ContractError('D5.4 original runner argv/output contract changed')
    bound={f.path:f for f in (*binding.public_files,*binding.private_files,*(binding.runtime_files or ())) }
    selected={f.path:f for f in invocation.inputs}
    if (len(selected)!=len(invocation.inputs) or set(selected)!=set(binding.stage_inputs['execution'])
            or any(bound.get(name)!=file for name,file in selected.items())):
        raise ContractError('D5.4 original execution input mapping changed')
    package_root=Path(package_root);destination=Path(destination)
    if (not destination.is_absolute() or destination.exists() or destination.resolve()!=destination
            or destination.is_relative_to(package_root) or package_root.is_relative_to(destination)):
        raise ContractError('Fresh separate D5.4 projection destination required')
    record=accepted.verify()
    if (record['binding_sha256'],record['task_id'],record['profile_sha256'])!=(binding.sha256,'D5.4',binding.profile_sha256):
        raise ContractError('D5.4 accepted identity differs from original binding')
    destination.mkdir(parents=True)
    for role in ('learner','support'):(destination/role).mkdir()
    maps={'learner':{},'support':{}}
    def copy(role,name,target):
        file=selected.get(name)
        if file is None:raise ContractError('D5.4 role requires an unbound original input: '+name)
        if target in maps[role]:raise ContractError('D5.4 role projection collision')
        copy_file(package_root,file,destination/role/target);maps[role][target]=file.sha256
    originals=dict(SOURCE_PINS)
    for name in LEARNER_SHARED:
        if name in originals and selected.get(EVALUATION_PUBLIC+name)!=FileIdentity(EVALUATION_PUBLIC+name,originals[name]):
            raise ContractError('D5.4 evaluation runner/SDK/validator differs from original source')
        copy('learner',EVALUATION_PUBLIC+name,'public/'+name)
    for name in ('task.json','controls.npz'):
        copy('learner',EVALUATION_PUBLIC+f'demos/{case}/'+name,f'public/demos/{case}/'+name)
    task=json.loads((destination/'learner/public/demos'/case/'task.json').read_bytes())
    if (task.get('case_id'),task.get('model_file'),task.get('initial_state_file'),task.get('controls_file')) != (
            case,'../../model.json','../../initial_state.json','controls.npz'):
        raise ContractError('D5.4 current-case task references another namespace')
    for row in record['files']:
        target='submission/'+row['path'];file=FileIdentity(**row)
        copy_file(accepted.directory/'artifact',file,destination/'learner'/target)
        maps['learner'][target]=file.sha256
    # The original import namespace contains only this trusted task's pinned
    # modules. It is outside all learner trees, including the accepted source.
    for name,sha in SOURCE_PINS:
        if selected.get(SOURCE_ROOT+name)!=FileIdentity(SOURCE_ROOT+name,sha):
            raise ContractError('D5.4 support source changed')
        copy('support',SOURCE_ROOT+name,'code/'+SOURCE_ROOT.removeprefix('src/')+name)
    model=[name for name in selected if name.startswith(MODEL)]
    if MODEL+'scene.xml' not in model:raise ContractError('D5.4 original private support model missing')
    for name in sorted(model):copy('support',name,'private/model/'+name.removeprefix(MODEL))
    accepted.verify()
    result=D54Projection(destination,binding.sha256,accepted.receipt_sha256,case,
        *(tuple(FileIdentity(name,sha) for name,sha in sorted(maps[role].items())) for role in ('learner','support')))
    result.verify();return result
