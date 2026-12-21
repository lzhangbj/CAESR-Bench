"""Agent Pod manifest builder and safety check (DESIGN.md "Target structure").

``build_agent_pod`` produces one ordinary uid/gid-1000 container plus root
init containers that write the egress firewall and prepare the workspace.
``check_agent_pod`` returns every safety violation; launchers refuse to create
a Pod for which it returns anything.

Firewall method, one setting: ``CAESRBENCH_AGENTPOD_FW_MODE``.

* ``preloaded`` (default): the firewall init container ``egress-fw`` runs
  :data:`FIREWALL_RULES_SCRIPT` in :data:`FW_IMAGE`, the cluster's own kube-proxy
  image (on every node already; ``/bin/sh``, iptables/ip6tables 1.8.9, nft backend),
  with only ``NET_ADMIN`` and no volumes; no network install. A second init container
  ``prep`` (Pod image, root, only ``CHOWN``) runs :data:`PREP_SCRIPT` (workspace and
  materials directories).
* ``apt``: the previous layout: one ``egress-fw`` container on the Pod image running
  :data:`FIREWALL_SCRIPT` (directories, iptables installed with apt, rules).
"""
from __future__ import annotations

import copy
import ipaddress
import math
import os
import re

from caesrbench import site_config
from caesrbench.agentpod import nodes as node_exclusion
# queue + node-pool rule (Kubernetes only; nothing without a cluster scheduler)
from caesrbench.agentpod.backend import apply_placement, placement_errors, placement_spec_fields

DEFAULT_IMAGE = site_config.POD_IMAGE
LABEL_KEY = 'caesrbench-agentpod'
NAME_PREFIX = 'wb-ap-'
AGENT_UID = 1000
AGENT_GID = 1000
MAIN_CONTAINER = 'agent'
FIREWALL_CONTAINER = 'egress-fw'
LOADER_CONTAINER = 'loader'
PREP_CONTAINER = 'prep'
# Firewall method (see module docstring). The kube-proxy image is pinned by tag and digest
# (the digest every kube-proxy Pod of the cluster reports).
FW_MODE_ENV = 'CAESRBENCH_AGENTPOD_FW_MODE'
FW_MODE_PRELOADED = 'preloaded'
FW_MODE_APT = 'apt'
FW_MODES = (FW_MODE_PRELOADED, FW_MODE_APT)
DEFAULT_FW_MODE = FW_MODE_PRELOADED
FW_IMAGE = ('registry.k8s.io/kube-proxy:v1.35.5@sha256:'
            'e0e870b4d819cdd2999bfd223c64342d1533851e3a36f63a8bce1919e51e3904')
WORK_VOLUME = 'work'
# Per-run volume layout: the volume root holds ``work/`` and ``logs/`` side by
# side. ``work`` is the workspace ``/work`` (with ``home``, ``tmp``, ``submission``,
# ``.caesrbench``); ``work/tmp`` is also ``/tmp`` (one directory, ``TMPDIR=/work/tmp``);
# ``logs`` is ``/logs`` (``/logs/agent``: the CLI's logs and the trace). The logs are on the
# same fixed-size volume as before but never inside the agent's working directory (Harbor's
# layout). In the older layout the volume root was ``/work`` itself, so ``/work/logs`` was ``/logs``.
WORK_SUBPATH = 'work'
LOGS_SUBPATH = 'logs'
TMP_SUBPATH = WORK_SUBPATH + '/tmp'
WORK_MOUNTS = ({'name': WORK_VOLUME, 'mountPath': '/work', 'subPath': WORK_SUBPATH},
               {'name': WORK_VOLUME, 'mountPath': '/tmp', 'subPath': TMP_SUBPATH},
               {'name': WORK_VOLUME, 'mountPath': '/logs', 'subPath': LOGS_SUBPATH})
# Directory preparation (``prep``; ``apt`` mode: ``egress-fw``) sees the same two trees.
INIT_WORK_MOUNTS = WORK_MOUNTS[0], WORK_MOUNTS[2]
MATERIALS_VOLUME = 'materials'
MATERIALS_ROOT = '/m'               # materials volume in the init containers
LOADED_MARKER = MATERIALS_ROOT + '/.loaded'
GPU_RESOURCE = 'nvidia.com/gpu'
_SUBDIR = re.compile(r'[a-z0-9][a-z0-9._-]{0,62}')
STORAGE_CLASS = 'csi-driver-lvm-striped'
IMAGE_PULL_SECRETS = site_config.IMAGE_PULL_SECRETS     # Kubernetes only
ALLOWED_VOLUME_TYPES = {'ephemeral', 'emptyDir'}
INIT_ALLOWED_CAPS = {'NET_ADMIN'}            # firewall container (only one with NET_ADMIN)
PREP_ALLOWED_CAPS = {'CHOWN'}                # directory preparation container

