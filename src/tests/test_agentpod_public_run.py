"""Public agent-run path: pinned CLI bundles (build/verify), key handling (never in argv, files or logs),
the TEST ONLY stub CLI, --materials, Harbor in the controller's own interpreter (Docker), and the
evaluation + score record of ``run``. No Docker daemon, no download, no model."""
import asyncio
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
import types
from pathlib import Path

import pytest

from caesrbench.agentpod import cli_bundles, routes, run as run_mod, stub_agent
from caesrbench.agentpod.runner import INSTRUCTION_PATH

# built from parts so the source text never looks like a key to secret scanners; same value as a
# single literal, and the leak assertions below still look for the whole string
FAKE_KEY = '-'.join(('sk', 'FAKE', 'test', 'key', '0123456789abcdef', 'not', 'a', 'real', 'key'))


# ------------------------------------------------------------------ bundles
def _tgz(path: Path, members: dict, links: dict = None) -> dict:
    with tarfile.open(path, 'w:gz') as tf:
        for name, (data, mode) in members.items():
            ti = tarfile.TarInfo(name)
            ti.size, ti.mode = len(data), mode
            tf.addfile(ti, io.BytesIO(data))
        for name, target in (links or {}).items():
            ti = tarfile.TarInfo(name)
            ti.type, ti.linkname = tarfile.SYMTYPE, target
            tf.addfile(ti)
    sha, integrity, size = cli_bundles._hashes(path)
    return {'sha256': sha, 'npm_integrity': integrity, 'bytes': size}


def _pin(tmp: Path, members=None, links=None):
    members = members or {'package/tool': (b'#!/bin/sh\necho fake 1.0\n', 0o755),
                          'package/LICENSE': (b'licence text\n', 0o644)}
    tgz = tmp / 'tool-1.0.tgz'
    src = _tgz(tgz, members, links)
    files = {}
    for name, (data, mode) in members.items():
        rel = cli_bundles.place(name, [['package/tool', 'bin/tool'], ['package/', '']])
        files[rel] = {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data),
                      'mode': '0o755' if mode & 0o111 else '0o644'}
    pin = {'version': '1.0', 'bundle': 'x/cli/tool-1.0', 'entry': 'bin/tool',
           'source': {'kind': 'npm', 'package': 'tool', 'version': '1.0', 'tarball': 'https://registry.invalid/t.tgz',
                      'homepage': 'https://registry.invalid', **src},
           'layout': [['package/tool', 'bin/tool'], ['package/', '']], 'files': files}
    return pin, tgz


def test_bundle_build_verify_and_tamper(tmp_path):
    pin, tgz = _pin(tmp_path)
    root = tmp_path / 'root'
    dest = cli_bundles.build('tool', pin, root, tarball=tgz, log=lambda m: None)
    assert dest == root / 'x/cli/tool-1.0' and (dest / 'bin/tool').stat().st_mode & stat.S_IXUSR
    m = json.loads((dest / 'bundle.json').read_text())
    assert (m['schema'], m['name'], m['entry']) == (cli_bundles.BUNDLE_SCHEMA, 'tool', 'bin/tool')
    assert m['sources'][0]['npm_integrity'].startswith('sha512-')
    assert cli_bundles.verify_dir(dest, 'tool', pin)['ok']
    # deterministic: a second build of the same pin gives the same bundle.json bytes
    assert (dest / 'bundle.json').read_bytes() == cli_bundles.manifest_bytes(cli_bundles.manifest_for('tool', pin))
    assert cli_bundles.build('tool', pin, root, tarball=tgz, log=lambda m: None) == dest   # re-check only
    (dest / 'LICENSE').write_text('changed\n')
    bad = cli_bundles.verify_dir(dest, 'tool', pin)
    assert not bad['ok'] and 'LICENSE: sha256 mismatch' in bad['problems']
    (dest / 'LICENSE').write_text('licence text\n')
    (dest / 'extra').write_text('x')
    assert 'extra: not in the pin' in cli_bundles.verify_dir(dest, 'tool', pin)['problems']
    with pytest.raises(cli_bundles.BundleError, match='does not match the pin'):
        cli_bundles.build('tool', pin, root, tarball=tgz, log=lambda m: None)


