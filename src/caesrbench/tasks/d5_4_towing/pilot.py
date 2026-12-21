"""Host supervisor for the bounded local P4/P5 pilot, never learner-visible.

Linux bubblewrap namespaces + single-process seccomp profile. No host fallback.
Budgets are per rollout, not an agent's total development budget.
"""
import ctypes,errno,hashlib,json,os,resource,shutil,signal,stat,subprocess,sys,tempfile,time,zipfile
from contextlib import contextmanager
from pathlib import Path
import numpy as np
import zlib, lzma
from .validation import validate

BUDGET=dict(wall_s=900,cpu_s=900,address_space_bytes=2*1024**3,
            file_bytes=16*1024**2,work_bytes=64*1024**2,work_files=128,
            support_calls=500000,threads=1)

def digest(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def verify_inventory(root,receipt):
    root=Path(root).resolve()
    files={str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()}
    if files!=set(receipt):raise ValueError('inventory mismatch')
    for name,sha in receipt.items():
        p=root/name
        if p.is_symlink() or not p.resolve().is_relative_to(root) or digest(p)!=sha:raise ValueError('digest/path mismatch: '+name)

def seccomp_file():
    """No child creation, namespace escape or host inspection; fail closed."""
    lib=ctypes.CDLL('libseccomp.so.2',use_errno=True)
    lib.seccomp_init.argtypes=[ctypes.c_uint32];lib.seccomp_init.restype=ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes=[ctypes.c_char_p];lib.seccomp_syscall_resolve_name.restype=ctypes.c_int
    lib.seccomp_rule_add.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_int,ctypes.c_uint]
    lib.seccomp_export_bpf.argtypes=[ctypes.c_void_p,ctypes.c_int];lib.seccomp_release.argtypes=[ctypes.c_void_p]
    ctx=lib.seccomp_init(0x7fff0000)
    if not ctx:raise RuntimeError('seccomp unavailable')
    output=tempfile.TemporaryFile()
    try:
        for name in ('clone','clone3','fork','vfork','unshare','setns','ptrace','process_vm_readv','process_vm_writev','mount','umount2','pivot_root','open_by_handle_at','bpf','perf_event_open','keyctl'):
            nr=lib.seccomp_syscall_resolve_name(name.encode())
            if nr>=0 and lib.seccomp_rule_add(ctx,0x50000|errno.EPERM,nr,0)!=0:raise RuntimeError('seccomp rule failure')
        if lib.seccomp_export_bpf(ctx,output.fileno())!=0:raise RuntimeError('seccomp export failure')
    finally:lib.seccomp_release(ctx)
    output.seek(0);return output

def limits(budget):
    os.sched_setaffinity(0,{min(os.sched_getaffinity(0))})
    for kind,value in ((resource.RLIMIT_AS,budget['address_space_bytes']),
                       (resource.RLIMIT_CPU,budget['cpu_s']),
                       (resource.RLIMIT_FSIZE,budget['file_bytes']),
                       (resource.RLIMIT_NOFILE,64),(resource.RLIMIT_CORE,0)):
        resource.setrlimit(kind,(value,value))

