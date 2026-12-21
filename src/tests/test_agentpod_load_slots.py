"""Host-wide load slots (flock counting semaphore) and their use by the materials loader."""
from __future__ import annotations

import asyncio
import fcntl
import io
import multiprocessing
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from caesrbench import site_config

import pytest

from caesrbench.agentpod import load_slots, materials, sim_pod
from caesrbench.agentpod.backend_common import ExecOutput
from caesrbench.agentpod.load_slots import LoadSlotError, LoadSlotTimeout, load_slot
from caesrbench.agentpod.runtime_layout import Mount, Source

SRC = Path(load_slots.__file__).resolve().parents[2]


@pytest.fixture
def slots(tmp_path, monkeypatch):
    d = tmp_path / 'slots'
    monkeypatch.setenv(load_slots.ENV_DIR, str(d))

    def set_n(n):
        monkeypatch.setenv(load_slots.ENV_SLOTS, str(n))
        return d
    return set_n


def _is_locked(path: Path) -> bool:
    fd = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)
    return False


# ---------------------------------------------------------------- configuration
def test_defaults_and_overrides(tmp_path, monkeypatch):
    monkeypatch.delenv(load_slots.ENV_DIR, raising=False)
    monkeypatch.delenv(load_slots.ENV_SLOTS, raising=False)
    monkeypatch.chdir(tmp_path)
    repo = Path(load_slots.__file__).resolve().parents[3]
    assert (repo / 'src' / 'caesrbench' / 'agentpod' / 'load_slots.py').is_file()
    # The default does not follow the code's location: a source snapshot shares the host's slots.
    base = load_slots.WORKSPACE if load_slots.WORKSPACE.is_dir() else repo
    assert load_slots.slot_dir() == base / '.cache/harbor/agentpod/load-slots'
    assert load_slots.WORKSPACE == site_config.WORKSPACE
    assert load_slots.slot_count() == 4
    monkeypatch.setenv(load_slots.ENV_DIR, str(tmp_path / 'x'))
    monkeypatch.setenv(load_slots.ENV_SLOTS, '16')
    assert load_slots.slot_dir() == tmp_path / 'x' and load_slots.slot_count() == 16
    monkeypatch.setenv(load_slots.ENV_SLOTS, ' 1 ')
    assert load_slots.slot_count() == 1
    for bad in ('0', '17', '-1', 'x', '', '2.5'):
        monkeypatch.setenv(load_slots.ENV_SLOTS, bad)
        with pytest.raises(LoadSlotError):
            load_slot('x')
    monkeypatch.setenv(load_slots.ENV_SLOTS, '2')
    monkeypatch.setenv(load_slots.ENV_DIR, '')
    with pytest.raises(LoadSlotError):
        load_slot('x')


def test_holder_line_and_release(slots):
    d = slots(2)
    with load_slot('demo  label\nx', poll_sec=0.01) as info:
        path = d / f'slot-{info.index}.lock'
        line = path.read_text()
        assert line.startswith(f'pid={os.getpid()} label=demo label x start_utc=') and line.endswith('Z\n')
        assert _is_locked(path) and info.waited_sec >= 0 and info.held_sec is None
    assert info.held_sec is not None and path.read_text() == '' and not _is_locked(path)
    assert {p.name for p in d.iterdir()} <= {'slot-0.lock', 'slot-1.lock', 'queue'}   # + queue/
    assert not list((d / 'queue').iterdir())                                         # own ticket gone
    assert set(info.evidence()) == {'index', 'waited_sec', 'held_sec', 'allowance_sec',   # + allowance
                                    'queue_ahead_at_arrival', 'queue_ahead_at_grant'}  # + queue


# ---------------------------------------------------------------- concurrency
def _worker(dir_, n, counter, peak, lock, hold):
    os.environ[load_slots.ENV_DIR] = dir_
    os.environ[load_slots.ENV_SLOTS] = str(n)
    with load_slot('proc', timeout_sec=60, poll_sec=0.02):
        with lock:
            counter.value += 1
            peak.value = max(peak.value, counter.value)
        time.sleep(hold)
        with lock:
            counter.value -= 1