# PID 1 of trusted service containers (simulator Pods): idles and reaps orphans; TERM/INT end it.
IDLE_SCRIPT = 'trap "exit 0" TERM INT; while :; do sleep 3600 & wait; done'

# PID 1 of the agent container: idles and reaps orphaned detached commands, and the
# agent (same uid, same PID namespace) cannot end it. The signals a shell may catch on its own
# (dash catches INT under ``sh -c``) or that the old script trapped are set to SIG_IGN; for every
# other signal PID 1 keeps the default action, which the kernel never applies to a PID-namespace
# init for a signal sent from inside its namespace (KILL and STOP included). ``kill -- -1`` never
# reaches PID 1. Killing the ``sleep`` child only ends that ``wait``; the loop starts one new
# ``sleep`` per kill (it never runs without a blocking child, so it cannot spin on its own). Pod
# deletion: the runtime's TERM is ignored as well, so the kubelet ends the container with KILL
# after ``terminationGracePeriodSeconds`` (3 s).
AGENT_IDLE_SIGNALS = ('HUP', 'INT', 'QUIT', 'TERM')
AGENT_IDLE_SCRIPT = ("trap '' " + ' '.join(AGENT_IDLE_SIGNALS)
                     + '; while :; do sleep 3600 & wait; done')

# Runs as root in the init container. Egress targets arrive in WB_EGRESS as
# "ip,port ip,port"; empty means no egress at all. Any failure exits non-zero,
# so the agent container never starts.
FIREWALL_SCRIPT = r'''
set -eu
umask 022
for d in /work/home /work/tmp /work/submission /work/.caesrbench/exec /logs/agent; do
  mkdir -p "$d"
done
chown 1000:1000 /work /work/home /work/submission /work/.caesrbench /work/.caesrbench/exec /logs /logs/agent
chmod 0755 /work/home /work/submission /work/.caesrbench /work/.caesrbench/exec /logs /logs/agent
chmod 1777 /work/tmp
# Materials volume (optional): one directory per read-only mount, owned by the loader uid.
if [ -n "${WB_MATERIAL_DIRS:-}" ]; then
  for d in $WB_MATERIAL_DIRS; do mkdir -p "/m/$d"; chown 1000:1000 "/m/$d"; done
  chown 1000:1000 /m
fi
if ! command -v iptables >/dev/null 2>&1 || ! command -v ip6tables >/dev/null 2>&1; then
  echo "installing iptables"
  # Bounded: a node with a broken mirror route once hung here for 28 minutes.
  timeout 120 apt-get update -qq >/dev/null || { echo "apt-get update failed or timed out"; exit 12; }
  DEBIAN_FRONTEND=noninteractive timeout 180 apt-get install -y -qq --no-install-recommends iptables >/dev/null \
    || { echo "apt-get install iptables failed or timed out"; exit 13; }
fi
iptables --version
for T in iptables ip6tables; do
  $T -P OUTPUT DROP
  $T -F OUTPUT
  $T -A OUTPUT -o lo -j ACCEPT
  $T -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
done
for t in ${WB_EGRESS:-}; do
  ip="${t%,*}"; port="${t##*,}"
  case "$ip" in
    *:*) ip6tables -A OUTPUT -p tcp -d "$ip" --dport "$port" -j ACCEPT ;;
    *) iptables -A OUTPUT -p tcp -d "$ip" --dport "$port" -j ACCEPT ;;
  esac
done
iptables -A OUTPUT -p tcp -j REJECT --reject-with tcp-reset
iptables -A OUTPUT -j REJECT --reject-with icmp-admin-prohibited
ip6tables -A OUTPUT -p tcp -j REJECT --reject-with tcp-reset
ip6tables -A OUTPUT -j REJECT --reject-with icmp6-adm-prohibited
echo "--- rules"; iptables -S OUTPUT; ip6tables -S OUTPUT
echo FIREWALL_DONE
'''

# Preloaded mode, firewall container: the rule part of FIREWALL_SCRIPT unchanged (no
# directories, no install). The kube-proxy image has /bin/sh but no mkdir/chown.
FIREWALL_RULES_SCRIPT = 'set -eu\n' + FIREWALL_SCRIPT[FIREWALL_SCRIPT.index('iptables --version'):]

