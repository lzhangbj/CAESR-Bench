"""D54 separate original judge allocation, pinned runtime and assigned-device setup."""
from caesrbench.runtime.allocation_timing import allocation_timing_kwargs
import asyncio
import base64
import json
from pathlib import Path
import shutil
import time
import zlib

from .artifact_backend import NativeTransport,_guarded_sandbox,controller_code_identity
from .artifact_stream import transfer_tree,program as stream_program
from .c1_native_runtime import stage_profile
from .c2_cpu_transport import BOOTSTRAP
from .d54_native_runtime import D54RoleRuntime,VALIDATION_SCHEMA
from .schema import ContractError,FileIdentity,canonical_bytes,digest

PROBE=r'''
import json,os,pathlib,sys
import numpy,mujoco
assert sys.version_info[:3]==(3,12,7)
assert (numpy.__version__,mujoco.__version__)==('1.26.4','3.3.7')
assert pathlib.Path(numpy.__file__).is_relative_to('/dependencies')
assert pathlib.Path(mujoco.__file__).is_relative_to('/dependencies')
assert os.getuid()==1000
for path in ('/submission','/workspace/worker.py','/var/run/secrets/kubernetes.io/serviceaccount/token'):
 assert not pathlib.Path(path).exists()
assert pathlib.Path('/output').resolve()==pathlib.Path('/work/output')
print(json.dumps(dict(original_python=sys.version,numpy=numpy.__version__,mujoco=mujoco.__version__,physics_calls=0)))
'''


