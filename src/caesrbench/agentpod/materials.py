"""Materials volume: everything read-only the agent container sees besides the image.

One Pod-local generic ephemeral volume carries the task runtime,
the guest tools (``/opt/caesrbench/bin``) and agent CLI bundles
(``/opt/caesrbench/cli/<name>``). Each :class:`~runtime_layout.Mount` is one
subdirectory of the volume, mounted read-only by ``subPath``.

Delivery: the firewall init container (root) creates and chowns the
subdirectories; the ``loader`` init container (uid 1000, no capabilities)
idles while the host streams each source with ``kubectl exec -i -c loader``;
the host then writes ``/m/.loaded`` and the loader exits, so the agent
container only ever starts on a fully loaded volume.
"""
from __future__ import annotations

import hashlib
import os
import tarfile
import time
from pathlib import Path

from caesrbench.agentpod import load_slots, material_cache, podspec
from caesrbench.agentpod.backend_common import PodBackend, KubeError
from caesrbench.agentpod.runtime_layout import Mount, Source, delivery_steps

GUEST_DIR = Path(__file__).resolve().parent / 'guest'
BIN_TARGET = '/opt/caesrbench/bin'
CLI_ROOT = '/opt/caesrbench/cli'


def tools_mount() -> Mount:
    """The guest tools at ``/opt/caesrbench/bin``."""
    return Mount('wb-bin', BIN_TARGET, True, (Source('dir', GUEST_DIR),))


def cli_mount(name: str, host_dir) -> Mount:
    """A pinned agent CLI bundle (host directory) at ``/opt/caesrbench/cli/<name>``."""
    return Mount(f'cli-{name}', f'{CLI_ROOT}/{name}', True, (Source('dir', Path(host_dir)),))


def pod_materials(mounts, size: str) -> dict:
    """The ``materials`` argument of :func:`podspec.build_agent_pod`."""
    return {'size': size, 'mounts': [(m.name, t) for m in mounts for t in (m.target, *m.aliases)]}


def inventory(mounts) -> list[dict]:
    """Host-side record of every source (sha256 for files, file count/bytes for dirs)."""
    rows = []
    for m in mounts:
        for s in m.sources:
            row = {'mount': m.name, 'target': m.target, 'aliases': list(m.aliases),
                   'kind': s.kind, 'source': str(s.path), 'into': s.into}
            if s.kind in ('dir', 'tree'):
                # count what is delivered: ``__pycache__`` directories are left out unless kept
                keep = getattr(s, 'keep_pycache', False)
                files = [p for p in Path(s.path).rglob('*') if p.is_file() and not p.is_symlink()
                         and (keep or '__pycache__' not in p.relative_to(s.path).parts[:-1])]
                if keep:
                    row['keep_pycache'] = True
                row.update(files=len(files), bytes=sum(p.stat().st_size for p in files))
            else:
                row.update(bytes=Path(s.path).stat().st_size, sha256=_sha256(Path(s.path)))
            rows.append(row)
    return rows


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def _tar_dir(root: Path, keep_pycache: bool = False):
    """Writer streaming ``root`` as a tar of regular files and directories only. Directories named
    ``__pycache__`` are left out unless ``keep_pycache`` (``Source.keep_pycache``: a frozen
    submission arrives exactly as taken)."""
    root = Path(root)

    def writer(fobj):
        with tarfile.open(fileobj=fobj, mode='w|', format=tarfile.PAX_FORMAT) as tf:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(d for d in dirnames if (keep_pycache or d != '__pycache__')
                                     and not (Path(dirpath) / d).is_symlink())
                real_files = [n for n in filenames
                              if not (Path(dirpath) / n).is_symlink() and (Path(dirpath) / n).is_file()]
                if Path(dirpath) != root and not dirnames and not real_files:
                    # a directory with nothing to deliver below it: keep it as an entry
                    info = tarfile.TarInfo(str(Path(dirpath).relative_to(root)))
                    info.type, info.mode, info.mtime = tarfile.DIRTYPE, 0o755, int(time.time())
                    tf.addfile(info)
                for name in sorted(filenames):
                    p = Path(dirpath) / name
                    if p.is_symlink() or not p.is_file():
                        continue
                    info = tf.gettarinfo(str(p), arcname=str(p.relative_to(root)))
                    info.uid = info.gid = 0
                    info.uname = info.gname = ''
                    info.mode = 0o755 if info.mode & 0o111 else 0o644
                    with p.open('rb') as f:
                        tf.addfile(info, f)
    return writer


