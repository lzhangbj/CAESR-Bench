"""Model-free tests for the ordinary C2 evaluator; no cluster needed."""
import hashlib
import json
import os
from pathlib import Path

import pytest

from caesrbench.agentpod import evaluate_c2 as e
from caesrbench.agentpod import materials as mat
from caesrbench.agentpod import podspec
from caesrbench.agentpod import runtime_layout as rl


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _row(case, stage, files, special):
    inputs = [{'path': p, 'sha256': _sha(b)} for p, (_, b) in files.items()]
    plan = [{'source': 'static', 'path': p, 'guest_path': gp, 'name': f's{i}', 'stage_id': None,
             'allow_missing_on_candidate_failure': False} for i, (p, (gp, _)) in enumerate(files.items())]
    plan.append(special)
    return {'case_id': case, 'stage_id': stage, 'argv': ['python3', '/package/x.py'], 'inputs': inputs,
            'expected_outputs': ['out.npz'], 'data_plan': {'inputs': plan, 'configs': [], 'output_root': '/work/output'}}


ACC = {'source': 'accepted', 'path': '', 'guest_path': '/work/submission', 'name': 'submission', 'stage_id': None,
       'allow_missing_on_candidate_failure': False}
UP = {'source': 'stage', 'path': '', 'guest_path': '/upstream', 'name': 'capture', 'stage_id': 'execution',
      'allow_missing_on_candidate_failure': True}


def _files(case):
    return {'pub/T/TASK.md': ('/public/TASK.md', b'task'),
            f'rel/private/controls/{case}.json': (f'/package/rel/private/controls/{case}.json', b'{"c": 1}'),
            'src/x.py': ('/package/src/x.py', b'print(1)')}


def test_plan_rows_and_order():
    inv = {'schema': e.INVOCATIONS_SCHEMA, 'rows': [
        _row(c, s, _files(c), ACC if s == 'execution' else UP) for c in ('B', 'A') for s in ('execution', 'judge')]}
    assert e.corpus_order({'case_ids': ['B', 'A']}, inv) == ['B', 'A']
    rows = e.plan_rows(inv, ['A'])
    assert set(rows['A']) == {'execution', 'judge'}
    with pytest.raises(ValueError):
        e.plan_rows(inv, ['C'])
    with pytest.raises(ValueError):
        e.corpus_order({'case_ids': ['A']}, inv)
    with pytest.raises(ValueError):
        e.plan_rows({'schema': 'other', 'rows': []}, [])


def test_static_groups_and_special_inputs():
    row = _row('A', 'execution', _files('A'), ACC)
    g = e.static_groups(row)
    assert set(g) == {'/public', '/package'}
    assert g['/package']['rel/private/controls/A.json'][0] == 'rel/private/controls/A.json'
    assert e.special_inputs(row) == {'accepted': '/work/submission'}
    assert e.special_inputs(_row('A', 'judge', _files('A'), UP)) == {'stage': ('/upstream', 'execution', True)}
    bad = _row('A', 'execution', {'x': ('/work/x', b'1')}, ACC)
    with pytest.raises(ValueError):
        e.static_groups(bad)
    bad = _row('A', 'execution', {'x': ('/package/../etc/x', b'1')}, ACC)
    with pytest.raises(ValueError):
        e.static_groups(bad)
    missing = _row('A', 'execution', _files('A'), ACC)
    missing['inputs'] = missing['inputs'][:1]
    with pytest.raises(ValueError):
        e.static_groups(missing)


