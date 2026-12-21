"""Model-free execution against a copied, declared runtime and explicit mounts."""
import json, os, signal, subprocess, time
from pathlib import Path

def run(bundle, work, public, argv, mounts=(), seconds=1800):
    bundle, work, public = map(lambda p: Path(p).resolve(), (bundle, work, public))
    work.mkdir(parents=True, exist_ok=True)
    (work/'.tmp').mkdir(exist_ok=True)
    cpus = sorted(os.sched_getaffinity(0))[:16]
    cmd = ['taskset', '-c', ','.join(map(str, cpus)), 'bwrap',
           '--ro-bind', str(bundle/'runtime/rootfs'), '/', '--dev', '/dev',
           '--bind', str(work/'.tmp'), '/tmp', '--unshare-all', '--die-with-parent',
           '--new-session', '--clearenv', '--ro-bind', str(bundle/'runtime/extra'), '/opt/share',
           '--ro-bind', str(public), '/public', '--bind', str(work), '/work',
           '--setenv', 'PATH', '/usr/bin:/bin', '--setenv', 'PYTHONPATH', '/public:/opt/share',
           '--setenv', 'LD_LIBRARY_PATH', '/opt/lib:/opt/share/lib',
           '--setenv', 'PYTHONDONTWRITEBYTECODE', '1', '--setenv', 'NUMBA_CACHE_DIR', '/work/.numba',
           '--setenv', 'OPENBLAS_NUM_THREADS', '1', '--setenv', 'OMP_NUM_THREADS', '1',
           '--chdir', '/work']
    for source, target in mounts:
        cmd += ['--ro-bind', str(Path(source).resolve()), target]
    cmd += ['--', *argv]
    env = dict(os.environ); env.pop('LD_PRELOAD', None)
    start = time.monotonic()
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=True, env=env)
    timeout = False
    try:
        out, err = proc.communicate(timeout=seconds)
    except subprocess.TimeoutExpired:
        timeout = True; os.killpg(proc.pid, signal.SIGKILL); out, err = proc.communicate()
    return dict(exit_code=124 if timeout else proc.returncode, timeout=timeout,
                seconds=time.monotonic()-start, argv=argv, cpu_affinity=cpus,
                stdout=out.decode(errors='replace'), stderr=err.decode(errors='replace'))

def write(path, data):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False)+'\n')