def test_bundle_build_refusals(tmp_path):
    pin, tgz = _pin(tmp_path)
    wrong = dict(pin, source=dict(pin['source'], sha256='0' * 64))
    with pytest.raises(cli_bundles.BundleError, match='does not match the pin'):
        cli_bundles.build('tool', wrong, tmp_path / 'r1', tarball=tgz, log=lambda m: None)
    assert not (tmp_path / 'r1/x/cli/tool-1.0').exists()
    # a link member, or a member the pin does not list, is refused
    d = tmp_path / 'l'
    d.mkdir()
    pin2, tgz2 = _pin(d, links={'package/evil': '/etc/passwd'})
    with pytest.raises(cli_bundles.BundleError, match='not a regular file'):
        cli_bundles.build('tool', pin2, tmp_path / 'r2', tarball=tgz2, log=lambda m: None)
    d = tmp_path / 'u'
    d.mkdir()
    pin3, tgz3 = _pin(d)
    del pin3['files']['LICENSE']
    with pytest.raises(cli_bundles.BundleError, match='not in the pin'):
        cli_bundles.build('tool', pin3, tmp_path / 'r3', tarball=tgz3, log=lambda m: None)
    assert not (tmp_path / 'r3/x/cli/tool-1.0').exists()


def test_real_pins_match_routes():
    pins = cli_bundles.load_pins()
    assert {'claude', 'codex'} <= set(pins)
    for name, pin in pins.items():
        assert pin['bundle'] == routes.ROUTES[name].bundle
        assert pin['entry'] in pin['files'] and pin['files'][pin['entry']]['mode'] == '0o755'
        for src, _, _ in cli_bundles.pin_sources(pin):
            if src['kind'] == 'npm':
                assert src['tarball'].startswith('https://registry.npmjs.org/')
                assert src['npm_integrity'].startswith('sha512-')
            else:
                assert src['kind'] == 'archive' and src['checked_against'].startswith('https://')
            assert len(src['sha256']) == 64 and 0 < src['bytes'] < cli_bundles.MAX_TARBALL_BYTES
        assert all(cli_bundles._safe_rel(r) for r in pin['files'])
    assert pins['claude']['version'] == '2.1.322' and pins['codex']['version'] == '0.167.1'
    assert 'codex-path/rg' in pins['codex']['files']        # cli_adapters puts codex-path on PATH


def test_check_pinned_bundle(tmp_path, monkeypatch):
    monkeypatch.setenv('CAESRBENCH_AGENTPOD_BUNDLE_ROOT', str(tmp_path))
    with pytest.raises(ValueError, match='cli_bundles build --agent claude'):
        run_mod.check_pinned_bundle('claude')
    with pytest.raises(ValueError, match='cli_bundles build --agent gemini'):
        run_mod.check_pinned_bundle('gemini')
    with pytest.raises(ValueError, match='no pinned bundle'):
        run_mod.check_pinned_bundle('no-such-route')


# ------------------------------------------------------------------ keys
def test_key_from_env_and_file(tmp_path):
    env = {'MY_KEY': FAKE_KEY + '\n'}
    assert routes.key_from_env('MY_KEY', env) == FAKE_KEY and 'MY_KEY' not in env
    for bad in ({}, {'MY_KEY': ''}, {'MY_KEY': 'a\nb'}):
        with pytest.raises(routes.CredentialError) as e:
            routes.key_from_env('MY_KEY', dict(bad))
        assert 'a\nb' not in str(e.value)
    with pytest.raises(routes.CredentialError):
        routes.key_from_env('BAD NAME', {})
    f = tmp_path / 'key'
    f.write_text(FAKE_KEY + '\n')
    assert routes.key_from_file(f) == FAKE_KEY
    f.write_text(FAKE_KEY + '\nsecond\n')
    with pytest.raises(routes.CredentialError) as e:
        routes.key_from_file(f)
    assert FAKE_KEY not in str(e.value)


def test_real_route_with_caller_key_never_in_argv(tmp_path):
    pin = cli_bundles.load_pins()['claude']
    b = tmp_path / 'claude'
    (b / 'bin').mkdir(parents=True)
    (b / 'bundle.json').write_text(json.dumps(cli_bundles.manifest_for('claude', pin)))
    spec = routes.real_agent_spec('claude', bundle_dir=b, api_key=FAKE_KEY,
                                  credential_source='environment variable ANTHROPIC_API_KEY')
    assert spec.info['credential_source'] == 'environment variable ANTHROPIC_API_KEY (as ANTHROPIC_API_KEY)'
    spec.configure(spec, 'http://10.0.0.1:3128', {'PATH': '/usr/bin:/bin'})
    assert FAKE_KEY not in json.dumps(spec.argv) and FAKE_KEY not in json.dumps(spec.resume(1))
    assert FAKE_KEY not in json.dumps(spec.info, default=str)
    assert spec.env['ANTHROPIC_API_KEY'] == FAKE_KEY and spec.secret_values() == [FAKE_KEY]
    assert 'WebSearch,WebFetch' in spec.argv                 # web tools stay disabled