def test_multiprocess_never_exceeds_n(slots):
    d = slots(2)
    ctx = multiprocessing.get_context('fork')
    counter, peak, lock = ctx.Value('i', 0), ctx.Value('i', 0), ctx.Lock()
    procs = [ctx.Process(target=_worker, args=(str(d), 2, counter, peak, lock, 0.15)) for _ in range(7)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
    assert all(p.exitcode == 0 for p in procs)
    assert peak.value == 2 and counter.value == 0


def test_asyncio_tasks_one_process(slots):
    slots(3)
    state = {'now': 0, 'peak': 0, 'idx': set()}

    async def one():
        async with load_slot('task', timeout_sec=30, poll_sec=0.01) as info:
            state['now'] += 1
            state['peak'] = max(state['peak'], state['now'])
            state['idx'].add(info.index)
            await asyncio.sleep(0.05)
            state['now'] -= 1

    async def main():
        await asyncio.gather(*(one() for _ in range(9)))
        # one process may hold several slots, each a different file
        async with load_slot('a', poll_sec=0.01) as a, load_slot('b', poll_sec=0.01) as b:
            assert a.index != b.index
            with pytest.raises(LoadSlotTimeout):
                with load_slot('c', poll_sec=0.01), load_slot('d', timeout_sec=0.1, poll_sec=0.01):
                    pass
    asyncio.run(main())
    assert state['peak'] == 3 and state['idx'] == {0, 1, 2}


def test_threads_share_limit(slots):
    import threading
    slots(2)
    lock, state = threading.Lock(), {'now': 0, 'peak': 0}

    def one():
        with load_slot('thread', poll_sec=0.01):
            with lock:
                state['now'] += 1
                state['peak'] = max(state['peak'], state['now'])
            time.sleep(0.05)
            with lock:
                state['now'] -= 1
    ts = [threading.Thread(target=one) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert state['peak'] == 2


# ---------------------------------------------------------------- release paths
def test_release_on_exception(slots):
    slots(1)
    with pytest.raises(ValueError):
        with load_slot('boom', poll_sec=0.01):
            raise ValueError('x')

    async def boom():
        async with load_slot('aboom', poll_sec=0.01):
            raise KeyError('y')
    with pytest.raises(KeyError):
        asyncio.run(boom())
    with load_slot('after', timeout_sec=0.5, poll_sec=0.01) as info:
        assert info.index == 0 and info.waited_sec < 0.5


def test_release_on_cancellation(slots):
    slots(1)

    async def main():
        holding = asyncio.Event()

        async def holder():
            async with load_slot('holder', poll_sec=0.01):
                holding.set()
                await asyncio.sleep(3600)
        h = asyncio.create_task(holder())
        await holding.wait()
        # a waiter cancelled while waiting holds nothing
        w = asyncio.create_task(load_slot('waiter', poll_sec=0.01).__aenter__())
        await asyncio.sleep(0.05)
        w.cancel()
        with pytest.raises(asyncio.CancelledError):
            await w
        h.cancel()
        with pytest.raises(asyncio.CancelledError):
            await h
        async with load_slot('next', timeout_sec=0.5, poll_sec=0.01) as info:
            return info.waited_sec
    assert asyncio.run(main()) < 0.5


def test_killed_holder_frees_slot(slots):
    d = slots(1)
    code = ('import sys,time\nfrom caesrbench.agentpod.load_slots import load_slot\n'
            'with load_slot("victim"):\n    print("held", flush=True)\n    time.sleep(600)\n')
    env = dict(os.environ, PYTHONPATH=str(SRC) + os.pathsep + os.environ.get('PYTHONPATH', ''))
    p = subprocess.Popen([sys.executable, '-c', code], stdout=subprocess.PIPE, env=env)
    try:
        assert p.stdout.readline().strip() == b'held'
        with pytest.raises(LoadSlotTimeout) as e:
            with load_slot('me', timeout_sec=0.2, poll_sec=0.01):
                pass
        assert f'pid={p.pid}' in str(e.value) and 'victim' in str(e.value)
    finally:
        p.send_signal(signal.SIGKILL)
        p.wait(30)
    with load_slot('me', timeout_sec=5, poll_sec=0.01) as info:
        assert info.index == 0
    assert d.joinpath('slot-0.lock').read_text() == ''


def test_timeout_names_holders(slots):
    d = slots(2)
    with load_slot('first', poll_sec=0.01), load_slot('second', poll_sec=0.01):
        t = time.monotonic()
        with pytest.raises(LoadSlotTimeout) as e:
            with load_slot('third', timeout_sec=0.3, poll_sec=0.05):
                pass
        assert 0.25 <= time.monotonic() - t < 2
    msg = str(e.value)
    assert 'first' in msg and 'second' in msg and str(d) in msg and 'third' in msg and '2 slots' in msg


# ---------------------------------------------------------------- loader integration
class FakeKube:
    def __init__(self, slot_dir: Path):
        self.dir, self.streams, self.held_during = slot_dir, 0, []

    def exec_stream_in(self, pod, argv, writer, *, timeout, container=None):
        writer(io.BytesIO())
        self.streams += 1
        self.held_during.append(sorted(p.name for p in self.dir.glob('slot-*.lock') if _is_locked(p)))
        return ExecOutput(0, b'', b'')

    def exec(self, pod, argv, *, stdin=None, timeout=120, container=None):
        if '.loading' in argv[-1]:          # loading starts (the slot is held)
            self.held_during.append(sorted(p.name for p in self.dir.glob('slot-*.lock') if _is_locked(p)))
            return ExecOutput(0, b'LOADING\n', b'')
        return ExecOutput(0, b'1\tm\nMARKED\n', b'')


def test_materials_load_holds_one_slot_per_load(slots, tmp_path, monkeypatch):
    d = slots(2)
    calls = []
    real = load_slots.load_slot

    class Counting(real):
        def __enter__(self):
            calls.append(('acquire', self.label))
            return super().__enter__()

        def __exit__(self, *exc):
            calls.append(('release', self.label))
            return super().__exit__(*exc)
    monkeypatch.setattr(load_slots, 'load_slot', Counting)
    src = tmp_path / 'src'
    (src / 'a').mkdir(parents=True)
    (src / 'a' / 'f.txt').write_text('x')
    (tmp_path / 'f.bin').write_bytes(b'y')
    mounts = [Mount('one', '/one', True, (Source('dir', src),)),
              Mount('two', '/two', True, (Source('dir', src / 'a'),))]
    kube, logged = FakeKube(d), []
    steps = materials.load(kube, 'pod-x', mounts, log=logged.append)
    assert calls == [('acquire', 'materials pod-x'), ('release', 'materials pod-x')]
    assert kube.streams == 2 and len(kube.held_during) == 3 and all(len(h) == 1 for h in kube.held_during)
    assert not any(_is_locked(p) for p in d.glob('slot-*.lock'))
    slot = [s for s in steps if s['kind'] == 'load_slot']
    assert len(slot) == 1 and set(slot[0]['load_slot']) == {'index', 'waited_sec', 'held_sec', 'allowance_sec',
                                                             'queue_ahead_at_arrival', 'queue_ahead_at_grant'}
    assert steps[0]['kind'] == 'load_slot_acquired' and steps[0]['load_slot']['held_sec'] is None
    assert steps[-1]['kind'] == 'marker' and logged == steps
    # failure in the transfer releases the slot
    calls.clear()
    kube.exec_stream_in = lambda *a, **k: ExecOutput(1, b'', b'nope')
    with pytest.raises(Exception, match='nope'):
        materials.load(kube, 'pod-y', mounts)
    assert calls == [('acquire', 'materials pod-y'), ('release', 'materials pod-y')]
    assert not any(_is_locked(p) for p in d.glob('slot-*.lock'))


def test_sim_upload_tree_threshold(slots, tmp_path, monkeypatch):
    d = slots(1)
    src = tmp_path / 'tree'
    src.mkdir()
    (src / 'f').write_bytes(b'z' * 10)
    sim = sim_pod.SimPod(FakeKube(d), 'sim', 'uid', tmp_path)
    assert 'load_slot' not in sim.upload_tree(src, '/x')
    assert sim.kube.held_during[-1] == []
    monkeypatch.setattr(load_slots, 'LARGE_TRANSFER_BYTES', 5)
    rec = sim.upload_tree(src, '/x')
    assert rec['load_slot']['index'] == 0 and sim.kube.held_during[-1] == ['slot-0.lock']
    assert 'load_slot' not in sim.upload_tree(src, '/x', slot=False)
