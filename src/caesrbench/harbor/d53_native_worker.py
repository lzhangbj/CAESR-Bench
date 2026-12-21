"""D5.3 target device visibility; original numerical command and mounts unchanged.

The legacy D5 worker remains the historical CPU-only implementation. This exact
version requires the trusted assigned-device preparation before every command;
the shared worker still verifies character-device identities and owns cleanup.
"""
import json
from pathlib import Path
import re
import stat

BASE=Path('/workspace/session')
VERSION='harbor-d53-assigned-gpu-v2'


def prepared_gpu(base):
    path=base/'gpu.json'
    if any(p.is_symlink() for p in (path,*path.parents)):
        raise ValueError('Linked D5.3 assigned-device preparation')
    info=path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>65536:
        raise ValueError('Invalid D5.3 assigned-device preparation')
    value=json.loads(path.read_bytes());uuid=value.get('selected_uuid');device=value.get('selected_device')
    if (not isinstance(uuid,str) or not uuid.startswith('GPU-') or not isinstance(device,str)
            or re.fullmatch(r'/dev/nvidia[0-9]+',device) is None
            or value.get('selected_uuids')!=[uuid] or value.get('selected_devices')!=[device]
            or value.get('gpu_probe')!='/public/gpu_probe'):
        raise ValueError('D5.3 requires exactly one prepared assigned GPU')
    rows=value.get('devices')
    if (not isinstance(rows,list) or len(rows)!=3 or any(not isinstance(r,dict) for r in rows)
            or {r.get('path') for r in rows}!={device,'/dev/nvidiactl','/dev/nvidia-uvm'}):
        raise ValueError('D5.3 assigned GPU/control device inventory missing')
    return value


def execute(worker,ordinary,request,*,base=BASE):
    value=ordinary.config()
    if value['task_id']!='D5.3' or value['stage_id'] not in ('execution','judge'):
        raise ValueError('Exact D5.3 target native stage required')
    if worker.execution_profile().gpu_count!=1:
        raise ValueError('D5.3 target requires one assigned H100')
    if 'gpu_devices' in request and request['gpu_devices'] is not True:
        raise ValueError('D5.3 target assigned GPU visibility cannot be disabled')
    prepared=prepared_gpu(base)
    result=ordinary.execute(worker,dict(request,gpu_devices=True))
    result['d5_guest_namespace']=dict(task_id='D5.3',device_policy=VERSION,outer_gpu_reserved=1,
        guest_gpu_devices_exposed=1,selected_uuid=prepared['selected_uuid'],
        original_activity_deadline_unchanged=True,qualification_passed=False)
    return result


def main():
    import importlib.util
    def load(name,path):
        spec=importlib.util.spec_from_file_location(name,path)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
    legacy=load('d53_original_mounts',BASE/'d53-legacy-worker.py')
    ordinary=load('d53_original_ordinary_worker',BASE/'d5-ordinary-worker.py')
    worker=load('d53_original_session_worker',BASE/'ordinary-session-worker.py')
    worker.__file__='/workspace/worker.py';worker.harbor_stage_mounts=lambda:legacy.stage_mounts(ordinary)
    worker._ordinary_original_execute=worker.execute
    worker.execute=lambda request:execute(worker,ordinary,request)
    worker.main()


if __name__=='__main__':main()
