"""Scoped actual native transport for exact D6.2/D6.5 runtime descriptors."""
from caesrbench.runtime.allocation_timing import allocation_timing_kwargs
import asyncio
import base64
import json
from pathlib import Path
import shutil
import sys
import time
import zlib

from .artifact_backend import NativeTransport, _guarded_sandbox, controller_code_identity
from .c2_ordinary_resources import resource_revision
from .schema import ContractError, FileIdentity, canonical_bytes, digest
from .c2_cpu_install import inventory


INSTALL_CONTROLLER = r'''import json,sys
sys.path.insert(0,'/workspace/session/src')
from caesrbench.harbor.c2_cpu_install import move_verified
limit=int(sys.argv[1])
if limit<=0:raise ValueError('Finite controller inventory metadata bound required')
raw=sys.stdin.buffer.read(limit+1)
if len(raw)>limit:raise ValueError('Controller inventory metadata exceeds original transfer bound')
expected=json.loads(raw)
if type(expected) is not dict or json.dumps(expected,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()!=raw:
 raise ValueError('Exact canonical controller inventory required')
print(json.dumps(move_verified('/workspace/session/work/controller-staging','/runtime/controller',expected)))
'''


async def install_controller(sandbox, files, *, metadata_bytes, seconds):
    """Same original copy/hash publication, with bounded metadata on stdin."""
    if type(metadata_bytes) is not int or metadata_bytes<=0:
        raise ContractError('Exact original transfer metadata protection required')
    data=canonical_bytes(files)
    if len(data)>metadata_bytes:
        raise ContractError('Controller inventory exceeds original transfer metadata bound')
    return json.loads(await sandbox._exec(['/usr/bin/python3','-c',INSTALL_CONTROLLER,str(metadata_bytes)],
        data=data,timeout=seconds))


def registered_runtime(runtime, task, profile_sha):
    if task == 'D6.2':
        from .d62_artifact_runtime import D62ArtifactRuntime
        expected = D62ArtifactRuntime
    elif task == 'D6.5':
        from .d65_native_runtime import D65ArtifactRuntime
        expected = D65ArtifactRuntime
    else:
        raise ContractError('CPU runtime task is not registered')
    if type(runtime) is not expected:
        raise ContractError('Exact registered CPU runtime descriptor required')
    value = runtime.verify(full=False)
    if value['task_id'] != task or value['profile_sha256'] != profile_sha:
        raise ContractError('CPU runtime belongs to another task/profile')
    return value


def sealed_path(runtime, value):
    from .artifact_backend import _plain
    root = Path(value['sealed']['root'])
    root = _plain(root if root.is_absolute() else runtime.root/root)
    identity = FileIdentity(**value['sealed']['manifest'])
    if identity.path != 'manifest.json':
        raise ContractError('CPU stream requires exact sealed manifest name')
    identity.verify(root)
    return root, json.loads((root/identity.path).read_bytes())


