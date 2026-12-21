"""Typed native D9.1 evaluator channels to an isolated policy guest.

Policy bytes execute only through the existing sandbox.execute/public bridge.
The controller owns the original case clock and calls the task adapter's actual
make_evaluator; the trusted simulator never receives or executes policy code.
"""
from __future__ import annotations
import asyncio
import base64
import concurrent.futures
from dataclasses import asdict
import json
import time
from types import SimpleNamespace

from .c3_pair_transport import D91PolicyAllocation,VariantPolicyAllocation
from .c3_pair_run import PRIVATE
from .schema import ContractError,digest

MAILBOX = r'''
import base64,json,os,sys,time
from caesrbench.tasks.c3_common.transport import encode,decode
from caesrbench.tasks.c3_common.wave1_policy_outer import Mailbox,PolicyFault
c=json.loads(sys.argv[1]);mailbox=Mailbox('/workspace/session/work/c3_rpc')
mailbox.command_id=c.get('command_id')
try:
 if c['method']=='wait_ready':
  mailbox.wait_ready(time.monotonic()+c['seconds']);value={'command_id':mailbox.command_id}
  if not mailbox.command_id:raise RuntimeError('Policy command identity unavailable')
 elif c['method']=='request':
  if not mailbox.capture_command():raise RuntimeError('Owned policy command unavailable')
  value=mailbox.request(decode(sys.stdin.buffer.read())['payload'],c['seconds'])
 elif c['method']=='close':
  mailbox.close();value={'closed':True,'command_id':mailbox.command_id,'cancel_requested':mailbox.cancel_requested}
 else:raise ValueError('Unsupported native mailbox method')
 result={'ok':True,'value':value,'command_id':mailbox.command_id}
except PolicyFault as error:
 result={'ok':False,'fault':{'message':str(error),'kind':error.kind,'stderr':error.stderr,'exit_code':error.exit_code}}
finally:
 if not mailbox.closed:os.close(mailbox.fd)
print(base64.b64encode(encode(result)).decode())
'''


def _policy_pair_identity(pair):
    if type(pair) is D91PolicyAllocation:return pair.request.binding.task_id=='D9.1'
    if type(pair) is VariantPolicyAllocation:
        from .c3_runtime_variants import NativeVariantRuntime
        return type(pair.runtime) is NativeVariantRuntime and pair.request.binding.task_id in ('D9.2','D9.3','D9.4','D9.5')
    return False


