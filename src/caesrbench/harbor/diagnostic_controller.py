"""Local resource protections for a trusted diagnostic controller subprocess.

This is NOT a sandbox for submitted programs. Submissions execute only in Pods.
Affinity and per-process rlimits are complemented by sampled process-tree RSS and
allocated-workdir-byte monitors; neither aggregate limit is a hard cgroup/quota.
The parent cgroup is only observed, never changed. Remote Pods need their own
owned-resource ledger and cleanup confirmation after local worker termination.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import resource
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import uuid

POLL_SECONDS = 0.25
KILL_WAIT_SECONDS = 5.0
WORKER_HANDSHAKE_SECONDS = 5.0
ENV_KEYS = frozenset({'PATH', 'PYTHONPATH', 'HOME', 'LANG', 'LC_ALL', 'TZ', 'TMPDIR',
    'KUBERNETES_SERVICE_HOST', 'KUBERNETES_SERVICE_PORT', 'KUBERNETES_SERVICE_PORT_HTTPS',
    'SSL_CERT_FILE', 'PYTHONUNBUFFERED', 'PYTHONDONTWRITEBYTECODE',
    'OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS'})


def _error(message):
    from .schema import ContractError
    return ContractError(message)


def _minimal_env(overrides, workdir, cpus):
    if overrides is not None and (not isinstance(overrides, dict) or set(overrides)-ENV_KEYS):
        raise _error('Controller environment contains unsupported keys')
    env = {key: value for key, value in os.environ.items() if key in ENV_KEYS}
    if overrides:
        if 'HOME' in overrides and overrides['HOME'] != os.environ.get('HOME'):
            raise _error('Controller must preserve the inherited HOME')
        if any(not isinstance(v, str) or '\0' in v for v in overrides.values()):
            raise _error('Controller environment values must be strings without NUL')
        env.update(overrides)
    if 'PYTHONPATH' in env:
        env['PYTHONPATH'] = os.pathsep.join(str(Path(p or '.').absolute()) for p in env['PYTHONPATH'].split(os.pathsep))
    env['PYTHONUNBUFFERED'] = '1'
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    for name in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS'):
        if overrides and name in overrides and overrides[name] != str(cpus):
            raise _error('Controller numeric library threads must match the CPU limit')
        env[name] = str(cpus)
    temporary = workdir/'tmp'
    if overrides and 'TMPDIR' in overrides and overrides['TMPDIR'] != str(temporary):
        raise _error('Controller TMPDIR must stay inside its monitored workdir')
    if temporary.is_symlink():
        raise _error('Controller TMPDIR must not be linked')
    temporary.mkdir(mode=0o700, exist_ok=True)
    env['TMPDIR'] = str(temporary)
    return env


def _allocated_bytes(root):
    """Count allocated blocks once per regular inode; never follow symlinks."""
    seen = set()
    total = entries = symlinks = 0
    def visit(fd):
        nonlocal total, entries, symlinks
        with os.scandir(fd) as iterator:
            for entry in iterator:
                try:
                    info = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                entries += 1
                if stat.S_ISDIR(info.st_mode):
                    try:
                        child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    except (FileNotFoundError, NotADirectoryError):
                        continue
                    try:
                        visit(child)
                    finally:
                        os.close(child)
                elif stat.S_ISREG(info.st_mode):
                    identity = (info.st_dev, info.st_ino)
                    if identity not in seen:
                        seen.add(identity)
                        total += info.st_blocks * 512
                elif stat.S_ISLNK(info.st_mode):
                    symlinks += 1
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        visit(fd)
    finally:
        os.close(fd)
    return dict(allocated_bytes=total, entries=entries, symlinks_not_followed=symlinks)


def _process_table():
    """Map procfs host IDs to this PID namespace; never inspect argv/env values."""
    result = {}
    host_to_local = {}
    namespace = os.readlink('/proc/self/ns/pid')
    page = os.sysconf('SC_PAGE_SIZE')
    with os.scandir('/proc') as iterator:
        for entry in iterator:
            if not entry.name.isdigit():
                continue
            try:
                root = Path(entry.path)
                if os.readlink(root/'ns/pid') != namespace:
                    continue
                names = {}
                for line in (root/'status').read_text().splitlines():
                    name, _, value = line.partition(':')
                    if name in ('NSpid', 'NSpgid', 'NSsid'):
                        names[name] = int(value.split()[-1])
                if set(names) != {'NSpid', 'NSpgid', 'NSsid'}:
                    raise RuntimeError('Kernel process namespace mapping unavailable')
                value = (Path(entry.path)/'stat').read_text()
                fields = value.rpartition(')')[2].split()
                pid = names['NSpid']
                host_to_local[int(entry.name)] = pid
                result[pid] = dict(state=fields[0], host_ppid=int(fields[1]),
                    proc_pid=int(entry.name), namespace=namespace,
                    pgrp=names['NSpgid'], session=names['NSsid'], start=int(fields[19]),
                    rss_bytes=max(0, int(fields[21]))*page)
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue
    if os.getpid() not in result:
        raise RuntimeError('Cannot verify the controller process namespace mapping')
    for row in result.values():
        row['ppid'] = host_to_local.get(row.pop('host_ppid'), -1)
    return result


def _owned_processes(table, root_pid, identities):
    owned = {pid for pid, start in identities.items()
             if pid in table and table[pid]['start'] == start}
    # The worker has a private session/process group. Normal reparented children
    # remain visible even if the intermediate parent exits between samples.
    owned.update(pid for pid, row in table.items()
                 if row['session'] == root_pid and row['pgrp'] == root_pid)
    while True:
        children = {pid for pid, row in table.items() if row['ppid'] in owned}
        if children <= owned:
            break
        owned.update(children)
    for pid in owned:
        identities[pid] = table[pid]['start']
    return {pid: table[pid] for pid in owned if table[pid]['state'] not in ('Z', 'X')}


def _signal_owned(owned, sig):
    for pid, expected in owned.items():
        try:
            # Do not signal a PID that has been reused since the snapshot.
            root = Path('/proc')/str(expected['proc_pid'])
            fields = (root/'stat').read_text().rpartition(')')[2].split()
            if (int(fields[19]) == expected['start']
                    and os.readlink(root/'ns/pid') == expected['namespace']):
                os.kill(pid, sig)
        except (FileNotFoundError, ProcessLookupError):
            pass


def _enforce_owned_affinity(owned, cpus, *, observation=None):
    """Reapply the original CPU ceiling only to identity-checked owned threads.

    Linux intersects the requested mask with the current effective cpuset. An
    empty available intersection fails; no substitute CPU or parent cgroup is
    used. Checks are sampled, with the same non-hostile PID-race limitation as
    the controller's existing owned-process supervision.
    """
    selected = set(cpus)
    if not selected or any(type(cpu) is not int or cpu < 0 for cpu in selected):
        raise RuntimeError('Invalid original CPU ceiling')
    result = observation if observation is not None else _affinity_sample()
    # One bounded failure record. Values come from the owned snapshot and
    # checked procfs identities, never argv, environment, or exception text.
    context = {}
    def operation(name, call):
        try:
            return call()
        except (FileNotFoundError, ProcessLookupError):
            raise  # Existing exit-race handling below remains unchanged.
        except Exception as exc:
            result.setdefault('failure', dict(operation=name, error_type=type(exc).__name__,
                errno=exc.errno if isinstance(exc, OSError) else None, **context))
            raise

    # Whether the latest snapshot of each kind read a task that has exited.
    finished = {}

    def mismatch(name, message, *, exited=False):
        if exited:
            # Exit race: a Z/X task can never run again. While it is being
            # reaped procfs reports "X (dead)" with zero Tgid/NSpid/NStgid.
            # Reuse the existing FileNotFound/ProcessLookup exit-race path.
            raise ProcessLookupError(message)
        def reject():
            raise RuntimeError(message)
        operation(name, reject)

    def snapshot(path, kind):
        raw = operation(kind+'_stat_read', lambda: (path/'stat').read_text())
        fields = raw.rpartition(')')[2].split()
        status = dict(line.split(':', 1) for line in operation(
            kind+'_status_read', lambda: (path/'status').read_text()).splitlines() if ':' in line)
        finished[kind] = (fields[0] in ('Z', 'X')
                          or status.get('State', '').split()[:1] in (['Z'], ['X']))
        value = (int(raw.split('(', 1)[0]), int(fields[19]), int(status['Pid']),
                 int(status['Tgid']), tuple(map(int, status['NSpid'].split())),
                 tuple(map(int, status['NStgid'].split())))
        proc_id, start, status_pid, tgid, nsids, nstgids = value
        if (proc_id != int(path.name) or status_pid != proc_id or start < 0
                or not nsids or len(nsids) != len(nstgids)
                or nsids[0] != proc_id or nstgids[0] != tgid
                or any(n <= 0 for n in (*nsids, *nstgids))):
            mismatch(kind+'_identity_check', 'Invalid owned CPU identity mapping',
                     exited=finished[kind])
        context.update(**{kind+'_state': fields[0]})
        return value

    def leader_snapshot(root, expected, pid):
        value = snapshot(root, 'process')
        proc_id, start, _, tgid, nsids, nstgids = value
        if (proc_id != expected['proc_pid'] or start != expected['start']
                or tgid != proc_id or nsids != nstgids or nsids[-1] != pid):
            mismatch('process_identity_check', 'Owned CPU process identity changed',
                     exited=finished['process'])
        return value

    def thread_snapshot(thread, leader):
        value = snapshot(thread, 'thread')
        proc_id, start, _, tgid, nsids, nstgids = value
        context.update(tid=nsids[-1], proc_tid=proc_id, thread_start=start)
        if tgid != leader[0] or nstgids != leader[4] or len(nsids) != len(leader[4]):
            mismatch('thread_identity_check', 'Owned CPU thread group changed',
                     exited=finished['thread'])
        return value

    def stable(root, expected, pid, leader, thread, before):
        if leader_snapshot(root, expected, pid) != leader:
            mismatch('thread_identity_check', 'Owned CPU thread identity changed',
                     exited=finished['process'])
        if thread_snapshot(thread, leader) != before:
            mismatch('thread_identity_check', 'Owned CPU thread identity changed',
                     exited=finished['thread'])

    for pid, expected in owned.items():
        context = dict(pid=pid, proc_pid=expected['proc_pid'], process_start=expected['start'])
        root = Path('/proc')/str(expected['proc_pid'])
        try:
            leader = leader_snapshot(root, expected, pid)
            def namespace_read():
                try:
                    return os.readlink(root/'ns/pid')
                except PermissionError:
                    # procfs returns EACCES for an ns link whose task was just
                    # released (proc_ns_readlink: no task). Only a vanished or
                    # Z/X task is an exit race; otherwise the error stands.
                    try:
                        gone = ((root/'stat').read_text().rpartition(')')[2].split()[:1] in (['Z'], ['X'])
                                or [line.split()[1:2] for line in (root/'status').read_text().splitlines()
                                    if line.startswith('State:')] in ([['Z']], [['X']]))
                    except (FileNotFoundError, ProcessLookupError):
                        gone = True
                    if gone:
                        raise ProcessLookupError('Owned CPU process exited') from None
                    raise
            if operation('process_namespace_read', namespace_read) != expected['namespace']:
                mismatch('process_identity_check', 'Owned CPU process namespace changed')
            if leader_snapshot(root, expected, pid) != leader:
                mismatch('process_identity_check', 'Owned CPU process identity changed',
                         exited=finished['process'])
            # Linux forbids different active PID namespaces within a thread group
            # (kernel/fork.c copy_process); setns changes only pid_ns_for_children.
            # Reuse this sample's proof only while leader/group identities match.
            threads = operation('thread_list', lambda: list((root/'task').iterdir()))
        except (FileNotFoundError, ProcessLookupError):
            continue
        for thread in threads:
            context = dict(pid=pid, proc_pid=expected['proc_pid'], process_start=expected['start'])
            try:
                before = thread_snapshot(thread, leader)
                tid = before[4][-1]
                current = set(operation('sched_getaffinity_before', lambda: os.sched_getaffinity(tid)))
                result['checked_threads'] += 1
                stable(root, expected, pid, leader, thread, before)
                if current and current <= selected: continue
                result['drifted_threads'] += 1
                event = dict(pid=pid,process_start=expected['start'],tid=tid,
                    thread_start=before[1],before=sorted(current)[:256],after=[],
                    restored=False,cpu_lists_truncated=len(current)>256)
                if len(result['events']) < 8: result['events'].append(event)
                else: result['events_truncated'] = True
                operation('sched_setaffinity', lambda: os.sched_setaffinity(tid, selected))
                after = set(operation('sched_getaffinity_after', lambda: os.sched_getaffinity(tid)))
                stable(root, expected, pid, leader, thread, before)
                event.update(after=sorted(after)[:256],cpu_lists_truncated=event['cpu_lists_truncated'] or len(after)>256)
                if not after or not after <= selected:
                    mismatch('repair_ceiling_check', 'Owned CPU ceiling could not be restored')
                result['corrected_threads'] += 1
                event['restored'] = True
            except (FileNotFoundError, ProcessLookupError):
                result['exited_threads'] += 1
    return result


def _merge_affinity_observation(total, observation):
    """Bounded per-run aggregate; no environments or arbitrary exception text."""
    if 'failure' in observation:
        total.setdefault('failure', observation['failure'])
    total['checks'] += 1
    for key in ('checked_threads','drifted_threads','corrected_threads','exited_threads'):
        total[key] += observation[key]
    room = 16-len(total['events'])
    total['events'].extend(observation['events'][:room])
    total['events_truncated'] |= observation['events_truncated'] or len(observation['events'])>room


def _affinity_totals():
    return dict(checks=0,checked_threads=0,drifted_threads=0,corrected_threads=0,exited_threads=0,events=[],events_truncated=False)


def _affinity_sample():
    return dict(checked_threads=0,drifted_threads=0,corrected_threads=0,exited_threads=0,events=[],events_truncated=False)


def _write_json(path, value):
    temporary = path.with_name('.'+path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temporary.open('x') as stream:
            os.chmod(temporary, 0o600)
            json.dump(value, stream, indent=2, allow_nan=False)
            stream.write('\n')
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _remote_cleanup(callback, workdir, seconds):
    """A callback may block: stop waiting finitely and leave cleanup unconfirmed.

    A timed-out trusted daemon callback can still be running. Its own transport
    needs deadlines; a local thread is not remote cancellation or containment.
    """
    if callback is None:
        return dict(status='not_attempted', cleanup_confirmed=False,
            recovery_ledger=str(workdir/'owned_pods.json'))
    results = queue.Queue(maxsize=1)
    def run():
        try:
            results.put(('returned', callback(workdir)))
        except BaseException as exc:
            results.put(('error', type(exc).__name__))
    thread = threading.Thread(target=run, daemon=True, name='diagnostic-remote-cleanup')
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        return dict(status='timeout', cleanup_confirmed=False,
            callback_may_still_be_running=True, recovery_ledger=str(workdir/'owned_pods.json'))
    status, value = results.get_nowait()
    if status != 'returned':
        return dict(status='error', cleanup_confirmed=False, error_type=value,
            recovery_ledger=str(workdir/'owned_pods.json'))
    # Do not copy arbitrary callback output, which could contain credentials.
    return dict(status='returned', cleanup_confirmed=isinstance(value, dict)
        and value.get('cleanup_confirmed') is True, recovery_ledger=str(workdir/'owned_pods.json'))


def run_controller(*, argv, workdir, limits, wall_seconds, environment=None, cleanup_remote=None):
    """Launch a trusted worker with finite local protections; return/write receipt.

    Invalid input raises ContractError. Capacity denial, worker failure and limits
    return status=blocked/worker_failed/terminated; no task score is inferred.
    The remote cleanup callback receives workdir (read its owned_pods.json ledger)
    and must return {'cleanup_confirmed': True} only after actual confirmation.
    No callback means remote cleanup remains unknown even on local success.
    """
    from .diagnostics import DiagnosticLimits
    from .schema import positive
    if not isinstance(limits, DiagnosticLimits):
        raise _error('DiagnosticLimits required')
    positive(wall_seconds, 'controller wall_seconds')
    if (not isinstance(argv, (list, tuple)) or not argv
            or any(not isinstance(v, str) or not v or '\0' in v for v in argv)
            or not Path(argv[0]).is_absolute()):
        raise _error('Explicit argv with an absolute executable is required')
    if cleanup_remote is not None and not callable(cleanup_remote):
        raise _error('Remote cleanup must be a trusted callback')
    workdir = Path(workdir).absolute()
    if any(p.is_symlink() for p in (workdir, *workdir.parents)):
        raise _error('Controller workdir must not have linked ancestors')
    workdir.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not workdir.is_dir():
        raise _error('Controller workdir must be a directory')
    receipt_path = workdir/'controller_receipt.json'
    spec_path = workdir/'controller_worker.json'
    start_path = workdir/'controller_started.json'
    ready_path = workdir/'controller_monitor_ready.json'
    for path in (receipt_path, spec_path, start_path, ready_path,
                 workdir/'controller_stdout.log', workdir/'controller_stderr.log'):
        if path.exists() or path.is_symlink():
            raise _error('Controller output already exists; never overwrite prior run evidence')
    env = _minimal_env(environment, workdir, limits.controller_cpu)
    cpus = sorted(os.sched_getaffinity(0))
    free = shutil.disk_usage(workdir).free
    receipt = dict(schema_version='harbor-diagnostic-controller-v1', diagnostic_only=True,
        argv=list(argv), workdir=str(workdir), limits=limits.to_dict(), wall_seconds=wall_seconds,
        environment_keys=sorted(env), status='blocked', stop_reason=None, exit_code=None,
        local_cleanup_confirmed=True, remote_cleanup_confirmed=False,
        recovery_ledger=str(workdir/'owned_pods.json'),
        protections=dict(poll_seconds=POLL_SECONDS, force_kill_wait_seconds=KILL_WAIT_SECONDS,
            cpu_affinity=True, per_process_rlimit_as=True, per_file_rlimit_fsize=True,
            sampled_owned_thread_cpu_ceiling=True,
            sampled_process_tree_rss=True, sampled_workdir_allocated_bytes=True,
            hard_cgroup_quota=False, hard_directory_quota=False, exclusive_cpu=False,
            protects_against_untrusted_escape=False, parent_cgroup_modified=False),
        disk_available_before_bytes=free, available_cpu_count=len(cpus),
        selected_cpu_ids=cpus[:limits.controller_cpu], peak_tree_rss_bytes=0,
        peak_workdir_allocated_bytes=0, monitor_samples=0, signals=[],
        cpu_affinity_recovery=_affinity_totals(),
        monitor_verified_worker=False,
        local_cleanup_scope='Observed PID identities and worker session/group; not a containment boundary')
    if free < limits.controller_storage_bytes or len(cpus) < limits.controller_cpu:
        receipt['stop_reason'] = 'insufficient_disk_capacity' if free < limits.controller_storage_bytes else 'insufficient_cpu_affinity'
        receipt['remote_cleanup'] = dict(status='not_attempted', cleanup_confirmed=False,
            recovery_ledger=str(workdir/'owned_pods.json'))
        _write_json(receipt_path, receipt)
        return receipt
    initial = _allocated_bytes(workdir)
    if initial['allocated_bytes'] > limits.controller_storage_bytes:
        receipt['stop_reason'] = 'workdir_already_exceeds_storage_limit'
        _write_json(receipt_path, receipt)
        return receipt
    try:
        _process_table()  # Prove the procfs/namespace mapping before any worker.
    except Exception as exc:
        receipt['stop_reason'] = 'process_namespace_preflight_failed'
        receipt['monitor_error_type'] = type(exc).__name__
        _write_json(receipt_path, receipt)
        return receipt
    phase_monitor = None
    if limits.pod_create_seconds is not None:
        from caesrbench.runtime.allocation_phase import AllocationPhaseMonitor
        phase_monitor = AllocationPhaseMonitor(workdir,pod_create_seconds=limits.pod_create_seconds,
            queue_seconds=limits.queue_seconds)
        env.update(phase_monitor.environment)
        receipt['environment_keys']=sorted(env)
    spec = dict(argv=list(argv), cpus=receipt['selected_cpu_ids'],
        address_space_bytes=limits.controller_memory_mib*1024**2,
        file_size_bytes=limits.transfer_max_bytes)
    _write_json(spec_path, spec)
    _write_json(start_path, dict(schema_version='harbor-diagnostic-controller-start-v1',
        pid=os.getpid(), workdir=str(workdir), limits=limits.to_dict(),
        argv_sha256=hashlib.sha256(json.dumps(list(argv), separators=(',', ':')).encode()).hexdigest(),
        worker_spec_sha256=hashlib.sha256(spec_path.read_bytes()).hexdigest(),
        started_unix=time.time()))
    started = time.monotonic()
    deadline = started + wall_seconds
    process = None
    identities = {}
    term_sent = set()
    termination_at = killed_at = None
    monitor_error = None
    try:
        with (workdir/'controller_stdout.log').open('xb') as out, (workdir/'controller_stderr.log').open('xb') as err:
            os.chmod(out.name, 0o600)
            os.chmod(err.name, 0o600)
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--worker', str(spec_path)],
                cwd=workdir, env=env, stdout=out, stderr=err, start_new_session=True)
            receipt['worker_pid'] = process.pid
            while True:
                now = time.monotonic()
                table = _process_table()
                if process.pid in table and process.pid not in identities:
                    identities[process.pid] = table[process.pid]['start']
                owned = _owned_processes(table, process.pid, identities)
                affinity_sample = _affinity_sample()
                try:
                    _enforce_owned_affinity(owned, receipt['selected_cpu_ids'],observation=affinity_sample)
                except Exception as exc:
                    receipt['cpu_affinity_recovery']['failure_type'] = type(exc).__name__
                    raise
                finally:
                    _merge_affinity_observation(receipt['cpu_affinity_recovery'],affinity_sample)
                rss = sum(row['rss_bytes'] for row in owned.values())
                disk = _allocated_bytes(workdir)
                receipt['monitor_samples'] += 1
                receipt['peak_tree_rss_bytes'] = max(receipt['peak_tree_rss_bytes'], rss)
                receipt['peak_workdir_allocated_bytes'] = max(receipt['peak_workdir_allocated_bytes'], disk['allocated_bytes'])
                code = process.poll()
                if code is not None:
                    # The disk walk can outlive the worker. Recheck identities
                    # after reaping it; the earlier snapshot may still contain
                    # the leader or children that have since exited. Genuine
                    # surviving descendants remain subject to cleanup.
                    owned = _owned_processes(_process_table(), process.pid, identities)
                now = time.monotonic()
                phase_expired = None
                if phase_monitor is not None and process.pid in identities:
                    phase_expired = phase_monitor.check(worker_pid=process.pid,worker_start=identities[process.pid],now=now)
                    receipt['allocation_phase_monitor']=phase_monitor.observation
                    if phase_expired is not None:receipt['allocation_phase_failure']=phase_expired
                reason = None
                if phase_expired is not None: reason = 'allocation_phase_timeout'
                elif now >= deadline: reason = 'wall_timeout'
                elif rss > limits.controller_memory_mib*1024**2: reason = 'process_tree_rss_limit'
                elif disk['allocated_bytes'] > limits.controller_storage_bytes: reason = 'workdir_storage_limit'
                elif code is not None and owned: reason = 'worker_exited_with_descendants'
                if reason and termination_at is None:
                    receipt['stop_reason'] = reason
                    termination_at = now
                    receipt['signals'].append(dict(signal='SIGTERM', elapsed_seconds=now-started))
                if (not receipt['monitor_verified_worker'] and termination_at is None
                        and process.pid in owned):
                    _write_json(ready_path, dict(pid=os.getpid(), worker_pid=process.pid,
                        worker_start=owned[process.pid]['start'],
                        worker_spec_sha256=hashlib.sha256(spec_path.read_bytes()).hexdigest()))
                    receipt['monitor_verified_worker'] = True
                if code is not None and not owned:
                    break
                if termination_at is not None:
                    if now >= termination_at + limits.cleanup_seconds and killed_at is None:
                        killed_at = now
                        receipt['signals'].append(dict(signal='SIGKILL', elapsed_seconds=now-started))
                    if killed_at is not None:
                        _signal_owned(owned, signal.SIGKILL)
                    else:
                        fresh = {pid: row for pid, row in owned.items()
                                 if (pid, row['start']) not in term_sent}
                        _signal_owned(fresh, signal.SIGTERM)
                        term_sent.update((pid, row['start']) for pid, row in fresh.items())
                    if killed_at is not None and now >= killed_at + KILL_WAIT_SECONDS:
                        break
                time.sleep(POLL_SECONDS)
    except BaseException as exc:
        # Preserve evidence and clean up the known worker tree on monitor errors.
        monitor_error = exc
        receipt['stop_reason'] = 'controller_monitor_error'
        receipt['monitor_error_type'] = type(exc).__name__
    finally:
        if process is not None:
            try:
                table = _process_table()
                owned = _owned_processes(table, process.pid, identities)
                if owned:
                    if termination_at is None:
                        _signal_owned(owned, signal.SIGTERM)
                        receipt['signals'].append(dict(signal='SIGTERM', elapsed_seconds=time.monotonic()-started))
                        until = time.monotonic() + limits.cleanup_seconds
                        while owned and time.monotonic() < until:
                            time.sleep(POLL_SECONDS)
                            owned = _owned_processes(_process_table(), process.pid, identities)
                    _signal_owned(owned, signal.SIGKILL)
                    receipt['signals'].append(dict(signal='SIGKILL', elapsed_seconds=time.monotonic()-started))
                try:
                    process.wait(timeout=KILL_WAIT_SECONDS)
                except subprocess.TimeoutExpired:
                    pass
                end = time.monotonic()+KILL_WAIT_SECONDS
                while time.monotonic() < end:
                    owned = _owned_processes(_process_table(), process.pid, identities)
                    if not owned: break
                    time.sleep(POLL_SECONDS)
                receipt['local_cleanup_confirmed'] = not owned and process.poll() is not None
                receipt['exit_code'] = process.poll()
            except BaseException as exc:
                receipt['local_cleanup_confirmed'] = False
                receipt['local_cleanup_error_type'] = type(exc).__name__
                # Popen retains an un-reaped child PID, even if procfs broke.
                # Reap that direct child, without claiming its unknown tree clean.
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=limits.cleanup_seconds)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        try:
                            process.wait(timeout=KILL_WAIT_SECONDS)
                        except subprocess.TimeoutExpired:
                            pass
                receipt['exit_code'] = process.poll()
        receipt['elapsed_seconds'] = time.monotonic()-started
        if not receipt['local_cleanup_confirmed']:
            receipt['stop_reason'] = receipt['stop_reason'] or 'local_cleanup_unconfirmed'
        elif not receipt['monitor_verified_worker']:
            receipt['stop_reason'] = receipt['stop_reason'] or 'worker_monitor_handshake_unconfirmed'
        receipt['status'] = ('terminated' if receipt['stop_reason'] else
            ('completed' if receipt['exit_code'] == 0 else 'worker_failed'))
        remote = _remote_cleanup(cleanup_remote, workdir, limits.cleanup_seconds)
        receipt['remote_cleanup'] = remote
        receipt['remote_cleanup_confirmed'] = remote['cleanup_confirmed']
        _write_json(receipt_path, receipt)
    if isinstance(monitor_error, (KeyboardInterrupt, SystemExit)):
        raise monitor_error
    return receipt


def _worker(spec_path):
    spec_path = Path(spec_path)
    started = json.loads((spec_path.parent/'controller_started.json').read_text())
    if (started['pid'] != os.getppid() or Path(started['workdir']).resolve() != Path.cwd().resolve()
            or started['worker_spec_sha256'] != hashlib.sha256(spec_path.read_bytes()).hexdigest()):
        raise RuntimeError('Worker does not match the live trusted supervisor identity')
    spec = json.loads(spec_path.read_text())
    os.sched_setaffinity(0, set(spec['cpus']))
    resource.setrlimit(resource.RLIMIT_AS, (spec['address_space_bytes'], spec['address_space_bytes']))
    resource.setrlimit(resource.RLIMIT_FSIZE, (spec['file_size_bytes'], spec['file_size_bytes']))
    ready_path = spec_path.parent/'controller_monitor_ready.json'
    end = time.monotonic() + WORKER_HANDSHAKE_SECONDS
    while not ready_path.exists():
        if time.monotonic() >= end or os.getppid() != started['pid']:
            raise RuntimeError('Controller did not confirm worker monitoring')
        time.sleep(0.02)
    ready = json.loads(ready_path.read_text())
    own_start = int(Path('/proc/self/stat').read_text().rpartition(')')[2].split()[19])
    if (ready['pid'] != os.getppid() or ready['worker_pid'] != os.getpid()
            or ready['worker_start'] != own_start
            or ready['worker_spec_sha256'] != started['worker_spec_sha256']):
        raise RuntimeError('Worker monitoring handshake identity mismatch')
    # The argv is a trusted controller command, never a submitted executable.
    os.execvpe(spec['argv'][0], spec['argv'], dict(os.environ))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', required=True, type=Path)
    args = parser.parse_args(argv)
    _worker(args.worker)


if __name__ == '__main__':
    main()
