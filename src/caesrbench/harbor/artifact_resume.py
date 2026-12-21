"""Finite D4 diagnostic continuation from a completed, released execution.

This is not general checkpoint/retry support. Only an independently cleaned
single-case D4.1/D4.2 execution may be copied byte-for-byte into a new run, where
only its original independent judge remains eligible for allocation.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import stat

from .artifact_admission import ArtifactAdmission
from .pipeline import StageHandoff
from .schema import ContractError, FileIdentity, canonical_bytes, digest, relative_path

PREFIX = 'trials/artifact/verifier/artifact'
SCHEMA = 'harbor-completed-execution-resume-v1'


def _path(value):
    path=Path(value).absolute()
    if '..' in path.parts or any(p.is_symlink() for p in (path,*path.parents)):
        raise ContractError('Resume evidence requires unlinked trusted paths')
    return path


def _read(path):
    path=_path(path)
    if not path.is_file() or path.stat().st_size>4*1024**2:
        raise ContractError('Small regular resume evidence file required')
    def pairs(rows):
        result={}
        for key,value in rows:
            if key in result:raise ContractError('Duplicate resume evidence JSON key')
            result[key]=value
        return result
    raw=path.read_bytes()
    if len(raw)>4*1024**2:raise ContractError('Resume evidence grew beyond limit')
    value=json.loads(raw,object_pairs_hook=pairs);canonical_bytes(value)
    if not isinstance(value,dict):raise ContractError('Resume evidence must be a JSON object')
    return value


def _sha(path):
    path=_path(path)
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024**2),b''):h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class CompletedExecutionResume:
    _json: str

    @property
    def data(self):return json.loads(self._json)
    @property
    def sha256(self):return digest(self.data)
    @property
    def identity(self):
        d=self.data
        return dict(schema=SCHEMA,provenance_sha256=self.sha256,source_run=d['source_run'],
                    case_id=d['case_id'],execution_receipt_sha256=d['execution_receipt_sha256'])

    @classmethod
    def from_dict(cls,value):
        if (not isinstance(value,dict) or set(value)!={'schema','source_run','case_id','execution_receipt_sha256','files'}
                or value['schema']!=SCHEMA or not isinstance(value['files'],dict)):
            raise ContractError('Exact completed execution provenance required')
        relative_path(value['case_id'])
        if '/' in value['case_id']:raise ContractError('Single safe resume case required')
        _path(value['source_run'])
        FileIdentity('receipt.json',value['execution_receipt_sha256'])
        if set(value['files'])!={'supervisor','launch','config','approval','controller','plan','admission',
                                'ownership','pod_snapshot','requested','native_cleanup','independent_cleanup','external_checks'}:
            raise ContractError('Complete source launch and cleanup evidence required')
        for file in value['files'].values():
            if set(file)!={'path','sha256'}:raise ContractError('Pinned resume evidence path/hash required')
            _path(file['path']);FileIdentity('evidence',file['sha256'])
        return cls(canonical_bytes(value).decode())

    @classmethod
    def create(cls,source_run,*,external_checks,independent_cleanup=None,**context):
        root=_path(source_run);spec=_read(root/'harbor_supervisor.json')
        selected=spec['identity']['job']['selected_case_ids']
        if len(selected)!=1:raise ContractError('Resume only supports a single previously admitted case')
        case=selected[0];base=root/PREFIX;backend=base/case/'execution_backend/backend'
        if independent_cleanup is None:
            files=sorted(root.glob('harbor_recovery_*.json'))
            if not files:raise ContractError('Independent source resource cleanup evidence missing')
            independent_cleanup=files[-1]
        paths=dict(supervisor=root/'harbor_supervisor.json',launch=root/'launch.json',
            config=_path(spec['launch']['config']),approval=_path(spec['approval_path']),
            controller=root/'controller_receipt.json',plan=base/'invocations.json',admission=base/'admission.json',
            ownership=backend/'ownership.json',pod_snapshot=backend/'harbor-owned-pod.json',
            requested=backend/'requested.json',native_cleanup=backend/'cleanup.json',
            independent_cleanup=_path(independent_cleanup),external_checks=_path(external_checks))
        value=dict(schema=SCHEMA,source_run=str(root),case_id=case,
            execution_receipt_sha256=_sha(base/case/'execution/receipt.json'),
            files={name:dict(path=str(path),sha256=_sha(path)) for name,path in paths.items()})
        result=cls.from_dict(value);result.verify(**context);return result

    def verify(self,*,binding,profile,accepted,development,controls,plan,runtime,admission=None):
        d=self.data;root=_path(d['source_run']);case=d['case_id']
        if binding.task_id not in ('D4.1','D4.2') or case not in binding.case_ids:
            raise ContractError('Resume is restricted to original D4.1/D4.2 official cases')
        binding.validate_identity(profile);accepted.verify();development.verify(binding,accepted)
        evidence={}
        for name,file in d['files'].items():
            if _sha(file['path'])!=file['sha256']:raise ContractError('Pinned source resume evidence changed: '+name)
            evidence[name]=_read(file['path'])
        spec,launch,config=evidence['supervisor'],evidence['launch'],evidence['config']
        old_plan=evidence['plan'];old_admission=ArtifactAdmission(canonical_bytes(evidence['admission']).decode())
        old_admission.validate(binding,profile,controls,case)
        if old_admission.data['scope']!='cluster_diagnostic' or old_admission.selected_case_ids!=(case,):
            raise ContractError('Source must be a finite single-case cluster diagnostic')
        scientific=dict(binding_sha256=binding.sha256,profile_sha256=profile.sha256,
                        accepted_receipt_sha256=accepted.receipt_sha256)
        if (old_plan.get('schema')!='harbor-artifact-invocations-v1'
                or any(old_plan.get(k)!=v or plan.get(k)!=v for k,v in scientific.items())
                or old_plan.get('rows')!=plan.get('rows') or 'resume' in old_plan
                or digest(old_plan)!=old_admission.data['invocation_sha256']
                or old_plan.get('backend_id')!=old_admission.data['backend_id']):
            raise ContractError('Source/current scientific invocation plans differ')
        if (config.get('binding')!=binding.to_dict() or config.get('profile')!=profile.data
                or config.get('accepted')!=dict(directory=str(accepted.directory),receipt_sha256=accepted.receipt_sha256)
                or config.get('development')!=asdict(development) or config.get('controls')!=controls.to_dict()
                or config.get('admission')!=old_admission.data or 'resume' in config):
            raise ContractError('Source configuration differs from complete resumed inputs')
        if config.get('runtime')!=runtime:
            raise ContractError('Scientific runtime descriptor differs from the original execution')
        FileIdentity(**runtime['manifest']).verify(_path(runtime['root']))
        job=dict(**scientific,development_sha256=digest(development.cleanup),
            admission_sha256=old_admission.sha256,invocation_sha256=digest(old_plan),
            selected_case_ids=[case],scope='cluster_diagnostic',backend_id=old_admission.data['backend_id'],case_chain_slots=1)
        if (launch.get('job')!=job or spec.get('identity')!=launch
                or spec.get('root')!=str(root) or spec['launch']['config']!=d['files']['config']['path']
                or spec['launch']['config_sha256']!=d['files']['config']['sha256']
                or launch.get('config_sha256')!=d['files']['config']['sha256']
                or launch.get('provider')!=spec['launch']['provider']
                or spec['launch']['allow_provider'].get(launch['provider'])!=launch['provider_sha256']):
            raise ContractError('Source launch/config/admission identity chain differs')
        approval=evidence['approval']
        if (approval.get('launch_sha256')!=digest(launch) or approval.get('allow_models') is not False
                or approval.get('scope')!='cluster_diagnostic' or approval.get('purpose')!='bounded-existing-artifact-verification'
                or spec.get('approval_sha256')!=digest(approval)
                or spec.get('claim',{}).get('approval_sha256')!=digest(approval)):
            raise ContractError('Source launch approval/claim identity differs')
        start,end=approval.get('not_before'),approval.get('expires_at')
        if (any(type(v) not in (int,float) or not math.isfinite(v) for v in (start,end))
                or not 0<end-start<=86400):raise ContractError('Source allocation window was not finite')
        controller=evidence['controller']
        if (controller.get('workdir')!=str(root) or controller.get('monitor_verified_worker') is not True
                or controller.get('local_cleanup_confirmed') is not True or controller.get('remote_cleanup_confirmed') is not True
                or controller.get('remote_cleanup',{}).get('cleanup_confirmed') is not True
                or controller.get('limits')!=spec.get('limits')
                or controller.get('remote_cleanup',{}).get('recovery_ledger')!=str(root/'owned_pods.json')
                or controller.get('status') not in ('worker_failed','completed')
                or type(controller.get('exit_code')) is not int):
            raise ContractError('Source independent controller/process/resource cleanup is unconfirmed')
        independent_path=_path(d['files']['independent_cleanup']['path'])
        if independent_path.parent!=root or not independent_path.name.startswith('harbor_recovery_'):
            raise ContractError('Independent cleanup must belong to the exact source run')
        base=root/PREFIX;stage=base/case/'execution';audit=base/case/'execution_backend/backend'
        expected_paths=dict(supervisor=root/'harbor_supervisor.json',launch=root/'launch.json',
            controller=root/'controller_receipt.json',plan=base/'invocations.json',admission=base/'admission.json',
            ownership=audit/'ownership.json',pod_snapshot=audit/'harbor-owned-pod.json',
            requested=audit/'requested.json',native_cleanup=audit/'cleanup.json')
        if any(_path(d['files'][key]['path'])!=path for key,path in expected_paths.items()):
            raise ContractError('Source evidence escaped the exact controller audit layout')
        # This bounded continuation is not a replay of an already attempted judge.
        if (base/case/'judge').exists() or (base/case/'judge_backend/backend/requested.json').exists():
            raise ContractError('Source has already attempted the independent judge')
        handoff=StageHandoff(stage,d['execution_receipt_sha256']);receipt=handoff.verify()
        execution=next(s for s in profile.stages if s.stage_id=='execution')
        judge=next(s for s in profile.stages if s.stage_id=='judge')
        expected=dict(task_id=binding.task_id,case_id=case,stage_id='execution',status='completed',
            **scientific,development_cleanup=development.cleanup,upstream_receipt_sha256=None,
            diagnostic_plan_sha256=old_admission.sha256,active_seconds=execution.data['active_seconds'],
            budget_scope=execution.data['budget_scope'],resource_request=execution.resource_request(),
            transfer_protection=controls.transfer.to_dict())
        if any(receipt.get(k)!=v for k,v in expected.items()):
            raise ContractError('Source execution is not the exact completed admitted stage')
        if (receipt.get('execution_evidence',{}).get('runtime_manifest_sha256')!=runtime['manifest']['sha256']
                or receipt.get('allocation',{}).get('readiness',{}).get('source_runtime_manifest_sha256')!=runtime['manifest']['sha256']):
            raise ContractError('Execution/scientific runtime manifest identity differs')
        static={f.path:f.sha256 for role in binding.stage_files('execution').values() for f in role}
        if (receipt.get('static_inputs')!=static or receipt.get('cleanup',{}).get('cleanup_confirmed') is not True
                or judge.data['active_seconds']!=600):
            raise ContractError('Original static inputs, cleanup or judge budget differs')
        started,finished,deadline,effective=(receipt.get(k) for k in
            ('started_monotonic','finished_monotonic','deadline_monotonic','effective_deadline_monotonic'))
        if (any(type(v) not in (int,float) or not math.isfinite(v) for v in (started,finished,deadline,effective))
                or not started<=finished<effective<=deadline
                or deadline!=started+execution.data['active_seconds']):
            raise ContractError('Source execution did not complete within its original deadline')
        owned=evidence['ownership'];requested=evidence['requested']['metadata'];pod=evidence['pod_snapshot']['metadata']
        uid=owned.get('uid');name=owned.get('name');namespace=owned.get('namespace')
        if (not uid or (requested.get('name'),requested.get('namespace'))!=(name,namespace)
                or (pod.get('uid'),pod.get('name'),pod.get('namespace'))!=(uid,name,namespace)
                or pod.get('labels',{}).get('caesrbench-owner')!=requested.get('labels',{}).get('caesrbench-owner')
                or evidence['native_cleanup'].get('uid')!=uid or evidence['native_cleanup'].get('deleted') is not True):
            raise ContractError('Source native resource ownership or deletion differs')
        workload=pod.get('annotations',{}).get('kueue.x-k8s.io/workload') or pod.get('labels',{}).get('kueue.x-k8s.io/workload')
        independent=evidence['independent_cleanup']
        pods=[r for r in independent.get('pods',[]) if r.get('receipt')==str(audit/'requested.json')]
        workloads=[r for r in independent.get('workloads',[]) if r.get('audit_directory')==str(audit)]
        if (independent.get('cleanup_confirmed') is not True or len(pods)!=1 or len(workloads)!=1
                or pods[0].get('cleanup_confirmed') is not True or workloads[0].get('cleanup_confirmed') is not True
                or workloads[0].get('pod_uid')!=uid or workloads[0].get('name')!=workload):
            raise ContractError('Independent Pod/Workload cleanup lacks exact ownership evidence')
        allocation=receipt.get('allocation',{}).get('allocation',{})
        if allocation.get('pod_uid')!=uid or allocation.get('pod_name')!=name:
            raise ContractError('Execution receipt allocation differs from released Pod UID')
        self._verify_external(evidence['external_checks'],task=binding.task_id,case=case,pod=name,uid=uid,namespace=namespace,workload=workload)
        if admission is not None:
            admission.validate(binding,profile,controls,case)
            if (admission.selected_case_ids!=(case,) or admission.data['scope']!='cluster_diagnostic'
                    or digest(plan)!=admission.data['invocation_sha256'] or plan.get('resume')!=self.identity):
                raise ContractError('New finite judge admission does not bind resume provenance')
        return handoff

    @staticmethod
    def _verify_external(value,*,task,case,pod,uid,namespace,workload):
        live_path=value.get('live_observations_path')
        if not live_path or _sha(live_path)!=value.get('live_observations_sha256'):
            raise ContractError('Pinned live resource identity observation missing or changed')
        live=_read(live_path)
        matched=[r for r in live.get('rows',[]) if (r.get('task_id'),r.get('case_id'),r.get('stage_id'))==(task,case,'execution')]
        if len(matched)!=1 or live.get('errors'):
            raise ContractError('Unique verified live resource identity required')
        observed=matched[0]
        if (observed.get('namespace')!=namespace or observed.get('pod_name')!=pod
                or observed.get('pod_uid')!=uid or observed.get('workload_name')!=workload
                or not observed.get('workload_uid')):
            raise ContractError('Live Workload/Pod UID identity differs')
        FileIdentity('workload',observed.get('workload_sha256'))
        rows=value.get('checks',[])
        for kind,name,resource_uid in (('Pod',pod,uid),('Workload',workload,observed['workload_uid'])):
            selected=[r for r in rows if r.get('kind')==kind and r.get('name')==name
                      and r.get('namespace')==namespace and r.get('case')==case
                      and r.get('stage')=='execution' and r.get('task_id')==task]
            if not selected:raise ContractError('Independent exact resource observation missing')
            if any(type(r.get('observed_epoch')) not in (int,float) or not math.isfinite(r['observed_epoch']) for r in selected):
                raise ContractError('Resource observation timestamp missing')
            last_epoch=max(r['observed_epoch'] for r in selected)
            latest=[r for r in selected if r['observed_epoch']==last_epoch]
            if any(r.get('api_error')!=404 or r.get('absent') is not True
                    or r.get('expected_pod_uid')!=uid or r.get('expected_uid')!=resource_uid
                    or r['observed_epoch']<observed.get('observed_at',float('inf')) for r in latest):
                raise ContractError('Latest independent resource observation is not exact owned absence')

    def materialize(self,destination,**context):
        source=self.verify(**context);destination=_path(destination)
        root=_path(self.data['source_run'])
        if destination.exists() or destination.is_relative_to(root) or root.is_relative_to(destination):
            raise ContractError('Resume copy must be new and independent of the old run')
        row=source.verify();destination.mkdir(parents=True);(destination/'outputs').mkdir()
        for path,meta in row['outputs_metadata'].items():
            if meta['kind']=='directory':(destination/'outputs'/path).mkdir(parents=True,exist_ok=True)
        for name,sha in row['outputs'].items():
            target=destination/'outputs'/name;target.parent.mkdir(parents=True,exist_ok=True)
            self._copy(source.directory/'outputs'/name,target,sha)
            target.chmod(0o444 | row['outputs_metadata'][name]['executable_bits'])
        self._copy(source.directory/'receipt.json',destination/'receipt.json',source.receipt_sha256)
        (destination/'receipt.json').chmod(0o444)
        copied=StageHandoff(destination,source.receipt_sha256);copied.verify();self.verify(**context)
        return copied

    @staticmethod
    def _copy(source,target,expected):
        fd=os.open(_path(source),os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd,'rb') as src:
            if not stat.S_ISREG(os.fstat(src.fileno()).st_mode):raise ContractError('Only regular resume files may be copied')
            h=hashlib.sha256()
            with target.open('xb') as dst:
                for chunk in iter(lambda:src.read(1024**2),b''):
                    h.update(chunk);dst.write(chunk)
            if h.hexdigest()!=expected:raise ContractError('Resume source changed while copying')
