"""Own the original D5.4 trusted service with its unchanged process sublimits.

Private model/dependency/code roots belong solely to the support container.
This module grants no candidate tools and never changes ComponentKernel or its
JSON RPC methods. Its durable receipts are not substitutes for Pod UID cleanup.
"""
from .d5_time_policy import EXECUTION_SECONDS
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import time

from .d54_native_policy import SOURCE_PINS,SOURCE_ROOT,identity,verify_runtime
from .d54_native_worker import publish,read,process_start
from .schema import ContractError,FileIdentity,digest

SCHEMA='harbor-d54-support-process-v1'


def check_request(value):
    keys={'schema','request_id','lease_id','policy_sha256','seconds','expires_at_unix','cleanup_seconds',
          'python_root','dependencies','code','model_root','model_files','rpc_socket','control_directory'}
    if (type(value) is not dict or set(value)!=keys or value['schema']!=SCHEMA
            or type(value['request_id']) is not str or len(value['request_id'])!=32
            or any(c not in '0123456789abcdef' for c in value['request_id'])
            or type(value['lease_id']) is not str or not value['lease_id']
            or value['policy_sha256']!=digest(identity())):
        raise ContractError('Exact D5.4 support scope required')
    for key in ('seconds','expires_at_unix','cleanup_seconds'):
        if type(value[key]) not in (int,float) or not math.isfinite(value[key]) or value[key]<=0:
            raise ContractError('Finite D5.4 support activity/cleanup budget required')
    if value['seconds']>EXECUTION_SECONDS or value['cleanup_seconds']>120:
        raise ContractError('Original D5.4 support activity/cleanup protection exceeded')
    for key in ('python_root','dependencies','code','model_root','rpc_socket','control_directory'):
        p=Path(value[key])
        if not p.is_absolute() or p==Path('/') or p.resolve()!=p or any(x.is_symlink() for x in (p,*p.parents)):
            raise ContractError('D5.4 support requires canonical unlinked paths')
    socket=Path(value['rpc_socket'])
    if socket.name!='support.sock' or socket.exists() or socket.is_symlink():
        raise ContractError('D5.4 support socket must be a fresh owned endpoint')
    model=value['model_files']
    if not isinstance(model,list) or not model or any(not isinstance(f,dict) or set(f)!={'path','sha256'} for f in model):
        raise ContractError('D5.4 exact private model inventory required')
    for f in model:FileIdentity(**f)
    if len({f['path'] for f in model})!=len(model) or 'scene.xml' not in {f['path'] for f in model}:
        raise ContractError('D5.4 private model inventory is duplicate or incomplete')
    return value


def _tree(root,files):
    root=Path(root);actual=set();directories=set()
    for p in root.rglob('*'):
        info=p.lstat();name=p.relative_to(root).as_posix()
        if stat.S_ISDIR(info.st_mode):directories.add(name);continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_mode&0o222:
            raise ContractError('D5.4 support input is linked, writable or special')
        actual.add(name)
    if actual!=set(files) or directories!={p.as_posix() for n in files for p in Path(n).parents if p!=Path('.')}:
        raise ContractError('D5.4 support input inventory changed')
    for name,sha in files.items():FileIdentity(name,sha).verify(root)


