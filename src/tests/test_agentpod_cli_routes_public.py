"""Every agent route has a pinned bundle builder; multi-source pins; launch refusals before any container."""
from __future__ import annotations

import hashlib
import io
import json
import stat
import tarfile
from pathlib import Path

import pytest

from caesrbench.agentpod import cli_adapters, cli_bundles, routes

LAUNCHER = '#!/bin/sh\nexec "$(dirname -- "$0")/../node/bin/node" "$@"\n'


def _tar(path: Path, mode: str, members: dict, links: dict | None = None) -> dict:
    with tarfile.open(path, mode) as tf:
        for name, (data, m) in members.items():
            ti = tarfile.TarInfo(name)
            ti.size, ti.mode = len(data), m
            tf.addfile(ti, io.BytesIO(data))
        for name, target in (links or {}).items():
            ti = tarfile.TarInfo(name)
            ti.type, ti.linkname = tarfile.SYMTYPE, target
            tf.addfile(ti)
    sha, integrity, size = cli_bundles._hashes(path)
    return {'sha256': sha, 'npm_integrity': integrity, 'bytes': size}


def _meta(data: bytes, mode: str) -> dict:
    return {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data), 'mode': mode}


def _multi_pin(tmp: Path):
    """An npm package (strict: all members placed) and a runtime archive (.tar.xz, only two members
    taken, a symlink and other files skipped), plus a generated launcher."""
    npm = tmp / 'tool-1.0.tgz'
    s1 = _tar(npm, 'w:gz', {'package/main.js': (b'console.log(1)\n', 0o644),
                            'package/package.json': (b'{"name": "tool"}\n', 0o644)})
    arc = tmp / 'rt-1.0.tar.xz'
    s2 = _tar(arc, 'w:xz', {'rt-1.0/bin/node': (b'\x7fELF fake\n', 0o755), 'rt-1.0/LICENSE': (b'rt\n', 0o644),
                            'rt-1.0/include/x.h': (b'h\n', 0o644)}, links={'rt-1.0/bin/npm': 'x'})
    s1.update(kind='npm', package='tool', version='1.0', tarball='https://registry.invalid/tool-1.0.tgz',
              layout=[['package/', 'lib/node_modules/tool/']])
    del s2['npm_integrity']
    s2.update(kind='archive', package='rt', version='1.0', tarball='https://example.invalid/rt-1.0.tar.xz',
              checked_against='https://example.invalid/SHASUMS', only=True,
              layout=[['rt-1.0/bin/node', 'node/bin/node'], ['rt-1.0/LICENSE', 'node/LICENSE']])
    files = {'lib/node_modules/tool/main.js': _meta(b'console.log(1)\n', '0o644'),
             'lib/node_modules/tool/package.json': _meta(b'{"name": "tool"}\n', '0o644'),
             'node/bin/node': _meta(b'\x7fELF fake\n', '0o755'), 'node/LICENSE': _meta(b'rt\n', '0o644'),
             'bin/tool': _meta(LAUNCHER.encode(), '0o755')}
    pin = {'version': '1.0', 'bundle': 'x/cli/tool-1.0', 'entry': 'bin/tool', 'sources': [s1, s2],
           'generated': {'bin/tool': LAUNCHER}, 'files': files}
    return pin, {npm.name: npm, arc.name: arc}


def test_multi_source_build_verify(tmp_path):
    pin, given = _multi_pin(tmp_path)
    dest = cli_bundles.build('tool', pin, tmp_path / 'root', tarballs=given, log=lambda m: None)
    assert sorted(p.relative_to(dest).as_posix() for p in dest.rglob('*') if p.is_file()) == sorted(
        [*pin['files'], 'bundle.json'])
    assert (dest / 'bin/tool').read_text() == LAUNCHER and (dest / 'bin/tool').stat().st_mode & stat.S_IXUSR
    assert not (dest / 'node/bin/npm').exists() and not (dest / 'include').exists()
    assert cli_bundles.verify_dir(dest, 'tool', pin)['ok']
    m = json.loads((dest / 'bundle.json').read_text())
    assert [s['package'] for s in m['sources']] == ['tool', 'rt']
    assert all(p.is_file() for p in given.values())                 # given copies are never removed


def test_multi_source_refusals(tmp_path):
    pin, given = _multi_pin(tmp_path)
    bad = json.loads(json.dumps(pin))
    bad['generated']['bin/tool'] = LAUNCHER + '# changed\n'
    with pytest.raises(cli_bundles.BundleError, match='generated file bin/tool'):
        cli_bundles.build('tool', bad, tmp_path / 'r1', tarballs=given, log=lambda m: None)
    strict = json.loads(json.dumps(pin))
    strict['sources'][1]['only'] = False                      # the archive's other members are not pinned
    with pytest.raises(cli_bundles.BundleError, match='not a regular file|not in the pin'):
        cli_bundles.build('tool', strict, tmp_path / 'r2', tarballs=given, log=lambda m: None)
    with pytest.raises(cli_bundles.BundleError, match='2 sources'):
        cli_bundles.build('tool', pin, tmp_path / 'r3', tarball=next(iter(given.values())), log=lambda m: None)
    wrong = json.loads(json.dumps(pin))
    wrong['sources'][1]['sha256'] = '0' * 64
    with pytest.raises(cli_bundles.BundleError, match='does not match the pin'):
        cli_bundles.build('tool', wrong, tmp_path / 'r4', tarballs=given, log=lambda m: None)
    for r in ('r1', 'r2', 'r3', 'r4'):
        assert not (tmp_path / r / 'x/cli/tool-1.0').exists()


