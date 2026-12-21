"""Controller peer for the exact persistent support facade, no shell tools.

This transports original requests to one already owned split development lease.
The scientific, acceptance and final resource-release continuations are separate
typed operations. A suspended result cannot be returned as successful feedback.
"""
import asyncio
import hashlib
import json
import math
import time
import uuid

from . import d54_development_remote_control as control,d54_development_remote_payload as payload
from .artifact_stream import transfer_tree
from .budgets import Deadline
from .development import DevelopmentSession
from .d54_development_driver import D54DevelopmentLease
from .d54_development_mailbox import SCHEMA,MESSAGE_BYTES,_decode
from .d54_development_remote import SCHEMA as SESSION_SCHEMA
from .d54_development_remote_inputs import D54FacadeStaticInputs
from .d54_native_tools import ORIGINAL_NAMES,validate_call
from .schema import ContractError,canonical_bytes,digest


class D54RemoteFacadeClient:
    def __init__(self,*,lease,inputs):
        if (type(self) is not D54RemoteFacadeClient or type(lease) is not D54DevelopmentLease
                or type(inputs) is not D54FacadeStaticInputs or lease.installed is None
                or lease.session is not None or lease.closed or lease.sandbox.uid!=lease._uid):
            raise ContractError('D54 remote facade requires one exact installed development lease before activity')
        value=inputs.verify()
        if value['context_sha256']!=lease.context.sha256:raise ContractError('D54 facade inputs belong to another development context')
        self.lease=lease;self.inputs=inputs;self._inputs=canonical_bytes(value).decode();self._input_sha=inputs.receipt_sha256
        self._uid=lease._uid;self._runtime=lease.runtime;self._runtime_sha=lease.runtime_sha
        self._lease_context=lease.context;self.nonce=uuid.uuid4().hex;self._nonce=self.nonce
        self._control=control.program();self._control_sha=hashlib.sha256(self._control.encode()).hexdigest()
        self._server=payload.server_program();self._server_sha=hashlib.sha256(self._server.encode()).hexdigest()
        self._payload_sha=digest(payload.identity());self._used=False;self.launch=None;self.receipt=None;self.claim=None
        self.mailbox_scope=None;self.ready=None;self.session=None;self.deadline=None;self.end=None
        self.activated=None;self.sequence=0;self.pending=None;self.closed=False;self.lock=asyncio.Lock()
        self.last_response=None;self.failure=None;self.stopped=None;self._owned=None
        self.current_witness=None;self.relocation=None;self._history_reservation=None;self._history_published=None
        from .d54_development_remote_scoring import source_identity
        self._scorer_sources=canonical_bytes(source_identity()).decode();self._scorer_sources_sha=digest(json.loads(self._scorer_sources))
        from .d54_development_submission import protection
        self._submission_protection=canonical_bytes(protection(lease.transfer.to_dict())).decode()
        self._submission_protection_sha=digest(json.loads(self._submission_protection));self.paused_snapshot=None

    @property
    def input_data(self):return json.loads(self._inputs)

    def verify(self,*,active=False):
        lease=self.lease
        if (type(self) is not D54RemoteFacadeClient or type(lease) is not D54DevelopmentLease
                or self.closed or self.failure is not None or lease.closed or lease.sandbox.uid!=self._uid or lease._uid!=self._uid
                or lease.runtime is not self._runtime or lease.runtime_sha!=self._runtime_sha
                or lease.context is not self._lease_context or lease.context.sha256!=self.input_data['context_sha256']
                or type(self.inputs) is not D54FacadeStaticInputs or self.inputs.receipt_sha256!=self._input_sha
                or digest(self.input_data)!=self._input_sha or self.nonce!=self._nonce
                or hashlib.sha256(self._control.encode()).hexdigest()!=self._control_sha
                or hashlib.sha256(self._server.encode()).hexdigest()!=self._server_sha
                or digest(json.loads(self._scorer_sources))!=self._scorer_sources_sha
                or digest(lease.transfer.to_dict())!=self._submission_protection_sha
                or digest(json.loads(self._submission_protection))!=self._submission_protection_sha
                or self._owned is not None and self._owned!=canonical_bytes(dict(nonce=self.nonce,launch=self.launch,receipt=self.receipt)).decode()):
            raise ContractError('D54 remote facade escaped its original installed lease/source context')
        if self.session is not None and (type(self.session) is not DevelopmentSession or lease.session is not self.session
                or self.session.deadline is not self.deadline or self.deadline.end!=self.end
                or self.session.closed or self.session.accepted is not None):
            raise ContractError('D54 remote facade session/deadline changed or closed')
        if active and self.session is None:raise ContractError('D54 remote facade has no original session')
        self.remaining()

    def remaining(self):
        end=self.lease.sandbox.setup_deadline if self.end is None else self.end
        result=end-time.monotonic()
        if result<=0:raise TimeoutError('Original D54 facade setup/development clock expired')
        return result

    def bind_session(self,session):
        if (type(session) is not DevelopmentSession or self.session is not None or self.ready is None
                or self.lease.session is not session or session.binding.sha256!=self.input_data['binding_sha256']
                or session.deadline.remaining(now=time.monotonic())<=0):
            raise ContractError('D54 facade binds exactly the original current development session')
        self.session=session;self.deadline=session.deadline;self.end=session.deadline.end;self.verify(active=True)

    def _envelope(self):
        if self.launch is None or self.receipt is None:raise ContractError('D54 facade has not launched')
        return dict(expected={'launch_sha256':digest(json.loads(self.launch)),'receipt_sha256':digest(json.loads(self.receipt))},
            mailbox_scope=None if self.mailbox_scope is None else json.loads(self.mailbox_scope))

    async def _rpc(self,action,message):
        self.verify();argv,raw=control.bound_command(self._control,[action,self.nonce],message)
        while True:
            output=await self.lease.sandbox.role('support')._exec(argv,
                data=raw,timeout=self.remaining(),output_limit=MESSAGE_BYTES)
            self.verify();value=_decode(output.encode() if type(output) is str else output)
            if value!={'busy':True}:return value
            await asyncio.sleep(min(.02,self.remaining()))

    async def prepare(self):
        if self._used:raise ContractError('D54 persistent facade setup is one-use')
        self.verify();self._used=True;self.inputs.verify()
        support=self.lease.sandbox.role('support');stage='/workspace/session/work/d54-facade-stage'
        await transfer_tree(support,self.inputs.directory,stage,upload=True,max_bytes=self.lease.transfer.max_bytes,
            protection=self.lease.transfer,seconds=self.remaining())
        relocation=payload.program()+'''
from pathlib import Path
import json,sys
from caesrbench.harbor.d54_development_remote_inputs import relocate
value=relocate(Path('/workspace/session/work/d54-facade-stage'),receipt_sha256=sys.argv[1],support_work=Path('/workspace'),
    seconds=float(sys.argv[2]),support_capacity_bytes=int(sys.argv[3]))
sys.stdout.buffer.write(canonical_bytes(value))
'''
        # Explicit helper import, no ambient package/checkout fallback.
        relocation=relocation.replace('from pathlib import Path\nimport json,sys\n',
            'from pathlib import Path\nimport json,sys\nfrom caesrbench.harbor.schema import canonical_bytes\n')
        argv,raw=control.bound_command(relocation,[self._input_sha,str(self.remaining()),
            str(self.lease.sandbox.partition.support_work_mib*1024**2)],None)
        output=await support._exec(argv,data=raw,timeout=self.remaining(),output_limit=MESSAGE_BYTES)
        result=_decode(output.encode() if type(output) is str else output)
        if (result.get('schema')!='harbor-d54-support-facade-relocation-v1' or result.get('inputs_sha256')!=self._input_sha
                or result.get('context_sha256')!=self.input_data['context_sha256'] or result.get('staging_alias_removed') is not True
                or result.get('workspace_owner')!='support-work' or result.get('activity_started') is not False
                or result.get('process_started') is not False):
            raise ContractError('D54 facade static relocation did not remove the incoming writable alias')
        request=dict(schema=control.HISTORY_SCHEMA,nonce=self.nonce,lease_id=self._uid,payload_sha256=self._payload_sha,
            inputs_sha256=digest(self.input_data),inputs=self.input_data,setup_seconds=self.remaining(),
            partition=self.lease.sandbox.partition.identity,scorer_sources=json.loads(self._scorer_sources),submission_protection=json.loads(self._submission_protection))
        self.launch=canonical_bytes(request).decode()
        receipt=await self._rpc('launch',dict(request=request,server_source=self._server))
        expected=dict(schema=control.RECEIPT_SCHEMA,launch_sha256=digest(request),server_sha256=self._server_sha,
            payload_sha256=self._payload_sha,resource_release_confirmed=False)
        process=receipt.get('worker_process') if type(receipt) is dict else None
        if (type(receipt) is not dict or set(receipt)!=set(expected)|{'worker_process'}
                or any(receipt.get(k)!=v for k,v in expected.items()) or type(process) is not dict
                or set(process)!={'pid','start'} or any(type(v) is not int or v<=0 for v in process.values())):
            raise ContractError('D54 persistent facade launch identity differs')
        self.receipt=canonical_bytes(receipt).decode()
        self._owned=canonical_bytes(dict(nonce=self.nonce,launch=self.launch,receipt=self.receipt)).decode()
        while True:
            state=await self._observe()
            if state.get('mailbox',{}).get('ready') is not None:
                self.ready=canonical_bytes(state['mailbox']['ready']).decode();return dict(relocation=result,launch=receipt,ready=json.loads(self.ready))
            await asyncio.sleep(min(.02,self.remaining()))

    async def _observe(self):
        state=await self._rpc('observe',self._envelope());receipt=json.loads(self.receipt)
        if type(state) is not dict or state.get('launch')!=receipt or state.get('running') is not True:
            raise ContractError('D54 original persistent process exited or changed')
        if state.get('mailbox') is None:return dict(state,mailbox={})
        claim=state.get('claim');scope=state.get('mailbox_scope');ready=state['mailbox'].get('ready')
        if (type(claim) is not dict or claim.get('worker_process')!=receipt['worker_process']
                or claim.get('owner_scope')!={'lease_id':self._uid,'launch_sha256':digest(json.loads(self.launch))}
                or claim.get('nonce')!=self.nonce or claim.get('payload_sha256')!=self._payload_sha
                or claim.get('context_sha256')!=self.input_data['context_sha256']
                or type(scope) is not dict or set(scope)!={'claim_sha256','device','inode','lock_device','lock_inode'} or scope['claim_sha256']!=digest(claim)
                or any(type(scope[k]) is not int or scope[k]<0 for k in ('device','inode','lock_device','lock_inode'))
                or self.claim is not None and canonical_bytes(claim).decode()!=self.claim
                or self.mailbox_scope is not None and canonical_bytes(scope).decode()!=self.mailbox_scope
                or any(k in state['mailbox'] for k in ('closed','worker-finished'))):
            raise ContractError('D54 live facade claim, mailbox inode or terminal state changed')
        if ready is not None and (ready.get('schema')!=SESSION_SCHEMA or ready.get('claim_sha256')!=digest(claim)
                or ready.get('worker_process')!=receipt['worker_process'] or ready.get('controller_monotonic_shared') is not False
                or ready.get('scientific_resume_authorized') is not False or ready.get('acceptance_authorized') is not False
                or ready.get('submission_protection_sha256')!=self._submission_protection_sha
                or ready.get('scorer_sources_sha256')!=self._scorer_sources_sha or ready.get('development_seconds')!=3600 or self.ready is not None and canonical_bytes(ready).decode()!=self.ready):
            raise ContractError('D54 static readiness changed or claims extra continuation authority')
        self.claim=canonical_bytes(claim).decode();self.mailbox_scope=canonical_bytes(scope).decode();return state

    async def check_output_current(self):
        self.verify(active=True)
        if self.pending is None or self.current_witness is not None:
            raise ContractError('D54 output check requires the current unprojected original request')
        pending=json.loads(self.pending)
        if pending.get('request',{}).get('kind')!='check_output':raise ContractError('D54 original output-check request missing')
        result=await self._exchange('check_output',dict(request_sha256=digest(pending['request'])))
        if type(result) is not dict or result.get('kind') not in ('tool_result','tool_error'):
            raise ContractError('D54 original output check returned no original result')
        self.pending=None;return result

    async def project_current(self):
        from .d54_development_facade import FacadeRequest
        from .d54_development_remote_witness import D54RemoteProjectionWitness
        self.verify(active=True)
        if self.pending is None or self.current_witness is not None or self.activated is None:
            raise ContractError('D54 current-case projection requires one unresolved original suspension')
        pending=json.loads(self.pending);request=FacadeRequest(**pending['request']);ready=json.loads(self.ready)
        if (request.kind!='run_development' or request.development_deadline!=json.loads(self.activated)['remote_deadline_monotonic']
                or pending.get('request_sha256')!=digest(pending['request'])
                or ready.get('projection_inputs_sha256')!=digest(self.input_data)
                or ready.get('partition_sha256')!=digest(self.lease.sandbox.partition.identity)):
            raise ContractError('D54 projected current case belongs to another original facade/partition/clock')
        value=await self._exchange('project',dict(request_sha256=digest(pending['request'])))
        if type(value) is not dict or set(value)!={'kind','record','relocation'} or value['kind']!='projected':
            raise ContractError('D54 support-local projection response differs')
        witness=D54RemoteProjectionWitness.create(inputs=self.inputs,claim=json.loads(self.claim),request=request,
            snapshot=pending['snapshot'],record=value['record'],lease_id=self._uid,
            launch_sha256=digest(json.loads(self.launch)),payload_sha256=self._payload_sha)
        relocation=value['relocation']
        if (relocation.get('schema')!='harbor-d54-development-case-relocation-v1' or relocation.get('projection_sha256')!=digest(witness.identity)
                or relocation.get('facade_request_sha256')!=digest(pending['request']) or relocation.get('staging_alias_removed') is not True
                or relocation.get('facade_claim_sha256')!=digest(json.loads(self.claim)) or relocation.get('is_accepted_artifact') is not False
                or relocation.get('original_run_history_retained') is not True or relocation.get('controller_candidate_copy_created') is not False):
            raise ContractError('D54 current original snapshot was not safely relocated')
        self.current_witness=witness;self.relocation=canonical_bytes(relocation).decode();return witness

    def _current_driver(self,driver):
        from .d54_development_remote_driver import D54RemoteDevelopmentDriver
        self.verify(active=True)
        if (type(driver) is not D54RemoteDevelopmentDriver or driver.client is not self or self.lease.current is not driver
                or self.current_witness is not driver.projection or self.pending is None):
            raise ContractError('D54 history belongs to another current owned role pair')
        driver.stopped_receipts()

    async def reserve_current(self,driver):
        self._current_driver(driver)
        if self._history_reservation is not None or driver._archive is None or driver._archive_scope is None:
            raise ContractError('D54 original history reserves once after complete stopped capture')
        captured=json.loads(driver._archive)
        args=dict(pair=driver.pair.data,issued=json.loads(driver.pair._issued),receipts=driver.stopped_receipts(),
            archive=captured,archive_scope=json.loads(driver._archive_scope))
        while True:
            result=await self._exchange('reserve_history',args);self._current_driver(driver)
            if result!={'ready':False,'process_stop_confirmed':False}:break
            await asyncio.sleep(min(.05,self.remaining()))
        if (type(result) is not dict or result.get('schema')!='harbor-d54-history-reservation-v1'
                or result.get('incoming')!='/workspace/session/work/d54-history-'+driver.request.nonce
                or result.get('archive_sha256')!=digest(captured)
                or result.get('facade_request_sha256')!=driver.projection.facade_request_sha256
                or result.get('pair_sha256')!=driver.pair.sha256 or any(result.get(k)!=v for k,v in args.items())):
            raise ContractError('D54 support history reservation differs from the current authenticated pair')
        self._history_reservation=canonical_bytes(result).decode();return result

    async def publish_current(self,driver):
        self._current_driver(driver)
        if self._history_reservation is None or self._history_published is not None or driver._relay in (None,'pending'):
            raise ContractError('D54 original history publishes once after exact direct role stream')
        captured=json.loads(driver._archive)
        result=await self._exchange('publish_history',dict(reservation_sha256=digest(json.loads(self._history_reservation)),
            relay_receipt=json.loads(driver._relay),log_capture=json.loads(driver._log)))
        self._current_driver(driver)
        if (type(result) is not dict or result.get('schema')!='harbor-d54-history-published-v1'
                or result.get('facade_request_sha256')!=driver.projection.facade_request_sha256
                or result.get('pair_sha256')!=driver.pair.sha256 or result.get('inventory')!=captured['inventory']
                or result.get('process_writers_stopped') is not True):
            raise ContractError('D54 original whole-history publication differs')
        self._history_published=canonical_bytes(result).decode();return result

    async def complete_current(self,driver,scorer):
        import base64
        from .d54_development_remote_scoring import D54RemoteScoringClient
        self._current_driver(driver)
        if (type(scorer) is not D54RemoteScoringClient or scorer.driver is not driver or scorer.finished is None
                or getattr(driver,'_retired',None) in (None,'pending') or self._history_published is None):
            raise ContractError('D54 feedback requires the same completed scorer and both retired roles')
        scorer.verify();finished=json.loads(scorer.finished)['result']['result']
        result=await self._exchange('complete_case',dict(retired=json.loads(driver._retired)))
        self._current_driver(driver);scorer.verify()
        raw=base64.b64decode(json.loads(driver._log)['log_base64'],validate=True)
        expected=dict(kind='tool_result',value=dict(status=finished['execution']['status'],wall_s=finished['execution']['wall_s'],
            score=finished['score'],log=raw.decode(errors='replace')[-16384:]))
        if result!=expected:raise ContractError('D54 original tool expression differs from authenticated science/history')
        self.lease.retired.append(driver._retired);scorer.closed=True;self.lease.current=None
        self.pending=None;self.current_witness=None;self.relocation=None
        self._history_reservation=None;self._history_published=None
        return result

    async def pause_tools(self):
        self.verify(active=True)
        if self.pending is not None or self.lease.current is not None or self.paused_snapshot is not None:
            raise ContractError('D54 submission pauses only idle original tools after all case writers retire')
        if self.activated is None:await self.activate()
        result=await self._exchange('pause',{})
        snapshot=result.get('snapshot') if type(result) is dict else None
        if (type(snapshot) is not dict or result.get('kind')!='paused'
                or snapshot.get('schema')!='harbor-d54-paused-original-submission-v1'
                or snapshot.get('claim_sha256')!=digest(json.loads(self.claim))
                or snapshot.get('worker_process')!=json.loads(self.claim)['worker_process']
                or snapshot.get('source')!='/workspace/development/work/submission'
                or type(snapshot.get('nonce')) is not str or len(snapshot['nonce'])!=32
                or any(c not in '0123456789abcdef' for c in snapshot['nonce'])
                or snapshot.get('root')!='/workspace/session/work/d54-submission-'+snapshot['nonce']
                or snapshot.get('original_deadline_monotonic')!=json.loads(self.activated)['remote_deadline_monotonic']
                or snapshot.get('accepted') is not False or snapshot.get('resource_release_confirmed') is not False):
            raise ContractError('D54 paused original submission differs from the owned current facade')
        self.paused_snapshot=canonical_bytes(snapshot).decode();return snapshot

    async def verify_paused(self):
        self.verify(active=True)
        if self.paused_snapshot is None:raise ContractError('D54 paused submission unavailable')
        result=await self._exchange('verify_submission',dict(snapshot_sha256=digest(json.loads(self.paused_snapshot))))
        if canonical_bytes(result).decode()!=self.paused_snapshot:raise ContractError('D54 stopped original submission changed')
        return result

    async def collect_submission(self,destination):
        from .d54_development_submission import MAX_BYTES
        from .artifact_stream import CHUNK
        snapshot=await self.verify_paused();seconds=self.remaining()
        result=await transfer_tree(self.lease.sandbox.role('support'),snapshot['root'],destination,upload=False,
            max_bytes=MAX_BYTES,protection=self.lease.transfer,seconds=seconds)
        expected=dict(schema='harbor-file-stream-receipt-v1',bytes=snapshot['bytes'],files=snapshot['files'],
            entries=snapshot['entries'],inventory_sha256=snapshot['inventory_sha256'],remote_archive_bytes=0,chunk_bytes=CHUNK)
        if result!=expected:raise ContractError('D54 accepted-copy stream differs from its current stopped submission')
        await self.verify_paused();return snapshot

    async def resume_tools(self):
        snapshot=await self.verify_paused()
        result=await self._exchange('resume_tools',dict(snapshot_sha256=digest(snapshot)))
        expected=dict(resumed=True,original_deadline_monotonic=snapshot['original_deadline_monotonic'],renewed=False,
            snapshot_sha256=digest(snapshot),accepted=False,resource_release_confirmed=False)
        if result!=expected:raise ContractError('D54 rejected submission did not restore its same original instance')
        self.paused_snapshot=None;return True

    async def close_process(self,deadline):
        # Cleanup accepts no candidate command, new activity allowance, or
        # fabricated writer proof. It can run after acceptance/session expiry.
        lease=self.lease
        if (type(deadline) is not Deadline or type(lease) is not D54DevelopmentLease
                or lease.sandbox._control_deadline is not deadline or not 0<deadline.remaining(now=time.monotonic())<=120
                or lease.sandbox.uid!=self._uid or self._owned is None or self.stopped is not None
                or self._owned!=canonical_bytes(dict(nonce=self.nonce,launch=self.launch,receipt=self.receipt)).decode()
                or hashlib.sha256(self._control.encode()).hexdigest()!=self._control_sha):
            raise ContractError('D54 facade cleanup needs its one owned process and admitted control deadline')
        self.closed=True;role=lease.sandbox.control_role('support');envelope=self._envelope()
        async def invoke(action):
            seconds=deadline.remaining(now=time.monotonic())
            if seconds<=0:raise TimeoutError('D54 original facade process cleanup exceeded its bound')
            argv,raw=control.bound_command(self._control,[action,self.nonce],envelope)
            result=await role._exec(argv,data=raw,timeout=seconds,output_limit=MESSAGE_BYTES)
            if deadline.remaining(now=time.monotonic())<=0:raise TimeoutError('D54 facade cleanup observation arrived late')
            return _decode(result.encode() if type(result) is str else result)
        requested=await invoke('signal')
        if requested!=dict(stop_requested=True,process_stop_confirmed=False,resource_release_confirmed=False):
            raise ContractError('D54 original facade stop request differs')
        while True:
            observed=await invoke('observe')
            if observed!={'busy':True}:
                if observed.get('launch')!=json.loads(self.receipt) or type(observed.get('running')) is not bool:
                    raise ContractError('D54 original facade exit observation changed its process')
                if observed['running'] is False:
                    value=dict(schema='harbor-d54-observed-facade-exit-v1',launch_sha256=digest(json.loads(self.launch)),
                        worker_process=json.loads(self.receipt)['worker_process'],process_stop_confirmed=True,
                        observed_monotonic=time.monotonic(),control_deadline_monotonic=deadline.end,
                        resource_release_confirmed=False,terminal_evidence=observed.get('mailbox',{}))
                    self.stopped=canonical_bytes(value).decode();return value
            await asyncio.sleep(min(.02,deadline.remaining(now=time.monotonic())))

    async def _exchange(self,operation,arguments):
        self.verify(active=True)
        if self.ready is None:raise ContractError('D54 mailbox is not static ready')
        self.sequence+=1;request=dict(schema=SCHEMA,nonce=self.nonce,sequence=self.sequence,
            claim_sha256=digest(json.loads(self.claim)),operation=operation,arguments=arguments)
        result=await self._rpc('request',dict(self._envelope(),request=request))
        if result!=dict(published=True,request_sha256=digest(request)):raise ContractError('D54 original mailbox publication differs')
        while True:
            state=await self._observe();response=state['mailbox'].get('response')
            if response is not None:break
            await asyncio.sleep(min(.02,self.remaining()))
        expected=dict(schema=SCHEMA,nonce=self.nonce,sequence=self.sequence,claim_sha256=request['claim_sha256'],request_sha256=digest(request))
        if (type(response) is not dict or set(response)!=set(expected)|{'result'}
                or any(response[k]!=v for k,v in expected.items())):
            raise ContractError('D54 response is not the exact one-use original request')
        acknowledgement=await self._rpc('ack',dict(self._envelope(),response_sha256=digest(response)))
        if acknowledgement!=dict(acknowledged=True,response_sha256=digest(response)):raise ContractError('D54 response acknowledgement differs')
        while True:
            state=await self._observe()
            if state.get('request_pending') is False and state.get('ack_pending') is False:
                if 'response' in state['mailbox']:raise ContractError('D54 acknowledged original response remained reusable')
                break
            await asyncio.sleep(min(.02,self.remaining()))
        self.last_response=canonical_bytes(response).decode();return response['result']

    async def activate(self):
        self.verify(active=True)
        if self.activated is not None:raise ContractError('D54 remote clock cannot activate twice')
        challenge=await self._exchange('challenge',{})
        if (type(challenge) is not dict or set(challenge)!={'kind','challenge'} or challenge['kind']!='challenge'
                or challenge['challenge'].get('claim_sha256')!=digest(json.loads(self.claim))
                or challenge['challenge'].get('worker_process')!=json.loads(self.receipt)['worker_process']):
            raise ContractError('D54 remote clock challenge is foreign')
        remaining=self.remaining()  # sampled only after the support challenge
        value=await self._exchange('activate',dict(challenge_sha256=digest(challenge['challenge']),remaining_seconds=remaining))
        if (type(value) is not dict or value.get('kind')!='activated' or value.get('renewed') is not False
                or value.get('worker_process')!=json.loads(self.receipt)['worker_process']
                or value.get('challenge_sha256')!=digest(challenge['challenge']) or value.get('controller_monotonic_shared') is not False
                or any(type(value.get(k)) not in (int,float) or not math.isfinite(value[k]) or value[k]<=0
                    for k in ('remaining_seconds','remote_deadline_monotonic')) or value['remaining_seconds']>remaining):
            raise ContractError('D54 remote activation renewed or changed the original logical deadline')
        self.activated=canonical_bytes(value).decode();return value

    async def call(self,name,arguments):
        validate_call(name,arguments)
        if name not in ORIGINAL_NAMES:raise ContractError('Only original facade tools enter the persistent support process')
        if self.lock.locked():raise ContractError('D54 original remote tool dispatch is serialized')
        async with self.lock:
            try:
                self.verify(active=True)
                if self.pending is not None:raise ContractError('D54 original scientific call has not stopped and resolved')
                if self.activated is None:await self.activate()
                result=await self._exchange('call',dict(name=name,arguments=arguments))
                if type(result) is not dict or result.get('kind') not in ('tool_result','tool_error','suspended'):
                    raise ContractError('D54 original remote dispatch returned an unknown protocol kind')
                if result['kind']=='suspended':self.pending=canonical_bytes(result).decode()
                return result
            except BaseException as exc:
                self.failure=type(exc).__name__;raise
