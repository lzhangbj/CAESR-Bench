"""C3 simulator start-up robustness.

* :func:`wait_ready_watching` -- wait for the ``session server`` ready file while reading the
  server's own ``c3-private/startup.json`` (``stage``, ``stage_started`` on the Pod's monotonic
  clock, ``stage_limit_s``, ``status``) and the Pod's monotonic clock in the same exec. A stage
  running longer than ``stage_limit_s + STALL_GRACE_S`` or a ``failed`` status raises
  :class:`SimStartupStalled` at once instead of waiting for the whole start-up timeout.

  The server itself never retries a stage: ``StartupJournal`` only records stages, and the
  original controller (``startup_controller.WAIT_SCRIPT``) declared failure as soon as a stage
  exceeded ``stage_limit_s`` (no grace) and then retried on a *new allocation* excluding the
  failed node (``startup_recovery.prepare_startup``, ``max_attempts`` 3,
  ``attempt_seconds`` 1200 + first_render). Waiting ``stage_limit_s + 30 s`` is therefore
  strictly more lenient than the original and cuts off no in-Pod retry.
* :func:`record_bad_node` / :func:`local_bad_nodes` -- the machine-local bad-node file
  ``.cache/harbor/agentpod/c3-sim-bad-nodes.jsonl`` (merged by ``tasks_c3.sim_bad_nodes``).
* :func:`capture_diagnostics` -- read-only snapshot of the simulator Pod (GPU, processes, logs,
  ``startup.json``) before it is deleted; bounded in time and size, never raises.
* :func:`preflight_render` -- cheap reproducer of the first-render stall: Blender 4.5.3 renders
  its default scene with EEVEE (128x128, 8 samples) through the bridge's own loader line,
  library path and environment, under ``timeout -s KILL``. Measured: 16-27 s cold
  (shader compilation), about 1.3 s warm on good GPUs; on a stalling GPU it hung after "Rendering 1 / 8 samples" (GPU 100 %,
  Blender ~96 % CPU) and was killed at 120 s, twice.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from caesrbench import site_config

PRIVATE = '/workspace/session/c3-private'
STALL_GRACE_S = 30.0
REPO_ROOT = Path(__file__).resolve().parents[4]          # src/caesrbench/agentpod/tasks/<this>
# Machine-wide records live at the fixed workspace path (as load_slots does), so that runs started
# from a source snapshot write to the same files; the code's own location is only a fallback.
WORKSPACE = site_config.WORKSPACE   # as load_slots.WORKSPACE
_RECORD_ROOT = (WORKSPACE if WORKSPACE.is_dir() else REPO_ROOT) / '.cache' / 'harbor' / 'agentpod'
BAD_NODES_LOCAL = _RECORD_ROOT / 'c3-sim-bad-nodes.jsonl'
# Every pre-flight, passed or failed (for the real pass rate): one JSON line each.
PREFLIGHT_LOG = _RECORD_ROOT / 'c3-preflight-log.jsonl'
# Server failure categories that point at the node/GPU rather than at the task code.
NODE_CATEGORIES = ('renderer_timeout', 'gpu_context', 'startup_timeout')
DIAG_SECONDS = 30
DIAG_MAX_BYTES = 256 << 10

# Runs with the image's /usr/bin/python3; same CLOCK_MONOTONIC as the server in this Pod.
STATUS_SCRIPT = r'''import json,os,sys,time
ready,report=sys.argv[1],sys.argv[2]
out={'now':time.monotonic()}
try:
    with open(ready,'rb') as f:out['ready']=f.read(65536).decode('utf-8','replace')
except OSError:out['ready']=None
try:
    with open(report) as f:out['report']=json.load(f)
except (OSError,ValueError) as e:out['report']=None;out['report_error']=type(e).__name__
print('WB_STARTUP='+json.dumps(out,default=str))
'''


class SimStartupStalled(RuntimeError):
    """The simulator's start-up stage overran its limit (or the server reported failure)."""
    reason = 'sim_startup_stalled'

    def __init__(self, stage, node, seconds, limit, *, status='running', category=None, error=None):
        self.stage, self.node, self.seconds, self.limit = stage, node, seconds, limit
        self.status, self.category, self.error = status, category, error
        what = (f'stage {stage!r} running for {seconds:.0f}s (limit {limit}s + {STALL_GRACE_S:.0f}s grace)'
                if status == 'running' else
                f'server reported failure in stage {stage!r} ({category}: {str(error)[:200]})')
        super().__init__(f'simulator start-up stalled on node {node}: {what}')

    @property
    def node_suspect(self) -> bool:
        return self.status == 'running' or self.category in NODE_CATEGORIES

    def record(self) -> dict:
        return {'stage': self.stage, 'node': self.node, 'seconds': _round(self.seconds), 'limit': self.limit,
                'status': self.status, 'category': self.category,
                'error': None if self.error is None else str(self.error)[:500], 'node_suspect': self.node_suspect}