def _file(path: Path):
    def writer(fobj):
        with Path(path).open('rb') as f:
            while block := f.read(1 << 20):
                fobj.write(block)
    return writer


def wait_loader_running(kube: PodBackend, pod: str, uid: str, timeout: float, interval: float = 3.0, *,
                        queue_watch=None) -> dict:
    """Wait until the firewall init container succeeded and the loader is running. ``queue_watch``
    (a :class:`kube.QueueWatch`): time the Pod is queued for quota extends ``timeout``."""
    deadline = time.monotonic() + timeout
    q0 = queue_watch.queued_s if queue_watch is not None else 0.0
    while True:
        p = kube.get_pod(pod)
        if p is None or p['metadata'].get('uid') != uid:
            raise KubeError(f'pod {pod} uid {uid} disappeared while waiting for the loader')
        if queue_watch is not None:
            queue_watch.observe(p)
        status = p.get('status') or {}
        if status.get('phase') in ('Failed', 'Succeeded'):
            raise KubeError(f'pod {pod} ended in phase {status.get("phase")} '
                            f'{status.get("reason") or ""} {status.get("message") or ""}'.strip())
        for cs in status.get('initContainerStatuses') or []:
            term = (cs.get('state') or {}).get('terminated')
            if term and term.get('exitCode', 0) != 0:
                raise KubeError(f'init container {cs.get("name")} failed (exit {term.get("exitCode")})')
            if cs.get('name') == podspec.LOADER_CONTAINER and (cs.get('state') or {}).get('running'):
                return p
        if time.monotonic() >= deadline + (queue_watch.queued_s - q0 if queue_watch is not None else 0.0):
            raise KubeError(f'loader in {pod} not running after {timeout:.0f}s '
                            f'(phase {status.get("phase")})')
        time.sleep(interval)


MARK_LOADING_ATTEMPTS = 3
MARK_LOADING_PAUSE_SEC = 2.5


def mark_loading(kube: PodBackend, pod: str, timeout: float = 120, *, attempts: int = MARK_LOADING_ATTEMPTS,
                 pause_sec: float = MARK_LOADING_PAUSE_SEC) -> int:
    """tell the loader that loading starts now (``/m/.loading``): its pre-load wait (start
    wait + load-slot wait allowance) ends and its loading time (``WB_LOAD_TIMEOUT``) begins. Call it
    while holding the load slot, before the first stream. A failed exec (transient ``kubectl``
    error) is tried again up to ``attempts`` times in total, ``pause_sec`` apart (the marker write is
    idempotent); returns the attempt that succeeded, raises :class:`KubeError` after the last."""
    last = ''
    for n in range(1, max(1, int(attempts)) + 1):
        try:
            out = kube.exec(pod, ['sh', '-c', f': > {podspec.LOADING_MARKER} && echo LOADING'],
                            container=podspec.LOADER_CONTAINER, timeout=timeout)
        except KubeError as exc:
            last = f'{type(exc).__name__}: {exc}'[-300:]
        else:
            if out.returncode == 0 and b'LOADING' in out.stdout:
                return n
            last = f'rc={out.returncode}: ' + out.stderr.decode(errors='replace')[-300:]
        if n < attempts:
            time.sleep(pause_sec)
    raise KubeError(f'could not mark loading in {pod} after {attempts} attempts ({last})')


def acquire_for_load(pod: str, slot_timeout_sec: float | None, log=None, label: str | None = None):
    """``load_slots.load_slot`` for loading ``pod``'s materials (``slot_timeout_sec`` None = the
    load-slot wait allowance). Use as ``with acquire_for_load(...) as slot``; when the allowance runs
    out, a ``{'kind': 'load_slot_allowance_exhausted', ...}`` record goes to ``log`` before
    :class:`load_slots.LoadSlotTimeout` propagates.

    when ``pod``'s driver holds an admission permit (``load_slots.set_carry``), the slot is
    queued with the permit's ticket stem (original arrival order) and the permit wait is charged to the
    same allowance (``gate_waited_sec`` in the records)."""
    charged, stem = load_slots.carry(pod)
    if stem is None and not charged:
        return _LoggedSlot(load_slots.load_slot(label or f'materials {pod}', slot_timeout_sec), log)
    load_slots.mark_state(pod, 'loading')     # waiters behind this permit holder: load-slot waiting
    return _LoggedSlot(load_slots.load_slot(label or f'materials {pod}', slot_timeout_sec, stem=stem,
                                            charged_sec=charged), log)


