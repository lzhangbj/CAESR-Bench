"""Explicit-submit lifecycle for the offline native D3 development sandbox."""
import asyncio
import json
from pathlib import Path
import time
import uuid
from caesrbench.runtime.d1_1_development import run_development as shared_development
from caesrbench.runtime.d3_construction_submission import inspect_snapshot


async def run_development(backend, agent, *, archive, **kwargs):
    archive=Path(archive);archive.mkdir(parents=True,exist_ok=True)
    spec=getattr(backend,'_construction_spec',None)
    budget=getattr(backend,'_construction_allocation',None)
    if spec is None or budget is None or budget.role!='development':raise ValueError('Prepared native development stage required')
    public=Path(backend._construction_public)
    if json.loads((public/'budget.json').read_text())['stages']['development']!=budget.disclosure():
        raise ValueError('Published and enforced development budgets differ')
    async def native_check(deadline):
        result=await backend.execute(['python3','-c',
            "import sys; sys.path.insert(0,'/public/interface'); from caesrbench.domains.construction_tool import main; main()",
            'validate','--public','/public','--submission','/work/submission',
            '--timeout',str(min(120.,max(.001,deadline-time.monotonic()-1)))],max(0,deadline-time.monotonic()))
        if result.get('exit_code')==3 or result.get('cleanup_confirmed') is not True:
            raise RuntimeError('Native preflight infrastructure/cleanup failure: '+
                               (result.get('stdout','')+result.get('stderr',''))[-6000:])
        if result.get('exit_code')!=0:
            raise ValueError('Public native validation rejected submission: '+
                             (result.get('stdout','')+result.get('stderr',''))[-6000:])
        import hashlib
        checked=json.loads(result['stdout'])['native_audit']['package']
        payload=dict(profile=spec['profile'],files={k:v['sha256'] for k,v in checked['files'].items()},total_bytes=checked['bytes'])
        return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    async def checkpoint(deadline):
        checked=await native_check(deadline)
        path=archive/('checkpoint-'+uuid.uuid4().hex)
        await asyncio.wait_for(backend.collect_directory(path,source='submission',freeze=False,
            compressed=True,validate_submission=True),max(0,deadline-time.monotonic()))
        snapshot=inspect_snapshot(path,spec)
        if snapshot['digest']!=checked:raise ValueError('Submission changed after native preflight; checkpoint rejected')
        return dict(snapshot,path=str(path.resolve()))
    async def submit(deadline):
        checked=await native_check(deadline)
        receipt=await backend.accept_submission(max(0,deadline-time.monotonic()),expected_digest=checked)
        if receipt['digest']!=checked:raise ValueError('Submission changed after native preflight; accepted snapshot rejected')
        bundle=json.loads((backend.directory/'public-bundle.json').read_text())
        receipt.update(task_id=spec['task_id'],profile=spec['profile'],public_inventory_sha256=bundle['inventory_sha256'])
        (archive/('receipt-'+receipt['id']+'.json')).write_text(json.dumps(receipt,indent=2)+'\n')
        return receipt
    async def transfer(receipt):
        path=archive/('accepted-'+receipt['id']);await backend.transfer_submission(receipt,path)
        actual=inspect_snapshot(path,spec)
        if actual['digest']!=receipt['digest']:raise RuntimeError('Accepted native bytes changed in transfer')
        from caesrbench.domains.construction_artifact import inspect_package
        native_receipt,_=inspect_package(path,spec)
        from caesrbench.runtime.d3_construction_submission import bind_receipt
        bound=bind_receipt(native_receipt,backend._construction_binding,acceptance=receipt)
        return dict(actual,path=str(path.resolve()),native_receipt=bound)
    return await shared_development(backend,agent,allocation=budget,checkpoint=checkpoint,submit=submit,
        transfer_submission=transfer,network='offline',
        resource_notes='Resources and stage budgets are in /public/budget.json. Previews and tools consume the active deadline.',
        task_description='Construct the native 3D/4D asset specified in /public/TASK.md. Submit exactly scene.blend, mapping.json, summary.md.',**kwargs)
