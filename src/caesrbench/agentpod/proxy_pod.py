"""Pod spec and host-side helpers for the trusted egress proxy (see proxy.py).

The Pod starts a tiny shell bootstrap that waits for the proxy source. The
host controller writes ``proxy.py`` into a memory-backed emptyDir through
``kubectl exec`` stdin, checks its SHA-256, then releases the bootstrap, which
``exec``s the server as the container's main process (its exit ends the Pod).
No ConfigMap, no service-account token, non-root, all capabilities dropped.

Session cutoff: ``build_proxy_pod(default_cutoff_seconds=...)`` makes the
proxy refuse everything that long after it started; :func:`set_cutoff` moves the cutoff
earlier once, through ``kubectl exec`` into the proxy container (a file in its private
memory volume, which no other Pod can reach), and returns the proxy's acknowledgement.
"""
import hashlib
import json
import math
from pathlib import Path
import shlex
import time

from caesrbench.agentpod import proxy as proxy_module
from caesrbench.agentpod.backend import get_backend
from caesrbench.agentpod.backend_common import (
    GateStallWatch, KubeError, QueueWatch, SchedulingGateStalled)
# queue + node-pool rule (Kubernetes only; nothing without a cluster scheduler)
from caesrbench.agentpod.backend import apply_placement, placement_errors, placement_spec_fields
from caesrbench import site_config

DEFAULT_IMAGE = site_config.POD_IMAGE
DEFAULT_PORT = 3128
PROXY_UID = 1000
RUN_DIR = '/run/wbproxy'
SOURCE_PATH = RUN_DIR + '/proxy.py'
READY_PATH = RUN_DIR + '/ready'
LOG_PATH = RUN_DIR + '/access.log'
CUTOFF_REQUEST_PATH = RUN_DIR + '/cutoff.request'
CUTOFF_ACK_PATH = RUN_DIR + '/cutoff.ack'
LABEL_KEY = 'caesrbench-agentpod'
ROLE_KEY = 'caesrbench-agentpod-role'
CONTAINER = 'proxy'

BOOTSTRAP = r'''
i=0
while [ ! -f "$WB_READY" ]; do
  i=$((i+1)); [ "$i" -gt 6000 ] && { echo "proxy source never delivered" >&2; exit 2; }
  sleep 0.1
done
exec python3 -I -u "$WB_SOURCE" "$@"
'''


def proxy_source():
    return Path(proxy_module.__file__).read_bytes()


def pod_name(run_id):
    return 'wb-ap-%s-proxy' % run_id


def build_proxy_pod(run_id, allowed_hosts, port=DEFAULT_PORT, *, image=DEFAULT_IMAGE,
                    queue='training', active_deadline_seconds=6 * 3600,
                    max_connections=proxy_module.DEFAULT_MAX_CONNECTIONS,
                    idle_timeout=proxy_module.DEFAULT_IDLE_TIMEOUT, exclude_nodes=(),
                    default_cutoff_seconds=None):
    """``default_cutoff_seconds``: the proxy refuses every CONNECT and closes its tunnels that
    long after it started, unless the controller moves the cutoff earlier (:func:`set_cutoff`)."""
    allowed = sorted(proxy_module.normalise_allowlist(allowed_hosts))
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        raise ValueError('unprivileged TCP port required')
    args = ['--listen', '0.0.0.0', '--port', str(port), '--log', LOG_PATH,
            '--max-connections', str(int(max_connections)), '--idle-timeout', str(float(idle_timeout)),
            '--cutoff-request', CUTOFF_REQUEST_PATH, '--cutoff-ack', CUTOFF_ACK_PATH]
    if default_cutoff_seconds is not None:
        if not float(default_cutoff_seconds) > 0:
            raise ValueError('default cutoff must be positive')
        args += ['--default-cutoff-seconds', str(int(math.ceil(float(default_cutoff_seconds))))]
    for host in allowed:
        args += ['--allow', host]
    pod = {
        'apiVersion': 'v1', 'kind': 'Pod',
        'metadata': {'name': pod_name(run_id),
                     'labels': {LABEL_KEY: str(run_id), ROLE_KEY: 'proxy'}},
        'spec': {
            'restartPolicy': 'Never',
            'automountServiceAccountToken': False,
            'enableServiceLinks': False,
            'activeDeadlineSeconds': int(active_deadline_seconds),
            'terminationGracePeriodSeconds': 3,
            **placement_spec_fields(),
            'securityContext': {'runAsUser': PROXY_UID, 'runAsGroup': PROXY_UID, 'runAsNonRoot': True,
                                'fsGroup': PROXY_UID, 'seccompProfile': {'type': 'RuntimeDefault'}},
            'volumes': [{'name': 'run', 'emptyDir': {'medium': 'Memory', 'sizeLimit': '64Mi'}}],
            'containers': [{
                'name': CONTAINER, 'image': image, 'imagePullPolicy': 'IfNotPresent',
                'command': ['/bin/sh', '-c', BOOTSTRAP, 'wb-proxy-bootstrap', *args],
                'env': [{'name': 'WB_READY', 'value': READY_PATH},
                        {'name': 'WB_SOURCE', 'value': SOURCE_PATH}],
                'ports': [{'containerPort': port, 'protocol': 'TCP'}],
                'resources': {'requests': {'cpu': '500m', 'memory': '256Mi', 'ephemeral-storage': '64Mi'},
                              'limits': {'cpu': '500m', 'memory': '256Mi', 'ephemeral-storage': '64Mi'}},
                'securityContext': {'allowPrivilegeEscalation': False, 'privileged': False,
                                    'readOnlyRootFilesystem': True, 'capabilities': {'drop': ['ALL']}},
                'volumeMounts': [{'name': 'run', 'mountPath': RUN_DIR}],
            }],
        },
    }
    from caesrbench.agentpod import nodes as node_exclusion
    node_exclusion.apply_exclusion(pod, [*node_exclusion.excluded_nodes(), *exclude_nodes])
    return apply_placement(pod, queue)