def _round(x):
    return round(x, 1) if isinstance(x, (int, float)) else x


def startup_verdict(report, now: float, grace: float = STALL_GRACE_S) -> dict | None:
    """None while start-up is fine; else ``{stage, seconds, limit, status, category, error}``."""
    if not isinstance(report, dict):
        return None
    status, stage = report.get('status'), report.get('stage')
    if status == 'failed':
        return {'stage': stage, 'seconds': report.get('failure_elapsed_s'), 'limit': report.get('stage_limit_s'),
                'status': 'failed', 'category': report.get('category'), 'error': report.get('error')}
    started, limit = report.get('stage_started'), report.get('stage_limit_s')
    if status == 'running' and isinstance(started, (int, float)) and isinstance(limit, (int, float)):
        elapsed = now - started
        if elapsed > limit + grace:
            return {'stage': stage, 'seconds': elapsed, 'limit': limit, 'status': 'running',
                    'category': 'stage_overrun', 'error': None}
    return None


def read_status(sim, ready_path: str, report_path: str = PRIVATE + '/startup.json') -> dict:
    out = sim.exec(['/usr/bin/python3', '-c', STATUS_SCRIPT, ready_path, report_path], timeout=30)
    for line in (out.stdout or b'').decode(errors='replace').splitlines():
        if line.startswith('WB_STARTUP='):
            return json.loads(line[len('WB_STARTUP='):])
    raise RuntimeError(f'start-up status read failed (rc={out.returncode}): '
                       f'{(out.stderr or b"").decode(errors="replace")[-300:]}')


def wait_ready_watching(sim, ready_path: str, timeout: float, label: str, *, node=None,
                        grace: float = STALL_GRACE_S, interval: float = 3.0, log=None,
                        clock=time.monotonic, sleep=time.sleep) -> bytes:
    """``SimPod.wait_file`` for the server's ready file plus the stall check (see module doc)."""
    deadline = clock() + timeout
    last_stage = None
    while True:
        st = read_status(sim, ready_path)
        if st.get('ready') is not None:
            return st['ready'].encode()
        report = st.get('report')
        if log and isinstance(report, dict) and report.get('stage') != last_stage:
            last_stage = report.get('stage')
            log('sim_startup_stage', stage=last_stage, limit=report.get('stage_limit_s'), node=node)
        v = startup_verdict(report, st['now'], grace)
        if v is not None:
            raise SimStartupStalled(v['stage'], node, v['seconds'] or 0.0, v['limit'], status=v['status'],
                                    category=v['category'], error=v['error'])
        if not sim.alive(label):
            raise RuntimeError(f'{label} exited before {ready_path}; log tail:\n' + sim.log_tail(label))
        if clock() >= deadline:
            raise TimeoutError(f'{ready_path} not written after {timeout:.0f}s; log tail:\n' + sim.log_tail(label))
        sleep(interval)


# ---------------------------------------------------------------------------- bad-node file
def record_bad_node(node, *, task, stage, seconds, run_id, reason='first_render_stall', path=None,
                    gpu_uuid=None) -> dict:
    row = {'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'node': node, 'task': task,
           'stage': stage, 'seconds': _round(seconds), 'run_id': run_id, 'reason': reason}
    if gpu_uuid:
        row['gpu_uuid'] = gpu_uuid
    p = Path(path or BAD_NODES_LOCAL)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, (json.dumps(row, sort_keys=True) + '\n').encode())
    finally:
        os.close(fd)
    return row


def local_bad_nodes(path=None) -> tuple:
    try:
        lines = Path(path or BAD_NODES_LOCAL).read_text().splitlines()
    except OSError:
        return ()
    out = []
    for ln in lines:
        try:
            node = json.loads(ln).get('node')
        except (ValueError, AttributeError):
            continue
        if isinstance(node, str) and node:
            out.append(node)
    return tuple(dict.fromkeys(out))


