"""Current-case projection built inside support-work from the persistent facade.

Submission and original run history do not travel through the controller. Only
the selected current learner inputs cross to the existing read-only input
volume. Private model/scorer inputs remain support-only. No activity clock,
service, learner or science starts during this operation.
"""
from dataclasses import asdict
import os
from pathlib import Path
import stat

from . import d54_native_install as installer,d54_development_install as relocation
from .d54_development_facade import D54DevelopmentSnapshot,FacadeRequest
from .d54_development_remote import D54RemoteFacadeSession
from .d54_development_remote_inputs import validate,PUBLIC
from .d54_native_policy import SOURCE_ROOT,SOURCE_PINS
from .schema import ContractError,canonical_bytes,digest


def validate_partition(value):
    """Pure check of the exact already admitted split-volume descriptor."""
    keys={'schema','learner_runtime_mib','support_runtime_mib','input_storage_mib','rpc_storage_mib',
        'learner_control_mib','learner_scratch_mib','support_work_mib','workspace_total_mib','runtime_total_mib',
        'learner_cpu','learner_memory_mib','learner_gpu','support_cpu','support_memory_mib','support_gpu'}
    fixed=dict(schema='harbor-d54-split-pod-v2',learner_control_mib=256,learner_scratch_mib=64,
        workspace_total_mib=65536,runtime_total_mib=24576,learner_cpu=1,learner_memory_mib=2048,
        learner_gpu=0,support_cpu=15,support_memory_mib=30720,support_gpu=1)
    if (type(value) is not dict or set(value)!=keys or any(value[k]!=v or type(value[k]) is not type(v) for k,v in fixed.items())
            or any(type(value[k]) is not int or value[k]<=0 for k in keys-{'schema','learner_gpu'})
            or value['learner_runtime_mib']<=256 or value['learner_runtime_mib']+value['support_runtime_mib']!=24576
            or value['input_storage_mib']<5120 or value['rpc_storage_mib']>64
            or value['support_work_mib']!=65536-64-value['input_storage_mib']-value['rpc_storage_mib']
            or value['support_work_mib']<1024):
        raise ContractError('D54 facade partition differs from original aggregate/role resources')
    return dict(input_capacity_bytes=value['input_storage_mib']*1024**2,
        support_capacity_bytes=value['support_work_mib']*1024**2)


def _subinventory(inventory,prefix):
    prefix=prefix+'/'
    files={name.removeprefix(prefix):row for name,row in inventory['files'].items() if name.startswith(prefix)}
    directories=sorted(name.removeprefix(prefix) for name in inventory['directories'] if name.startswith(prefix))
    return dict(files=files,directories=directories,bytes=sum(r['bytes'] for r in files.values()),allocated_bytes=0)


def verify_static(session,value):
    if type(session) is not D54RemoteFacadeSession:raise ContractError('Exact live D54 support facade required')
    session.verify();validate(value)
    if value['context_sha256']!=session.mailbox.claim['context_sha256']:
        raise ContractError('D54 current projection belongs to another support context')
    root=session.root/'development'
    if {p.name for p in root.iterdir()}!={'source','package','private','work'}:
        raise ContractError('D54 persistent immutable/mutable namespace changed')
    for name in ('source','package','private'):
        installer._verify(root/name,_subinventory(value['inventory'],name),session.deadline.end)
    session.verify()