# ------------------------------------------------------------------ Harbor in the controller (Docker)
def test_harbor_python_docker_uses_own_interpreter(monkeypatch, tmp_path):
    monkeypatch.delenv('CAESRBENCH_AGENTPOD_HARBOR_PYTHON', raising=False)
    monkeypatch.setattr(routes, 'HARBOR_PYTHON', tmp_path / 'missing/python')
    monkeypatch.setattr(routes, 'HARBOR_PYTHON_FALLBACKS', ())
    monkeypatch.setattr(routes, '_harbor_importable', lambda: True)
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'docker')
    assert routes.harbor_python() == (Path(sys.executable), None)
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'kube')         # Kubernetes: unchanged order
    try:
        assert routes.harbor_python()[0] == tmp_path / 'missing/python'
    except ValueError:                                       # export without the Kubernetes backend
        pass
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'docker')
    monkeypatch.setattr(routes, '_harbor_importable', lambda: False)
    assert routes.harbor_python()[0] == tmp_path / 'missing/python'


# ------------------------------------------------------------------ stub agent
def _guest_bin(tmp: Path, submit_rc: int = 0, finish_rc: int = 0) -> Path:
    d = tmp / 'guestbin'
    d.mkdir()
    for name, rc, text in (('caesrbench-submit', submit_rc, 'ACCEPTED' if submit_rc == 0 else 'REJECTED: bad'),
                           ('caesrbench-time', 0, 'remaining 100 s'), ('caesrbench-finish', finish_rc, 'finish')):
        p = d / name
        p.write_text(f'#!/bin/sh\necho "{text}"\necho "$0" >> {tmp}/calls\nexit {rc}\n')
        p.chmod(0o755)
    return d


def test_stub_agent_program_invalid_mode(tmp_path, monkeypatch):
    bindir = _guest_bin(tmp_path, submit_rc=3, finish_rc=5)
    sub = tmp_path / 'submission'
    monkeypatch.setattr(stub_agent, 'SUBMISSION', str(sub))
    env = dict(os.environ, PATH=f'{bindir}:{os.environ["PATH"]}', STUB_API_KEY=FAKE_KEY)
    r = subprocess.run([sys.executable, '-B', stub_agent.__file__, 'run', '--mode', 'invalid', '--log-dir',
                        str(tmp_path / 'logs')], input='the instruction', capture_output=True, text=True, env=env,
                       cwd=tmp_path)
    assert r.returncode == 3                                   # finish refused -> the session restarts it
    calls = [Path(c).name for c in (tmp_path / 'calls').read_text().split()]
    assert calls == ['caesrbench-submit', 'caesrbench-time', 'caesrbench-finish']
    log = (tmp_path / 'logs' / stub_agent.LOG_NAME).read_text()
    assert FAKE_KEY not in log and FAKE_KEY not in r.stdout and '"key_present": true' in log
    assert 'REJECTED: bad' in log
    t = stub_agent.stub_trajectory(tmp_path / 'logs', tmp_path / 'trajectory.json', 'stub-invalid')
    assert t['final_metrics']['total_cost_usd'] == 0.0 and any(s.get('tool_calls') for s in t['steps'])
    v = subprocess.run([sys.executable, '-B', stub_agent.__file__, '--version'], capture_output=True, text=True)
    assert v.returncode == 0 and 'TEST ONLY' in v.stdout


def test_stub_agent_spec_same_interface_as_real_cli(tmp_path):
    spec = routes.stub_agent_spec(tmp_path, model='stub-example', api_key=FAKE_KEY, credential_source='env X')
    m = json.loads(spec.bundle_manifest.read_text())
    assert m['schema'] == cli_bundles.BUNDLE_SCHEMA and m['test_only'] is True and m['entry'] == 'bin/stub-agent'
    assert spec.bundle_dir == tmp_path / 'bundle/stub' and spec.version_argv[-1] == '--version'
    assert spec.allowed_hosts == [routes.STUB_HOST] and spec.after_session is not None
    spec.configure(spec, 'http://10.0.0.1:3128', {'PATH': '/usr/bin'})
    assert spec.argv[:4] == ['/bin/sh', '-c', routes.cli_adapters._FROM_FILE, 'wb-cli'] and INSTRUCTION_PATH in spec.argv
    assert FAKE_KEY not in json.dumps([spec.argv, spec.resume(1), spec.info], default=str)
    assert spec.secret_env == (stub_agent.KEY_ENV,) and spec.secret_values() == [FAKE_KEY]
    gen = routes.stub_agent_spec(tmp_path / 'g')
    assert gen.secret_values()[0].startswith('stub-fake-key-')
    with pytest.raises(ValueError):
        routes.stub_agent_spec(tmp_path / 'h', model='claude-opus-5-5')


