"""One exact D65 command and its separate, non-renewable process-stop phase."""
import asyncio
import json
import time
import uuid

from .d65_native_completion import started_receipt,timeout_receipt
from .d65_timeout_worker import SCOPE,STOP_SECONDS,canonical,digest,scope
from .schema import ContractError

SCRIPT="""import json,sys
sys.path.insert(0,'/workspace/session/src')
from caesrbench.harbor.d65_timeout_worker import observe,control,read,directory
v=json.load(sys.stdin)
if v['op']=='config':r=read('/workspace/session/cpu-stage.json')
elif v['op']=='observe':
 r=observe(v['id'],v['nonce'])
 r['startup_failure']=read(directory(v['id'])/'d65-startup-failure.json',missing=True,limit=8192)
else:r=control(v['id'],v['nonce'],v['op'],v['value'])
print(json.dumps(r,separators=(',',':'),allow_nan=False))
"""


class D65CommandOwner:
    def __init__(self, backend):
        from .c2_cpu_transport import CPUTransport
        from .d65_timeout_backend import D65CompletionBackend
        from .d65_artifact_backend import D65ArtifactFactory
        if (type(backend) is not D65CompletionBackend or type(backend.factory) is not D65ArtifactFactory
                or type(backend.transport) is not CPUTransport or backend.request.invocation.stage_id!='execution'):
            raise ContractError('Exact native D65 execution owner required')
        self.backend=backend;self.transport=backend.transport;self.sandbox=self.transport.sandbox
        self.request=backend.request;self.factory=backend.factory;self.runtime=backend.factory.runtime
        self.clock=None;self.timeout=None;self.task=None;self.used=False;self.config=None
        self.issued=None;self.command=None;self.started=None;self.stop=None;self.proof=None;self._proof_bytes=None

    async def verify_pod(self,end):
        left=end-time.monotonic()
        if left<=0:raise TimeoutError('D65 owned Pod check exceeded original control interval')
        async with asyncio.timeout(left):
            pod=await self.sandbox._api(self.sandbox.api.pods+'/'+self.sandbox.name)
        if pod.get('metadata',{}).get('uid')!=self.sandbox.uid:
            raise ContractError('D65 command transport lost its exact owned Pod UID')

    async def rpc(self,value,end):
        left=end-time.monotonic()
        if left<=0:raise TimeoutError('D65 original operation/control interval exhausted')
        async with asyncio.timeout(left):
            await self.verify_pod(end)
            left=end-time.monotonic()
            if left<=0:raise TimeoutError("D65 transport deadline exhausted after UID check")
            raw=await self.sandbox._exec(['/usr/bin/python3','-c',SCRIPT],canonical(value),
                timeout=min(5,left),output_limit=16*1024**2)
        return json.loads(raw)

    async def prepare(self):
        from .c2_cpu_worker import SCHEMA,RESOURCE_SCHEMA,validate_config
        from .c2_ordinary_resources import resource_revision
        if self.config is not None or self.sandbox is None:raise ContractError('D65 command owner setup is single-use')
        m=self.transport.manifest
        revision=resource_revision(self.request.profile)
        storage='/workspace/session/inputs' if revision else '/runtime/inputs'
        mounts={p:storage+'/'+n for p,n in self.transport.prepared_inputs['mounts'].items()}
        mounts['/opt/d65']='/runtime/d65-helper'
        expected=dict(schema=RESOURCE_SCHEMA if revision else SCHEMA,task_id='D6.5',stage_id='execution',profile=self.backend.profile.to_dict(),
            guest=m['guest'],guest_gpu_count=0,mounts=mounts,argv=list(self.request.invocation.argv),
            probe_argv=[m['guest']['python'],'/probe/check.py'],comparison_argv=[],task_extension=m['task_extension'])
        validate_config(expected,self.backend.profile)
        actual=await self.rpc(dict(op='config'),self.sandbox.setup_deadline)
        if actual!=expected:raise ContractError('D65 installed command config differs from bound runtime/input mapping')
        self.config=expected

    def bind(self, started, end):
        if self.clock is not None or self.config is None or end!=started+1200:
            raise ContractError('D65 requires one original 1200 s activity clock')
        self.clock=(started,end)

    def bind_timeout(self, timeout, task):
        if (self.timeout is not None or self.clock is None or type(timeout) is not asyncio.Timeout
                or timeout.when()!=self.clock[1] or timeout.expired() or getattr(timeout,'_task',None) is not task
                or getattr(timeout,'_state',None).name!='ENTERED' or task is not asyncio.current_task()
                or task.cancelling()):raise ContractError('D65 pipeline cancellation scope changed before execute')
        self.timeout=timeout;self.task=task

    def timeout_cancel(self):
        return (self.task is asyncio.current_task() and self.timeout is not None and self.timeout.expired()
            and self.timeout.when()==self.clock[1] and self.task.cancelling()==1
            and self.clock[1]<=time.monotonic()<self.clock[1]+STOP_SECONDS)

    def control_check(self):
        if not self.timeout_cancel():raise ContractError('D65 stop phase lost its exact pipeline timeout cause')

    async def _observe(self,end):
        return await self.rpc(dict(op='observe',id=self.issued['command_id'],nonce=self.issued['nonce']),end)

    async def _acknowledge(self,row,end):
        if self.started is not None:
            if row.get('started')!=self.started:raise ContractError('D65 worker start receipt changed')
            return
        self.started=started_receipt(self.issued,self.command,row)
        value=dict(command_id=self.issued['command_id'],nonce=self.issued['nonce'],scope_sha256=digest(self.issued),
            started_sha256=digest(self.started))
        await self.rpc(dict(op='ack',id=self.issued['command_id'],nonce=self.issued['nonce'],value=value),end)

    async def execute(self):
        if self.used or self.timeout is None or self.task is not asyncio.current_task():
            raise ContractError('D65 issued command cannot be replayed')
        self.used=True;s=self.sandbox;end=self.clock[1]
        async with s._lock:
            if s.closed or not s.clean or getattr(s,'_artifact_frozen',False) or s._agent_started:
                raise ContractError('D65 sandbox is not an unused stopped execution lease')
            s.clean=False;s._agent_started=True
            self.issued=scope(dict(schema=SCOPE,command_id=uuid.uuid4().hex,nonce=uuid.uuid4().hex,
                pod_uid=s.uid,case_id=self.request.case_id,binding_sha256=self.request.binding.sha256,
                accepted_receipt_sha256=self.request.accepted.receipt_sha256,
                runtime_manifest_sha256=self.factory.runtime.manifest.sha256,
                extension_sha256=digest(self.config['task_extension']),config_sha256=digest(self.config),
                controller_started_monotonic=self.clock[0],controller_deadline_monotonic=end,
                process_stop_seconds=STOP_SECONDS))
            left=end-time.monotonic()
            if left<=0:raise TimeoutError('D65 activity expired before command issue')
            self.command=dict(op='command-start',argv=list(self.request.invocation.argv),seconds=left,setup=False,
                command_id=self.issued['command_id'],expires_at=time.time()+left,d65_scope=self.issued)
            try:
                # One POST-like launch request. Uncertain acknowledgements are
                # observed by the same ID; this owner never starts a new command.
                await self.verify_pod(end)
                left=end-time.monotonic()
                if left<=0:raise TimeoutError('D65 deadline expired before the one command request')
                await s._rpc(self.command,min(5,left))
                while True:
                    row=await self._observe(end)
                    if row.get('started') is not None:await self._acknowledge(row,end)
                    state=row.get('result')
                    if state is not None:
                        if self.started is None or state.get('id')!=self.issued['command_id'] or state.get('status')!='finished':
                            failure=dict(schema='harbor-d65-owner-startup-failure-v1',
                                state_status=state.get('status') if state.get('status') in ('failed','finished','starting','running') else 'unknown',
                                error_type=state.get('error') if type(state.get('error')) is str and state['error'].isidentifier() and len(state['error'])<=80 else None,
                                started_present=row.get('started') is not None,
                                helper=row.get('startup_failure'))
                            raw=canonical(failure)
                            if len(raw)>16384:raise ContractError('D65 startup failure metadata exceeds bound')
                            from pathlib import Path
                            with (Path(self.request.directory)/'d65-startup-failure.json').open('xb') as stream:stream.write(raw+b'\n')
                            raise ContractError('D65 worker ended without its authenticated handshake')
                        result=state['result']
                        if result.get('status')=='timeout':
                            # Only the pipeline's actual timeout may open the
                            # extra stop control. Do not manufacture cancellation.
                            await asyncio.sleep(max(0,end-time.monotonic())+1)
                        if time.monotonic()>=end:raise TimeoutError('D65 normal completion arrived late')
                        s.clean=result.get('cleanup_confirmed') is True
                        return result
                    await asyncio.sleep(min(.05,max(0,end-time.monotonic())))
            except asyncio.CancelledError:
                if not self.timeout_cancel():raise
                return await self._finish_timeout()
            except TimeoutError:
                # A transport timeout is not proof of the pipeline timeout.
                raise

    async def _finish_timeout(self):
        self.control_check();end=self.clock[1]+STOP_SECONDS
        row=await self._observe(end);self.control_check()
        if self.started is None:
            # Never grant an overdue candidate launch acknowledgement.
            raise ContractError('D65 activity expired before authenticated launch')
        if row.get('started')!=self.started:raise ContractError('D65 stop found another worker')
        if row.get('result') is None:
            self.stop=dict(command_id=self.issued['command_id'],nonce=self.issued['nonce'],
                scope_sha256=digest(self.issued),started_sha256=digest(self.started),reason='controller_deadline',
                controller_observed_monotonic=time.monotonic())
            await self.rpc(dict(op='stop',id=self.issued['command_id'],nonce=self.issued['nonce'],value=self.stop),end)
            self.control_check()
        while row.get('result') is None:
            row=await self._observe(end);self.control_check()
            if row.get('result') is None:await asyncio.sleep(min(.05,max(0,end-time.monotonic())))
        self.proof=timeout_receipt(self.issued,self.command,self.started,row,stop=self.stop,parent_observed=time.monotonic())
        self._proof_bytes=canonical(self.proof);self.control_check()
        self.sandbox.clean=True
        return row['result']['result']