def test_stage_static_verifies_and_dedups(tmp_path):
    pkg = tmp_path / 'pkg'
    files = _files('A')
    for p, (_, b) in files.items():
        (pkg / p).parent.mkdir(parents=True, exist_ok=True)
        (pkg / p).write_bytes(b)
    g = e.static_groups(_row('A', 'execution', files, ACC))
    out = e.stage_static(g, pkg, tmp_path / 'store', tmp_path / 'x')
    assert out['/package']['files'] == 2
    assert (tmp_path / 'x/package/rel/private/controls/A.json').read_bytes() == b'{"c": 1}'
    assert (tmp_path / 'x/public/TASK.md').stat().st_ino == (tmp_path / 'store' / _sha(b'task')).stat().st_ino
    e.stage_static(g, pkg, tmp_path / 'store', tmp_path / 'y')          # reuses the store
    (pkg / 'src/x.py').write_bytes(b'changed')
    (tmp_path / 'store' / _sha(b'print(1)')).chmod(0o644)
    (tmp_path / 'store' / _sha(b'print(1)')).unlink()
    with pytest.raises(ValueError, match='differs'):
        e.stage_static(g, pkg, tmp_path / 'store', tmp_path / 'z')
    os.symlink(pkg / 'pub/T/TASK.md', pkg / 'link')
    g2 = {'/public': {'L': ('link', _sha(b'task'))}}
    with pytest.raises(ValueError, match='regular'):
        e.stage_static(g2, pkg, tmp_path / 'store', tmp_path / 'w')


def test_resolve_template():
    t = {'type': 'object', 'value': {
        'case_id': {'type': 'literal', 'value': 'A'},
        'inv': {'type': 'receipt_value', 'source': 'accepted', 'key': ['inventory_sha256'], 'stage_id': None},
        'st': {'type': 'receipt_value', 'source': 'stage', 'key': ['status'], 'stage_id': 'execution'}}}
    got = e.resolve_template(t, {'inventory_sha256': 'abc'}, {'execution': {'status': 'candidate_failed'}})
    assert got == {'case_id': 'A', 'inv': 'abc', 'st': 'candidate_failed'}
    with pytest.raises(ValueError):
        e.resolve_template({'type': 'eval'}, {}, {})


def test_launcher_matches_old_installer_except_path(tmp_path):
    root = tmp_path / 'rootfs'
    (root / 'opt/python/lib/python3.12/site-packages/nvidia/cublas/lib').mkdir(parents=True)
    script = e.launcher_script('D6.4', root, 16)
    assert 'export PYTHONPATH=/public:/opt/share:/opt/vendor\n' in script
    assert 'export LD_LIBRARY_PATH=/opt/share/lib:/opt/python/lib/python3.12/site-packages/nvidia/cublas/lib:' \
           '/opt/lib:/lib/x86_64-linux-gnu:/usr/lib/x86_64-linux-gnu\n' in script
    assert f'export PATH=/public:{e.RUNTIME_BIN}:/usr/bin:/bin:/opt/python/bin:/opt/cuda/bin\n' in script
    assert 'OMP_NUM_THREADS=1' in script and script.endswith('exec "$@"\n')
    other = e.launcher_script('D6.1', root, 16)                 # non-D6.3/D6.4 tasks: stage cores
    assert 'OMP_NUM_THREADS=16' in other and '/opt/share' not in other


def test_command_line_shape():
    cmd = e.command_line(['python3', '/package/a b.py', '--x', "it's"], file_kib=1024, output_root='/work/output')
    assert cmd.startswith('[ -n "${BASH_VERSION:-}" ] || exit 90; ulimit -n 1024 && ulimit -c 0 && ulimit -f 1024')
    assert "mkdir /work/output || exit 92; cd /work || exit 93; exec env -i PATH=/work/venv/bin:/usr/bin HOME=/work" in cmd
    assert cmd.endswith(f"{e.RUNTIME_BIN}/ordinary-exec python3 '/package/a b.py' --x 'it'\"'\"'s'")
    assert 'mkdir' not in e.command_line(['x'], file_kib=1, output_root=None)