# ---------------------------------------------------------------------------- diagnostics
DIAG_SCRIPT = r'''cd /workspace/session/c3-private 2>/dev/null
echo "### utc $(date -u +%FT%TZ) node-monotonic $(cut -d' ' -f1 /proc/uptime)"
echo "### nvidia-smi"; timeout 8 nvidia-smi 2>&1
echo "### gpu"; timeout 5 nvidia-smi --query-gpu=index,uuid,temperature.gpu,utilization.gpu,memory.used --format=csv 2>&1
echo "### compute-apps"; timeout 5 nvidia-smi --query-compute-apps=pid,used_memory --format=csv 2>&1
echo "### processes"; ps -eo pid,stat,etimes,cputimes,pcpu,rss,args 2>&1 | grep -v -e ' ps -eo ' -e 'grep -v' | cut -c1-300 | head -80
echo "### loadavg $(cat /proc/loadavg)"
echo "### /dev/shm"; df -h /dev/shm 2>&1; ls -la /dev/shm 2>&1 | head -20
for f in startup.json server.log front.log /dev/shm/wb_*/blender.log /dev/shm/wb_*/*/blender.log *.log; do
  [ -f "$f" ] || continue; case " $seen " in *" $f "*) continue;; esac; seen="$seen $f"
  echo "### tail $f"; tail -n 50 "$f" 2>&1 | cut -c1-1000
done
echo "### threads"; for p in $(ps -eo pid,args | awk '/ld-linux/ && !/awk/ {print $1}'); do
  for t in /proc/$p/task/*; do echo "$p $(basename $t) $(cat $t/comm 2>/dev/null) $(cat $t/wchan 2>/dev/null) $(cut -d' ' -f3,14,15 $t/stat 2>/dev/null)"; done
done 2>/dev/null | head -100
'''


def capture_diagnostics(sim, dest, *, timeout: float = DIAG_SECONDS, max_bytes: int = DIAG_MAX_BYTES) -> dict:
    """Read-only snapshot from inside the simulator Pod into ``dest`` (a .txt file). Never raises."""
    t = time.monotonic()
    rec: dict = {'file': str(dest)}
    try:
        out = sim.exec(['sh', '-c', f'timeout -s KILL {max(1, int(timeout) - 2)} sh -c "$1" wb | head -c {int(max_bytes)}',
                        'wb', DIAG_SCRIPT], timeout=timeout)
        data = (out.stdout or b'')[:max_bytes]
        rec.update(rc=out.returncode, bytes=len(data))
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(data)
    except Exception as exc:  # noqa: BLE001 - a diagnostic failure must not change anything else
        rec['error'] = f'{type(exc).__name__}: {exc}'[:300]
    rec['seconds'] = round(time.monotonic() - t, 2)
    return rec


# ---------------------------------------------------------------------------- pre-flight render
NATIVE = '/workspace/session/c3-native'
PREFLIGHT_SECONDS = 75     # good GPUs: 16-29 s cold; stalling GPUs never finish (killed at 90-120 s)
FIRST_NODE_ENV = 'CAESRBENCH_C3_SIM_FIRST_NODE'   # test hook: pin attempt 1 to this node
PREFLIGHT_DIR = PRIVATE + '/tmp/preflight'
# The Blender bridge's environment (``session.server``: service env without PYTHONHOME/PYTHONPATH,
# blender_lib in front of LD_LIBRARY_PATH; NVIDIA_DRIVER_CAPABILITIES as in the Pod spec; the
# bridge's shader cache variables) -- see ``sim_pod.service_env`` / ``blender_bridge``.
PREFLIGHT_ENV = {
    'PATH': '/usr/bin:/bin', 'LD_LIBRARY_PATH': f'{NATIVE}/lib:{NATIVE}/lib:/runtime/opt/lib:/usr/lib/x86_64-linux-gnu',
    'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONNOUSERSITE': '1', 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1',
    'MKL_NUM_THREADS': '1', 'TMPDIR': PRIVATE + '/tmp', 'LC_ALL': 'C', 'MUJOCO_GL': 'egl',
    '__EGL_VENDOR_LIBRARY_FILENAMES': NATIVE + '/egl_vendor.json',
    'NVIDIA_DRIVER_CAPABILITIES': 'compute,utility,graphics',
    '__GL_SHADER_DISK_CACHE': '1', '__GL_SHADER_DISK_CACHE_PATH': PREFLIGHT_DIR + '/glcache'}
PREFLIGHT_EXPR = (
    "import bpy,time;t=time.time();s=bpy.context.scene;"
    "s.render.engine='BLENDER_EEVEE_NEXT' if 'BLENDER_EEVEE_NEXT' in [e.identifier for e in "
    "bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items] else 'BLENDER_EEVEE';"
    "s.render.resolution_x=s.render.resolution_y=128;s.eevee.taa_render_samples=8;"
    "s.render.filepath='" + PREFLIGHT_DIR + "/render.png';bpy.ops.render.render(write_still=True);"
    "print('WB_RENDER_OK',s.render.engine,round(time.time()-t,2),flush=True)")