def configuration(request,profile,runtime):
    from .d54_judge_worker import SCHEMA,validate_config
    from .artifact_groups import invocation_data
    value=dict(schema=SCHEMA,task_id='D5.4',stage_id='judge',profile=profile.to_dict(),guest_gpu_count=1,
        binding_sha256=request.binding.sha256,runtime_receipt_sha256=runtime.receipt_sha256,
        invocation_sha256=digest(invocation_data(request.invocation)),case_id=request.case_id,
        argv=list(request.invocation.argv),probe_argv=['/opt/python/bin/python','/probe/check.py'],
        mounts={'/package':'/workspace/session/inputs/package','/upstream':'/workspace/session/inputs/upstream',
            '/dependencies':'/runtime/dependencies','/opt/vendor':'/runtime/controller'},
        guest=dict(python='/opt/python/bin/python',original_runtime_prefix='/opt/python',environment=dict(
            PATH='/opt/python/bin:/usr/bin:/bin',HOME='/work',TMPDIR='/tmp',PYTHONHOME='/opt/python',
            PYTHONPATH='/dependencies:/package/src:/opt/vendor',LD_LIBRARY_PATH='/opt/lib',LANG='C.UTF-8',
            PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')))
    validate_config(value,profile);return value


def bootstrap_sources(encoded):
    """Build the exact cold outer worker closure without discovering host deps."""
    from . import c2_cpu_worker,c2_cpu_install,d62_native_worker,d54_judge_worker,d54_judge_install,d54_native_install
    sources=json.loads(zlib.decompress(base64.b64decode(encoded)))
    for module in (c2_cpu_worker,c2_cpu_install,d62_native_worker,d54_judge_worker,d54_judge_install,d54_native_install):
        sources['src/caesrbench/harbor/'+Path(module.__file__).name]=Path(module.__file__).read_text()
    sources['src/caesrbench/harbor/__init__.py']=''
    from caesrbench.runtime.probes import session_worker
    sources['src/caesrbench/runtime/probes/session_worker.py']=Path(session_worker.__file__).read_text()
    original='from caesrbench.harbor.c2_cpu_worker import main;main()'
    if BOOTSTRAP.count(original)!=1:raise ContractError('Reviewed CPU bootstrap preimage changed')
    if BOOTSTRAP.count('session_worker.install_runtime()')!=1:raise ContractError('Reviewed runsc bootstrap preimage changed')
    bootstrap=BOOTSTRAP.replace(original,'from caesrbench.harbor.d54_judge_worker import main;main()').replace(
        'session_worker.install_runtime()','# The exact already-inventoried D54 runsc is installed below; no download.')
    return sources,bootstrap


class D54JudgeTransport(NativeTransport):
    def __init__(self,request,runtime,*,scheduling,creation_budget):
        if (request.binding.task_id!='D5.4' or request.invocation.stage_id!='judge'
                or type(runtime) is not D54RoleRuntime or runtime.verify()['schema']!=VALIDATION_SCHEMA):
            raise ContractError('Exact D54 original judge runtime/stage required')
        profile=stage_profile(next(s for s in request.profile.stages if s.stage_id=='judge'))
        super().__init__(request,runtime,profile);self.scheduling=scheduling;self.creation_budget=creation_budget
        self.config=configuration(request,profile,runtime)

    async def allocate(self):
        from caesrbench.runtime.kubernetes_backend import KubernetesSandbox
        if self.sandbox is not None or self._allocation_check is None:raise ContractError('D54 judge requires one guarded allocation')
        authorized=await self._allocation_check()
        if authorized is not None and authorized is not True:
            import inspect
            if inspect.iscoroutine(authorized):authorized.close()
            raise ContractError('D54 judge finite allocation guard refused')
        class Sandbox(_guarded_sandbox(KubernetesSandbox,self._allocation_check,scheduling=self.scheduling,creation_budget=self.creation_budget)):
            def _transfer_command(self,argv,seconds):return self._exec_argv(argv,seconds)
        r=self.request
        self.sandbox=Sandbox(r.directory/'backend',profile=self.profile,phase_seconds=600,wheel=b'',queue_seconds=r.controls.queue_seconds)
        return await self.sandbox.prepare_allocation(setup_seconds=r.controls.setup_seconds,cleanup_seconds=r.controls.cleanup_seconds,
            transfer_seconds=r.controls.transfer_seconds,training_pool=True, **allocation_timing_kwargs(r.controls))

    async def setup(self,projection,mounts,files):
        from caesrbench.runtime.kubernetes_backend import verify_spec
        from . import c2_cpu_worker,c2_cpu_install,d62_native_worker,d54_judge_worker,d54_judge_install,d54_native_install
        from .c2_cpu_install import inventory
        if mounts!={'/package':'package','/upstream':'upstream'} or files!=inventory(projection):
            raise ContractError('D54 judge projection includes an unbound namespace or changed bytes')
        r,s=self.request,self.sandbox
        async def prepare():
            def remaining():
                value=s.setup_deadline-time.monotonic()
                if value<=0:raise TimeoutError('Original D54 judge setup expired')
                return value
            async def call(script,*args,data=b''):
                return json.loads(await s._exec(['/usr/bin/python3','-c',script,*args],data=data,timeout=remaining()))
            while True:
                async with asyncio.timeout(remaining()):pod=await s._api(s.api.pods+'/'+s.name)
                verify_spec(pod,s._allocation_spec);s._capture_ownership(pod)
                if pod.get('status',{}).get('phase') in ('Failed','Succeeded'):raise ContractError('D54 judge ended before setup')
                statuses=pod.get('status',{}).get('containerStatuses',[])
                if len(statuses)==1 and statuses[0].get('ready') is True and 'running' in statuses[0].get('state',{}):break
                await asyncio.sleep(min(.2,remaining()))
            sources,bootstrap=bootstrap_sources(s._allocation_sources)
            report=dict(bootstrap=await call(bootstrap,data=canonical_bytes(dict(
                sources=base64.b64encode(zlib.compress(json.dumps(sources).encode())).decode(),profile=self.profile.to_dict()))))
            end=min(s.setup_deadline,time.monotonic()+r.controls.transfer_seconds)
            def transfer_remaining():
                result=end-time.monotonic()
                if result<=0:raise TimeoutError('D54 original aggregate setup transfer expired')
                return result
            async def upload(source,target,maximum=None):
                return await transfer_tree(s,source,target,upload=True,max_bytes=maximum or r.controls.transfer.max_bytes,
                    protection=r.controls.transfer,seconds=transfer_remaining())
            stage='/workspace/session/work/d54-judge-runtime'
            report['runtime_transfer']=await upload(self.runtime.directory,stage)
            prefix="import sys,json;sys.path.insert(0,'/workspace/session/src');"
            report['runtime_install']=await call(prefix+'from caesrbench.harbor.d54_judge_install import publish_runtime;print(json.dumps(publish_runtime(sys.argv[1],sys.argv[2],float(sys.argv[3]))))',
                stage,self.runtime.receipt_sha256,str(remaining()))
            report['tools']=await call(prefix+'from caesrbench.harbor.c2_cpu_install import move_verified,inventory;print(json.dumps(move_verified(sys.argv[1],sys.argv[2],inventory(sys.argv[1]))))',
                '/runtime/execution-only/tools','/workspace/session/runtime')
            report['inputs']=await upload(projection,'/workspace/session/work/input-staging')
            code=controller_code_identity();payload=r.directory/'d54-judge-controller';payload.mkdir()
            for name,expected in code['files'].items():
                target=payload/'caesrbench'/name;target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(Path(code['root'])/name,target);FileIdentity('caesrbench/'+name,expected).verify(payload)
            # Every bound original scientific source also present in the vendor
            # namespace must be byte-identical; no checkout fallback is allowed.
            for identity in r.invocation.inputs:
                if identity.path.startswith('src/caesrbench/'):
                    target=identity.path.removeprefix('src/')
                    FileIdentity(target,identity.sha256).verify(payload)
            code_files={'caesrbench/'+n:v for n,v in code['files'].items()}
            report['controller_transfer']=await upload(payload,'/workspace/session/work/d54-controller-staging',256*1024**2)
            report['controller']=await call(prefix+'from caesrbench.harbor.c2_cpu_install import move_verified;print(json.dumps(move_verified(sys.argv[1],sys.argv[2],json.loads(sys.argv[3]))))',
                '/workspace/session/work/d54-controller-staging','/runtime/controller',json.dumps(code_files))
            setup=prefix+'''from caesrbench.harbor.d54_judge_install import publish_inputs
from caesrbench.runtime.execution_profiles import ExecutionProfile
from caesrbench.harbor.d62_native_worker import audit
v=publish_inputs(json.loads(sys.argv[1]),json.loads(sys.argv[2]),ExecutionProfile.from_dict(json.loads(sys.argv[3])))
import pathlib
p=pathlib.Path('/runtime/probe');p.mkdir(exist_ok=True);(p/'check.py').write_text(sys.argv[4])
v['resources']=audit(ExecutionProfile.from_dict(json.loads(sys.argv[3])),report_only=True)
print(json.dumps(v))'''
            report['publication']=await call(setup,json.dumps(self.config),json.dumps(files),json.dumps(self.profile.to_dict()),PROBE)
            if report['publication']['resources'].get('resource_limits_verified') is not True:raise ContractError('D54 judge resource observation failed')
            gpu=await s._exec(['nvidia-smi','--query-gpu=name,uuid','--format=csv,noheader'],timeout=min(15,remaining()))
            gpu=gpu.decode() if isinstance(gpu,bytes) else gpu
            if len(gpu.strip().splitlines())!=1 or 'H100' not in gpu:raise ContractError('D54 judge requires exactly one assigned H100')
            report['assigned_gpu']=gpu.strip()
            report['gpu_proof']=await call(prefix+'from caesrbench.harbor.d54_judge_worker import prepare_assigned_gpu;print(json.dumps(prepare_assigned_gpu()))')
            report['numerical_probe']=await call(prefix+'from caesrbench.harbor.d54_judge_worker import probe;print(json.dumps(probe()))')
            proof=report['numerical_probe']
            if proof.get('exit_code')!=0 or proof.get('cleanup_confirmed') is not True or proof.get('error'):
                raise ContractError('D54 original judge numerical/namespace setup failed')
            s._public_provisioned=True;s._record('d54-judge-readiness.json',report);return report
        return await s.supervise_setup(prepare)

    async def collect(self,destination,output_root,max_bytes):
        s=self.sandbox;r=self.request
        if output_root!='/output' or not s.clean or s._lock.locked():raise ContractError('D54 judge capture requires stopped writers')
        root='/workspace/session/work/d54-judge-capture'
        checked=json.loads(await s._exec(['/usr/bin/python3','-c',stream_program(),'capture','/workspace/session/work/output',root,
            json.dumps(['report.json']),str(max_bytes)],timeout=r.controls.transfer_seconds))
        if checked.get('valid') is not True:raise ContractError('D54 judge report capture protection failed')
        return await transfer_tree(s,root,destination,upload=False,max_bytes=max_bytes,protection=r.controls.transfer,
            seconds=r.controls.transfer_seconds)
