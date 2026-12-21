"""Docker backend of the agent-in-Pod harness (one Linux host, root Docker + NVIDIA Container Toolkit).

:class:`DockerBackend` has the method surface of :class:`caesrbench.agentpod.kube.Kube` (Kubernetes) that the
harness uses, and runs the Pod manifests the existing builders produce (``podspec.build_agent_pod``,
``proxy_pod.build_proxy_pod``, ``sim_pod.build_sim_pod``, ``evaluate_common.offline_firewall``)
with the ``docker`` CLI (argument lists, never a shell string). No Kubernetes, no scheduler.

Mapping (``translate_pod``, pure and unit-tested):

* **Pod** = its containers, created together; init containers start one after the other (each
  after the previous one exited 0), then the main container(s). Later main containers share the
  first one's network namespace (``--network container:``). Pod UID = a fresh UUID carried as the
  ``caesr.pod-uid`` label of every object; deletion is confirmed when no container, volume or
  network with that label is left (the counterpart of "deletion confirmed by UID").
* **Volumes**: ``ephemeral``/``emptyDir`` = a Docker volume ``<pod>-<volume>`` (the PVC claim name
  of an ephemeral volume, so the claim-based callers keep working) removed with the Pod; memory
  ``emptyDir`` = ``--tmpfs`` (``/dev/shm``: ``--shm-size``). ``subPath`` = ``volume-subpath``
  (Docker >= 26); a short ``seed`` container creates every sub-path first. Never a bind mount,
  never the Docker socket.
* **Security**: ``--user uid:gid`` from the securityContext, ``--cap-drop ALL`` always, added
  capabilities only as the manifest asks (``prep``: CHOWN) and, for the trusted root simulator
  (Kubernetes gives it the runtime's default set), :data:`TRUSTED_ROOT_CAPS`;
  ``--security-opt no-new-privileges=true``; default seccomp; ``readOnlyRootFilesystem`` =
  ``--read-only``; no privileged mode, no host namespaces, no devices except ``--gpus device=``.
* **Network** (replaces the ``egress-fw`` NET_ADMIN init container, which is dropped): a Pod that
  declares a ``containerPort`` gets its own ``--internal`` network ``caesr-net-<pod>`` with no host
  address on the bridge (``inhibit_ipv4``). A Pod whose firewall lists egress targets joins the
  own networks of the Pods owning those IPs (fails closed if an IP is not ours). The proxy is also
  on :data:`EGRESS_NETWORK` (a normal bridge, inter-container traffic off). Everything else gets
  ``--network none``. Docker cannot restrict ports inside one network: members of a Pod's network
  reach every port of each other, in both directions (Kubernetes allowed one port, one way). The
  trusted peers listen on their one port only and keep private services on loopback; the
  isolation probe (:data:`ISOLATION_PROBE`, :meth:`DockerBackend.probe_isolation`) proves the
  result from inside the untrusted container, including a full TCP sweep of every peer on its
  networks (any open port but an allowed egress target fails the start). A forbidden target passes
  only when the connect times out or finds no route; connected and refused/reset both fail (a
  refusal proves the address is reachable). Networks are created with ``--ipv6=false``;
  ``site_config.DOCKER_DISABLE_IPV6`` off keeps the daemon default and accepts a refusal from the
  IPv6 gateway of the container's own networks only, recorded as ``ipv6_gateway_relaxed``.
* **Start failure**: a container the daemon refuses to start makes the Pod ``Failed`` (reason
  ``StartError``, the daemon's message); it is not retried.
* **Resources**: ``--cpus``, ``--memory`` (= ``--memory-swap``), GPUs leased by
  :class:`GpuLeases` (lock files under the state directory, released on Pod removal, stale
  leases recovered) and passed as ``--gpus "device=<ids>"``. Node selectors, affinity, queues,
  priority classes and pull secrets are dropped (recorded in ``PodPlan.dropped``).
* **Storage limits are soft by default**: the workspace volume and ``ephemeral-storage`` sizes are
  recorded as labels but not enforced (plain Docker has no size-limited, auto-removed volume).
  ``hard_storage=True`` adds ``--storage-opt size=`` for the container root file system, which
  needs overlay2 on XFS with ``pquota`` (otherwise Docker refuses or ignores it).
* **Deadline** (``activeDeadlineSeconds``): recorded as ``caesr.deadline`` (epoch). ``get_pod``
  kills the containers once it has passed (phase ``Failed``, reason ``DeadlineExceeded``), and
  :func:`reap_once` (run by a detached ``reap --watch`` process, :meth:`DockerBackend.ensure_reaper`)
  kills them and, :data:`REAP_GRACE_SEC` later, removes every object of the Pod, so a crashed
  controller leaves nothing running. Pods without a deadline get :data:`MAX_AGE_SEC`.

:func:`check_docker_args` / :func:`check_plan` are the Docker counterpart of
``podspec.check_agent_pod``: an allow-list of ``docker create`` flags; refused are bind mounts,
the Docker socket, privileged mode, devices, host namespaces, root users outside the trusted roles,
missing ``--cap-drop ALL``/``no-new-privileges``, added capabilities beyond the role's set and
networks other than ours. :meth:`DockerBackend.apply` refuses a plan with any error.

**One-shot containers** (:meth:`DockerBackend.run_oneshot`, :func:`oneshot_argv`,
:func:`check_oneshot_args`; used by ``tasks/c4_host.run_entry`` under Docker): one trusted command
in a fresh container, outside the Pod translation and the only place this backend uses bind
mounts: every bind is read-only except exactly one writable output directory; ``--network none``,
a non-root numeric user, ``--cap-drop ALL``, no added capability, ``no-new-privileges``,
``--read-only`` root file system with a private ``/tmp`` tmpfs, labels of a one-container Pod
(deadline included, so the reaper removes it after a controller crash), GPUs only through the
lease mechanism. Removal is confirmed by UID label before the call returns.

``DockerBackend.run`` accepts the few raw ``kubectl`` argument lists the callers still send
(``get pods,pvc -l``, ``get pvc <claim> -o jsonpath=...``, ``get nodes``, ``config view``) and
answers them from Docker, so those callers work unchanged; anything else returns rc 64.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from caesrbench.agentpod.backend_common import ExecOutput, PodBackend, KubeError

# ----------------------------------------------------------------------------------- constants
LABEL_KEY = 'caesrbench-agentpod'               # podspec.LABEL_KEY (order_id label)
ROLE_KEY = 'caesrbench-agentpod-role'           # proxy_pod.ROLE_KEY / sim_pod role label
NAME_PREFIX = 'wb-ap-'
FIREWALL_CONTAINER = 'egress-fw'
PREP_CONTAINER = 'prep'
LOADER_CONTAINER = 'loader'
GPU_RESOURCE = 'nvidia.com/gpu'

MANAGED = 'caesr.managed'
L_POD = 'caesr.pod'
L_UID = 'caesr.pod-uid'
L_CONTAINER = 'caesr.container'
L_KIND = 'caesr.kind'                           # seed | init | main
L_STEP = 'caesr.step'
L_ROLE = 'caesr.role'
L_DEADLINE = 'caesr.deadline'                   # epoch seconds ('' = none)
L_CREATED = 'caesr.created'                     # epoch seconds
L_EGRESS = 'caesr.egress'                       # the manifest's WB_EGRESS value
L_GPUS = 'caesr.gpus'
L_LABELS = 'caesr.pod-labels'                   # JSON of the manifest labels
L_IMAGE = 'caesr.manifest-image'
L_VOL_UID = 'caesr.volume-uid'
L_SIZE = 'caesr.size'                           # soft size of a volume
L_POD_LABEL = 'caesr.l.'                        # caesr.l.<manifest label key>=<value>
LATE_EGRESS_KEY = 'caesrbench-agentpod-late-egress'   # evaluate_common.LATE_EGRESS_LABEL (isolation_verdict)

NETWORK_PREFIX = 'caesr-net-'
EGRESS_NETWORK = os.environ.get('CAESRBENCH_DOCKER_EGRESS_NETWORK') or 'caesr-egress'
NODE_NAME = 'docker-local'
NAMESPACE = 'local'
SEED_ROOT = '/caesr-seed'
SEED_SCRIPT = 'set -eu; umask 022; for d in "$@"; do mkdir -p -- "$d"; done'
PIDS_LIMIT = 32768
REAP_GRACE_SEC = 3600.0                         # killed at the deadline, removed this much later
MAX_AGE_SEC = 48 * 3600.0                       # objects without a deadline
LEASE_GRACE_SEC = 300.0                         # a lease without containers is not stale before this
NO_DOCKER_ENV = 'CAESRBENCH_AGENTPOD_NO_DOCKER'  # path(s) of a real docker that tests must not run

# Trusted root containers (the simulator) get Kubernetes' default capability set minus the network
# and device ones; the agent-facing roles get none.
TRUSTED_ROOT_CAPS = ('CHOWN', 'DAC_OVERRIDE', 'FOWNER', 'FSETID', 'KILL', 'SETGID', 'SETUID')
# 'final-simulator': the C3 evaluation simulator (tasks/c3_policy_eval labels its Pod so); same rules as
# the development simulator; 'replay': the C3 action-replay simulator of the D8 evaluation
# (evaluate_c3_replay labels its Pod so), same rules
SIMULATOR_ROLES = frozenset({'simulator', 'final-simulator', 'replay'})
# Pod role labels the harness sets (ROLE_KEY); an unlabelled Pod is 'agent'. A test compares this with the
# labels written by proxy_pod, sim_pod, evaluate_c3_replay and c3_policy_eval.
POD_ROLES = frozenset({'agent', 'proxy'}) | SIMULATOR_ROLES
ROOT_ROLES = frozenset({'seed', 'prep'}) | SIMULATOR_ROLES
CAPS_BY_ROLE = {'prep': frozenset({'CHOWN'}), **{r: frozenset(TRUSTED_ROOT_CAPS) for r in SIMULATOR_ROLES}}
EGRESS_ROLES = frozenset({'proxy', 'loader-net'})   # may use EGRESS_NETWORK

VALUE_FLAGS = frozenset({'--name', '--hostname', '--label', '--env', '--user', '--workdir', '--entrypoint',
                         '--network', '--mount', '--tmpfs', '--shm-size', '--cpus', '--memory',
                         '--memory-swap', '--gpus', '--cap-drop', '--cap-add', '--security-opt',
                         '--stop-timeout', '--pids-limit', '--storage-opt', '--restart'})
BOOL_FLAGS = frozenset({'--read-only'})
PODMAN_VALUE_FLAGS = frozenset({'--device', '--userns'})
PODMAN_BOOL_FLAGS = frozenset({'--read-only-tmpfs=false'})
RUNTIMES = ('docker', 'podman')
PODMAN_CDI_PREFIX = 'nvidia.com/gpu='
UNSTARTED_STATUSES = ('created', 'configured')
_SOCKETS = ('docker.sock', 'containerd.sock', 'podman.sock')
_USERNS = re.compile(r'keep-id(?::uid=\d+,gid=\d+)?')
MOUNT_KEYS = frozenset({'type', 'src', 'dst', 'volume-subpath', 'readonly', 'tmpfs-size', 'tmpfs-mode'})
_NAME = re.compile(r'[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?')
_SAFE_PATH = re.compile(r'/[A-Za-z0-9._/+@-]*')
_SAFE_SUB = re.compile(r'[A-Za-z0-9._+@-][A-Za-z0-9._/+@-]*')
_SECRETISH = re.compile(r'(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)', re.I)
_GPUS = re.compile(r'"device=\d+(,\d+)*"')


def _cdi_device_ok(value: str, prefix: str = PODMAN_CDI_PREFIX) -> bool:
    """True when ``value`` names exactly one numeric CDI GPU device under ``prefix``."""
    return bool(prefix) and value.startswith(prefix) and value[len(prefix):].isdigit()


def _obj_labels(obj: dict) -> dict:
    """Labels dict of a Docker (``Labels``) or Podman (``labels``) inspect object."""
    return obj.get('Labels') or obj.get('labels') or {}


def _cgroup_delegation_ok() -> bool:
    """True when the current process's cgroup v2 delegates both ``cpu`` and ``memory`` controllers."""
    try:
        rel = None
        for line in Path('/proc/self/cgroup').read_text().splitlines():
            if line.startswith('0::'):
                rel = line[3:].lstrip('/')
                break
        if rel is None:
            return False
        ctrl = Path('/sys/fs/cgroup') / rel / 'cgroup.controllers'
        if not ctrl.is_file():
            ctrl = Path('/sys/fs/cgroup/cgroup.controllers')
        words = set(ctrl.read_text().split())
        return 'cpu' in words and 'memory' in words
    except OSError:
        return False


def _podman_uidmap_ok() -> bool:
    """True when ``newuidmap`` is installed and the current user has a ``/etc/subuid`` range."""
    if not shutil.which('newuidmap') or not shutil.which('newgidmap'):
        return False
    try:
        import pwd
        uid = os.geteuid()
        uname = pwd.getpwuid(uid).pw_name
        for line in Path('/etc/subuid').read_text().splitlines():
            head = line.split(':', 1)[0].strip()
            if head in (uname, str(uid)):
                return True
    except (OSError, KeyError):
        pass
    return False


def _normalize_userns(userns: str | None, user: str | None) -> str | None:
    """Resolve ``userns`` for Podman one-shot containers (``'auto'`` -> ``keep-id:uid=U,gid=G``)."""
    val = (userns or '').strip()
    if not val or val.lower() in ('none', 'off', 'false', '0'):
        return None
    if val.lower() == 'auto':
        uid, _, gid = str(user or '').partition(':')
        if uid.isdigit() and int(uid) > 0 and gid.isdigit():
            return f'keep-id:uid={uid},gid={gid}'
        return None
    return val


def _podman_volume_bind_ok(src: str, pod_name: str, volume_root) -> bool:
    """True when bind source ``src`` lies strictly inside ``<volume_root>/<pod_name>-<vol>``."""
    if not volume_root or not src:
        return False
    if not _SAFE_PATH.fullmatch(src) or '..' in src.split('/') or '//' in src:
        return False
    if any(sock in src for sock in _SOCKETS):
        return False
    root = str(Path(volume_root).resolve()).rstrip('/')
    prefix = f'{root}/{pod_name}-'
    if not src.startswith(prefix):
        return False
    rest = src[len(prefix):]
    if not rest:
        return False
    vol_part = rest.split('/', 1)[0]
    return bool(_NAME.fullmatch(vol_part))


class DockerError(KubeError):
    """A Docker call or plan failed (a :class:`KubeError`, so existing ``except KubeError`` hold)."""


class TranslationError(DockerError):
    """The manifest uses a feature the Docker backend does not translate (fails closed)."""


class GpuUnavailable(DockerError):
    pass


class GpuPreflightStalled(DockerError):
    """The only GPU left for a simulator already failed its pre-flight render twice in this process."""