# ------------------------------------------------------------------ --materials
def _materials(tmp: Path) -> Path:
    t = tmp / 'mat/tasks/D1.1'
    (t / 'tree').mkdir(parents=True)
    (tmp / 'mat/shared/cuda-seed/blender-4.5.3').mkdir(parents=True)
    (t / 'repack-record.json').write_text(json.dumps({'task': 'D1.1', 'harness_env': {
        'CAESRBENCH_AGENTPOD_C1_CACHE': '<task dir>/tree', 'CAESRBENCH_PUBLICATION_RECOVERY': '<task dir>/tree-rec'}}))
    return tmp / 'mat'


def test_materials_env_and_restart(tmp_path):
    root = _materials(tmp_path)
    env = run_mod.materials_env(root, 'D1.1')
    p = run_mod.ENV_PREFIX
    assert env == {p + 'AGENTPOD_C1_CACHE': str(root / 'tasks/D1.1/tree'),
                   p + 'AGENTPOD_CUDA_SEED': str(root / 'shared/cuda-seed/blender-4.5.3')}   # tree-rec absent
    calls, environ = [], {}
    run_mod.apply_materials(root, 'D1.1', ['--task', 'D1.1'], environ=environ,
                            execv=lambda exe, argv: calls.append(argv))
    assert environ == env and calls and calls[0][-2:] == ['--task', 'D1.1']
    calls.clear()
    run_mod.apply_materials(root, 'D1.1', [], environ=environ, execv=lambda exe, argv: calls.append(argv))
    assert calls == []                                       # all set: no second restart
    with pytest.raises(ValueError, match='already set'):
        run_mod.apply_materials(root, 'D1.1', [], environ={p + 'AGENTPOD_C1_CACHE': '/other'}, execv=None)
    with pytest.raises(ValueError, match='missing or unreadable'):
        run_mod.materials_env(root, 'D2.1')


# ------------------------------------------------------------------ run entry + score record
def _fake_dev(key_seen: list, final_ok: bool = True):
    async def fake_run_task(spec, agent, *, run_dir, **kw):
        agent.configure(agent, 'http://10.0.0.1:3128', {'PATH': '/usr/bin'})
        key_seen.extend(agent.secret_values())
        argv_text = json.dumps([agent.argv, agent.resume(1) if agent.resume else None])
        assert all(k not in argv_text for k in agent.secret_values())
        (run_dir / 'run.json').write_text('{}')
        sub = run_dir / 'submissions/01-explicit'
        sub.mkdir(parents=True)
        (sub / 'a.txt').write_text('answer')
        # a leaked key in the evidence must be found and redacted by the scan
        (run_dir / 'agent_logs').mkdir()
        (run_dir / 'agent_logs/leak.txt').write_text('oops ' + agent.secret_values()[0])
        (run_dir / 'result.json').write_text(json.dumps({
            'final': {'n': 1, 'source': 'explicit'} if final_ok else None,
            'submission': {'valid': final_ok, 'path': 'submissions/01-explicit'},
            'submissions': [{'n': 1, 'accepted': final_ok}], 'ended_by': 'finish', 'exit_reason': 'finish'}))
        from caesrbench.agentpod.trace import scan_and_redact
        scan = scan_and_redact(run_dir, agent.secret_values())
        return {'ok': not scan['hits'], 'cleanup_all_gone': True, 'agent': agent.name, 'seconds': kw['seconds'],
                'agent_info': agent.info, 'key_scan_run_dir': scan}
    return fake_run_task


