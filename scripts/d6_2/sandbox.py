"""Local isolated numerical execution; no repository, truth, credentials or network."""
import os, signal, subprocess, time, tempfile
import psutil
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from caesrbench.tasks.d6_common.evaluation import workspace_limit_reason
from caesrbench.tasks.d6_common.lifecycle import cleanup_process_group
from pathlib import Path

def run(work, public, argv, seconds=900, *, readonly_submission=False):
    if argv and argv[0]=='c2-public-test':argv=['python3','/public/c2_tools.py','run-demo',*argv[1:]]
    runtime = Path(public).resolve().parent / 'runtime'
    work, public, runtime = map(lambda x: Path(x).resolve(), (work, public, runtime))
    work.mkdir(parents=True, exist_ok=True)
    (work / '.tmp').mkdir(exist_ok=True)
    cmd = ['bwrap', '--unshare-all', '--die-with-parent', '--new-session', '--clearenv', '--tmpfs', '/', '--dev', '/dev']
    for name in ['/usr', '/bin', '/lib', '/lib64']:
        cmd += ['--ro-bind', name, name]
    cmd += ['--ro-bind', str(runtime), '/runtime', '--ro-bind', str(public), '/public', '--bind', str(work), '/work', '--bind', str(work / '.tmp'), '/tmp']
    for k, v in dict(PATH='/runtime/bin:/usr/bin:/bin', PYTHONPATH='/public', LD_LIBRARY_PATH='/runtime/lib:/usr/lib/x86_64-linux-gnu/blas:/usr/lib/x86_64-linux-gnu/lapack', HOME='/work', OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', PYTHONDONTWRITEBYTECODE='1').items():
        cmd += ['--setenv', k, v]
    if readonly_submission:cmd+=['--ro-bind',str(work/'submission'),'/work/submission']
    cmd += ['--chdir', '/work', '--', *argv]
    env = dict(os.environ)
    env.pop('LD_PRELOAD', None)
    allowed = set(sorted(os.sched_getaffinity(0))[:16])
    affinity = ','.join(map(str, sorted(allowed)))
    cmd = ['taskset', '-c', affinity, *cmd]
    start = time.monotonic()
    reason = None
    peak = 0
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        p = subprocess.Popen(cmd, stdout=stdout, stderr=stderr, start_new_session=True, env=env)
        last_disk = start
        children = []
        while p.poll() is None:
            if time.monotonic() - start > seconds:
                reason = 'timeout'
            try:
                children = psutil.Process(p.pid).children(recursive=True)
                memory = sum((c.memory_info().rss for c in children if c.is_running()))
                peak = max(peak, memory)
                if memory > 16 * 1024 ** 3:
                    reason = 'memory limit'
                if len(children) > 128:
                    reason = 'process limit'
                if any((not set(c.cpu_affinity()) <= allowed for c in children if c.is_running())):
                    reason = 'CPU affinity limit'
            except psutil.NoSuchProcess:
                pass
            if time.monotonic() - last_disk > 2:
                reason = workspace_limit_reason(work) or reason
                last_disk = time.monotonic()
            if reason:
                for child in reversed(children):
                    try:
                        child.kill()
                    except psutil.NoSuchProcess:
                        pass
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                break
            time.sleep(0.1)
        p.wait();cleanup=cleanup_process_group(p,children);reason=workspace_limit_reason(work) or reason
        for child in reversed(children):
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        stdout.seek(0)
        stderr.seek(0)
        a = stdout.read(16 * 1024 ** 2)
        b = stderr.read(16 * 1024 ** 2)
    return dict(exit_code=(124 if reason == 'timeout' else 125) if reason else p.returncode, stdout=a.decode(errors='replace'), stderr=b.decode(errors='replace'), seconds=time.monotonic() - start, resource_limit=reason, peak_rss_bytes=peak,cpu_affinity=sorted(allowed),concurrency_profile="serial/shared affinity", output_limit_bytes=16 * 1024 ** 2,cleanup_confirmed=cleanup)

def write(path, value):
    import json
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n')

def sha(path):
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
