"""Trusted finite CPU-family worker shared only by D6.2 and D6.5.

Task code runs inside gVisor. D6.5's two-guest material protocol is a separate,
explicit executor; no task-supplied callback or module name selects that code.
"""
import json
import hashlib
import math
import os
from pathlib import Path
import shutil
import stat
import threading
import time
import uuid

from .d62_native_worker import audit, counters, usage

BASE = Path('/workspace/session')
ROOT = Path('/runtime/rootfs')
PROBE_ROOT = Path('/runtime/probe')
SCHEMA = 'harbor-c2-cpu-stage-v1'
RESOURCE_SCHEMA = 'harbor-c2-cpu-stage-d6-20261109-v1'
TASKS = ('D6.2', 'D6.5')
STAGES = ('development', 'execution', 'judge')


def validate_config(value, profile):
    """Reject cross-task/stage dispatch before any guest is constructed."""
    fields = {'schema', 'task_id', 'stage_id', 'profile', 'guest', 'guest_gpu_count',
              'mounts', 'argv', 'probe_argv', 'comparison_argv', 'task_extension'}
    if type(value) is not dict or set(value) != fields or value['schema'] not in (SCHEMA, RESOURCE_SCHEMA):
        raise ValueError('Exact CPU stage configuration required')
    task, stage = value['task_id'], value['stage_id']
    if type(task) is not str or task not in TASKS or type(stage) is not str or stage not in STAGES:
        raise ValueError('CPU task/stage is not registered')
    if value['profile'] != profile.to_dict():
        raise ValueError('CPU stage profile identity differs')
    expected = (16, 16384, 0, 13312, 1200) if stage == 'execution' else (
        16, 32768, 1, 65536, 3600 if stage == 'development' else 600)
    if stage == 'execution' and value['schema'] == RESOURCE_SCHEMA:
        expected = (16, 32768, 0, 65536, 1200)
    actual = (profile.cpu_cores, profile.memory_mib, profile.gpu_count,
              profile.workspace_mib, profile.command_wall_seconds)
    if actual != expected or profile.runtime_storage_mib != 24576 or profile.workspace_medium != 'Disk':
        raise ValueError('CPU stage requires the explicit reviewed resource allocation')
    exposed = 1 if stage == 'development' else 0
    if type(value['guest_gpu_count']) is not int or value['guest_gpu_count'] != exposed:
        raise ValueError('Development device exposure differs from CPU-only evaluation')
    guest = value['guest']
    prefix = '/opt/d62' if task == 'D6.2' else '/runtime'
    if type(guest) is not dict or set(guest) != {'python', 'original_runtime_prefix', 'environment'}:
        raise ValueError('Exact original CPU guest descriptor required')
    if guest['python'] != prefix+'/bin/python' or guest['original_runtime_prefix'] != prefix:
        raise ValueError('Original task Python must not be substituted')
    env = guest['environment']
    allowed = {'PATH', 'HOME', 'TMPDIR', 'PYTHONPATH', 'PYTHONHOME', 'LD_LIBRARY_PATH', 'LANG',
               'PYTHONDONTWRITEBYTECODE', 'OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS',
               'MKL_NUM_THREADS', 'CUDA_CACHE_DISABLE', 'PIP_NO_INDEX', 'PIP_DISABLE_PIP_VERSION_CHECK'}
    if type(env) is not dict or not set(env) <= allowed or any(
            type(v) is not str or '\0' in v for v in env.values()):
        raise ValueError('Only explicit original guest environment is allowed')
    if 'PYTHONHOME' in env and env['PYTHONHOME'] != prefix:
        raise ValueError('Python home must retain the original task prefix')
    if any(env.get(k) != v for k, v in {'HOME':'/work', 'TMPDIR':'/tmp',
            'PYTHONDONTWRITEBYTECODE':'1', 'OPENBLAS_NUM_THREADS':'1',
            'OMP_NUM_THREADS':'1', 'MKL_NUM_THREADS':'1'}.items()):
        raise ValueError('Original CPU environment constraints required')
    mounts = value['mounts']
    targets = {'/public', '/package', '/stage', '/upstream', '/work/submission', '/opt/vendor'}
    if task == 'D6.5':
        targets.add('/opt/d65')
    if type(mounts) is not dict or not mounts or not set(mounts) <= targets or '/public' not in mounts:
        raise ValueError('Exact immutable CPU projection required')
    for target, source in mounts.items():
        if type(source) is not str or not (source.startswith(('/runtime/inputs/', '/workspace/session/inputs/')) or source in ('/runtime/controller', '/runtime/d65-helper')):
            raise ValueError('CPU projection source is outside monitored immutable storage')
        if '..' in Path(source).parts or str(Path(source)) != source:
            raise ValueError('CPU projection source is not canonical')
    if stage == 'development' and set(mounts) != {'/public'}:
        raise ValueError('Development receives only the public projection')
    for name in ('argv', 'probe_argv', 'comparison_argv'):
        args = value[name]
        if type(args) is not list or any(type(a) is not str or '\0' in a for a in args):
            raise ValueError('Explicit CPU argv required')
    if bool(value['argv']) != (stage != 'development') or not value['probe_argv']:
        raise ValueError('Exact stage command and setup probe required')
    if bool(value['comparison_argv']) != (task == 'D6.2' and stage == 'judge'):
        raise ValueError('D6.2 judge requires same-capture comparison')
    if type(value['task_extension']) is not dict or (task == 'D6.2' and value['task_extension']):
        raise ValueError('Unexpected task-specific CPU extension')
    return value