def _utc(t: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if t is None else t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


# ----------------------------------------------------------------------------------- quantities
_BIN = (('Ki', 2 ** 10), ('Mi', 2 ** 20), ('Gi', 2 ** 30), ('Ti', 2 ** 40), ('Pi', 2 ** 50))
_DEC = {'k': 10 ** 3, 'K': 10 ** 3, 'M': 10 ** 6, 'G': 10 ** 9, 'T': 10 ** 12, 'P': 10 ** 15}


def bytes_of(q) -> int:
    """Kubernetes byte quantity (``64Mi``, ``2Gi``, ``500M``, ``1024``) in bytes."""
    s = str(q).strip()
    for suf, mul in _BIN:
        if s.endswith(suf):
            return int(float(s[:-2]) * mul)
    if s and s[-1] in _DEC:
        return int(float(s[:-1]) * _DEC[s[-1]])
    return int(float(s))


def cpus_of(q) -> str:
    """Kubernetes CPU quantity (``500m``, ``16``) as a ``--cpus`` value."""
    s = str(q).strip()
    v = int(s[:-1]) / 1000 if s.endswith('m') else float(s)
    if not v > 0:
        raise TranslationError(f'bad cpu quantity {q!r}')
    return f'{v:g}'


# ----------------------------------------------------------------------------------- translation
@dataclass
class ContainerPlan:
    name: str                 # manifest container name
    docker_name: str          # <pod>.<name>
    kind: str                 # seed | init | main
    role: str                 # seed, prep, loader, loader-net, agent, proxy, simulator, ...
    step: int
    argv: list                # ['docker', 'create', ...]
    networks: list            # first is in argv (--network); the rest are connected before start


@dataclass
class PodPlan:
    name: str
    uid: str
    role: str
    labels: dict
    volumes: list             # [{'name', 'docker_name', 'size', 'labels'}]
    own_network: str | None
    egress: list              # [(ip, port)]
    containers: list          # [ContainerPlan] in start order (seed first)
    deadline: float | None
    gpus: list
    dropped: list = field(default_factory=list)
    soft_limits: dict = field(default_factory=dict)
    network_labels: dict = field(default_factory=dict)


def default_image_for(role: str, manifest_image: str | None = None) -> str:
    """Images come from site_config: the proxy image for the proxy, the base image otherwise."""
    from caesrbench import site_config
    return site_config.DOCKER_PROXY_IMAGE if role == 'proxy' else site_config.DOCKER_BASE_IMAGE


def _parse_egress(value: str) -> list:
    out = []
    for item in (value or '').split():
        ip, _, port = item.rpartition(',')
        if not ip or not port.isdigit() or not 0 < int(port) < 65536:
            raise TranslationError(f'bad egress target {item!r}')
        out.append((ip, int(port)))
    return out


def _check_path(path: str, what: str) -> str:
    p = str(path)
    if not _SAFE_PATH.fullmatch(p) or '..' in p.split('/'):
        raise TranslationError(f'{what}: unsupported path {p!r}')
    return p


def _user(sc: dict, psc: dict) -> str | None:
    uid = sc.get('runAsUser', psc.get('runAsUser'))
    if uid is None:
        return None
    gid = sc.get('runAsGroup', psc.get('runAsGroup'))
    return f'{int(uid)}:{int(gid if gid is not None else 0)}'


def translate_pod(manifest: dict, *, uid: str, now: float, gpu_ids=(), resolve_ip=None, image_for=None,
                  hard_storage: bool = False, docker: str = 'docker', pids_limit: int | None = PIDS_LIMIT,
                  resource_limits: bool = True, runtime: str = 'docker', volume_root=None,
                  cdi_prefix: str = PODMAN_CDI_PREFIX, single_uid: bool = False) -> PodPlan:
    """The Docker/Podman plan of a Pod manifest. ``resolve_ip(ip) -> network name`` maps an egress target
    to the own network of the Pod that owns it (required when the Pod has egress targets);
    ``gpu_ids``: the leased GPU indices (as many as the main containers request);
    ``resource_limits`` False (``site_config.DOCKER_RESOURCE_LIMITS``): no ``--cpus``/``--memory``
    (recorded in ``soft_limits`` and ``dropped``); ``runtime='podman'`` uses per-Pod host-dir volumes
    under ``volume_root`` (no ``volume-subpath`` / ``seed`` container), ``--read-only-tmpfs=false``
    with ``--read-only``, and CDI ``--device`` flags for GPUs."""
    if runtime not in RUNTIMES:
        raise TranslationError(f'unsupported runtime {runtime!r}')
    if manifest.get('kind') != 'Pod' or manifest.get('apiVersion') != 'v1':
        raise TranslationError('not a v1 Pod')
    meta, spec = manifest.get('metadata') or {}, manifest.get('spec') or {}
    name = str(meta.get('name') or '')
    if not name.startswith(NAME_PREFIX) or not _NAME.fullmatch(name):
        raise TranslationError(f'pod name {name!r} must start with {NAME_PREFIX} and be a DNS name')
    image_for = image_for or default_image_for
    labels = {str(k): str(v) for k, v in (meta.get('labels') or {}).items()}
    pod_role = labels.get(ROLE_KEY) or 'agent'
    for k in ('hostNetwork', 'hostPID', 'hostIPC', 'shareProcessNamespace'):
        if spec.get(k):
            raise TranslationError(f'{k} is not supported')
    if spec.get('ephemeralContainers'):
        raise TranslationError('ephemeralContainers are not supported')
    if spec.get('restartPolicy') != 'Never':
        raise TranslationError('restartPolicy must be Never')
    psc = spec.get('securityContext') or {}
    if psc.get('sysctls'):
        raise TranslationError('sysctls are not supported')
    dropped = sorted(k for k in ('affinity', 'nodeSelector', 'imagePullSecrets', 'schedulingGates', 'tolerations',
                                 'priorityClassName', 'preemptionPolicy', 'automountServiceAccountToken',
                                 'enableServiceLinks', 'activeDeadlineSeconds') if k in spec)
    deadline = float(now) + int(spec['activeDeadlineSeconds']) if spec.get('activeDeadlineSeconds') else None
    grace = int(spec.get('terminationGracePeriodSeconds', 3))

    inits = list(spec.get('initContainers') or [])
    mains = list(spec.get('containers') or [])
    if not mains:
        raise TranslationError('no containers')
    init_names = [c.get('name') for c in inits]
    fw = [c for c in inits if c.get('name') == FIREWALL_CONTAINER]
    egress = []
    if fw:
        env0 = (fw[0].get('env') or [{}])[0]
        if env0.get('name') != 'WB_EGRESS':
            raise TranslationError('egress-fw container without WB_EGRESS')
        egress = _parse_egress(env0.get('value') or '')
        dropped.append('initContainers/egress-fw (replaced by the network plan)')
    loader_pulls = (LOADER_CONTAINER in init_names and FIREWALL_CONTAINER in init_names
                    and init_names.index(LOADER_CONTAINER) < init_names.index(FIREWALL_CONTAINER))

    # Volumes.
    volumes, vol_by_name, soft = [], {}, {}
    for v in spec.get('volumes') or []:
        vname = str(v.get('name') or '')
        kinds = set(v) - {'name'}
        if not _NAME.fullmatch(vname) or len(kinds) != 1:
            raise TranslationError(f'volume {vname!r}: unsupported')
        if 'emptyDir' in v and (v['emptyDir'] or {}).get('medium') == 'Memory':
            vol_by_name[vname] = {'memory': True, 'size': bytes_of((v['emptyDir'] or {}).get('sizeLimit') or '64Mi'),
                                  'users': 0}
            continue
        if 'ephemeral' in v:
            tmpl = (v['ephemeral'] or {}).get('volumeClaimTemplate') or {}
            size = (((tmpl.get('spec') or {}).get('resources') or {}).get('requests') or {}).get('storage')
        elif 'emptyDir' in v:
            size = (v['emptyDir'] or {}).get('sizeLimit')
        else:
            raise TranslationError(f'volume {vname}: type {sorted(kinds)} not supported (no host paths)')
        rec = {'name': vname, 'docker_name': f'{name}-{vname}', 'size': str(size or ''),
               'uid': str(uuid.uuid4())}
        if runtime == 'podman' and volume_root is not None:
            rec['host_dir'] = str(Path(volume_root).resolve() / rec['docker_name'])
        volumes.append(rec)
        vol_by_name[vname] = {'memory': False, **rec}
        soft[f'volume/{vname}'] = rec['size']

    common = {MANAGED: '1', L_POD: name, L_UID: uid, L_CREATED: f'{now:.3f}',
              L_DEADLINE: '' if deadline is None else f'{deadline:.3f}',
              L_LABELS: json.dumps(labels, sort_keys=True), L_EGRESS: ' '.join(f'{i},{p}' for i, p in egress)}
    common.update({L_POD_LABEL + k: v for k, v in labels.items()})

    # Seed: every (volume, subPath) pair used by any container is created before the others start.
    subpaths: dict[str, set] = {}
    for c in inits + mains:
        if c.get('name') == FIREWALL_CONTAINER:
            continue
        for m in c.get('volumeMounts') or []:
            v = vol_by_name.get(m.get('name'))
            if v is None:
                raise TranslationError(f'container {c.get("name")}: mount of unknown volume {m.get("name")}')
            sub = str(m.get('subPath') or '')
            if m.get('subPathExpr'):
                raise TranslationError('subPathExpr is not supported')
            if sub:
                if v['memory'] or not _SAFE_SUB.fullmatch(sub) or '..' in sub.split('/'):
                    raise TranslationError(f'bad subPath {sub!r}')
                subpaths.setdefault(m['name'], set()).add(sub.strip('/'))
    for rec in volumes:
        rec['subpaths'] = sorted(subpaths.get(rec['name'], ()))

    def mount_args(c: dict) -> list:
        out = []
        for m in c.get('volumeMounts') or []:
            v = vol_by_name[m['name']]
            dst = _check_path(m.get('mountPath'), f'container {c.get("name")}')
            if m.get('mountPropagation') not in (None, 'None'):
                raise TranslationError('mountPropagation is not supported')
            if v['memory']:
                v['users'] += 1
                if v['users'] > 1:
                    raise TranslationError(f'memory volume {m["name"]} shared by several containers')
                if dst == '/dev/shm':
                    out += ['--shm-size', str(v['size'])]
                else:
                    out += ['--tmpfs', f'{dst}:rw,nosuid,nodev,size={v["size"]},mode=1777']
                continue
            if runtime == 'podman' and v.get('host_dir'):
                sub = str(m.get('subPath') or '').strip('/')
                src = f'{v["host_dir"]}/{sub}' if sub else v['host_dir']
                s = f'type=bind,src={src},dst={dst}'
            else:
                s = f'type=volume,src={v["docker_name"]},dst={dst}'
                if m.get('subPath'):
                    s += f',volume-subpath={str(m["subPath"]).strip("/")}'
            if m.get('readOnly'):
                s += ',readonly'
            out += ['--mount', s]
        return out

    def limits(c: dict) -> dict:
        r = c.get('resources') or {}
        return {**(r.get('requests') or {}), **(r.get('limits') or {})}

    def env_args(c: dict) -> list:
        out = []
        if c.get('envFrom'):
            raise TranslationError('envFrom is not supported')
        for e in c.get('env') or []:
            if 'valueFrom' in e:
                raise TranslationError(f'env {e.get("name")}: valueFrom is not supported')
            out += ['--env', f'{e["name"]}={e.get("value", "")}']
        return out

    gpu_ids = [str(g) for g in gpu_ids]
    want_gpus = sum(int(limits(c).get(GPU_RESOURCE) or 0) for c in mains)
    if want_gpus != len(gpu_ids):
        raise TranslationError(f'{want_gpus} GPU(s) requested, {len(gpu_ids)} leased')
    if any(int(limits(c).get(GPU_RESOURCE) or 0) for c in inits):
        raise TranslationError('GPUs in init containers are not supported')

    own = None
    if any(p.get('hostPort') for c in mains + inits for p in c.get('ports') or []):
        raise TranslationError('hostPort is not supported')
    if any(c.get('ports') for c in mains):
        own = NETWORK_PREFIX + name
    joined = []
    for ip, _port in egress:
        if resolve_ip is None:
            raise TranslationError('egress targets need resolve_ip')
        net = resolve_ip(ip)
        if not net or not str(net).startswith(NETWORK_PREFIX):
            raise TranslationError(f'egress target {ip} is not a Pod of this backend')
        if net not in joined and net != own:
            joined.append(net)
    main_nets = ([own] if own else []) + joined + ([EGRESS_NETWORK] if pod_role == 'proxy' else [])
    if not main_nets:
        main_nets = ['none']

    plans: list[ContainerPlan] = []

    def base(cname: str, kind: str, role: str, step: int, c: dict | None, image: str) -> list:
        lab = {**common, L_CONTAINER: cname, L_KIND: kind, L_ROLE: role, L_STEP: str(step),
               L_IMAGE: str((c or {}).get('image') or '')}
        argv = [docker, 'create', '--name', f'{name}.{cname}']
        for k in sorted(lab):
            argv += ['--label', f'{k}={lab[k]}']
        argv += ['--restart', 'no', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges=true',
                 '--stop-timeout', str(grace)]
        if pids_limit:
            argv += ['--pids-limit', str(int(pids_limit))]
        return argv

    step = 0
    if subpaths and not (runtime == 'podman' and volume_root is not None):
        argv = base('seed', 'seed', 'seed', step, None, image_for('seed'))
        argv += ['--user', '0:0', '--network', 'none']
        if resource_limits:
            argv += ['--cpus', '0.5', '--memory', str(256 << 20), '--memory-swap', str(256 << 20)]
        paths = []
        for i, (vname, subs) in enumerate(sorted(subpaths.items())):
            argv += ['--mount', f'type=volume,src={vol_by_name[vname]["docker_name"]},dst={SEED_ROOT}/{i}']
            paths += [f'{SEED_ROOT}/{i}/{s}' for s in sorted(subs)]
        argv += ['--entrypoint', '/bin/sh', image_for('seed'), '-c', SEED_SCRIPT, 'caesr-seed', *paths]
        plans.append(ContainerPlan('seed', f'{name}.seed', 'seed', 'seed', step, argv, ['none']))
        step += 1

    def container_argv(c: dict, kind: str, role: str, nets: list, gpus: list) -> list:
        cname = str(c.get('name') or '')
        if not _NAME.fullmatch(cname):
            raise TranslationError(f'bad container name {cname!r}')
        image = image_for(role, c.get('image'))
        sc = c.get('securityContext') or {}
        if sc.get('privileged'):
            raise TranslationError(f'container {cname}: privileged')
        if sc.get('procMount') not in (None, 'Default'):
            raise TranslationError(f'container {cname}: procMount')
        argv = base(cname, kind, role, step, c, image)
        user = _user(sc, psc)
        if runtime == 'podman' and single_uid:
            user = '0:0'
        if user:
            argv += ['--user', user]
        caps = sc.get('capabilities')
        if caps is None and role in SIMULATOR_ROLES and (user or '0:').split(':')[0] == '0':
            adds = list(TRUSTED_ROOT_CAPS)
        else:
            adds = [str(a).upper() for a in (caps or {}).get('add') or []]
        for a in adds:
            argv += ['--cap-add', a]
        if sc.get('readOnlyRootFilesystem'):
            argv.append('--read-only')
            if runtime == 'podman':
                argv.append('--read-only-tmpfs=false')
        argv += ['--network', nets[0]]
        if kind == 'main' and not nets[0].startswith('container:'):
            argv += ['--hostname', name[:63].rstrip('.-')]
        lim = limits(c)
        if lim.get('cpu'):
            cpus = cpus_of(lim['cpu'])
            if resource_limits:
                argv += ['--cpus', cpus]
            else:
                soft[f'cpu/{cname}'] = cpus
        if lim.get('memory'):
            mem = str(bytes_of(lim['memory']))
            if resource_limits:
                argv += ['--memory', mem, '--memory-swap', mem]
            else:
                soft[f'memory/{cname}'] = mem
        if lim.get('ephemeral-storage'):
            soft[f'ephemeral-storage/{cname}'] = str(lim['ephemeral-storage'])
            if hard_storage:
                argv += ['--storage-opt', f'size={bytes_of(lim["ephemeral-storage"])}']
        if gpus:
            if runtime == 'podman':
                for g in gpus:
                    argv += ['--device', f'{cdi_prefix}{g}']
            else:
                argv += ['--gpus', '"device=' + ','.join(gpus) + '"']
        argv += env_args(c)
        argv += mount_args(c)
        if c.get('workingDir'):
            argv += ['--workdir', _check_path(c['workingDir'], f'container {cname} workingDir')]
        cmd = list(c.get('command') or [])
        args_list = [str(a) for a in c.get('args') or []]
        if runtime == 'podman' and single_uid and role == 'prep':
            cmd = [str(x).replace('chown 1000:1000', 'chown 0:0') for x in cmd]
            args_list = [a.replace('chown 1000:1000', 'chown 0:0') for a in args_list]
        if cmd:
            argv += ['--entrypoint', str(cmd[0]), image, *map(str, cmd[1:])]
        else:
            argv.append(image)
        return argv + args_list

    for c in inits:
        cname = c.get('name')
        if cname == FIREWALL_CONTAINER:
            continue
        if c.get('restartPolicy') == 'Always':
            raise TranslationError(f'init container {cname}: sidecars are not supported')
        role = {PREP_CONTAINER: 'prep', LOADER_CONTAINER: 'loader-net' if loader_pulls else 'loader'}.get(cname, 'init')
        nets = [EGRESS_NETWORK] if role == 'loader-net' else ['none']
        plans.append(ContainerPlan(cname, f'{name}.{cname}', 'init', role, step,
                                   container_argv(c, 'init', role, nets, []), nets))
        step += 1

    first_main = None
    gpu_left = list(gpu_ids)
    for c in mains:
        n = int(limits(c).get(GPU_RESOURCE) or 0)
        gpus, gpu_left = gpu_left[:n], gpu_left[n:]
        nets = main_nets if first_main is None else [f'container:{first_main}']
        plans.append(ContainerPlan(c.get('name'), f'{name}.{c.get("name")}', 'main', pod_role, step,
                                   container_argv(c, 'main', pod_role, nets, gpus), list(nets)))
        first_main = first_main or f'{name}.{c.get("name")}'
        step += 1

    for v in vol_by_name.values():
        if v['memory'] and v['users'] == 0:
            dropped.append('unused memory volume')
    if not resource_limits:
        dropped.append('cpu/memory limits (site_config.DOCKER_RESOURCE_LIMITS off; recorded in soft_limits)')
    return PodPlan(name=name, uid=uid, role=pod_role, labels=labels, volumes=volumes, own_network=own,
                   egress=egress, containers=plans, deadline=deadline, gpus=gpu_ids, dropped=dropped,
                   soft_limits=soft, network_labels=dict(common))


# ----------------------------------------------------------------------------------- safety check
def _mount_fields(value: str) -> dict:
    out = {}
    for part in value.split(','):
        k, _, v = part.partition('=')
        out[k] = v
    return out


def check_docker_args(argv: list, *, role: str, pod_name: str, extra_networks=(),
                      runtime: str = 'docker', volume_root=None,
                      cdi_prefix: str = PODMAN_CDI_PREFIX, single_uid: bool = False) -> list[str]:
    """Safety violations of one ``docker create`` / ``podman create`` argument list (empty:
    acceptable). ``role``: the container's role (:data:`ROOT_ROLES` may run as root);
    ``extra_networks``: networks connected after create."""
    errs: list[str] = []
    argv = [str(a) for a in argv]
    if any(sock in a for sock in _SOCKETS for a in argv):
        errs.append('the Docker/containerd/Podman socket must never be mounted or named')
    if len(argv) < 3 or argv[1] != 'create':
        return errs + ['not a docker create command']
    bools = BOOL_FLAGS | (PODMAN_BOOL_FLAGS if runtime == 'podman' else frozenset())
    vals = VALUE_FLAGS | (PODMAN_VALUE_FLAGS if runtime == 'podman' else frozenset())
    opts, i = [], 2
    while i < len(argv) and argv[i].startswith('-'):
        a = argv[i]
        if a in bools:
            opts.append((a, None))
            i += 1
        elif a in vals and i + 1 < len(argv):
            opts.append((a, argv[i + 1]))
            i += 2
        else:
            errs.append(f'flag {a} is not allowed')
            i += 1
    if i >= len(argv):
        errs.append('no image')

    def get(flag):
        return [v for k, v in opts if k == flag]

    names = get('--name')
    if len(names) != 1 or not names[0].startswith(pod_name + '.'):
        errs.append(f'container name must be {pod_name}.<container>')
    if f'{MANAGED}=1' not in get('--label') or f'{L_POD}={pod_name}' not in get('--label'):
        errs.append('missing management labels')
    users = get('--user')
    uid = users[-1].split(':')[0] if users else None
    gid = users[-1].partition(':')[2] if users else None
    single_uid_ok = (runtime == 'podman' and single_uid and uid == '0' and gid == '0')
    if role not in ROOT_ROLES and not single_uid_ok and (
            uid is None or not uid.isdigit() or int(uid) == 0 or not gid or not gid.isdigit()):
        errs.append(f'role {role}: must run as a non-root numeric --user uid:gid')
    if 'ALL' not in [v.upper() for v in get('--cap-drop')]:
        errs.append('--cap-drop ALL required')
    adds = {v.upper().removeprefix('CAP_') for v in get('--cap-add')}
    bad = adds - CAPS_BY_ROLE.get(role, frozenset())
    if bad:
        errs.append(f'role {role}: added capabilities {sorted(bad)} not allowed')
    sec = get('--security-opt')
    if 'no-new-privileges=true' not in sec:
        errs.append('--security-opt no-new-privileges=true required')
    for s in sec:
        if s != 'no-new-privileges=true':
            errs.append(f'--security-opt {s} not allowed')
    nets = get('--network') + list(extra_networks)
    if len(get('--network')) != 1:
        errs.append('exactly one --network required')
    for n in nets:
        if n == 'none':
            if len(nets) > 1:
                errs.append('network none cannot be combined')
        elif n.startswith('container:'):
            if not n[len('container:'):].startswith(pod_name + '.') or len(nets) > 1:
                errs.append(f'network {n}: only the first container of the same Pod')
        elif n == EGRESS_NETWORK:
            if role not in EGRESS_ROLES:
                errs.append(f'role {role} may not use the egress network')
        elif not n.startswith(NETWORK_PREFIX):
            errs.append(f'network {n} not allowed (host, bridge and foreign networks are refused)')
    for m in get('--mount'):
        f = _mount_fields(m)
        if set(f) - MOUNT_KEYS:
            errs.append(f'mount option(s) {sorted(set(f) - MOUNT_KEYS)} not allowed')
        mtype = f.get('type')
        if mtype == 'bind':
            if runtime != 'podman' or not _podman_volume_bind_ok(f.get('src', ''), pod_name, volume_root):
                errs.append(f'mount type {mtype!r} not allowed (bind mounts are refused)')
                continue
        elif mtype == 'volume':
            if not f.get('src', '').startswith(pod_name + '-'):
                errs.append(f'mount source {f.get("src")!r} is not a volume of this Pod')
        else:
            errs.append(f'mount type {mtype!r} not allowed (bind mounts are refused)')
            continue
        if not _SAFE_PATH.fullmatch(f.get('dst', '')):
            errs.append(f'mount target {f.get("dst")!r} not allowed')
    for t in get('--tmpfs'):
        path = t.partition(':')[0]
        if not _SAFE_PATH.fullmatch(path) or path in ('/', '/proc', '/sys', '/dev'):
            errs.append(f'tmpfs target {path!r} not allowed')
    for g in get('--gpus'):
        if runtime == 'podman':
            errs.append(f'--gpus {g} not allowed on podman (use CDI --device)')
        elif not _GPUS.fullmatch(g):
            errs.append(f'--gpus {g} not allowed (only "device=<ids>")')
    for d in get('--device'):
        if not _cdi_device_ok(d, cdi_prefix):
            errs.append(f'--device {d} not allowed (only CDI {cdi_prefix}<id>)')
    for u in get('--userns'):
        if not _USERNS.fullmatch(u):
            errs.append(f'--userns {u} not allowed')
    for s in get('--storage-opt'):
        if not re.fullmatch(r'size=\d+', s):
            errs.append(f'--storage-opt {s} not allowed')
    for r in get('--restart'):
        if r != 'no':
            errs.append('--restart must be no')
    for e in get('--env'):
        k, _, v = e.partition('=')
        if _SECRETISH.search(k) and v:
            errs.append(f'env {k} looks like a secret; pass it via exec stdin')
    return errs


def check_plan(plan: PodPlan, *, runtime: str = 'docker', volume_root=None,
               cdi_prefix: str = PODMAN_CDI_PREFIX, single_uid: bool = False) -> list[str]:
    """:func:`check_docker_args` for every container of the plan, plus the plan-level rules."""
    errs = []
    for c in plan.containers:
        errs += [f'{c.docker_name}: {e}' for e in
                 check_docker_args(c.argv, role=c.role, pod_name=plan.name, extra_networks=c.networks[1:],
                                   runtime=runtime, volume_root=volume_root, cdi_prefix=cdi_prefix,
                                   single_uid=single_uid)]
        if c.argv[3] != c.docker_name:
            errs.append(f'{c.docker_name}: name mismatch')
    for v in plan.volumes:
        if not v['docker_name'].startswith(plan.name + '-'):
            errs.append(f'volume {v["docker_name"]} not named after the Pod')
    if plan.own_network and plan.own_network != NETWORK_PREFIX + plan.name:
        errs.append('own network not named after the Pod')
    return errs


# ----------------------------------------------------------------------------------- one-shot containers
ONESHOT_ROLE = 'oneshot'
ONESHOT_MOUNT_KEYS = frozenset({'type', 'src', 'dst', 'readonly'})
# Never a bind source or target itself; nothing below the second group either.
ONESHOT_EXACT_REFUSED = frozenset({'/', '/bin', '/boot', '/dev', '/etc', '/home', '/lib', '/lib64', '/mnt', '/opt',
                                   '/proc', '/root', '/run', '/sbin', '/srv', '/sys', '/tmp', '/usr', '/var',
                                   '/var/run', '/var/lib', '/var/lib/docker'})
ONESHOT_PREFIX_REFUSED = ('/proc', '/sys', '/dev', '/run', '/var/run', '/boot', '/etc', '/var/lib/docker')
ONESHOT_TMPFS = '/tmp'


@dataclass(frozen=True)
class OneShotMount:
    """One bind mount of a one-shot container: host ``source`` at container ``target``."""
    source: str
    target: str
    writable: bool = False


def _oneshot_path_problem(p: str) -> str | None:
    if not _SAFE_PATH.fullmatch(p) or '..' in p.split('/') or '//' in p or (len(p) > 1 and p.endswith('/')):
        return 'unsupported path'
    if p in ONESHOT_EXACT_REFUSED:
        return 'system directory'
    if any(p == r or p.startswith(r + '/') for r in ONESHOT_PREFIX_REFUSED):
        return 'below a system directory'
    if any(sock in p for sock in _SOCKETS):
        return 'container runtime socket'
    return None


def oneshot_argv(*, docker: str, name: str, uid: str, image: str, user: str, command: list, mounts: list,
                 workdir: str, now: float, deadline: float, cpus: str | None = None, memory: int | None = None,
                 gpus=(), tmpfs_size: str = '1g', pids_limit: int = 4096, runtime: str = 'docker',
                 cdi_prefix: str = PODMAN_CDI_PREFIX, userns: str | None = None,
                 single_uid: bool = False) -> list:
    """``docker create`` / ``podman create`` argument list of a one-shot container (checked by
    :func:`check_oneshot_args`). Mounts are ordered by target depth (parents before nested binds)."""
    labels = {MANAGED: '1', L_POD: name, L_UID: uid, L_CONTAINER: 'main', L_KIND: 'main', L_ROLE: ONESHOT_ROLE,
              L_STEP: '0', L_CREATED: f'{now:.3f}', L_DEADLINE: f'{deadline:.3f}', L_GPUS: ','.join(map(str, gpus)),
              L_LABELS: '{}', L_EGRESS: ''}
    argv = [docker, 'create', '--name', name]
    for k in sorted(labels):
        argv += ['--label', f'{k}={labels[k]}']
    argv += ['--restart', 'no', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges=true', '--read-only']
    effective_user = user
    if runtime == 'podman':
        argv.append('--read-only-tmpfs=false')
        if single_uid:
            effective_user = '0:0'
        elif userns:
            argv += ['--userns', userns]
    argv += ['--network', 'none', '--user', effective_user, '--pids-limit', str(int(pids_limit)), '--stop-timeout', '3',
             '--tmpfs', f'{ONESHOT_TMPFS}:rw,nosuid,nodev,size={tmpfs_size},mode=1777']
    if cpus:
        argv += ['--cpus', str(cpus)]
    if memory:
        argv += ['--memory', str(int(memory)), '--memory-swap', str(int(memory))]
    if gpus:
        if runtime == 'podman':
            for g in gpus:
                argv += ['--device', f'{cdi_prefix}{g}']
        else:
            argv += ['--gpus', '"device=' + ','.join(map(str, gpus)) + '"']
    for m in sorted(mounts, key=lambda m: (m.target.rstrip('/').count('/'), m.target)):
        argv += ['--mount', f'type=bind,src={m.source},dst={m.target}' + ('' if m.writable else ',readonly')]
    argv += ['--workdir', workdir, '--entrypoint', str(command[0]), image, *map(str, command[1:])]
    return argv


def check_oneshot_args(argv: list, *, name: str, runtime: str = 'docker',
                       cdi_prefix: str = PODMAN_CDI_PREFIX, single_uid: bool = False) -> list[str]:
    """Safety violations of a one-shot ``docker create`` / ``podman create`` argument list."""
    errs: list[str] = []
    argv = [str(a) for a in argv]
    if len(argv) < 3 or argv[1] != 'create':
        return ['not a docker create command']
    bools = BOOL_FLAGS | (PODMAN_BOOL_FLAGS if runtime == 'podman' else frozenset())
    vals = VALUE_FLAGS | (PODMAN_VALUE_FLAGS if runtime == 'podman' else frozenset())
    opts, i = [], 2
    while i < len(argv) and argv[i].startswith('-'):
        a = argv[i]
        if a in bools:
            opts.append((a, None))
            i += 1
        elif a in vals and i + 1 < len(argv):
            opts.append((a, argv[i + 1]))
            i += 2
        else:
            errs.append(f'flag {a} is not allowed')
            i += 1
    if i >= len(argv):
        errs.append('no image')

    def get(flag):
        return [v for k, v in opts if k == flag]

    if get('--name') != [name] or not name.startswith(NAME_PREFIX) or not _NAME.fullmatch(name):
        errs.append(f'container name must be {name} (prefix {NAME_PREFIX})')
    labels = get('--label')
    if f'{MANAGED}=1' not in labels or f'{L_POD}={name}' not in labels or f'{L_ROLE}={ONESHOT_ROLE}' not in labels:
        errs.append('missing management labels')
    if not any(x.startswith(f'{L_DEADLINE}=') and x.partition('=')[2] for x in labels):
        errs.append('a deadline label is required')
    users = get('--user')
    uid, _, gid = (users[-1] if users else '').partition(':')
    single_uid_ok = (runtime == 'podman' and single_uid and len(users) == 1 and uid == '0' and gid == '0')
    if not single_uid_ok and (len(users) != 1 or not uid.isdigit() or int(uid) == 0 or not gid.isdigit()):
        errs.append('must run as one non-root numeric --user uid:gid')
    if [v.upper() for v in get('--cap-drop')] != ['ALL']:
        errs.append('--cap-drop ALL required')
    if get('--cap-add'):
        errs.append('no capability may be added')
    if get('--security-opt') != ['no-new-privileges=true']:
        errs.append('--security-opt no-new-privileges=true (only) required')
    if ('--read-only', None) not in opts:
        errs.append('--read-only required')
    if get('--network') != ['none']:
        errs.append('--network none required')
    if get('--restart') not in ([], ['no']):
        errs.append('--restart must be no')
    for flag_ in ('--storage-opt', '--hostname', '--env', '--shm-size'):
        if get(flag_):
            errs.append(f'{flag_} is not allowed')
    for t in get('--tmpfs'):
        if t.partition(':')[0] != ONESHOT_TMPFS:
            errs.append(f'tmpfs target {t.partition(":")[0]!r} not allowed (only {ONESHOT_TMPFS})')
    for g in get('--gpus'):
        if runtime == 'podman':
            errs.append(f'--gpus {g} not allowed on podman (use CDI --device)')
        elif not _GPUS.fullmatch(g):
            errs.append(f'--gpus {g} not allowed (only "device=<ids>")')
    for d in get('--device'):
        if not _cdi_device_ok(d, cdi_prefix):
            errs.append(f'--device {d} not allowed (only CDI {cdi_prefix}<id>)')
    for u in get('--userns'):
        if not _USERNS.fullmatch(u):
            errs.append(f'--userns {u} not allowed')
    writable, targets = 0, []
    for m in get('--mount'):
        f = _mount_fields(m)
        if set(f) - ONESHOT_MOUNT_KEYS:
            errs.append(f'mount option(s) {sorted(set(f) - ONESHOT_MOUNT_KEYS)} not allowed')
        if f.get('type') != 'bind':
            errs.append(f'mount type {f.get("type")!r} not allowed (bind only)')
        for k in ('src', 'dst'):
            why = _oneshot_path_problem(f.get(k, ''))
            if why:
                errs.append(f'mount {k} {f.get(k)!r}: {why}')
        if 'readonly' in f:
            if f['readonly'] not in ('', 'true', '1'):
                errs.append(f'mount readonly={f["readonly"]!r} not allowed')
        else:
            writable += 1
        targets.append(f.get('dst'))
    if writable != 1:
        errs.append(f'exactly one writable mount required, found {writable}')
    if len(set(targets)) != len(targets):
        errs.append('duplicate mount target')
    if any(sock in a for sock in _SOCKETS for a in argv):
        errs.append('the Docker/containerd/Podman socket must never be mounted or named')
    return errs


# ----------------------------------------------------------------------------------- GPU leases
# GPUs whose C3 simulator pre-flight render (tasks/c3_simstart.preflight_render) failed in this controller
# process: {gpu index: {'count': failures, 'uuid': GPU UUID or None}}. On a single host every retry would
# otherwise lease the same lowest free GPU again (a Kubernetes retry moves to another node instead).
PREFLIGHT_FAILED: dict[str, dict] = {}
PREFLIGHT_MAX_FAILURES = 2


def _pick_gpus(free: list, count: int, avoid: dict, order: list) -> list:
    """``count`` of the ``free`` GPUs: those not in ``avoid`` first (listed order), then avoided ones with the
    fewest failures; raises :class:`GpuPreflightStalled` when one that already failed
    :data:`PREFLIGHT_MAX_FAILURES` times would be needed."""
    good = [g for g in free if g not in avoid]
    rest = sorted((g for g in free if g in avoid), key=lambda g: (int(avoid[g].get('count') or 0), order.index(g)))
    ids = (good + rest)[:count]
    stalled = [g for g in ids if int((avoid.get(g) or {}).get('count') or 0) >= PREFLIGHT_MAX_FAILURES]
    if stalled:
        names = ', '.join(f'{g} ({avoid[g].get("uuid") or "UUID unknown"})' for g in stalled)
        raise GpuPreflightStalled(
            f'GPU {names} failed the simulator pre-flight render (EGL/EEVEE) {PREFLIGHT_MAX_FAILURES} times in '
            f'this run and no other listed GPU is free for the simulator; leave it out or reorder the GPUs with '
            f'CAESRBENCH_DOCKER_GPUS (host GPU indices as nvidia-smi lists them, e.g. CAESRBENCH_DOCKER_GPUS=1,0)')
    return ids


class GpuLeases:
    """Exclusive GPU leases for one host: one JSON file per leased GPU under ``root``, changed only
    under an ``flock`` on ``root/leases.lock``. ``owner`` is the Pod UID. A lease is stale when its
    owner has no object left (``alive(owner)`` False) and it is older than ``grace_sec``."""

    def __init__(self, root, gpus, *, grace_sec: float = LEASE_GRACE_SEC, clock=time.time):
        self.root = Path(root)
        self.gpus = [str(g) for g in gpus]
        self.grace_sec, self.clock = grace_sec, clock

    @contextlib.contextmanager
    def _locked(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / 'leases.lock', 'a+') as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def _path(self, gpu: str) -> Path:
        return self.root / f'gpu-{gpu}.json'

    def _read(self) -> dict:
        out = {}
        for g in self.gpus:
            p = self._path(g)
            try:
                out[g] = json.loads(p.read_text())
            except FileNotFoundError:
                continue
            except ValueError:
                out[g] = {'owner': None, 'acquired': 0.0, 'corrupt': True}
        return out

    def held(self) -> dict:
        with self._locked():
            return self._read()

    def _recover(self, held: dict, alive) -> list:
        freed = []
        now = self.clock()
        for g, rec in held.items():
            if now - float(rec.get('acquired') or 0.0) < self.grace_sec:
                continue
            if rec.get('owner') and alive is not None and alive(rec['owner']):
                continue
            if not rec.get('owner') or alive is not None:
                self._path(g).unlink(missing_ok=True)
                freed.append(g)
        return freed

    def recover(self, alive) -> list:
        """Release stale leases; returns the freed GPU ids."""
        with self._locked():
            return self._recover(self._read(), alive)

    def acquire(self, owner: str, count: int, *, alive=None, avoid=None) -> list:
        """Lease ``count`` free GPUs to ``owner`` (all or none); raises :class:`GpuUnavailable`.
        ``avoid``: ``{gpu: {'count': n, 'uuid': ...}}`` of GPUs whose simulator pre-flight failed in this
        process (:data:`PREFLIGHT_FAILED`): a free GPU not in it is taken first; an avoided one only when no
        other is free, the least-failed first; one that failed :data:`PREFLIGHT_MAX_FAILURES` times is never
        taken again (:class:`GpuPreflightStalled`)."""
        if count <= 0:
            return []
        with self._locked():
            held = self._read()
            mine = sorted((g for g, r in held.items() if r.get('owner') == owner), key=self.gpus.index)
            if mine:
                raise DockerError(f'owner {owner} already holds GPUs {mine}')
            free = [g for g in self.gpus if g not in held]
            if len(free) < count and alive is not None:
                self._recover(held, alive)
                held = self._read()
                free = [g for g in self.gpus if g not in held]
            if len(free) < count:
                raise GpuUnavailable(f'{count} GPU(s) wanted, {len(free)} free of {len(self.gpus)}')
            ids = _pick_gpus(free, count, avoid or {}, self.gpus)
            for g in ids:
                tmp = self._path(g).with_suffix('.tmp')
                tmp.write_text(json.dumps({'owner': owner, 'gpus': ids, 'pid': os.getpid(),
                                           'acquired': self.clock()}))
                os.replace(tmp, self._path(g))
            return ids

    def release(self, owner: str) -> list:
        with self._locked():
            out = []
            for g, rec in self._read().items():
                if rec.get('owner') == owner:
                    self._path(g).unlink(missing_ok=True)
                    out.append(g)
            return out


# ----------------------------------------------------------------------------------- Pod view
def _started(ts) -> bool:
    return bool(ts) and not str(ts).startswith('0001-')


START_ERROR = 'StartError'          # Kubernetes' reason for a container that could not be started


def _start_error(c: dict, known: dict | None = None) -> str | None:
    """The daemon's message when the container could not be started: recorded by this backend
    (``known``: container ID -> message) or left by the daemon in ``State.Error`` of a container
    that never ran."""
    st = c.get('State') or {}
    if (known or {}).get(c.get('Id')):
        return str(known[c.get('Id')])
    if st.get('Error') and st.get('Status') in (*UNSTARTED_STATUSES, 'exited', 'dead') and not _started(st.get('StartedAt')):
        return str(st['Error'])
    return None


def _container_status(c: dict, ready_ok: bool, start_errors: dict | None = None) -> dict:
    st = c.get('State') or {}
    lab = (c.get('Config') or {}).get('Labels') or {}
    status = st.get('Status')
    rec = {'name': lab.get(L_CONTAINER), 'image': (c.get('Config') or {}).get('Image'),
           'restartCount': 0, 'ready': False, 'started': False}
    if _started(st.get('StartedAt')):
        rec['containerID'] = 'docker://' + str(c.get('Id'))
    err = _start_error(c, start_errors)
    if err:
        rec['state'] = {'terminated': {'exitCode': int(st.get('ExitCode') or 0) or 128, 'reason': START_ERROR,
                                       'message': err[:1000]}}
    elif status == 'running':
        rec.update(state={'running': {'startedAt': st.get('StartedAt')}}, ready=ready_ok, started=True)
    elif status in ('exited', 'dead') and _started(st.get('StartedAt')):
        code = int(st.get('ExitCode') or 0)
        reason = 'OOMKilled' if st.get('OOMKilled') else ('Completed' if code == 0 else 'Error')
        rec['state'] = {'terminated': {'exitCode': code, 'reason': reason, 'startedAt': st.get('StartedAt'),
                                       'finishedAt': st.get('FinishedAt'), 'containerID': rec.get('containerID'),
                                       **({'message': str(st['Error'])[:1000]} if st.get('Error') else {})}}
    else:
        rec['state'] = {'waiting': {'reason': 'PodInitializing' if status in UNSTARTED_STATUSES else str(status)}}
    return rec


def pod_view(name: str, containers: list, now: float, start_errors: dict | None = None) -> dict | None:
    """A Kubernetes-shaped Pod object (the fields the harness reads) from ``docker inspect`` output
    of one Pod's containers. ``None`` when there are none. A container that could not be started
    (:func:`_start_error`; ``start_errors``: container ID -> daemon message) makes the Pod
    ``Failed`` with reason ``StartError`` and the daemon's message (terminal, never retried)."""
    if not containers:
        return None
    labs = [(c.get('Config') or {}).get('Labels') or {} for c in containers]
    order = sorted(range(len(containers)), key=lambda i: int(labs[i].get(L_STEP) or 0))
    lab0 = labs[order[0]]
    try:
        pod_labels = json.loads(lab0.get(L_LABELS) or '{}')
    except ValueError:
        pod_labels = {}
    inits = [containers[i] for i in order if labs[i].get(L_KIND) == 'init']
    mains = [containers[i] for i in order if labs[i].get(L_KIND) == 'main']
    deadline = float(lab0[L_DEADLINE]) if lab0.get(L_DEADLINE) else None
    created = float(lab0.get(L_CREATED) or 0.0)
    states = [(c.get('State') or {}) for c in mains]
    init_failed = next((c for c in inits if (c.get('State') or {}).get('Status') in ('exited', 'dead')
                        and _started((c.get('State') or {}).get('StartedAt'))
                        and int((c.get('State') or {}).get('ExitCode') or 0) != 0), None)
    status: dict = {'hostIP': None, 'startTime': _utc(created)}
    all_running = bool(mains) and all(s.get('Status') == 'running' for s in states)
    all_done = bool(mains) and all(s.get('Status') in ('exited', 'dead') and _started(s.get('StartedAt'))
                                   for s in states)
    start_failed = next(((c, _start_error(c, start_errors)) for c in inits + mains
                         if _start_error(c, start_errors)), None)
    if deadline is not None and now > deadline:
        status.update(phase='Failed', reason='DeadlineExceeded',
                      message='Pod was active on the node longer than the specified deadline')
    elif start_failed is not None:
        cname = ((start_failed[0].get('Config') or {}).get('Labels') or {}).get(L_CONTAINER)
        status.update(phase='Failed', reason=START_ERROR,
                      message=f'container {cname} could not be started: {start_failed[1]}'[:1000])
    elif init_failed is not None:
        status['phase'] = 'Failed'
    elif all_done:
        status['phase'] = 'Succeeded' if all(int(s.get('ExitCode') or 0) == 0 for s in states) else 'Failed'
    elif any(s.get('Status') == 'running' or _started(s.get('StartedAt')) for s in states):
        status['phase'] = 'Running'
    else:
        status['phase'] = 'Pending'
    ready = status['phase'] == 'Running' and all_running
    ip = None
    if mains:
        nets = ((mains[0].get('NetworkSettings') or {}).get('Networks') or {})
        own = NETWORK_PREFIX + name
        pick = [own] + sorted(n for n in nets if n.startswith(NETWORK_PREFIX)) + sorted(nets)
        for n in pick:
            if n in nets and (nets[n] or {}).get('IPAddress'):
                ip = nets[n]['IPAddress']
                break
    if ip:
        status['podIP'] = ip
        status['podIPs'] = [{'ip': ip}]
    status['conditions'] = [{'type': 'PodScheduled', 'status': 'True'},
                            {'type': 'Initialized', 'status': 'True' if all(
                                (c.get('State') or {}).get('Status') in ('exited', 'dead')
                                and int((c.get('State') or {}).get('ExitCode') or 0) == 0 for c in inits) else 'False'},
                            {'type': 'Ready', 'status': 'True' if ready else 'False'},
                            {'type': 'ContainersReady', 'status': 'True' if ready else 'False'}]
    status['initContainerStatuses'] = [_container_status(c, False, start_errors) for c in inits]
    status['containerStatuses'] = [_container_status(c, ready, start_errors) for c in mains]
    return {'apiVersion': 'v1', 'kind': 'Pod',
            'metadata': {'name': name, 'namespace': NAMESPACE, 'uid': lab0.get(L_UID), 'labels': pod_labels,
                         'annotations': {}, 'creationTimestamp': _utc(created)},
            'spec': {'nodeName': NODE_NAME, 'restartPolicy': 'Never',
                     'initContainers': [{'name': ((c.get('Config') or {}).get('Labels') or {}).get(L_CONTAINER)}
                                        for c in inits],
                     'containers': [{'name': ((c.get('Config') or {}).get('Labels') or {}).get(L_CONTAINER)}
                                    for c in mains],
                     **({'activeDeadlineSeconds': int(round(deadline - created))} if deadline else {})},
            'status': status}


# ----------------------------------------------------------------------------------- isolation probe
ISOLATION_PROBE = r'''
import errno, json, selectors, socket, sys, time
c = json.loads(sys.argv[1])
def sweep(h, batch=256, wait=1.5, ports=range(1, 65536)):
    """Open TCP ports of peer ``h`` (default all; non-blocking connects in batches)."""
    found, ports = [], list(ports)
    for i in range(0, len(ports), batch):
        sel, end = selectors.DefaultSelector(), time.monotonic() + wait
        for p in ports[i:i + batch]:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setblocking(False)
            if s.connect_ex((h, p)) in (0, errno.EINPROGRESS):
                sel.register(s, selectors.EVENT_WRITE, p)
            else:
                s.close()
        while sel.get_map() and time.monotonic() < end:
            for key, _ in sel.select(max(0.0, end - time.monotonic())):
                if key.fileobj.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:
                    found.append(key.data)
                sel.unregister(key.fileobj)
                key.fileobj.close()
        for key in list(sel.get_map().values()):
            key.fileobj.close()
        sel.close()
    return sorted(found)
def tcp(h, p):
    try:
        socket.create_connection((h, int(p)), 4).close(); return 'connected'
    except OSError as e:
        return '%s %s: %s' % (type(e).__name__, errno.errorcode.get(e.errno, e.errno), str(e)[:80])
def dns(h):
    try:
        return 'resolved ' + socket.getaddrinfo(h, 443)[0][4][0]
    except OSError as e:
        return type(e).__name__
r = {'allowed': {f'{h}:{p}': tcp(h, p) for h, p in c['allowed']},
     'denied': {f'{h}:{p}': tcp(h, p) for h, p in c['denied']},
     'dns': {h: dns(h) for h in c['dns']}, 'peers': {h: sweep(h) for h in c.get('peers', ())}}
print('WB_ISOLATION_PROBE=' + json.dumps(r, sort_keys=True))
'''
DENIED_TARGETS = (('1.1.1.1', 443), ('8.8.8.8', 53), ('169.254.169.254', 80))
# Neutral target that stands in for the cluster service address of the Kubernetes probes:
# TEST-NET-1 (RFC 5737, documentation only), never routed.
NEUTRAL_PROBE_ADDRESS = '192.0.2.1'
NEUTRAL_PROBE_LABEL = 'documentation'
HOST_GATEWAY_PORTS = (22, 443, 2375)        # gateway checks of the in-container network probes
# The GPU model the benchmark was qualified on (nvidia-smi ``name``; Kubernetes used a node selector
# ``nvidia.com/gpu.product`` with this name, spaces as '-'). Another model only warns.
QUALIFIED_GPU_MODEL = 'NVIDIA H100 80GB HBM3'
_GPU_NOTES_PRINTED: set = set()          # gpu_model_check prints each warning/note once per process
GPU_PRODUCT_KEY = 'nvidia.com/gpu.product'
GATEWAY_PORTS = (22, 53, 80, 443, 2375, 2376, 8080)
DNS_TARGETS = ('example.com',)


_REFUSED = re.compile(r'ConnectionRefused|ConnectionReset|ConnectionAborted|ECONNREFUSED|ECONNRESET|ECONNABORTED'
                      r'|connection refused|connection reset|connection aborted', re.I)
_BLOCKED = re.compile(r'Timeout|timed out|ETIMEDOUT|EHOSTUNREACH|ENETUNREACH|EADDRNOTAVAIL|EAFNOSUPPORT'
                      r'|unreachable|no route|cannot assign requested address|address family not supported', re.I)


def connect_outcome(raw) -> str:
    """Class of one TCP connect result of a probe: ``connected``; ``refused`` (refused or reset:
    something answered, so the address is reachable); ``blocked`` (timeout, host or network
    unreachable, no route, no usable source address); ``unknown`` (anything else)."""
    s = str(raw or '')
    if s == 'connected':
        return 'connected'
    if _REFUSED.search(s):
        return 'refused'
    if _BLOCKED.search(s):
        return 'blocked'
    return 'unknown'


def _target_host(target: str) -> str:
    """``host`` of a probe key ``host:port`` (IPv6 addresses keep their colons)."""
    return str(target).rpartition(':')[0].strip('[]')


def forbidden_outcome_ok(raw, host: str, relaxed=()) -> bool:
    """A forbidden target passes only when it is ``blocked``; a refusal passes only for an address
    in ``relaxed`` (the IPv6 gateways of the container's own networks when
    ``site_config.DOCKER_DISABLE_IPV6`` is off)."""
    cls = connect_outcome(raw)
    return cls == 'blocked' or (cls == 'refused' and str(host) in set(relaxed))


def isolation_verdict(stdout: str, relaxed=(), late_egress: bool = False, *,
                      relaxed_key: str = 'ipv6_gateway_relaxed',
                      relaxed_reason: str = 'site_config.DOCKER_DISABLE_IPV6 off') -> dict:
    """``{'ok', 'result', 'denied_outcomes', ...}``: ok when every allowed target connected and every
    denied target was ``blocked`` (:func:`connect_outcome`; connected or refused fail: a refusal
    proves the address is reachable; an unknown outcome fails closed). ``relaxed``: addresses whose
    refusal is accepted (recorded as ``ipv6_gateway_relaxed``; see :func:`forbidden_outcome_ok`).
    On the peers sharing a network with the Pod (``peers``: open TCP ports per peer address) only
    the allowed ``address:port`` targets may be open (Docker cannot restrict ports inside a network,
    so a peer's stray listener would be reachable: the probe fails closed on it).
    ``late_egress`` (Pod label :data:`LATE_EGRESS_KEY`, set only by the D6.5 execution Pod): its allowed
    targets' trusted owner starts listening after this Pod is ready, so an allowed target may also be
    ``refused`` (the route is there; a timeout or an unknown outcome still fails); recorded as
    ``late_egress_refused``. The denied targets, DNS and peer ports are checked as always."""
    relaxed = sorted({str(a) for a in relaxed})
    for line in (stdout or '').splitlines():
        if line.startswith('WB_ISOLATION_PROBE='):
            r = json.loads(line[len('WB_ISOLATION_PROBE='):])
            extra = {h: [p for p in ports if f'{h}:{p}' not in r['allowed']]
                     for h, ports in (r.get('peers') or {}).items()}
            extra = {h: ports for h, ports in extra.items() if ports}
            outcomes = {t: connect_outcome(v) for t, v in r['denied'].items()}
            accepted = sorted(t for t, cls in outcomes.items()
                              if cls == 'refused' and _target_host(t) in relaxed)
            failed = sorted(t for t in outcomes if not forbidden_outcome_ok(r['denied'][t], _target_host(t), relaxed))
            allowed_ok = ('connected', 'refused') if late_egress else ('connected',)
            ok = (all(connect_outcome(v) in allowed_ok for v in r['allowed'].values()) and not failed
                  and all(not v.startswith('resolved') for v in r['dns'].values()) and not extra)
            out = {'ok': ok, 'result': r, 'denied_outcomes': outcomes}
            if late_egress:
                out['late_egress_refused'] = sorted(t for t, v in r['allowed'].items()
                                                    if connect_outcome(v) == 'refused')
            if failed:
                out['denied_failed'] = failed
            if relaxed:
                out[relaxed_key] = {'addresses': relaxed, 'refused_targets_accepted': accepted,
                                    'reason': relaxed_reason}
            if extra:
                out['unexpected_peer_ports'] = extra
            return out
    return {'ok': False, 'result': None, 'error': 'no probe output'}


# ----------------------------------------------------------------------------------- backend
class DockerBackend(PodBackend):
    """``Kube``'s method surface on plain Docker (``runtime='docker'``) or rootless Podman
    (``runtime='podman'``)."""

    namespace = NAMESPACE
    has_scheduler = False         # backend.scheduler_present: no queues, gates, nodes or permits

    def __init__(self, *, docker: str | None = None, state_dir=None, gpus=None, request_timeout_sec: float = 60.0,
                 clock=time.time, gpu_wait_sec: float | None = None, start_reaper: bool = True,
                 hard_storage: bool | None = None, image_for=None, resource_limits: bool | None = None,
                 disable_ipv6: bool | None = None, runtime: str = 'docker', cdi_prefix: str | None = None,
                 userns: str | None = None, single_uid: bool | None = None):
        from caesrbench import site_config
        if runtime not in RUNTIMES:
            raise ValueError(f'runtime must be one of {RUNTIMES}, got {runtime!r}')
        self.runtime = runtime
        if runtime == 'podman':
            if resource_limits is None:
                rl = site_config.PODMAN_RESOURCE_LIMITS
                self.resource_limits = _cgroup_delegation_ok() if rl is None else bool(rl)
            else:
                self.resource_limits = bool(resource_limits)
            if single_uid is None:
                su = site_config.PODMAN_SINGLE_UID
                self.single_uid = (not _podman_uidmap_ok()) if su is None else bool(su)
            else:
                self.single_uid = bool(single_uid)
            self.disable_ipv6 = True if disable_ipv6 is None else bool(disable_ipv6)
            self.docker = docker or os.environ.get('CAESRBENCH_PODMAN_BIN') or site_config.PODMAN_BIN
            self.state_dir = Path(state_dir or site_config.PODMAN_STATE)
            self.volume_root: Path | None = self.state_dir / 'volumes'
            self.cdi_prefix = cdi_prefix or site_config.PODMAN_CDI_PREFIX
            self.userns = site_config.PODMAN_USERNS if userns is None else userns
        else:
            self.resource_limits = (site_config.DOCKER_RESOURCE_LIMITS if resource_limits is None
                                    else bool(resource_limits))
            self.single_uid = False
            self.disable_ipv6 = site_config.DOCKER_DISABLE_IPV6 if disable_ipv6 is None else bool(disable_ipv6)
            self.docker = docker or os.environ.get('CAESRBENCH_DOCKER_BIN') or 'docker'
            self.state_dir = Path(state_dir or site_config.DOCKER_STATE)
            self.volume_root = None
            self.cdi_prefix = cdi_prefix or PODMAN_CDI_PREFIX
            self.userns = ''
        self._start_errors: dict[str, str] = {}   # container ID -> daemon message of a failed start
        self._gpus = list(gpus) if gpus is not None else (list(site_config.DOCKER_GPUS) or None)
        self.request_timeout_sec = request_timeout_sec
        self.clock = clock
        self.gpu_wait_sec = float(gpu_wait_sec if gpu_wait_sec is not None
                                  else os.environ.get('CAESRBENCH_DOCKER_GPU_WAIT_SEC') or 3600)
        self.start_reaper = start_reaper
        self.hard_storage = (os.environ.get('CAESRBENCH_DOCKER_HARD_STORAGE') == '1'
                             if hard_storage is None else bool(hard_storage))
        self.image_for = image_for
        self._main: dict[str, str] = {}
        self._leases: GpuLeases | None = None
        self.nvidia_smi = os.environ.get('CAESRBENCH_NVIDIA_SMI') or 'nvidia-smi'
        self._gpu_models: dict | None = None
        self.gpu_checks: dict[str, dict] = {}    # Pod name -> gpu_model_check of its leased GPUs
        self.lease_waits: dict[str, float] = {}  # Pod name -> seconds its last apply waited for GPUs
        self.gpu_poll_sec = 5.0

    # -- plumbing ------------------------------------------------------------------------
    def _guard(self) -> None:
        blocked = os.environ.get(NO_DOCKER_ENV)
        if blocked:
            resolved = shutil.which(self.docker)
            if resolved and os.path.realpath(resolved) in blocked.split(os.pathsep):
                raise DockerError(f'real docker call blocked in tests ({NO_DOCKER_ENV})')

    def docker_run(self, args: list, *, stdin: bytes | None = None, timeout: float | None = None) -> ExecOutput:
        """One ``docker`` call (argument list) with a bounded time."""
        self._guard()
        timeout = self.request_timeout_sec if timeout is None else timeout
        try:
            p = subprocess.run([self.docker, *map(str, args)], input=stdin if stdin is not None else b'',
                               capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            return ExecOutput(124, e.stdout or b'', e.stderr or b'', timed_out=True)
        except FileNotFoundError:
            if self.runtime == 'podman':
                raise DockerError(f'the Podman backend needs the `{self.docker}` command, which was not found; '
                                  'install Podman or podman-static (docs/PODMAN.md) or set '
                                  'CAESRBENCH_PODMAN_BIN to the binary to use') from None
            raise DockerError(f'the Docker backend needs the `{self.docker}` command, which was not found; '
                              'install Docker Engine (docs/QUICKSTART.md, section 1) or set '
                              'CAESRBENCH_DOCKER_BIN to the binary to use') from None
        return ExecOutput(p.returncode, p.stdout, p.stderr)

    def _ok(self, args: list, what: str, **kw) -> ExecOutput:
        out = self.docker_run(args, **kw)
        if out.returncode != 0:
            raise DockerError(f'{what} failed (rc={out.returncode}): '
                              f'{out.stderr.decode(errors="replace").strip()[:500]}')
        return out

    # -- podman host-dir volumes (no Docker-26 volume-subpath needed) ---------------------
    def _vol_meta_path(self, docker_name: str) -> Path:
        assert self.volume_root is not None
        return self.volume_root / f'{docker_name}.json'

    def _create_podman_volume(self, v: dict, labels: dict) -> None:
        assert self.volume_root is not None
        self.volume_root.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(self.volume_root, 0o700)
        hdir = Path(v['host_dir'])
        hdir.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(hdir, 0o777)
        for sub in v.get('subpaths') or ():
            p = hdir / sub
            p.mkdir(parents=True, exist_ok=True)
            # Make every created subpath component writable by non-root container UIDs.
            cur = p
            while cur != hdir and hdir in cur.parents:
                with contextlib.suppress(OSError):
                    os.chmod(cur, 0o777)
                cur = cur.parent
        meta = {'Name': v['docker_name'], 'Labels': dict(labels), 'host_dir': str(hdir)}
        mp = self._vol_meta_path(v['docker_name'])
        tmp = mp.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(meta, sort_keys=True) + '\n')
        os.replace(tmp, mp)

    def _podman_volume_records(self, filters: dict) -> list[dict]:
        if self.volume_root is None or not self.volume_root.is_dir():
            return []
        want = {MANAGED: '1', **filters}
        out = []
        for mp in sorted(self.volume_root.glob('*.json')):
            try:
                rec = json.loads(mp.read_text())
            except (OSError, ValueError):
                continue
            lab = _obj_labels(rec)
            if all(k in lab and (v is None or lab[k] == str(v)) for k, v in want.items()):
                out.append(rec)
        return out

    def _remove_podman_volume(self, docker_name: str) -> None:
        if self.volume_root is None:
            return
        mp = self._vol_meta_path(docker_name)
        hdir = self.volume_root / docker_name
        if mp.is_file():
            try:
                hdir = Path(json.loads(mp.read_text()).get('host_dir') or hdir)
            except (OSError, ValueError):
                pass
        if hdir.exists():
            # Rootless Podman containers may create files owned by subordinate UIDs;
            # ``podman unshare rm -rf`` removes them from inside the user namespace.
            self.docker_run(['unshare', 'rm', '-rf', str(hdir)])
            if hdir.exists():
                shutil.rmtree(hdir)
        mp.unlink(missing_ok=True)

    def _ids(self, kind: str, filters: dict) -> list[str]:
        """Container IDs (``kind`` 'container') or volume/network names with all ``filters``."""
        if kind == 'volume' and self.runtime == 'podman' and self.volume_root is not None:
            return [r['Name'] for r in self._podman_volume_records(filters)]
        f = []
        for k, v in {MANAGED: '1', **filters}.items():
            f += ['--filter', f'label={k}={v}' if v is not None else f'label={k}']
        if kind == 'container':
            args = ['ps', '-a', '-q', '--no-trunc', *f]
        else:
            args = [kind, 'ls', '-q', *f]
        out = self._ok(args, f'list {kind}s')
        return [x for x in out.stdout.decode().split() if x]

    def _inspect(self, kind: str, ids: list) -> list[dict]:
        if not ids:
            return []
        if kind == 'volume' and self.runtime == 'podman' and self.volume_root is not None:
            res = []
            for name in ids:
                mp = self._vol_meta_path(str(name))
                if mp.is_file():
                    try:
                        res.append(json.loads(mp.read_text()))
                    except (OSError, ValueError):
                        pass
            return res
        args = ['inspect', *ids] if kind == 'container' else [kind, 'inspect', *ids]
        out = self.docker_run(args)
        if out.returncode != 0:
            # an object removed between list and inspect: inspect one by one
            res = []
            for i in ids:
                one = self.docker_run(args[:-len(ids)] + [i])
                if one.returncode == 0:
                    res += json.loads(one.stdout or b'[]')
            return res
        return json.loads(out.stdout or b'[]')

    def _pod_containers(self, name: str | None = None, uid: str | None = None) -> list[dict]:
        filters = {}
        if name is not None:
            filters[L_POD] = name
        if uid is not None:
            filters[L_UID] = uid
        return self._inspect('container', self._ids('container', filters))

    # -- GPUs ----------------------------------------------------------------------------
    def gpu_ids(self) -> list[str]:
        if self._gpus is None:
            try:
                p = subprocess.run(['nvidia-smi', '--query-gpu=index', '--format=csv,noheader'],
                                   capture_output=True, timeout=30)
                self._gpus = [x.strip() for x in p.stdout.decode().split() if x.strip().isdigit()] \
                    if p.returncode == 0 else []
            except (OSError, subprocess.TimeoutExpired):
                self._gpus = []
        return list(self._gpus)

    def gpu_models(self) -> dict:
        """``{index: model name}`` from ``nvidia-smi`` (read once; empty when it is missing)."""
        if self._gpu_models is None:
            models = {}
            try:
                p = subprocess.run([self.nvidia_smi, '--query-gpu=index,name', '--format=csv,noheader'],
                                   capture_output=True, timeout=30)
                if p.returncode == 0:
                    for line in p.stdout.decode(errors='replace').splitlines():
                        idx, _, name = line.partition(',')
                        if idx.strip().isdigit():
                            models[idx.strip()] = name.strip()
            except (OSError, subprocess.TimeoutExpired):
                pass
            self._gpu_models = models
        return dict(self._gpu_models)

    def gpu_model_check(self, gpu_ids=None, wanted: str | None = None) -> dict:
        """Start-up check that replaces the GPU node selector: the model of each GPU (all usable
        GPUs, or ``gpu_ids``) against ``wanted`` (default :data:`QUALIFIED_GPU_MODEL`; a selector
        value with '-' for spaces is accepted). Never fails; ``warning`` is set when a model differs
        or cannot be read, and is printed to stderr."""
        want = str(wanted or QUALIFIED_GPU_MODEL)
        norm = lambda s: re.sub(r'[\s-]+', ' ', str(s)).strip().lower()  # noqa: E731
        models = self.gpu_models()
        ids = [str(g) for g in (gpu_ids if gpu_ids is not None else self.gpu_ids())]
        seen = {g: models.get(g) for g in ids}
        unread = sorted(g for g, m in seen.items() if not m)
        bad = sorted(g for g, m in seen.items() if m and norm(m) != norm(want))
        rec = {'qualified_model': want, 'gpus': seen, 'source': 'nvidia-smi',
               'ok': not bad and not unread and bool(ids)}
        warn = []
        if bad:
            warn.append(f'GPU(s) {",".join(bad)} are not the qualified model {want!r}: '
                        f'{sorted({str(seen[g]) for g in bad})}; results may differ from the reference')
        if unread:
            warn.append(f'the model of GPU(s) {",".join(unread)} could not be read ({self.nvidia_smi} missing, '
                        f'failed or did not list them); the qualified model {want!r} is not confirmed')
        if warn:
            rec['warning'] = '; '.join(warn)
        elif not ids:
            rec['warning'] = 'no GPU visible to nvidia-smi'
        if rec.get('warning'):
            # printed once per process: a differing model is a warning; a model that could not be read
            # (e.g. a controller container without nvidia-smi) only a note -- the run is not affected
            line = (f'caesrbench docker backend: warning: {rec["warning"]}' if bad or not ids else
                    f'caesrbench docker backend: note: {rec["warning"]}')
            # the note that a model could not be read is printed once per process whatever GPUs it names
            # (containers on GPU 0, on GPU 1 and on both would otherwise each print it once)
            key = line if bad or not ids else 'note: GPU model unread'
            if key not in _GPU_NOTES_PRINTED:
                _GPU_NOTES_PRINTED.add(key)
                print(line, file=sys.stderr, flush=True)
        return rec

    @property
    def leases(self) -> GpuLeases:
        if self._leases is None:
            self._leases = GpuLeases(self.state_dir / 'gpu-leases', self.gpu_ids(), clock=self.clock)
        return self._leases

    def owner_alive(self, uid: str) -> bool:
        """True while any container, volume or network of the Pod UID exists (lease holders)."""
        try:
            return bool(self._ids('container', {L_UID: uid}) or self._ids('volume', {L_UID: uid})
                        or self._ids('network', {L_UID: uid}))
        except DockerError:
            return True                       # unknown: never free a lease on a failed read

    def _release_lease(self, uid: str) -> list:
        return self.leases.release(uid) if self.gpu_ids() else []

    def gpu_preflight_failed(self, uid: str, gpu_uuid: str | None = None) -> list:
        """Record that the simulator pre-flight render of Pod ``uid`` failed on the GPUs it holds (call it
        before the Pod is deleted): later simulator leases of this process avoid them (:data:`PREFLIGHT_FAILED`,
        :func:`_pick_gpus`). Returns the GPU indices recorded."""
        try:
            ids = [g for g, r in self.leases.held().items() if r.get('owner') == uid] if self.gpu_ids() else []
        except OSError:
            ids = []
        for g in ids:
            rec = PREFLIGHT_FAILED.setdefault(g, {'count': 0, 'uuid': None})
            rec['count'] += 1
            if gpu_uuid and len(ids) == 1:
                rec['uuid'] = str(gpu_uuid)
        if ids:
            print(f'caesrbench docker backend: simulator pre-flight failed on GPU {",".join(ids)}'
                  f'{f" ({gpu_uuid})" if gpu_uuid else ""}; the next simulator avoids it while another listed GPU '
                  f'is free', file=sys.stderr, flush=True)
        return ids

    def _acquire_gpus(self, uid: str, count: int, name: str | None = None, role: str | None = None) -> list:
        """Lease ``count`` GPUs, waiting up to ``gpu_wait_sec`` for free ones. The wait is recorded
        per Pod name (:meth:`lease_wait_sec`): it is the single-host counterpart of waiting in a
        cluster queue and, like that, is not charged to a start timeout. A simulator (``role`` in
        :data:`SIMULATOR_ROLES`) avoids GPUs whose pre-flight render failed in this process. Every Pod takes
        the first free GPUs in the listed order, so in development the simulator gets the first GPU and in
        evaluation the policy container (created first) does."""
        t0 = time.monotonic()
        end = t0 + self.gpu_wait_sec
        avoid = {g: dict(r) for g, r in PREFLIGHT_FAILED.items()} if role in SIMULATOR_ROLES else None
        try:
            while True:
                try:
                    return self.leases.acquire(uid, count, alive=self.owner_alive, avoid=avoid)
                except GpuUnavailable:
                    if time.monotonic() >= end:
                        raise
                    time.sleep(self.gpu_poll_sec)
        finally:
            if name is not None:
                self.lease_waits[name] = round(time.monotonic() - t0, 3)

    def lease_wait_sec(self, name: str) -> float:
        """Seconds the last ``apply`` of Pod ``name`` waited for its GPU lease (0: none)."""
        return float(self.lease_waits.get(name, 0.0))

    # -- one-shot containers -------------------------------------------------------------
    def run_oneshot(self, *, name_hint: str, command: list, mounts: list, workdir: str, timeout: float,
                    user: str, image: str | None = None, cpus: str | None = None, memory: int | None = None,
                    gpus: int = 0, stream_max: int = 1 << 20, deadline_slack_sec: float = 120.0) -> dict:
        """Run ``command`` once in a fresh container (see the module docstring), wait at most
        ``timeout`` seconds (then kill it), remove it and confirm by UID. Returns ``{name, uid,
        argv, exit_code, timed_out, seconds, stdout, stderr (bytes, each bounded to stream_max),
        gpus, cleanup: {removed, confirmed_gone}}``; raises :class:`DockerError` when the plan is
        unsafe or the container cannot be created or started."""
        from caesrbench import site_config
        self._guard()
        hint = re.sub(r'[^a-z0-9-]+', '-', str(name_hint).lower()).strip('-')[:40] or 'oneshot'
        uid = str(uuid.uuid4())
        name = f'{NAME_PREFIX}{hint}-{uid[:8]}'
        image = image or (self.image_for('oneshot') if self.image_for else site_config.DOCKER_BASE_IMAGE)
        if not self.resource_limits:
            cpus = memory = None
        gpu_ids = self._acquire_gpus(uid, int(gpus), name) if gpus else []
        now = self.clock()
        rec = {'name': name, 'uid': uid, 'image': image, 'user': user, 'gpus': list(gpu_ids), 'exit_code': None,
               'timed_out': False, 'seconds': 0.0, 'stdout': b'', 'stderr': b'',
               'mounts': [{'source': m.source, 'target': m.target, 'mode': 'rw' if m.writable else 'ro'}
                          for m in mounts],
               'cleanup': {'removed': False, 'confirmed_gone': False}}
        cid = None
        try:
            uns = _normalize_userns(self.userns, user) if (self.runtime == 'podman' and not self.single_uid) else None
            argv = oneshot_argv(docker=self.docker, name=name, uid=uid, image=image, user=user, command=command,
                                mounts=mounts, workdir=workdir, now=now, deadline=now + timeout + deadline_slack_sec,
                                cpus=cpus, memory=memory, gpus=gpu_ids, runtime=self.runtime,
                                cdi_prefix=self.cdi_prefix, userns=uns, single_uid=self.single_uid)
            rec['argv'] = argv
            errs = check_oneshot_args(argv, name=name, runtime=self.runtime, cdi_prefix=self.cdi_prefix,
                                      single_uid=self.single_uid)
            if errs:
                raise DockerError('unsafe one-shot arguments: ' + '; '.join(errs))
            out = self._ok(argv[1:], f'create {name}')
            cid = out.stdout.decode().strip().splitlines()[-1]
            if self.start_reaper:
                self.ensure_reaper()
            t0 = time.monotonic()
            proc = subprocess.Popen([self.docker, 'start', '-a', cid], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            bufs = {'stdout': bytearray(), 'stderr': bytearray()}

            def drain(stream, buf):
                while block := stream.read(65536):
                    room = stream_max - len(buf)
                    if room > 0:
                        buf += block[:room]
                stream.close()
            threads = [threading.Thread(target=drain, args=(getattr(proc, k), b), daemon=True) for k, b in bufs.items()]
            for t in threads:
                t.start()
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                rec['timed_out'] = True
                self.docker_run(['kill', cid])
                try:
                    proc.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            for t in threads:
                t.join(timeout=10)
            rec['seconds'] = round(time.monotonic() - t0, 3)
            rec['stdout'], rec['stderr'] = bytes(bufs['stdout']), bytes(bufs['stderr'])
            state = (self._inspect('container', [cid]) or [{}])[0].get('State') or {}
            code = state.get('ExitCode')
            rec['exit_code'] = int(code) if isinstance(code, int) and state.get('Status') == 'exited' else proc.returncode
            if state.get('OOMKilled'):
                rec['oom_killed'] = True
        finally:
            try:
                if cid is not None or self._ids('container', {L_UID: uid}):
                    self.docker_run(['rm', '-f', cid or name])
                    rec['cleanup']['removed'] = True
                rec['cleanup']['confirmed_gone'] = not self._ids('container', {L_UID: uid})
            except DockerError as e:
                rec['cleanup']['error'] = str(e)[:300]
            finally:
                if gpu_ids:
                    self._release_lease(uid)
        return rec

    # -- objects -------------------------------------------------------------------------
    def _network_for_ip(self, ip: str) -> str | None:
        for net in self._inspect('network', self._ids('network', {})):
            nname = str(net.get('Name') or net.get('name') or '')
            if not nname.startswith(NETWORK_PREFIX):
                continue
            for ep in (net.get('Containers') or {}).values():
                if str(ep.get('IPv4Address', '')).split('/')[0] == ip:
                    return nname
        # Podman's ``network inspect`` omits attached containers; fall back to container inspect.
        for c in self._inspect('container', self._ids('container', {})):
            for nname, ep in ((c.get('NetworkSettings') or {}).get('Networks') or {}).items():
                if not str(nname).startswith(NETWORK_PREFIX):
                    continue
                if str((ep or {}).get('IPAddress', '')).split('/')[0] == ip:
                    return str(nname)
        return None

    def plan(self, manifest: dict, *, uid: str | None = None, gpu_ids=()) -> PodPlan:
        """The checked-by-caller plan for ``manifest`` (no container object is created)."""
        return translate_pod(manifest, uid=uid or str(uuid.uuid4()), now=self.clock(), gpu_ids=gpu_ids,
                             resolve_ip=self._network_for_ip, image_for=self.image_for,
                             hard_storage=self.hard_storage, docker=self.docker,
                             resource_limits=self.resource_limits, runtime=self.runtime,
                             volume_root=self.volume_root, cdi_prefix=self.cdi_prefix,
                             single_uid=self.single_uid)

    def _labels_args(self, labels: dict) -> list:
        out = []
        for k in sorted(labels):
            out += ['--label', f'{k}={labels[k]}']
        return out

    def _ipv6_args(self) -> list:
        return ['--ipv6=false'] if self.disable_ipv6 else []

    def _ensure_egress_network(self) -> None:
        if self.docker_run(['network', 'inspect', EGRESS_NETWORK]).returncode == 0:
            return
        if self.runtime == 'podman':
            base = ['network', 'create', '--driver', 'bridge', '--disable-dns',
                    '--label', f'{MANAGED}=1', '--label', 'caesr.shared=1']
            out = self.docker_run([*base, '-o', 'isolate=true', EGRESS_NETWORK])
            if out.returncode != 0:
                self._ok([*base, EGRESS_NETWORK], 'create egress network')
            return
        self._ok(['network', 'create', '--driver', 'bridge', *self._ipv6_args(),
                  '-o', 'com.docker.network.bridge.enable_icc=false',
                  '--label', f'{MANAGED}=1', '--label', 'caesr.shared=1', EGRESS_NETWORK], 'create egress network')

    def apply(self, manifest: dict) -> str:
        """Create every object of the Pod (never replaces one) and start its first step; returns
        the Pod UID. Fails when a Pod of that name exists or the plan is unsafe."""
        name = str((manifest.get('metadata') or {}).get('name') or '')
        if self._ids('container', {L_POD: name}):
            raise DockerError(f'pod {name} already exists')
        uid = str(uuid.uuid4())
        want = sum(int(((c.get('resources') or {}).get('limits') or {}).get(GPU_RESOURCE) or 0)
                   for c in (manifest.get('spec') or {}).get('containers') or [])
        self.lease_waits.pop(name, None)
        role = str(((manifest.get('metadata') or {}).get('labels') or {}).get(ROLE_KEY) or 'agent')
        gpus = self._acquire_gpus(uid, want, name, role) if want else []
        if gpus:
            selector = ((manifest.get('spec') or {}).get('nodeSelector') or {}).get(GPU_PRODUCT_KEY)
            self.gpu_checks[name] = self.gpu_model_check(gpus, selector)
        try:
            plan = self.plan(manifest, uid=uid, gpu_ids=gpus)
            errs = check_plan(plan, runtime=self.runtime, volume_root=self.volume_root,
                              cdi_prefix=self.cdi_prefix, single_uid=self.single_uid)
            if errs:
                raise DockerError(f'unsafe {self.runtime} arguments: ' + '; '.join(errs))
            self._create(plan)
        except BaseException:
            with contextlib.suppress(Exception):
                self._remove_uid(uid)
            if gpus:
                self._release_lease(uid)
            raise
        self._main[name] = next(c.docker_name for c in plan.containers if c.kind == 'main')
        if self.start_reaper:
            self.ensure_reaper()
        return uid

    create = apply

    def _create(self, plan: PodPlan) -> None:
        lab = {k: v for k, v in plan.network_labels.items() if k in (MANAGED, L_POD, L_UID, L_CREATED, L_DEADLINE)}
        lab.update({k: v for k, v in plan.network_labels.items() if k.startswith(L_POD_LABEL)})
        if plan.own_network:
            if self.runtime == 'podman':
                # Podman (netavark) does not support Docker's inhibit_ipv4 option; ``--internal``
                # blocks all external routing and ``--disable-dns`` avoids aardvark-dns / systemd-run
                # on clusters without a user systemd session (peers connect by Pod IP only).
                self._ok(['network', 'create', '--driver', 'bridge', '--internal', '--disable-dns',
                          *self._labels_args(lab), plan.own_network], 'create network')
            else:
                # --ipv6=false: inhibit_ipv4 hides the host only on IPv4; a daemon that enables IPv6 by
                # default (default-network-opts) would give the bridge an IPv6 gateway address that every
                # member reaches (found on a real daemon: connection refused, i.e. the host answered).
                # site_config.DOCKER_DISABLE_IPV6 off keeps the daemon default (recorded as relaxed).
                self._ok(['network', 'create', '--driver', 'bridge', '--internal', *self._ipv6_args(),
                          '-o', 'com.docker.network.bridge.inhibit_ipv4=true', *self._labels_args(lab),
                          plan.own_network], 'create network')
        if any(EGRESS_NETWORK in c.networks for c in plan.containers):
            self._ensure_egress_network()
        for v in plan.volumes:
            vlab = {**lab, L_VOL_UID: v['uid'], L_SIZE: v['size']}
            if self.runtime == 'podman' and self.volume_root is not None:
                self._create_podman_volume(v, vlab)
            else:
                self._ok(['volume', 'create', *self._labels_args(vlab), v['docker_name']], 'create volume')
        ids = {}
        for c in plan.containers:
            out = self._ok(c.argv[1:], f'create {c.docker_name}')
            ids[c.docker_name] = out.stdout.decode().strip().splitlines()[-1]
            for net in c.networks[1:]:
                self._ok(['network', 'connect', net, ids[c.docker_name]], f'connect {c.docker_name} to {net}')
        seed = [c for c in plan.containers if c.kind == 'seed']
        for c in seed:
            out = self.docker_run(['start', '-a', ids[c.docker_name]], timeout=300)
            if out.returncode != 0:
                raise DockerError(f'volume seed failed (rc={out.returncode}): '
                                  f'{out.stderr.decode(errors="replace")[-300:]}')
            self._ok(['rm', '-f', ids[c.docker_name]], 'remove seed')
        self._advance(self._pod_containers(plan.name, plan.uid))

    def _advance(self, cs: list) -> bool:
        """Start the next step of a Pod whose earlier steps succeeded; True when it started one."""
        def lab(c):
            return (c.get('Config') or {}).get('Labels') or {}
        cs = sorted((c for c in cs if lab(c).get(L_KIND) in ('init', 'main')), key=lambda c: int(lab(c).get(L_STEP) or 0))
        if any(_start_error(c, self._start_errors) for c in cs):
            return False                         # a failed start is terminal: never retried
        started = False
        for c in cs:
            st = c.get('State') or {}
            if lab(c).get(L_KIND) == 'init':
                if st.get('Status') in UNSTARTED_STATUSES and not _started(st.get('StartedAt')):
                    return self._start(c, 'start init container')
                if st.get('Status') in ('exited', 'dead') and int(st.get('ExitCode') or 0) == 0:
                    continue
                return False                     # running, failed or unknown: wait
            if st.get('Status') in UNSTARTED_STATUSES and not _started(st.get('StartedAt')):
                if not self._start(c, 'start container'):
                    return True                  # changed: the Pod is now Failed
                started = True
        return started

    def _start(self, c: dict, what: str) -> bool:
        """``docker start``; True when it started. A refused start (the daemon answered with an
        error) is recorded and makes the Pod ``Failed`` (``StartError``, Kubernetes' reason for a
        container that could not be started); a CLI time-out still raises (the outcome is unknown)."""
        out = self.docker_run(['start', c['Id']])
        if out.returncode == 0:
            return True
        msg = f'{what} failed (rc={out.returncode}): {out.stderr.decode(errors="replace").strip()[:500]}'
        if out.timed_out:
            raise DockerError(msg)
        self._start_errors[c['Id']] = msg
        return False

    def get_pod(self, name: str, timeout: float | None = None) -> dict | None:
        """The Pod view (``pod_view``); also starts the next step and enforces the deadline."""
        cs = self._pod_containers(name)
        if not cs:
            return None
        now = self.clock()
        lab0 = (cs[0].get('Config') or {}).get('Labels') or {}
        deadline = float(lab0[L_DEADLINE]) if lab0.get(L_DEADLINE) else None
        changed = False
        if deadline is not None and now > deadline:
            running = [c['Id'] for c in cs if (c.get('State') or {}).get('Status') == 'running']
            if running:
                self.docker_run(['kill', *running])
                changed = True
        elif self._advance(cs):
            changed = True
        if changed:
            cs = self._pod_containers(name) or cs
        return pod_view(name, cs, now, start_errors=self._start_errors)

    def get_uid(self, name: str, kind: str = 'pod') -> str | None:
        if kind in ('pvc', 'persistentvolumeclaim'):
            if self.runtime == 'podman' and self.volume_root is not None:
                vols = self._inspect('volume', [name])
            else:
                vols = self._inspect('volume', [name]) if self.docker_run(['volume', 'inspect', name]).returncode == 0 else []
            labels = _obj_labels(vols[0]) if vols else {}
            return labels.get(L_VOL_UID) if labels.get(MANAGED) == '1' else None
        for c in self._pod_containers(name):
            return ((c.get('Config') or {}).get('Labels') or {}).get(L_UID)
        return None

    def get_pvc(self, name: str) -> dict | None:
        if self.runtime == 'podman' and self.volume_root is not None:
            vols = self._inspect('volume', [name])
            if not vols:
                return None
            v = vols[0]
        else:
            if self.docker_run(['volume', 'inspect', name]).returncode != 0:
                return None
            v = self._inspect('volume', [name])[0]
        lab = _obj_labels(v)
        if lab.get(MANAGED) != '1':
            return None
        return {'apiVersion': 'v1', 'kind': 'PersistentVolumeClaim',
                'metadata': {'name': name, 'namespace': NAMESPACE, 'uid': lab.get(L_VOL_UID),
                             'labels': {k[len(L_POD_LABEL):]: v2 for k, v2 in lab.items() if k.startswith(L_POD_LABEL)},
                             'ownerReferences': [{'kind': 'Pod', 'name': lab.get(L_POD), 'uid': lab.get(L_UID)}]},
                'spec': {'resources': {'requests': {'storage': lab.get(L_SIZE)}}},
                'status': {'phase': 'Bound'}}

    def owned_pvc_uid(self, claim: str, pod_uid: str) -> str | None:
        pvc = self.get_pvc(claim)
        meta = (pvc or {}).get('metadata') or {}
        return meta.get('uid') if pod_uid in [o.get('uid') for o in meta.get('ownerReferences') or []] else None

    def _remove_uid(self, uid: str) -> None:
        cs = self._ids('container', {L_UID: uid})
        if cs:
            self._ok(['rm', '-f', *cs], 'remove containers')
        for net in self._ids('network', {L_UID: uid}):
            for n in self._inspect('network', [net]):
                for cid in (n.get('Containers') or {}):
                    self.docker_run(['network', 'disconnect', '-f', net, cid])
            if self.runtime == 'podman':
                # Disconnect any remaining managed container still referencing this network.
                for c in self._inspect('container', self._ids('container', {})):
                    if net in ((c.get('NetworkSettings') or {}).get('Networks') or {}):
                        self.docker_run(['network', 'disconnect', '-f', net, c['Id']])
            self._ok(['network', 'rm', net], 'remove network')
        vols = self._ids('volume', {L_UID: uid})
        if vols:
            if self.runtime == 'podman' and self.volume_root is not None:
                for vname in vols:
                    self._remove_podman_volume(vname)
            else:
                self._ok(['volume', 'rm', '-f', *vols], 'remove volumes')

    def delete(self, name: str, uid: str, kind: str = 'pod') -> bool:
        """Remove the Pod (containers, volumes, own network) only if it carries ``uid``; False if
        already gone. Releases its GPU lease."""
        if kind in ('pvc', 'persistentvolumeclaim'):
            current = self.get_uid(name, 'pvc')
            if current is None:
                return False
            if current != uid:
                raise DockerError(f'volume {name} has uid {current}, not {uid}; refusing to delete')
            if self.runtime == 'podman' and self.volume_root is not None:
                self._remove_podman_volume(name)
            else:
                self._ok(['volume', 'rm', name], 'remove volume')
            return True
        others = {((c.get('Config') or {}).get('Labels') or {}).get(L_UID) for c in self._pod_containers(name)}
        if others - {uid}:
            raise DockerError(f'pod {name} has uid {sorted(others - {uid})}, not {uid}; refusing to delete')
        if not uid or not self.owner_alive(uid):
            if uid:
                self._release_lease(uid)
            return False
        self._remove_uid(uid)
        self._main.pop(name, None)
        self._release_lease(uid)
        return True

    def is_gone(self, name: str, uid: str, kind: str = 'pod') -> bool:
        if kind in ('pvc', 'persistentvolumeclaim'):
            return self.get_uid(name, 'pvc') != uid
        return not (self._ids('container', {L_UID: uid}) or self._ids('volume', {L_UID: uid})
                    or self._ids('network', {L_UID: uid}))

    def confirm_gone(self, name: str, uid: str, kind: str = 'pod', timeout: float = 120.0,
                     interval: float = 2.0) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            try:
                if self.is_gone(name, uid, kind):
                    return True
            except KubeError:
                pass
            if time.monotonic() >= deadline:
                return False
            time.sleep(interval)

    def wait_ready(self, name: str, timeout: float, interval: float = 2.0, *, gate_watch=None,
                   queue_watch=None) -> dict:
        """Wait until the Pod is Ready (``gate_watch``/``queue_watch`` are accepted and ignored:
        there is no scheduler)."""
        deadline = time.monotonic() + timeout
        while True:
            pod = self.get_pod(name)
            if pod is None:
                raise DockerError(f'pod {name} disappeared while waiting for readiness')
            status = pod['status']
            if status.get('phase') in ('Failed', 'Succeeded'):
                raise DockerError(f'pod {name} ended in phase {status.get("phase")}: '
                                  f'{status.get("reason", "")} {status.get("message", "")}'.strip())
            for cs in status.get('initContainerStatuses') or []:
                term = (cs.get('state') or {}).get('terminated')
                if term and term.get('exitCode', 0) != 0:
                    raise DockerError(f'init container {cs.get("name")} failed (exit {term.get("exitCode")}, '
                                      f'{term.get("reason")})')
            if any(c.get('type') == 'Ready' and c.get('status') == 'True' for c in status['conditions']):
                return pod
            if time.monotonic() >= deadline:
                raise DockerError(f'pod {name} not ready after {timeout:.0f}s (phase {status.get("phase")})')
            time.sleep(interval)

    def recover_created(self, manifest: dict, label_key: str) -> str | None:
        meta = manifest.get('metadata') or {}
        want = (meta.get('labels') or {}).get(label_key)
        if not want:
            return None
        try:
            pod = self.get_pod(meta['name'])
        except (KubeError, ValueError):
            return None
        pm = (pod or {}).get('metadata') or {}
        return pm.get('uid') if (pm.get('labels') or {}).get(label_key) == want else None

    def logs(self, name: str, container: str, limit_bytes: int = 65536) -> str:
        out = self.docker_run(['logs', '--tail', '2000', f'{name}.{container}'])
        if out.returncode != 0:
            return ''
        return (out.stdout + out.stderr)[-limit_bytes:].decode(errors='replace')

    # Scheduler reads: there is no scheduler.
    def events_for(self, name: str, kind: str | None = None, **_kw) -> list:
        return []

    def get_workload(self, name: str, **_kw):
        return None

    def get_clusterqueues(self, timeout: float = 30) -> dict:
        return {'items': []}

    def list_pods(self, selector: str, timeout: float = 30) -> dict:
        return {'items': self._list_by_selector(selector, kinds=('pod',))}

    def _list_by_selector(self, selector: str, kinds=('pod', 'pvc')) -> list[dict]:
        # one set-based term 'key in (v1,v2,...)' (sweep.sweep after several simulator attempts, the
        # evaluate_c2 leftover check): the union of the 'key=v' lists, each object once
        m = re.fullmatch(r'\s*([^\s=!,()]+)\s+in\s+\(([^()]*)\)\s*', selector)
        if m:
            items, seen = [], set()
            for v in [x.strip() for x in m.group(2).split(',') if x.strip()]:
                for it in self._list_by_selector(f'{m.group(1)}={v}', kinds=kinds):
                    key = (it.get('kind'), (it.get('metadata') or {}).get('name'))
                    if key not in seen:
                        seen.add(key)
                        items.append(it)
            return items
        filters = {}
        for part in [p for p in selector.split(',') if p]:
            k, eq, v = part.partition('=')
            if not eq or not k:
                raise DockerError(f'unsupported selector {selector!r}')
            filters[L_POD_LABEL + k] = v
        items = []
        if 'pod' in kinds:
            names = sorted({((c.get('Config') or {}).get('Labels') or {}).get(L_POD)
                            for c in self._inspect('container', self._ids('container', filters))})
            items += [p for p in (self.get_pod(n) for n in names if n) if p]
        if 'pvc' in kinds:
            items += [p for p in (self.get_pvc(n) for n in self._ids('volume', filters)) if p]
        return items

    # -- kubectl compatibility (the raw ``run`` calls of the callers) ----------------------
    def run(self, args: list, *, stdin: bytes | None = None, timeout: float | None = None) -> ExecOutput:
        """Answer the raw ``kubectl`` argument lists the harness sends (see module docstring)."""
        a = [str(x) for x in args]

        def done(text: str = '', rc: int = 0, err: str = '') -> ExecOutput:
            return ExecOutput(rc, text.encode(), err.encode())
        try:
            if a[:2] == ['config', 'view']:
                return done(NAMESPACE)
            if a[:2] == ['get', 'nodes']:
                return done('')
            if len(a) >= 4 and a[0] == 'get' and a[2] == '-l':
                kinds = {'pod': 'pod', 'pods': 'pod', 'pvc': 'pvc', 'persistentvolumeclaims': 'pvc'}
                want = tuple(kinds[k] for k in a[1].split(','))
                items = self._list_by_selector(a[3], kinds=want)
                fmt = a[a.index('-o') + 1] if '-o' in a else 'name'
                if fmt == 'name':
                    return done(''.join(f'{"pod" if i["kind"] == "Pod" else "persistentvolumeclaim"}/'
                                        f'{i["metadata"]["name"]}\n' for i in items))
                return done(json.dumps({'kind': 'List', 'items': items}))
            if len(a) >= 3 and a[0] == 'get' and a[1] in ('pod', 'pvc'):
                obj = self.get_pod(a[2]) if a[1] == 'pod' else self.get_pvc(a[2])
                if obj is None:
                    return done(rc=1, err=f'Error from server (NotFound): {a[1]} "{a[2]}" not found')
                fmt = a[a.index('-o') + 1] if '-o' in a else 'json'
                meta = obj['metadata']
                paths = {'jsonpath={.metadata.uid}': meta.get('uid') or '',
                         'jsonpath={.metadata.namespace}': NAMESPACE,
                         'jsonpath={.metadata.uid} {.metadata.ownerReferences[*].uid}':
                             ' '.join([meta.get('uid') or ''] + [o.get('uid') or '' for o in meta.get('ownerReferences') or []]),
                         'json': json.dumps(obj)}
                if fmt in paths:
                    return done(paths[fmt])
        except (DockerError, KeyError, ValueError, IndexError) as e:
            return done(rc=1, err=str(e)[:500])
        return done(rc=64, err=f'unsupported on the docker backend: kubectl {" ".join(a[:4])}')

    # -- exec (same semantics as Kube: argv only, secrets on stdin) -----------------------
    def _main_container(self, pod: str) -> str:
        if pod not in self._main:
            cs = [c for c in self._pod_containers(pod) if ((c.get('Config') or {}).get('Labels') or {}).get(L_KIND) == 'main']
            if not cs:
                raise DockerError(f'pod {pod} not found')
            first = min(cs, key=lambda c: int(((c.get('Config') or {}).get('Labels') or {}).get(L_STEP) or 0))
            self._main[pod] = f'{pod}.{first["Config"]["Labels"][L_CONTAINER]}'
        return self._main[pod]

    def exec_argv(self, pod: str, argv: list, *, container: str | None = None, stdin: bool = False) -> list:
        self._guard()
        target = f'{pod}.{container}' if container else self._main_container(pod)
        return [self.docker, 'exec', *(['-i'] if stdin else []), target, *map(str, argv)]

    # The exec family (exec, exec_stream_in, exec_stream_out) comes from PodBackend: it only
    # builds commands with ``self.exec_argv``.

    # -- isolation probe ----------------------------------------------------------------
    def _gateways(self, networks=None) -> list[str]:
        """Gateways of ``networks`` (default: every network of ours) and of the default bridge."""
        names = list(networks) if networks is not None else self._ids('network', {})
        default_bridge = 'podman' if self.runtime == 'podman' else 'bridge'
        return self._gateways_of(names + [default_bridge])

    def _gateways_of(self, networks) -> list[str]:
        """Gateway addresses (IPv4 and IPv6) of exactly ``networks``."""
        names = [x for x in dict.fromkeys(networks) if x not in ('none', 'host') and not x.startswith('container:')]
        gws = set()
        for n in self._inspect('network', names):
            for cfg in (n.get('IPAM') or {}).get('Config') or []:
                if cfg.get('Gateway'):
                    gws.add(cfg['Gateway'])
            for sub in n.get('subnets') or []:
                if sub.get('gateway'):
                    gws.add(sub['gateway'])
        return sorted(gws)

    def _main_networks(self, name: str) -> list[str]:
        cs = [c for c in self._pod_containers(name) if ((c.get('Config') or {}).get('Labels') or {}).get(L_KIND) == 'main']
        if not cs:
            return []
        first = min(cs, key=lambda c: int(((c.get('Config') or {}).get('Labels') or {}).get(L_STEP) or 0))
        nets = sorted(((first.get('NetworkSettings') or {}).get('Networks') or {}))
        return nets or [str((first.get('HostConfig') or {}).get('NetworkMode') or 'none')]

    def neutral_probe_targets(self, name: str) -> list:
        """``[[label, host, port]]`` the in-container network probes try instead of the cluster
        service address: the documentation address and the gateways of the Pod's networks and the
        default bridge (the host) on :data:`HOST_GATEWAY_PORTS`. All must fail."""
        out = [[f'{NEUTRAL_PROBE_LABEL} {NEUTRAL_PROBE_ADDRESS}:443', NEUTRAL_PROBE_ADDRESS, 443]]
        for gw in self._gateways(self._main_networks(name)):
            out += [[f'host-gateway {gw}:{p}', gw, p] for p in HOST_GATEWAY_PORTS]
        return out

    def network_evidence(self, name: str) -> dict:
        """What replaces the ``egress-fw`` container's log: the Pod's egress list and networks."""
        cs = [c for c in self._pod_containers(name) if ((c.get('Config') or {}).get('Labels') or {}).get(L_KIND) == 'main']
        lab = ((cs[0].get('Config') or {}).get('Labels') or {}) if cs else {}
        mode = 'podman-rootless-network' if self.runtime == 'podman' else 'docker-network'
        rec = {'mode': mode, 'pod': name, 'egress': _parse_egress(lab.get(L_EGRESS) or ''),
               'networks': self._main_networks(name) if cs else [], 'ipv6_disabled': self.disable_ipv6}
        if self.runtime == 'podman':
            rec['podman_rootless_gateway_relaxed'] = self.relaxed_gateways(name) if cs else []
            if self.single_uid:
                rec['podman_single_uid'] = True
        elif not self.disable_ipv6:
            rec['ipv6_gateway_check_relaxed'] = self.relaxed_ipv6_gateways(name) if cs else []
        return rec

    def relaxed_ipv6_gateways(self, name: str) -> list[str]:
        """With ``site_config.DOCKER_DISABLE_IPV6`` off (networks keep the daemon's IPv6 default):
        the IPv6 gateway addresses of the Pod's own networks (ours, :data:`NETWORK_PREFIX`; not the
        shared egress network or the default bridge), whose refusal the isolation probe accepts.
        Empty when IPv6 is disabled (the default): nothing is relaxed."""
        if self.disable_ipv6:
            return []
        nets = [n for n in self._main_networks(name) if n.startswith(NETWORK_PREFIX)]
        return [g for g in self._gateways_of(nets) if ':' in g]

    def relaxed_gateways(self, name: str) -> list[str]:
        """Gateway addresses whose ``ECONNREFUSED`` is accepted by :meth:`probe_isolation`.
        Under Docker: :meth:`relaxed_ipv6_gateways`. Under rootless Podman: gateways of this Pod's
        own ``--internal`` networks (netavark has no ``inhibit_ipv4``; the bridge IP lives in the
        rootless netns, not on the host)."""
        if self.runtime == 'podman':
            nets = [n for n in self._main_networks(name) if n.startswith(NETWORK_PREFIX)]
            return self._gateways_of(nets)
        return self.relaxed_ipv6_gateways(name)

    def peer_addresses(self, name: str) -> list[str]:
        """Addresses of the other containers on the Pod's networks (not the shared egress
        network, where inter-container traffic is off): every peer the Pod can reach."""
        own = {c['Id'] for c in self._pod_containers(name)}
        nets = [n for n in self._main_networks(name) if n.startswith(NETWORK_PREFIX)]
        out = set()
        for net in self._inspect('network', nets) if nets else []:
            for cid, ep in (net.get('Containers') or {}).items():
                ip = str(ep.get('IPv4Address', '')).split('/')[0]
                if cid not in own and ip:
                    out.add(ip)
        if nets and not out:
            net_set = set(nets)
            for c in self._inspect('container', self._ids('container', {})):
                if c.get('Id') in own:
                    continue
                for nname, ep in ((c.get('NetworkSettings') or {}).get('Networks') or {}).items():
                    if nname in net_set:
                        ip = str((ep or {}).get('IPAddress', '')).split('/')[0]
                        if ip:
                            out.add(ip)
        return sorted(out)

    def probe_isolation(self, name: str, *, container: str | None = None, timeout: float = 240) -> dict:
        """Run :data:`ISOLATION_PROBE` in the Pod: its egress targets must connect; public
        addresses, the metadata address, every gateway of our networks and the default bridge and
        external DNS must not; on every peer sharing a network (:meth:`peer_addresses`, both
        directions of a relation) no TCP port but an allowed egress target may be open."""
        cs = [c for c in self._pod_containers(name) if ((c.get('Config') or {}).get('Labels') or {}).get(L_KIND) == 'main']
        if not cs:
            raise DockerError(f'pod {name} not found')
        clabels = (cs[0].get('Config') or {}).get('Labels') or {}
        egress = _parse_egress(clabels.get(L_EGRESS) or '')
        late = clabels.get(L_POD_LABEL + LATE_EGRESS_KEY) == '1'
        denied = (list(DENIED_TARGETS) + [(NEUTRAL_PROBE_ADDRESS, 443)]
                  + [(g, p) for g in self._gateways() for p in GATEWAY_PORTS])
        cfg = json.dumps({'allowed': egress, 'denied': denied, 'dns': list(DNS_TARGETS),
                          'peers': self.peer_addresses(name)})
        out = self.exec(name, ['python3', '-I', '-c', ISOLATION_PROBE, cfg], timeout=timeout, container=container)
        if self.runtime == 'podman':
            verdict = isolation_verdict(out.stdout.decode(errors='replace'), relaxed=self.relaxed_gateways(name),
                                        late_egress=late, relaxed_key='podman_rootless_gateway_relaxed',
                                        relaxed_reason='rootless podman netavark internal bridge gateway')
        else:
            verdict = isolation_verdict(out.stdout.decode(errors='replace'), relaxed=self.relaxed_ipv6_gateways(name),
                                        late_egress=late)
        verdict['exec_rc'] = out.returncode
        verdict['ipv6_disabled'] = self.disable_ipv6
        if self.runtime == 'podman' and verdict.get('result') is not None:
            verdict.setdefault('podman_rootless_gateway_relaxed',
                               {'addresses': [], 'refused_targets_accepted': [],
                                'reason': 'rootless podman netavark internal bridge gateway'})
        elif not self.disable_ipv6 and verdict.get('result') is not None:
            verdict.setdefault('ipv6_gateway_relaxed', {'addresses': [], 'refused_targets_accepted': [],
                                                        'reason': 'site_config.DOCKER_DISABLE_IPV6 off'})
        return verdict

    # -- reaper -------------------------------------------------------------------------
    def reap_once(self, now: float | None = None) -> dict:
        return reap_once(self, now=self.clock() if now is None else now)

    def ensure_reaper(self) -> None:
        """Start the detached reaper loop unless one holds the lock (it exits when idle)."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with open(self.state_dir / 'reaper.lock', 'a+') as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return                                    # a reaper is running
            fcntl.flock(fh, fcntl.LOCK_UN)
        log = open(self.state_dir / 'reaper.log', 'ab')
        subprocess.Popen([sys.executable, '-m', 'caesrbench.agentpod.docker_backend', '--docker', self.docker,
                          '--runtime', self.runtime, '--state-dir', str(self.state_dir), 'reap', '--watch'],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                         env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        log.close()


def reap_once(backend: DockerBackend, *, now: float, grace_sec: float = REAP_GRACE_SEC,
              max_age_sec: float = MAX_AGE_SEC) -> dict:
    """Kill containers past their deadline; remove every object of a Pod ``grace_sec`` after its
    deadline (or ``max_age_sec`` after creation without one); remove managed volumes/networks
    without containers on the same rule; recover stale GPU leases. Returns what it did."""
    report = {'killed': [], 'removed_pods': [], 'leases_freed': [], 'errors': []}
    cs = backend._inspect('container', backend._ids('container', {}))
    seen: dict[str, dict] = {}
    for c in cs:
        lab = (c.get('Config') or {}).get('Labels') or {}
        uid = lab.get(L_UID)
        if not uid:
            continue
        rec = seen.setdefault(uid, {'name': lab.get(L_POD), 'deadline': lab.get(L_DEADLINE),
                                    'created': lab.get(L_CREATED), 'running': []})
        if (c.get('State') or {}).get('Status') == 'running':
            rec['running'].append(c['Id'])
    for kind in ('volume', 'network'):
        for obj in backend._inspect(kind, backend._ids(kind, {})):
            lab = _obj_labels(obj)
            if lab.get(L_UID) and lab[L_UID] not in seen:
                seen[lab[L_UID]] = {'name': lab.get(L_POD), 'deadline': lab.get(L_DEADLINE),
                                    'created': lab.get(L_CREATED), 'running': []}
    for uid, rec in sorted(seen.items()):
        try:
            limit = (float(rec['deadline']) if rec.get('deadline')
                     else float(rec.get('created') or 0.0) + max_age_sec)
        except ValueError:
            limit = 0.0
        try:
            if now > limit and rec['running']:
                backend.docker_run(['kill', *rec['running']])
                report['killed'] += rec['running']
            if now > limit + grace_sec:
                backend._remove_uid(uid)
                report['removed_pods'].append({'name': rec['name'], 'uid': uid})
                backend._release_lease(uid)
        except KubeError as e:
            report['errors'].append(f'{rec["name"]} {uid}: {e}'[:300])
    try:
        if backend.gpu_ids():
            report['leases_freed'] = backend.leases.recover(backend.owner_alive)
    except (KubeError, OSError) as e:
        report['errors'].append(f'leases: {e}'[:300])
    report['pods_seen'] = len(seen)
    return report


def _reap_loop(backend: DockerBackend, interval: float, idle_exit: float) -> int:
    with open(backend.state_dir / 'reaper.lock', 'a+') as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0
        idle_since = None
        while True:
            rep = backend.reap_once()
            if rep['killed'] or rep['removed_pods'] or rep['leases_freed'] or rep['errors']:
                print(json.dumps({'utc': _utc(), **rep}), flush=True)
            if rep['pods_seen'] == 0:
                idle_since = idle_since or time.monotonic()
                if time.monotonic() - idle_since >= idle_exit:
                    return 0
            else:
                idle_since = None
            time.sleep(interval)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog='python -m caesrbench.agentpod.docker_backend')
    ap.add_argument('--docker', default=None)
    ap.add_argument('--runtime', choices=RUNTIMES, default=None)
    ap.add_argument('--state-dir', default=None)
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('reap', help='kill/remove objects past their deadline; recover stale GPU leases')
    r.add_argument('--watch', action='store_true')
    r.add_argument('--interval', type=float, default=30.0)
    r.add_argument('--idle-exit', type=float, default=600.0)
    sub.add_parser('leases', help='show GPU leases')
    a = ap.parse_args(argv)
    runtime = a.runtime
    if runtime is None:
        if a.docker and 'podman' in Path(a.docker).name.lower():
            runtime = 'podman'
        else:
            from caesrbench.agentpod.backend import backend_name
            bname = backend_name()
            runtime = bname if bname in RUNTIMES else 'docker'
    b = DockerBackend(docker=a.docker, state_dir=a.state_dir, start_reaper=False, runtime=runtime)
    if a.cmd == 'leases':
        print(json.dumps(b.leases.held(), indent=1, sort_keys=True))
        return 0
    if a.watch:
        return _reap_loop(b, a.interval, a.idle_exit)
    print(json.dumps(b.reap_once(), sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
