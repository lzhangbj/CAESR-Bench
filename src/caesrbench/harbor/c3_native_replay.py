"""One D8.1 native replay under the original explicit 1200-second clock.

Uses the actual task replay helper in the owned simulator. No controller-side
physics, renderer, candidate code, recording backend, or allocation fallback.
"""
from __future__ import annotations
import asyncio
import json
import math
import time
import uuid
from pathlib import Path

from .budgets import Deadline
from .c3_pair_run import REMOTE_RUN, PRIVATE
from .c3_session import C3ActiveClock
from .schema import ContractError, canonical_bytes

SAMPLE = "import json,time;print(json.dumps({'remote_monotonic':time.monotonic()}))"
REPLAY = r'''
import hashlib,json,math,pathlib,signal,sys,time
from caesrbench.tasks.c3_common.effective_contract import ExplicitContractContext
from caesrbench.tasks.c3_common.wave1_replay import replay_frozen
c=json.loads(sys.argv[1]);end=c['remote_deadline'];remaining=end-time.monotonic()
if not math.isfinite(remaining) or not 0<remaining<=1200:raise TimeoutError('Original replay clock expired')
def expired(*unused):raise TimeoutError('Original replay deadline exhausted')
signal.signal(signal.SIGALRM,expired);signal.setitimer(signal.ITIMER_REAL,remaining)
context=ExplicitContractContext.from_dict(c['effective_contract'])
contract=context.resolve(c['profile'])
if contract.task_id!='D8.1' or contract.final_evaluation_seconds!=1200:
 raise ValueError('Explicit D8.1 replay contract required')
root=pathlib.Path(c['submission']);freeze=root/'freeze.json'
if hashlib.sha256(freeze.read_bytes()).hexdigest()!=c['native_freeze_sha256']:raise ValueError('Native freeze receipt drift')
# D8.1 is exactly one original replay. No reset/renderer/candidate program.
report=replay_frozen(root,c['profile'],twice=False,context=context)
if time.monotonic()>=end:raise TimeoutError('Replay completed after original deadline')
output=pathlib.Path(c['output']);raw=json.dumps(report,sort_keys=True,allow_nan=False).encode()+b'\n'
if len(raw)>4*1024**2:raise ValueError('Original replay report exceeds transfer bound')
with output.open('xb') as f:f.write(raw)
print(json.dumps({'completed':True,'clock_id':c['clock_id'],'report_sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw)}))
'''


# A separate command preserves the legacy D8.1 one-replay wire unchanged.
VARIANT_REPLAY=REPLAY.replace("contract.task_id!='D8.1'", "contract.task_id!=c['task_id'] or c['task_id'] not in ('D8.2','D8.3','D8.4','D8.5') or c['twice'] is not True").replace(
    "twice=False,context=context", "twice=True,context=context").replace(
    "# D8.1 is exactly one original replay. No reset/renderer/candidate program.",
    "# Both original replays share this one deadline; no renderer/candidate program.")


def calibrated_replay_deadline(active_clock, sample, *, received_monotonic):
    if (not isinstance(active_clock,C3ActiveClock)
            or active_clock.deadline.end-active_clock.started!=1200
            or not isinstance(sample,dict) or set(sample)!={'remote_monotonic'}
            or any(type(x) not in (int,float) or not math.isfinite(x)
                   for x in (sample['remote_monotonic'],received_monotonic))):
        raise ContractError('Exact original replay clock and trusted monotonic sample required')
    remaining=active_clock.deadline.end-received_monotonic
    if received_monotonic<active_clock.started or not 0<remaining<=1200:
        raise ContractError('Expired original replay clock')
    return sample['remote_monotonic']+remaining


async def stage_native_replay(allocation,frozen,*,clock=time.monotonic):
    request=allocation.request
    if request.mode!='replay' or allocation.state!='prepared':raise ContractError('Prepared native replay role required')
    frozen.verify(request);sandbox=allocation.sandboxes['replay']
    # Frozen bytes are staged before the activity clock; the original renderer-free
    # World construction and every action remain inside the single replay clock.
    remaining=allocation.setup_deadline-clock()
    if remaining<=0:raise TimeoutError('Original replay setup deadline exhausted')
    async with asyncio.timeout(remaining):
        await sandbox.trusted_exec(['/usr/bin/python3','-c',
            "import pathlib;p=pathlib.Path('/workspace/session/c3-private/tmp');"
            "assert not p.is_symlink();p.mkdir(exist_ok=True)"],timeout=min(30,remaining))
        await sandbox.put_directory(frozen.native_directory,PRIVATE+'/frozen',
            max_bytes=request.controls.transfer.max_bytes,exclude_python_cache=False)
    path=allocation.directory/'frozen-staged.json'
    if path.exists():raise ContractError('Native replay staging cannot repeat')
    path.write_bytes(canonical_bytes(dict(request_sha256=request.sha256,native_freeze_sha256=frozen.native_receipt.sha256))+b'\n')


