"""host load slots are granted first come, first served (ticket queue in ``<dir>/queue/``),
alongside waiters that still run the earlier lottery on the same slot files.

Every test points the slot directory at a temporary one (``tmp_path``); the live slot directory of the
workspace is never touched. ``python3 -B -m pytest -q -s`` prints the lottery-versus-queue numbers.
"""
from __future__ import annotations

import fcntl
import multiprocessing
import os
import random
import signal
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from caesrbench.agentpod import load_slots
from caesrbench.agentpod.load_slots import LoadSlotTimeout, load_slot

SRC = Path(load_slots.__file__).resolve().parents[2]
CTX = multiprocessing.get_context('fork')


@pytest.fixture
def slots(tmp_path, monkeypatch):
    d = tmp_path / 'slots'
    monkeypatch.setenv(load_slots.ENV_DIR, str(d))

    def set_n(n):
        monkeypatch.setenv(load_slots.ENV_SLOTS, str(n))
        return d
    return set_n


def _tickets(d: Path) -> list[str]:
    q = d / 'queue'
    return sorted(p.name for p in q.iterdir() if p.name.startswith('t-')) if q.is_dir() else []


def _wait_for(pred, timeout=10.0, step=0.005):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(step)
    return False


# ---------------------------------------------------------------- the earlier lottery (copy of the old loop)
def _old_lottery_acquire(d: Path, n: int, label: str, timeout: float, poll: float) -> int:
    """The pre-S31 ``load_slot.__enter__``: random start, try every slot, sleep poll*U(0.5,1.5)."""
    t0 = time.monotonic()
    while True:
        d.mkdir(parents=True, exist_ok=True)
        start = random.randrange(n)
        for k in range(n):
            i = (start + k) % n
            fd = os.open(d / f'slot-{i}.lock', os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o644)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                os.close(fd)
                continue
            os.ftruncate(fd, 0)
            os.pwrite(fd, f'pid={os.getpid()} label={label} start_utc=x\n'.encode(), 0)
            return fd
        left = t0 + timeout - time.monotonic()
        if left <= 0:
            raise TimeoutError(label)
        time.sleep(min(left, poll * random.uniform(0.5, 1.5)))


def _old_lottery_release(fd: int) -> None:
    os.ftruncate(fd, 0)
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)


# ---------------------------------------------------------------- process worker
def _worker(kind, d, n, idx, hold, poll, out, counter, peak, lock, timeout=120.0):
    """One waiter process; reports (idx, kind, arrive_ns, grant_ns, extra)."""
    os.environ[load_slots.ENV_DIR] = str(d)
    os.environ[load_slots.ENV_SLOTS] = str(n)
    arrive = time.time_ns()

    def body():
        with lock:
            counter.value += 1
            peak.value = max(peak.value, counter.value)
        time.sleep(hold)
        with lock:
            counter.value -= 1
    if kind == 'old':
        fd = _old_lottery_acquire(Path(d), n, f'old{idx}', timeout, poll)
        grant = time.time_ns()
        try:
            body()
        finally:
            _old_lottery_release(fd)
        out.put((idx, kind, arrive, grant, None))
    else:
        with load_slot(f'new{idx}', timeout_sec=timeout, poll_sec=poll) as info:
            grant = time.time_ns()
            body()
        out.put((idx, kind, arrive, grant, (info.queue_ahead_at_arrival, info.queue_ahead_at_grant)))


def _run_population(d, n, kinds, *, gap, hold, poll):
    """Start one process per entry of ``kinds`` ``gap`` seconds apart; return results by idx and peak."""
    out = CTX.Queue()
    counter, peak, lock = CTX.Value('i', 0), CTX.Value('i', 0), CTX.Lock()
    procs = []
    for idx, kind in enumerate(kinds):
        p = CTX.Process(target=_worker, args=(kind, str(d), n, idx, hold, poll, out, counter, peak, lock))
        p.start()
        procs.append(p)
        time.sleep(gap(idx) if callable(gap) else gap)
    res = {}
    for _ in kinds:
        r = out.get(timeout=300)
        res[r[0]] = r
    for p in procs:
        p.join(60)
    assert all(p.exitcode == 0 for p in procs), [p.exitcode for p in procs]
    return res, peak.value, counter.value


def _overtakes(res, idxs, min_gap_ns=10_000_000):
    """For each waiter: how many later arrivals were granted before it. Only arrivals at least
    ``min_gap_ns`` later count: the test's arrival stamp is taken just before entering, the ticket
    stamp a little later, so processes started at the same moment have no defined order."""
    arrival = sorted(idxs, key=lambda i: res[i][2])
    return {i: sum(1 for j in arrival[k + 1:] if res[j][3] < res[i][3] and res[j][2] - res[i][2] >= min_gap_ns)
            for k, i in enumerate(arrival)}


