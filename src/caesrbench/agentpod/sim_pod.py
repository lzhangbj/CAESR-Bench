"""Standing C3 simulator Pod for the agent-in-Pod harness.

A trusted Pod (one container, GPU as the task needs) that holds the unchanged
C3 simulator service and the network front end (:mod:`sim_front`). The host
controller drives it with short ``kubectl exec`` calls, exactly like the
existing native C3 route did (same image, same private layout, same loader
command line): the prepared runtime is streamed in with tar, the original
``session server`` listens on loopback with mutual TLS, and the front end is the
only thing the agent Pod is allowed to reach.

Private layout (unchanged from ``c3_runtime_variants.roles_for``):
``/runtime`` base runtime, ``/runtime/public``, ``/workspace/session/c3-private/
{src,site-packages,blender,tls}``, ``/workspace/session/c3-native``. The front end
lives in ``/workspace/session/c3-private/front`` (root-only config with tokens).
"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import shlex
import tarfile
import time
from pathlib import Path

from caesrbench.agentpod import load_slots, podspec
from caesrbench.agentpod.backend_common import PodBackend, KubeError
# queue + node-pool rule (Kubernetes only; nothing without a cluster scheduler)
from caesrbench.agentpod.backend import apply_placement, placement_errors, placement_spec_fields

PRIVATE = '/workspace/session/c3-private'
NATIVE = '/workspace/session/c3-native'
# Where the host's NVIDIA Container Toolkit injects the driver libraries (libcuda, libEGL_nvidia,
# libnvidia-*). Last in the simulator's library path: a runtime that still bundles the driver in
# NATIVE/lib finds its own copies first; a public runtime without them finds the host's.
HOST_DRIVER_LIB = '/usr/lib/x86_64-linux-gnu'
SERVICE_LIBRARY_PATH = f'{NATIVE}/lib:/runtime/opt/lib:{HOST_DRIVER_LIB}'
FRONT_DIR = PRIVATE + '/front'
FRONT_CONFIG = FRONT_DIR + '/config.json'
FRONT_SOURCE = FRONT_DIR + '/sim_front.py'
SERVER_PORT = 9443
FRONT_PORT = 7443
CONTAINER = 'sim'
WORK_VOLUME = 'ws'
H100_SELECTOR = {'nvidia.com/gpu.product': 'NVIDIA-H100-80GB-HBM3'}
# Agent-only GPU stacks in the shared base runtime; the simulator never imports them.
AGENT_ONLY_SITE = ('torch', 'nvidia', 'triton', 'cusparselt')
SITE = 'opt/python/lib/python3.12/site-packages'
# End-of-development evidence copy: the simulator may still be rewriting a
# file (world-audit.json is rewritten non-atomically after the __terminate reply), so
# SimCompanion.stop retries the one-archive copy and then copies file by file.
STOP_COLLECT_ATTEMPTS = 3
COLLECT_RETRY_WAIT = 2.0
STOP_COLLECT_TIME_LIMIT = 600.0            # whole end-of-development copy, seconds
COLLECT_TIME_LIMIT_REASON = 'collect time limit'
COLLECT_MIN_COMMAND_SECONDS = 1.0          # less time left than this: no further command

# Detached service start with /usr/bin/python3 of the image (same as c3_pair_run.START).
START = r'''import json,os,pathlib,subprocess,sys
c=json.loads(sys.argv[1]);root=pathlib.Path(c['dir']);root.mkdir(parents=True,exist_ok=True)
env={k:os.environ[k] for k in ('PATH','NVIDIA_VISIBLE_DEVICES','CUDA_VISIBLE_DEVICES','NVIDIA_DRIVER_CAPABILITIES') if k in os.environ};env.update(c['env'])
log=open(root/(c['label']+'.log'),'ab',buffering=0)
p=subprocess.Popen(c['argv'],env=env,cwd=str(root),stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
f=pathlib.Path('/proc',str(p.pid),'stat').read_text().rpartition(')')[2].split()
print(json.dumps({'pid':p.pid,'start':int(f[19]),'label':c['label']}))
'''

VALIDATE = r'''import json,sys
from caesrbench.tasks.c3_common import wave1_profiles as p
try:
    rows=p.submission_module(sys.argv[1]).validate(sys.argv[2])
    print('WB_VALIDATE='+json.dumps({'ok':True,'rows':len(rows)}))
except Exception as e:
    print('WB_VALIDATE='+json.dumps({'ok':False,'reason':(type(e).__name__+': '+str(e))[:500]}))
'''


def build_sim_pod(*, name: str, order_id: str, labels: dict | None = None,
                  image: str = podspec.DEFAULT_IMAGE, cpu='16', memory='32Gi', gpu_count: int = 1,
                  node_selector: dict | None = None, storage: str = '16Gi',
                  active_deadline_seconds: int = 4 * 3600, queue: str = 'training',
                  exclude_nodes=()) -> dict:
    if not name.startswith(podspec.NAME_PREFIX):
        raise ValueError(f'pod name must start with {podspec.NAME_PREFIX!r}')
    pod_labels = {**(labels or {}), podspec.LABEL_KEY: order_id, 'caesrbench-agentpod-role': 'simulator'}
    res = {'cpu': str(cpu), 'memory': str(memory), 'ephemeral-storage': '2Gi'}
    if gpu_count:
        res[podspec.GPU_RESOURCE] = str(int(gpu_count))
    spec = {
        'restartPolicy': 'Never',
        'automountServiceAccountToken': False,
        'enableServiceLinks': False,
        'hostNetwork': False, 'hostPID': False, 'hostIPC': False,
        'terminationGracePeriodSeconds': 5,
        'activeDeadlineSeconds': int(active_deadline_seconds),
        'securityContext': {'seccompProfile': {'type': 'RuntimeDefault'}},
        **placement_spec_fields(),
        'volumes': [
            {'name': WORK_VOLUME, 'ephemeral': {'volumeClaimTemplate': {
                'metadata': {'labels': dict(pod_labels)},
                'spec': {'accessModes': ['ReadWriteOnce'], 'storageClassName': podspec.STORAGE_CLASS,
                         'resources': {'requests': {'storage': str(storage)}}}}}},
            {'name': 'shm', 'emptyDir': {'medium': 'Memory', 'sizeLimit': '1Gi'}}],
        'containers': [{
            'name': CONTAINER, 'image': image, 'imagePullPolicy': 'IfNotPresent',
            'command': ['/bin/sh', '-c', podspec.IDLE_SCRIPT],
            'env': [{'name': 'NVIDIA_DRIVER_CAPABILITIES', 'value': 'compute,utility,graphics'}],
            'ports': [{'containerPort': FRONT_PORT, 'protocol': 'TCP', 'name': 'c3-front'}],
            'resources': {'requests': dict(res), 'limits': dict(res)},
            # Trusted service container: root inside its own Pod (as the native C3
            # route), but no privilege, no escalation, no service-account token.
            'securityContext': {'runAsUser': 0, 'privileged': False, 'allowPrivilegeEscalation': False},
            'volumeMounts': [{'name': WORK_VOLUME, 'mountPath': '/workspace', 'subPath': 'workspace'},
                             {'name': WORK_VOLUME, 'mountPath': '/runtime', 'subPath': 'runtime'},
                             {'name': 'shm', 'mountPath': '/dev/shm'}]}],
    }
    if exclude_nodes and 'affinity' in spec:
        spec['affinity']['nodeAffinity']['requiredDuringSchedulingIgnoredDuringExecution'][
            'nodeSelectorTerms'][0]['matchExpressions'].append(
            {'key': 'kubernetes.io/hostname', 'operator': 'NotIn', 'values': sorted(exclude_nodes)})
    if node_selector:
        spec['nodeSelector'] = dict(node_selector)
    pod = {'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {'name': name, 'labels': pod_labels}, 'spec': spec}
    # Shared exclusion as its own NotIn term next to the caller's ``exclude_nodes``.
    from caesrbench.agentpod import nodes as node_exclusion
    node_exclusion.apply_exclusion(pod, node_exclusion.excluded_nodes())
    pod['metadata']['annotations'][node_exclusion.ANNOTATION] = ','.join(
        sorted({*node_exclusion.excluded_nodes(), *(exclude_nodes if 'affinity' in spec else ())}))
    return apply_placement(pod, queue)


def check_sim_pod(pod: dict) -> list[str]:
    errs = placement_errors(pod)   # queue, priority and pool rule (Kubernetes only)
    s = pod.get('spec') or {}
    if s.get('automountServiceAccountToken') is not False:
        errs.append('service-account token')
    if s.get('enableServiceLinks') is not False:
        errs.append('service links')
    for k in ('hostNetwork', 'hostPID', 'hostIPC', 'shareProcessNamespace'):
        if s.get(k):
            errs.append(k)
    for v in s.get('volumes') or []:
        if set(v) - {'name'} - {'ephemeral', 'emptyDir'}:
            errs.append('volume ' + str(v.get('name')))
    for c in s.get('containers') or []:
        sc = c.get('securityContext') or {}
        if sc.get('privileged') or sc.get('allowPrivilegeEscalation') is not False:
            errs.append('privilege ' + c.get('name', '?'))
        if (sc.get('capabilities') or {}).get('add'):
            errs.append('added capabilities')
        for p in c.get('ports') or []:
            if p.get('hostPort'):
                errs.append('hostPort')
    inits = s.get('initContainers') or []
    # Only allowed init container: the offline firewall of an evaluation Pod
    # (``evaluate_common.offline_firewall``): empty egress list, NET_ADMIN only.
    # Either firewall method (``podspec.resolve_fw_mode``): apt script on the Pod image, or the
    # rules-only script in the kube-proxy image without volumes.
    fw_commands = (['/bin/sh', '-c', podspec.FIREWALL_SCRIPT], ['/bin/sh', '-c', podspec.FIREWALL_RULES_SCRIPT])
    for c in inits:
        sc = c.get('securityContext') or {}
        if (len(inits) != 1 or c.get('name') != podspec.FIREWALL_CONTAINER
                or c.get('command') not in fw_commands
                or (c.get('command') == fw_commands[1] and (c.get('volumeMounts') or c.get('image') != podspec.FW_IMAGE))
                or c.get('env') != [{'name': 'WB_EGRESS', 'value': ''}]
                or sc.get('privileged') or sc.get('allowPrivilegeEscalation') is not False
                or set((sc.get('capabilities') or {}).get('add') or []) - {'NET_ADMIN'}
                or c.get('restartPolicy') == 'Always'):
            errs.append('init containers')
            break
    return errs


def _clock() -> float:
    return time.monotonic()


class _Deadline:
    """Time limit of one :meth:`SimPod.collect` (None: no limit). Reads :func:`_clock`."""

    def __init__(self, limit: float | None):
        self.limit, self.start = limit, _clock()

    def left(self) -> float | None:
        return None if self.limit is None else self.limit - (_clock() - self.start)

    def used_up(self) -> bool:
        left = self.left()
        return left is not None and left < COLLECT_MIN_COMMAND_SECONDS

    def cap(self, seconds: float) -> float:
        left = self.left()
        return seconds if left is None or left >= seconds else left

    def sleep(self, seconds: float) -> None:
        left = self.left()
        time.sleep(seconds if left is None else max(0.0, min(seconds, left)))

    def elapsed(self) -> float:
        return round(_clock() - self.start, 3)


def _exec_error(out) -> str:
    """Short record of a failed in-Pod command: exit code and the end of standard error."""
    return f'rc={out.returncode}: ' + (out.stderr or b'').decode(errors='replace').strip()[-300:]


def tar_writer(root: Path, skip=()):
    """Stream ``root`` (files, dirs, symlinks; modes kept) leaving out relative paths in ``skip``."""
    root = Path(root)
    skip = {s.strip('/') for s in skip}

    def writer(fobj):
        with tarfile.open(fileobj=fobj, mode='w|', format=tarfile.PAX_FORMAT) as tf:
            for dirpath, dirnames, filenames in os.walk(root):
                rel_dir = Path(dirpath).relative_to(root)
                dirnames[:] = sorted(d for d in dirnames if d != '__pycache__'
                                     and (rel_dir / d).as_posix() not in skip)
                for name in sorted(filenames) + [d for d in dirnames if (Path(dirpath) / d).is_symlink()]:
                    p = Path(dirpath) / name
                    rel = (rel_dir / name).as_posix()
                    if rel in skip:
                        continue
                    info = tf.gettarinfo(str(p), arcname=rel)
                    info.uid = info.gid = 0
                    info.uname = info.gname = ''
                    if info.isreg():
                        with p.open('rb') as f:
                            tf.addfile(info, f)
                    elif info.issym():
                        tf.addfile(info)
    return writer


def python_argv(*args: str) -> list[str]:
    """Original native loader line (``c3_runtime_native.service_command``)."""
    return [NATIVE + '/lib/ld-linux-x86-64.so.2', '--library-path', SERVICE_LIBRARY_PATH,
            '/runtime/opt/python/bin/python', *args]


def service_env() -> dict:
    """Original development_simulator environment (``service_command``)."""
    return dict(PYTHONHOME='/runtime/opt/python', PYTHONPATH=PRIVATE + '/src:' + PRIVATE + '/site-packages',
                LD_LIBRARY_PATH=SERVICE_LIBRARY_PATH, PYTHONDONTWRITEBYTECODE='1',
                PYTHONNOUSERSITE='1', OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1',
                TMPDIR=PRIVATE + '/tmp', LC_ALL='C', MUJOCO_GL='egl',
                __EGL_VENDOR_LIBRARY_FILENAMES=NATIVE + '/egl_vendor.json')


def blender_config() -> dict:
    return dict(blender=NATIVE + '/bin/blender', blender_lib=NATIVE + '/lib')


class SimPod:
    """Host-side handle of one created simulator Pod."""

    collect_report: dict | None = None   # how the last collect() copied

    def __init__(self, kube: PodBackend, name: str, uid: str, prepared_runtime: Path, *,
                 skip_site: tuple | None = None, overlay_sets: tuple = ()):
        """``skip_site``: site-packages left out of the base runtime upload (default
        :data:`AGENT_ONLY_SITE`: the GPU stacks only the agent uses). Pass ``()`` for a task whose
        simulator imports torch (D9.2: ``d9_2_load_passage/locomotion.py``). ``overlay_sets``:
        simulator source overlay sets (:mod:`tasks.c3_sim_overlay`); empty (default): none."""
        self.kube, self.name, self.uid = kube, name, uid
        self.runtime = Path(prepared_runtime)
        self.skip_site = tuple(AGENT_ONLY_SITE if skip_site is None else skip_site)
        self.overlay_sets = tuple(overlay_sets or ())
        self.processes: dict = {}

    # ---- plumbing
    def exec(self, argv, *, stdin: bytes | None = None, timeout: float = 120):
        return self.kube.exec(self.name, list(argv), stdin=stdin, timeout=timeout, container=CONTAINER)

    def sh(self, script: str, *args: str, stdin: bytes | None = None, timeout: float = 120):
        return self.exec(['sh', '-c', script, 'wb', *args], stdin=stdin, timeout=timeout)

    def _ok(self, out, what):
        if out.returncode != 0:
            raise KubeError(f'{what} failed (rc={out.returncode}): '
                            f'{(out.stderr or b"").decode(errors="replace")[-800:]}')
        return out

    def upload_tree(self, source: Path, dest: str, skip=(), timeout: float = 1800, *,
                    slot: bool | None = None) -> dict:
        """Stream ``source`` to ``dest``. ``slot``: take a host-wide load slot (:mod:`load_slots`)
        for the transfer; None (default) takes one only above ``LARGE_TRANSFER_BYTES``; False
        when the caller already holds one."""
        if slot is None:
            slot = load_slots.tree_bytes(source) > load_slots.LARGE_TRANSFER_BYTES
        held = load_slots.load_slot(f'sim upload {self.name} {dest}') if slot else contextlib.nullcontext()
        with held as info:
            t = time.monotonic()
            out = self.kube.exec_stream_in(
                self.name, ['sh', '-c', f'mkdir -p {shlex.quote(dest)} && tar -xf - -C {shlex.quote(dest)} '
                            '--no-same-owner'],
                tar_writer(source, skip), timeout=timeout, container=CONTAINER)
        self._ok(out, f'upload {source} -> {dest}')
        rec = {'source': str(source), 'dest': dest, 'seconds': round(time.monotonic() - t, 2),
               'skip': sorted(skip)}
        if info is not None:
            rec['load_slot'] = info.evidence()
        return rec

    def put_private(self, path: str, data: bytes, mode: str = '600') -> None:
        """Write ``data`` (may hold secrets) through exec stdin; never argv."""
        self._ok(self.sh('umask 077; mkdir -p "$(dirname "$1")" && cat > "$1.tmp" && chmod "$2" "$1.tmp" '
                         '&& mv "$1.tmp" "$1"', path, mode, stdin=data, timeout=60), f'write {path}')

    # ---- installation
    def overlay_source(self) -> Path:
        """The frozen simulator source directory uploaded to ``PRIVATE/src``."""
        return self.runtime / 'services/development_simulator/src'

    def overlay_plan(self):
        """Host-side check of the overlay sets against :meth:`overlay_source` (raises
        ``c3_sim_overlay.OverlayError``); None without sets."""
        if not self.overlay_sets:
            return None
        from caesrbench.agentpod.tasks import c3_sim_overlay
        return c3_sim_overlay.resolve(self.overlay_sets, self.overlay_source())

    def apply_overlay(self, plan, log=None) -> list[dict]:
        """Write each overlay file (whole file, atomic) to ``PRIVATE/src/<rel>``, read all sha256
        back in the Pod with one command; one record per file."""
        if not plan:
            return []
        for f in plan.files:
            self.put_private(f'{PRIVATE}/src/{f.rel}', f.data, '644')
        rels = [f.rel for f in plan.files]
        got = self._ok(self.sh('cd "$1" && shift && sha256sum -- "$@"', PRIVATE + '/src', *rels),
                       'overlay read-back')
        pod = {}
        for line in got.stdout.decode(errors='replace').splitlines():
            h, _, n = line.partition('  ')
            pod[n] = h
        out = []
        for f in plan.files:
            rec = {'kind': 'sim_overlay', 'set': f.set, 'path': f.rel, 'dest': f'{PRIVATE}/src/{f.rel}',
                   'replaces_sha256': f.replaces_sha256, 'sha256': f.sha256, 'pod_sha256': pod.get(f.rel)}
            out.append(rec)
            if log:
                log(rec)
        bad = [r['path'] for r in out if r['pod_sha256'] != r['sha256']]
        if bad:
            raise KubeError(f'overlay read-back sha256 differs for {bad}')
        return out

    def upload_runtime(self, log=None) -> list[dict]:
        plan = self.overlay_plan()      # before any upload: a frozen-base mismatch refuses here
        r = self.runtime
        steps = [(r / 'payload/base_runtime', '/runtime', tuple(f'{SITE}/{n}' for n in self.skip_site)),
                 (r / 'payload/public', '/runtime/public', ()),
                 (r / 'services/development_simulator/src', PRIVATE + '/src', ()),
                 (r / 'payload/simulator/site-packages', PRIVATE + '/site-packages', ()),
                 (r / 'payload/simulator/blender', PRIVATE + '/blender', ()),
                 (r / 'native', NATIVE, ())]
        out = []
        with load_slots.load_slot(f'sim runtime {self.name}') as slot:   # one slot for the whole runtime
            for source, dest, skip in steps:
                rec = self.upload_tree(source, dest, skip, slot=False)
                out.append(rec)
                if log:
                    log(rec)
        out.append({'kind': 'load_slot', 'load_slot': slot.evidence()})
        if log:
            log(out[-1])
        self._ok(self.sh(f'mkdir -p {PRIVATE}/tmp {FRONT_DIR} && chmod 700 {PRIVATE} {FRONT_DIR}'), 'mkdir')
        out.extend(self.apply_overlay(plan, log))
        return out

    def install_tls(self, host_tmp: Path) -> None:
        """Fresh CA/server/client certificates, generated on the host and kept only in this Pod."""
        from caesrbench.tasks.c3_common.session import _certificates
        import tempfile, shutil
        tmp = Path(tempfile.mkdtemp(prefix='.tls-', dir=host_tmp))
        try:
            certs = tmp / 'certs'
            _certificates(certs)
            for name in ('ca.crt', 'server.crt', 'server.key', 'client.crt', 'client.key'):
                self.put_private(f'{PRIVATE}/tls/{name}', (certs / name).read_bytes())
            self._ok(self.sh(f'chmod 700 {PRIVATE}/tls'), 'chmod tls')
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def preflight_render(self, timeout: float | None = None) -> dict:
        """Pre-flight Blender EEVEE render of the default scene with the bridge's loader and
        environment (:func:`tasks.c3_simstart.preflight_render`); the runtime must be uploaded."""
        from caesrbench.agentpod.tasks import c3_simstart
        rec = c3_simstart.preflight_render(self, c3_simstart.PREFLIGHT_SECONDS if timeout is None else timeout)
        # Docker backend (one host): the failed GPU is avoided by the next simulator lease of this process;
        # a Kubernetes retry moves to another node instead (Kube has no such hook).
        hook = getattr(type(self.kube), 'gpu_preflight_failed', None)     # a class method only (no mock attribute)
        if not rec.get('ok') and callable(hook):
            try:
                rec['docker_gpus_avoided'] = list(hook(self.kube, self.uid, rec.get('gpu_uuid')))
            except Exception as exc:  # noqa: BLE001 - bookkeeping must not change the pre-flight result
                rec['docker_gpus_avoided_error'] = f'{type(exc).__name__}: {exc}'[:300]
        return rec

    # ---- processes
    def start(self, label: str, argv, env: dict) -> dict:
        out = self._ok(self.exec(['/usr/bin/python3', '-c', START,
                                  json.dumps({'dir': PRIVATE, 'label': label, 'argv': list(argv), 'env': env})],
                                 timeout=30), f'start {label}')
        proc = json.loads(out.stdout.decode().strip().splitlines()[-1])
        self.processes[label] = proc
        return proc

    def alive(self, label: str) -> bool:
        proc = self.processes[label]
        out = self.sh('f=/proc/$1/stat; want=$2; [ -r $f ] || exit 1; set -- $(cut -d")" -f2- $f); '
                      '[ "$1" != Z ] && [ "${20}" = "$want" ]', str(proc['pid']), str(proc['start']), timeout=30)
        # ${20} after the cut is field 22 (starttime) of /proc/<pid>/stat.
        return out.returncode == 0

    def log_tail(self, label: str, limit: int = 8000) -> str:
        out = self.sh(f'tail -c {int(limit)} {PRIVATE}/{label}.log 2>/dev/null', timeout=30)
        return out.stdout.decode(errors='replace')

    def wait_file(self, path: str, timeout: float, label: str, interval: float = 3.0) -> bytes:
        deadline = time.monotonic() + timeout
        while True:
            out = self.sh('[ -f "$1" ] && cat "$1"', path, timeout=30)
            if out.returncode == 0:
                return out.stdout
            if not self.alive(label):
                raise RuntimeError(f'{label} exited before {path}; log tail:\n' + self.log_tail(label))
            if time.monotonic() >= deadline:
                raise TimeoutError(f'{path} not written after {timeout:.0f}s; log tail:\n' + self.log_tail(label))
            time.sleep(interval)

    # ---- controller channel
    def control(self, request: dict, timeout: float = 150) -> dict:
        """Send one controller message through the front end (loopback, controller token)."""
        from caesrbench.tasks.c3_common.transport import decode
        out = self.exec(['env', *(f'{k}={v}' for k, v in service_env().items()),
                         *python_argv(FRONT_SOURCE, 'control', '--config', FRONT_CONFIG,
                                    '--request', json.dumps(request), '--timeout', str(timeout - 10))],
                        timeout=timeout)
        if out.returncode != 0:
            raise KubeError(f'control {request.get("op")} failed (rc={out.returncode}): '
                            f'{out.stderr.decode(errors="replace")[-800:]}')
        return decode(base64.b64decode(out.stdout.decode().strip().splitlines()[-1], validate=True))

    # ---- acceptance
    def validate_submission(self, local_dir: Path, profile: str, n: int) -> tuple[bool, str]:
        dest = f'{PRIVATE}/submissions/{int(n):02d}'
        self.upload_tree(Path(local_dir), dest, timeout=300)
        out = self.exec(['env', *(f'{k}={v}' for k, v in service_env().items()),
                         *python_argv('-c', VALIDATE, profile, dest)], timeout=300)
        for line in out.stdout.decode(errors='replace').splitlines():
            if line.startswith('WB_VALIDATE='):
                value = json.loads(line[len('WB_VALIDATE='):])
                if value.get('ok'):
                    return True, f'{profile}: action sequence accepted ({value["rows"]} rows)'
                return False, value.get('reason', 'rejected')
        raise RuntimeError('validator produced no verdict: ' + out.stderr.decode(errors='replace')[-800:])

    # ---- evidence
    def collect(self, dest: Path, names=('front/interactions.jsonl', 'front.log', 'server.log',
                                         'world-result.json', 'world-audit.json', 'world-timing.json',
                                         'world-diagnostics.json', 'startup.json', 'rpc-attempts.jsonl'),
                max_bytes: int = 256 << 20, *, attempts: int = 1, retry_wait: float = COLLECT_RETRY_WAIT,
                per_file: bool = False, time_limit: float | None = None) -> list[str]:
        """Copy ``names`` (those present) from the Pod into ``dest`` as one tar archive.

        Defaults: one archive attempt, a failure raises (unchanged behaviour). ``attempts`` > 1:
        a failed archive (non-zero exit, e.g. GNU tar's ``file changed as we read it`` / ``File
        shrank by``, or a lost connection) is retried after ``retry_wait`` seconds. ``per_file``:
        when every archive attempt failed, each file is copied with its own command (one retry
        each); a file that still fails is recorded and the others are kept. Raises only when
        nothing was copied. ``time_limit`` (seconds, None: none): the whole copy ends by then;
        every command's timeout is at most the time left, and once it is used up no further
        command is sent (files not yet copied: ``missing`` with reason ``collect time limit``).
        ``self.collect_report`` records how (``method``, ``tar_attempts``, ``tar_errors``,
        ``collected``, ``missing`` [{name, reason, bytes}], ``absent``, ``seconds``,
        ``time_limit``, ``time_limit_hit``)."""
        from caesrbench.agentpod.environment import safe_extract
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        script = (f'cd {PRIVATE} && set -- ; for n in ' + ' '.join(shlex.quote(n) for n in names)
                  + '; do [ -f "$n" ] && set -- "$@" "$n"; done; tar -cf - "$@"')
        clock = _Deadline(time_limit)
        report: dict = {'method': 'tar', 'tar_attempts': 0, 'tar_errors': [], 'time_limit': time_limit,
                        'time_limit_hit': False}
        self.collect_report = report
        try:
            ok, out = False, None
            for i in range(max(1, int(attempts))):
                if i:
                    clock.sleep(retry_wait)
                if clock.used_up():
                    report['time_limit_hit'] = True
                    break
                out = self.sh(script, timeout=clock.cap(300))
                report['tar_attempts'] = i + 1
                if out.returncode == 0:
                    ok = True
                    break
                report['tar_errors'].append(_exec_error(out))
            if not ok:
                if not per_file:
                    if out is None:
                        raise KubeError(f'collect failed: {COLLECT_TIME_LIMIT_REASON}')
                    self._ok(out, 'collect')
                report['method'] = 'per_file'
                return self._collect_per_file(dest, names, max_bytes, retry_wait, report, clock)
            safe_extract(io.BytesIO(out.stdout), dest, max_bytes=max_bytes)
            report['collected'] = sorted(str(p.relative_to(dest)) for p in dest.rglob('*') if p.is_file())
            return list(report['collected'])
        finally:
            report['seconds'] = clock.elapsed()

    def _collect_per_file(self, dest: Path, names, max_bytes: int, retry_wait: float, report: dict,
                          clock: '_Deadline') -> list[str]:
        """File-by-file fallback of :meth:`collect`: sizes first (one command), then one bounded
        single-file archive per present file, extracted by ``safe_extract`` into a private staging
        directory and moved into place only when it holds exactly that file."""
        import shutil
        import tempfile
        from caesrbench.agentpod.environment import TransferLimitError, safe_extract
        names = list(names)
        sizes: dict = {}
        missing: list = []
        if clock.used_up():   # sizes unknown and no time left: every name is recorded as missing
            report['time_limit_hit'] = True
            report['absent'] = []
            present = names
        else:
            listing = self.sh(f'cd {PRIVATE} && for n in "$@"; do [ -f "$n" ] && '
                              'printf "%s %s\\n" "$(stat -c %s "$n")" "$n"; done; exit 0', *names,
                              timeout=clock.cap(120))
            if listing.returncode == 0:
                for line in (listing.stdout or b'').decode(errors='replace').splitlines():
                    size, _, name = line.partition(' ')
                    if name in names and size.isdigit():
                        sizes[name] = int(size)
                present = [n for n in names if n in sizes]
                report['absent'] = [n for n in names if n not in sizes]
            else:   # sizes unknown: try every name; a missing one fails its own copy
                report['sizes_error'] = _exec_error(listing)
                present, report['absent'] = names, []
        budget = max_bytes
        stage_root = Path(tempfile.mkdtemp(prefix='.collect-', dir=dest))
        try:
            for k, name in enumerate(present):
                reason = None
                for j in range(2):
                    if j:
                        clock.sleep(retry_wait)
                    if clock.used_up():
                        report['time_limit_hit'] = True
                        reason = (f'{reason}; retry skipped: {COLLECT_TIME_LIMIT_REASON}' if reason
                                  else COLLECT_TIME_LIMIT_REASON)
                        break
                    out = self.sh(f'cd {PRIVATE} && [ -f "$1" ] && tar -cf - "$1"', name, timeout=clock.cap(120))
                    if out.returncode != 0:
                        reason = 'tar ' + _exec_error(out)
                        continue
                    stage = stage_root / str(k)
                    stage.mkdir()
                    written: list = []
                    try:
                        info = safe_extract(io.BytesIO(out.stdout), stage, max_bytes=budget, names=written)
                    except Exception as exc:  # noqa: BLE001 - recorded per file
                        reason = f'extract: {type(exc).__name__}: {exc}'[:300]
                        shutil.rmtree(stage, ignore_errors=True)
                        if isinstance(exc, TransferLimitError):
                            break   # size bound: deterministic, no retry
                        continue
                    if written != [name]:
                        reason = f'archive held {written[:4]!r}, expected [{name!r}]'[:300]
                        shutil.rmtree(stage, ignore_errors=True)
                        break
                    target = dest / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(stage / name, target)
                    shutil.rmtree(stage, ignore_errors=True)
                    budget -= info['bytes']
                    reason = None
                    break
                if reason is not None:
                    missing.append({'name': name, 'reason': reason, 'bytes': sizes.get(name)})
        finally:
            shutil.rmtree(stage_root, ignore_errors=True)
        report['missing'] = missing
        report['collected'] = sorted(str(p.relative_to(dest)) for p in dest.rglob('*') if p.is_file())
        if not report['collected']:
            raise KubeError('collect failed: no file copied (tar: '
                            + '; '.join(report['tar_errors'])[-600:] + f'; per file: {missing!r}'[:600] + ')')
        return list(report['collected'])
