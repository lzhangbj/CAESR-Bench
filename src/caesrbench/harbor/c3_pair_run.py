"""One D7.1 native pair: sealed runtime, fixed read-only SDK probe, then finish.

No model/provider/candidate program is selected here. An independent supervisor
owns launch authorization and final Pod/Workload reconciliation. C3 recording
jobs and their qualification gates remain unchanged.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
from pathlib import Path
import tempfile
import time
import uuid

from .budgets import Deadline
from .c3_native import activation_request, preparation_request, service_configs
from .c3_pair_transport import D71PairAllocation, ROLES
from .c3_session import C3ActiveClock
from .c3_readiness import READ
from .schema import ContractError, canonical_bytes

PRIVATE='/workspace/session/c3-private'
SCRIPT='''import os,sys,json
sys.path.insert(0,'/public')
assert not os.path.exists('/workspace/session/c3-private'), 'private service tree exposed'
try:
 fd=os.open('/public/TASK.md',os.O_WRONLY|os.O_APPEND)
except OSError:
 pass
else:
 os.close(fd);raise RuntimeError('public mount writable')
from c3_client import Client
c=Client()
print('HARBOR_C3_TIME='+json.dumps(c.get_time(),sort_keys=True))
r=c.observe(include_images=False)
print('HARBOR_C3_OBSERVE='+json.dumps({'ok':r.get('ok'),'protocol_version':r.get('protocol_version'),'contract_sha256':r.get('contract_sha256')},sort_keys=True))
'''

def read_only_probe_script(task_id):
    # D7.5's original SDK requires image-bearing observe; never substitute a
    # forbidden image-suppression option merely to reuse the .1 diagnostic.
    if task_id=='D7.5':return SCRIPT.replace('c.observe(include_images=False)','c.observe()')
    return SCRIPT


REMOTE_RUN='''import json,os,subprocess,sys
c=json.loads(sys.argv[1]);env={k:os.environ[k] for k in ('PATH','NVIDIA_VISIBLE_DEVICES','CUDA_VISIBLE_DEVICES','NVIDIA_DRIVER_CAPABILITIES') if k in os.environ};env.update(c['env'])
r=subprocess.run(c['argv'],env=env,stdin=subprocess.DEVNULL,capture_output=True,timeout=c['timeout'])
sys.stdout.buffer.write(r.stdout);sys.stderr.buffer.write(r.stderr);raise SystemExit(r.returncode)
'''
START='''import json,os,pathlib,subprocess,sys
c=json.loads(sys.argv[1]);root=pathlib.Path('/workspace/session/c3-private');(root/'tmp').mkdir(exist_ok=True)
env={k:os.environ[k] for k in ('PATH','NVIDIA_VISIBLE_DEVICES','CUDA_VISIBLE_DEVICES','NVIDIA_DRIVER_CAPABILITIES') if k in os.environ};env.update(c['env'])
log=open(root/(c['label']+'.log'),'ab',buffering=0)
p=subprocess.Popen(c['argv'],env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
fields=pathlib.Path('/proc',str(p.pid),'stat').read_text().rpartition(')')[2].split()
print(json.dumps({'pid':p.pid,'start':int(fields[19]),'label':c['label']}))
'''
STOP='''import json,os,pathlib,signal,sys,time
v=json.loads(sys.argv[1]);pid=v['pid'];p=pathlib.Path('/proc',str(pid),'stat')
end=time.monotonic()+10;term=time.monotonic()+2
while p.exists():
 f=p.read_text().rpartition(')')[2].split()
 if int(f[19])!=v['start']:raise RuntimeError('Service process identity changed')
 if f[0]=='Z':break
 if os.getpgid(pid)!=pid:raise RuntimeError('Service process group changed')
 os.killpg(pid,signal.SIGTERM if time.monotonic()<term else signal.SIGKILL)
 if time.monotonic()>=end:raise TimeoutError('Service did not stop')
 time.sleep(.05)
print(json.dumps({'stopped':True,'pid':pid,'start':v['start']}))
'''
CONTROL='''import base64,json,sys
from caesrbench.tasks.c3_common.session import TLSClient
from caesrbench.tasks.c3_common.transport import encode
c=TLSClient(json.load(open('/workspace/session/c3-private/control.json')))
try:print(base64.b64encode(encode(c.call(json.loads(sys.argv[1])))).decode())
finally:c.close()
'''


def _save(path,value):
    Path(path).write_bytes(canonical_bytes(value)+b'\n')


class D71Services:
    def __init__(self,pair,runtime,*,session_id=None):
        self.pair,self.runtime=pair,runtime
        self.session_id=uuid.uuid4().hex if session_id is None else session_id
        self.roles=tuple(pair.request.stage_ids)
        self.runtime_role=getattr(pair,'runtime_role',lambda role:role)
        self.agent=pair.sandboxes[self.roles[0]];self.simulator=pair.sandboxes[self.roles[1]]
        from .c3_native import TASK_SERVICES
        self.configs=service_configs(pair.request,pair.resources,session_id=self.session_id,
            **({'variant_runtime':runtime} if pair.request.binding.task_id in TASK_SERVICES else {}))
        self.processes={};self.clock=None;self.activation=None;self.terminal=None

    async def config(self,sandbox,value,name):
        # Reuse the original no-follow atomic private-config publication.
        from caesrbench.tasks.c3_common.session import PairedSession
        await PairedSession._config(self,sandbox,value,PRIVATE+'/'+name)

    async def read(self,sandbox,name,seconds,limit=65536,*,json_value=True,process=None):
        argv=['/usr/bin/python3','-c',READ,PRIVATE+'/'+name,str(seconds),str(limit)]
        if process is not None:argv.append(json.dumps(process))
        raw=await sandbox.trusted_exec(argv,timeout=seconds+1,output_limit=1024**2 if process else limit)
        if process is not None:
            result=json.loads(raw)
            if result.get('status')=='service_exited':
                # Keep the original remote traceback and renderer evidence separate
                # from the controller's early-exit classification. Never retry.
                log=result.get('evidence',{}).get(process['label']+'.log',{})
                tail=base64.b64decode(log.get('data',''),validate=True).decode(errors='replace')
                try:_save(self.pair.directory/(process['label']+'-readiness-failure.json'),result)
                except OSError:
                    # Evidence storage failure must not replace the original
                    # remote failure/traceback in the propagated error.
                    pass
                raise RuntimeError('Original '+process['label']+' exited before readiness ('+
                    result['reason']+'); original bounded service log follows:\n'+tail)
            if result.get('status')!='ready':raise ContractError('Unknown service readiness result')
            raw=base64.b64decode(result['value']['data'],validate=True).decode()
        return json.loads(raw) if json_value else raw

    async def await_startup(self,process,spec):
        """Restore original await_ready limits without renewing pair setup."""
        from caesrbench.tasks.c3_common.startup_contract import StartupError
        from .c3_startup_readiness import STARTUP_READ
        issued=time.monotonic()
        cap=spec.scene+spec.first_render+spec.subsequent_render+spec.initial_observation+30
        ready_end=min(self.pair.setup_deadline,issued+cap)
        # Only bounded failure/transport handling may use the original grace.
        # Neither serialization nor delayed entry can renew these absolute ends.
        watchdog_end=min(self.pair.setup_deadline,issued+cap+5)
        if ready_end<=issued:
            raise StartupError('Total startup deadline exceeded',category='startup_timeout')
        expected=spec.to_dict()
        if self.pair.request.binding.task_id.startswith('D9.'):
            expected['representative_case']=self.pair.request.case_id
        argv=['/usr/bin/python3','-c',STARTUP_READ,PRIVATE+'/ready','0','65536',
              json.dumps(process),json.dumps(expected)]
        def preserve(value):
            try:
                _save(self.pair.directory/'startup-readiness.json',value)
                return True
            except Exception:
                # Capture failure cannot replace timeout/cancellation/original failure.
                return False
        try:
            async with asyncio.timeout_at(watchdog_end):
                now=time.monotonic()
                seconds=ready_end-now
                timeout=watchdog_end-now
                if min(seconds,timeout)<=0:
                    raise StartupError('Total startup deadline exceeded',category='startup_timeout')
                argv[4]=str(seconds)
                raw=await self.simulator.trusted_exec(argv,timeout=timeout,output_limit=1024**2)
                returned=time.monotonic()
        except TimeoutError as exc:
            report=dict(status='failed',category='startup_timeout',error='Service startup deadline exceeded')
            preserve(dict(status='startup_failed',report=report,identity=process))
            raise StartupError(report['error'],category=report['category']) from exc
        except BaseException as exc:
            preserve(dict(status='readiness_interrupted',error_type=type(exc).__name__,identity=process))
            raise
        result=json.loads(raw)
        retained=preserve(result)
        if result.get('status')=='service_exited':
            log=result.get('evidence',{}).get(process['label']+'.log',{})
            tail=base64.b64decode(log.get('data',''),validate=True).decode(errors='replace')
            raise RuntimeError('Original '+process['label']+' exited before readiness ('+
                result['reason']+'); original bounded service log follows:\n'+tail)
        report=result.get('report')
        if result.get('status')=='startup_failed' and type(report) is dict:
            raise StartupError(report.get('error','Preflight failed'),
                category=report.get('category','implementation'),stage=report.get('stage'))
        if (result.get('status')!='startup_passed' or type(report) is not dict
                or report.get('status')!='passed' or report.get('config')!=expected
                or result.get('identity')!=process):
            raise ContractError('Unknown original startup readiness result')
        if returned>=ready_end or time.monotonic()>=self.pair.setup_deadline:
            raise StartupError('Service startup deadline exceeded',category='startup_timeout')
        if not retained:raise ContractError('Original startup report could not be retained')
        return report

    async def start(self,role,label):
        command=self.runtime.service_command(self.runtime_role(role),'caesrbench.tasks.c3_common.session',PRIVATE+'/'+label+'.json')
        sandbox=self.pair.sandboxes[role]
        result=json.loads(await sandbox.trusted_exec(['/usr/bin/python3','-c',START,
            json.dumps(dict(command,label=label))],timeout=30))
        if (type(result.get('pid')) is not int or type(result.get('start')) is not int
                or result['pid']<=1 or result['start']<=0):raise ContractError('Service process identity missing')
        self.processes[label]=result
        return result

    async def control(self,message,*,seconds=120):
        # Controller operations use the simulator-local client. TLS credentials
        # remain outside both guest and controller artifacts.
        command=self.runtime.service_command(self.runtime_role(self.roles[1]),'caesrbench.tasks.c3_common.session',PRIVATE+'/server.json')
        split=command['argv'].index('-m')
        command['argv']=command['argv'][:split]+['-c',CONTROL,json.dumps(dict(message,request_id=message.get('request_id',uuid.uuid4().hex)))]
        command['timeout']=seconds
        raw=await self.simulator.trusted_exec(['/usr/bin/python3','-c',REMOTE_RUN,json.dumps(command)],
            timeout=seconds+1,output_limit=32*1024**2)
        from caesrbench.tasks.c3_common.transport import decode
        return decode(base64.b64decode(raw.strip(),validate=True))

    async def prepare(self):
        from caesrbench.tasks.c3_common.session import _certificates
        request=self.pair.request
        with tempfile.TemporaryDirectory(prefix='.tls-',dir=self.pair.directory) as tmp:
            root=Path(tmp);certs=root/'certs';_certificates(certs)
            for role,names in [(self.roles[0],('ca.crt','client.crt','client.key')),
                    (self.roles[1],('ca.crt','server.crt','server.key','client.crt','client.key'))]:
                if request.mode=='policy' and role==self.roles[0]:continue
                selected=root/role;selected.mkdir()
                for name in names:
                    target=selected/name;target.write_bytes((certs/name).read_bytes());target.chmod(0o600)
                sandbox=self.pair.sandboxes[role]
                await sandbox.put_directory(selected,PRIVATE+'/tls',max_bytes=65536)
                await sandbox.trusted_exec(['/usr/bin/python3','-c',
                    "import pathlib;p=pathlib.Path('/workspace/session/c3-private/tls');p.chmod(0o700);[f.chmod(0o600) for f in p.iterdir()]"])
        server=dict(profile=request.profile.data['profile'],task_id=request.binding.task_id,session_id=self.session_id,
            seconds=request.active_seconds,stage='evaluation' if request.mode=='policy' else 'development',tls_dir=PRIVATE+'/tls',ready=PRIVATE+'/ready',
            report=PRIVATE+'/world-result.json',renderer='blender',startup_probe_id=uuid.uuid4().hex,
            harbor=self.configs['simulator'],**self.runtime.blender_config())
        if request.binding.task_id.startswith('D9.'):
            from caesrbench.tasks.c3_common.startup_contract import startup_spec
            server['startup']=startup_spec(request.profile.data['profile'],request.binding.task_id).to_dict()
            server['startup']['representative_case']=request.case_id
        await self.config(self.simulator,server,'server.json')
        await self.config(self.simulator,dict(host='127.0.0.1',port=9443,tls_dir=PRIVATE+'/tls',session_id=self.session_id),'control.json')
        server_process=await self.start(self.roles[1],'server')
        remaining=self.pair.setup_deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('Original setup deadline exhausted')
        from caesrbench.tasks.c3_common.startup_contract import startup_required, startup_spec
        if startup_required(request.binding.task_id):
            spec=startup_spec(request.profile.data['profile'],request.binding.task_id)
            await self.await_startup(server_process,spec)
        else:
            await self.read(self.simulator,'ready',remaining,json_value=False,process=server_process)
        original=dict(session_id=self.session_id,protocol_version=request.context.contract.protocol_version,
                      contract_sha256=request.context.contract.digest)
        # The original service requires the ready initial observation to cross
        # its real TLS channel before activation. Never bypass that gate.
        observation=await self.control(dict(original,op='observe',request_id=server['startup_probe_id']),
            seconds=min(120,self.pair.setup_deadline-time.monotonic()))
        if observation.get('ok') is not True or 'observation' not in observation:
            raise ContractError('Original preactivation observation transport failed')
        if request.mode=='policy':
            # A final candidate can use only the public policy bridge/mailbox.
            # No development RPC proxy or simulator credentials enter its role.
            _save(self.pair.directory/'service-prepared.json',dict(session_id=self.session_id,
                preactivation_transport_verified=True,processes=self.processes,active_clock_started=False,
                policy_channel='isolated-mailbox',candidate_simulator_credentials=False))
            return
        pod=await self.simulator._api(self.simulator.api.pods+'/'+self.simulator.name)
        host=pod.get('status',{}).get('podIP')
        if not host:raise ContractError('Owned simulator IP unavailable')
        proxy=dict(host=host,port=9443,tls_dir=PRIVATE+'/tls',session_id=self.session_id,seconds=request.active_seconds,
            rpc_dir='/workspace/session/work/c3_rpc',report=PRIVATE+'/proxy-result.json',harbor=self.configs['agent'])
        await self.config(self.agent,proxy,'proxy.json')
        result=await self.start(self.roles[0],'proxy');self.agent.c3_required_service_pid=result['pid']
        remaining=self.pair.setup_deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('Original setup deadline exhausted')
        await self.read(self.agent,'harbor-ready.json',min(30,remaining),process=result)
        _save(self.pair.directory/'service-prepared.json',dict(session_id=self.session_id,
            preactivation_transport_verified=True,processes=self.processes,active_clock_started=False,
            credentials_in_controller_artifacts=False))

    async def activate(self,*,active_clock=None):
        if self.clock is not None:raise ContractError('Native pair activity cannot restart')
        started=time.monotonic();issued=time.time();seconds=self.pair.request.active_seconds
        if active_clock is None:
            active_clock=C3ActiveClock(self.session_id,self.pair.request.sha256,uuid.uuid4().hex,
                started,Deadline(started+seconds),issued,issued+seconds)
        if (type(active_clock) is not C3ActiveClock or active_clock.session_id!=self.session_id
                or active_clock.request_sha256!=self.pair.request.sha256 or active_clock.started>started
                or active_clock.deadline.end-active_clock.started!=seconds or active_clock.deadline.end<=started):
            raise ContractError('Native services require the unchanged owner-issued clock')
        self.clock=active_clock
        response=await self.control(preparation_request(self.configs['simulator']))
        if response.get('ok') is not True:raise ContractError('Simulator clock preparation failed')
        message=activation_request(self.clock,response.get('sample'),received_monotonic=time.monotonic(),
                                   service_config=self.configs['simulator'])
        simulator=await self.control(message)
        if self.pair.request.mode=='policy':
            if (simulator.get('ok') is not True or simulator.get('clock_id')!=self.clock.clock_id
                    or simulator.get('session_id')!=self.session_id or simulator.get('role')!='simulator'
                    or simulator.get('contract_sha256')!=self.pair.request.context.contract.digest
                    or not 0<simulator.get('remaining_seconds',0)<=seconds):
                raise ContractError('Native policy simulator did not acknowledge original activation')
            self.activation=dict(clock=self.clock.wire,simulator=simulator,policy_channel='isolated-mailbox')
            _save(self.pair.directory/'activation.json',self.activation)
            return self.activation
        sample=await self.read(self.agent,'harbor-ready.json',10)
        message=activation_request(self.clock,sample,received_monotonic=time.monotonic(),service_config=self.configs['agent'])
        await self.config(self.agent,message,'harbor-activate.json')
        agent=await self.read(self.agent,'harbor-activated.json',10)
        for role,result in [('agent',agent),('simulator',simulator)]:
            if (result.get('ok') is not True or result.get('clock_id')!=self.clock.clock_id
                    or result.get('session_id')!=self.session_id or result.get('role')!=role
                    or result.get('contract_sha256')!=self.pair.request.context.contract.digest
                    or not 0<result.get('remaining_seconds',0)<=seconds):
                raise ContractError('Native role did not acknowledge the original activation')
        self.activation=dict(clock=self.clock.wire,agent=agent,simulator=simulator)
        _save(self.pair.directory/'activation.json',self.activation)
        return self.activation

    async def probe_and_finish(self):
        if self.clock is None:raise ContractError('Native probe needs original activation')
        remaining=self.clock.deadline.remaining(now=time.monotonic())
        if remaining<=0:raise TimeoutError('Original activity deadline exhausted')
        result=await self.agent.execute(['python3','-c',SCRIPT],min(120,remaining))
        if result.get('exit_code')!=0 or result.get('cleanup_confirmed') is not True:
            raise ContractError('Native read-only SDK probe or guest cleanup failed')
        observed={}
        for line in result.get('stdout','').splitlines():
            for name in ('TIME','OBSERVE'):
                prefix='HARBOR_C3_'+name+'='
                if line.startswith(prefix):
                    if name in observed:raise ContractError('Duplicate SDK diagnostic output')
                    observed[name]=json.loads(line[len(prefix):])
        if set(observed)!={'TIME','OBSERVE'} or any(
                value.get('ok') is not True or value.get('protocol_version')!='harbor-c3-runtime-v1'
                or value.get('contract_sha256')!=self.pair.request.context.contract.digest for value in observed.values()):
            raise ContractError('SDK native contract/get_time handshake differs')
        remaining=observed['TIME'].get('remaining_seconds')
        if (type(remaining) not in (int,float) or not math.isfinite(remaining)
                or not 0<remaining<=3600 or observed['TIME'].get('control_ticks')!=0):
            raise ContractError('SDK original deadline or zero-action proof differs')
        stopped=json.loads(await self.agent.trusted_exec(['/usr/bin/python3','-c',STOP,
            json.dumps(self.processes['proxy'])],timeout=12))
        if stopped.get('stopped') is not True:raise ContractError('Native proxy stop unconfirmed')
        self.agent.c3_required_service_pid=None
        req=dict(op='__terminate',reason='finish',session_id=self.session_id,
                 protocol_version=self.pair.request.context.contract.protocol_version,
                 contract_sha256=self.pair.request.context.contract.digest)
        terminal=await self.control(req)
        if terminal.get('ok') is not True or not isinstance(terminal.get('terminal'),dict):
            raise ContractError('Original native terminal unavailable')
        self.terminal=terminal['terminal']
        _save(self.pair.directory/'sdk-probe.json',dict(script_sha256=hashlib.sha256(SCRIPT.encode()).hexdigest(),
            result=result,observed=observed,proxy_stop=stopped,terminal=terminal))
        return terminal

    async def collect(self):
        outputs=self.pair.directory/'outputs';outputs.mkdir()
        limits={'world-result.json':1024**2,'world-audit.json':1024**3,
                'world-diagnostics.json':4*1024**2,'world-timing.json':65536}
        records={}
        async with asyncio.timeout(self.pair.request.controls.transfer_seconds):
            for name,limit in limits.items():
                target=outputs/name
                await self.simulator.get_file(PRIVATE+'/'+name,target,max_bytes=limit)
                h=hashlib.sha256()
                with target.open('rb') as stream:
                    while block:=stream.read(1024**2):h.update(block)
                records[name]=dict(path=str(target),sha256=h.hexdigest(),bytes=target.stat().st_size)
        result=json.loads((outputs/'world-result.json').read_bytes())
        expected=dict(task_id='D7.1',profile=self.pair.request.profile.data['profile'],mode='online',
                      control_ticks=0,valid=True,termination_reason='finish')
        if any(result.get(k)!=v for k,v in expected.items()) or self.terminal!=result:
            raise ContractError('Native reports differ from the exact zero-action finish terminal')
        return records


async def run_native_pair(request,runtime,directory,launch_check):
    pair=D71PairAllocation(request,directory,launch_check=launch_check,runtime=runtime)
    outputs=None;services=None
    try:
        await pair.allocate()
        await pair.provision()
        services=D71Services(pair,runtime)
        remaining=pair.setup_deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('Original pair setup deadline exhausted')
        async with asyncio.timeout(remaining):await services.prepare()
        await pair.authorize()
        await services.activate()
        await services.probe_and_finish()
        outputs=await services.collect()
    finally:
        await pair.close()
    return dict(schema='harbor-d71-native-pending-v1',task_id='D7.1',case_id='live_episode',
        request_sha256=request.sha256,context_sha256=request.context.sha256,
        native_runtime_manifest_sha256=runtime.manifest_sha256,outputs=outputs,
        active_clock=services.clock.wire,local_cleanup=pair.cleanup,
        independent_cleanup_required=True,primary_score=None,qualification_passed=False,
        model_calls=0,automatic_retries=0,script_sha256=hashlib.sha256(SCRIPT.encode()).hexdigest())
