"""Trusted mock-checkpoint pod worker. No direct execution of agent commands.

All command execution enters the curated gVisor guest; JSON stdin is a trusted
controller protocol, not an agent-facing server. The pod contains no credentials.
"""
import base64
import errno
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import math
import urllib.request
import uuid
import zlib
import zipfile

BASE = Path('/workspace/session')
ROOT = Path('/runtime') if os.environ.get('CAESRBENCH_RUNTIME_VOLUME')=='1' else BASE/'rootfs'
WORK = BASE/'work'
MAX_BYTES = 1024*1024
PUBLIC_BYTES = 8*1024*1024
REQUEST_BYTES = 12*1024*1024
RUNSC_SHA = 'c0f4ec0ac1198975d5cf919a78f2302426de096f69eebd33e50125c3ca42d699'
ARCHIVE_SHA = 'ff1c0577c8daa0e3511aedad554c3d5e20fa184b4ddd422454f573d60a8b9774f972755ca5c7f56588c5b4f42345b60b2ead077f35d7d3235e23f57c0fa194ca'
PIP_SHA = '3790624780082365f47549d032f3770eeb2b1e8bd1f7b2e02dace1afa361b4ed'


BOUNDARY_CHECK = r'''
import errno, json, os, pathlib, signal, socket, time
assert os.geteuid()==1000 and os.getegid()==1000
for path in ('/workspace/worker.py','/var/run/secrets/kubernetes.io/serviceaccount/token'):
    assert not pathlib.Path(path).exists(), path
assert 'KUBERNETES_SERVICE_HOST' not in os.environ
caps=next(line.split()[1] for line in pathlib.Path('/proc/self/status').read_text().splitlines() if line.startswith('CapEff:'))
assert int(caps,16)==0
p=pathlib.Path('/work/.write-check'); p.write_text('ok'); assert p.read_text()=='ok'; p.unlink()
p=pathlib.Path('/work/memory/.write-check'); p.write_text('ok'); assert p.read_text()=='ok'; p.unlink()
try: pathlib.Path('/opt/root-write-check').write_text('bad')
except OSError as exc: assert exc.errno in (errno.EROFS,errno.EACCES)
else: raise AssertionError('writable runtime')
try: pathlib.Path('/public/.write-check').write_text('bad')
except OSError as exc: assert exc.errno in (errno.EROFS,errno.EACCES)
else: raise AssertionError('writable public bundle')
for kind in (socket.SOCK_STREAM,socket.SOCK_DGRAM):
    with socket.socket(socket.AF_INET,kind) as sock:
        sock.settimeout(0.5)
        try:
            if kind==socket.SOCK_STREAM:sock.connect(('192.0.2.1',443))
            else:sock.sendto(b'boundary-probe',('192.0.2.1',443))
        except OSError as exc:assert exc.errno==errno.ENETUNREACH,repr(exc)
        else:raise AssertionError('network unexpectedly reachable')
children=[]; blocked=False
try:
    for _ in range(int(os.environ['CAESRBENCH_GUEST_PROCESSES'])+16):
        try:pid=os.fork()
        except OSError as exc:
            assert exc.errno==errno.EAGAIN; blocked=True; break
        if pid==0:time.sleep(20);os._exit(0)
        children.append(pid)
finally:
    for pid in children:os.kill(pid,signal.SIGKILL)
    for pid in children:os.waitpid(pid,0)
assert blocked and 0<len(children)<int(os.environ['CAESRBENCH_GUEST_PROCESSES'])
print(json.dumps({'qualified':True,'uid':os.geteuid(),'fork_children':len(children)}))
'''


def relative(name):
    if not isinstance(name,str) or not name or '\\' in name or '\0' in name:
        raise ValueError('invalid path')
    if name.startswith('/') or any(p in ('','.','..') for p in name.split('/')):
        raise ValueError('path must be normalized and relative')
    return name


def harbor_stage_mounts(base=BASE):
    """Opt-in trusted workspace inputs; absent marker preserves legacy mounts.

    The marker is outside the guest-visible writable work directory. Native
    staging writes pending before transfer and publishes ready only after hash
    verification. Bind the work alias read-only too, so no second writable view
    can mutate files behind the readonly /stage mount.
    """
    marker=base/'harbor-stage-mounts.json'
    if not marker.exists() and not marker.is_symlink():return []
    if any(p.is_symlink() for p in (marker,*marker.parents)) or marker.stat().st_size>16384:
        raise ValueError('Untrusted workspace projection marker')
    value=json.loads(marker.read_text())
    if (set(value)!={'schema','state','trees'} or value['schema']!='harbor-workspace-stage-v1'
            or value['state']!='ready' or not isinstance(value['trees'],dict)
            or not value['trees'] or not set(value['trees'])<={'stage','package'}):
        raise ValueError('Workspace projection is not ready')
    root=base/'work/harbor-stage-inputs'
    mounts=[]
    for name,sha in value['trees'].items():
        if not isinstance(sha,str) or re.fullmatch('[0-9a-f]{64}',sha) is None:
            raise ValueError('Workspace projection inventory identity missing')
        source=root/name
        if not source.is_dir() or any(p.is_symlink() for p in (source,*source.parents)):
            raise ValueError('Workspace projection source missing or linked')
        mounts.append(dict(destination='/'+name,type='bind',source=str(source),options=['rbind','ro','nosuid','nodev']))
    return [dict(destination='/work/harbor-stage-inputs',type='bind',source=str(root),
                 options=['rbind','ro','nosuid','nodev']),*mounts]


def install_runtime():
    archive = BASE/'runtime.tar.bz2'
    sha = hashlib.sha512(); size = 0
    url = 'https://github.com/google/gvisor/releases/download/release-20260914.0/gvisor-x86_64.tar.bz2'
    with urllib.request.urlopen(url, timeout=30) as response, archive.open('xb') as out:
        while block := response.read(1024*1024):
            size += len(block)
            if size > 180*1024*1024: raise ValueError('oversized archive')
            sha.update(block); out.write(block)
    if sha.hexdigest() != ARCHIVE_SHA: raise ValueError('runtime archive hash')
    runtime = BASE/'runtime'; runtime.mkdir()
    with tarfile.open(archive) as tar:
        for item in tar:
            name = relative(item.name.removeprefix('./'))
            if name != 'runsc' and not name.startswith('gvisor-bin/'): continue
            if item.isdir(): (runtime/name).mkdir(parents=True,exist_ok=True); continue
            if not item.isfile(): raise ValueError('unsafe runtime member')
            p = runtime/name; p.parent.mkdir(parents=True,exist_ok=True)
            with tar.extractfile(item) as src, p.open('xb') as out:
                shutil.copyfileobj(src,out,1024*1024)
            p.chmod(0o755)
    archive.unlink()
    if hashlib.sha256((runtime/'runsc').read_bytes()).hexdigest() != RUNSC_SHA:
        raise ValueError('runtime executable hash')