def test_run_entry_stub_key_env_docker(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'docker')
    monkeypatch.setenv('STUB_TEST_KEY', FAKE_KEY)
    seen, evals = [], []

    async def fake_eval(task, sub, eval_dir, order_id):
        evals.append((task, Path(sub).name, order_id))
        eval_dir.mkdir()
        (eval_dir / 'run.json').write_text('{"score": 12.5}')
        return {'ok': True, 'cleanup_all_gone': True, 'status': 'evaluated', 'score': 12.5}
    import caesrbench.agentpod.evaluate as ev_mod
    monkeypatch.setattr(ev_mod, 'evaluate_task', fake_eval)
    monkeypatch.setattr(run_mod, 'run_task', _fake_dev(seen))
    monkeypatch.setattr(run_mod, 'get_task', lambda t: types.SimpleNamespace(dev_seconds=3600))
    rd = tmp_path / 'r'
    rc = run_mod.main(['--task', 'D1.1', '--agent', 'stub', '--api-key-env', 'STUB_TEST_KEY',
                       '--budget', '900', '--run-dir', str(rd)])
    assert 'STUB_TEST_KEY' not in os.environ and seen == [FAKE_KEY]
    assert rc == 1                                          # the planted leak fails the run ...
    out = capsys.readouterr()
    assert FAKE_KEY not in out.out + out.err
    for p in rd.rglob('*'):                                 # ... and is redacted everywhere
        if p.is_file():
            assert FAKE_KEY.encode() not in p.read_bytes(), p
    score = json.loads((rd / 'score.json').read_text())
    assert score['status'] == 'development_failed' and score['budget_override'] is True and evals == []


def test_run_entry_evaluates_final_accepted_submission(tmp_path, monkeypatch):
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'docker')
    evals = []

    async def fake_eval(task, sub, eval_dir, order_id):
        evals.append((task, Path(sub).name, order_id))
        eval_dir.mkdir()
        return {'ok': True, 'cleanup_all_gone': True, 'status': 'evaluated', 'score': 12.5}

    def no_leak(seen):
        inner = _fake_dev(seen)

        async def f(spec, agent, *, run_dir, **kw):
            out = await inner(spec, agent, run_dir=run_dir, **kw)
            return dict(out, ok=True)
        return f
    import caesrbench.agentpod.evaluate as ev_mod
    monkeypatch.setattr(ev_mod, 'evaluate_task', fake_eval)
    monkeypatch.setattr(run_mod, 'run_task', no_leak([]))
    monkeypatch.setattr(run_mod, 'get_task', lambda t: types.SimpleNamespace(dev_seconds=3600))
    rd = tmp_path / 'r'
    assert run_mod.main(['--task', 'D1.1', '--agent', 'stub', '--model', 'stub-example', '--run-dir', str(rd)]) == 0
    score = json.loads((rd / 'score.json').read_text())
    assert (score['status'], score['score'], score['test_only']) == ('scored', 12.5, True)
    assert evals == [('D1.1', '01-explicit', 'agentpod-e')] and score['budget_override'] is False
    # no accepted submission: no evaluation, score 0
    rd2 = tmp_path / 'r2'

    def rejected(seen):
        inner = _fake_dev(seen, final_ok=False)

        async def f(spec, agent, *, run_dir, **kw):
            return dict(await inner(spec, agent, run_dir=run_dir, **kw), ok=True)
        return f
    monkeypatch.setattr(run_mod, 'run_task', rejected([]))
    assert run_mod.main(['--task', 'D1.1', '--agent', 'stub', '--run-dir', str(rd2)]) == 0
    s2 = json.loads((rd2 / 'score.json').read_text())
    assert (s2['status'], s2['score']) == ('no_accepted_submission', 0.0) and len(evals) == 1


def test_run_entry_refusals(tmp_path, monkeypatch):
    monkeypatch.setenv('CAESRBENCH_BACKEND', 'docker')
    monkeypatch.setenv('CAESRBENCH_AGENTPOD_BUNDLE_ROOT', str(tmp_path / 'nobundles'))
    monkeypatch.setattr(run_mod, 'get_task', lambda t: types.SimpleNamespace(dev_seconds=3600))
    monkeypatch.setattr(run_mod, 'run_task', None)            # never reached
    for argv in (['--agent', 'stub', '--model', 'claude-opus-5-5'], ['--agent', 'stub', '--model-slug', 'kimi-k3'],
                 ['--agent', 'claude', '--api-key-env', 'A', '--api-key-file', 'f']):
        with pytest.raises(SystemExit):
            run_mod.main(['--task', 'D1.1', '--run-dir', str(tmp_path / 'r'), *argv])
    monkeypatch.setenv('K', FAKE_KEY)
    assert run_mod.main(['--task', 'D1.1', '--agent', 'claude', '--api-key-env', 'K',
                         '--run-dir', str(tmp_path / 'r')]) == 2      # bundle not built: stopped before Pods
    assert not (tmp_path / 'r').exists()