# ---------------------------------------------------------------- tests
def test_grants_in_arrival_order(slots):
    d = slots(2)
    res, peak, now = _run_population(d, 2, ['new'] * 12, gap=0.05, hold=0.25, poll=0.02)
    assert peak == 2 and now == 0
    over = _overtakes(res, range(12))
    # only the reordering inherent in k (<= N) free slots at once: at most N-1 later arrivals ahead
    assert max(over.values()) <= 1, over
    order = [i for i, *_ in sorted(res.values(), key=lambda r: r[3])]
    assert all(abs(pos - i) <= 1 for pos, i in enumerate(order)), order
    assert res[0][4][0] == 0 and res[11][4][0] >= 3        # queue position at arrival recorded
    assert all(r[4][1] < 2 for r in res.values())           # granted only within the first N
    assert _tickets(d) == []


def test_k_free_slots_granted_together(slots):
    """Head of line does not serialize: with 4 slots freed at once the first 4 tickets all get one."""
    slots(4)
    grants, ready = {}, []
    with load_slot('h0', poll_sec=0.01), load_slot('h1', poll_sec=0.01), \
            load_slot('h2', poll_sec=0.01), load_slot('h3', poll_sec=0.01):
        def waiter(k):
            with load_slot(f'w{k}', timeout_sec=30, poll_sec=0.2):    # slow polls: one poll period matters
                grants[k] = time.monotonic()
                time.sleep(1.0)
        ts = []
        for k in range(6):
            t = threading.Thread(target=waiter, args=(k,))
            t.start()
            ts.append(t)
            time.sleep(0.02)
        time.sleep(0.3)
        released = time.monotonic()
    for t in ts:
        t.join(30)
    first = sorted(grants, key=grants.get)[:4]
    assert sorted(first) == [0, 1, 2, 3], grants
    # all four within about one poll period (candidates sleep 0.2*U(0.25,0.75) <= 0.15 s)
    assert max(grants[k] for k in range(4)) - released < 0.4, {k: grants[k] - released for k in grants}
    assert min(grants[4], grants[5]) - released > 0.9      # the rest only after a holder released


def test_sigkilled_waiter_does_not_block(slots):
    d = slots(1)
    code = ('import time\nfrom caesrbench.agentpod.load_slots import load_slot\n'
            'with load_slot("victim", timeout_sec=600, poll_sec=0.02):\n    time.sleep(600)\n')
    env = dict(os.environ, PYTHONPATH=str(SRC) + os.pathsep + os.environ.get('PYTHONPATH', ''),
               PYTHONDONTWRITEBYTECODE='1')
    got = {}
    with load_slot('holder', poll_sec=0.02):
        victim = subprocess.Popen([sys.executable, '-B', '-c', code], env=env)
        try:
            assert _wait_for(lambda: any(f'-{victim.pid:010d}-' in t for t in _tickets(d)))

            def behind():
                with load_slot('behind', timeout_sec=30, poll_sec=0.02) as info:
                    got['t'] = time.monotonic()
                    got['info'] = info
            t = threading.Thread(target=behind)
            t.start()
            assert _wait_for(lambda: len(_tickets(d)) == 2)
            victim.send_signal(signal.SIGKILL)
            victim.wait(30)
            time.sleep(0.1)
            assert 't' not in got
            released = time.monotonic()
        except BaseException:
            victim.kill()
            victim.wait(30)
            raise
    t.join(30)
    assert got['t'] - released < 0.3, got['t'] - released     # a few poll periods, not the victim's turn
    assert got['info'].queue_ahead_at_arrival == 1 and got['info'].queue_ahead_at_grant == 0
    assert _tickets(d) == []                                    # the victim's ticket was removed