# Preloaded mode, ``prep`` container (Pod image, root, only CAP_CHOWN): the directory part
# of FIREWALL_SCRIPT, with every chmod before the chown (chmod of a file root no longer
# owns would need CAP_FOWNER).
PREP_SCRIPT = r'''
set -eu
umask 022
for d in /work/home /work/tmp /work/submission /work/.caesrbench/exec /logs/agent; do
  mkdir -p "$d"
done
chmod 0755 /work/home /work/submission /work/.caesrbench /work/.caesrbench/exec /logs /logs/agent
chmod 1777 /work/tmp
chown 1000:1000 /work /work/home /work/submission /work/.caesrbench /work/.caesrbench/exec /logs /logs/agent
if [ -n "${WB_MATERIAL_DIRS:-}" ]; then
  for d in $WB_MATERIAL_DIRS; do mkdir -p "/m/$d"; chown 1000:1000 "/m/$d"; done
  chown 1000:1000 /m
fi
echo PREP_DONE
'''


def resolve_fw_mode(mode: str | None = None) -> str:
    """The firewall method: ``mode`` if given, else ``$CAESRBENCH_AGENTPOD_FW_MODE``, else
    :data:`DEFAULT_FW_MODE`. Unknown values raise (never a silent fallback)."""
    m = (mode or os.environ.get(FW_MODE_ENV) or DEFAULT_FW_MODE).strip()
    if m not in FW_MODES:
        raise ValueError(f'{FW_MODE_ENV} must be one of {FW_MODES}, got {m!r}')
    return m


_FW_RES = {'cpu': '500m', 'memory': '512Mi', 'ephemeral-storage': '512Mi'}


def firewall_container(egress_value: str, *, mode: str | None = None, pod_image: str = DEFAULT_IMAGE,
                       extra_env=(), volume_mounts=()) -> dict:
    """The ``egress-fw`` init container. ``env[0]`` is always ``WB_EGRESS``. In ``apt`` mode it
    runs FIREWALL_SCRIPT on ``pod_image`` with ``volume_mounts`` and ``extra_env`` (it also
    prepares directories); in ``preloaded`` mode both are ignored (no volumes at all)."""
    env = [{'name': 'WB_EGRESS', 'value': egress_value}]
    if resolve_fw_mode(mode) == FW_MODE_APT:
        return {
            'name': FIREWALL_CONTAINER, 'image': pod_image, 'imagePullPolicy': 'IfNotPresent',
            'command': ['/bin/sh', '-c', FIREWALL_SCRIPT],
            'env': env + [dict(e) for e in extra_env],
            'resources': {'requests': dict(_FW_RES), 'limits': dict(_FW_RES)},
            # Default capabilities are kept on purpose: apt needs setuid/setgid/chown.
            'securityContext': {'runAsUser': 0, 'runAsNonRoot': False, 'privileged': False,
                                'allowPrivilegeEscalation': False,
                                'capabilities': {'add': ['NET_ADMIN']}},
            'volumeMounts': [dict(m) for m in volume_mounts]}
    return {
        'name': FIREWALL_CONTAINER, 'image': FW_IMAGE, 'imagePullPolicy': 'IfNotPresent',
        'command': ['/bin/sh', '-c', FIREWALL_RULES_SCRIPT],
        'env': env,
        'resources': {'requests': dict(_FW_RES), 'limits': dict(_FW_RES)},
        'securityContext': {'runAsUser': 0, 'runAsNonRoot': False, 'privileged': False,
                            'allowPrivilegeEscalation': False,
                            'capabilities': {'drop': ['ALL'], 'add': ['NET_ADMIN']}}}


def prep_container(image: str, extra_env, volume_mounts) -> dict:
    """The ``prep`` init container of the preloaded mode (root, only CAP_CHOWN)."""
    res = {'cpu': '100m', 'memory': '128Mi', 'ephemeral-storage': '64Mi'}
    return {
        'name': PREP_CONTAINER, 'image': image, 'imagePullPolicy': 'IfNotPresent',
        'command': ['/bin/sh', '-c', PREP_SCRIPT],
        'env': [dict(e) for e in extra_env],
        'resources': {'requests': dict(res), 'limits': dict(res)},
        'securityContext': {'runAsUser': 0, 'runAsNonRoot': False, 'privileged': False,
                            'allowPrivilegeEscalation': False,
                            'capabilities': {'drop': ['ALL'], 'add': ['CHOWN']}},
        'volumeMounts': [dict(m) for m in volume_mounts]}