def test_capture_verdict():
    names = ['out.npz', 'sub/r.json']
    ok, reason, sizes = e.judge_capture_verdict(
        'STAT out.npz regular file|1|10\nSTAT sub/r.json regular empty file|1|0\n', names)
    assert ok and sizes == {'out.npz': 10, 'sub/r.json': 0}
    assert e.judge_capture_verdict('STAT out.npz regular file|2|10\nSTAT sub/r.json regular file|1|1', names)[1] \
        == 'Nonregular capture'
    assert e.judge_capture_verdict('LINKED out.npz\n', names)[1] == 'linked capture out.npz'
    assert e.judge_capture_verdict('MISSING out.npz\n', names)[0] is False
    assert e.judge_capture_verdict('', names)[1].startswith('no check result')
    assert e.judge_capture_verdict('STAT out.npz directory|2|4096\nSTAT sub/r.json regular file|1|1', names)[0] is False


def test_capture_check_script_locally(tmp_path):
    import subprocess
    root = tmp_path / 'out'
    root.mkdir()
    (root / 'a.npz').write_bytes(b'x' * 5)
    os.symlink(root / 'a.npz', root / 'b.npz')
    (root / 'd').mkdir()
    os.link(root / 'a.npz', root / 'h.npz')
    cmd = e.capture_check_command(str(root), ['a.npz', 'b.npz', 'c.npz', 'd'])
    out = subprocess.run(['sh', '-c', cmd], capture_output=True, text=True, check=True).stdout
    ok, reason, _ = e.judge_capture_verdict(out, ['a.npz'])
    assert not ok and reason == 'Nonregular capture'           # hard link count 2
    (root / 'h.npz').unlink()
    out = subprocess.run(['sh', '-c', cmd], capture_output=True, text=True, check=True).stdout
    assert e.judge_capture_verdict(out, ['a.npz']) == (True, '', {'a.npz': 5})
    assert e.judge_capture_verdict(out, ['b.npz'])[1] == 'linked capture b.npz'
    assert e.judge_capture_verdict(out, ['c.npz'])[1] == 'missing capture c.npz'
    assert e.judge_capture_verdict(out, ['d'])[1] == 'Nonregular capture'


def test_check_report_bytes(tmp_path):
    p = tmp_path / 'r.json'
    p.write_text(json.dumps({'task_id': 'D6.4', 'case': 'A', 'score': 1.5}))
    assert e.check_report_bytes(p, 'D6.4', 'A')['score'] == 1.5
    with pytest.raises(ValueError, match='identity'):
        e.check_report_bytes(p, 'D6.4', 'B')
    p.write_text('{"task_id": "D6.4", "case": "A", "score": NaN}')
    with pytest.raises(ValueError, match='non-finite'):
        e.check_report_bytes(p, 'D6.4', 'A')
    p.write_text('[1]')
    with pytest.raises(ValueError):
        e.check_report_bytes(p, 'D6.4', 'A')
    p.write_text(json.dumps({'task_id': 'D6.4', 'case': 'A', 'pad': 'x' * 100}))
    with pytest.raises(ValueError, match='large'):
        e.check_report_bytes(p, 'D6.4', 'A', max_bytes=50)


def test_decode_d6_uses_existing_consumer():
    row = {'task_id': 'D6.4', 'case': 'A', 'metric_version': 'c2-observable-v1:D6.4', 'valid': True,
           **{f'score_tail_{t}': 40.0 + t / 10 for t in (10, 25, 50, 100)}}
    got = e.decode_d6('D6.4', 'A', row, 'completed', [])
    assert got['status'] == 'evaluated' and got['scores']['tail_25']['value'] == 42.5
    failed = e.decode_d6('D6.4', 'A', row, 'candidate_failed', [])
    assert failed['status'] == 'task_failed' and failed['scores']['tail_25']['value'] == 0.0