def copy_binary(path):
    target=ROOT/path.lstrip('/'); target.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(path,target); target.chmod(0o755)
    output=subprocess.run(['ldd',path],capture_output=True,text=True,check=True,timeout=10).stdout
    for lib in re.findall(r'(?:=>\s+)?(/[^\s()]+)',output):
        dest=ROOT/lib.lstrip('/'); dest.parent.mkdir(parents=True,exist_ok=True)
        if not dest.exists(): shutil.copyfile(lib,dest); dest.chmod(0o755)


def initialize(request):
    BASE.mkdir(exist_ok=False)
    sources=json.loads(zlib.decompress(base64.b64decode(request['sources'])))
    for name,source in sources.items():
        p=BASE/relative(name); p.parent.mkdir(parents=True,exist_ok=True); p.write_text(source)
    sys.path.insert(0,str(BASE/'src'))
    from caesrbench.runtime.execution_profiles import ExecutionProfile
    profile=ExecutionProfile.from_dict(request.get('profile',{}))
    if bool(profile.runtime_storage_mib)!=(os.environ.get('CAESRBENCH_RUNTIME_VOLUME')=='1'):
        raise ValueError('runtime storage profile/environment mismatch')
    (BASE/'profile.json').write_text(json.dumps(profile.to_dict()))
    install_runtime()
    for name in ('tmp','proc','dev/shm','work','public/wheels','usr/bin','opt/vendor','etc'):
        (ROOT/name).mkdir(parents=True,exist_ok=True)
    WORK.mkdir(); (WORK/'submission').mkdir(); (WORK/'memory').mkdir()
    (WORK/'logs').mkdir();(BASE/'logs').mkdir()
    copy_binary('/usr/bin/python3')
    version='python'+'.'.join(map(str,sys.version_info[:2]))
    # The public runtime is curated, not a bind mount of the pod's filesystem.
    shutil.copytree('/usr/lib/'+version,ROOT/'usr/lib'/version,
                    ignore=shutil.ignore_patterns('__pycache__','dist-packages'))
    for extension in Path('/usr/lib',version,'lib-dynload').glob('*.so'):
        copy_binary(str(extension))
    for executable in ('/bin/sh','/usr/bin/env','/bin/ls','/bin/mkdir','/bin/cp'):
        copy_binary(executable)
    # Trusted provisioning only; package installation itself runs in the guest.
    url='https://files.pythonhosted.org/packages/ef/7d/500c9ad20238fcfcb4cb9243eede163594d7020ce87bd9610c9e02771876/pip-24.3.1-py3-none-any.whl'
    with urllib.request.urlopen(url,timeout=30) as response:
        installer=response.read(4*MAX_BYTES+1)
    if len(installer)>4*MAX_BYTES or hashlib.sha256(installer).hexdigest()!=PIP_SHA:
        raise ValueError('installer hash or size mismatch')
    with zipfile.ZipFile(io.BytesIO(installer)) as wheel_archive:
        for item in wheel_archive.infolist():
            if not item.filename.startswith('pip/') or item.is_dir():continue
            name=relative(item.filename)
            if item.file_size>4*MAX_BYTES:raise ValueError('installer member bounds')
            dest=ROOT/'opt/vendor'/name; dest.parent.mkdir(parents=True,exist_ok=True)
            with dest.open('xb') as out:out.write(wheel_archive.read(item))
    (ROOT/'etc/passwd').write_text('agent:x:1000:1000:agent:/work:/bin/false\n')
    (ROOT/'etc/group').write_text('agent:x:1000:\n')
    wheel=base64.b64decode(request['wheel'],validate=True)
    if len(wheel)>MAX_BYTES: raise ValueError('oversized wheel')
    filename='caesrbench_fixture_helper-0.1.0-py3-none-any.whl'
    (ROOT/'public/wheels'/filename).write_bytes(wheel)
    gpu_metadata=prepare_gpu(profile.gpu_count) if profile.gpu_count else {}
    return {'status':'ready','python':sys.version.split()[0], 'runtime_sha256':RUNSC_SHA,
            'wheel_sha256':hashlib.sha256(wheel).hexdigest(), 'network':'none',
            'workspace':'/work','submission':'/work/submission','offline_packages':True,
            'pip_sha256':PIP_SHA,'profile':profile.to_dict(),**gpu_metadata}


def prepare_gpu(count=1):
    """Provision only fixed probe bytes, driver libraries, and exact device targets."""
    from caesrbench.runtime.gpu_compatibility import prepare, selected_gpu, selected_gpus, device_record, inventory
    if type(count) is not int or count not in (1,2):
        raise ValueError('GPU profile requires one or two devices')
    if count==1:
        visible=subprocess.run(['/usr/bin/nvidia-smi','--query-gpu=uuid','--format=csv,noheader'],
            capture_output=True,text=True,check=True,timeout=10,
            env={'PATH':'/usr/bin:/bin','LANG':'C'}).stdout.splitlines()
        if len(visible)!=1:
            raise RuntimeError('GPU profile requires exactly one outer-pod GPU')
        selected=[selected_gpu()]
        if visible[0].strip()!=selected[0][0]:
            raise RuntimeError('assigned GPU UUID differs from visible GPU')
    else:
        selected=selected_gpus(count)
    uuids=[uuid for uuid,_ in selected]
    paths=[path for _,path in selected]
    if any(row['uuid'] in uuids for row in inventory()):
        raise RuntimeError('assigned GPU has pre-existing compute contexts')
    prepared=BASE/'gpu-prepared'
    if count==1:
        prepare(BASE/'runtime/runsc',prepared)
        after=[selected_gpu()]
    else:
        prepare(BASE/'runtime/runsc',prepared,selected=selected)
        after=selected_gpus(count)
    if after!=selected:
        raise RuntimeError('assigned GPU changed during preparation')
    for source in (prepared/'rootfs').rglob('*'):
        if not source.is_file():continue
        name=source.relative_to(prepared/'rootfs')
        destination=ROOT/('public/gpu_probe' if str(name)=='probe' else str(name))
        destination.parent.mkdir(parents=True,exist_ok=True)
        # Existing loader/libc copies must agree rather than silently being replaced.
        if destination.exists():
            if destination.read_bytes()!=source.read_bytes():
                raise RuntimeError('GPU runtime conflicts with CPU runtime: '+str(name))
        else:shutil.copy2(source,destination)
    manifest={'selected_uuid':uuids[0],'selected_device':paths[0],
              'selected_uuids':uuids,'selected_devices':paths,
              'devices':[device_record(p) for p in
                         (*paths,'/dev/nvidiactl','/dev/nvidia-uvm')],
              'gpu_probe':'/public/gpu_probe'}
    (BASE/'gpu.json').write_text(json.dumps(manifest))
    return manifest


