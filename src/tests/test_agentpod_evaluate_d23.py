"""Model-free tests for the agentpod D2.3 evaluation helpers."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from caesrbench.agentpod import evaluate_d23 as ev

JUDGE = b'''import json,sys
from pathlib import Path
sys.path.insert(0,"/stage/runtime")
submission=Path("/stage/submission")
contract=Path("/public/scene_contract.json")
root=Path("/work/case")
(root/"public").symlink_to("/public",target_is_directory=True)
(root/"private").symlink_to("/stage/private",target_is_directory=True)
output=Path("/work/results/report.json")
'''


def test_rewrite_paths_exact_once(tmp_path):
    mapping = dict(zip(ev.JUDGE_LITERALS, [f'/h/{i}' for i in range(7)]))
    out = ev.rewrite_paths(JUDGE, mapping).decode()
    for literal in ev.JUDGE_LITERALS:
        assert literal not in out
    assert '"/h/3"' in out and '"/h/6"' in out
    with pytest.raises(ValueError):
        ev.rewrite_paths(JUDGE + b'x="/stage/private"\n', mapping)
    with pytest.raises(ValueError):
        ev.rewrite_paths(JUDGE.replace(b'"/work/case"', b'"/work/c"'), mapping)


def test_worker_literal(tmp_path):
    src = tmp_path / 'r.py'
    src.write_text("X=1\nWORKER = '''import bpy\nprint(1)\n'''\n")
    assert ev.worker_literal(src) == b'import bpy\nprint(1)\n'


def test_copy_tree_bounded(tmp_path):
    src = tmp_path / 's'
    (src / 'a').mkdir(parents=True)
    (src / 'a/x.json').write_text('{}')
    files = ev.copy_tree_bounded(src, tmp_path / 'd', 100)
    assert set(files) == {'a/x.json'}
    os.symlink('/etc/passwd', src / 'link')
    with pytest.raises(ValueError):
        ev.copy_tree_bounded(src, tmp_path / 'd2', 100)
    os.unlink(src / 'link')
    (src / 'big').write_bytes(b'0' * 200)
    with pytest.raises(ValueError):
        ev.copy_tree_bounded(src, tmp_path / 'd3', 100)


def test_check_render_outputs(tmp_path):
    (tmp_path / '0.png').write_bytes(ev.PNG_MAGIC + b'x')
    (tmp_path / 'receipt.json').write_text('{"device": "CUDA"}')
    (tmp_path / 'render.log').write_text('ok')
    assert set(ev.check_render_outputs(tmp_path, 1)) == {'0.png', 'receipt.json', 'render.log'}
    (tmp_path / '1.png').write_bytes(b'#!/bin/sh\n')
    with pytest.raises(ValueError):          # not expected for one job
        ev.check_render_outputs(tmp_path, 1)
    with pytest.raises(ValueError):          # expected name, not a PNG
        ev.check_render_outputs(tmp_path, 2)
    (tmp_path / '1.png').unlink()
    (tmp_path / 'extra.sh').write_text('x')
    with pytest.raises(ValueError):
        ev.check_render_outputs(tmp_path, 1)


def test_compare_reports():
    old = {'overall_score': 13.9, 'a': {'b': [1.0, 2.0], 's': 'x'}, 'gone': 1}
    new = {'overall_score': 13.9, 'a': {'b': [1.0, 2.5], 's': 'y'}, 'new': 2}
    diffs = {d['path']: d for d in ev.compare_reports(old, new)}
    assert set(diffs) == {'a.b[1]', 'a.s', 'gone', 'new'}
    assert diffs['a.b[1]']['abs'] == 0.5
    assert ev.compare_reports(old, json.loads(json.dumps(old))) == []


class _LocalEnv:
    """Stands in for AgentPodEnvironment: 'Pod' paths are local paths."""

    async def put_file_bytes(self, path, data, mode=0o644):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(data)

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        p = subprocess.run(['bash', '-c', command], env={**os.environ, **(env or {})},
                           capture_output=True, text=True, timeout=60)
        return SimpleNamespace(stdout=p.stdout, stderr=p.stderr, return_code=p.returncode)

    async def download_dir(self, source, target):
        shutil.copytree(source, target)
        return {}


FAKE_BLENDER = r'''#!/usr/bin/env python3
import json, sys
from pathlib import Path
a = sys.argv[sys.argv.index('--') + 1:]
jobs = json.loads(Path(a[0]).read_text())
assert sys.argv[sys.argv.index('--python') + 1] == 'worker.py'
for j in jobs['jobs']:
    Path(j['output']).write_bytes(b'\x89PNG\r\n\x1a\n' + j['camera'].encode())
Path(a[2]).write_text(json.dumps({'device': 'CUDA', 'jobs': len(jobs['jobs']), 'root': a[1]}))
print('rendered', len(jobs['jobs']))
'''


def test_render_bridge_end_to_end(tmp_path):
    blender = tmp_path / 'fake_blender'
    blender.write_text(FAKE_BLENDER)
    blender.chmod(0o755)
    (tmp_path / 'run').mkdir()
    ph = ev.Phases(tmp_path / 'run')
    bridge = ev.RenderBridge(_LocalEnv(), tmp_path / 'spool', b'WORKER', ph, pod_root=str(tmp_path / 'pod'),
                             blender=str(blender), pod_renderer='/opt/r')
    shim = bridge.shim()
    host = tmp_path / 'host'
    host.mkdir()
    (host / 'worker.py').write_bytes(b'WORKER')
    (host / 'jobs.json').write_text(json.dumps({'jobs': [
        {'output': str(host / f'{i}.png'), 'camera': f'c{i}'} for i in range(2)]}))
    argv = [str(shim), '--background', '--factory-startup', '--disable-autoexec', '--python-exit-code', '1',
            '--python', str(host / 'worker.py'), '--', str(host / 'jobs.json'), '/pkg', str(host / 'receipt.json')]

    async def go():
        proc = await asyncio.create_subprocess_exec(
            *argv, env={**os.environ, 'WB_RENDER_SPOOL': str(bridge.spool), 'OMP_NUM_THREADS': '2'},
            stdout=asyncio.subprocess.PIPE)
        serve = asyncio.create_task(bridge.serve(proc))
        out, _ = await proc.communicate()
        await serve
        return proc.returncode, out
    rc, out = asyncio.run(asyncio.wait_for(go(), 60))
    assert rc == 0, out
    assert b'rendered 2' in out
    assert (host / '1.png').read_bytes().endswith(b'c1')
    assert json.loads((host / 'receipt.json').read_text())['root'] == '/opt/r'
    assert not (tmp_path / 'pod' / bridge.records[0]['id']).exists()   # cleaned in the "Pod"
    assert bridge.records[0]['rc'] == 0 and bridge.records[0]['jobs'] == 2

    # A worker that differs from the package constant is refused; the judge sees a failure.
    (host / 'worker.py').write_bytes(b'OTHER')
    (host / 'receipt.json').unlink()
    rc, out = asyncio.run(asyncio.wait_for(go(), 60))
    assert rc == 97 and b'differs' in out and not (host / 'receipt.json').exists()


def test_shim_rejects_other_invocations(tmp_path):
    bridge = ev.RenderBridge(None, tmp_path / 'spool', b'', None)
    p = subprocess.run([sys.executable, str(bridge.shim()), '--python', 'x.py'],
                       env={**os.environ, 'WB_RENDER_SPOOL': str(bridge.spool)}, capture_output=True)
    assert p.returncode == 2


def _png(width=2, height=2):
    import struct
    import zlib

    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body))
    raw = b''.join(b'\x00' + b'\x00\x00\x00' * width for _ in range(height))
    return (ev.PNG_MAGIC + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def test_check_png(tmp_path):
    p = tmp_path / 'a.png'
    p.write_bytes(_png())
    assert ev.check_png(p) == {'width': 2, 'height': 2}
    bad = bytearray(_png())
    bad[-20] ^= 1                                   # corrupt IDAT -> CRC mismatch
    p.write_bytes(bytes(bad))
    with pytest.raises(ValueError):
        ev.check_png(p)
    p.write_bytes(_png(width=10000))
    with pytest.raises(ValueError):
        ev.check_png(p)


def test_prevalidate_opaque_types_and_exec_bits(tmp_path, monkeypatch):
    import caesrbench.runtime.d2_reconstruction_submission as v
    monkeypatch.setattr(v, 'inspect_package', lambda root, task: {'files': {'x': 'y'}})
    (tmp_path / 'reconstruction.json').write_text('{}')
    (tmp_path / 't.png').write_bytes(_png())
    assert ev.prevalidate_submission(tmp_path)['files']['t.png']['width'] == 2
    (tmp_path / 'r.json').write_text('{')
    with pytest.raises(ValueError):
        ev.prevalidate_submission(tmp_path)
    (tmp_path / 'r.json').unlink()
    (tmp_path / 'run.sh').write_text('echo')            # other types: accepted as opaque data
    (tmp_path / 'run.sh').chmod(0o755)
    (tmp_path / 'reconstruction.json').chmod(0o755)
    out = ev.prevalidate_submission(tmp_path)
    assert out['opaque'] == {'run.sh': 4}
    assert out['files']['run.sh'] == {'bytes': 4}
    for name in ('run.sh', 'reconstruction.json'):       # exec bits stripped, not rejected
        assert (tmp_path / name).stat().st_mode & 0o777 == 0o644
    (tmp_path / 'big.bin').write_bytes(b'')
    monkeypatch.setattr(ev, 'FILE_MAX_BYTES', 3)
    with pytest.raises(ValueError):                     # size bound still applies to opaque files
        ev.prevalidate_submission(tmp_path)
    (tmp_path / 'link.json').symlink_to(tmp_path / 'reconstruction.json')
    monkeypatch.setattr(ev, 'FILE_MAX_BYTES', 512 << 20)
    with pytest.raises(ValueError):
        ev.prevalidate_submission(tmp_path)


def test_check_report_bounds(tmp_path):
    p = tmp_path / 'report.json'
    p.write_text('{"task_id": "D2.3", "overall_score": NaN}')
    with pytest.raises(ValueError):
        ev.check_report(p)
    p.write_text('{"task_id": "D2.4", "overall_score": 1}')
    with pytest.raises(ValueError):
        ev.check_report(p)
    p.write_text('{"task_id": "D2.3", "overall_score": 101}')
    with pytest.raises(ValueError):
        ev.check_report(p)