def check_proxy_pod(pod):
    """Safety rules for the proxy Pod; an empty list means acceptable."""
    errors = placement_errors(pod, scheduling=False)   # pool rule matches the queue (Kubernetes)
    spec = pod.get('spec', {})
    if spec.get('automountServiceAccountToken') is not False:
        errors.append('service-account token')
    if spec.get('enableServiceLinks') is not False:
        errors.append('service links')
    if spec.get('hostNetwork') or spec.get('hostPID') or spec.get('hostIPC'):
        errors.append('host namespaces')
    if spec.get('initContainers'):
        errors.append('init containers')
    for volume in spec.get('volumes', []):
        if set(volume) - {'name', 'emptyDir'}:
            errors.append('volume ' + volume.get('name', '?'))
    psc = spec.get('securityContext', {})
    for c in spec.get('containers', []):
        sc = c.get('securityContext', {})
        uid = sc.get('runAsUser', psc.get('runAsUser'))
        if not uid or not sc.get('runAsNonRoot', psc.get('runAsNonRoot')):
            errors.append('non-root ' + c['name'])
        if sc.get('privileged') or sc.get('allowPrivilegeEscalation') is not False:
            errors.append('privilege ' + c['name'])
        caps = sc.get('capabilities', {})
        if caps.get('add') or caps.get('drop') != ['ALL']:
            errors.append('capabilities ' + c['name'])
    return errors


def _kube(kube):
    return kube if kube is not None else get_backend()


def _check(out, what):
    if out.returncode != 0:
        raise RuntimeError('%s failed (%d): %s' % (what, out.returncode,
                                                   out.stderr.decode(errors='replace')[-500:]))
    return out


def create_proxy_pod(pod, kube=None):
    """Create the Pod (never update an existing one); return its UID."""
    errors = check_proxy_pod(pod)
    if errors:
        raise ValueError('unsafe proxy pod: ' + ', '.join(errors))
    return _kube(kube).apply(pod)


def wait_running(name, uid, kube=None, timeout=900, gate_watch=None, queue_watch=None):
    """Wait until the Pod with this UID is Running; return its Pod IP. ``gate_watch``: raise
    :class:`kube.SchedulingGateStalled` when the admitted Pod keeps a scheduling gate (``True``:
    default thresholds, or a :class:`kube.GateStallWatch`; ``None``: on for a real :class:`Kube`;
    ``False``: off). ``queue_watch``: a :class:`kube.QueueWatch` (``None``: a default one for a
    real :class:`Kube`; ``False``: none); time queued for quota extends ``timeout``."""
    k = _kube(kube)
    if gate_watch is None:
        gate_watch = getattr(k, 'has_scheduler', None) is True
    if gate_watch is True:
        gate_watch = GateStallWatch(k, name, uid)
    if queue_watch is None:
        queue_watch = getattr(k, 'has_scheduler', None) is True
    if queue_watch is True:
        queue_watch = QueueWatch(k, name, uid)
    q0 = queue_watch.queued_s if queue_watch else 0.0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline + (queue_watch.queued_s - q0 if queue_watch else 0.0):
        try:
            pod = k.get_pod(name)
        except KubeError:
            pod = None
        if pod:
            if pod['metadata'].get('uid') != uid:
                raise RuntimeError('proxy pod UID changed')
            if queue_watch:
                queue_watch.observe(pod)
            if gate_watch:
                stalled = gate_watch.poll(pod)
                if stalled:
                    raise SchedulingGateStalled(stalled)
            status = pod.get('status') or {}
            if status.get('phase') in ('Failed', 'Succeeded'):
                raise RuntimeError(('proxy pod ended: %s %s %s' % (status['phase'], status.get('reason') or '',
                                                                   status.get('message') or '')).strip())
            if status.get('phase') == 'Running' and status.get('podIP'):
                return status['podIP']
        time.sleep(2)
    raise TimeoutError('proxy pod not running')


