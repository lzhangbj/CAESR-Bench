"""Host-wide limit on concurrent material loads (``flock`` counting semaphore, granted in arrival order).

Loading materials streams gigabytes through this host with ``kubectl exec``.
Several sessions start runs independently, so the limit lives here, shared by
every process on the host: ``N`` slot files ``slot-<i>.lock`` in one directory;
holding an exclusive ``flock`` on one of them is holding a slot. The kernel
drops the lock when the descriptor is closed or the process dies, so no stale
lock cleanup exists. While held, the file holds one informational line (pid,
label, UTC start); nothing relies on it except the timeout message.

Directory: ``$CAESRBENCH_AGENTPOD_LOAD_SLOT_DIR``, else the fixed workspace path
``WORKSPACE/.cache/harbor/agentpod/load-slots/`` (the same on every copy of the code on this
host: a run started from a source snapshot or another checkout must share the slots, not get
its own), else, where that workspace does not exist, the directory next to this code. Count: 4 or
``$CAESRBENCH_AGENTPOD_LOAD_SLOTS`` (integer 1-16).

Load-slot wait allowance: how long one acquisition may wait for a free slot,
``$CAESRBENCH_AGENTPOD_LOAD_SLOT_WAIT_SEC`` (seconds, 1-86400), default 7200
(:func:`slot_wait_allowance_sec`). It is a clock of its own: a Pod that loads materials gets it on
top of its start wait (the loader init container's pre-load deadline and the Pod's
``activeDeadlineSeconds``), so time spent waiting here never uses up the start wait or the loading
time. Running out raises :class:`LoadSlotTimeout` (``reason`` ``load_slot_allowance_exhausted``).

Arrival order. Waiters queue in ``<dir>/queue/``, one ticket file each, so slots are
granted first come, first served instead of by lottery:

* Ticket name ``t-<wall-clock ns, 20 digits>-<pid, 10>-<per-process sequence, 10>-<random, 8 hex>.tkt``;
  the names sort in arrival order (wall clock, because monotonic clocks are not comparable between
  processes; pid, sequence and random part break ties). The waiter creates it under a temporary name
  ``.new-...``, takes an exclusive ``flock`` on it, writes one line (pid, label, UTC start) and renames
  it into place, so a visible ticket is always locked while its waiter lives. The lock is held until
  the waiter leaves the queue.
* Stale tickets: a ticket whose ``flock`` can be taken belongs to a dead waiter (kill -9 included: the
  kernel dropped its lock). Whoever finds that unlinks it while holding the lock. Temporary ``.new-``
  files older than :data:`STALE_NEW_SEC` whose lock can be taken are removed the same way. Nothing
  outside ``queue/`` is ever deleted.
* Each poll the waiter lists ``queue/`` and checks, from the head, the tickets ahead of its own until it
  has seen ``N`` live ones (dead ones met on the way are removed). With ``p`` live tickets ahead:
  ``p >= N`` - not a candidate, sleep; ``p < N`` - scan the slot files in index order with
  non-blocking ``flock``, leave the first ``p`` free ones it finds to the waiters ahead (lock and
  unlock at once, nothing written), and take the next free one. So with ``k`` free slots the first
  ``k`` live tickets each take one in the same poll period; head of line does not serialize grants.
  Reordering is limited to tickets that are within the first ``k`` while ``k`` slots are free, plus
  momentary misses (a probe holding a slot for microseconds, a granted waiter whose ticket is not yet
  removed), which cost one poll period and never exceed ``N`` holders: holding a slot is still only
  the ``flock`` on a slot file.
* Polling: candidates (``p < N``) sleep ``poll_sec * U(0.25, 0.75)``, others ``poll_sec * U(0.5, 1.5)``.
  Cost of one poll: one directory listing and sort of ``queue/`` (about 200 names at 200 waiters),
  at most ``N`` + (dead tickets met) open/``flock``/close probes of tickets, and for candidates at most
  ``N`` slot probes. On arrival one full pass over the tickets ahead (removing dead ones) gives
  ``queue_ahead_at_arrival``.
* Leaving: the ticket is unlinked (then its descriptor closed) on grant, on timeout, on cancellation
  and on any exception. If the queue directory cannot be used (``OSError`` on creating the ticket) the
  waiter falls back to the plain lottery below for that acquisition.

Transition: processes from older code snapshots still run the earlier lottery on the same slot files
(random start, try every file with a non-blocking ``flock``, sleep ``poll_sec * U(0.5, 1.5)``). They do
not see the queue, so they may still take a free slot ahead of queued waiters (jump the queue). They
can never make more than ``N`` holders (same files, same locks), and they cannot block the queue: a
queued candidate competes for each free slot on every one of its (shorter) polls, exactly as before.

A ticket held by a waiter that is alive but not polling (a stopped process, a blocked event loop) keeps
its place; while it is among the first ``N`` it holds back one free slot from the waiters behind it.
A process forked (without exec) while waiting shares the ticket's lock with its child.

Use ``with load_slot(label) as info:`` (threads, e.g. code run by
``asyncio.to_thread``) or ``async with load_slot(label) as info:``.

Admission permits. A Pod that loads materials holds cluster quota (GPUs) from its admission
on; waiting for a slot after creation kept GPUs idle. So the driver of such a Pod first takes an
*admission permit* (:func:`admission_permit`), before the Pod is created, and holds it until the Pod's
load has finished (or the attempt ended). Permits are a second pool of the same kind (the same flock
counting semaphore with the same arrival-ordered ticket queue and the same stale detection), in
``<slot dir>/permits/``, ``N + M`` of them (``N`` slots, margin ``M`` =
``$CAESRBENCH_AGENTPOD_ADMISSION_MARGIN``, 0-16, default 2). So at most ``N + M`` of the gated Pods of
this host exist without having finished loading, and at most ``M`` more than can load at once. Order:
permit, then slot, never the reverse (no code takes a permit while holding a slot), so the two pools
cannot deadlock. The driver keeps one ticket stem (:func:`new_stem`) for every permit and slot ticket of
one Pod, so a re-queued driver keeps its original place and loads follow the original arrival order.
Attribution of the permit wait. A permit holder publishes its state in
its permit file (``state=created`` from the grant, ``scheduled`` once its Pod has a node, ``loading``
once it waits for or holds a load slot; updated in place). A waiter samples the holders' states at each
poll and attributes the elapsed poll interval: while at least one holder was seen and every holder seen
is ``created`` (still waiting for cluster quota, or re-created after a yield), the interval is
cluster-queue waiting (``queue_attr_sec``), charged to the logical Pod's queue allowance
(``queue_budget_sec``; running out raises :class:`PermitQueueExhausted`); otherwise (a holder scheduled
or loading, no holder seen, a missing or unreadable state) it is load-slot waiting, charged to the same
load-slot wait allowance as the slot wait that follows (``charged_sec``): the slot-attributed permit wait
+ slot wait of one load never exceed one allowance.

Switch: ``$CAESRBENCH_AGENTPOD_ADMISSION_GATE`` = ``1``/``on`` turns the gate on; unset, empty or
``0``/``off`` leaves it off (default until a run on the real cluster has exercised it): no permit is
taken and no ``permits/`` directory is created. Processes running older code take no permits (they
coexist: they can only load as before, never more than ``N`` at once, because the slot files are the
same).

Known gap: simulator Pods (``sim_pod.SimPod.upload_runtime``, the C3 policy evaluation's simulator
runtime, ``SimPod.upload_tree`` above :data:`LARGE_TRANSFER_BYTES`) are created without a permit; they
still hold their GPU while they wait for a load slot.
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime as _dt
import fcntl
import itertools
import os
import random
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from caesrbench import site_config

ENV_DIR = 'CAESRBENCH_AGENTPOD_LOAD_SLOT_DIR'
ENV_SLOTS = 'CAESRBENCH_AGENTPOD_LOAD_SLOTS'
ENV_WAIT = 'CAESRBENCH_AGENTPOD_LOAD_SLOT_WAIT_SEC'
DEFAULT_SLOTS = 4
DEFAULT_WAIT_SEC = 7200.0                           # load-slot wait allowance per acquisition
MAX_WAIT_SEC = 86400.0
EXHAUSTED_REASON = 'load_slot_allowance_exhausted'
MAX_SLOTS = 16
REPO_ROOT = Path(__file__).resolve().parents[3]     # src/caesrbench/agentpod/<this>
# The shared workspace of this host (same path on both machines; scratch disks are per machine,
# so the limit is per machine). Not derived from this file's location on purpose.
WORKSPACE = site_config.WORKSPACE
_SUBDIR = Path('.cache') / 'harbor' / 'agentpod' / 'load-slots'
DEFAULT_DIR = (WORKSPACE if WORKSPACE.is_dir() else REPO_ROOT) / _SUBDIR
LARGE_TRANSFER_BYTES = 64 << 20                     # other uploads above this take a slot
POLL_SEC = 1.0                                      # mean sleep between rounds (jittered)
QUEUE_SUBDIR = 'queue'                              # ticket directory inside the slot directory
STALE_NEW_SEC = 60.0                                # age before an unlocked ``.new-`` file is removed
_TICKET_PREFIX, _TICKET_SUFFIX, _NEW_PREFIX = 't-', '.tkt', '.new-'
_SEQ = itertools.count()                            # per-process ticket sequence (thread-safe in CPython)
# admission permits (see the module docstring)
ENV_GATE = 'CAESRBENCH_AGENTPOD_ADMISSION_GATE'
ENV_MARGIN = 'CAESRBENCH_AGENTPOD_ADMISSION_MARGIN'
ENV_YIELD = 'CAESRBENCH_AGENTPOD_ADMISSION_YIELD_SEC'
DEFAULT_MARGIN = 2
MAX_MARGIN = 16
DEFAULT_YIELD_SEC = 600.0       # a permit holder whose Pod is not scheduled this long yields (if others wait)
PERMIT_SUBDIR = 'permits'
STEP_ASIDE_SEC = 30.0           # after a yield: at most this long until a waiter behind took the permit
_GATE_OFF, _GATE_ON = ('0', 'off', 'false', 'no'), ('1', 'on', 'true', 'yes')
_CARRY: dict = {}               # pod name -> (charged seconds, ticket stem), set while a permit is held
_HOLDERS: dict = {}             # pod name -> the held permit (its state is published)
_CARRY_LOCK = threading.Lock()


class LoadSlotError(RuntimeError):
    """Bad configuration."""


class PermitQueueExhausted(RuntimeError):
    """the queue-attributed part of an admission-permit wait used up ``queue_budget_sec`` (the
    rest of the logical Pod's queue allowance). ``queue_attr_sec`` / ``slot_attr_sec``: the two parts."""

    def __init__(self, message: str, *, label: str, queue_attr_sec: float, slot_attr_sec: float,
                 budget_sec: float):
        super().__init__(message)
        self.detail = {'label': label, 'queue_attr_sec': round(queue_attr_sec, 3),
                       'slot_attr_sec': round(slot_attr_sec, 3), 'budget_sec': budget_sec}


class LoadSlotTimeout(RuntimeError):
    """No slot became free within the timeout (the load-slot wait allowance).
    ``reason``: ``load_slot_allowance_exhausted``; :meth:`record`: label, waited/allowance seconds,
    slot count, directory and the holders seen at the end; when known: ``queue_ahead_at_arrival``
    and ``queue_ahead`` (live tickets ahead at the end, counted up to the slot count)."""
    reason = EXHAUSTED_REASON

    def __init__(self, message: str, *, label: str | None = None, waited_sec: float | None = None,
                 allowance_sec: float | None = None, slots: int | None = None, directory: str | None = None,
                 holders: str | None = None, queue_ahead_at_arrival: int | None = None,
                 queue_ahead: int | None = None, gate_waited_sec: float | None = None, pool: str | None = None):
        super().__init__(message)
        self.detail = {'reason': self.reason, 'label': label, 'waited_sec': waited_sec,
                       'allowance_sec': allowance_sec, 'slots': slots, 'dir': directory,
                       'holders': (holders or '')[:2000] or None}
        if queue_ahead_at_arrival is not None:
            self.detail['queue_ahead_at_arrival'] = queue_ahead_at_arrival
        if queue_ahead is not None:
            self.detail['queue_ahead'] = queue_ahead
        if gate_waited_sec is not None:      # allowance already used waiting for an admission permit
            self.detail['gate_waited_sec'] = gate_waited_sec
        if pool is not None:                 # 'admission_permit' when the permit wait ran out
            self.detail['pool'] = pool

    def record(self) -> dict:
        return dict(self.detail)


def slot_wait_allowance_sec(value=None) -> float:
    """Seconds one load-slot acquisition may wait: ``value`` when given, else
    ``$CAESRBENCH_AGENTPOD_LOAD_SLOT_WAIT_SEC``, else :data:`DEFAULT_WAIT_SEC`; must be in
    (0, :data:`MAX_WAIT_SEC`]."""
    src = 'value'
    if value is None:
        raw = os.environ.get(ENV_WAIT)
        if raw is None or not raw.strip():
            return DEFAULT_WAIT_SEC
        value, src = raw.strip(), ENV_WAIT
    try:
        sec = float(value)
    except (TypeError, ValueError):
        raise LoadSlotError(f'load-slot wait allowance {src}={value!r} is not a number') from None
    if not 0 < sec <= MAX_WAIT_SEC:      # also rejects nan
        raise LoadSlotError(f'load-slot wait allowance {src}={sec} outside (0, {MAX_WAIT_SEC:.0f}]')
    return sec


def slot_count() -> int:
    raw = os.environ.get(ENV_SLOTS)
    if raw is None:
        return DEFAULT_SLOTS
    try:
        n = int(raw.strip())
    except ValueError:
        raise LoadSlotError(f'{ENV_SLOTS}={raw!r} is not an integer') from None
    if not 1 <= n <= MAX_SLOTS:
        raise LoadSlotError(f'{ENV_SLOTS}={n} outside 1..{MAX_SLOTS}')
    return n


def slot_dir() -> Path:
    raw = os.environ.get(ENV_DIR)
    if raw is not None and not raw.strip():
        raise LoadSlotError(f'{ENV_DIR} is empty')
    return Path(raw) if raw is not None else DEFAULT_DIR


@dataclass
class SlotInfo:
    index: int
    label: str
    path: str
    waited_sec: float
    held_sec: float | None = None      # set on release
    allowance_sec: float | None = None  # the wait allowance this acquisition had
    queue_ahead_at_arrival: int | None = None   # live tickets ahead when this waiter queued
    queue_ahead_at_grant: int | None = None     # live tickets ahead when granted (< slot count)
    gate_waited_sec: float | None = None        # allowance used before, waiting for an admission permit

    def evidence(self) -> dict:
        out = {'index': self.index, 'waited_sec': self.waited_sec, 'held_sec': self.held_sec,
               'allowance_sec': self.allowance_sec, 'queue_ahead_at_arrival': self.queue_ahead_at_arrival,
               'queue_ahead_at_grant': self.queue_ahead_at_grant}
        if self.gate_waited_sec is not None:
            out['gate_waited_sec'] = self.gate_waited_sec
        return out


def _utc() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _lock_nb(fd: int) -> bool:
    """Non-blocking exclusive ``flock``: True when taken, False when someone else holds it."""
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _reap_if_dead(path: Path, _again: bool = True) -> bool:
    """True when the queue file ``path`` is held by a live waiter. Otherwise (its lock can be taken:
    the owner is gone) unlink it while holding the lock and return False; also False if it is gone.
    A waiter that re-queues keeps its ticket name, so the name is unlinked only while it still
    names the file whose lock was taken (same inode); otherwise the new file is checked once."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    except OSError:
        return False                                    # already removed (or not a plain file)
    try:
        if not _lock_nb(fd):
            return True
        try:
            same = os.fstat(fd).st_ino == os.lstat(path).st_ino
        except OSError:
            return False                                # removed meanwhile
        if same:
            with contextlib.suppress(OSError):
                os.unlink(path)
            return False
    finally:
        os.close(fd)
    return _reap_if_dead(path, False) if _again else False


class load_slot:  # noqa: N801  (used like a function: ``with load_slot(...)``)
    """Hold one host-wide load slot for the body; usable with ``with`` and ``async with``.
    Waiters are served in arrival order (see the module docstring); waiters running older
    code (lottery) may still jump the queue."""

    def __init__(self, label: str, timeout_sec: float | None = None, *, poll_sec: float = POLL_SEC,
                 directory=None, count: int | None = None, stem: str | None = None, charged_sec: float = 0.0,
                 pool: str | None = None, state: str | None = None, queue_budget_sec: float | None = None):
        """``timeout_sec``: the wait allowance (None: :func:`slot_wait_allowance_sec`).
        ``directory``/``count``: another pool of the same kind (admission permits; default the load
        slots); ``stem``: the ticket stem to queue with (:func:`new_stem`; a driver re-queueing keeps its
        place); ``charged_sec``: part of the allowance already used (waiting for a permit); ``pool``:
        name put into a timeout record."""
        self.label = ' '.join(str(label).split())[:200]
        self.timeout_sec = float(timeout_sec) if timeout_sec is not None else slot_wait_allowance_sec()
        self.poll_sec = float(poll_sec)
        self.n = int(count) if count is not None else slot_count()
        self.dir = Path(directory) if directory is not None else slot_dir()
        self.stem = stem
        self.charged_sec = max(0.0, float(charged_sec or 0.0))
        self.pool = pool
        # wait attribution (permit pool): ``state`` written into the held file at the grant;
        # ``queue_budget_sec`` not None: sample holders' states each poll (see the module docstring)
        self.state = state
        self.queue_budget_sec = None if queue_budget_sec is None else max(0.0, float(queue_budget_sec))
        self.queue_attr_sec = self.slot_attr_sec = 0.0
        self._cat = 'slot'
        self._t_mark: float | None = None
        self._line_base: str | None = None
        self._fd: int | None = None
        self._t_wait = self._t_held = 0.0
        self.info: SlotInfo | None = None
        self._qdir = self.dir / QUEUE_SUBDIR
        self._ticket: str | None = None       # own ticket name while queued
        self._ticket_fd: int | None = None
        self._ahead_at_arrival: int | None = None
        self._ahead: int | None = None        # live tickets ahead at the last poll (capped at n)

    # ---- queue
    def _ticket_line(self) -> bytes:
        return f'pid={os.getpid()} label={self.label} start_utc={_utc()}\n'.encode()

    def _join(self) -> None:
        """Create, lock and publish the own ticket; then one full pass over the tickets ahead."""
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            self._qdir.mkdir(exist_ok=True)
            stem = self.stem or new_stem()
            tmp, name = self._qdir / f'{_NEW_PREFIX}{stem}', f'{_TICKET_PREFIX}{stem}{_TICKET_SUFFIX}'
            fd = os.open(tmp, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o644)
            try:
                if not _lock_nb(fd):                   # a fresh file: cannot be held by anyone else
                    raise OSError('ticket lock not available')
                with contextlib.suppress(OSError):
                    os.pwrite(fd, self._ticket_line(), 0)
                os.rename(tmp, self._qdir / name)       # visible only once locked
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
                os.close(fd)
                raise
        except OSError:
            self._ticket = self._ticket_fd = None       # no queue: plain lottery for this acquisition
            self._ahead_at_arrival = None
            return
        self._ticket, self._ticket_fd = name, fd
        self._sweep_new()
        self._ahead_at_arrival = self._ahead = self._count_ahead(full=True)

    def _leave(self) -> None:
        """Remove the own ticket (unlink first, then drop the lock). Idempotent; never raises OSError."""
        name, fd = self._ticket, self._ticket_fd
        self._ticket = self._ticket_fd = None
        if name is not None:
            with contextlib.suppress(OSError):
                os.unlink(self._qdir / name)
        if fd is not None:
            with contextlib.suppress(OSError):
                os.close(fd)

    def _sweep_new(self) -> None:
        """Remove ``.new-`` files left by waiters killed between creating and publishing a ticket."""
        now = time.time()
        try:
            names = [n for n in os.listdir(self._qdir) if n.startswith(_NEW_PREFIX)]
        except OSError:
            return
        for n in names:
            p = self._qdir / n
            try:
                if now - os.lstat(p).st_mtime < STALE_NEW_SEC:
                    continue
            except OSError:
                continue
            _reap_if_dead(p)

    def _count_ahead(self, full: bool = False) -> int:
        """Live tickets ahead of the own one, checked from the head; stops at ``n`` unless ``full``.
        Dead tickets met are removed. A missing own ticket is published again under its old name."""
        if self._ticket is None:
            return 0
        try:
            names = sorted(n for n in os.listdir(self._qdir)
                           if n.startswith(_TICKET_PREFIX) and n.endswith(_TICKET_SUFFIX))
        except OSError:
            return 0
        if self._ticket not in names:
            self._republish()
        live = 0
        for n in names:
            if n >= self._ticket:
                break
            if _reap_if_dead(self._qdir / n):
                live += 1
                if live >= self.n and not full:
                    break
        return live

    def _republish(self) -> None:
        """Own ticket removed by someone else (not by this protocol: a live ticket is never reaped):
        publish a new locked ticket under the same name, keeping the place."""
        old = self._ticket_fd
        if old is None:
            return
        tmp = self._qdir / f'{_NEW_PREFIX}{self._ticket[len(_TICKET_PREFIX):-len(_TICKET_SUFFIX)]}'
        try:
            new = os.open(tmp, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o644)
        except OSError:
            return
        try:
            if not _lock_nb(new):
                raise OSError('ticket lock not available')
            with contextlib.suppress(OSError):
                os.pwrite(new, self._ticket_line(), 0)
            os.rename(tmp, self._qdir / self._ticket)
        except OSError:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            os.close(new)
            return
        self._ticket_fd = new
        with contextlib.suppress(OSError):
            os.close(old)

    # ---- one round: queue position, then (if a candidate) the slot files in index order
    def _try_once(self) -> tuple[int | None, list[int] | None]:
        self.dir.mkdir(parents=True, exist_ok=True)
        ahead = self._ahead = self._count_ahead()
        if ahead >= self.n:
            return None, None                            # not a candidate: slot files not probed
        busy, leave = [], ahead
        order = range(self.n) if self._ticket is not None else \
            [(s + k) % self.n for s in (random.randrange(self.n),) for k in range(self.n)]
        for i in order:
            fd = os.open(self.dir / f'slot-{i}.lock', os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o644)
            try:
                got = _lock_nb(fd)
            except BaseException:
                os.close(fd)
                raise
            if not got:
                os.close(fd)
                busy.append(i)
                continue
            if leave > 0:                                # left for a waiter ahead: nothing written
                leave -= 1
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)
                continue
            self._line_base = f'pid={os.getpid()} label={self.label} start_utc={_utc()}'
            line = self._line_base + (f' state={self.state}' if self.state else '') + '\n'
            try:
                os.ftruncate(fd, 0)
                os.pwrite(fd, line.encode(), 0)
            except OSError:
                pass                                       # informational only
            self._fd = fd
            self._leave()
            return i, busy
        return None, busy

    def _holders(self, busy) -> str:
        if busy is None:                                 # not probed this round: probe without taking
            busy = []
            for i in range(self.n):
                try:
                    fd = os.open(self.dir / f'slot-{i}.lock', os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o644)
                except OSError:
                    continue
                try:
                    if _lock_nb(fd):
                        fcntl.flock(fd, fcntl.LOCK_UN)
                    else:
                        busy.append(i)
                finally:
                    os.close(fd)
        rows = []
        for i in busy:
            try:
                text = (self.dir / f'slot-{i}.lock').read_text(errors='replace').strip()[:300]
            except OSError as exc:
                text = f'<unreadable: {exc}>'
            rows.append(f'slot-{i}: {text or "<no holder line>"}')
        return '; '.join(rows) or '<none recorded>'

    # ---- holder state and wait attribution
    def set_state(self, state: str) -> None:
        """Publish ``state`` in the held file (in place; readers seeing a partial line count it as
        scheduled). No-op when nothing is held."""
        fd = self._fd
        if fd is None or self._line_base is None:
            return
        self.state = state
        line = f'{self._line_base} state={state}\n'.encode()
        try:
            os.pwrite(fd, line, 0)
            os.ftruncate(fd, len(line))
        except OSError:
            pass

    def _sample_cat(self) -> str:
        """'queue' when at least one held file was seen and every one says ``state=created``."""
        states = []
        for i in range(self.n):
            path = self.dir / f'slot-{i}.lock'
            if not held_by_other(self.dir, i):
                continue
            try:
                text = path.read_text(errors='replace')
            except OSError:
                text = ''
            st = None
            for tok in text.split():
                if tok.startswith('state='):
                    st = tok[6:]
            states.append(st)
        return 'queue' if states and all(st == 'created' for st in states) else 'slot'

    def _attribute(self, now: float) -> None:
        if self._t_mark is not None:
            dt = max(0.0, now - self._t_mark)
            if self._cat == 'queue':
                self.queue_attr_sec += dt
            else:
                self.slot_attr_sec += dt
        self._t_mark = now

    def _granted(self, i: int) -> SlotInfo:
        self._attribute(time.monotonic())
        self._t_held = time.monotonic()
        self.info = SlotInfo(i, self.label, str(self.dir / f'slot-{i}.lock'),
                             round(self._t_held - self._t_wait, 3), allowance_sec=self.timeout_sec,
                             queue_ahead_at_arrival=self._ahead_at_arrival,
                             queue_ahead_at_grant=self._ahead if self._ahead_at_arrival is not None else None,
                             gate_waited_sec=round(self.charged_sec, 3) if self.charged_sec else None)
        return self.info

    def _next_sleep(self, busy) -> float:
        now = time.monotonic()
        if self.queue_budget_sec is not None:                 # attribute, then sample anew
            self._attribute(now)
            if self.queue_attr_sec >= self.queue_budget_sec:
                raise PermitQueueExhausted(
                    f'queue_allowance_exhausted: waited {self.queue_attr_sec:.0f}s for an admission permit '
                    f'while every holder waited for cluster quota (queue allowance left '
                    f'{self.queue_budget_sec:.0f}s) for {self.label!r}', label=self.label,
                    queue_attr_sec=self.queue_attr_sec, slot_attr_sec=self.slot_attr_sec,
                    budget_sec=self.queue_budget_sec)
            self._cat = self._sample_cat()
            left = self.timeout_sec - self.charged_sec - self.slot_attr_sec
        else:
            left = self._t_wait + self.timeout_sec - self.charged_sec - now
        if left <= 0:
            holders = self._holders(busy)
            what = 'admission permit' if self.pool else 'load slot'
            raise LoadSlotTimeout(
                f'{EXHAUSTED_REASON}: no {what} free in {self.dir} after {self.timeout_sec:.0f}s '
                f'({self.n} slots) for {self.label!r}; holders: {holders}; '
                f'queue ahead at arrival {self._ahead_at_arrival}, now {self._ahead}'
                + (f'; {self.charged_sec:.0f}s of it used waiting for an admission permit' if self.charged_sec else ''),
                label=self.label, waited_sec=round(time.monotonic() - self._t_wait, 3),
                allowance_sec=self.timeout_sec, slots=self.n, directory=str(self.dir), holders=holders,
                queue_ahead_at_arrival=self._ahead_at_arrival,
                queue_ahead=self._ahead if self._ahead_at_arrival is not None else None,
                gate_waited_sec=round(self.charged_sec, 3) if self.charged_sec else None, pool=self.pool)
        lo, hi = (0.25, 0.75) if busy is not None else (0.5, 1.5)   # candidates poll faster
        sleep = self.poll_sec * random.uniform(lo, hi)
        if self.queue_budget_sec is not None and self._cat == 'queue':
            return min(sleep, max(0.0, self.queue_budget_sec - self.queue_attr_sec))
        return min(left, sleep)

    def _release(self) -> None:
        self._leave()
        fd, self._fd = self._fd, None
        if fd is None:
            return
        if self.info is not None:
            self.info.held_sec = round(time.monotonic() - self._t_held, 3)
        try:
            os.ftruncate(fd, 0)
        except OSError:
            pass
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    # ---- sync
    def __enter__(self) -> SlotInfo:
        self._t_wait = self._t_mark = time.monotonic()
        try:
            self._join()
            while True:
                i, busy = self._try_once()
                if i is not None:
                    return self._granted(i)
                time.sleep(self._next_sleep(busy))
        except BaseException:
            self._leave()
            raise

    def __exit__(self, *exc) -> None:
        self._release()

    # ---- async
    async def __aenter__(self) -> SlotInfo:
        self._t_wait = self._t_mark = time.monotonic()
        try:
            self._join()
            while True:
                i, busy = self._try_once()      # no await between lock and return: cancellation-safe
                if i is not None:
                    return self._granted(i)
                await asyncio.sleep(self._next_sleep(busy))
        except BaseException:
            self._leave()                       # cancelled or failed while queued: leave the queue
            raise

    async def __aexit__(self, *exc) -> None:
        self._release()


def new_stem() -> str:
    """A ticket stem: wall clock ns, pid, per-process sequence, random part (sorts in arrival order)."""
    return (f'{time.time_ns():020d}-{os.getpid():010d}-{next(_SEQ) % 10**10:010d}'
            f'-{random.getrandbits(32):08x}')


# ---------------------------------------------------------------- admission permits
def admission_gate_enabled() -> bool:
    """``$CAESRBENCH_AGENTPOD_ADMISSION_GATE``: ``1``/``on``/``true``/``yes`` -> True; unset, empty,
    ``0``/``off``/``false``/``no`` -> False (the default: no admission permits). Always False
    without a cluster scheduler (``backend.scheduler_present``: the Docker backend's GPU leases and
    the batch launcher's ``--max-cells`` bound concurrency there)."""
    from caesrbench.agentpod.backend import scheduler_present
    raw = (os.environ.get(ENV_GATE) or '').strip().lower()
    if not scheduler_present():
        if raw and raw not in _GATE_OFF + _GATE_ON:
            raise LoadSlotError(f'{ENV_GATE}={raw!r} is not one of {_GATE_ON + _GATE_OFF}')
        return False
    if not raw or raw in _GATE_OFF:
        return False
    if raw in _GATE_ON:
        return True
    raise LoadSlotError(f'{ENV_GATE}={raw!r} is not one of {_GATE_ON + _GATE_OFF}')


def admission_margin() -> int:
    raw = os.environ.get(ENV_MARGIN)
    if raw is None or not raw.strip():
        return DEFAULT_MARGIN
    try:
        m = int(raw.strip())
    except ValueError:
        raise LoadSlotError(f'{ENV_MARGIN}={raw!r} is not an integer') from None
    if not 0 <= m <= MAX_MARGIN:
        raise LoadSlotError(f'{ENV_MARGIN}={m} outside 0..{MAX_MARGIN}')
    return m


def permit_count() -> int:
    """Admission permits of this host: load slots + margin."""
    return slot_count() + admission_margin()


def permit_dir() -> Path:
    return slot_dir() / PERMIT_SUBDIR


def admission_yield_sec() -> float:
    """``$CAESRBENCH_AGENTPOD_ADMISSION_YIELD_SEC`` (0 = never yield, else up to 86400), default 600."""
    raw = os.environ.get(ENV_YIELD)
    if raw is None or not raw.strip():
        return DEFAULT_YIELD_SEC
    try:
        sec = float(raw.strip())
    except ValueError:
        raise LoadSlotError(f'{ENV_YIELD}={raw!r} is not a number') from None
    if not 0 <= sec <= MAX_WAIT_SEC:
        raise LoadSlotError(f'{ENV_YIELD}={sec} outside [0, {MAX_WAIT_SEC:.0f}]')
    return sec


def admission_permit(label: str, *, stem: str, charged_sec: float = 0.0, timeout_sec: float | None = None,
                     poll_sec: float | None = None, queue_budget_sec: float | None = None) -> load_slot:
    """One admission permit: :class:`load_slot` on the permit pool, queued with ``stem``,
    ``charged_sec`` of the load-slot wait allowance (``timeout_sec``) already used; granted with
    ``state=created``. ``queue_budget_sec``: attribute the wait (module docstring), at most this much
    to the queue; None: everything is load-slot waiting."""
    return load_slot(label, timeout_sec, poll_sec=POLL_SEC if poll_sec is None else poll_sec,
                     directory=permit_dir(), count=permit_count(), stem=stem, charged_sec=charged_sec,
                     pool='admission_permit', state='created', queue_budget_sec=queue_budget_sec)


def live_waiters(directory=None) -> int:
    """Live tickets in ``<directory>/queue/`` (default: the permit pool); dead ones met are removed."""
    q = Path(directory if directory is not None else permit_dir()) / QUEUE_SUBDIR
    try:
        names = [n for n in os.listdir(q) if n.startswith(_TICKET_PREFIX) and n.endswith(_TICKET_SUFFIX)]
    except OSError:
        return 0
    return sum(1 for n in names if _reap_if_dead(q / n))


def held_by_other(directory, index: int) -> bool:
    """True when ``<directory>/slot-<index>.lock`` is held (by any other descriptor) right now."""
    try:
        fd = os.open(Path(directory) / f'slot-{int(index)}.lock', os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o644)
    except OSError:
        return False
    try:
        if _lock_nb(fd):
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        return True
    finally:
        os.close(fd)


def set_carry(pod: str, charged_sec: float, stem: str, permit: 'load_slot | None' = None) -> None:
    """While ``pod``'s driver holds a permit, its slot acquisition (:func:`materials.acquire_for_load`)
    queues with ``stem`` and has ``charged_sec`` of its allowance used already; ``permit`` (the held
    permit) gets ``state=loading`` from :func:`mark_state`."""
    with _CARRY_LOCK:
        _CARRY[str(pod)] = (float(charged_sec), str(stem))
        if permit is not None:
            _HOLDERS[str(pod)] = permit


def mark_state(pod: str, state: str) -> None:
    """Publish ``state`` in the permit file held for ``pod`` (no-op without one)."""
    with _CARRY_LOCK:
        permit = _HOLDERS.get(str(pod))
    if permit is not None:
        permit.set_state(state)


def carry(pod: str) -> tuple[float, str | None]:
    with _CARRY_LOCK:
        return _CARRY.get(str(pod), (0.0, None))


def clear_carry(pod: str) -> None:
    with _CARRY_LOCK:
        _CARRY.pop(str(pod), None)
        _HOLDERS.pop(str(pod), None)


def large_transfer_slot(label: str, nbytes: int, timeout_sec: float | None = None):
    """:class:`load_slot` for transfers above :data:`LARGE_TRANSFER_BYTES`, else a no-op (yields None)."""
    if nbytes > LARGE_TRANSFER_BYTES:
        return load_slot(label, timeout_sec)
    return contextlib.nullcontext(None)


def tree_bytes(path) -> int:
    """Bytes of regular files under ``path`` (lstat; a file path gives its own size)."""
    p = Path(path)
    if not p.is_dir():
        return p.lstat().st_size if p.exists() else 0
    total = 0
    for root, _dirs, files in os.walk(p):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total
