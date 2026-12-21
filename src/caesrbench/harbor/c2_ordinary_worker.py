"""Standalone ordinary-C2 extension of the unchanged shared command worker.

All paths/configuration are trusted controller inputs. Original cancellation,
gVisor command ownership and assigned-GPU cleanup remain in session_worker.
"""
import importlib.util
import json
import os
from pathlib import Path
import stat
import threading
import time

BASE=Path('/workspace/session')
RUNTIME=Path('/runtime')
SCHEMA='harbor-c2-ordinary-inputs-v1'
D4_SCHEMA='harbor-c2-ordinary-inputs-d4-two-chain-v1'
RESOURCE_SCHEMA='harbor-c2-ordinary-inputs-d6-20261109-v1'


def config(base=BASE):
    p=base/'ordinary-stage.json'
    if any(a.is_symlink() for a in (p,*p.parents)) or p.stat().st_size>65536:
        raise ValueError('Untrusted ordinary C2 configuration')
    value=json.loads(p.read_text())
    if value.get('schema') not in (SCHEMA, RESOURCE_SCHEMA, D4_SCHEMA) or value.get('state')!='ready':raise ValueError('Ordinary C2 inputs not ready')
    return value


def stage_mounts(base=BASE,runtime=RUNTIME):
    value=config(base);mounts=[]
    if value.get('input_storage') not in ('runtime','workspace'):raise ValueError('Exact immutable input volume required')
    if '/tmp/submission' in value['mounts']:
        # The shared worker creates a fresh disk /tmp before invoking this hook.
        # Its bind hides the rootfs placeholder, so create the nested mountpoint
        # in that exact owned temporary directory before any candidate starts.
        for temporary in base.glob('command-tmp-*'):
            if temporary.is_symlink() or not temporary.is_dir():raise ValueError('Invalid command temporary directory')
            (temporary/'submission').mkdir(exist_ok=True)
    for target,name in value['mounts'].items():
        if target not in ('/public','/stage','/package','/upstream','/stage/submission','/submission',
                           '/work/submission','/tmp/submission','/opt/share'):
            raise ValueError('Unsupported ordinary C2 readonly namespace')
        if name not in ('public','stage','package','upstream','_accepted','_extra'):
            raise ValueError('Unsupported immutable input source')
        inputs=runtime/'harbor-inputs' if value['input_storage']=='runtime' else base/'ordinary-inputs'
        source=runtime/'opt/d64-extra' if name=='_extra' else inputs/name
        if not source.is_dir() or any(p.is_symlink() for p in (source,*source.parents)):
            raise ValueError('Missing or linked readonly input')
        mounts.append(dict(destination=target,type='bind',source=str(source),options=['rbind','ro','nosuid','nodev']))
    return sorted(mounts,key=lambda row:len(Path(row['destination']).parts))


def usage(root):
    result=dict(apparent_bytes=0,allocated_bytes=0,entries=0,largest_file_bytes=0)
    for directory,dirs,files in os.walk(root,followlinks=False):
        for name in dirs+files:
            p=Path(directory)/name
            try:info=p.lstat()
            except FileNotFoundError:continue
            result['entries']+=1;result['allocated_bytes']+=info.st_blocks*512
            if stat.S_ISREG(info.st_mode):
                result['apparent_bytes']+=info.st_size
                result['largest_file_bytes']=max(result['largest_file_bytes'],info.st_size)
    return result