def scratch_limit_reason(work, *, schema=SCHEMA):
    if schema not in (SCHEMA, RESOURCE_SCHEMA):raise ValueError('Unknown CPU resource schema')
    """Original D6 execution constraints; accepted inputs live elsewhere."""
    total = entries = 0
    for path in Path(work).rglob('*'):
        if path.relative_to(work).parts[0] == 'submission':
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        entries += 1
        if stat.S_ISREG(info.st_mode):
            total += info.st_size
            if info.st_size > 1024**3:
                return 'scratch per-file limit'
        if entries > 20000 or (schema == SCHEMA and total > 8*1024**3):
            return 'scratch workspace limit'
    return None


class CPUExecutionContext:
    """One original activity clock and resource observer for all owned roles.

The D6.5 executor is synchronous, may run supervised role threads, and must
report both role cleanups before finish. The common observer sees the union of
their observed outer process identities; it is not a guest-PID containment
proof. The exact Pod cgroups bound aggregate CPU/RAM. Task-specific inner
process/state isolation remains the D6.5 executor's responsibility.
"""
    def __init__(self, request, config, profile, *, probing=False):
        self.started = time.monotonic()
        seconds = request.get('seconds')
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
            raise ValueError('Finite positive original activity remainder required')
        self.effective_deadline = self.started + min(seconds, profile.command_wall_seconds)
        self.request, self.config, self.profile = request, config, profile
        self.base, self.rootfs, self.work = BASE, ROOT, BASE/'work'
        self.runsc = BASE/'runtime/runsc'
        self.logs = BASE/'logs'/request['command_id']
        self.mounts = dict(config['mounts'])
        self.probing = probing
        self.cancel_event, self.ready_event = threading.Event(), threading.Event()
        self._lock = threading.RLock()
        self._roles = {}
        self._completed = {}
        self._finished = False
        self._last = 0.
        self.samples = 0
        self.peak_observed_rss_bytes = 0
        self.peak_observed_processes = 0
        self.peak_cgroup_memory_bytes = 0
        self.operational_violation = None
        self.task_violation = None
        self.initial = audit(profile)
        self.peaks = {name: dict(self.initial[name]) for name in ('workspace', 'runtime')}
        self.state = dict(id=request['command_id'], status='running', ready=False)
        if not probing:
            from caesrbench.runtime.probes import session_worker
            session_worker.write_command_state(self.state)

    def remaining(self):
        left = self.effective_deadline - time.monotonic()
        if left <= 0:
            self.cancel_event.set()
            raise TimeoutError('Original CPU stage deadline exhausted')
        return left

    def register_role(self, name):
        with self._lock:
            allowed = ('gpu-no-device', 'gpu-cuda', 'probe') if self.probing else (
                ('solver', 'material') if self.config['task_id'] == 'D6.5' and self.config['stage_id'] == 'execution'
                else ('command', 'comparison'))
            if name not in allowed or name in self._roles or self._finished:
                raise ValueError('Unknown or repeated CPU execution role')
            self._roles[name] = {}

    def complete_role(self, name, result):
        with self._lock:
            if name not in self._roles or name in self._completed or self._finished:
                raise ValueError('CPU role cleanup cannot be renewed')
            # The original task checks scratch again after process exit. Do
            # this before the role runner removes its temporary directory, even
            # when a fast writer completed between periodic samples.
            self._last = 0.
            self.observer(name, self._roles[name])
            self._completed[name] = result.get('cleanup_confirmed') is True

    def observer(self, name, identities):
        with self._lock:
            if name not in self._roles or not isinstance(identities, dict):
                raise ValueError('Explicit owned role process identities required')
            if any(type(pid) is not int or pid <= 0 or type(tick) is not int or tick < 0
                   for pid, tick in identities.items()):
                raise ValueError('Exact PID/start identity records required')
            self._roles[name] = dict(identities)
            if (self.base/('cancel-'+self.request['command_id'])).exists():
                self.cancel_event.set()
            if self.ready_event.is_set() and not self.state['ready']:
                self.state['ready'] = True
                if not self.probing:
                    from caesrbench.runtime.probes import session_worker
                    session_worker.write_command_state(self.state)
            now = time.monotonic()
            if now - self._last < 1:
                return
            self._last = now;self.samples += 1
            try:
                owned = {}
                for role, records in self._roles.items():
                    if role not in self._completed:
                        owned.update(records)
                rss = live = 0
                for pid, started in owned.items():
                    try:
                        fields = (Path('/proc')/str(pid)/'stat').read_text().rsplit(')', 1)[1].split()
                    except FileNotFoundError:
                        continue
                    if int(fields[19]) == started and fields[0] != 'Z':
                        live += 1;rss += int(fields[21])*os.sysconf('SC_PAGE_SIZE')
                self.peak_observed_rss_bytes = max(self.peak_observed_rss_bytes, rss)
                self.peak_observed_processes = max(self.peak_observed_processes, live)
                current = counters()['memory.current']
                self.peak_cgroup_memory_bytes = max(self.peak_cgroup_memory_bytes, int(current))
                if self.config['stage_id'] == 'execution' and not self.probing:
                    if rss > (self.profile.memory_mib*1024**2 if self.config.get('schema',SCHEMA)==RESOURCE_SCHEMA else 16*1024**3):
                        self.task_violation = 'memory limit'
                    if live > 128:
                        self.task_violation = 'process limit'
                for label, path, bound in (
                    ('workspace', '/workspace', self.profile.workspace_mib*1024**2),
                    ('runtime', '/runtime', self.profile.runtime_storage_mib*1024**2)):
                    row = usage(path)
                    self.peaks[label] = {key: max(self.peaks[label][key], value) for key, value in row.items()}
                    if max(row['apparent_bytes'], row['allocated_bytes']) > bound:
                        self.operational_violation = label + '_sampled_storage_limit'
                if self.config['stage_id'] == 'execution' and not self.probing:
                    self.task_violation = scratch_limit_reason(self.work, schema=self.config.get('schema',SCHEMA)) or self.task_violation
                if self.operational_violation or self.task_violation:
                    self.cancel_event.set()
            except Exception:
                self.operational_violation = 'resource_measurement_failed'
                self.cancel_event.set()

    def finish(self, result):
        with self._lock:
            if self._finished or not self._roles:
                raise ValueError('One finite CPU execution completion required')
            self._last = 0.
            name = next(iter(self._roles))
            self.observer(name, self._roles[name])
            self._finished = True
            result = dict(result)
            result['cleanup_confirmed'] = (result.get('cleanup_confirmed') is True
                and set(self._completed) == set(self._roles) and all(self._completed.values()))
            result['elapsed_seconds'] = time.monotonic() - self.started
            result['resources'] = dict(initial=self.initial, final=counters(), peaks=self.peaks,
                samples=self.samples, roles=sorted(self._roles), role_cleanup=dict(self._completed),
                peak_observed_outer_rss_bytes=self.peak_observed_rss_bytes,
                peak_observed_outer_processes=self.peak_observed_processes,
                peak_cgroup_memory_bytes=self.peak_cgroup_memory_bytes,
                hard_disk_quota=False, storage_sampling_can_overshoot=True,
                gpu_devices_exposed=self.config['guest_gpu_count'], pod_gpu_reserved=self.profile.gpu_count,
                deadline_reset=False, effective_activity_seconds=self.effective_deadline-self.started)
            if self.operational_violation:
                result['error'] = self.operational_violation
            if self.task_violation:
                result['task_resource_limit'] = self.task_violation
                result['exit_code'] = 125
            return result


