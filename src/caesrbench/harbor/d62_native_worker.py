"""Trusted outer Pod worker for D6.2; task code executes only inside gVisor.

Uses the shared durable command protocol and process-identity cleanup. Runtime
and input bytes are installed independently before readiness. Disk accounting is
sampled and fail closed; emptyDir limits are eviction limits, not hard quotas.
"""
import json
import hashlib
import os
from pathlib import Path
import shutil
import stat
import threading
import time
import uuid
from fractions import Fraction

BASE=Path('/workspace/session')
ROOT=Path('/runtime/rootfs')
PROBE=r'''
import json,os,pathlib,socket,sys
import numpy as np,scipy,scipy.linalg,torch
assert sys.version_info[:3]==(3,10,12)
assert (np.__version__,scipy.__version__,torch.__version__)==('1.23.5','1.15.3','2.5.1+cpu')
assert sys.prefix=='/opt/d62' and os.getuid()==1000
assert np.allclose(scipy.linalg.solve([[2.,0.],[0.,3.]],[4.,9.]),[2.,3.])
for p in ('/workspace/worker.py','/var/run/secrets/kubernetes.io/serviceaccount/token'):
 assert not pathlib.Path(p).exists()
for p in ('/public/.d62-write-check','/opt/d62/.d62-write-check'):
 try:pathlib.Path(p).write_text('probe')
 except OSError:pass
 else:raise ValueError('Writable immutable projection')
with socket.socket() as s:
 s.settimeout(.5)
 try:s.connect(('192.0.2.1',443))
 except OSError as e:assert e.errno==101
 else:raise ValueError('Guest network reachable')
print(json.dumps(dict(python=sys.version.split()[0],numpy=np.__version__,scipy=scipy.__version__,torch=torch.__version__,
 uid=os.getuid(),readonly_runtime=True,readonly_public=True,network_isolated=True,qualification_passed=False)))
scope={'__name__':'d62_original_algebra_probe'}
exec(pathlib.Path('/probe/probe.py').read_text(),scope)
scope['runtime_gate'](pathlib.Path('/opt/d62'))
checks=[]
if pathlib.Path('/work/submission/material.py').exists():
 support=scope['load_pinned'](pathlib.Path('/public/support.py'),scope['SUPPORT_SHA256'],'_d62_support')
 material=scope['load_pinned'](pathlib.Path('/work/submission/material.py'),scope['MATERIAL_SHA256'],'_d62_material')
 checks=scope['algebra'](support,material)
 assert len(checks)==8 and all(c['passed'] for c in checks)
mapped=scope['mapped_files'](json.loads(pathlib.Path('/probe/manifest.json').read_text()),pathlib.Path('/opt/d62'),pathlib.Path('/'))
print(json.dumps(dict(original_algebra=checks,mapped_files=mapped,passed=True,qualification_passed=False)))
'''


def usage(root):
    root=Path(root)
    if root.is_symlink() or not root.is_dir():raise ValueError('Resource measurement root missing or linked')
    apparent=allocated=entries=0;seen=set()
    def failed(error):raise error
    for base,dirs,names in os.walk(root,followlinks=False,onerror=failed):
        for name in dirs+names:
            try:row=(Path(base)/name).lstat()
            except FileNotFoundError:continue
            entries+=1
            if stat.S_ISREG(row.st_mode) and (row.st_dev,row.st_ino) not in seen:
                seen.add((row.st_dev,row.st_ino));apparent+=row.st_size;allocated+=row.st_blocks*512
    return dict(apparent_bytes=apparent,allocated_bytes=allocated,entries=entries)


def counters():
    result={}
    for name in ('cpu.max','cpuset.cpus.effective','cpu.stat','memory.max','memory.current','memory.peak','memory.events','pids.current','pids.peak'):
        p=Path('/sys/fs/cgroup')/name
        result[name]=p.read_text().strip() if p.exists() else None
    return result