class NativePolicySession:
    """Exact class accepted only by the original policy-driver integration seam."""
    def __init__(self,pair,services,frozen,*,loop=None,clock=time.monotonic):
        if not _policy_pair_identity(pair) or pair.fixture or pair.state!='prepared':
            raise ContractError('Actual prepared D9.1 policy allocation required')
        self.pair=pair;self.services=services;self.frozen=frozen;self.request=pair.request
        self.active_clock=services.clock;self.clock=clock;self.loop=loop or asyncio.get_running_loop()
        self.backend=SimpleNamespace(recording_only=False)
        self.state='active';self.reset_used=False;self._request_sha=self.request.sha256
        self._clock_wire=digest(self.active_clock.wire);self._frozen_sha=frozen.accepted.receipt_sha256
        if type(pair) is VariantPolicyAllocation:
            from .c3_native import service_configs
            expected=service_configs(self.request,pair.resources,session_id=self.active_clock.session_id,variant_runtime=pair.runtime)
            self._variant_runtime=pair.runtime
            self._variant_resources=digest([asdict(r) for r in pair.resources])
            self._variant_configs=digest(expected)
        self.verify_native_scope()

    def remaining(self):return max(0.,self.active_clock.deadline.end-self.clock())

    def verify_native_scope(self,*,allow_expired=False):
        from .c3_native import service_configs
        request=self.request;request.verify();self.frozen.verify(request)
        if type(self.pair) is VariantPolicyAllocation:
            # Runtime payloads were fully verified before allocation/provision.
            # Bind the exact validated config/resources once; active RPC checks
            # retain their identities without rereading full runtime inventories per call.
            config_matches=(self.pair.runtime is self._variant_runtime
                and digest([asdict(r) for r in self.pair.resources])==self._variant_resources
                and digest(self.services.configs)==self._variant_configs)
        else:config_matches=self.services.configs==service_configs(request,self.pair.resources,session_id=self.active_clock.session_id)
        if (not _policy_pair_identity(self.pair) or self.pair.fixture or self.pair.state!='prepared'
                or request.mode!='policy'
                or request.sha256!=self._request_sha or self.pair.request.sha256!=self._request_sha
                or self.frozen.accepted.receipt_sha256!=self._frozen_sha
                or self.active_clock is not self.services.clock or digest(self.active_clock.wire)!=self._clock_wire
                or self.active_clock.request_sha256!=request.sha256
                or self.active_clock.deadline.end-self.active_clock.started!=1200
                or self.active_clock.started>self.clock() or self.state not in ('active','terminal')
                or len(self.pair.resources)!=2 or any(r.uid.startswith('recording-') for r in self.pair.resources)
                or not config_matches):
            raise ContractError('Authenticated native policy scope/clock/context/frozen program differs')
        if not allow_expired and self.remaining()<=0:raise TimeoutError('Original native policy deadline exhausted')

    def wait(self,coroutine,seconds):
        if seconds<=0:
            coroutine.close();raise TimeoutError('Original native operation deadline exhausted')
        future=asyncio.run_coroutine_threadsafe(coroutine,self.loop)
        try:return future.result(timeout=seconds)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise TimeoutError('Native control transport exceeded original operation deadline') from None

    def call(self,op,**fields):
        from caesrbench.tasks.c3_common.wave1_policy_outer import SimulatorFailure
        terminal=op=='end_episode'
        self.verify_native_scope(allow_expired=terminal)
        if op=='__reset_case':
            if self.reset_used or fields.get('case')!=self.request.case_id:
                raise ContractError('Native final case can initialize exactly once')
            self.reset_used=True
        elif op not in ('configure_observation','observe','step','execute','end_episode','get_time'):
            raise ContractError('Unsupported native policy simulator operation')
        seconds=min(120.,self.remaining()) if not terminal else min(30.,self.request.controls.transfer_seconds)
        message=dict(op=op,session_id=self.active_clock.session_id,
            protocol_version=self.request.context.contract.protocol_version,contract_sha256=self.request.context.contract.digest,**fields)
        try:return self.wait(self.services.control(message,seconds=seconds),seconds)
        except (TimeoutError,OSError) as error:raise SimulatorFailure('Native policy simulator transport failed') from error

    def channels(self,session,frozen,*,command,context):
        from caesrbench.tasks.c3_common.policy_runner import validate_manifest
        self.verify_native_scope()
        selected=validate_manifest(self.frozen.accepted.directory/'artifact',self.request.profile.data['profile'])['command']
        if (session is not self or frozen!=self.frozen or context!=self.request.context.native or tuple(command)!=tuple(selected)):
            raise ContractError('Native policy channel changed accepted command/context')
        return self.call,NativeMailbox(self)


class NativeMailbox:
    """Authenticated operations on the original mailbox in the policy outer role."""
    def __init__(self,session):
        if type(session) is not NativePolicySession:raise ContractError('Exact native policy session required')
        self.session=session;self.command_id=None;self.closed=False

    async def _remote(self,method,seconds,payload=None):
        from caesrbench.tasks.c3_common.transport import encode,decode
        from caesrbench.tasks.c3_common.wave1_policy_outer import PolicyFault,SimulatorFailure
        session=self.session
        command=session.services.runtime.service_command('policy','caesrbench.tasks.c3_common.session',PRIVATE+'/proxy.json')
        split=command['argv'].index('-m')
        config=dict(method=method,seconds=seconds,command_id=self.command_id)
        argv=command['argv'][:split]+['-c',MAILBOX,json.dumps(config)]
        # Env is passed as data to a fixed trusted launcher. Observation arrays
        # travel over stdin, never OS command arguments or a public file path.
        launcher="import json,os,sys; c=json.loads(sys.argv[1]); os.execve(c['argv'][0],c['argv'],c['env'])"
        raw=await session.services.agent.trusted_exec(['/usr/bin/python3','-c',launcher,
            json.dumps(dict(argv=argv,env=command['env']))],data=b'' if payload is None else encode({'payload':payload}),
            timeout=seconds,output_limit=65536)
        value=decode(base64.b64decode(raw.strip(),validate=True))
        if value.get('ok') is not True:
            fault=value.get('fault')
            if not isinstance(fault,dict):raise SimulatorFailure('Native mailbox response incomplete')
            raise PolicyFault(fault['message'],kind=fault['kind'],stderr=fault['stderr'],exit_code=fault['exit_code'])
        observed=value.get('command_id')
        if method=='wait_ready':
            if not isinstance(observed,str) or not observed:raise ContractError('Native policy command UID missing')
            self.command_id=observed
        elif observed!=self.command_id:raise ContractError('Native policy command UID changed')
        return value['value']

    def wait_ready(self,deadline):
        self.session.verify_native_scope()
        seconds=min(60.,deadline-self.session.clock(),self.session.remaining())
        return self.session.wait(self._remote('wait_ready',seconds),seconds)

    def request(self,payload,timeout):
        self.session.verify_native_scope()
        seconds=min(timeout,self.session.remaining())
        if payload.get('op')=='act':seconds=min(10.,seconds)
        elif payload.get('op')=='init':seconds=min(60.,seconds)
        return self.session.wait(self._remote('request',seconds,payload),seconds)

    def close(self):
        if self.closed:return
        self.closed=True
        self.session.verify_native_scope(allow_expired=True)
        seconds=min(30.,self.session.request.controls.cleanup_seconds)
        value=self.session.wait(self._remote('close',seconds),seconds)
        if value.get('closed') is not True:raise ContractError('Native mailbox close unconfirmed')