def limit_reason(rows,profile,task,stage, *, schema=SCHEMA):
    if schema not in (SCHEMA, RESOURCE_SCHEMA, D4_SCHEMA):raise ValueError('Unknown ordinary resource schema')
    if schema==D4_SCHEMA:
        if task not in tuple(f'D4.{n}' for n in range(1,6)) or stage not in ('execution','judge') or (profile.cpu_cores,profile.memory_mib,profile.workspace_mib,profile.runtime_storage_mib,profile.gpu_count)!=(16,32768,65536,24576,1):
            raise ValueError('Exact D4 two-chain resource profile required')
    if schema==RESOURCE_SCHEMA and stage=='execution':
        if task not in ('D6.1','D6.3','D6.4') or (profile.cpu_cores,profile.memory_mib,profile.workspace_mib,profile.runtime_storage_mib,profile.gpu_count)!=(16,32768,65536,24576,int(task=='D6.1')):
            raise ValueError('Exact revised ordinary resource profile required')
    if max(rows['workspace']['apparent_bytes'],rows['workspace']['allocated_bytes'])>profile.workspace_mib*1024**2:
        return 'operational_workspace_capacity'
    if max(rows['runtime']['apparent_bytes'],rows['runtime']['allocated_bytes'])>profile.runtime_storage_mib*1024**2:
        return 'operational_runtime_capacity'
    if task=='D4.4' and stage=='execution':
        if rows['scratch']['entries']>30000:return 'candidate_scratch_entries'
        if rows['scratch']['largest_file_bytes']>512*1024**2:return 'candidate_scratch_file_bytes'
    if task=='D6.3' and stage=='execution':
        if rows['scratch']['entries']>20000:return 'candidate_scratch_entries'
        if rows['scratch']['largest_file_bytes']>1024**3:return 'candidate_scratch_file_bytes'
        if schema==SCHEMA and rows['scratch']['apparent_bytes']>8*1024**3:return 'candidate_scratch_bytes'
    return None


def execute(worker,request):
    from caesrbench.runtime import cpu_isolation
    value=config();profile=worker.execution_profile()
    trusted=request.get('_trusted_setup') is True
    if not trusted:
        if request['argv']!=value['argv']:raise ValueError('Only the bound original command may execute')
        with (BASE/'ordinary-attempted').open('x'):pass
        if value['stage_id']=='execution' and value['task_id'] in ('D6.3','D6.4'):
            (BASE/'work/output').mkdir(exist_ok=False)
    original=cpu_isolation.run_case;reason=None;samples=0;peaks={};last=0.
    def measured(*args,**kwargs):
        nonlocal last
        observer=kwargs.get('observer');cancel=kwargs.get('cancel_event') or threading.Event()
        kwargs['cancel_event']=cancel
        def observe(identities):
            nonlocal reason,samples,last
            if observer is not None:observer(identities)
            now=time.monotonic()
            if now-last<.5:return
            last=now;samples+=1
            try:
                rows=dict(workspace=usage('/workspace'),runtime=usage('/runtime'),scratch=usage(BASE/'work'))
                # The shared worker allocates disk-backed command temporary
                # directories outside work. Include those in task scratch limits.
                for p in BASE.glob('command-tmp-*'):
                    tmp=usage(p)
                    for key in ('apparent_bytes','allocated_bytes','entries'):rows['scratch'][key]+=tmp[key]
                    rows['scratch']['largest_file_bytes']=max(rows['scratch']['largest_file_bytes'],tmp['largest_file_bytes'])
                for name,row in rows.items():
                    peaks[name]={k:max(peaks.get(name,{}).get(k,0),v) for k,v in row.items()}
                reason=reason or limit_reason(rows,profile,value['task_id'],value['stage_id'],schema=value['schema'])
            except Exception:reason='operational_resource_measurement_failed'
            if reason:cancel.set()
        kwargs['observer']=observe;observe({})
        result=original(*args,**kwargs)
        last=0.;observe({});return result
    cpu_isolation.run_case=measured
    try:
        command=list(request['argv'])
        if value['task_id']=='D4.4' and value['stage_id']=='execution' and not trusted:
            command=['/usr/bin/python3','-I','-S','/trusted/gvisor_exec.py','128',*command]
        result=worker._ordinary_original_execute(dict(request,argv=['/usr/bin/ordinary-exec',*command]))
    finally:cpu_isolation.run_case=original
    result['resource_measurement']=dict(samples=samples,peaks=peaks,hard_disk_quota=False,
        sampling_can_overshoot=True,sample_seconds=.5,original_d44_seccomp=(value['task_id']=='D4.4' and not trusted),
        deadline_reset=False)
    if reason:
        result['limit_reason']=reason
        if reason.startswith('candidate_'):result['exit_code']=125
        else:result['error']=reason
    return result


def main():
    spec=importlib.util.spec_from_file_location('ordinary_original_worker',BASE/'ordinary-session-worker.py')
    worker=importlib.util.module_from_spec(spec);spec.loader.exec_module(worker)
    worker.__file__='/workspace/worker.py';worker.harbor_stage_mounts=stage_mounts
    worker._ordinary_original_execute=worker.execute
    worker.execute=lambda request:execute(worker,request)
    worker.main()


if __name__=='__main__':main()