def projection_capacity(runtime, projection, profile, stage):
    """Actual input preflight; no inferred legal-candidate scientific cap."""
    value=runtime.verify(full=False);root,sealed=sealed_path(runtime,value)
    files=inventory(projection)
    allocated=sum(((Path(projection)/name).stat().st_size+4095)//4096*4096 for name in files)
    allocated += (len(files)+len({str(Path(n).parent) for n in files}))*4096
    root_bytes=sum((row['bytes']+4095)//4096*4096 for row in sealed['files'].values())
    extra=sum(((runtime.root/name).stat().st_size+4095)//4096*4096 for name in value['files'])
    reserve=512*1024**2
    workspace=profile.workspace_mib*1024**2;runtime_bytes=profile.runtime_storage_mib*1024**2
    setup_workspace=allocated+extra+reserve
    from .tasks.d6_resources import REVISION
    revised=getattr(runtime,'kind','').endswith(':'+REVISION)
    workspace_inputs=stage=='judge' or revised
    active_workspace=(allocated if workspace_inputs else 0)+(8*1024**3 if stage=='execution' and not revised else 0)+reserve
    active_runtime=root_bytes+extra+(0 if workspace_inputs else allocated)+reserve
    # Publication rehashes an independent copy before removing staging.
    if revised:setup_workspace=max(setup_workspace,2*allocated+reserve)
    if max(setup_workspace,active_workspace)>workspace or active_runtime>runtime_bytes:
        raise ContractError('Actual CPU immutable inputs/setup/scratch exceed selected engineering capacity')
    return dict(input_files=len(files),input_allocation_upper_bytes=allocated,
        sealed_rootfs_allocation_upper_bytes=root_bytes,supplement_allocation_upper_bytes=extra,
        setup_workspace_upper_bytes=setup_workspace,active_workspace_upper_bytes=active_workspace,
        active_runtime_upper_bytes=active_runtime,workspace_bytes=workspace,runtime_bytes=runtime_bytes,
        operational_reserve_bytes=reserve,maximum_legal_candidate_capacity_proven=False,
        hard_disk_quota=False,original_execution_runtime_mib=None if stage=='execution' else 24576,
        selected_engineering_runtime_mib=24576)


BOOTSTRAP = r'''
import base64,json,pathlib,sys,zlib
v=json.load(sys.stdin);b=pathlib.Path('/workspace/session');b.mkdir(exist_ok=False)
for name,source in json.loads(zlib.decompress(base64.b64decode(v['sources']))).items():
 p=b/name
 if name.startswith('/') or '..' in pathlib.PurePosixPath(name).parts:raise ValueError('Bootstrap path')
 p.parent.mkdir(parents=True,exist_ok=True);p.write_text(source)
sys.path.insert(0,str(b/'src'))
from caesrbench.runtime.probes import session_worker
(b/'profile.json').write_text(json.dumps(v['profile']))
for name in ('work','logs'):(b/name).mkdir()
session_worker.install_runtime()
pathlib.Path('/workspace/worker.py').write_text("import sys;sys.path.insert(0,'/workspace/session/src');from caesrbench.harbor.c2_cpu_worker import main;main()\n")
print(json.dumps(dict(host_os_fallback=False)))
'''


def bootstrap_sources(encoded,task):
    """Close the exact outer-worker imports without relying on generic prepare()."""
    if task not in ('D6.2','D6.5'):
        raise ContractError('Exact CPU bootstrap task required')
    from . import c2_cpu_worker,c2_cpu_install,d62_native_worker
    from caesrbench.runtime.probes import session_worker
    sources=json.loads(zlib.decompress(base64.b64decode(encoded)))
    modules=[c2_cpu_worker,c2_cpu_install,d62_native_worker]
    if task=='D6.5':
        from . import d65_cpu_inner,d65_material_protocol,d65_material_guest,d65_timeout_worker
        modules.extend((d65_cpu_inner,d65_material_protocol,d65_material_guest,d65_timeout_worker))
    for module in modules:
        sources['src/caesrbench/harbor/'+Path(module.__file__).name]=Path(module.__file__).read_text()
    sources['src/caesrbench/harbor/__init__.py']=''
    sources['src/caesrbench/runtime/probes/session_worker.py']=Path(session_worker.__file__).read_text()
    return sources


class CPUTransport(NativeTransport):
    def __init__(self, request, runtime, profile, *, scheduling, creation_budget):
        from .c2_cpu_worker import validate_config, SCHEMA, RESOURCE_SCHEMA
        self.manifest=registered_runtime(runtime,request.binding.task_id,request.profile.sha256)
        if request.invocation.stage_id not in ('development','execution','judge'):
            raise ContractError('Exact registered CPU stage required')
        stage=request.invocation.stage_id
        validate_config(dict(schema=RESOURCE_SCHEMA if resource_revision(request.profile) else SCHEMA,task_id=request.binding.task_id,stage_id=stage,
            profile=profile.to_dict(),guest=self.manifest['guest'],guest_gpu_count=1 if stage=='development' else 0,
            mounts={'/public':'/runtime/inputs/public'},argv=[] if stage=='development' else list(request.invocation.argv),
            probe_argv=[self.manifest['guest']['python'],'/probe/check.py'],
            comparison_argv=['bound-in-setup'] if request.binding.task_id=='D6.2' and stage=='judge' else [],
            task_extension=self.manifest['task_extension']),profile)
        super().__init__(request,runtime,profile)
        self.scheduling,self.creation_budget=scheduling,creation_budget
        self.prepared_inputs=None

    def prepare_inputs(self, projection, mounts):
        """Fix and measure actual inputs before the first resource POST."""
        from .artifact_backend import _plain
        if self.prepared_inputs is not None or self.sandbox is not None:
            raise ContractError('CPU immutable input preflight is single-use before allocation')
        projection=_plain(projection)
        if type(mounts) is not dict or not mounts or any(type(k) is not str or type(v) is not str for k,v in mounts.items()):
            raise ContractError('Exact guest-to-projection mount mapping required')
        if not set(mounts)<={'/public','/package','/stage','/upstream','/work/submission'} or mounts.get('/public')!='public':
            raise ContractError('CPU public/data namespace differs before allocation')
        for name in mounts.values():
            if not name or Path(name).is_absolute() or '..' in Path(name).parts or str(Path(name))!=name:
                raise ContractError('CPU immutable mount escapes its projection')
        if self.request.invocation.stage_id=='development' and mounts!={'/public':'public'}:
            raise ContractError('CPU development preflight must be public-only')
        self.prepared_inputs=dict(root=projection,mounts=dict(mounts),files=inventory(projection),
            capacity=projection_capacity(self.runtime,projection,self.profile,self.request.invocation.stage_id))
        return self.prepared_inputs['capacity']

    async def allocate(self):
        if self.sandbox is not None or self._allocation_check is None or self.prepared_inputs is None:
            raise ContractError('One CPU allocation requires its independent launch guard')
        if inventory(self.prepared_inputs['root'])!=self.prepared_inputs['files']:
            raise ContractError('CPU immutable inputs changed after preflight')
        await asyncio.to_thread(self.runtime.verify)
        await self._allocation_check()
        from caesrbench.runtime.kubernetes_backend import KubernetesSandbox
        class Sandbox(_guarded_sandbox(KubernetesSandbox,self._allocation_check,
                scheduling=self.scheduling,creation_budget=self.creation_budget)):
            def _transfer_command(self, argv, seconds):
                return ['kubectl','--kubeconfig',str(self.directory/'kubeconfig.json'),
                    '--cache-dir',str(self.directory/'discovery'),'--request-timeout='+str(int(seconds)+10)+'s',
                    'exec','-i',self.name,'--',*argv]
        self.sandbox=Sandbox(self.request.directory/'backend',phase_seconds=self.profile.command_wall_seconds,
            wheel=b'',profile=self.profile,queue_seconds=self.request.controls.queue_seconds)
        return await self.sandbox.prepare_allocation(setup_seconds=self.request.controls.setup_seconds,
            cleanup_seconds=self.request.controls.cleanup_seconds,transfer_seconds=self.request.controls.transfer_seconds,
            training_pool=True, **allocation_timing_kwargs(self.request.controls))

    async def setup(self, projection, mounts=None, files=None):
        from . import c2_cpu_worker,c2_cpu_install,d62_native_worker,d62_native_stream
        from .artifact_stream import _pipe,transfer_tree
        from caesrbench.runtime.kubernetes_backend import verify_spec
        r,s=self.request,self.sandbox;stage=r.invocation.stage_id
        if self.prepared_inputs is None or Path(projection)!=self.prepared_inputs['root']:
            raise ContractError('CPU setup requires its measured preallocation projection')
        files=inventory(projection) if files is None else files
        if files!=inventory(projection):raise ContractError('CPU projection inventory changed')
        if mounts is None:
            if stage!='development':raise ContractError('Explicit post-stage CPU mounts required')
            mounts={'/public':'public'}
        if mounts!=self.prepared_inputs['mounts'] or files!=self.prepared_inputs['files']:
            raise ContractError('CPU projection changed after allocation preflight')
        capacity=projection_capacity(self.runtime,projection,self.profile,stage)
        async def prepare():
            def remaining():
                left=s.setup_deadline-time.monotonic()
                if left<=0:raise TimeoutError('Original CPU setup deadline exhausted')
                return left
            while True:
                pod=await s._api(s.api.pods+'/'+s.name);verify_spec(pod,s._allocation_spec);s._capture_ownership(pod)
                if pod.get('status',{}).get('phase') in ('Failed','Succeeded'):raise ContractError('CPU Pod ended during setup')
                statuses=pod.get('status',{}).get('containerStatuses',[])
                if statuses and statuses[0].get('ready'):
                    s._record('running.json',pod);break
                remaining();await asyncio.sleep(.5)
            sources=bootstrap_sources(s._allocation_sources,r.binding.task_id)
            report={'bootstrap':json.loads(await s._exec(['/usr/bin/python3','-c',BOOTSTRAP],canonical_bytes(dict(
                sources=base64.b64encode(zlib.compress(json.dumps(sources).encode())).decode(),profile=self.profile.to_dict())),
                timeout=min(180,remaining())))}
            root,sealed=sealed_path(self.runtime,self.manifest)
            metadata={k:sealed[k] for k in ('files','symlinks','oci','payload_bytes')}
            transfer_end=time.monotonic()+r.controls.transfer_seconds
            def transfer_remaining():
                left=min(remaining(),transfer_end-time.monotonic())
                if left<=0:raise TimeoutError('Original aggregate CPU setup transfer deadline exhausted')
                return left
            seconds=transfer_remaining()
            report['rootfs']=await _pipe([sys.executable,'-B',d62_native_stream.__file__,'send',str(root),str(seconds)],
                s._transfer_command(['/usr/bin/python3','-c',Path(d62_native_stream.__file__).read_text(),
                    'receive','/runtime/rootfs',str(seconds),digest(metadata)],seconds),seconds)
            supplement=r.directory/'cpu-supplement';supplement.mkdir()
            for name,expected in self.manifest['files'].items():
                FileIdentity(name,expected).verify(self.runtime.root)
                out=supplement/name;out.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(self.runtime.root/name,out)
                FileIdentity(name,expected).verify(supplement)
            report['supplement_transfer']=await transfer_tree(s,supplement,'/workspace/session/work/supplement-staging',
                upload=True,max_bytes=r.controls.transfer.max_bytes,protection=r.controls.transfer,
                seconds=transfer_remaining())
            script="import json,sys;sys.path.insert(0,'/workspace/session/src');from caesrbench.harbor.c2_cpu_install import supplement;print(json.dumps(supplement('/workspace/session/work/supplement-staging',json.loads(sys.argv[1]),json.loads(sys.argv[2]))))"
            report['supplement']=json.loads(await s._exec(['/usr/bin/python3','-c',script,
                json.dumps(self.manifest['files']),json.dumps(self.manifest['probe'])],timeout=remaining()))
            report['inputs']=await transfer_tree(s,projection,'/workspace/session/work/input-staging',upload=True,
                max_bytes=r.controls.transfer.max_bytes,protection=r.controls.transfer,
                seconds=transfer_remaining())
            storage='/workspace/session/inputs' if stage=='judge' or resource_revision(r.profile) else '/runtime/inputs'
            resolved={target:storage+'/'+name for target,name in mounts.items()}
            guest=dict(self.manifest['guest']);guest['environment']=dict(guest['environment'])
            comparison=[]
            if stage=='judge':
                code=controller_code_identity();payload=r.directory/'cpu-judge-code';(payload/'caesrbench').mkdir(parents=True)
                for name,expected in code['files'].items():
                    out=payload/'caesrbench'/name;out.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(Path(code['root'])/name,out)
                    FileIdentity('caesrbench/'+name,expected).verify(payload)
                code_files={'caesrbench/'+name:expected for name,expected in code['files'].items()}
                report['controller_transfer']=await transfer_tree(s,payload,'/workspace/session/work/controller-staging',
                    upload=True,max_bytes=256*1024**2,protection=r.controls.transfer,seconds=transfer_remaining())
                report['controller']=await install_controller(s,code_files,
                    metadata_bytes=r.controls.transfer.max_metadata_bytes,seconds=remaining())
                resolved['/opt/vendor']='/runtime/controller'
                guest['environment']['PYTHONPATH']='/opt/vendor:'+guest['environment'].get('PYTHONPATH','/public')
                if r.binding.task_id=='D6.2':
                    comparison=[guest['python'],'/opt/vendor/caesrbench/harbor/d62_native_compare.py',
                        '--release-root','/package/releases/c2-release-20261105-r2','--upstream','/upstream',
                        '--native','/work/output/native.json','--context','/stage/d6-judge.json','--public','/public']
            if r.binding.task_id=='D6.5' and stage=='execution':resolved['/opt/d65']='/runtime/d65-helper'
            config=dict(schema=c2_cpu_worker.RESOURCE_SCHEMA if resource_revision(r.profile) else c2_cpu_worker.SCHEMA,task_id=r.binding.task_id,stage_id=stage,
                profile=self.profile.to_dict(),guest=guest,guest_gpu_count=1 if stage=='development' else 0,
                mounts=resolved,argv=[] if stage=='development' else list(r.invocation.argv),
                probe_argv=[guest['python'],'/probe/check.py'],comparison_argv=comparison,
                task_extension=self.manifest['task_extension'])
            c2_cpu_worker.validate_config(config,self.profile)
            script="import json,sys;sys.path.insert(0,'/workspace/session/src');from caesrbench.harbor.c2_cpu_install import publish;print(json.dumps(publish(json.loads(sys.argv[1]),json.loads(sys.argv[2]))))"
            report['resources']=json.loads(await s._exec(['/usr/bin/python3','-c',script,json.dumps(config),json.dumps(files)],timeout=remaining()))
            s._record('cpu-resource-audit.json',report['resources'])
            if report['resources'].get('resource_limits_verified') is not True:
                raise ContractError(report['resources'].get('error','CPU cgroup audit failed'))
            if self.profile.gpu_count:
                raw=await s._exec(['nvidia-smi','--query-gpu=name,uuid','--format=csv,noheader'],timeout=min(15,remaining()))
                gpu=raw.decode() if isinstance(raw,bytes) else raw
                if len(gpu.strip().splitlines())!=1 or 'H100' not in gpu:raise ContractError('Original target requires one assigned H100')
                report['assigned_gpu']=gpu.strip()
            if stage=='development':
                script="import sys,json;sys.path.insert(0,'/workspace/session/src');from caesrbench.harbor.c2_cpu_worker import prepare_development_gpu;print(json.dumps(prepare_development_gpu()))"
                report['gpu_readiness']=json.loads(await s._exec(['/usr/bin/python3','-c',script],timeout=remaining()))
            script="import sys,json;sys.path.insert(0,'/workspace/session/src');from caesrbench.harbor.c2_cpu_worker import probe;print(json.dumps(probe()))"
            report['probe']=json.loads(await s._exec(['/usr/bin/python3','-c',script],timeout=min(70,remaining())))
            s._record('cpu-runtime-probe.json',report['probe'])
            if report['probe'].get('exit_code')!=0 or report['probe'].get('cleanup_confirmed') is not True or report['probe'].get('error'):
                raise ContractError('Original CPU runtime boundary probe failed')
            report.update(capacity_preflight=capacity,qualification_passed=False)
            s._public_provisioned=True;s._record('cpu-readiness.json',report)
            return report
        return await s.supervise_setup(prepare)

    async def validate_capture(self, names, max_bytes, seconds):
        from .artifact_stream import program
        if not self.sandbox.clean or self.sandbox._lock.locked():raise ContractError('CPU capture requires stopped writers')
        self.capture_root='/workspace/session/work/capture'
        ceiling=max_bytes if max_bytes is not None else 2**63-1
        return json.loads(await self.sandbox._exec(['/usr/bin/python3','-c',program(),'capture',
            '/workspace/session/work/output',self.capture_root,json.dumps(list(names)),str(ceiling)],timeout=min(30,seconds)))

    async def collect(self,destination,output_root,max_bytes):
        from .artifact_stream import transfer_tree
        if output_root!='/work/output' or not self.sandbox.clean or self.sandbox._lock.locked():
            raise ContractError('Exact CPU stopped output collection required')
        return await transfer_tree(self.sandbox,self.capture_root or '/workspace/session/work/output',destination,
            upload=False,max_bytes=max_bytes,protection=self.request.controls.transfer,
            seconds=self.request.controls.transfer_seconds)