def start_proxy(name, uid, port=DEFAULT_PORT, kube=None, timeout=60):
    """Deliver proxy.py through exec stdin, verify it, release the bootstrap, wait for listen."""
    k = _kube(kube)
    if k.get_uid(name) != uid:
        raise RuntimeError('proxy pod UID mismatch')
    source = proxy_source()
    digest = hashlib.sha256(source).hexdigest()
    tmp = SOURCE_PATH + '.tmp'
    script = ('set -e; umask 077; cat > %s; [ "$(sha256sum %s | cut -d" " -f1)" = %s ]; '
              'mv %s %s; : > %s' % (tmp, tmp, digest, tmp, SOURCE_PATH, READY_PATH))
    _check(k.exec(name, ['/bin/sh', '-c', script], stdin=source, timeout=60, container=CONTAINER),
           'proxy source delivery')
    probe = ('import socket,sys,time\nend=time.time()+%d\n'
             'while time.time()<end:\n'
             ' try: socket.create_connection(("127.0.0.1",%d),2).close(); sys.exit(0)\n'
             ' except OSError: time.sleep(0.3)\nsys.exit(1)\n' % (timeout, port))
    _check(k.exec(name, ['python3', '-I', '-c', probe], timeout=timeout + 30, container=CONTAINER),
           'proxy listen probe')
    return digest


# Runs in the proxy container (uid 1000) through ``kubectl exec``: write the cutoff request once
# (O_EXCL; the proxy's own clock), then wait for the proxy's acknowledgement and print it.
SET_CUTOFF = r'''
import json, os, sys, time
req_path, ack_path, remaining, wait = sys.argv[1], sys.argv[2], float(sys.argv[3]), float(sys.argv[4])
already = False
try:
    fd = os.open(req_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    already = True
else:
    with os.fdopen(fd, 'w') as fh:
        fh.write(json.dumps({'remaining_s': remaining, 'written_epoch': time.time()}))
end = time.time() + wait
while time.time() < end:
    try:
        with open(ack_path) as fh:
            ack = json.load(fh)
        ack['already_requested'] = already
        print(json.dumps(ack)); sys.exit(0)
    except (OSError, ValueError):
        time.sleep(0.2)
print(json.dumps({'error': 'no acknowledgement', 'already_requested': already})); sys.exit(3)
'''


def set_cutoff(name, uid, remaining_seconds, kube=None, wait=20):
    """Ask the proxy (UID-checked) to refuse everything ``remaining_seconds`` from now (its own
    clock); it applies ``min(that, default)`` once. Returns the acknowledgement plus
    ``host_epoch_sent``/``host_epoch_answered``."""
    k = _kube(kube)
    if k.get_uid(name) != uid:
        raise RuntimeError('proxy pod UID mismatch')
    remaining = float(remaining_seconds)
    if not math.isfinite(remaining):
        raise ValueError('remaining seconds must be finite')
    sent = time.time()
    out = k.exec(name, ['python3', '-I', '-c', SET_CUTOFF, CUTOFF_REQUEST_PATH, CUTOFF_ACK_PATH,
                        repr(round(remaining, 3)), str(float(wait))],
                 timeout=wait + 40, container=CONTAINER)
    answered = time.time()
    try:
        ack = json.loads(out.stdout.decode(errors='replace').strip().splitlines()[-1])
    except (ValueError, IndexError):
        ack = {'error': 'unreadable answer (rc %d): %s' % (out.returncode,
                                                          out.stderr.decode(errors='replace')[-300:])}
    ack.update(host_epoch_sent=round(sent, 3), host_epoch_answered=round(answered, 3), exec_rc=out.returncode)
    return ack


def fetch_log(name, kube=None, local_path=None, max_bytes=16 * 1024 * 1024):
    """Return the access log as a list of dicts (bounded); optionally save it."""
    k = _kube(kube)
    out = _check(k.exec(name, ['/bin/sh', '-c', 'tail -c %d %s 2>/dev/null || true'
                               % (int(max_bytes), shlex.quote(LOG_PATH))],
                        timeout=120, container=CONTAINER), 'fetch proxy log')
    data = out.stdout
    if local_path is not None:
        Path(local_path).write_bytes(data)
    records = []
    for line in data.decode(errors='replace').splitlines():
        if line.strip().startswith('{'):
            try:
                records.append(json.loads(line))
            except ValueError:
                pass
    return records


def delete_proxy_pod(name, uid, kube=None, timeout=120):
    """Delete the Pod with this UID (UID precondition) and confirm it is gone."""
    k = _kube(kube)
    k.delete(name, uid)
    return k.confirm_gone(name, uid, 'pod', timeout)