def command_arguments(argv, guest):
    if type(argv) is not list or not argv or any(type(a) is not str or '\0' in a for a in argv):
        raise ValueError('Explicit nonempty command required')
    if sum(map(len, argv)) > 65536:
        raise ValueError('CPU command exceeds protocol bound')
    if argv[0] in ('python', 'python3'):
        return [guest['python'], *argv[1:]]
    if argv[0] == 'c2-public-test':
        return [guest['python'], '/public/c2_tools.py', 'run-demo', *argv[1:]]
    return argv if argv[0].startswith('/') else ['/usr/bin/env', *argv]


def run_single(context, argv, *, role='command', gpu_enabled=True, wall_cap=None):
    """One read-only-root guest using the existing owned-process supervisor."""
    from caesrbench.runtime.cpu_isolation import run_case
    from caesrbench.runtime.gpu_compatibility import oci_spec, inventory
    from caesrbench.runtime.probes import session_worker
    context.register_role(role)
    temporary = context.work/('tmp-'+context.request['command_id']+'-'+role)
    temporary.mkdir(exist_ok=False);temporary.chmod(0o1777)
    gpu = json.loads((context.base/'gpu.json').read_text()) if context.config['guest_gpu_count'] else None
    devices = gpu['devices'] if gpu is not None and gpu_enabled else []
    if gpu is not None and len(gpu.get('selected_uuids', [])) != 1:
        raise ValueError('Exact single assigned development GPU required')
    def command(runsc, directory, rootfs, arguments):
        spec = oci_spec(rootfs, [], devices, gpu_count=1 if devices else 0)
        spec['process'].update(args=command_arguments(argv, context.config['guest']), cwd='/work',
            user=dict(uid=1000, gid=1000),
            env=[k+'='+v for k,v in context.config['guest']['environment'].items()])
        spec['linux']['namespaces'].append(dict(type='user'))
        for key in ('uidMappings', 'gidMappings'):
            spec['linux'][key] = [dict(containerID=1000, hostID=1000, size=1)]
        process_bound = 128 if context.config['stage_id'] == 'execution' else context.profile.guest_processes
        file_bound = context.profile.guest_file_bytes
        spec['process']['rlimits'] = [dict(type=k, soft=v, hard=v) for k,v in
            {'RLIMIT_NPROC':process_bound, 'RLIMIT_NOFILE':context.profile.guest_open_files,
             'RLIMIT_CORE':0, 'RLIMIT_FSIZE':file_bound}.items()]
        spec['mounts'] = [m for m in spec['mounts'] if m['destination'] != '/tmp']
        def mount(target, source, readonly):
            source = Path(source)
            if not source.is_dir() or any(p.is_symlink() for p in (source,*source.parents)):
                raise ValueError('Missing or linked CPU mount source')
            spec['mounts'].append(dict(destination=target, type='bind', source=str(source),
                options=['rbind', 'ro' if readonly else 'rw', 'nosuid', 'nodev']))
        mount('/work', context.work, False);mount('/tmp', temporary, False)
        for target, source in sorted(context.mounts.items(), key=lambda item:len(Path(item[0]).parts)):
            mount(target, source, True)
        if context.probing:
            mount('/probe', PROBE_ROOT, True)
        (directory/'config.json').write_text(json.dumps(spec))
        return [str(runsc), '--ignore-cgroups', '--root='+str(directory/'state'),
            '--shared-root='+str(directory/'shared'), '--host-settings=ignore', '--network=none',
            '--host-uds=none', '--platform=systrap', '--overlay2=none',
            '--nvproxy-allowed-driver-capabilities=compute,utility',
            'run', '--bundle='+str(directory), 'caesrbench-command']
    context.observer(role, {})
    remaining = context.remaining()
    if wall_cap is not None:
        if type(wall_cap) not in (int, float) or not math.isfinite(wall_cap) or wall_cap <= 0:
            raise ValueError('Finite positive command cap required')
        remaining = min(remaining, wall_cap)
    case = run_case(context.runsc, context.base/('command-'+uuid.uuid4().hex), context.rootfs, [],
        command_factory=command, wall_seconds=remaining, cpu_seconds=None,
        cpu_cores=context.profile.cpu_cores, max_output_bytes=1536*1024,
        output_directory=context.logs/role, observer=lambda rows:context.observer(role, rows),
        cancel_event=context.cancel_event, ready_event=context.ready_event)
    result = {key:case[key] for key in ('status', 'exit_code', 'stdout', 'stderr',
        'cleanup_confirmed', 'cleanup_errors', 'elapsed_seconds', 'surviving_host_processes')}
    if gpu is not None:
        try:
            observations = session_worker.gpu_cleanup_observations(gpu['selected_uuids'], inventory,
                processes_stopped=result['cleanup_confirmed'])
            result['gpu_cleanup_observations'] = observations
            if observations[-1]:
                result['cleanup_confirmed'] = False
                result['cleanup_errors'].append('Assigned GPU has surviving compute contexts')
        except Exception as exc:
            result['cleanup_confirmed'] = False
            result['cleanup_errors'].append('GPU cleanup inspection failed: '+type(exc).__name__)
    context.complete_role(role, result)
    if result['cleanup_confirmed']:
        shutil.rmtree(temporary)
    return result