def _usage(root,end):
    root=installer._plain(root);device=root.stat().st_dev;total=0
    for base,dirs,files in os.walk(root,followlinks=False):
        for path in (Path(base),*(Path(base)/name for name in files)):
            installer._check(end);info=path.lstat()
            if info.st_dev!=device or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                raise ContractError('D54 support workspace has an unexpected mount/link/special file')
            if stat.S_ISREG(info.st_mode) and info.st_nlink!=1:raise ContractError('D54 support workspace contains a file alias')
            total+=max(info.st_blocks*512,4096 if path.is_dir() else ((info.st_size+4095)//4096)*4096)
        for name in dirs:
            if (Path(base)/name).is_symlink():raise ContractError('D54 support workspace has a linked directory')
    return total


def _copy(origin,target,sha,end):
    origin=installer._plain(origin);target=installer._plain(target);installer._check(end)
    if installer._hash(origin,end)!=sha:raise ContractError('D54 original current-case input changed')
    target.parent.mkdir(parents=True,exist_ok=True)
    with origin.open('rb') as source,target.open('xb') as destination:
        while chunk:=source.read(1024**2):installer._check(end);destination.write(chunk)
    target.chmod(0o444|(origin.stat().st_mode&0o111))
    if installer._hash(target,end)!=sha or installer._hash(origin,end)!=sha:
        raise ContractError('D54 current-case projection changed while copying')


def stage_current_case(session,value,*,input_capacity_bytes,support_capacity_bytes):
    verify_static(session,value);request=session.pending;snapshot=session.facade._snapshot
    if (type(request) is not FacadeRequest or request is not session.facade._pending
            or request.kind!='run_development' or type(snapshot) is not D54DevelopmentSnapshot
            or session.paused or session._case_projection is not None or request.case_id not in value['context']['public_cases']):
        raise ContractError('D54 projection requires the same suspended original run and frozen snapshot')
    if any(type(n) is not int or n<=0 for n in (input_capacity_bytes,support_capacity_bytes)):
        raise ContractError('Explicit original D54 role-volume capacities required')
    record=snapshot.verify(request);end=session.deadline.end;stage=session.root/'session/work/d54-case-stage'
    if stage.exists():raise ContractError('D54 previous current-case staging was not retired')
    context=value['context'];case=request.case_id;tree=session.root/'development';rows={'learner':{},'support':{}}
    def selected(role,name,target):
        original='package/public/'+name.removeprefix(PUBLIC) if name.startswith(PUBLIC) else 'private/package/'+name
        row=value['mapping'].get(original)
        if row is None or row['source']!=name or target in rows[role]:raise ContractError('D54 current-case source mapping differs')
        rows[role][target]=(tree/original,row['sha256'])
    for name in context['case_learner_paths'][case]:selected('learner',name,'public/'+name.removeprefix(PUBLIC))
    for name,sha in record['files'].items():rows['learner']['submission/'+name]=(snapshot.directory/name,sha)
    for name in (*[SOURCE_ROOT+n for n,_ in SOURCE_PINS],
                 'src/caesrbench/tasks/c2_common/metric.py','src/caesrbench/tasks/d4_common/tail_metrics.py'):
        selected('support',name,'code/'+name.removeprefix('src/'))
    model='assets/scoring/D5.4-model/'
    for row in context['private_files']:
        if row['path'].startswith(model):selected('support',row['path'],'private/model/'+row['path'].removeprefix(model))
    for name,target in ((context['atlas'],'private/scoring/atlas.npz'),(context['config'],'private/scoring/config.json'),
                        (context['references'][case]['trajectory'],'private/scoring/reference.npz')):
        selected('support',name,target)
    projected={}
    for role in rows:
        size=sum(max(path.stat().st_blocks*512,((path.stat().st_size+4095)//4096)*4096) for path,_ in rows[role].values())
        directories={p for name in rows[role] for p in Path(name).parents}
        projected[role]=size+4096*len(directories)
    used=_usage(session.root,end)
    # Stage plus relocated private support copy coexist until relocation retires
    # the stage. Learner target is on its separately admitted input volume.
    required=used+projected['learner']+2*projected['support']+256*1024**2
    if projected['learner']>input_capacity_bytes or required>support_capacity_bytes:
        raise ContractError('D54 current snapshot/history/staging exceed original support/input allocation')
    session._case_projection='preparing'
    stage.mkdir(parents=True)
    for role in rows:
        (stage/role).mkdir()
        for target,(origin,sha) in sorted(rows[role].items()):_copy(origin,stage/role/target,sha,end)
    snapshot.verify(request);verify_static(session,value)
    identity=dict(schema='harbor-d54-development-case-projection-v1',binding_sha256=value['binding_sha256'],
        snapshot_sha256=snapshot.sha256,context_sha256=value['context_sha256'],request_nonce=request.nonce,
        facade_request_sha256=digest(asdict(request)),case_id=case,
        learner_files=[dict(path=n,sha256=row[1]) for n,row in sorted(rows['learner'].items())],
        support_files=[dict(path=n,sha256=row[1]) for n,row in sorted(rows['support'].items())],
        is_accepted_artifact=False,learner_has_private_physics=False,learner_has_future_cases=False,scientific_sources_modified=False)
    result=dict(schema='harbor-d54-support-local-case-projection-v1',projection=identity,projection_sha256=digest(identity),
        inputs_sha256=digest(value),facade_claim_sha256=digest(session.mailbox.claim),
        worker_process=session.mailbox.claim['worker_process'],request_sha256=digest(asdict(request)),
        measured_support_before_bytes=used,projected_role_bytes=projected,peak_support_required_bytes=required,
        input_capacity_bytes=input_capacity_bytes,support_capacity_bytes=support_capacity_bytes,
        original_run_history_retained=True,activity_started=False)
    session._case_projection=canonical_bytes(result)
    return result


def relocate_current_case(session,value,record,*,learner_target=Path('/stage/inputs/case'),support_target=Path('/workspace/case')):
    verify_static(session,value)
    if (type(record) is not dict or record.get('schema')!='harbor-d54-support-local-case-projection-v1'
            or record.get('inputs_sha256')!=digest(value) or record.get('facade_claim_sha256')!=digest(session.mailbox.claim)
            or record.get('worker_process')!=session.mailbox.claim['worker_process'] or session.pending is None
            or record.get('request_sha256')!=digest(asdict(session.pending))
            or record.get('projection_sha256')!=digest(record.get('projection'))
            or canonical_bytes(record)!=session._case_projection):
        raise ContractError('D54 support relocation differs from current original suspended call')
    # Explicit alternate targets are only for harmless local filesystem tests;
    # the production caller supplies the two fixed default role-volume paths.
    result=relocation.install_projection(session.root/'session/work/d54-case-stage',record['projection'],record['projection_sha256'],
        seconds=session.deadline.remaining(now=session.clock()),input_bytes=record['input_capacity_bytes'],
        support_bytes=record['support_capacity_bytes'],learner_target=learner_target,support_target=support_target)
    session.facade._snapshot.verify(session.pending);session.verify()
    session._case_projection='relocated'
    return dict(result,facade_claim_sha256=record['facade_claim_sha256'],request_sha256=record['request_sha256'],
        original_run_history_retained=True,controller_candidate_copy_created=False)