def test_every_route_has_a_pinned_bundle():
    pins = cli_bundles.load_pins()
    assert set(routes.ROUTES) <= set(pins), 'a route without a pin must be documented as unavailable'
    for name, route in routes.ROUTES.items():
        pin = pins[name]
        assert pin['bundle'] == route.bundle
        for rel, text in pin.get('generated', {}).items():
            assert hashlib.sha256(text.encode()).hexdigest() == pin['files'][rel]['sha256']
    assert (pins['gemini']['version'], pins['opencode']['version'], pins['kimi']['version']) == (
        '0.68.0', '1.19.5', '2.6.2')
    # what the launchers put on PATH or execute is in the bundle
    assert 'rg-path/rg' in pins['kimi']['files'] and 'node/bin/node' in pins['kimi']['files']
    assert 'node/bin/node' in pins['gemini']['files']
    assert 'lib/node_modules/@google/gemini-cli/bundle/gemini.js' in pins['gemini']['files']
    assert 'lib/node_modules/@moonshot-ai/kimi-code/dist/main.mjs' in pins['kimi']['files']
    assert set(pins['opencode']['files']) == {'bin/opencode', 'LICENSE'}


@pytest.mark.parametrize('route,model,effort,match', [
    ('kimi', 'kimi-k9-unlisted', 'high', 'no Kimi Code model metadata'),
    ('gemini', 'gemini-2.5-pro', 'high', 'not supported by this model'),
])
def test_launch_refusal_before_key_and_containers(tmp_path, route, model, effort, match):
    # an unlisted model (--allow-unlisted-model) the route's launcher refuses: refused by
    # real_agent_spec before the key or the bundle is read, not later when the CLI is configured
    with pytest.raises(ValueError, match=match):
        routes.real_agent_spec(route, credential_file=tmp_path / 'missing.yaml', model=model, effort=effort,
                               bundle_dir=tmp_path / 'no-bundle')


def test_launch_check_accepts_every_listed_model():
    for entry in (*routes.MODELS.values(), *routes.EXTRA_MODELS.values()):
        routes.launch_check(entry.route, entry.model, routes.DEFAULT_EFFORT)
    for name, route in routes.ROUTES.items():
        if route.default_model:
            routes.launch_check(name, route.default_model, routes.DEFAULT_EFFORT)
    assert set(cli_adapters.LAUNCHERS) == set(routes.ROUTES)


def test_mark_no_price_keeps_a_recorded_cost():
    priced = {'final_metrics': {'total_prompt_tokens': 10, 'total_cost_usd': 0.5, 'extra': {'cost_source': 'x'}}}
    assert cli_adapters.mark_no_price(json.loads(json.dumps(priced)), 'm') == priced
    out = cli_adapters.mark_no_price({'final_metrics': {'total_prompt_tokens': 10}}, 'gemini-3.8-flash')
    assert out['final_metrics'] == {'total_prompt_tokens': 10, 'total_cost_usd': None,
                                    'extra': {'cost_source': 'no price', 'price_model': 'gemini-3.8-flash'}}
    assert cli_adapters.mark_no_price({}, 'm')['final_metrics']['extra']['cost_source'] == 'no price'


def test_gemini_trajectory_without_cost_is_marked(tmp_path, monkeypatch):
    # Harbor's Gemini converter (stand-in here) gives token usage and no cost
    import sys
    import types

    class Traj:
        def to_json_dict(self):
            return {'schema_version': 'ATIF-v1.7', 'steps': [],
                    'final_metrics': {'total_prompt_tokens': 7, 'total_completion_tokens': 3}}

    class GeminiCli:
        def __init__(self, **kw):
            pass

        def _load_gemini_session(self, path):
            return {'path': str(path)}

        def _convert_gemini_to_atif(self, session):
            return Traj()
    mod = types.ModuleType('harbor.agents.installed.gemini_cli')
    mod.GeminiCli = GeminiCli
    for name in ('harbor', 'harbor.agents', 'harbor.agents.installed'):
        monkeypatch.setitem(sys.modules, name, sys.modules.get(name) or types.ModuleType(name))
    monkeypatch.setitem(sys.modules, 'harbor.agents.installed.gemini_cli', mod)
    logs = tmp_path / 'logs' / 'gemini-tmp' / 'p' / 'chats'
    logs.mkdir(parents=True)
    (logs / 'session-1.jsonl').write_text('{}\n')
    out = tmp_path / 'out'
    data = cli_adapters.convert_gemini_cli_trajectory(tmp_path / 'logs', out, model='gemini-3.8-flash')
    fm = data['final_metrics']
    assert fm['total_prompt_tokens'] == 7 and fm['total_cost_usd'] is None
    assert fm['extra'] == {'cost_source': 'no price', 'price_model': 'gemini-3.8-flash'}
    assert json.loads((out / 'trajectory.json').read_text())['final_metrics'] == fm