def support_command(value):
    check_request(value);base=Path(value['python_root']);dependencies=Path(value['dependencies']);code=Path(value['code'])
    verify_runtime(base,'learner');verify_runtime(dependencies,'support')
    _tree(code,{SOURCE_ROOT.removeprefix('src/')+name:sha for name,sha in SOURCE_PINS})
    _tree(value['model_root'],{f['path']:f['sha256'] for f in value['model_files']})
    libraries=':'.join(str(base/p) for p in ('opt/lib','lib/x86_64-linux-gnu','usr/lib/x86_64-linux-gnu'))
    argv=[str(base/'lib64/ld-linux-x86-64.so.2'),'--library-path',libraries,str(base/'opt/python/bin/python'),'-B',
        '-m','caesrbench.tasks.d5_4_towing.service','--model',str(Path(value['model_root'])/'scene.xml'),
        '--socket',value['rpc_socket'],'--max-calls','500000','--audit',str(Path(value['control_directory'])/'rpc.json')]
    env=dict(PYTHONHOME=str(base/'opt/python'),LD_LIBRARY_PATH=libraries,PYTHONPATH=str(dependencies)+':'+str(code),
        PATH=str(base/'opt/python/bin')+':/usr/bin:/bin',PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1',
        OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',HOME=value['control_directory'],LANG='C.UTF-8')
    return argv,env


def original_process_limits():
    # Exact original pilot.limits: support keeps its original1CPU/2GiB process
    # limit even though the support container reserves15CPU/30GiB.
    os.sched_setaffinity(0,{min(os.sched_getaffinity(0))})
    for kind,value in ((resource.RLIMIT_AS,2*1024**3),(resource.RLIMIT_CPU,EXECUTION_SECONDS),
            (resource.RLIMIT_FSIZE,16*1024**2),(resource.RLIMIT_NOFILE,64),(resource.RLIMIT_CORE,0)):
        resource.setrlimit(kind,(value,value))


def audit(path):
    return validate_audit(read(path))


def validate_audit(row):
    if type(row) is not dict:raise ContractError('Original D5.4 service audit must be an object')
    if (set(row)!={'requests','errors','calls','seconds','quota','max_rss_kib','cpu_s'}
            or row['quota']!=500000 or type(row['requests']) is not int or not 0<=row['requests']<=500001
            or type(row['errors']) is not int or not 0<=row['errors']<=row['requests']):
        raise ContractError('Original D5.4 service audit is malformed')
    if (type(row['calls']) is not dict or type(row['seconds']) is not dict
            or set(row['calls'])!=set(row['seconds']) or not set(row['calls'])<={'step','geometry','point_jacobian','smooth_dynamics'}):
        raise ContractError('Original D5.4 support method inventory changed')
    if any(type(v) is not int or v<0 for v in row['calls'].values()) or sum(row['calls'].values())>row['requests']:
        raise ContractError('Original D5.4 support call counts changed')
    for v in (*row['seconds'].values(),row['max_rss_kib'],row['cpu_s']):
        if type(v) not in (int,float) or not math.isfinite(v) or v<0:raise ContractError('D5.4 support audit has invalid accounting')
    return row


def run_support(value):
    from caesrbench.runtime.cpu_isolation import process_table,track_descendants,surviving_processes,kill_owned
    value=check_request(value)
    if os.getuid()!=1000 or os.getgid()!=1000:raise ContractError('D5.4 support requires nonroot1000')
    directory=Path(value['control_directory'])
    for key in ('python_root','dependencies','code','model_root'):
        root=Path(value[key])
        if directory.is_relative_to(root) or root.is_relative_to(directory):raise ContractError('D5.4 support control aliases immutable inputs')
    rpc=Path(value['rpc_socket']).parent
    if directory.is_relative_to(rpc) or rpc.is_relative_to(directory):raise ContractError('D5.4 support control aliases the shared RPC volume')
    directory.mkdir(parents=False,exist_ok=False)
    started=time.monotonic();deadline=min(started+value['seconds'],started+value['expires_at_unix']-time.time())
    request_sha=digest(value);process=None;identities={};ready=False;healthy=False;reason=None;errors=[];proof=None
    worker=dict(pid=os.getpid(),start=process_start(os.getpid()))
    publish(directory/'started.json',dict(schema=SCHEMA,request_sha256=request_sha,request_id=value['request_id'],
        lease_id=value['lease_id'],worker_process=worker,deadline_monotonic=deadline))
    previous={sig:signal.getsignal(sig) for sig in (signal.SIGTERM,signal.SIGINT)}
    def cancel(*_):
        nonlocal reason
        reason='controller_cancel'
    for sig in previous:signal.signal(sig,cancel)
    try:
        if deadline<=time.monotonic():raise TimeoutError('D5.4 support original deadline already expired')
        argv,env=support_command(value)
        if deadline<=time.monotonic():raise TimeoutError('D5.4 support original deadline expired during verification')
        if reason is not None:raise ContractError('D5.4 support was cancelled before process startup')
        with (directory/'service.log').open('xb') as log:
            process=subprocess.Popen(argv,env=env,cwd=directory,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                close_fds=True,start_new_session=True,preexec_fn=original_process_limits)
            identities[process.pid]=process_start(process.pid)
            startup=min(deadline,time.monotonic()+30)
            while process.poll() is None:
                track_descendants(process_table(),identities)
                now=time.monotonic();socket=Path(value['rpc_socket'])
                if not ready and socket.exists():
                    if not stat.S_ISSOCK(socket.lstat().st_mode):raise ContractError('Original D5.4 support readiness is not a socket')
                    ready=True
                    publish(directory/'ready.json',dict(schema=SCHEMA,request_sha256=request_sha,request_id=value['request_id'],
                        lease_id=value['lease_id'],service_process=dict(pid=process.pid,start=identities[process.pid]),
                        ready_monotonic=now,deadline_monotonic=deadline,original_max_calls=500000))
                stop=directory/'stop.json'
                if stop.exists():
                    message=read(stop)
                    if (set(message)!={'schema','request_id','request_sha256','reason'} or message['schema']!=SCHEMA
                            or message['request_id']!=value['request_id'] or message['request_sha256']!=request_sha
                            or message['reason'] not in ('learner_finished','controller_cancel','activity_deadline')):
                        raise ContractError('D5.4 support stop message belongs to another rollout')
                    # A parent's deadline signal cannot terminate or renew a
                    # still-active original worker clock. The local fixed end
                    # remains authoritative, including an early arrival.
                    if message['reason']!='activity_deadline' or now>=deadline:reason=message['reason']
                if now>=deadline:reason='activity_deadline'
                if not ready and now>=startup:reason='startup_failed'
                if reason is not None:
                    healthy=ready and process.poll() is None;break
                time.sleep(.05)
            if reason is None:reason='service_died'
    except BaseException as exc:
        errors.append(type(exc).__name__);reason=reason or 'infrastructure_error'
    finally:
        end=time.monotonic()+min(value['cleanup_seconds'],13)
        if process is not None:
            try:
                if process.poll() is None:
                    process.terminate()
                    try:process.wait(timeout=min(3,max(.001,end-time.monotonic())))
                    except subprocess.TimeoutExpired:pass
                track_descendants(process_table(),identities)
                for pid,birth in surviving_processes(identities).items():kill_owned(pid,birth)
                process.wait(timeout=max(.001,end-time.monotonic()))
            except BaseException as exc:errors.append('cleanup:'+type(exc).__name__)
        try:survivors=surviving_processes(identities)
        except BaseException as exc:survivors={'unknown':True};errors.append('cleanup:'+type(exc).__name__)
        stopped_observed=time.monotonic()
        clean=not survivors and (process is None or bool(identities) and process.poll() is not None) and time.monotonic()<=end
        if ready and clean and process.returncode==0:
            try:proof=audit(directory/'rpc.json')
            except BaseException as exc:errors.append('audit:'+type(exc).__name__)
        for sig,handler in previous.items():signal.signal(sig,handler)
    final=dict(schema=SCHEMA,request_id=value['request_id'],request_sha256=request_sha,lease_id=value['lease_id'],
        policy_sha256=value['policy_sha256'],worker_process=worker,ready_observed=ready,reason=reason,
        service_healthy_until_stop=healthy and proof is not None and not errors,cleanup_confirmed=clean,
        service_processes={str(pid):birth for pid,birth in identities.items()},surviving_processes=survivors,
        returncode=process.returncode if process is not None else None,audit=proof,errors=errors,
        elapsed_seconds=time.monotonic()-started,qualification_passed=False,
        clock_evidence_schema='harbor-d54-original-activity-clock-v1',started_monotonic=started,
        activity_deadline_monotonic=deadline,process_stop_observed_monotonic=stopped_observed)
    publish(directory/'finished.json',final);return final


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request',type=Path,required=True);parser.add_argument('--request-sha256',required=True)
    args=parser.parse_args(argv)
    if hashlib.sha256(args.request.read_bytes()).hexdigest()!=args.request_sha256:
        raise ContractError('D5.4 trusted support request bytes changed')
    print(json.dumps(run_support(read(args.request))));return 0


if __name__=='__main__':raise SystemExit(main())