class _LoggedSlot:
    def __init__(self, slot, log):
        self.slot, self.log = slot, log

    def __enter__(self):
        try:
            info = self.slot.__enter__()
        except load_slots.LoadSlotTimeout as exc:
            if self.log:
                self.log({'kind': load_slots.EXHAUSTED_REASON, 'load_slot': exc.record()})
            raise
        if self.log:      # live evidence of the wait, also when the load fails later
            self.log({'kind': 'load_slot_acquired', 'load_slot': info.evidence()})
        return info

    def __exit__(self, *exc):
        return self.slot.__exit__(*exc)


def _hf_phase(kube: PodBackend, pod: str, mounts, plan, chosen: dict, hf, record, fmt) -> tuple[dict, dict]:
    """pull the eligible steps from Hugging Face in the loader, no load slot held.
    Eligible: the step's cached archive is one of ``hf.hits`` and the step is the first of its mount
    (later steps of a mount may write into what it delivered, so they keep their order after it).
    Returns ``(done, failed)``: step index -> step record / fallback evidence."""
    from caesrbench.agentpod import hf_materials
    owners = [(m, s) for m in mounts for s in m.sources]
    if len(owners) != len(plan):
        raise ValueError('delivery steps do not match the mounts')
    first: dict = {}
    for i, (m, _) in enumerate(owners):
        first.setdefault(m.name, i)
    done, failed = {}, {}
    for i, (kind, path, argv) in enumerate(plan):
        archive, why = chosen.get(i, (None, None))
        key = archive.key if archive is not None else (why or {}).get('key')
        if key not in hf.hits or first[owners[i][0].name] != i:
            continue
        m, s = owners[i]
        dest = f'{podspec.MATERIALS_ROOT}/{m.name}' + (f'/{s.into}' if s.into else '')
        alias = hf.matched(key)        # matched_by key|content, content_digest, object (when not the key)
        t = time.monotonic()
        res = hf_materials.pull(kube, pod, hf, key=key, mount_dest=dest, tree_argv=argv,
                                container=podspec.LOADER_CONTAINER)
        if res['ok']:
            rec = {'kind': kind, 'source': str(path), 'dest': argv[2][:120], 'rc': 0,
                   'seconds': round(time.monotonic() - t, 2), 'stderr': '',
                   'compressed': {**(archive.evidence() if archive is not None else
                                     {'used': True, 'format': fmt, 'key': key, 'cache': 'not_built'}),
                                  'command': 'hf'},
                   'material_source': {'source': 'hf', 'bytes': res['bytes'], 'seconds': res['seconds'],
                                       'attempts': res['attempts'], 'backend': res['backend'], 'key': key,
                                       **alias}}
            done[i] = rec
            record(rec)
            continue
        failed[i] = {'source': 'hf_fallback_host', 'reason': res['reason'], 'hf_seconds': res['seconds'],
                     'hf_attempts': res['attempts'], 'key': key, **alias}
        if archive is None:
            # v1.1: the archive was not built up front for an index hit; build it now for the host push
            # (on failure the push is uncompressed, as for any tree without an archive)
            built = material_cache.ensure(kind, Path(path), fmt=fmt)
            failed[i]['lazy_build'] = {k: built.get(k) for k in ('result', 'build_seconds', 'error')
                                       if built.get(k) is not None}
            chosen[i] = material_cache.plan(kind, Path(path), fmt)
        record({'kind': 'hf_fallback', 'source': str(path), **failed[i]})
    return done, failed