def preflight_argv(timeout: float = PREFLIGHT_SECONDS, extra_args=()) -> list[str]:
    """The exact pre-flight command (argv for ``kubectl exec`` in the simulator container; no
    secrets): ``env -i <bridge environment> /bin/sh -c '<render under timeout -s KILL>'``."""
    return ['env', '-i', *(f'{k}={v}' for k, v in PREFLIGHT_ENV.items()), '/bin/sh', '-c',
            'mkdir -p "$1/glcache" && cd "$1" && t=$2 && '
            'b=$3; e=$4; shift 4; '
            'timeout -s KILL "$t" "$b" --background --factory-startup --disable-autoexec "$@" '
            '--python-exit-code 2 --python-expr "$e" 2>&1 | tail -c 4000; '
            'echo "WB_GPU=$(nvidia-smi --query-gpu=uuid --format=csv,noheader 2>/dev/null | head -1)"',
            'wb', PREFLIGHT_DIR, str(int(timeout)), NATIVE + '/bin/blender', PREFLIGHT_EXPR, *extra_args]


def preflight_render(sim, timeout: float = PREFLIGHT_SECONDS, extra_args=()) -> dict:
    """Run the pre-flight render once in the simulator Pod (runtime uploaded). ``ok`` only when
    Blender printed ``WB_RENDER_OK`` before the limit. Never raises for a render failure; a
    failing ``kubectl exec`` is reported as ``ok: False`` with ``exec_error``."""
    argv = preflight_argv(timeout, extra_args)
    t = time.monotonic()
    rec: dict = {'timeout_s': int(timeout)}
    try:
        out = sim.exec(argv, timeout=timeout + 60)
    except Exception as exc:  # noqa: BLE001
        rec.update(ok=False, exec_error=f'{type(exc).__name__}: {exc}'[:300],
                   seconds=round(time.monotonic() - t, 2), reason='exec failed')
        log_preflight(sim, rec)
        return rec
    text = (out.stdout or b'').decode(errors='replace')
    seconds = round(time.monotonic() - t, 2)
    ok_lines = [ln for ln in text.splitlines() if ln.startswith('WB_RENDER_OK')]
    gpu = [ln[len('WB_GPU='):].strip() for ln in text.splitlines() if ln.startswith('WB_GPU=')]
    rec.update(ok=bool(ok_lines), seconds=seconds, rc=out.returncode, gpu_uuid=(gpu[0] if gpu else None) or None,
               render_line=ok_lines[0] if ok_lines else None,
               tail=text[-1500:], stderr=(out.stderr or b'').decode(errors='replace')[-500:])
    if not ok_lines:
        rec['reason'] = ('killed at the time limit' if seconds >= timeout else 'render failed')
    log_preflight(sim, rec)
    return rec


def log_preflight(sim, rec: dict, path=None) -> None:
    """Append one line per pre-flight (time, Pod, node, GPU UUID, result, seconds) to the machine-local
    :data:`PREFLIGHT_LOG`. Best effort: a failure to write never affects the run."""
    try:
        row = {'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'pod': getattr(sim, 'name', None),
               'node': getattr(sim, 'node', None), 'gpu_uuid': rec.get('gpu_uuid'), 'ok': bool(rec.get('ok')),
               'seconds': rec.get('seconds'), 'timeout_s': rec.get('timeout_s'), 'reason': rec.get('reason')}
        p = Path(path or PREFLIGHT_LOG)
        p.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            os.write(fd, (json.dumps(row, sort_keys=True) + '\n').encode())
        finally:
            os.close(fd)
    except Exception:  # noqa: BLE001
        pass


class SimPreflightFailed(RuntimeError):
    reason = 'sim_preflight_failed'

    def __init__(self, attempts: int, nodes):
        self.attempts, self.nodes = attempts, list(nodes)
        super().__init__(f'simulator pre-flight render failed on {attempts} attempt(s), nodes {self.nodes}')


def pin_node(pod: dict, node: str) -> dict:
    """Test hook: require ``node`` (hostname selector) and drop it from every hostname NotIn list
    (the shared and C3 exclusions), so a Pod can be forced onto a known stalling node."""
    spec = pod['spec']
    spec.setdefault('nodeSelector', {})['kubernetes.io/hostname'] = node
    terms = (((spec.get('affinity') or {}).get('nodeAffinity') or {})
             .get('requiredDuringSchedulingIgnoredDuringExecution') or {}).get('nodeSelectorTerms') or []
    for term in terms:
        for e in term.get('matchExpressions') or []:
            if e.get('key') == 'kubernetes.io/hostname' and e.get('operator') == 'NotIn':
                e['values'] = [v for v in e['values'] if v != node] or ['wb-no-such-node']
    pod.setdefault('metadata', {}).setdefault('annotations', {})['caesrbench-agentpod/pinned-node'] = node
    return pod
