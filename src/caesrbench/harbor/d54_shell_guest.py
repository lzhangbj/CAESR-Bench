"""D54 v2 public shell inside pinned runsc, never the support container shell.

Only a trusted controller sends this fixed program/request. Private support files
and the facade control directory are outside all guest mounts. No API or model.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import shutil
import stat
import threading
import time

SCHEMA='harbor-d54-public-shell-guest-v2'
CPU_CORES=8
WORK_BYTES=8*1024**3
SUBMISSION_BYTES=5*1024**3
MEMORY_BYTES=16*1024**3
OUTPUT_BYTES=2*1024**2
RESPONSE_BYTES=32*1024
WIRE_BYTES=2560*1024
CLEANUP_SECONDS=5
CONTROL_BYTES=256*1024**2
PUBLIC=Path('/workspace/development/package/public')
SUBMISSION=Path('/workspace/development/work/submission')
WORK=Path('/workspace/agent-work')
SUPPORT=Path('/workspace')
CONTROL=SUPPORT/'control'
ROOTFS=Path('/runtime/python')
RUNSC=Path('/stage/learner-runtime/tools/runsc')


def plain(path):
    path=Path(path)
    if not path.is_absolute() or path.resolve()!=path or any(p.is_symlink() for p in (path,*path.parents)):
        raise ValueError('D54 shell requires canonical unlinked paths')
    return path


def usage(root,limit,*,end,allocated_limit=False,trusted=False):
    """Bounded non-following directory accounting; links are never traversed."""
    total=logical=entries=0
    def walk(fd):
        nonlocal total,logical,entries
        for name in os.listdir(fd):
            if time.monotonic()>=end:raise TimeoutError('D54 shell storage observation deadline')
            entries+=1
            if entries>250000:raise ValueError('D54 shell storage entry protection exceeded')
            try:info=os.stat(name,dir_fd=fd,follow_symlinks=False)
            except FileNotFoundError:continue
            total+=max(info.st_size,info.st_blocks*512,4096 if stat.S_ISDIR(info.st_mode) else 0)
            if stat.S_ISREG(info.st_mode):logical+=info.st_size
            if (total if allocated_limit else logical)>limit:raise ValueError('D54 shell storage protection exceeded')
            if stat.S_ISDIR(info.st_mode):
                try:child=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                except FileNotFoundError:continue
                try:walk(child)
                finally:os.close(child)
            elif not (trusted and stat.S_ISSOCK(info.st_mode)) and (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1):
                raise ValueError('D54 shell mutable trees forbid links and special files')
    fd=os.open(plain(root),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:walk(fd)
    finally:os.close(fd)
    return dict(allocated_bytes=total,bytes=logical,entries=entries)


def spec(rootfs,public,submission,work,argv):
    paths=[plain(p) for p in (rootfs,public,submission,work)]
    if any(a==b or a.is_relative_to(b) or b.is_relative_to(a) for i,a in enumerate(paths) for b in paths[i+1:]):
        raise ValueError('D54 shell mount roots must be disjoint')
    if type(argv) is not list or not argv or len(argv)>256 or any(type(x) is not str or '\0' in x for x in argv):
        raise ValueError('D54 shell requires bounded argv')
    if sum(len(x.encode()) for x in argv)>32768:raise ValueError('D54 shell argv exceeds protection')
    return dict(ociVersion='1.0.2',root=dict(path=str(rootfs),readonly=True),
        process=dict(terminal=False,user=dict(uid=1000,gid=1000),args=argv,cwd='/work',
            env=['PATH=/opt/python/bin:/usr/bin:/bin','PYTHONHOME=/opt/python','LD_LIBRARY_PATH=/opt/lib',
                 'PYTHONPATH=/public:/submission','HOME=/work','TMPDIR=/tmp','LANG=C.UTF-8',
                 'PYTHONDONTWRITEBYTECODE=1','PYTHONNOUSERSITE=1','OPENBLAS_NUM_THREADS='+str(CPU_CORES),'OMP_NUM_THREADS='+str(CPU_CORES)],
            noNewPrivileges=True,capabilities={k:[] for k in ('bounding','effective','inheritable','permitted','ambient')},
            rlimits=[dict(type=k,soft=v,hard=v) for k,v in [('RLIMIT_AS',MEMORY_BYTES),('RLIMIT_FSIZE',SUBMISSION_BYTES),
                ('RLIMIT_NOFILE',256),('RLIMIT_NPROC',128),('RLIMIT_CORE',0)]]),
        mounts=[dict(destination=dst,type='bind',source=str(src),options=['bind','ro' if ro else 'rw','nosuid','nodev'])
                for dst,src,ro in [('/public',public,True),('/submission',submission,False),('/work',work,False),('/work/submission',submission,False),('/tmp',work,False)]],
        linux=dict(namespaces=[dict(type=n) for n in ('network','pid','ipc','uts','mount','user')],
            uidMappings=[dict(containerID=1000,hostID=1000,size=1)],gidMappings=[dict(containerID=1000,hostID=1000,size=1)],devices=[],
            seccomp=dict(defaultAction='SCMP_ACT_ALLOW',architectures=['SCMP_ARCH_X86_64'],syscalls=[dict(
                names=['unshare','setns','ptrace','process_vm_readv','process_vm_writev','mount','umount2','pivot_root',
                       'open_by_handle_at','bpf','perf_event_open','keyctl'],action='SCMP_ACT_ERRNO',errnoRet=1)])))


def execute(value):
    from caesrbench.runtime.cpu_isolation import run_case,process_table
    from caesrbench.harbor.d54_native_policy import RUNSC_SHA256,LEARNER_MANIFEST
    keys={'schema','nonce','lease_id','argv','seconds','expires_at_unix','support_capacity_bytes'}
    if (type(value) is not dict or set(value)!=keys or value['schema']!=SCHEMA
            or type(value['nonce']) is not str or len(value['nonce'])!=32 or any(c not in '0123456789abcdef' for c in value['nonce'])
            or type(value['lease_id']) is not str or not value['lease_id']
            or type(value['support_capacity_bytes']) is not int or not WORK_BYTES+SUBMISSION_BYTES+CONTROL_BYTES<value['support_capacity_bytes']<64*1024**3
            or any(type(value[k]) not in (int,float) or not math.isfinite(value[k]) for k in ('seconds','expires_at_unix'))
            or not 0<value['seconds']<=3600):raise ValueError('Exact finite D54 shell request required')
    seconds=min(value['seconds'],value['expires_at_unix']-time.time())
    if seconds<=0:raise TimeoutError('D54 shell original session expired')
    # Reserve the existing transport cleanup tail once, never after a late return.
    end=time.monotonic()+seconds
    cleanup_end=end+CLEANUP_SECONDS
    for path,wanted in [(RUNSC,RUNSC_SHA256),(ROOTFS/'runtime_manifest.json',LEARNER_MANIFEST)]:
        if hashlib.sha256(plain(path).read_bytes()).hexdigest()!=wanted:raise ValueError('D54 shell original runtime identity differs')
    # Runtime bytes were completely authenticated by the original lease installer.
    # The guest receives this public Python tree, never support/dependencies.
    for path in (ROOTFS,PUBLIC,SUBMISSION):
        if not plain(path).is_dir():raise ValueError('D54 prepared shell input missing')
    plain(WORK).mkdir(mode=0o700,exist_ok=True)
    request_spec=spec(ROOTFS,PUBLIC,SUBMISSION,WORK,value['argv'])
    control=plain(CONTROL)/('public-shell-'+value['nonce'])
    if control.exists():raise ValueError('D54 shell command cannot replay')
    # No previous command writers survive admission. run_case creates this fresh
    # directory and opens its exclusive files before launching the current guest.
    # The only published paths are under the already mounted public work tree.
    logs=plain(WORK/('command-log-'+value['nonce']))
    if logs.exists():raise ValueError('D54 shell log directory cannot replay')
    cancel=threading.Event();previous={sig:signal.getsignal(sig) for sig in (signal.SIGTERM,signal.SIGINT)}
    for sig in previous:signal.signal(sig,lambda *_:cancel.set())
    last=[0.];volume_last=[0.];peak=[0]
    def sample(identities):
        now=time.monotonic()
        if now>=end or now-last[0]<.5:return
        last[0]=now;rss=0;current=process_table()
        for pid,start in identities.items():
            if pid not in current or current[pid][1]!=start:continue
            try:
                for line in Path('/proc',str(pid),'status').read_text().splitlines():
                    if line.startswith('VmRSS:'):rss+=int(line.split()[1])*1024
            except FileNotFoundError:continue
        peak[0]=max(peak[0],rss)
        if rss>MEMORY_BYTES:raise ValueError('D54 shell sampled process tree RSS exceeded development bound')
        for root,limit in [(SUBMISSION,SUBMISSION_BYTES),(WORK,WORK_BYTES)]:usage(root,limit,end=end)
        if now-volume_last[0]>=5:
            usage(SUPPORT,value['support_capacity_bytes'],end=min(end,now+5),allocated_limit=True,trusted=True)
            usage(control,CONTROL_BYTES,end=min(end,now+5),allocated_limit=True,trusted=True) if control.exists() else None
            volume_last[0]=now
    def command(runsc,bundle,rootfs,argv):
        if argv!=value['argv']:raise ValueError('D54 shell argv changed')
        (bundle/'config.json').write_text(json.dumps(request_spec,sort_keys=True,separators=(',',':')))
        return [str(runsc),'--ignore-cgroups','--root='+str(bundle/'state'),'--shared-root='+str(bundle/'shared'),
            '--host-settings=ignore','--network=none','--host-uds=none','--platform=systrap','--overlay2=none',
            '--oci-seccomp=true','run','--bundle='+str(bundle),'caesrbench-d54-public-shell']
    try:
        sample({})
        remaining=end-time.monotonic()
        if remaining<=0:raise TimeoutError('D54 shell command deadline exhausted before launch')
        result=run_case(RUNSC,control,ROOTFS,value['argv'],command_factory=command,cancel_event=cancel,
            wall_seconds=remaining,cpu_seconds=None,cpu_cores=CPU_CORES,max_output_bytes=OUTPUT_BYTES,
            output_directory=logs,observer=sample)
        if (result.get('cleanup_confirmed') is not True or result.get('surviving_host_processes')
                or result.get('cleanup_errors')):raise ValueError('D54 public shell descendants not stopped')
        if cancel.is_set():raise ValueError('D54 public shell cancelled during cleanup')
        if time.monotonic()>=cleanup_end:raise TimeoutError('D54 shell original cleanup envelope exhausted')
        # This exact fresh control tree is never guest-mounted. No live process
        # may retain it when removed; unknown cleanup above keeps the tree intact.
        if not shutil.rmtree.avoids_symlink_attacks:raise ValueError('Safe control cleanup unavailable')
        shutil.rmtree(control)
        # Capture capacity after stopped writers; original container also caps the
        # whole support-work volume. This is sampled protection, not a disk quota.
        sample_end=min(cleanup_end,time.monotonic()+CLEANUP_SECONDS)
        measured={name:usage(path,cap,end=sample_end) for name,path,cap in [
            ('submission',SUBMISSION,SUBMISSION_BYTES),('work',WORK,WORK_BYTES)]}
        measured['support_volume']=usage(SUPPORT,value['support_capacity_bytes'],end=sample_end,allocated_limit=True,trusted=True)
        result.update(schema=SCHEMA,request_sha256=hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest(),
            peak_sampled_tree_rss=peak[0],storage=measured,cpu_affinity_cores=CPU_CORES,per_process_as_bytes=MEMORY_BYTES,
            aggregate_memory_hard_limit=False,outer_support_memory_bytes=30*1024**3,guest_gpu_devices=[],host_uds='none')
        for name,metadata in result.get('output_logs',{}).items():
            if name not in ('stdout','stderr'):raise ValueError('D54 shell unexpected log stream')
            path=plain(logs/name)
            try:info=path.lstat()
            except FileNotFoundError:
                # Ordinary cleanup may unlink this command's open log files.
                # Captured streams remain valid, but no readable path survives.
                metadata.update(path_available=False,path_unavailable_reason='deleted')
            else:
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise ValueError('D54 shell log is linked or special')
                metadata.update(path='/work/'+logs.name+'/'+name,path_available=True)
            # The guest may edit its own work files. Stream hashes describe
            # captured pipe bytes, not authentication of this mutable log path.
            metadata['captured_bytes']=metadata.pop('bytes')
            if 'sha256' in metadata:metadata['captured_sha256']=metadata.pop('sha256')
            metadata.update(path_content_authenticated=False,guest_mutable=True)
        # JSON escaping can expand raw output sixfold. Preserve full log files;
        # only the control response excerpt shrinks to its existing wire budget.
        while len(json.dumps(result).encode())>WIRE_BYTES:
            if not result.get('stdout') and not result.get('stderr'):
                raise ValueError('D54 shell metadata exceeds wire protection')
            for name in ('stdout','stderr'):
                result[name]=result[name][:len(result[name])//2]
                result['output_logs'][name]['excerpt_truncated']=True
        if time.monotonic()>=sample_end:raise TimeoutError('D54 final storage audit exceeded original cleanup envelope')
        if cancel.is_set():raise ValueError('D54 public shell cancelled during cleanup')
        return result
    finally:
        for sig,handler in previous.items():signal.signal(sig,handler)


def program():return Path(__file__).read_text()