# Loader init container (uid 1000): idles until the host has streamed every
# material in with ``kubectl exec -i -c loader`` and written the marker.
# Two clocks. Before the host writes ``/m/.loading`` (it does so as soon as it holds a
# host-wide load slot, :mod:`load_slots`) the loader waits at most WB_LOAD_TIMEOUT (the start wait)
# + WB_LOAD_SLOT_WAIT (the load-slot wait allowance) seconds, then exits 3 (LOAD_WAIT_TIMEOUT).
# From ``/m/.loading`` on, loading has WB_LOAD_TIMEOUT seconds of its own, then exit 1
# (LOAD_TIMEOUT). With WB_LOAD_SLOT_WAIT unset or 0 and no ``.loading`` marker this is the
# earlier script's single WB_LOAD_TIMEOUT wait.
LOADED_MARKER = '/m/.loaded'
LOADING_MARKER = '/m/.loading'
LOADER_EXIT_LOAD_TIMEOUT = 1
LOADER_EXIT_WAIT_TIMEOUT = 3
LOADER_SCRIPT = ('i=0; j=0; T="${WB_LOAD_TIMEOUT:-1800}"; W="${WB_LOAD_SLOT_WAIT:-0}"; '
                 'while [ ! -e /m/.loaded ]; do '
                 'if [ -e /m/.loading ]; then j=$((j+1)); '
                 '[ "$j" -gt "$T" ] && { echo LOAD_TIMEOUT; exit 1; }; '
                 'else i=$((i+1)); '
                 '[ "$i" -gt $((T+W)) ] && { echo LOAD_WAIT_TIMEOUT; exit 3; }; fi; '
                 'sleep 1; done; echo LOADED')


def _egress_value(egress) -> str:
    items = []
    for ip, port in egress:
        addr = ipaddress.ip_address(str(ip))  # raises on hostnames: rules are by IP only
        port = int(port)
        if not 0 < port < 65536:
            raise ValueError(f'bad egress port {port}')
        items.append(f'{addr},{port}')
    return ' '.join(items)


def _res(cpu, memory, storage):
    r = {'cpu': str(cpu), 'memory': str(memory), 'ephemeral-storage': str(storage)}
    return {'requests': dict(r), 'limits': dict(r)}


