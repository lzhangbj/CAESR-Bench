"""A failed Blender worker cannot survive or supply frames to a recovery call."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from caesrbench.tasks.d8_3_deadstick import rendering


def fake_blender(monkeypatch, programs):
    spawn = subprocess.Popen
    processes = []
    directories = []
    monkeypatch.setattr(rendering, 'blender_executable', lambda *args: sys.executable)

    def launch(argv, **kwargs):
        directories.append(Path(argv[-1]))
        process = spawn([sys.executable, '-u', '-c', programs[len(processes)], argv[-1]], **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(rendering.subprocess, 'Popen', launch)
    return processes, directories


def test_timeout_stops_worker_and_recovery_uses_a_new_worker(monkeypatch):
    stalled = "import sys,time;print('D83_READY',flush=True);sys.stdin.readline();print('RENDER_STALLED',flush=True);time.sleep(30)"
    good = """
import sys,json,pathlib
from PIL import Image
print('D83_READY',flush=True)
for line in sys.stdin:
    request=json.loads(line)
    for name in request['cameras']:
        Image.new('RGB',(2,2),(17,34,51)).save(pathlib.Path(sys.argv[1])/(name+'.bmp'))
    print('D83_DONE '+request['request_id'],flush=True)
"""
    processes, directories = fake_blender(monkeypatch, [stalled, good])
    renderer = rendering.Renderer(response_timeout=1)
    try:
        with pytest.raises(RuntimeError, match='D83_DONE.*worker stopped.*RENDER_STALLED'):
            renderer.render({}, ['forward'])
        assert processes[0].poll() is not None
        # A stale completion from the failed request must not satisfy the next one.
        renderer.messages.put('D83_DONE')
        frame = renderer.render({}, ['forward'])['forward']
        assert len(processes) == 2
        assert frame.shape == (2, 2, 3)
        assert frame[0, 0].tolist() == [17, 34, 51]
    finally:
        renderer.close()
        renderer.close()
    assert all(p.poll() is not None for p in processes)
    assert all(not p.exists() for p in directories)


def test_startup_timeout_cleans_process_and_temporary_directory(monkeypatch):
    processes, directories = fake_blender(monkeypatch, ['import time;time.sleep(30)'])
    with pytest.raises(RuntimeError, match='D83_READY.*worker stopped'):
        rendering.Renderer(response_timeout=.1)
    assert processes[0].poll() is not None
    assert not directories[0].exists()