def test_prevalidate(tmp_path):
    pkg = tmp_path / 'pkg'
    (pkg / 'chk').mkdir(parents=True)
    (pkg / 'chk/submission.py').write_text(
        'def check(root, **policy):\n    import json\n'
        '    return {"command": json.loads((root/"submission.json").read_text())["command"], "files": {}, "bytes": 1}\n')
    (pkg / 'contract.json').write_text(json.dumps({'submission': {'check_policy': {'kind': 'command'}}}))
    acc = tmp_path / 'accepted'
    (acc / 'artifact').mkdir(parents=True)
    body = json.dumps({'command': ['python3', '/work/submission/main.py']}).encode()
    (acc / 'artifact/submission.json').write_bytes(body)
    (acc / 'acceptance.json').write_text(json.dumps({
        'limits': {'max_bytes': 1 << 20}, 'files': [{'path': 'submission.json', 'sha256': _sha(body)}],
        'entry_metadata': {'submission.json': {'kind': 'file', 'executable_bits': 0}}}))
    ep = {'contract': 'contract.json', 'package_check': 'chk/submission.py'}
    got = e.prevalidate(acc, tmp_path / 'copy', pkg, ep)
    assert got['package_check']['command'] == ['python3', '/work/submission/main.py']
    (acc / 'artifact/extra').write_text('x')
    with pytest.raises(ValueError, match='differs'):
        e.prevalidate(acc, tmp_path / 'copy2', pkg, ep)
    (acc / 'artifact/extra').unlink()
    os.symlink('/etc/passwd', acc / 'artifact/l')
    with pytest.raises(ValueError):
        e.prevalidate(acc, tmp_path / 'copy3', pkg, ep)


def test_verify_runtime(tmp_path):
    root = tmp_path / 'rt'
    (root / 'rootfs/opt/lib').mkdir(parents=True)
    f = root / 'rootfs/opt/lib/libx.so'
    f.write_bytes(b'elf')
    f.chmod(0o755)
    m = {'files': {'rootfs/opt/lib/libx.so': {'sha256': _sha(b'elf'), 'bytes': 3, 'mode': 0o755}}}
    (root / 'runtime_manifest.json').write_text(json.dumps(m))
    sha = _sha((root / 'runtime_manifest.json').read_bytes())
    assert e.verify_runtime(root, sha, ['rootfs/opt/lib']) == {'rootfs/opt/lib': {'files': 1, 'bytes': 3}}
    with pytest.raises(ValueError, match='identity'):
        e.verify_runtime(root, '0' * 64, ['rootfs/opt/lib'])
    (root / 'rootfs/opt/lib/extra').write_text('x')
    with pytest.raises(ValueError, match='drift'):
        e.verify_runtime(root, sha, ['rootfs/opt/lib'])


def test_d64_task_data_and_pod_spec_pass_safety_check():
    t = e.TASKS['D6.4']
    assert {m[1] for m in t.runtime_mounts['execution']} == {'/opt/python', '/opt/lib', '/opt/share'}
    assert ('vendor', '/opt/vendor', 'controller') in t.runtime_mounts['judge']
    assert all(m[0] != 'vendor' for m in t.runtime_mounts['execution'])     # no scorer tree in execution
    assert t.judge_gpu == 0
    mounts = [rl.Mount(n, tgt, True, (rl.Source('dir', Path('/x')),)) for n, tgt, _ in t.runtime_mounts['execution']]
    mounts += [rl.Mount('rtbin', e.RUNTIME_BIN, True, (rl.Source('dir', Path('/x')),)),
               rl.Mount('public', '/public', True, (rl.Source('dir', Path('/x')),)),
               rl.Mount('package', '/package', True, (rl.Source('dir', Path('/x')),)),
               rl.Mount('submission', '/work/submission', True, (rl.Source('dir', Path('/x')),))]
    spec = podspec.build_agent_pod(name='wb-ap-s4c-abc123-0x', order_id='s4c', egress=[],
                                   materials=mat.pod_materials(mounts, '10Gi'), cpu='16', memory='32768Mi',
                                   workspace_size='65536Mi', memory_mounts={'/dev/shm': e.GUEST_SHM_MIB}, env={})
    assert podspec.check_agent_pod(spec) == []
    agent = spec['spec']['containers'][0]
    assert all(m.get('readOnly') for m in agent['volumeMounts'] if m['name'] == podspec.MATERIALS_VOLUME)
    assert 'nvidia.com/gpu' not in agent['resources']['limits']


def test_gi():
    assert e._gi(0) == '2Gi'
    assert e._gi(6 << 30) == '8Gi'