def test_expired_allowance_raises_and_leaves_queue(slots):
    d = slots(1)
    out = {}
    with load_slot('holder', poll_sec=0.01):
        def first():
            try:
                with load_slot('first', timeout_sec=0.3, poll_sec=0.02):
                    out['first'] = 'granted'
            except LoadSlotTimeout as exc:
                out['first'] = exc

        def second():
            with load_slot('second', timeout_sec=30, poll_sec=0.02) as info:
                out['second'] = (time.monotonic(), info)
        t1 = threading.Thread(target=first)
        t1.start()
        assert _wait_for(lambda: len(_tickets(d)) == 1)
        t2 = threading.Thread(target=second)
        t2.start()
        t1.join(10)
        exc = out['first']
        assert isinstance(exc, LoadSlotTimeout) and exc.reason == 'load_slot_allowance_exhausted'
        rec = exc.record()
        assert rec['reason'] == 'load_slot_allowance_exhausted' and rec['allowance_sec'] == 0.3
        assert rec['waited_sec'] >= 0.3 and 'holder' in rec['holders'] and rec['slots'] == 1
        assert rec['queue_ahead_at_arrival'] == 0 and rec['queue_ahead'] == 0
        assert len(_tickets(d)) == 1                            # only the second's ticket remains
        released = time.monotonic()
    t2.join(10)
    t_grant, info = out['second']
    assert t_grant - released < 0.3 and info.queue_ahead_at_grant == 0
    assert _tickets(d) == []


def test_mixed_population_with_old_lottery(slots):
    d = slots(3)
    kinds = ['old', 'new'] * 8
    random.Random(7).shuffle(kinds)
    res, peak, now = _run_population(d, 3, kinds, gap=0.01, hold=0.05, poll=0.02)
    assert peak <= 3 and now == 0
    assert sum(1 for r in res.values() if r[1] == 'new') == 8   # every new waiter granted
    assert _tickets(d) == []
    # new waiters stay in order among themselves (old ones may jump the queue)
    new = [i for i in res if res[i][1] == 'new']
    assert max(_overtakes(res, new).values()) <= 2


def test_stale_new_file_and_dead_ticket_swept(slots):
    d = slots(1)
    q = d / 'queue'
    q.mkdir(parents=True)
    dead = q / f't-{1:020d}-{1:010d}-{0:010d}-00000000.tkt'      # oldest possible: would be head
    dead.write_text('pid=1 label=dead\n')
    old_new = q / '.new-x'
    old_new.write_text('')
    os.utime(old_new, (time.time() - 3600, time.time() - 3600))
    fresh_new = q / '.new-y'
    fresh_new.write_text('')
    with load_slot('me', timeout_sec=2, poll_sec=0.01) as info:
        assert info.queue_ahead_at_arrival == 0
    assert not dead.exists() and not old_new.exists() and fresh_new.exists()
    assert sorted(p.name for p in d.iterdir()) == ['queue', 'slot-0.lock']


def test_queue_unusable_falls_back_to_lottery(slots):
    d = slots(2)
    d.mkdir(parents=True)
    (d / 'queue').write_text('not a directory')
    with load_slot('a', timeout_sec=2, poll_sec=0.01) as a, load_slot('b', timeout_sec=2, poll_sec=0.01) as b:
        assert {a.index, b.index} == {0, 1} and a.queue_ahead_at_arrival is None
        assert set(a.evidence()) >= {'index', 'waited_sec', 'held_sec', 'allowance_sec'}
        with pytest.raises(LoadSlotTimeout):
            with load_slot('c', timeout_sec=0.1, poll_sec=0.01):
                pass


# ---------------------------------------------------------------- worst case: lottery versus queue
def test_worst_case_lottery_versus_queue(slots, capsys):
    """Sustained load, N=4, each holding 0.1 s (grant rate 40/s): a burst of 32 waiters, then 88 more
    arriving every 25 ms (40/s), so about 32 are always waiting. Maximum and median wait."""
    n, count, burst, hold, poll = 4, 120, 32, 0.1, 0.05
    out = {}
    for kind in ('old', 'new'):
        d = slots(n).parent / f'cmp-{kind}'
        res, peak, _ = _run_population(d, n, [kind] * count, gap=lambda i: 0.0 if i < burst else 0.025,
                                       hold=hold, poll=poll)
        assert peak <= n
        waits = [(r[3] - r[2]) / 1e9 for r in res.values()]
        over = _overtakes(res, range(count))
        out[kind] = (max(waits), statistics.median(waits), max(over.values()))
    ideal = (burst / n) * hold                                   # waiters ahead / grant rate
    with capsys.disabled():
        print(f'\nS31 worst case, N={n}, {count} waiters ({burst} at once, then one per 25 ms), hold {hold}s, '
              f'poll {poll}s, ideal wait ~{ideal:.2f}s')
        for kind, name in (('old', 'lottery'), ('new', 'queue')):
            mx, med, ov = out[kind]
            print(f'  {name:8s} max wait {mx:6.2f}s  median {med:6.2f}s  max later arrivals granted first {ov}')
    assert out['new'][2] <= n - 1                               # queue: bounded reordering
    assert out['new'][0] < ideal * 2 + 1.0                      # max wait close to (ahead)/(rate)