def kill(process):
    if process is None:return
    try:os.killpg(process.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    process.wait(timeout=10)

@contextmanager
def service(model,directory,budget=BUDGET):
    """Identical private service for learner launches and host-only witness."""
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    # Unix sockaddr paths are limited to 108 bytes.
    with tempfile.TemporaryDirectory(prefix='d54rpc-') as rpc:
        socket=Path(rpc)/'support.sock';process=None
        with (directory/'service.log').open('wb') as log:
            try:
                if time.monotonic()>=budget.get('deadline_monotonic',float('inf')):raise TimeoutError('Development deadline reached before support start')
                process=subprocess.Popen([sys.executable,'-m','caesrbench.tasks.d5_4_towing.service',
                    '--model',str(Path(model).resolve()),'--socket',str(socket),
                    '--max-calls',str(budget['support_calls']),'--audit',str((directory/'rpc.json').resolve())],
                    stdout=log,stderr=subprocess.STDOUT,start_new_session=True,preexec_fn=lambda:limits(budget),
                    env=dict(os.environ,PYTHONPATH=os.pathsep.join(sys.path)))
                deadline=min(time.monotonic()+30,budget.get('deadline_monotonic',float('inf')))
                while not socket.exists():
                    if process.poll() is not None or time.monotonic()>deadline:raise RuntimeError('support startup failed')
                    time.sleep(.02)
                yield Path(rpc)
            finally:
                if process and process.poll() is None:
                    process.terminate()
                    try:process.wait(timeout=3)
                    except subprocess.TimeoutExpired:kill(process)
                (directory/'service_cleanup.json').write_text(json.dumps(dict(pid=process.pid if process else None,
                    exited=process is None or process.poll() is not None,returncode=process.returncode if process else None)))

def command(runtime,public,submission,work,rpc,seccomp_fd):
    exe=shutil.which('bwrap')
    if not exe:raise RuntimeError('bubblewrap required')
    return [exe,'--die-with-parent','--new-session','--unshare-all','--cap-drop','ALL','--clearenv',
        '--ro-bind',str(runtime),'/', '--dev','/dev','--remount-ro','/dev',
        '--ro-bind',str(public),'/public','--ro-bind',str(submission),'/submission',
        '--ro-bind',str(rpc),'/rpc','--bind',str(work),'/work','--bind',str(work),'/tmp',
        '--chdir','/work','--setenv','PYTHONHOME','/opt/python','--setenv','LD_LIBRARY_PATH','/opt/lib',
        '--setenv','PYTHONPATH','/public:/submission','--setenv','PATH','/opt/python/bin:/usr/bin:/bin',
        '--setenv','PYTHONDONTWRITEBYTECODE','1','--setenv','OPENBLAS_NUM_THREADS','1',
        '--setenv','OMP_NUM_THREADS','1','--setenv','HOME','/work','--seccomp',str(seccomp_fd)]

def load_prediction(path):
    try:
        return _load_prediction(path)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, zlib.error, lzma.LZMAError) as exc:
        raise ValueError('invalid prediction archive: ' + str(exc)) from exc

def _load_prediction(path):
    """Bound decompression and refuse symlinks/devices before host scoring."""
    path=Path(path)
    if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size>1024**2:raise ValueError('invalid prediction file')
    with zipfile.ZipFile(path) as z:
        members=z.infolist()
        if len(members)!=3 or {i.filename for i in members}!={'time_s.npy','qpos.npy','qvel.npy'}:raise ValueError('invalid archive members')
        if sum(i.file_size for i in members)>128*1024:raise ValueError('expanded prediction too large')
        # Validate NPY header dimensions BEFORE numpy can allocate from an untrusted header.
        for member in members:
            with z.open(member) as f:
                version=np.lib.format.read_magic(f)
                if version!=(1,0):raise ValueError('unsupported NPY version')
                shape,fortran,dtype=np.lib.format.read_array_header_1_0(f,max_header_size=4096)
                expected={'time_s.npy':(121,),'qpos.npy':(121,32),'qvel.npy':(121,30)}[member.filename]
                if shape!=expected or dtype.kind not in 'fi' or dtype.itemsize>8:raise ValueError('invalid array header')
    with np.load(path,allow_pickle=False) as data:return validate({k:data[k] for k in data.files})