def cpu_enforcement(value, expected):
    """Measure the effective cgroup bound, including exclusive CPU sets.

    Kubernetes CPU Manager may enforce an exact cpuset with cpu.max='max'.
    This follows the original task policy: the tighter of quota and effective
    cpuset must equal the requested cores; neither requested Pod limits nor a
    missing cpuset is evidence of enforcement.
    """
    try:
        quota,period=value['cpu.max'].split()
        if not period.isdecimal() or int(period)<=0:
            raise ValueError
        cpus=set()
        for part in value['cpuset.cpus.effective'].split(','):
            bounds=part.split('-')
            if len(bounds) not in (1,2) or any(not p.isdecimal() for p in bounds):
                raise ValueError
            low,high=int(bounds[0]),int(bounds[-1])
            if not 0<=low<=high<=65535:
                raise ValueError
            chunk=set(range(low,high+1))
            if cpus.intersection(chunk):raise ValueError
            cpus.update(chunk)
        if quota!='max' and (not quota.isdecimal() or int(quota)<=0):
            raise ValueError
        quota_cores=len(cpus) if quota=='max' else Fraction(int(quota),int(period))
        if not cpus or min(quota_cores,len(cpus))!=expected:
            raise ValueError
    except (KeyError,AttributeError,TypeError,ValueError,ZeroDivisionError) as exc:
        raise ValueError('CPU cgroup differs from exact profile or is malformed') from exc
    return 'cpuset' if len(cpus)==expected else 'cpu_quota'


def audit(profile, *, report_only=False):
    value=counters()
    result=dict(cgroup=value,hard_cpu_memory_cgroups=False,
                hard_disk_quota=False,storage_sample_seconds=1)
    try:
        result['cpu_enforcement']=cpu_enforcement(value,profile.cpu_cores)
        if value.get('memory.max')!=str(profile.memory_mib*1024**2):
            raise ValueError('RAM cgroup differs from exact profile')
    except ValueError as exc:
        if not report_only:raise
        return dict(result,resource_limits_verified=False,error=str(exc))
    return dict(result,resource_limits_verified=True,hard_cpu_memory_cgroups=True,
                workspace=usage('/workspace'),runtime=usage('/runtime'))


def install_controller(source, destination, inventory_sha256):
    """Copy verified judge code across volumes, then release setup staging.

    workspace and runtime are distinct emptyDir filesystems. Only a new target
    and exact regular inventory are accepted; no candidate runs during setup.
    """
    source,destination=Path(source),Path(destination)
    if any(p.is_symlink() for path in (source,destination) for p in (path,*path.parents)):
        raise ValueError('Linked controller installation path')
    inventory=source/'controller-inventory.json'
    if inventory.is_symlink() or not inventory.is_file() or inventory.stat().st_size>1024**2:
        raise ValueError('Controller inventory exceeds bound or is not regular')
    raw=inventory.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=inventory_sha256:raise ValueError('Controller inventory hash changed')
    value=json.loads(raw)
    if set(value)!={'files','controller_code_sha256'} or not isinstance(value['files'],dict) or not value['files']:
        raise ValueError('Exact controller inventory required')
    expected=value['files'];actual=set()
    for path in source.rglob('*'):
        if path.is_symlink():raise ValueError('Linked controller member')
        if path.is_file():actual.add(str(path.relative_to(source)))
        elif not path.is_dir():raise ValueError('Nonregular controller member')
    if actual!=set(expected)|{'controller-inventory.json'}:raise ValueError('Controller inventory differs')
    def file_sha(path):
        h=hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda:stream.read(1024**2),b''):h.update(block)
        return h.hexdigest()
    for name,sha in expected.items():
        if not name.startswith('caesrbench/') or '..' in Path(name).parts or file_sha(source/name)!=sha:
            raise ValueError('Controller source identity changed')
    destination.mkdir(parents=True,exist_ok=False);total=0
    try:
        for name,sha in expected.items():
            path=source/name;target=destination/name;target.parent.mkdir(parents=True,exist_ok=True)
            with path.open('rb') as incoming,target.open('xb') as outgoing:shutil.copyfileobj(incoming,outgoing,1024**2)
            target.chmod(0o444|(path.stat().st_mode&0o111))
            if file_sha(target)!=sha or file_sha(path)!=sha:raise ValueError('Controller copy identity changed')
            total+=target.stat().st_size
    except BaseException:
        shutil.rmtree(destination)
        raise
    shutil.rmtree(source)
    return dict(method='verified_cross_volume_copy',files=len(expected),bytes=total,
                source_staging_removed=True,controller_code_sha256=value['controller_code_sha256'])


