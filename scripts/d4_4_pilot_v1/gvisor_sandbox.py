"""Explicit pinned gVisor alternative for D4.4; never a silent fallback.

Preserves the task's original seccomp program, mounts and monitored resource
limits. Guest /proc is supplied by gVisor, never bound from the host.
"""
import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import tempfile
import time

import psutil

from caesrbench.runtime.cpu_isolation import RUNSC_SHA256


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def validate_profile(profile):
    if profile.get('backend') != 'gvisor' or profile.get('schema') != 'd44-gvisor-1':
        raise ValueError('Explicit supported D4.4 gVisor profile required')
    root = Path(profile['root']).resolve(strict=True)
    files = profile['files']
    if files.get('runsc') != RUNSC_SHA256 or not any(p.startswith('gvisor-bin/') for p in files):
        raise ValueError('Pinned runsc and sidecar inventory required')
    actual = {str(p.relative_to(root)): sha(p) for p in root.rglob('*') if p.is_file()}
    if actual != files:
        raise ValueError('Pinned D4.4 gVisor runtime changed')
    return root / 'runsc'


def specification(state, work, public, argv, *, runtime, packages, seccomp, gpu_uuid,
                  gpu_device_minor, limits, extra_mounts=(), gpu=True, submission=None):
    state, work = Path(state), Path(work).resolve()
    root = state / 'rootfs'; root.mkdir()
    mounts = []

    def bind(source, target, readonly=True):
        source = Path(source).resolve(strict=True)
        relative = Path(target).relative_to('/')
        if '..' in relative.parts or not relative.parts:
            raise ValueError('Invalid trusted mount destination')
        destination = root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():destination.mkdir(exist_ok=True)
        else:destination.touch(exist_ok=True)
        mounts.append(dict(source=str(source), destination=target, type='bind',
                           options=['rbind', 'ro' if readonly else 'rw', 'nosuid', 'nodev']))

    for name in ('usr', 'bin', 'lib', 'lib64', 'opt/python', 'opt/lib', 'opt/cuda'):
        bind(Path(runtime) / name, '/' + name)
    bind(packages, '/opt/packages'); bind(public, '/public')
    bind(Path(__file__).with_name('gvisor_exec.py'), '/trusted/gvisor_exec.py')
    bind(seccomp, '/trusted/seccomp.bpf')
    (work / '.tmp').mkdir(parents=True, exist_ok=True)
    bind(work, '/work', False); bind(work / '.tmp', '/tmp', False)
    for source, target in extra_mounts:bind(source, target)
    if submission is not None:
        bind(submission, '/submission'); bind(submission, '/work/submission')
    # Expose only the same pinned compute driver libraries as the native path.
    for path in Path('/usr/lib/x86_64-linux-gnu').glob('lib*.so*'):
        if path.name.startswith(('libcuda.so', 'libnvidia-ptxjitcompiler', 'libnvidia-nvvm', 'libnvidia-gpucomp')):
            bind(path, '/opt/driver/' + path.name)
    for name in ('proc', 'sys', 'dev'):(root / name).mkdir(exist_ok=True)
    mounts.extend([dict(destination='/proc', type='proc', source='proc'),
                   dict(destination='/sys', type='sysfs', source='sysfs', options=['ro'])])
    devices = []
    if gpu:
        for path in ['/dev/nvidia' + str(gpu_device_minor), '/dev/nvidiactl', '/dev/nvidia-uvm']:
            info = Path(path).lstat()
            if not stat.S_ISCHR(info.st_mode):raise ValueError('Expected an NVIDIA character device')
            devices.append(dict(path=path, type='c', major=os.major(info.st_rdev), minor=os.minor(info.st_rdev),
                                fileMode=0o666, uid=0, gid=0))
    from caesrbench.tasks.c2_common.submission import MAX_SUBMISSION_BYTES
    file_limit = limits['file_bytes'] if submission is not None else MAX_SUBMISSION_BYTES
    return dict(ociVersion='1.0.2', root=dict(path=str(root), readonly=True),
                process=dict(terminal=False, user=dict(uid=0, gid=0),
                             args=['/usr/bin/python3', '-I', '-S', '/trusted/gvisor_exec.py',
                                   str(limits['processes']), *argv], cwd='/work',
                             env=['PATH=/public:/usr/bin:/bin:/opt/cuda/bin',
                                  'LD_LIBRARY_PATH=/opt/driver:/opt/cuda/lib64:/opt/lib',
                                  'PYTHONPATH=/public:/opt/packages', 'HOME=/work',
                                  'TI_OFFLINE_CACHE_FILE_PATH=/work/.cache/taichi',
                                  'OPENBLAS_NUM_THREADS=1', 'OMP_NUM_THREADS=1',
                                  'CUDA_VISIBLE_DEVICES=' + gpu_uuid],
                             noNewPrivileges=True,
                             capabilities={k: [] for k in ('bounding','effective','inheritable','permitted','ambient')},
                             rlimits=[dict(type='RLIMIT_FSIZE', soft=file_limit, hard=file_limit)]),
                mounts=mounts, linux=dict(namespaces=[dict(type='network')], devices=devices))