def build_agent_pod(*, name: str, order_id: str, image: str = DEFAULT_IMAGE,
                    egress=(), workspace_size: str = '2Gi', cpu='1', memory='2Gi',
                    ephemeral_storage='1Gi', env: dict | None = None,
                    extra_volumes=(), extra_mounts=(), queue: str = 'training',
                    active_deadline_seconds: int | None = None, labels: dict | None = None,
                    init_image: str | None = None,
                    image_pull_secrets=None, gpu_count: int = 0,
                    node_selector: dict | None = None, materials: dict | None = None,
                    memory_mounts: dict | None = None, container_env: dict | None = None,
                    loader_cpu='2', loader_memory='4Gi', load_timeout_sec: int = 1800,
                    exclude_nodes=(), fw_mode: str | None = None, load_slot_wait_sec: int = 0,
                    loader_before_firewall: bool = False, ports=()) -> dict:
    """Return the agent Pod manifest.

    egress: iterable of ``(ip, port)`` TCP targets; empty means no egress.
    env: non-secret container environment (secrets go through exec stdin).
    extra_volumes: Pod-local volume dicts (``emptyDir`` or generic ``ephemeral``).
    extra_mounts: ``(volume_name, sub_path, mount_path)``; always read-only.
    gpu_count / node_selector: whole GPUs for the agent container and node choice.
    materials: ``{"size": "9Gi", "mounts": [(subdir, mount_path), ...]}`` adds a
      Pod-local materials volume. The ``prep`` init container (``apt`` mode: the firewall
      container) creates one directory per distinct subdir (owned by uid 1000); a ``loader`` init
      container (uid 1000, no capabilities) waits until the host has streamed
      the files in and created ``/m/.loaded``; the agent container mounts each
      subdir read-only. One subdir may appear under several mount paths.
    memory_mounts: ``{path: MiB}`` writable memory-backed emptyDirs (e.g. /dev/shm).
    container_env: extra container-only environment (non-secret).
    exclude_nodes: further node names to avoid; always merged with the shared exclusion
      list (:func:`nodes.excluded_nodes`) into one required ``hostname NotIn`` term.
    fw_mode: firewall method (``preloaded`` / ``apt``); default: :func:`resolve_fw_mode`.
    load_timeout_sec / load_slot_wait_sec: the loader's start wait and loading time
      (``WB_LOAD_TIMEOUT``) and the load-slot wait allowance (``WB_LOAD_SLOT_WAIT``) added to the
      pre-load wait only (:data:`LOADER_SCRIPT`). The caller extends ``active_deadline_seconds``.
    loader_before_firewall (preloaded mode with materials only): init containers
      ``prep``, ``loader``, ``egress-fw``: the loader can reach the network (to pull material
      archives); the rules are written after it exited and before the main container starts.
    ports: TCP ports the main container listens on for other Pods of the run (a policy, target or
      solver Pod that declares no service). Recorded as ``containerPort`` (no ``hostPort``); the
      Docker backend gives such a Pod its own internal network so that its peers can join it.
      Not given: the manifest is unchanged.
    """
    mode = resolve_fw_mode(fw_mode)
    if loader_before_firewall and (mode != FW_MODE_PRELOADED or not materials):
        raise ValueError('loader_before_firewall needs the preloaded firewall mode and a materials volume')
    if not name.startswith(NAME_PREFIX):
        raise ValueError(f'pod name must start with {NAME_PREFIX!r}')
    pod_labels = {**(labels or {}), LABEL_KEY: order_id}
    cenv = container_env
    container_env = [{'name': 'HOME', 'value': '/work/home'},
                     {'name': 'TMPDIR', 'value': '/work/tmp'}]
    for k, v in {**(env or {}), **(cenv or {})}.items():
        if k in ('HOME', 'TMPDIR'):
            continue
        container_env.append({'name': str(k), 'value': str(v)})
    mounts = [dict(m) for m in WORK_MOUNTS]
    for vol, sub, path in extra_mounts:
        m = {'name': vol, 'mountPath': path, 'readOnly': True}
        if sub:
            m['subPath'] = sub
        mounts.append(m)
    def ephemeral(vol, size):
        return {'name': vol, 'ephemeral': {'volumeClaimTemplate': {
            'metadata': {'labels': dict(pod_labels)},
            'spec': {'accessModes': ['ReadWriteOnce'], 'storageClassName': STORAGE_CLASS,
                     'resources': {'requests': {'storage': str(size)}}}}}}
    volumes = [ephemeral(WORK_VOLUME, workspace_size)]
    volumes += [copy.deepcopy(v) for v in extra_volumes]
    egress_value = _egress_value(egress)
    init_env = []        # directory preparation (WB_MATERIAL_DIRS)
    init_mounts = [dict(m) for m in INIT_WORK_MOUNTS]
    loaders = []
    if materials:
        subdirs = []
        for sub, path in materials['mounts']:
            if not _SUBDIR.fullmatch(sub):
                raise ValueError(f'bad materials subdir {sub!r}')
            if not str(path).startswith('/') or '..' in str(path).split('/'):
                raise ValueError(f'bad materials mount path {path!r}')
            if sub not in subdirs:
                subdirs.append(sub)
            mounts.append({'name': MATERIALS_VOLUME, 'mountPath': str(path), 'subPath': sub,
                           'readOnly': True})
        volumes.append(ephemeral(MATERIALS_VOLUME, materials['size']))
        init_env.append({'name': 'WB_MATERIAL_DIRS', 'value': ' '.join(subdirs)})
        init_mounts.append({'name': MATERIALS_VOLUME, 'mountPath': MATERIALS_ROOT})
        loaders.append({
            'name': LOADER_CONTAINER, 'image': init_image or image, 'imagePullPolicy': 'IfNotPresent',
            'command': ['/bin/sh', '-c', LOADER_SCRIPT],
            'env': [{'name': 'WB_LOAD_TIMEOUT', 'value': str(int(load_timeout_sec))},
                    {'name': 'WB_LOAD_SLOT_WAIT', 'value': str(max(0, int(math.ceil(load_slot_wait_sec))))}],
            'resources': _res(loader_cpu, loader_memory, '256Mi'),
            'securityContext': {'runAsUser': AGENT_UID, 'runAsGroup': AGENT_GID,
                                'runAsNonRoot': True, 'privileged': False,
                                'allowPrivilegeEscalation': False,
                                'capabilities': {'drop': ['ALL']}},
            'volumeMounts': [{'name': MATERIALS_VOLUME, 'mountPath': MATERIALS_ROOT}]})
    for i, (path, mib) in enumerate((memory_mounts or {}).items()):
        vol = f'mem{i}'
        volumes.append({'name': vol, 'emptyDir': {'medium': 'Memory', 'sizeLimit': f'{int(mib)}Mi'}})
        mounts.append({'name': vol, 'mountPath': str(path)})
    resources = _res(cpu, memory, ephemeral_storage)
    if gpu_count:
        for part in resources.values():
            part[GPU_RESOURCE] = str(int(gpu_count))
    spec = {
        'restartPolicy': 'Never',
        'automountServiceAccountToken': False,
        'enableServiceLinks': False,
        'hostNetwork': False, 'hostPID': False, 'hostIPC': False,
        'terminationGracePeriodSeconds': 3,
        'securityContext': {'seccompProfile': {'type': 'RuntimeDefault'}},
        **placement_spec_fields(image_pull_secrets),
        'volumes': volumes,
        'initContainers': ([
            prep_container(init_image or image, init_env, init_mounts), *loaders,
            firewall_container(egress_value, mode=mode, pod_image=init_image or image,
                               extra_env=init_env, volume_mounts=init_mounts)]
            if loader_before_firewall else [
            firewall_container(egress_value, mode=mode, pod_image=init_image or image,
                               extra_env=init_env, volume_mounts=init_mounts),
            *([prep_container(init_image or image, init_env, init_mounts)]
              if mode == FW_MODE_PRELOADED else []),
            *loaders]),
        'containers': [{
            'name': MAIN_CONTAINER, 'image': image, 'imagePullPolicy': 'IfNotPresent',
            'command': ['/bin/sh', '-c', AGENT_IDLE_SCRIPT],
            'workingDir': '/work',
            'env': container_env,
            'resources': resources,
            'securityContext': {'runAsUser': AGENT_UID, 'runAsGroup': AGENT_GID,
                                'runAsNonRoot': True, 'privileged': False,
                                'allowPrivilegeEscalation': False,
                                'capabilities': {'drop': ['ALL']}},
            'volumeMounts': mounts}],
    }
    if ports:
        spec['containers'][0]['ports'] = [{'containerPort': int(p), 'protocol': 'TCP'} for p in ports]
    if node_selector:
        spec['nodeSelector'] = dict(node_selector)
    if active_deadline_seconds:
        spec['activeDeadlineSeconds'] = int(active_deadline_seconds)
    pod = {'apiVersion': 'v1', 'kind': 'Pod',
           'metadata': {'name': name, 'labels': pod_labels}, 'spec': spec}
    node_exclusion.apply_exclusion(pod, [*node_exclusion.excluded_nodes(), *exclude_nodes])
    return apply_placement(pod, queue)