def execute(request):
    from caesrbench.runtime.probes import session_worker as worker
    from caesrbench.runtime.cpu_isolation import run_case
    from caesrbench.runtime.gpu_compatibility import oci_spec
    started=time.monotonic()
    profile=worker.execution_profile();config=json.loads((BASE/'d62-stage.json').read_bytes())
    deadline=started+min(profile.command_wall_seconds,request['seconds'])
    probing=request.get('_probe') is True
    if probing:
        if request['argv']!=['python3','-c',PROBE] or request['seconds']!=60:raise ValueError('Exact finite setup probe required')
    else:
        if request['argv']!=config['argv']:raise ValueError('Only the identity-bound original D6 command may execute')
        if (BASE/'d62-attempted').exists():raise ValueError('D6 stage cannot execute twice')
        (BASE/'d62-attempted').touch(exist_ok=False)
    identifier=request['command_id'];cancel=threading.Event();ready=threading.Event()
    initial=audit(profile);peak={'workspace':initial['workspace'],'runtime':initial['runtime']}
    samples=0;last=0.;violation=None
    state=dict(id=identifier,status='running',ready=False)
    if not probing:worker.write_command_state(state)
    def observe(_identities):
        nonlocal last,samples,violation
        if (BASE/('cancel-'+identifier)).exists():cancel.set()
        if ready.is_set() and not state['ready']:
            state['ready']=True
            if not probing:worker.write_command_state(state)
        now=time.monotonic()
        if now-last<1:return
        last=now;samples+=1
        try:
            for name,path,bound in [('workspace','/workspace',profile.workspace_mib*1024**2),
                                    ('runtime','/runtime',profile.runtime_storage_mib*1024**2)]:
                row=usage(path)
                peak[name]={k:max(peak[name][k],row[k]) for k in row}
                if max(row['apparent_bytes'],row['allocated_bytes'])>bound:
                    violation=name+'_sampled_storage_limit';cancel.set()
        except Exception:
            violation='resource_measurement_failed';cancel.set()
    work=BASE/'work';temporary=work/('probe-tmp' if probing else 'tmp');temporary.mkdir(exist_ok=False);temporary.chmod(0o1777)
    if not probing:(work/'output').mkdir(exist_ok=False)
    command_argv=request['argv']
    def command(runsc,directory,rootfs,arguments):
        spec=oci_spec(rootfs,[],[],gpu_count=0)
        spec['process'].update(args=['/opt/d62/bin/python',*command_argv[1:]],cwd='/work',user=dict(uid=1000,gid=1000),
            env=['PATH=/opt/d62/bin:/usr/bin:/bin','HOME=/work','TMPDIR=/tmp','PYTHONDONTWRITEBYTECODE=1','LANG=C.UTF-8'])
        if '/opt/vendor' in config['mounts']:spec['process']['env'].append('PYTHONPATH=/opt/vendor')
        if probing:spec['process']['env']+=['OPENBLAS_NUM_THREADS=1','OMP_NUM_THREADS=1','MKL_NUM_THREADS=1']
        spec['linux']['namespaces'].append(dict(type='user'))
        for key in ('uidMappings','gidMappings'):spec['linux'][key]=[dict(containerID=1000,hostID=1000,size=1)]
        spec['process']['rlimits']=[dict(type=k,soft=v,hard=v) for k,v in
            {'RLIMIT_NPROC':256,'RLIMIT_NOFILE':1024,'RLIMIT_CORE':0,'RLIMIT_FSIZE':profile.workspace_mib*1024**2}.items()]
        spec['mounts']=[m for m in spec['mounts'] if m['destination']!='/tmp']
        def mount(target,source,readonly):
            spec['mounts'].append(dict(destination=target,type='bind',source=str(source),
                options=['rbind','ro' if readonly else 'rw','nosuid','nodev']))
        mount('/work',work,False);mount('/tmp',temporary,False)
        if probing:mount('/probe',Path('/runtime/probe'),True)
        # The inputs live outside /work: no writable second alias exists.
        for target in config['mounts']:
            mount(target,Path('/runtime/controller') if target=='/opt/vendor' else BASE/'inputs'/target.lstrip('/'),True)
        (directory/'config.json').write_text(json.dumps(spec))
        return [str(runsc),'--ignore-cgroups','--root='+str(directory/'state'),'--shared-root='+str(directory/'shared'),
            '--host-settings=ignore','--network=none','--host-uds=none','--platform=systrap','--overlay2=none',
            'run','--bundle='+str(directory),'caesrbench-command']
    observe({})
    remaining=deadline-time.monotonic()
    if remaining<=0:raise TimeoutError('Original D6 deadline exhausted in resource preflight')
    case=run_case(BASE/'runtime/runsc',BASE/('command-'+uuid.uuid4().hex),ROOT,[],command_factory=command,
        wall_seconds=remaining,cpu_seconds=None,cpu_cores=profile.cpu_cores,
        max_output_bytes=1536*1024,output_directory=BASE/'logs'/identifier,
        observer=observe,cancel_event=cancel,ready_event=ready)
    last=0;observe({})
    result={k:case[k] for k in ('status','exit_code','stdout','stderr','cleanup_confirmed','cleanup_errors',
                               'elapsed_seconds','surviving_host_processes')}
    if not probing and '/opt/vendor' in config['mounts'] and result['exit_code']==0 and result['cleanup_confirmed'] and not violation:
        # This is a distinct direct scorer comparison, never a candidate/solver
        # replay. It shares the original judge deadline and the same read-only
        # captured input; no extra Pod or renewed activity clock is allocated.
        remaining=deadline-time.monotonic()
        if remaining<=0:result['error']='comparison_original_judge_deadline_exhausted'
        else:
            release='/package/releases/c2-release-20261105-r2'
            command_argv=['python3','/opt/vendor/caesrbench/harbor/d62_native_compare.py',
                '--release-root',release,'--upstream','/upstream','--native','/work/output/native.json',
                '--context','/stage/d6-judge.json','--public','/public']
            compared=run_case(BASE/'runtime/runsc',BASE/('comparison-'+uuid.uuid4().hex),ROOT,[],command_factory=command,
                wall_seconds=remaining,cpu_seconds=None,cpu_cores=profile.cpu_cores,max_output_bytes=1536*1024,
                output_directory=BASE/'logs'/(identifier+'-comparison'),observer=observe,cancel_event=cancel,ready_event=ready)
            result['same_capture_comparison']={k:compared[k] for k in ('exit_code','stdout','stderr','cleanup_confirmed','elapsed_seconds')}
            result['cleanup_confirmed'] &= compared['cleanup_confirmed']
            if compared['exit_code']!=0 or not compared['cleanup_confirmed']:
                result['error']='independent_original_scorer_comparison_failed'
            else:
                try:
                    comparison=json.loads(compared['stdout'])
                    if comparison.get('passed') is not True:raise ValueError('Comparison did not pass')
                    result['same_capture_comparison']['report']=comparison
                except (ValueError,TypeError):result['error']='independent_original_scorer_comparison_invalid'
        last=0;observe({})
    result['elapsed_seconds']=time.monotonic()-started
    result['resources']=dict(initial=initial,final=counters(),peaks=peak,samples=samples,
        hard_disk_quota=False,storage_sampling_can_overshoot=True,gpu_devices_exposed=0,
        judge_gpu_reserved=profile.gpu_count,deadline_reset=False)
    if violation:result['error']=violation
    return result


def probe():
    return execute(dict(argv=['python3','-c',PROBE],seconds=60,command_id=uuid.uuid4().hex,_probe=True))


def main():
    from caesrbench.runtime.probes import session_worker as worker
    # Detached children re-enter this same narrow wrapper, preserving the shared
    # durable ID/attempt marker rather than spawning an unpatched worker.
    worker.__file__='/workspace/worker.py'
    worker.execute=execute
    worker.main()