def execute(request):
    from caesrbench.runtime.probes import session_worker as worker
    profile = worker.execution_profile()
    config = validate_config(json.loads((BASE/'cpu-stage.json').read_text()), profile)
    probing = request.get('_probe') is True
    worker.command_id(request.get('command_id'))
    if config['stage_id'] == 'development' and not probing:
        proof = json.loads((BASE/'cpu-development-gpu-proof.json').read_text())
        if (proof.get('checks_passed') is not True or proof.get('cleanup_confirmed') is not True
                or proof.get('error') or proof.get('assigned') != json.loads((BASE/'gpu.json').read_text())):
            raise ValueError('Assigned development GPU readiness is not established')
    if probing:
        if request['argv'] != config['probe_argv'] or request['seconds'] != 60:
            raise ValueError('Exact finite CPU setup probe required')
    elif config['stage_id'] != 'development':
        if request['argv'] != config['argv']:
            raise ValueError('Only the identity-bound original stage command may execute')
        with (BASE/'cpu-attempted').open('x'):
            pass
    context = CPUExecutionContext(request, config, profile, probing=probing)
    if config['task_id'] == 'D6.5' and config['stage_id'] == 'execution' and not probing:
        from .d65_cpu_inner import execute as execute_inner
        return context.finish(execute_inner(request, context))
    result = run_single(context, request['argv'], role='probe' if probing else 'command')
    if (not probing and config['comparison_argv'] and result['exit_code'] == 0
            and result['cleanup_confirmed'] and not context.operational_violation):
        compared = run_single(context, config['comparison_argv'], role='comparison')
        result['same_capture_comparison'] = compared
        result['cleanup_confirmed'] &= compared['cleanup_confirmed']
        try:
            report = json.loads(compared['stdout'])
            if compared['exit_code'] != 0 or not compared['cleanup_confirmed'] or report.get('passed') is not True:
                raise ValueError('Original scorer comparison failed')
            compared['report'] = report
        except (ValueError, TypeError, AttributeError):
            result['error'] = 'independent_original_scorer_comparison_failed'
    return context.finish(result)