def run(root,model,solution,case,out,budget=None):
    root=Path(root).resolve();out=Path(out).resolve();out.mkdir(parents=True,exist_ok=False)
    budget=dict(BUDGET if budget is None else budget)
    # Persist the no-process state before candidate/runtime validation; later
    # service/learner finally blocks replace it with owned-process evidence.
    (out/'execution.json').write_text(json.dumps(dict(status='preparing',cleanup=True,pid=None,cleanup_basis='no_owned_processes_before_validation')))
    (out/'service_cleanup.json').write_text(json.dumps(dict(pid=None,exited=True,reason='no_owned_processes_before_validation')))
    runtime=root/'runtime';public=root/'public'
    manifest=json.loads((runtime/'runtime_manifest.json').read_text())
    verify_inventory(runtime,dict(manifest['files'],**{'runtime_manifest.json':digest(runtime/'runtime_manifest.json')}))
    verify_inventory(public,json.loads((root/'public_manifest.json').read_text()))
    if not case.isidentifier() or not (public/'demos'/case/'task.json').is_file():raise ValueError('invalid case')
    submission=out/'submission'
    from caesrbench.tasks.d5_common.package_io import freeze_component
    package_receipt=freeze_component(solution,submission)
    work=out/'work';work.mkdir();process=None;start=time.monotonic()
    record=dict(case=case,budget=budget,solution_sha256=digest(submission/'solution.py'),submission_files=package_receipt['files'],model_calls=0,
                status='host_error',runtime_manifest_sha256=digest(runtime/'runtime_manifest.json'),
                public_manifest_sha256=digest(root/'public_manifest.json'))
    try:
        if time.monotonic()>=budget.get('deadline_monotonic',float('inf')):
            record['status']='timeout'
            (out/'service_cleanup.json').write_text(json.dumps(dict(pid=None,exited=True,reason='deadline_before_start')))
            return record
        with service(model,out,budget) as rpc,seccomp_file() as profile,(out/'learner.log').open('wb') as log:
            cmd=command(runtime,public,submission,work,rpc,profile.fileno())+[
                '/opt/python/bin/python','/public/runner.py','--case',f'/public/demos/{case}/task.json',
                '--solution','/submission/solution.py','--socket','/rpc/support.sock','--output','/work/prediction.npz']
            process=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,
                pass_fds=(profile.fileno(),),preexec_fn=lambda:limits(budget))
            record['pid']=process.pid
            record['peak_tree_rss_kib']=0;record['sampled_tree_cpu_s']=0.
            while process.poll() is None:
                pending=[process.pid];rss=0;cpu=0.
                while pending:
                    pid=pending.pop()
                    try:
                        pending.extend(map(int,Path(f'/proc/{pid}/task/{pid}/children').read_text().split()))
                        fields=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
                        cpu+=(int(fields[11])+int(fields[12]))/os.sysconf('SC_CLK_TCK')
                        rss+=int(fields[21])*os.sysconf('SC_PAGE_SIZE')//1024
                    except (OSError,ValueError,IndexError):pass
                record['peak_tree_rss_kib']=max(record['peak_tree_rss_kib'],rss)
                record['sampled_tree_cpu_s']=max(record['sampled_tree_cpu_s'],cpu)
                if time.monotonic()>min(start+budget['wall_s'],budget.get('deadline_monotonic',float('inf'))):
                    record['status']='timeout';kill(process);break
                files=[p for p in work.rglob('*') if p.is_file() and not p.is_symlink()]
                if len(files)>budget['work_files'] or sum(p.stat().st_size for p in files)>budget['work_bytes']:
                    record['status']='workspace_budget';kill(process);break
                time.sleep(.05)
            final_files=[p for p in work.rglob('*') if p.is_file() and not p.is_symlink()]
            if record['status']=='host_error' and (len(final_files)>budget['work_files'] or sum(p.stat().st_size for p in final_files)>budget['work_bytes']):record['status']='workspace_budget'
            record['returncode']=process.returncode
            if record['status']=='host_error':
                if process.returncode:record['status']='submission_error'
                else:
                    try:load_prediction(work/'prediction.npz')
                    except (OSError,ValueError,EOFError,zipfile.BadZipFile) as exc:
                        record.update(status='invalid_submission',reason=str(exc))
                    else:record['status']='valid'
    finally:
        kill(process)
        record.update(wall_s=time.monotonic()-start,cleanup=process is None or process.poll() is not None)
        (out/'execution.json').write_text(json.dumps(record,indent=2)+'\n')
    return record

def run_and_score(root,model,solution,case,out,truth,atlas,config,budget=None):
    """Host inputs are explicit; reference errors are never learner failures."""
    from .scoring import SurfaceScorer
    reference=validate(truth)
    scorer=SurfaceScorer(model,atlas,config)
    record=run(root,model,solution,case,out,budget)
    if record['status']=='valid':result=scorer.score(load_prediction(Path(out)/'work/prediction.npz'),reference)
    else:result=dict(valid=False,score=0.,status=record['status'])
    (Path(out)/'score.json').write_text(json.dumps(result,indent=2)+'\n')
    return dict(execution=record,score=result)


def main():
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('root','model','solution','case','out','truth','atlas','config'):p.add_argument('--'+name,required=True)
    a=p.parse_args()
    with np.load(a.truth,allow_pickle=False) as data:truth=dict(data)
    with np.load(a.atlas,allow_pickle=False) as data:atlas=dict(data)
    result=run_and_score(a.root,a.model,a.solution,a.case,a.out,truth,atlas,json.loads(Path(a.config).read_text()))
    print(json.dumps(result,indent=2))

if __name__=='__main__':main()