def execution_profile():
    from caesrbench.runtime.execution_profiles import ExecutionProfile
    return ExecutionProfile.from_dict(json.loads((BASE/'profile.json').read_text()))


def command_id(value):
    if not isinstance(value,str) or re.fullmatch(r'[0-9a-f]{32}',value) is None:
        raise ValueError('command_id must be 32 lowercase hexadecimal characters')
    return value


def write_command_state(value):
    # The outer-pod protocol directory is absent from the guest filesystem.
    temp=BASE/('command-state-'+uuid.uuid4().hex+'.tmp')
    with temp.open('x') as output:
        json.dump(value,output); output.flush(); os.fsync(output.fileno())
    os.replace(temp,BASE/'command-state.json')


def command_state():
    try:return json.loads((BASE/'command-state.json').read_text())
    except FileNotFoundError:return {'status':'idle'}


def cancel_command(request):
    identifier=command_id(request['command_id'])
    # Remember cancellation even if the launch acknowledgement was lost and
    # its RPC has not created state yet. A late launch must never start work.
    (BASE/('cancel-'+identifier)).touch(exist_ok=True)
    return command_state()


def command_job(identifier):
    return BASE/'command-jobs'/command_id(identifier)


def save_job_json(path, value):
    temporary=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    with temporary.open('x') as stream:
        json.dump(value,stream); stream.flush(); os.fsync(stream.fileno())
    os.replace(temporary,path)


def _command_status_locked(request):
    identifier=command_id(request['command_id']); directory=command_job(identifier)
    if not directory.exists():return {'id':identifier,'status':'missing'}
    if not (directory/'request.json').is_file():
        return {'id':identifier,'status':'failed',
                'error':'incomplete launch record; request.json missing; unsafe to replay'}
    if (directory/'result.json').exists():
        return json.loads((directory/'result.json').read_text())
    state=command_state()
    if state.get('id')!=identifier:
        return {'id':identifier,'status':'failed','error':'command state identity lost'}
    return state


def command_status(request):
    # A published request and its starting state are initialized under this lock.
    # Never observe that transition halfway through, or race a launch retry.
    with (BASE/'command-launch.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return _command_status_locked(request)


def publish_command_request(directory, request):
    """Publish a complete job atomically, before any supervisor can be started.

    A killed writer may leave a hidden staging directory, but never a visible
    command ID without request.json. A retry uses the same ID/deadline; it does
    not execute or promote orphan staging directories.
    """
    directory.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.pending-'+directory.name+'-',
                                     dir=directory.parent) as temporary:
        staging=Path(temporary)
        save_job_json(staging/'request.json',request)
        fd=os.open(staging,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)
        os.rename(staging,directory)
        fd=os.open(directory.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)


def start_command(request):
    """Deduplicate launch, detach the supervisor, and acknowledge without waiting.

    Requests/results live outside the guest. A lost acknowledgement can safely
    be retried with the SAME ID and payload; an uncertain launch is never rerun.
    """
    identifier=command_id(request['command_id']); directory=command_job(identifier)
    if (type(request.get('expires_at')) not in (int,float)
            or not math.isfinite(request['expires_at'])
            or type(request.get('seconds')) not in (int,float)
            or not math.isfinite(request['seconds']) or request['seconds']<=0):
        raise ValueError('finite command deadline required')
    with (BASE/'command-launch.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if directory.exists():
            if not (directory/'request.json').is_file():
                return _command_status_locked(request)
            if json.loads((directory/'request.json').read_text())!=request:
                raise ValueError('command ID reused with different request')
            return _command_status_locked(request)
        if command_state().get('status') in ('starting','running'):
            raise ValueError('another command is active')
        if (BASE/'artifact-frozen').exists():raise ValueError('artifact already frozen')
        if request.get('setup'):
            if ((BASE/'agent-started').exists()
                    or request.get('argv') not in (['python3','/stage/runtime/warmup.py'],
                                                   ['/usr/bin/python3','/stage/runtime/warmup.py'])
                    or request['seconds']>1200):
                raise ValueError('invalid trusted setup execution')
            (BASE/'setup-started').touch(exist_ok=True)
        else:(BASE/'agent-started').touch(exist_ok=True)
        publish_command_request(directory,request)
        write_command_state({'id':identifier,'status':'starting','ready':False})
        try:
            with (directory/'supervisor.log').open('ab') as log:
                process=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),
                    '--run-command',identifier],stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                    start_new_session=True,close_fds=True)
            save_job_json(directory/'supervisor.json',{'pid':process.pid})
        except Exception as exc:
            state={'id':identifier,'status':'failed','error':type(exc).__name__}
            save_job_json(directory/'result.json',state); write_command_state(state)
            raise
        return {'id':identifier,'status':'starting'}


