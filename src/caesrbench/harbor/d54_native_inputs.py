"""Complete D54 native source/runtime identity and explicit capacity preflight."""
from pathlib import Path
from .artifact_backend import _plain,_sha
from .d54_native_runtime import D54RoleRuntime,VALIDATION_SCHEMA,CONTROLLER_FILES
from .d54_native_policy import SOURCE_PINS,SOURCE_ROOT
from .d54_split_pod import D54Partition
from .schema import ContractError,FileIdentity,digest


def verify_runtime(binding,runtime):
    if type(runtime) is not D54RoleRuntime or binding.task_id!='D5.4':raise ContractError('Exact D54 original role runtime required')
    value=runtime.verify()
    if value['schema']!=VALIDATION_SCHEMA:raise ContractError('Historical D54 runtime cannot authorize original in-activity validation')
    bound={f.path:f.sha256 for f in binding.runtime_files};expected={}
    for role,folder,prefix in (('learner','rootfs/','assets/runtimes/D5.4/'),
                              ('support','dependencies/','assets/runtimes/D5.4-host/')):
        expected.update({prefix+name.removeprefix(folder):row['sha256'] for name,row in value['roles'][role]['files'].items() if name.startswith(folder)})
    if bound!=expected:raise ContractError('D54 complete original runtime inventory differs from binding')
    installed=Path(__file__).parents[1];helpers={name:_sha(installed/name) for name in CONTROLLER_FILES}
    for role in ('learner','support'):
        actual={name.removeprefix('controller/caesrbench/'):row['sha256'] for name,row in value['roles'][role]['files'].items()
            if name.startswith('controller/caesrbench/')}
        if actual!=helpers:raise ContractError('D54 static worker helper bytes differ from installed controller')
    bound_source={f.path:f.sha256 for f in binding.private_files}
    if any(bound_source.get(SOURCE_ROOT+name)!=sha for name,sha in SOURCE_PINS):
        raise ContractError('D54 original trusted service/validator/scorer source identity differs')
    fields=('learner_runtime_mib','support_runtime_mib','input_storage_mib','rpc_storage_mib','learner_control_mib')
    partition=D54Partition(**{key:value['partition'][key] for key in fields})
    return value,partition


def static_capacity_bytes(binding,package_root):
    """Only immutable installation sizes; no execution capacity authorization."""
    root=_plain(package_root)
    from .verification import published_result
    def static_bytes():
        total=0
        for f in (*binding.public_files,*binding.private_files):
            info=(root/f.path).stat();total+=max(info.st_blocks*512,((info.st_size+4095)//4096)*4096)+4096
        return total
    return published_result('d54-capacity-bytes',[str(root),digest([(f.path,f.sha256) for f in (*binding.public_files,*binding.private_files)])],static_bytes)


def controller_capacity(binding,package_root,runtime_value,controls,report_bytes):
    """Retain all case projections: deletion never steals original cleanup time.

    Counts original5GiB accepted packages, original1MiB captures, measured static
    inputs, immutable role runtime, and explicit metadata/driver/control reserve.
    Controller storage is sampled protection; it is not a filesystem hard quota.
    """
    root=_plain(package_root)
    if type(report_bytes) is not int or not 0<report_bytes<=16*1024**2:raise ContractError('Explicit D54 report protection required')
    static=static_capacity_bytes(binding,root)
    runtime=sum(row['allocated_bytes'] for row in runtime_value['roles'].values())
    runtime_wire=sum(row['bytes'] for row in runtime_value['roles'].values())
    components=dict(twelve_accepted_projections=12*5*1024**3,twenty_four_static_projections=24*static,
        twelve_capture_and_judge_copies=24*1024**2,twelve_reports=12*report_bytes,
        twelve_controller_projections=12*256*1024**2,immutable_role_runtime=runtime,logs_receipts_metadata=16*1024**3)
    required=sum(components.values())
    if required>controls.controller_storage_bytes:raise ContractError('D54 retained original projection capacity exceeds explicit controller protection')
    # runtime.json is additional wire metadata. Caller includes its actual size
    # in the final runtime stream inventory; this reserve also covers that file.
    transfer=max(runtime_wire+64*1024**2,5*1024**3+static,static+1024**2,256*1024**2)
    if transfer>controls.transfer.max_bytes:raise ContractError('D54 setup transfer cannot hold the original accepted/runtime envelope')
    if runtime+1024**3>24*1024**3:raise ContractError('D54 full judge runtime and driver reserve exceed original runtime allocation')
    if max(runtime_wire,5*1024**3+static)+1024**3>runtime_value['partition']['support_work_mib']*1024**2:
        raise ContractError('D54 staging/private inputs exceed explicit support workspace protection')
    return dict(schema='harbor-d54-controller-capacity-v1',components=components,required_bytes=required,
        controller_protection_bytes=controls.controller_storage_bytes,transfer_required_bytes=transfer,
        transfer_protection_bytes=controls.transfer.max_bytes,original_candidate_bytes=5*1024**3,
        original_prediction_bytes=1024**2,operational_limit_failure='infrastructure_error',
        sampled_enforcement=True,hard_directory_quota=False,maximum_legal_output_capacity_proven=False)