async def evaluate_native_case(pair,services,adapter,frozen,*,owner_session=None):
    """Run original evaluator concurrently with one isolated public policy bridge."""
    from caesrbench.tasks.c3_common.policy_runner import validate_manifest
    from .c3_modes import _cancel_join
    session=NativePolicySession(pair,services,frozen)
    if owner_session is not None:
        from .c3_native_backend import NativeC3Backend
        if (type(owner_session.backend) is not NativeC3Backend or owner_session.backend.pair is not pair
                or owner_session.request.sha256!=pair.request.sha256 or owner_session.active_clock is not services.clock):
            raise ContractError('Native policy Job/session clock differs')
    manifest=validate_manifest(frozen.accepted.directory/'artifact',pair.request.profile.data['profile'])
    evaluator=adapter.make_evaluator(frozen,session.channels)
    # Submission was installed before activation and never copied to simulator.
    guest=asyncio.create_task(services.agent.execute(['python3','/public/policy_bridge.py',
        '--command',json.dumps(manifest['command'])],session.remaining()))
    driver=asyncio.create_task(asyncio.to_thread(lambda:asyncio.run(evaluator(session,frozen))))
    try:
        report=await asyncio.wait_for(asyncio.shield(driver),session.remaining()+pair.request.controls.transfer_seconds)
        if session.remaining()<=0:
            proof=getattr(session,'_policy_timeout_terminal',None)
            if (proof is None or report is not proof[0] or digest(report)!=proof[1]
                    or proof[2]!=session.active_clock.clock_id or session.clock()>=proof[3]
                    or session.state!='terminal'):
                raise TimeoutError('Late native policy result lacks stopped original timeout terminal')
        # The original driver closes its mailbox in finally. Require the actual
        # sandbox process-tree cleanup before accepting its native case report.
        result=await asyncio.wait_for(asyncio.shield(guest),pair.request.controls.cleanup_seconds)
        if result.get('cleanup_confirmed') is not True:
            raise ContractError('Native isolated policy process cleanup unknown')
        if (report.get('schema')!='c3-wave1-policy-case-v1' or report.get('case')!=pair.request.case_id
                or report.get('harbor_case_clock',{}).get('clock_id')!=services.clock.clock_id
                or not isinstance(report.get('terminal'),dict) or 'score' not in report['terminal']):
            raise ContractError('Original native policy case report identity differs')
        session.verify_native_scope(allow_expired=True)
        if owner_session is not None and session.state=='terminal':
            owner_session._policy_timeout_terminal=session._policy_timeout_terminal
            owner_session.state='terminal'
        return dict(report=report,clock=services.clock.wire,guest=result,
            accepted_receipt_sha256=frozen.accepted.receipt_sha256,native_freeze_sha256=frozen.native_receipt.sha256)
    finally:
        await _cancel_join((guest,driver),pair.request.controls.cleanup_seconds)