def run_detached_command(identifier):
    directory=command_job(identifier)
    # Even accidental duplicate supervisor invocations cannot execute twice.
    with (directory/'run.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if (directory/'attempted').exists():return
        (directory/'attempted').touch(exist_ok=False)
        request=json.loads((directory/'request.json').read_text())
        try:
            seconds=min(request['seconds'],request['expires_at']-time.time())
            if seconds<=0 or (BASE/('cancel-'+identifier)).exists():
                result={'status':'deadline' if seconds<=0 else 'cancelled',
                        'exit_code':None,'stdout':'','stderr':'','cleanup_confirmed':True,
                        'cleanup_errors':[],'elapsed_seconds':0}
            else:
                result=execute({**request,'seconds':seconds,'_trusted_setup':bool(request.get('setup')),
                                '_detached':True})
            state={'id':identifier,'status':'finished','result':result}
        except BaseException as exc:
            state={'id':identifier,'status':'failed','error':type(exc).__name__}
        with (BASE/'command-launch.lock').open('a') as launch_lock:
            fcntl.flock(launch_lock,fcntl.LOCK_EX)
            write_command_state(state)
            save_job_json(directory/'result.json',state)


def gpu_cleanup_observations(selected_uuid, inventory, *, processes_stopped):
    """Do not mistake a driver's brief post-exit lag for a surviving guest.

    Never launch another command while a context is reported. A bounded series
    of read-only checks is allowed only after host-process cleanup succeeded;
    persistent contexts still fail closed and require pod deletion.
    """
    selected_uuids={selected_uuid} if isinstance(selected_uuid,str) else set(selected_uuid)
    observations=[]
    for attempt in range(11 if processes_stopped else 1):
        observations.append([row for row in inventory() if row['uuid'] in selected_uuids])
        if not observations[-1]:break
        if processes_stopped and attempt<10:time.sleep(.2)
    return observations


def completed_log_view(log_root, parent, active_id):
    """Expose only earlier commands' logs, without copying their output bytes.

    Commands in a pod are serialized. Earlier writers have stopped; the current
    writer must never be visible to its own recursive searches through /work.
    The view is mounted read-only and removed after confirmed guest cleanup.
    """
    view=Path(tempfile.mkdtemp(prefix='command-log-view-',dir=parent))
    try:
        for record in Path(log_root).iterdir():
            if record.name==active_id or not re.fullmatch(r'[0-9a-f]{32}',record.name):continue
            if record.is_symlink() or not record.is_dir():raise ValueError('Invalid trusted log directory')
            destination=view/record.name;destination.mkdir()
            for name in ('stdout','stderr'):
                source=record/name
                if not source.exists() and not source.is_symlink():continue
                if not stat.S_ISREG(source.lstat().st_mode):raise ValueError('Invalid trusted log file')
                os.link(source,destination/name,follow_symlinks=False)
        return view
    except BaseException:
        shutil.rmtree(view)
        raise


def execute(request):
    identifier=command_id(request['command_id']) if 'command_id' in request else None
    sys.path.insert(0,str(BASE/'src'))
    from caesrbench.runtime.cpu_isolation import run_case
    from caesrbench.runtime.gpu_compatibility import oci_spec, inventory
    profile=execution_profile()
    online=(BASE/'development.json').is_file()
    proxy=None
    proxy_clean=True
    log_id=uuid.uuid4().hex
    gpu=json.loads((BASE/'gpu.json').read_text()) if profile.gpu_count else None
    if gpu and len(gpu.get('selected_uuids',[gpu['selected_uuid']]))!=profile.gpu_count:
        raise ValueError('Assigned GPU inventory differs from execution profile')
    if 'gpu_devices' in request and type(request['gpu_devices']) is not bool:
        raise ValueError('gpu_devices must be boolean')
    devices=gpu['devices'] if gpu and request.get('gpu_devices',True) else []
    argv=request['argv']
    if not isinstance(argv,list) or not argv or any(not isinstance(a,str) or '\0' in a for a in argv):
        raise ValueError('invalid argv')
    if sum(len(a) for a in argv)>65536: raise ValueError('oversized command')
    sealed=(BASE/'submission-sealed.json').is_file()
    scratch=Path(tempfile.mkdtemp(prefix='query-work-',dir=BASE)) if sealed else None
    disk_tmp=Path(tempfile.mkdtemp(prefix='command-tmp-',dir=BASE)) if profile.workspace_medium=='Disk' and not profile.guest_tmp_mib else None
    if disk_tmp is not None:disk_tmp.chmod(0o1777)
    if scratch is not None:
        (scratch/'submission').mkdir()
        (scratch/'memory').mkdir()
        (scratch/'logs').mkdir()
    log_view=completed_log_view(BASE/'logs',BASE,log_id)
    def command(runsc,directory,rootfs,arguments):
        spec=oci_spec(rootfs,[],devices,gpu_count=2) if profile.gpu_count==2 else oci_spec(rootfs,[],devices)
        spec['process'].update(args=(['/usr/bin/python3','/opt/caesrbench/development_guest.py',*argv]
                                    if online else argv),cwd='/work',user={'uid':1000,'gid':1000})
        # Native rootless single-ID mapping keeps writable bind ownership at
        # non-root UID 1000; the CLI --rootless shortcut instead maps to root.
        spec['linux']['namespaces'].append({'type':'user'})
        for key in ('uidMappings','gidMappings'):
            spec['linux'][key]=[{'containerID':1000,'hostID':1000,'size':1}]
        spec['process']['env']=['PATH=/work/venv/bin:/usr/bin','HOME=/work','TMPDIR=/tmp',
            'PYTHONPATH=/opt/vendor','PYTHONDONTWRITEBYTECODE=1','PIP_NO_INDEX=1',
            'PIP_DISABLE_PIP_VERSION_CHECK=1','LANG=C.UTF-8','CUDA_CACHE_DISABLE=1',
            'CAESRBENCH_GUEST_PROCESSES='+str(profile.guest_processes)]
        if online:
            spec['process']['env'].remove('PIP_NO_INDEX=1')
            spec['process']['env'][0]='PATH=/work/venv/bin:/work/.local/bin:/usr/bin:/bin'
            spec['process']['env']+=['PYTHONUSERBASE=/work/.local',
                'SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt',
                'http_proxy=http://127.0.0.1:18080','https_proxy=http://127.0.0.1:18080',
                'HTTP_PROXY=http://127.0.0.1:18080','HTTPS_PROXY=http://127.0.0.1:18080',
                'NO_PROXY=','no_proxy=']
            spec['mounts'].append({'destination':'/run/caesrbench-egress.sock','type':'bind',
                'source':str(BASE/'egress.sock'),'options':['bind','ro','nosuid','nodev']})
        if profile.cuda_cache_mib:
            spec['process']['env'].remove('CUDA_CACHE_DISABLE=1')
            spec['process']['env'].extend(['CUDA_CACHE_DISABLE=0',
                'CUDA_CACHE_PATH=/work/cuda-cache',
                'CUDA_CACHE_MAXSIZE='+str(profile.cuda_cache_mib*1024**2)])
        spec['process']['rlimits']=[{'type':k,'soft':v,'hard':v} for k,v in
            {'RLIMIT_NPROC':profile.guest_processes,'RLIMIT_NOFILE':profile.guest_open_files,
             'RLIMIT_CORE':0,'RLIMIT_FSIZE':profile.guest_file_bytes}.items()]
        for mount in spec['mounts']:
            if mount['destination']=='/tmp':
                if profile.guest_tmp_mib:
                    mount.update(type='tmpfs',source='tmpfs',options=['nosuid','nodev','mode=1777',
                        'size='+str(profile.guest_tmp_mib*1024**2)])
                elif disk_tmp is None:mount['options'].append('mode=1777')
                else:mount.update(type='bind',source=str(disk_tmp),options=['rbind','rw','nosuid','nodev'])
        if profile.guest_shm_mib:
            spec['mounts'].append({'destination':'/dev/shm','type':'tmpfs','source':'tmpfs',
                'options':['nosuid','nodev','noexec','mode=1777',
                           'size='+str(profile.guest_shm_mib*1024**2)]})
        spec['mounts'].append({'destination':'/work','type':'bind','source':str(scratch if sealed else WORK),
                               'options':['rbind','rw','nosuid','nodev']})
        spec['mounts'].append({'destination':'/work/logs','type':'bind','source':str(log_view),
                               'options':['rbind','ro','nosuid','nodev']})
        if sealed:
            spec['mounts'].append({'destination':'/work/submission','type':'bind',
                'source':str(WORK/'submission'),'options':['rbind','ro','nosuid','nodev']})
        spec['mounts'].extend(harbor_stage_mounts())
        (directory/'config.json').write_text(json.dumps(spec))
        return [str(runsc),'--ignore-cgroups','--root='+str(directory/'state'),
            '--shared-root='+str(directory/'shared'),'--host-settings=ignore',
            '--network=none','--host-uds='+('open' if online else 'none'),'--platform=systrap','--overlay2=none',
            '--nvproxy-allowed-driver-capabilities=compute,utility',
            'run','--bundle='+str(directory),'caesrbench-command']
    protocol_options={}
    if identifier is not None:
        state={'id':identifier,'status':'running','ready':False}
        write_command_state(state)
        ready=threading.Event(); cancel=threading.Event()
        def observe(_identities):
            if (BASE/('cancel-'+identifier)).exists():cancel.set()
            if ready.is_set() and not state['ready']:
                state['ready']=True; write_command_state(state)
        protocol_options={'observer':observe,'cancel_event':cancel,'ready_event':ready}
    try:
        if online:
            from caesrbench.runtime.development_proxy import Proxy
            policy=json.loads((BASE/'development.json').read_text())
            proxy=Proxy(BASE/'egress.sock',BASE/'network-audit.jsonl',blocked=policy['blocked_hosts'],source_policy=policy.get('source_policy'))
        case=run_case(BASE/'runtime/runsc',BASE/('command-'+uuid.uuid4().hex),ROOT,[],
                      command_factory=command,wall_seconds=min(1200 if request.get('_trusted_setup') else profile.command_wall_seconds,request['seconds']),
                      cpu_seconds=None,cpu_cores=profile.cpu_cores,max_output_bytes=1536*1024,
                      output_directory=BASE/'logs'/log_id,**protocol_options)
    finally:
        if proxy is not None:proxy_clean=proxy.close()
    result={k:case[k] for k in ('status','exit_code','stdout','stderr','cleanup_confirmed',
            'cleanup_errors','elapsed_seconds','surviving_host_processes')}
    if not proxy_clean:
        result['cleanup_confirmed']=False
        result['cleanup_errors'].append('proxy requests did not quiesce')
    if 'output_logs' in case:
        result['output_logs']={name:{**value,'path':'/work/logs/'+log_id+'/'+name}
                               for name,value in case['output_logs'].items()}
        # Control-character-heavy output can expand sixfold in JSON. Keep the
        # response bounded without killing the command or discarding full logs.
        while len(json.dumps(result,ensure_ascii=False).encode())>1536*1024:
            for name in ('stdout','stderr'):
                result[name]=result[name][:len(result[name])//2]
                result['output_logs'][name]['excerpt_truncated']=True
    if gpu:
        try:
            result['gpu_cleanup_observations']=gpu_cleanup_observations(gpu.get('selected_uuids',[gpu['selected_uuid']]),inventory,
                processes_stopped=result['cleanup_confirmed'])
            result['compute_contexts_after']=result['gpu_cleanup_observations'][-1]
            if result['compute_contexts_after']:
                result['cleanup_confirmed']=False
                result['cleanup_errors'].append('assigned GPU has surviving compute contexts')
        except Exception as exc:
            result['cleanup_confirmed']=False
            result['cleanup_errors'].append('GPU cleanup inspection failed: '+type(exc).__name__)
    result['completed_logs_only']=True
    result['log_view_removed']=False
    if result['cleanup_confirmed']:
        shutil.rmtree(log_view)
        result['log_view_removed']=True
    if scratch is not None:
        result['readonly_submission']=True
        result['fresh_work_per_command']=True
        if result['cleanup_confirmed']:
            # This exact temporary directory was allocated by this invocation.
            # Never remove scratch while a guest process may still be running.
            shutil.rmtree(scratch)
            result['scratch_removed']=True
        else:
            result['scratch_removed']=False
    if disk_tmp is not None:
        result['temporary_storage']='disk_workspace'
        if result['cleanup_confirmed']:
            shutil.rmtree(disk_tmp)
            result['temporary_storage_removed']=True
        else:
            result['temporary_storage_removed']=False
    if identifier is not None and not request.get('_detached'):
        write_command_state({'id':identifier,'status':'finished','ready':ready.is_set(),'result':result})
    return result


def qualify_gpu():
    from caesrbench.runtime.gpu_compatibility import probe_passed, probe_arguments
    gpu=json.loads((BASE/'gpu.json').read_text())
    uuids=gpu.get('selected_uuids',[gpu['selected_uuid']])
    if len(uuids)!=execution_profile().gpu_count:
        raise ValueError('Assigned GPU inventory differs from execution profile')
    cases={}
    plan=[('no-device',['no-device'],False,None)]
    plan.extend(('cuda' if len(uuids)==1 else 'cuda-'+str(index),
                 probe_arguments(gpu,index),True,uuid) for index,uuid in enumerate(uuids))
    for name,args,enabled,uuid in plan:
        result=execute({'argv':['/public/gpu_probe',*args],'seconds':12,'gpu_devices':enabled})
        options={'expected_uuids':uuids} if len(uuids)==2 and enabled else {}
        result['probe_checks_passed']=probe_passed(result['stdout'],'cuda' if enabled else 'no-device',uuid,**options)
        cases[name]=result
        if not result['cleanup_confirmed'] or result['exit_code']!=0 or not result['probe_checks_passed']:
            return {'qualified':False,'checks_passed':False,'cases':cases}
    return {'qualified':True,'checks_passed':True,'cases':cases}


def stage(request):
    """Trusted restore of frozen controller bytes into a fresh, unused workspace."""
    if (BASE/'submission-sealed.json').exists():raise ValueError('submission is sealed')
    target=WORK/'submission'
    if any(target.iterdir()): raise ValueError('refuse overwrite of staged artifact')
    size=0
    for name,encoded in request['files'].items():
        data=base64.b64decode(encoded,validate=True); size+=len(data)
        if size>MAX_BYTES: raise ValueError('oversized staged artifact')
        p=target/relative(name); p.parent.mkdir(parents=True,exist_ok=True)
        with p.open('xb') as f:f.write(data)
    return {'status':'staged'}


def seal_submission():
    """Seal before execution; readonly mount (not chmod) enforces immutability."""
    marker=BASE/'submission-sealed.json'
    if marker.exists() or (BASE/'agent-started').exists():
        raise ValueError('seal requires unused grading workspace')
    files=collect()['files']
    if not files:raise ValueError('no staged artifact to seal')
    hashes={name:hashlib.sha256(base64.b64decode(data,validate=True)).hexdigest()
            for name,data in files.items()}
    result={'status':'sealed','readonly_submission':True,'fresh_work_per_command':True,
            'sha256':hashes}
    with marker.open('x') as output:json.dump(result,output)
    return result


def provision_public(request):
    """Allowlisted public-only files, before first agent command; root is guest RO."""
    if (BASE/'public-provisioned.json').exists() or (BASE/'agent-started').exists() or (BASE/'setup-started').exists():
        raise ValueError('public bundle already released')
    files=request.get('files')
    if type(files) is not dict or not files or len(files)>128:
        raise ValueError('bounded public file mapping required')
    decoded={}; size=0
    for name,encoded in files.items():
        relative(name)
        if name not in ('TASK.md','budget.json') and not name.startswith(('interface/','observations/')):
            raise ValueError('public file outside task bundle allowlist')
        if len(name)>512 or len(name.split('/'))>8:raise ValueError('public path bounds')
        data=base64.b64decode(encoded,validate=True); size+=len(data)
        if size>PUBLIC_BYTES:raise ValueError('public bundle byte bounds')
        decoded[name]=data
    # No agent code has run; parent components are trusted/provisioned. Existing
    # runtime/public assets cannot be replaced, even by a mistaken controller.
    for name in decoded:
        target=ROOT/'public'/name
        if target.exists() or target.is_symlink():raise ValueError('public asset collision')
        parent=target.parent
        while parent!=ROOT/'public':
            if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                raise ValueError('unsafe public parent')
            parent=parent.parent
    hashes={}
    for name,data in sorted(decoded.items()):
        target=ROOT/'public'/name; target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('xb') as output:output.write(data)
        target.chmod(0o444)
        hashes[name]=hashlib.sha256(data).hexdigest()
    (WORK/'memory').mkdir(exist_ok=True)
    result={'status':'public_ready','sha256':hashes,'guest_root_readonly':True,
            'memory_directory':'/work/memory'}
    (BASE/'public-provisioned.json').write_text(json.dumps(result))
    return result


def collect():
    """No archive extraction; descriptor-relative reads reject links/special files."""
    target=WORK/'submission'; result={}; total=0; entries=0
    def visit(fd,prefix='',depth=0):
        nonlocal total,entries
        if depth>8:raise ValueError('excessive nesting')
        for name in os.listdir(fd):
            entries+=1
            if entries>1024:raise ValueError('artifact entry bounds')
            relative(name); path=prefix+name
            info=os.stat(name,dir_fd=fd,follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                child=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                try:visit(child,path+'/',depth+1)
                finally:os.close(child)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink==1:
                if info.st_size>MAX_BYTES or len(result)>=128:raise ValueError('artifact bounds')
                child=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
                try:
                    observed=os.fstat(child)
                    if (observed.st_dev,observed.st_ino)!=(info.st_dev,info.st_ino):raise ValueError('artifact changed')
                    data=b''
                    while chunk:=os.read(child,min(65536,MAX_BYTES+1-len(data))):
                        data+=chunk
                        if len(data)>MAX_BYTES:raise ValueError('artifact grew')
                    total+=len(data)
                    if total>MAX_BYTES:raise ValueError('artifact bounds')
                    result[path]=base64.b64encode(data).decode()
                finally:os.close(child)
            else:raise ValueError('artifact links and special files forbidden')
    fd=os.open(target,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:visit(fd)
    finally:os.close(fd)
    return {'files':result}


def development_record_operation(request):
    """Trusted log pagination/batching after all command writers have stopped."""
    from caesrbench.runtime import artifact_transport as transfer
    def path_for(name):
        if name=='network.jsonl':return BASE/'network-audit.jsonl'
        if type(name) is str and re.fullmatch(r'commands/[0-9a-f]{32}/(stdout|stderr)',name):
            return BASE/'logs'/name.removeprefix('commands/')
        raise ValueError('record path')
    if request['op']=='development-records':
        records={}
        for path in (BASE/'logs').glob('*/*'):
            if re.fullmatch(r'[0-9a-f]{32}',path.parent.name) and path.name in ('stdout','stderr'):
                records['commands/'+path.parent.name+'/'+path.name]=path.stat().st_size
        if (BASE/'network-audit.jsonl').exists():records['network.jsonl']=(BASE/'network-audit.jsonl').stat().st_size
        offset=request.get('offset',0)
        if type(offset) is not int or not 0<=offset<=len(records):raise ValueError('log inventory offset')
        names=sorted(records)[offset:offset+512]
        return {'files':{n:records[n] for n in names},
                'next_offset':offset+len(names) if offset+len(names)<len(records) else None}
    chunks=request['chunks']
    if type(chunks) is not list or not 0<len(chunks)<=128:raise ValueError('log batch size')
    inventory={}
    for chunk in chunks:
        if type(chunk) is not dict or type(chunk.get('name')) is not str:raise ValueError('log descriptor')
        path=path_for(chunk['name'])
        inventory[chunk['name']]={'bytes':path.stat().st_size,'sha256':'0'*64}
    transfer.validate_batch(inventory,chunks)
    result=[]
    for chunk in chunks:
        with path_for(chunk['name']).open('rb') as stream:
            stream.seek(chunk['offset']);data=stream.read(chunk['bytes'])
        if len(data)!=chunk['bytes']:raise ValueError('log changed during read')
        result.append({**chunk,'data':base64.b64encode(data).decode()})
    return {'chunks':result}


def artifact_operation(request):
    """Trusted-controller chunk protocol; never exposed within the guest."""
    from caesrbench.runtime import artifact_transport as transfer
    from caesrbench.runtime import compressed_artifact as packed
    op=request['op']
    if op=='artifact-submit':
        # Public validator is trusted harness code on the guest-readonly root.
        # Never import any module from the submitted directory here.
        sys.path.insert(0,str(ROOT/'public/interface'))
        from blender_submission import inspect_package
        result=artifact_operation({'op':'artifact-collect-begin','source':'submission','freeze':False})
        if result['status']=='invalid_artifact':return result
        identifier=result['id']
        target=BASE/('snapshot-'+identifier)
        try:
            inspected=inspect_package(target)
            value={'profile':inspected['profile'],'files':inspected['files'],
                   'total_bytes':inspected['total_bytes']}
            digest=hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            if request.get('expected_digest') is not None and digest!=request['expected_digest']:
                raise ValueError('Submission changed after native preflight; repair and resubmit')
        except (ValueError,OSError) as exc:
            artifact_operation({'op':'artifact-collect-end','id':identifier})
            return {'status':'invalid_artifact','reason':str(exc)[:1000]}
        receipt={'status':'accepted','id':identifier,'digest':digest,'path':'sealed:'+identifier}
        with (BASE/'submission-accepted.json').open('x') as output:json.dump(receipt,output)
        (BASE/'artifact-frozen').touch(exist_ok=True)
        return receipt
    if op in ('artifact-inventory-begin','artifact-inventory-chunk','artifact-inventory-finish'):
        if (BASE/'agent-started').exists() or (BASE/'setup-started').exists():
            raise ValueError('staging after execution forbidden')
        slot=request.get('slot')
        if slot not in ('submission','capture','private','runtime','models','query','reference'):raise ValueError('artifact slot')
        path=BASE/('inventory-'+slot+'.json')
        state=BASE/('inventory-'+slot+'-state.json')
        if op=='artifact-inventory-begin':
            receipt=request['inventory']
            if type(receipt.get('bytes')) is not int or not 0<receipt['bytes']<=transfer.MANIFEST_BYTES:
                raise ValueError('inventory byte budget')
            with path.open('xb'):pass
            with state.open('x') as output:json.dump(request,output)
            return {'status':'receiving'}
        saved=json.loads(state.read_text())
        if op=='artifact-inventory-chunk':
            encoded=request['data']
            if type(encoded) is not str or len(encoded)>4*((packed.CHUNK_BYTES+2)//3):
                raise ValueError('inventory chunk bounds')
            packed.append_wire(path,saved['inventory'],request['offset'],base64.b64decode(encoded,validate=True))
            return {'status':'chunk_written'}
        manifest=packed.read_inventory(path,saved['inventory'])
        return artifact_operation({'op':'artifact-stage-packed-begin','slot':slot,
            'manifest':manifest,'receipt':saved['receipt']})
    if op in ('artifact-stage-packed-begin','artifact-stage-packed-chunk','artifact-stage-packed-finish'):
        if (BASE/'agent-started').exists() or (BASE/'setup-started').exists():
            raise ValueError('staging after execution forbidden')
        slot=request.get('slot')
        if slot not in ('submission','capture','private','runtime','models','query','reference'):
            raise ValueError('artifact slot')
        state=BASE/('packed-'+slot+'.json')
        wire=BASE/('packed-'+slot+'.gz')
        target=ROOT/'stage'/slot
        if op=='artifact-stage-packed-begin':
            manifest=transfer.validate_manifest(request['manifest'])
            receipt=packed.validate_receipt(request['receipt'],manifest)
            if target.exists():raise ValueError('artifact target already exists')
            with state.open('x') as output:json.dump({'manifest':manifest,'receipt':receipt},output,ensure_ascii=False)
            with wire.open('xb'):pass
            return {'status':'receiving'}
        saved=json.loads(state.read_text())
        if op=='artifact-stage-packed-chunk':
            encoded=request['data']
            if type(encoded) is not str or len(encoded)>4*((packed.CHUNK_BYTES+2)//3):
                raise ValueError('compressed artifact encoded chunk bounds')
            packed.append_wire(wire,saved['receipt'],request['offset'],base64.b64decode(encoded,validate=True))
            return {'status':'chunk_written'}
        target.parent.mkdir(exist_ok=True)
        packed.unpack(wire,target,saved['manifest'],saved['receipt'])
        for name in saved['manifest']:(target/name).chmod(0o555 if slot=='submission' else 0o444)
        for root,_dirs,_files in os.walk(target):Path(root).chmod(0o755)
        wire.unlink()
        return {'status':'staged','inventory_sha256':packed.inventory_hash(saved['manifest']),'transport':saved['receipt'],
                'guest_path':'/stage/'+slot}
    if op=='artifact-collect-packed-begin':
        if request.get('snapshot_id') is not None:
            accepted=json.loads((BASE/'submission-accepted.json').read_text())
            if request['snapshot_id']!=accepted['id'] or request.get('source')!='submission':
                raise ValueError('accepted snapshot identity mismatch')
            identifier=command_id(accepted['id'])
            manifest=json.loads((BASE/('snapshot-'+identifier+'.json')).read_text())
            result={'status':'frozen','id':identifier,'manifest':manifest}
        else:result=artifact_operation({**request,'op':'artifact-collect-begin'})
        if result['status']=='invalid_artifact':return result
        target=BASE/('snapshot-'+result['id'])
        if request.get('validate_submission'):
            if request.get('source')!='submission' or request.get('freeze'):
                raise ValueError('validated checkpoint requires a repairable submission snapshot')
            sys.path.insert(0,str(ROOT/'public/interface'))
            from blender_submission import inspect_package
            try:inspect_package(target)
            except (ValueError,OSError) as exc:
                artifact_operation({'op':'artifact-collect-end','id':result['id']})
                return {'status':'invalid_artifact','reason':str(exc)[:1000]}
        result['transport']=packed.pack(target,Path(str(target)+'.gz'),result['manifest'])
        if request.get('paged_inventory'):
            result['inventory']=packed.describe_file(Path(str(target)+'.json'))
            del result['manifest']
        return result
    if op=='artifact-collect-packed-chunk':
        identifier=command_id(request['id'])
        kind=request.get('kind','payload')
        if kind not in ('payload','inventory'):raise ValueError('transfer kind')
        path=BASE/('snapshot-'+identifier+('.json' if kind=='inventory' else '.gz'))
        offset=request['offset']
        if type(offset) is not int or not 0<=offset<path.stat().st_size:
            raise ValueError('compressed artifact read offset')
        with path.open('rb') as stream:
            stream.seek(offset)
            data=stream.read(packed.CHUNK_BYTES)
        return {'data':base64.b64encode(data).decode()}
    if op.startswith('artifact-stage-'):
        if (BASE/'agent-started').exists() or (BASE/'setup-started').exists():
            raise ValueError('staging after execution forbidden')
        slot=request.get('slot')
        if slot not in ('submission','capture','private','runtime','models','query','reference'):
            raise ValueError('artifact slot')
        target=ROOT/'stage'/slot
        state=BASE/('transfer-'+slot+'.json')
        if op=='artifact-stage-begin':
            manifest=transfer.validate_manifest(request['manifest'])
            target.parent.mkdir(exist_ok=True)
            transfer.create_empty_files(target,manifest)
            with state.open('x') as output:json.dump(manifest,output,ensure_ascii=False)
            return {'status':'receiving'}
        manifest=json.loads(state.read_text())
        if op=='artifact-stage-batch':
            transfer.append_batch(target,manifest,request['chunks'])
            return {'status':'batch_written'}
        if op=='artifact-stage-chunk':
            transfer.append_chunk(target,manifest,request['name'],request['offset'],request['data'])
            return {'status':'chunk_written'}
        if op=='artifact-stage-finish':
            if transfer.snapshot(target)!=manifest:raise ValueError('staged artifact hash mismatch')
            for name in manifest:(target/name).chmod(0o444)
            # Rootfs is readonly in the guest; permissions also allow guest reads.
            for root, dirs, _files in os.walk(target):
                Path(root).chmod(0o755)
            return {'status':'staged','manifest':manifest,'guest_path':'/stage/'+slot}
    if op=='artifact-collect-begin':
        source=request.get('source')
        if source not in ('submission','capture','results'):raise ValueError('artifact source')
        if type(request.get('freeze')) is not bool:raise ValueError('freeze boolean required')
        identifier=uuid.uuid4().hex
        target=BASE/('snapshot-'+identifier)
        try:
            manifest=transfer.snapshot(WORK/source,target,
                **({'candidate_recovery':True} if request.get('candidate_recovery') is True
                    and request['freeze'] is False else {}))
        except (ValueError,OSError) as exc:
            # Agent-created links, types, missing paths and mode restrictions are
            # structural failures, not uncertain process cleanup. Real storage
            # failures still propagate and discard this pod.
            if isinstance(exc,OSError) and exc.errno not in (errno.ENOENT,errno.ENOTDIR,errno.ELOOP,errno.EACCES):
                raise
            if target.exists():shutil.rmtree(target)
            rejected={'status':'invalid_artifact','reason':str(exc)[:1000]}
            if request.get('candidate_recovery') is True and request['freeze'] is False:
                rejected.update(
                    rejection_kind='candidate_structure' if isinstance(exc,transfer.CandidateStructureError) else 'unclassified',
                    snapshot_cleanup_confirmed=True)
            return rejected
        with (BASE/('snapshot-'+identifier+'.json')).open('x') as output:json.dump(manifest,output,ensure_ascii=False)
        if request['freeze']:(BASE/'artifact-frozen').touch(exist_ok=True)
        return {'status':'frozen' if request['freeze'] else 'snapshotted','id':identifier,'manifest':manifest}
    if op in ('artifact-collect-chunk','artifact-collect-batch'):
        identifier=command_id(request['id'])
        target=BASE/('snapshot-'+identifier)
        manifest=json.loads((BASE/('snapshot-'+identifier+'.json')).read_text())
        if op=='artifact-collect-batch':
            return {'chunks':transfer.read_batch(target,manifest,request['chunks'])}
        data=transfer.read_chunk(target,manifest,request['name'],request['offset'])
        return {'data':base64.b64encode(data).decode()}
    if op=='artifact-collect-end':
        identifier=command_id(request['id'])
        target=BASE/('snapshot-'+identifier)
        shutil.rmtree(target)
        (BASE/('snapshot-'+identifier+'.json')).unlink()
        (BASE/('snapshot-'+identifier+'.gz')).unlink(missing_ok=True)
        return {'status':'released'}
    raise ValueError('artifact operation')


def main():
    if len(sys.argv)==3 and sys.argv[1]=='--run-command':
        run_detached_command(command_id(sys.argv[2])); return
    sys.path.insert(0,str(BASE/'src'))
    raw=sys.stdin.buffer.read(REQUEST_BYTES+1)
    if len(raw)>REQUEST_BYTES:raise ValueError('request bounds')
    request=json.loads(raw)
    op=request['op']
    if op=='init':result=initialize(request)
    elif op=='qualify':result=execute({'argv':['python3','-c',BOUNDARY_CHECK],'seconds':12})
    elif op=='qualify-gpu':
        sys.path.insert(0,str(BASE/'src'))
        result=qualify_gpu()
    elif op=='command-start':result=start_command(request)
    elif op=='command-status':result=command_status(request)
    elif op=='exec':
        if (BASE/'artifact-frozen').exists():raise ValueError('artifact already frozen')
        (BASE/'agent-started').touch(exist_ok=True)
        result=execute(request)
    elif op=='exec-setup':
        if ((BASE/'agent-started').exists() or (BASE/'artifact-frozen').exists()
                or request.get('argv') not in (['python3','/stage/runtime/warmup.py'],
                                               ['/usr/bin/python3','/stage/runtime/warmup.py'])
                or type(request.get('seconds')) not in (int,float)
                or not 0<request['seconds']<=1200):
            raise ValueError('invalid trusted setup execution')
        (BASE/'setup-started').touch(exist_ok=True)
        request['_trusted_setup']=True
        result=execute(request)
    elif op.startswith('artifact-'):result=artifact_operation(request)
    elif op=='collect':result=collect()
    elif op=='stage':result=stage(request)
    elif op=='seal-submission':result=seal_submission()
    elif op.startswith('public-stream-'):
        from caesrbench.runtime.public_stream import receive
        result=receive(BASE,ROOT,WORK,request)
    elif op=='provision-public':result=provision_public(request)
    elif op=='provision-renderer':
        if (BASE/'agent-started').exists() or (BASE/'public-provisioned.json').exists() or (BASE/'setup-started').exists():
            raise ValueError('renderer provisioning after release')
        from caesrbench.runtime.probes.blender_runtime import install
        result=install(BASE,ROOT)
    elif op=='provision-development':
        if ((BASE/'agent-started').exists() or (BASE/'public-provisioned.json').exists()
                or (BASE/'setup-started').exists() or (BASE/'development.json').exists()):
            raise ValueError('development provisioning after release')
        blocked=request['blocked_hosts']
        if type(blocked) is not list or any(type(h) is not str or not h for h in blocked):
            raise ValueError('explicit blocked hosts required')
        from caesrbench.runtime.probes.development_runtime import install
        result=install(ROOT,BASE/'src/caesrbench/runtime/probes/development_guest.py')
        source_policy=request.get('source_policy')
        if source_policy not in (None,'d2'):raise ValueError('unknown source policy')
        (BASE/'development.json').write_text(json.dumps({'blocked_hosts':blocked,'source_policy':source_policy}))
        result['status']='development_ready'
    elif op=='qualify-development':
        if not (BASE/'development.json').is_file() or (BASE/'agent-started').exists():
            raise ValueError('development qualification requires unreleased development runtime')
        from caesrbench.runtime.probes.development_runtime import NETWORK_CHECK
        import socket
        canary=BASE/'private-h2.sock';abstract='\0caesrbench-h2-'+uuid.uuid4().hex
        check=NETWORK_CHECK+'\nfor address in '+repr([str(canary),abstract])+':\n'+'''
 with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
  s.settimeout(1)
  try:s.connect(address)
  except OSError:pass
  else:raise AssertionError('unexported outer-pod Unix socket reachable')
'''
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as local,socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as hidden:
            try:
                local.bind(str(canary));local.listen(1);hidden.bind(abstract);hidden.listen(1)
                result=execute({'argv':['python3','-c',check],'seconds':90})
            finally:canary.unlink(missing_ok=True)
    elif op in ('development-records','development-record-batch'):
        result=development_record_operation(request)
    elif op=='development-record-chunk':
        name=request['name'];offset=request['offset']
        if type(offset) is not int or offset<0:raise ValueError('record offset')
        if name=='network.jsonl':path=BASE/'network-audit.jsonl'
        elif re.fullmatch(r'commands/[0-9a-f]{32}/(stdout|stderr)',name):path=BASE/'logs'/name.removeprefix('commands/')
        else:raise ValueError('record path')
        with path.open('rb') as f:f.seek(offset);data=f.read(1024*1024)
        result={'data':base64.b64encode(data).decode()}
    elif op=='command-state':result=command_state()
    elif op=='cancel':result=cancel_command(request)
    else:raise ValueError('unknown operation')
    print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__=='__main__':
    main()
