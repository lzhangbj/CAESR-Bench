"""One original development case, immutable local snapshot and private scorer.

This has its own schema and is deliberately not accepted by the post-only
driver/installer. The exact development lifecycle must own its role transport.
"""
from dataclasses import dataclass
from pathlib import Path
from .artifact_backend import _plain
from .d52_native_projection import copy_file
from .d54_development_context import D54DevelopmentContext,PUBLIC,MODEL,METRIC,TAIL_METRIC
from .d54_development_facade import D54DevelopmentSnapshot,FacadeRequest
from .d54_native_policy import SOURCE_ROOT,SOURCE_PINS
from .d54_native_projection import D54Projection
from .schema import ContractError,FileIdentity,digest


@dataclass(frozen=True)
class D54DevelopmentProjection:
    directory: Path
    binding_sha256: str
    snapshot_sha256: str
    context_sha256: str
    request_nonce: str
    facade_request_sha256: str
    case_id: str
    learner_files: tuple[FileIdentity,...]
    support_files: tuple[FileIdentity,...]

    verify=D54Projection.verify
    capacity=D54Projection.capacity

    @property
    def identity(self):
        return dict(schema='harbor-d54-development-case-projection-v1',binding_sha256=self.binding_sha256,
            snapshot_sha256=self.snapshot_sha256,context_sha256=self.context_sha256,request_nonce=self.request_nonce,
            facade_request_sha256=self.facade_request_sha256,
            case_id=self.case_id,learner_files=[dict(path=f.path,sha256=f.sha256) for f in self.learner_files],
            support_files=[dict(path=f.path,sha256=f.sha256) for f in self.support_files],is_accepted_artifact=False,
            learner_has_private_physics=False,learner_has_future_cases=False,scientific_sources_modified=False)
    @property
    def sha256(self):return digest(self.identity)


def project(context,binding,package_root,snapshot,request,destination):
    if type(context) is not D54DevelopmentContext or type(snapshot) is not D54DevelopmentSnapshot or type(request) is not FacadeRequest:
        raise ContractError('Exact owned D54 development context and original frozen snapshot required')
    root=_plain(package_root);destination=_plain(destination);data=context.verify(binding,root);record=snapshot.verify(request)
    case=request.case_id
    if request.kind!='run_development' or case not in data['public_cases']:
        raise ContractError('D54 development may select only original public cases')
    if destination.exists() or any(destination.is_relative_to(p) or p.is_relative_to(destination) for p in (root,snapshot.directory)):
        raise ContractError('Fresh independent D54 development role projection required')
    destination.mkdir(parents=True)
    for role in ('learner','support'):(destination/role).mkdir()
    maps={'learner':{},'support':{}}
    bound={r['path']:FileIdentity(**r) for r in (*data['public_files'],*data['private_files'])}
    def copy(role,source,name,target):
        if target in maps[role]:raise ContractError('D54 development role path collision')
        file=bound[name];copy_file(source,file,destination/role/target);maps[role][target]=file.sha256
    for name in data['case_learner_paths'][case]:copy('learner',root,name,'public/'+name.removeprefix(PUBLIC))
    for name,sha in record['files'].items():
        target='submission/'+name;copy_file(snapshot.directory,FileIdentity(name,sha),destination/'learner'/target);maps['learner'][target]=sha
    for name,_ in SOURCE_PINS:copy('support',root,SOURCE_ROOT+name,'code/'+(SOURCE_ROOT+name).removeprefix('src/'))
    copy('support',root,METRIC,'code/'+METRIC.removeprefix('src/'))
    copy('support',root,TAIL_METRIC,'code/'+TAIL_METRIC.removeprefix('src/'))
    for name in sorted(bound):
        if name.startswith(MODEL):copy('support',root,name,'private/model/'+name.removeprefix(MODEL))
    for name,target in ((data['atlas'],'private/scoring/atlas.npz'),(data['config'],'private/scoring/config.json'),
                        (data['references'][case]['trajectory'],'private/scoring/reference.npz')):
        copy('support',root,name,target)
    snapshot.verify(request);context.verify(binding,root)
    result=D54DevelopmentProjection(destination,binding.sha256,snapshot.sha256,context.sha256,request.nonce,record['request_sha256'],case,
        *(tuple(FileIdentity(name,sha) for name,sha in sorted(maps[role].items())) for role in ('learner','support')))
    result.verify();return result