_SECRETISH = re.compile(r'(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)', re.I)


def _env_errors(where: str, c: dict) -> list[str]:
    errs = []
    if c.get('envFrom'):
        errs.append(f'{where}: envFrom is not allowed')
    for e in c.get('env') or []:
        if 'valueFrom' in e:
            errs.append(f'{where}: env {e.get("name")} uses valueFrom')
        elif _SECRETISH.search(e.get('name', '')) and e.get('value'):
            errs.append(f'{where}: env {e.get("name")} looks like a secret; pass it via exec stdin')
    return errs


def _under(path: str, top: str) -> bool:
    return path == top or path.startswith(top.rstrip('/') + '/')


def _logs_layout_errors(where: str, c: dict) -> list[str]:
    """``/work`` and ``/logs`` come from the workspace volume (one size limit), and
    no mount at, under or above ``/work`` shows the logs directory (the subPath mounted at
    ``/logs``) or any directory containing it."""
    errs = []
    wv = [m for m in c.get('volumeMounts') or [] if m.get('name') == WORK_VOLUME]
    by_path = {str(m.get('mountPath') or '').rstrip('/') or '/': m for m in wv}
    for m in wv:
        sub = str(m.get('subPath') or '')
        if sub.startswith('/') or '..' in sub.split('/') or m.get('subPathExpr'):
            errs.append(f'{where}: workspace mount {m.get("mountPath")}: bad subPath {sub!r}')
    work, logs = by_path.get('/work'), by_path.get('/logs')
    if work is None or logs is None:
        errs.append(f'{where}: /work and /logs must both be mounts of the {WORK_VOLUME} volume')
        return errs
    logs_sub = str(logs.get('subPath') or '').strip('/')
    if not logs_sub:
        errs.append(f'{where}: /logs must be a subPath of the {WORK_VOLUME} volume')
        return errs
    for m in wv:
        path = str(m.get('mountPath') or '').rstrip('/') or '/'
        if m is logs or not (_under(path, '/work') or _under('/work', path)):
            continue
        sub = str(m.get('subPath') or '').strip('/')
        if not sub or _under(logs_sub, sub):
            errs.append(f'{where}: mount {m.get("mountPath")} (subPath {sub!r}) exposes the logs '
                        f'directory {logs_sub!r} inside /work')
    return errs