async def run_native_replay(allocation, runtime, adapter, frozen, *, clock=time.monotonic, wall_clock=time.time, active_clock=None, already_staged=False):
    """Callable only after fresh replay allocation/provisioning and release gate."""
    request=allocation.request
    variant=request.binding.task_id!='D8.1'
    count=1
    if variant:
        from .c3_pair_transport import VariantReplayAllocation,_variant_allocation_request
        if type(allocation) is not VariantReplayAllocation or allocation.runtime is not runtime:
            raise ContractError('Exact owned variant replay allocation required')
        count=_variant_allocation_request(request,runtime,'replay')['replay_count']
        if count!=2:raise ContractError('Original remaining D8 tasks require two replays')
    if (request.mode!='replay' or allocation.state!='prepared'
            or tuple(allocation.sandboxes)!=('replay',) or len(allocation.resources)!=1):
        raise ContractError('Prepared fresh D8.1 replay allocation required')
    adapter._same_request(request)
    if request.input_plans!=adapter.input_plans('replay',frozen):raise ContractError('Exact D8 replay projection required')
    original=frozen.verify(request)
    sandbox=allocation.sandboxes['replay']
    if not already_staged:await stage_native_replay(allocation,frozen,clock=clock)
    staged=json.loads((allocation.directory/'frozen-staged.json').read_bytes())
    if staged!=dict(request_sha256=request.sha256,native_freeze_sha256=frozen.native_receipt.sha256):
        raise ContractError('Native replay staged frozen bytes differ')
    started=clock();issued=wall_clock()
    if active_clock is None:
        if already_staged:raise ContractError('Pre-staged Job replay requires its owner-issued clock')
        active_clock=C3ActiveClock(uuid.uuid4().hex,request.sha256,uuid.uuid4().hex,
            started,Deadline(started+1200),issued,issued+1200)
    if (type(active_clock) is not C3ActiveClock or active_clock.request_sha256!=request.sha256
            or active_clock.started>started or active_clock.deadline.end-active_clock.started!=1200
            or active_clock.deadline.end<=started):raise ContractError('Native replay requires unchanged owner clock')
    active=active_clock
    (allocation.directory/'active-clock.json').write_bytes(canonical_bytes(active.wire)+b'\n')
    sample=json.loads(await sandbox.trusted_exec(['/usr/bin/python3','-c',SAMPLE],timeout=min(30,active.deadline.end-clock())))
    end=calibrated_replay_deadline(active,sample,received_monotonic=clock())
    config=dict(profile=request.profile.data['profile'],effective_contract=request.context.contract.public(),
        native_freeze_sha256=frozen.native_receipt.sha256,submission=PRIVATE+'/frozen',
        output=PRIVATE+'/replay.json',remote_deadline=end,clock_id=active.clock_id)
    if variant:config.update(task_id=request.binding.task_id,twice=True)
    command=runtime.service_command('replay','caesrbench.tasks.c3_common.session',PRIVATE+'/unused.json')
    split=command['argv'].index('-m')
    command['argv']=command['argv'][:split]+['-c',VARIANT_REPLAY if variant else REPLAY,json.dumps(config)]
    command['env']['MUJOCO_GL']='disable'
    remaining=active.deadline.end-clock()
    if remaining<=0:raise TimeoutError('Replay clock exhausted before original helper')
    command['timeout']=remaining
    async with asyncio.timeout(remaining):
        result=json.loads(await sandbox.trusted_exec(['/usr/bin/python3','-c',REMOTE_RUN,json.dumps(command)],
            timeout=remaining,output_limit=65536))
    if result.get('completed') is not True or result.get('clock_id')!=active.clock_id:
        raise ContractError('Replay helper completion identity differs')
    import hashlib
    outputs=allocation.directory/'outputs';outputs.mkdir()
    async with asyncio.timeout(request.controls.transfer_seconds):
        await sandbox.get_file(PRIVATE+'/replay.json',outputs/'replay.json',max_bytes=4*1024**2,
            timeout=request.controls.transfer_seconds)
    raw=(outputs/'replay.json').read_bytes();report=json.loads(raw)
    if hashlib.sha256(raw).hexdigest()!=result.get('report_sha256') or len(raw)!=result.get('bytes'):
        raise ContractError('Collected replay report differs from original helper')
    if (report.get('schema_version')!='c3-wave1-replay-v1' or report.get('task_id')!=request.binding.task_id
            or report.get('profile')!=request.profile.data['profile'] or report.get('renderer','missing') is not None
            or report.get('frozen')!={'files':original['files'],'rows':original['rows']}
            or count==1 and 'replay_bit_identical' in report
            or count==2 and type(report.get('replay_bit_identical')) is not bool):
        raise ContractError('Original D8.1 one-replay report identity/count differs')
    frozen.verify(request)
    return dict(clock=active.wire,remote_clock_sample=sample,remote_deadline=end,
                report=report,report_sha256=result['report_sha256'],replay_count=count)