def load(kube: PodBackend, pod: str, mounts, *, log=None, step_timeout: float = 900,
         slot_timeout_sec: float | None = None, hf=None) -> list[dict]:
    """Stream every source into the loader container, then release it. Returns step records.

    The streaming holds one host-wide load slot (:mod:`load_slots`); its index, wait and
    hold time are recorded as a ``{'kind': 'load_slot', 'load_slot': {...}}`` step. The wait is
    bounded by ``slot_timeout_sec`` (None: the load-slot wait allowance); once the slot is held the
    loader is told that loading starts (:func:`mark_loading`).

    With ``CAESRBENCH_AGENTPOD_MATERIAL_COMPRESS`` on, a large tree for which
    :func:`material_cache.prepare` built an archive goes as that archive (record field
    ``compressed``); nothing is built here. Off: unchanged.

    ``hf`` (an ``hf_materials.HfPlan``, only from ``evaluate_common.start_offline_pod`` with
    ``CAESRBENCH_AGENTPOD_HF_MATERIALS`` on): the eligible steps are pulled by the Pod from Hugging
    Face first, without the load slot; the slot is then taken for the remaining steps, in their
    original order, including any whose pull failed (host push, as today). Every step record then
    carries ``material_source`` (``hf`` / ``host`` / ``hf_fallback_host`` with a reason class).
    ``None``: unchanged."""
    steps = []

    class _L:  # delivery_steps only reads ``.mounts``
        pass
    layout = _L()
    layout.mounts = tuple(mounts)
    def record(r):
        steps.append(r)
        if log:
            log(r)
    plan = list(delivery_steps(layout, podspec.MATERIALS_ROOT))
    # CAESRBENCH_AGENTPOD_MATERIAL_COMPRESS: cached archives chosen before the load slot is
    # taken; never built here (material_cache.prepare runs before the Pod is created). Off: nothing.
    fmt = material_cache.mode()
    chosen: dict = {}
    try:
        if fmt is not None:
            for i, (kind, path, _) in enumerate(plan):
                chosen[i] = material_cache.plan(kind, Path(path), fmt)
        hf_done, hf_failed = (_hf_phase(kube, pod, mounts, plan, chosen, hf, record, fmt)
                              if hf is not None else ({}, {}))
        with acquire_for_load(pod, slot_timeout_sec, record) as slot:
            mark_loading(kube, pod)
            for i, (kind, path, argv) in enumerate(plan):
                if i in hf_done:
                    continue
                t = time.monotonic()
                archive, why = chosen.get(i, (None, None))
                if archive is not None:
                    writer, run_argv = archive.writer(), material_cache.extract_argv(argv, fmt)
                elif kind == 'tree':           # symlinks and modes kept (e.g. a Python installation)
                    from caesrbench.agentpod.sim_pod import tar_writer
                    writer, run_argv = tar_writer(path), argv
                else:
                    writer = (_tar_dir(path, keep_pycache=(kind == 'tar-all')) if kind in ('tar', 'tar-all')
                              else _file(path))
                    run_argv = argv
                out = kube.exec_stream_in(pod, run_argv, writer, timeout=step_timeout,
                                          container=podspec.LOADER_CONTAINER)
                dest = argv[-1] if argv[0] == 'python3' else argv[4] if argv[0] == 'tar' else argv[2][:120]
                rec = {'kind': kind, 'source': str(path), 'dest': dest,
                       'rc': out.returncode, 'seconds': round(time.monotonic() - t, 2),
                       'stderr': out.stderr.decode(errors='replace')[-300:]}
                if archive is not None:
                    rec['compressed'] = {**archive.evidence(), 'command': run_argv[2][:200]}
                elif why is not None:
                    rec['compressed'] = why
                if hf is not None:
                    rec['material_source'] = hf_failed.get(i) or {'source': 'host'}
                steps.append(rec)
                if log:
                    log(rec)
                if out.returncode != 0:
                    raise KubeError(f'loading {path} failed (rc={out.returncode}): {rec["stderr"]}')
    finally:
        for archive, _ in chosen.values():
            if archive is not None:
                archive.close()
    steps.append({'kind': 'load_slot', 'load_slot': slot.evidence()})
    if log:
        log(steps[-1])
    out = kube.exec(pod, ['sh', '-c', 'cd /m && du -sm -- * 2>/dev/null; : > /m/.loaded && echo MARKED'],
                    container=podspec.LOADER_CONTAINER, timeout=120)
    if out.returncode != 0 or b'MARKED' not in out.stdout:
        raise KubeError('could not release the loader: ' + out.stderr.decode(errors='replace')[-300:])
    steps.append({'kind': 'marker', 'du_mib': out.stdout.decode(errors='replace').replace('MARKED', '').strip()})
    if log:
        log(steps[-1])
    return steps