def check_agent_pod(spec: dict) -> list[str]:
    """Return the list of safety violations (empty means launchable)."""
    errs: list[str] = []
    if spec.get('kind') != 'Pod' or spec.get('apiVersion') != 'v1':
        errs.append('not a v1 Pod')
    meta = spec.get('metadata') or {}
    if not str(meta.get('name', '')).startswith(NAME_PREFIX):
        errs.append(f'name must start with {NAME_PREFIX}')
    if not (meta.get('labels') or {}).get(LABEL_KEY):
        errs.append(f'missing label {LABEL_KEY}')
    s = spec.get('spec') or {}
    if s.get('automountServiceAccountToken') is not False:
        errs.append('automountServiceAccountToken must be false')
    if s.get('enableServiceLinks') is not False:
        errs.append('enableServiceLinks must be false')
    for k in ('hostNetwork', 'hostPID', 'hostIPC', 'shareProcessNamespace'):
        if s.get(k) is True:
            errs.append(f'{k} must not be true')
    if s.get('ephemeralContainers'):
        errs.append('ephemeralContainers not allowed')
    if s.get('restartPolicy') != 'Never':
        errs.append('restartPolicy must be Never')
    psc = s.get('securityContext') or {}
    if psc.get('sysctls'):
        errs.append('pod sysctls not allowed')
    if psc.get('runAsUser') == 0 or psc.get('runAsGroup') == 0:
        errs.append('pod-level securityContext must not run as root')
    errs += placement_errors(spec)   # queue, priority and pool rule (Kubernetes only)

    # Volumes: only ones that die with the Pod.
    vol_names = set()
    memory_vols = set()   # memory-backed emptyDirs (e.g. /dev/shm) may be writable
    for v in s.get('volumes') or []:
        kinds = set(v) - {'name'}
        vol_names.add(v.get('name'))
        if (v.get('emptyDir') or {}).get('medium') == 'Memory' and (v.get('emptyDir') or {}).get('sizeLimit'):
            memory_vols.add(v.get('name'))
        if len(kinds) != 1 or not kinds <= ALLOWED_VOLUME_TYPES:
            errs.append(f'volume {v.get("name")}: type {sorted(kinds)} not allowed')
            continue
        if 'ephemeral' in v:
            tmpl = (v['ephemeral'] or {}).get('volumeClaimTemplate') or {}
            req = ((tmpl.get('spec') or {}).get('resources') or {}).get('requests') or {}
            if not req.get('storage'):
                errs.append(f'volume {v.get("name")}: ephemeral volume needs a fixed size')
            if (tmpl.get('spec') or {}).get('dataSource') or (tmpl.get('spec') or {}).get('dataSourceRef'):
                errs.append(f'volume {v.get("name")}: dataSource not allowed')
    if WORK_VOLUME not in vol_names:
        errs.append('missing workspace volume')

    # Main container.
    containers = s.get('containers') or []
    if len(containers) != 1:
        errs.append('exactly one container required')
    for c in containers:
        where = f'container {c.get("name")}'
        sc = c.get('securityContext') or {}
        if sc.get('runAsUser') != AGENT_UID or sc.get('runAsGroup') != AGENT_GID:
            errs.append(f'{where}: must run as uid/gid {AGENT_UID}')
        if sc.get('runAsNonRoot') is not True:
            errs.append(f'{where}: runAsNonRoot must be true')
        if sc.get('privileged') is True:
            errs.append(f'{where}: privileged')
        if sc.get('allowPrivilegeEscalation') is not False:
            errs.append(f'{where}: allowPrivilegeEscalation must be false')
        caps = sc.get('capabilities') or {}
        if caps.get('add'):
            errs.append(f'{where}: added capabilities {caps["add"]}')
        if 'ALL' not in (caps.get('drop') or []):
            errs.append(f'{where}: capabilities must drop ALL')
        if sc.get('procMount') not in (None, 'Default'):
            errs.append(f'{where}: procMount')
        lim = (c.get('resources') or {}).get('limits') or {}
        if not lim.get('cpu') or not lim.get('memory'):
            errs.append(f'{where}: cpu and memory limits required')
        for p in c.get('ports') or []:
            if p.get('hostPort'):
                errs.append(f'{where}: hostPort')
        for m in c.get('volumeMounts') or []:
            if m.get('name') not in vol_names:
                errs.append(f'{where}: mount of unknown volume {m.get("name")}')
            if m.get('mountPropagation') not in (None, 'None'):
                errs.append(f'{where}: mountPropagation {m.get("mountPropagation")}')
            if m.get('name') not in (WORK_VOLUME, *memory_vols) and m.get('readOnly') is not True:
                errs.append(f'{where}: extra mount {m.get("mountPath")} must be read-only')
        if c.get('volumeDevices'):
            errs.append(f'{where}: volumeDevices')
        errs += _env_errors(where, c)
        errs += _logs_layout_errors(where, c)

    # Init containers, by firewall method (both stay launchable):
    #   preloaded: egress-fw (kube-proxy image, NET_ADMIN only, no volumes), prep (root, CHOWN
    #              only, workspace/materials volumes), optionally loader;
    #   apt:       egress-fw (Pod image, NET_ADMIN + default caps), optionally loader.
    # The loader runs as uid 1000 without capabilities and sees only the materials volume.
    inits = s.get('initContainers') or []
    names = [c.get('name') for c in inits]
    #   preloaded, materials pulled by the loader: prep, loader, egress-fw -- the firewall is
    #              still the last init container, so it is written before the main container starts.
    layouts = ([FIREWALL_CONTAINER, PREP_CONTAINER], [FIREWALL_CONTAINER, PREP_CONTAINER, LOADER_CONTAINER],
               [FIREWALL_CONTAINER], [FIREWALL_CONTAINER, LOADER_CONTAINER],
               [PREP_CONTAINER, LOADER_CONTAINER, FIREWALL_CONTAINER])
    if names not in [list(l) for l in layouts]:
        errs.append('init containers must be ' + ' or '.join(f'[{", ".join(l)}]' for l in layouts)
                    + f', got {names}')
    if (LOADER_CONTAINER in names) != (MATERIALS_VOLUME in vol_names):
        errs.append(f'{LOADER_CONTAINER} init container and {MATERIALS_VOLUME} volume go together')
    for c in inits:
        name = c.get('name')
        sc = c.get('securityContext') or {}
        caps = sc.get('capabilities') or {}
        if name == LOADER_CONTAINER:
            if sc.get('runAsUser') != AGENT_UID or sc.get('runAsNonRoot') is not True:
                errs.append(f'init container {LOADER_CONTAINER}: must run as uid {AGENT_UID}')
            if caps.get('add') or 'ALL' not in (caps.get('drop') or []):
                errs.append(f'init container {LOADER_CONTAINER}: must drop ALL capabilities')
            if any(m.get('name') != MATERIALS_VOLUME for m in c.get('volumeMounts') or []):
                errs.append(f'init container {LOADER_CONTAINER}: may mount only {MATERIALS_VOLUME}')
        elif name == PREP_CONTAINER:
            if not set(caps.get('add') or []) <= PREP_ALLOWED_CAPS or 'ALL' not in (caps.get('drop') or []):
                errs.append(f'init container {PREP_CONTAINER}: must drop ALL and add at most '
                            f'{sorted(PREP_ALLOWED_CAPS)}')
            if c.get('command') != ['/bin/sh', '-c', PREP_SCRIPT]:
                errs.append(f'init container {PREP_CONTAINER}: unexpected command')
            if any(m.get('name') not in (WORK_VOLUME, MATERIALS_VOLUME) for m in c.get('volumeMounts') or []):
                errs.append(f'init container {PREP_CONTAINER}: may mount only {WORK_VOLUME}/{MATERIALS_VOLUME}')
        elif name == FIREWALL_CONTAINER and PREP_CONTAINER in names:
            if c.get('command') != ['/bin/sh', '-c', FIREWALL_RULES_SCRIPT] or c.get('image') != FW_IMAGE:
                errs.append(f'init container {FIREWALL_CONTAINER}: unexpected command or image')
            if 'ALL' not in (caps.get('drop') or []):
                errs.append(f'init container {FIREWALL_CONTAINER}: must drop ALL capabilities')
            if c.get('volumeMounts'):
                errs.append(f'init container {FIREWALL_CONTAINER}: no volumes in preloaded mode')
        elif name == FIREWALL_CONTAINER:
            if c.get('command') != ['/bin/sh', '-c', FIREWALL_SCRIPT]:
                errs.append(f'init container {FIREWALL_CONTAINER}: unexpected command')
        if name != FIREWALL_CONTAINER and 'NET_ADMIN' in (caps.get('add') or []):
            errs.append(f'init container {name}: NET_ADMIN only in {FIREWALL_CONTAINER}')
        if c.get('volumeDevices'):
            errs.append(f'init container {name}: volumeDevices')
    for c in inits:
        where = f'init container {c.get("name")}'
        sc = c.get('securityContext') or {}
        if sc.get('privileged') is True:
            errs.append(f'{where}: privileged')
        if sc.get('allowPrivilegeEscalation') is not False:
            errs.append(f'{where}: allowPrivilegeEscalation must be false')
        add = set((sc.get('capabilities') or {}).get('add') or [])
        allowed = PREP_ALLOWED_CAPS if c.get('name') == PREP_CONTAINER else INIT_ALLOWED_CAPS
        if not add <= allowed:
            errs.append(f'{where}: capabilities {sorted(add - allowed)} not allowed')
        if c.get('restartPolicy') == 'Always':
            errs.append(f'{where}: sidecar (restartPolicy Always) not allowed')
        for m in c.get('volumeMounts') or []:
            if m.get('name') not in vol_names:
                errs.append(f'{where}: mount of unknown volume {m.get("name")}')
            if m.get('mountPropagation') not in (None, 'None'):
                errs.append(f'{where}: mountPropagation')
        for p in c.get('ports') or []:
            if p.get('hostPort'):
                errs.append(f'{where}: hostPort')
        errs += _env_errors(where, c)
    return errs