def probe():
    config = json.loads((BASE/'cpu-stage.json').read_text())
    return execute(dict(argv=config['probe_argv'], seconds=60, command_id=uuid.uuid4().hex, _probe=True))


def prepare_development_gpu():
    """Assigned-driver closure and CUDA proof, separate from numerical ABI.

    This function runs only during native Pod setup. It never discovers or
    borrows controller/local GPUs. Existing CPU loader bytes must match the
    assigned driver's dependencies; the original CPU numerical runtime stays
    unchanged. A mismatch leaves this new scope unready.
    """
    from caesrbench.runtime.probes import session_worker as worker
    from caesrbench.runtime.gpu_compatibility import probe_arguments, probe_passed
    profile = worker.execution_profile()
    config = validate_config(json.loads((BASE/'cpu-stage.json').read_text()), profile)
    if config['stage_id'] != 'development' or config['guest_gpu_count'] != 1:
        raise ValueError('Assigned GPU preparation is development-only')
    original_root = worker.ROOT
    try:
        worker.ROOT = ROOT
        assigned = worker.prepare_gpu(1)
    finally:
        worker.ROOT = original_root
    probe_root = PROBE_ROOT;probe_root.mkdir(exist_ok=True)
    probe_file = ROOT/'public/gpu_probe'
    destination = probe_root/'gpu_probe'
    if destination.exists():
        raise ValueError('GPU setup cannot be replayed')
    shutil.copyfile(probe_file, destination);destination.chmod(0o555)
    probe_file.unlink()
    files = {}
    for source in sorted((BASE/'gpu-prepared/rootfs').rglob('*')):
        if source.is_file():
            files[str(source.relative_to(BASE/'gpu-prepared/rootfs'))] = hashlib.sha256(source.read_bytes()).hexdigest()
    request = dict(command_id=uuid.uuid4().hex, seconds=60, argv=[])
    context = CPUExecutionContext(request, config, profile, probing=True)
    results = {}
    for name, args, enabled in [('gpu-no-device', ['no-device'], False),
                                ('gpu-cuda', probe_arguments(assigned), True)]:
        result = run_single(context, ['/probe/gpu_probe', *args], role=name,
                            gpu_enabled=enabled, wall_cap=12)
        mode = 'cuda' if enabled else 'no-device'
        result['probe_checks_passed'] = probe_passed(result['stdout'], mode,
            assigned['selected_uuid'] if enabled else None)
        results[name] = result
        if result['exit_code'] != 0 or not result['cleanup_confirmed'] or not result['probe_checks_passed']:
            break
    passed = (len(results) == 2 and all(r['probe_checks_passed'] and r['cleanup_confirmed']
              and r['exit_code'] == 0 for r in results.values()))
    report = context.finish(dict(cleanup_confirmed=all(r['cleanup_confirmed'] for r in results.values()),
        checks_passed=passed, cases=results, assigned=assigned, driver_closure=files,
        original_numerical_runtime_unchanged=True, qualification_passed=False))
    (BASE/'cpu-development-gpu-proof.json').write_text(json.dumps(report))
    if not passed or not report['cleanup_confirmed'] or report.get('error'):
        raise ValueError('Assigned development GPU proof failed')
    return report


def main():
    from caesrbench.runtime.probes import session_worker as worker
    worker.__file__ = '/workspace/worker.py'
    worker.execute = execute
    worker.main()