def run(profile, work, public, argv, seconds, *, runtime, packages, seccomp, cpus,
        gpu_uuid, gpu_device_minor, limits, workspace_usage, extra_mounts=(), gpu=True, submission=None):
    binary = validate_profile(profile)
    from caesrbench.tasks.c2_common.submission import MAX_SUBMISSION_BYTES
    started = time.monotonic(); reason = None; peak = 0; tracked = {}; last_disk = started
    with tempfile.TemporaryDirectory(prefix='d44-gvisor-') as temporary, \
            tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        state = Path(temporary)
        spec = specification(state, work, public, argv, runtime=runtime, packages=packages, seccomp=seccomp,
                             gpu_uuid=gpu_uuid, gpu_device_minor=gpu_device_minor, limits=limits,
                             extra_mounts=extra_mounts, gpu=gpu, submission=submission)
        (state / 'config.json').write_text(json.dumps(spec))
        command = ['taskset', '-c', ','.join(map(str, cpus)), str(binary), '--rootless',
                   '--root=' + str(state/'state'), '--shared-root=' + str(state/'shared'),
                   '--host-settings=ignore', '--network=none', '--host-uds=none', '--platform=systrap',
                   '--overlay2=none', '--nvproxy-allowed-driver-capabilities=compute,utility',
                   'run', '--bundle=' + str(state), 'd44']
        proc = subprocess.Popen(command, stdout=stdout, stderr=stderr, start_new_session=True,
                                env={'PATH':'/usr/bin:/bin', 'LANG':'C', 'GOMAXPROCS':str(len(cpus))})
        owned = psutil.Process(proc.pid); tracked[(owned.pid,owned.create_time())] = owned
        try:
            while proc.poll() is None:
                if time.monotonic() - started > seconds:reason = 'timeout'
                for process in list(tracked.values()):
                    try:
                        for child in process.children(recursive=True):tracked[(child.pid,child.create_time())] = child
                    except psutil.NoSuchProcess:pass
                rss = 0; count = 0
                for process in tracked.values():
                    try:
                        if not process.is_running() or process.status()==psutil.STATUS_ZOMBIE:continue
                        count += 1; rss += process.memory_info().rss
                        if not set(process.cpu_affinity()) <= set(cpus):reason = 'CPU affinity'
                    except psutil.NoSuchProcess:pass
                peak = max(peak, rss)
                if rss > limits['ram_bytes']:reason = 'memory'
                if count > limits['processes']:reason = 'process_count'
                if stdout.tell() > 16*1024**2 or stderr.tell() > 16*1024**2:reason = 'output'
                if time.monotonic() - last_disk > .5:
                    usage = workspace_usage(work)
                    if (usage['bytes']-usage['submission_bytes'] > limits['work_bytes'] or
                            usage['scratch_entries'] > 30000 or usage['submission_bytes'] > MAX_SUBMISSION_BYTES or
                            usage['oversized_scratch']):reason = 'workspace'
                    last_disk = time.monotonic()
                if reason:break
                time.sleep(.05)
        finally:
            # Retain creation-time identities across samples and clean on exceptions too.
            for process in reversed(list(tracked.values())):
                try:
                    if process.is_running() and process.status()!=psutil.STATUS_ZOMBIE:process.kill()
                except psutil.NoSuchProcess:pass
            if proc.poll() is None:
                try:os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:pass
            proc.wait()
            psutil.wait_procs(list(tracked.values()), timeout=5)
            survivors=[]
            for process in tracked.values():
                try:
                    if process.is_running() and process.status()!=psutil.STATUS_ZOMBIE:survivors.append(process.pid)
                except psutil.NoSuchProcess:pass
            if survivors:raise RuntimeError('Owned gVisor cleanup unconfirmed: '+str(survivors))
        stdout.seek(0); stderr.seek(0)
        return dict(backend='gvisor', cleanup_confirmed=True, owned_processes=[p.pid for p in tracked.values()],
                    exit_code=(124 if reason=='timeout' else 125) if reason else proc.returncode,
                    stdout=stdout.read(16*1024**2).decode(errors='replace'),
                    stderr=stderr.read(16*1024**2).decode(errors='replace'), limit=reason,
                    seconds=time.monotonic()-started, peak_rss_bytes=peak)
