"""Model-free tests: model table and effort (B), OpenCode with Fireworks (C),
diagnostic CLI kill (D), fake agent restart (E), conformance checker (G)."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from caesrbench import site_config

from caesrbench.agentpod import cli_adapters as ca
from caesrbench.agentpod import conformance, fake_agent, routes
from caesrbench.agentpod import run as run_mod
from caesrbench.agentpod.session import run_session

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agentpod_session import LocalEnv, good_validator  # noqa: E402

KEY = 'sk-test-' + 'Z7q' * 10   # dummy, not a credential
PROXY = 'http://192.0.2.123:3128'
FW = 'fireworks-ai/accounts/fireworks/models/'
TABLE = {
    'gpt-6.2-sol': ('GPT 6.2 Sol', 'codex', 'gpt-6.2-sol'),
    'gpt-6.2-astra': ('GPT 6.2 Astra', 'codex', 'gpt-6.2-astra'),
    'gpt-6.1-sol': ('GPT 6.1 Sol', 'codex', 'gpt-6.1-sol'),
    'gpt-6-astra': ('GPT 6 Astra', 'codex', 'gpt-6-astra'),
    'gpt-5.6-sol': ('GPT 5.6 Sol', 'codex', 'gpt-5.6-sol'),
    'claude-opus-5.5': ('Claude Opus 5.5', 'claude', 'claude-opus-5-5'),
    'claude-fable-5.2': ('Claude Fable 5.2', 'claude', 'claude-fable-5-2'),
    'claude-fable-5.1': ('Claude Fable 5.1', 'claude', 'claude-fable-5-1'),
    'gemini-4-carbon': ('Gemini 4 Carbon', 'gemini', 'gemini-4-carbon'),
    'gemini-4-argon': ('Gemini 4 Argon', 'gemini', 'gemini-4-argon'),
    'gemini-3.8-flash': ('Gemini 3.8 Flash', 'gemini', 'gemini-3.8-flash'),
    'deepseek-v4.1-flash-1017': ('DeepSeek V4.1 Flash 1017', 'opencode', FW + 'deepseek-v4p1-flash-1017'),
    'deepseek-v4.1-flash': ('DeepSeek V4.1 Flash', 'opencode', FW + 'deepseek-v4p1-flash'),
    'kimi-k3': ('Kimi K3', 'opencode', FW + 'kimi-k3'),
    'kimi-k3.1-pro': ('Kimi K3.1 Pro', 'opencode', FW + 'kimi-k3p1-pro'),
    'glm-5.3-flash': ('GLM 5.3 Flash', 'opencode', FW + 'glm-5p3-flash'),
    # Claude Code on the vendors' own APIs (own score columns)
    'kimi-k3.1-pro-claude-code': ('Kimi K3.1 Pro (Claude Code)', 'claude', 'accounts/fireworks/models/kimi-k3p1-pro'),
    'deepseek-v4.1-flash-1017-claude-code': ('DeepSeek V4.1 Flash 1017 (Claude Code)', 'claude', 'deepseek-flash'),
    'glm-5.3-flash-claude-code': ('GLM 5.3 Flash (Claude Code)', 'claude', 'glm-5.3-flash'),
}


def flag_value(argv, flag):
    i = argv.index(flag)
    return argv[i + 1]


def make_spec(tmp: Path, name: str, **kw):
    """real_agent_spec with a dummy key file and a stand-in bundle (no real key read)."""
    cred = tmp / 'keys.yaml'
    cred.write_text(''.join(f'{e}: {KEY}\n' for e in ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'GEMINI_API_KEY',
                                                    'FIREWORKS_API_KEY')))
    bundle = tmp / f'bundle-{name}'
    (bundle / 'bin').mkdir(parents=True, exist_ok=True)
    (bundle / 'bin' / name).write_text('#!/bin/sh\n')
    (bundle / 'bundle.json').write_text(json.dumps({'name': name, 'version': '0', 'entry': f'bin/{name}',
                                                    'files': {f'bin/{name}': {'sha256': '0' * 64}}}))
    spec = routes.real_agent_spec(name, credential_file=cred, bundle_dir=bundle, **kw)
    spec.configure(spec, PROXY, {})
    return spec


class ModelTableTests(unittest.TestCase):
    def test_table_exact(self):
        self.assertEqual({s: (m.display, m.route, m.model) for s, m in routes.MODELS.items()}, TABLE)
        self.assertEqual(routes.EFFORTS, ('low', 'medium', 'high', 'xhigh', 'max'))   # union of all routes
        self.assertEqual(routes.DEFAULT_EFFORT, 'high')
        for m in routes.MODELS.values():          # every listed model passes the route's host rule
            model, entry, hosts = routes.route_auth(m.route, m.model)
            self.assertEqual(model, m.model)

    def test_gemini_models_use_separate_key_entries(self):
        # one key per scored Gemini model, no fallback between the entries
        self.assertEqual(routes.route_auth('gemini', 'gemini-4-argon')[1], 'GEMINI_API_KEY')
        self.assertEqual(routes.route_auth('gemini', 'gemini-3.8-flash')[1], 'GEMINI_API_KEY_2')
        self.assertEqual(routes.route_auth('gemini', 'gemini-4-carbon')[1], 'GEMINI_API_KEY')
        # the route's default model is gemini-3.8-flash, so the route default resolves to the second entry
        self.assertEqual(routes.route_auth('gemini', None)[:2], ('gemini-3.8-flash', 'GEMINI_API_KEY_2'))
        self.assertEqual(routes.MODEL_KEY_ENTRIES, {('gemini', 'gemini-3.8-flash'): 'GEMINI_API_KEY_2'})
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as d:
            f = Path(d) / 'k.yaml'
            f.write_text('GEMINI_API_KEY: first-value\n')
            self.assertEqual(routes.read_api_key(f, 'GEMINI_API_KEY'), 'first-value')
            with self.assertRaises(routes.CredentialError):      # no fallback to the first entry
                routes.read_api_key(f, routes.route_auth('gemini', 'gemini-3.8-flash')[1])

    def test_select_model(self):
        self.assertEqual(routes.select_model(None, None, 'kimi-k3')[:2], ('opencode', FW + 'kimi-k3'))
        self.assertEqual(routes.select_model('codex', None, 'gpt-6-astra')[:2], ('codex', 'gpt-6-astra'))
        self.assertEqual(routes.select_model('claude', None, None)[1], 'claude-opus-5-5')   # route default
        self.assertEqual(routes.select_model('gemini', 'gemini-4-argon', None)[2].slug, 'gemini-4-argon')
        for args in (('claude', None, 'kimi-k3'), (None, None, 'nope'), ('codex', 'gpt-6-astra', 'gpt-6.1-sol'),
                     ('claude', 'claude-sonnet-9', None), ('opencode', FW + 'other', None), (None, None, None),
                     ('opencode', None, None)):
            with self.assertRaises(ValueError, msg=args):
                routes.select_model(*args)
        r, m, e = routes.select_model('claude', 'claude-sonnet-9', None, allow_unlisted=True)
        self.assertEqual((r, m, e), ('claude', 'claude-sonnet-9', None))

    def test_run_cli_refusals(self):
        with tempfile.TemporaryDirectory() as tmp:
            for argv in (['--agent', 'claude', '--model-slug', 'kimi-k3'],
                         ['--agent', 'claude', '--model', 'claude-sonnet-9'],
                         ['--model-slug', 'kimi-k3', '--effort', 'xhigh'],          # kimi-k3 has no xhigh
                         ['--model-slug', 'gemini-4-carbon', '--effort', 'medium'],
                         ['--agent', 'fake', '--script', 'x.json', '--model-slug', 'kimi-k3'],
                         ['--agent', 'codex', '--resume-script', 'r.json']):
                with self.assertRaises(SystemExit, msg=argv):
                    run_mod.main(['--task', 'D2.3', '--run-dir', str(Path(tmp) / 'r'), *argv])
            self.assertFalse((Path(tmp) / 'r').exists())

    def test_codex_route_bundle(self):
        self.assertEqual(routes.ROUTES['codex'].bundle, 's9a/cli/codex-0.167.1')
        self.assertEqual(routes.ROUTES['claude'].bundle, 's2a/cli/claude-2.1.322')
        bundle = routes.bundle_root() / routes.ROUTES['codex'].bundle / 'bundle.json'
        if bundle.is_file():
            m = json.loads(bundle.read_text())
            self.assertEqual((m['name'], m['version'], m['entry'], m['schema']),
                             ('codex', '0.167.1', 'bin/codex', 'caesrbench-agentpod-cli-bundle-v1'))
            self.assertTrue(all(s['npm_integrity'].startswith('sha512-') for s in m['sources']))


class EffortTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='wb-ap-s9a-'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_each_route_passes_high(self):
        cases = {
            'claude': (None, lambda s: flag_value(s.argv, '--effort') == 'high', 'argv --effort high'),
            'codex': (None, lambda s: 'model_reasoning_effort=high' in s.argv,
                      'argv -c model_reasoning_effort=high'),
            'gemini': ('gemini-4-carbon', None, None),
            'opencode': (FW + 'kimi-k3p1-pro', lambda s: flag_value(s.argv, '--variant') == 'high',
                         'argv --variant high'),
        }
        for name, (model, check, via) in cases.items():
            spec = make_spec(self.tmp, name, model=model)
            info = spec.info
            self.assertEqual(info['reasoning_effort'], 'high', name)
            self.assertEqual(info['requested'], {'model': info['model'], 'model_slug': None, 'effort': 'high'})
            self.assertTrue(info['model_listed'], name)
            if name == 'gemini':
                self.assertEqual(flag_value_eq(spec.argv, '--model='), 'runtime-gemini-4-carbon-high')
                settings = json.loads(spec.env['WB_CLI_SETTINGS'])
                alias = settings['modelConfigs']['customAliases']['runtime-gemini-4-carbon-high']['modelConfig']
                self.assertEqual(alias['model'], 'gemini-4-carbon')
                self.assertEqual(alias['generateContentConfig']['thinkingConfig']['thinkingLevel'], 'HIGH')
                self.assertIn('thinkingLevel=HIGH', info['effort_via'])
            else:
                self.assertTrue(check(spec), name)
                self.assertEqual(info['effort_via'], via)
            # launch record: argv and non-secret env, never the key
            launch = info['launch']
            self.assertEqual(launch['argv'], spec.argv)
            self.assertNotIn(KEY, json.dumps(info))
            self.assertEqual(launch['secret_env_names'], list(spec.secret_env))
            for n in spec.secret_env:
                self.assertNotIn(n, launch['env'])
                self.assertEqual(spec.env[n], KEY)

    def test_slug_effort_and_none(self):
        spec = make_spec(self.tmp, 'claude', model='claude-fable-5-2', model_slug='claude-fable-5.2', effort='low')
        self.assertEqual((spec.info['model_slug'], spec.info['model_display']), ('claude-fable-5.2', 'Claude Fable 5.2'))
        self.assertEqual(flag_value(spec.argv, '--effort'), 'low')
        spec = make_spec(self.tmp, 'claude', effort=None)
        self.assertNotIn('--effort', spec.argv)
        self.assertEqual(spec.info['effort_via'], 'not passed (CLI default)')
        self.assertEqual(flag_value(make_spec(self.tmp, 'claude', effort='max').argv, '--effort'), 'max')
        with self.assertRaises(ValueError):
            make_spec(self.tmp, 'claude', effort='ultra')
        with self.assertRaises(ValueError):
            make_spec(self.tmp, 'claude', model='claude-opus-5-5', model_slug='kimi-k3')

    def test_codex_resume_keeps_effort(self):
        spec = make_spec(self.tmp, 'codex', model='gpt-5.6-sol')
        self.assertIn('model_reasoning_effort=high', spec.resume(1, 'go on'))


def flag_value_eq(argv, prefix):
    return next(a[len(prefix):] for a in argv if a.startswith(prefix))


class OpenCodeFireworksTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='wb-ap-s9a-'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_all_five_models(self):
        for slug in ('deepseek-v4.1-flash-1017', 'deepseek-v4.1-flash', 'kimi-k3', 'kimi-k3.1-pro', 'glm-5.3-flash'):
            m = routes.MODELS[slug]
            spec = make_spec(self.tmp, 'opencode', model=m.model, model_slug=slug)
            self.assertEqual(spec.allowed_hosts, ['api.fireworks.ai'])
            self.assertEqual(spec.secret_env, ('FIREWORKS_API_KEY',))
            self.assertEqual(spec.info['credential_source'].rsplit(' ', 1)[1], 'FIREWORKS_API_KEY')
            argv = spec.argv
            self.assertEqual(argv[:2], ['/bin/sh', '-c'])
            cli = argv.index('/opt/caesrbench/cli/opencode/bin/opencode')
            self.assertEqual(argv[cli:], ['/opt/caesrbench/cli/opencode/bin/opencode', '--model=' + m.model, 'run',
                                          '--format=json', '--variant', 'high', '--thinking',
                                          '--dangerously-skip-permissions'])
            self.assertNotIn(KEY, ' '.join(argv))                       # key never in argv
            cfg = json.loads(spec.env['OPENCODE_CONFIG_CONTENT'])
            self.assertNotIn(KEY, spec.env['OPENCODE_CONFIG_CONTENT'])
            model_id = m.model.split('/', 1)[1]
            self.assertEqual(list(cfg['provider']), ['fireworks-ai'])
            self.assertEqual(list(cfg['provider']['fireworks-ai']['models']), [model_id])
            entry = cfg['provider']['fireworks-ai']['models'][model_id]
            if slug == 'kimi-k3.1-pro':          # not in OpenCode 1.19.5's built-in list: registered
                self.assertEqual(entry['name'], 'Kimi K3.1 Pro')
                self.assertIn({'type': 'effort', 'values': ['low', 'medium', 'high', 'max']},
                              entry['reasoning_options'])
                self.assertTrue(entry['tool_call'])
            else:
                self.assertEqual(entry, {})       # built-in entry kept (Harbor's registration)
            self.assertEqual(cfg['permission'], {'websearch': 'deny', 'webfetch': 'deny'})
            # resume continues the session, still at high
            r = spec.resume(0, 'go on')
            self.assertIn('--continue', r)
            self.assertEqual(flag_value(r, '--variant'), 'high')

    def test_allowlist_exact(self):
        self.assertIn('api.fireworks.ai', routes.ALLOWED_HOSTS)
        self.assertEqual(routes.route_auth('opencode', FW + 'kimi-k3')[1:], ('FIREWORKS_API_KEY', ('api.fireworks.ai',)))

    def test_variant_and_effort(self):
        kw = dict(api_key=KEY, proxy_url=PROXY, instruction_path='/w/i.md', model=FW + 'kimi-k3')
        self.assertEqual(ca.opencode_launch(**kw, variant='high', reasoning_effort='high').effort, 'high')
        with self.assertRaises(ValueError):
            ca.opencode_launch(**kw, variant='max', reasoning_effort='high')
        self.assertIsNone(ca.opencode_launch(**kw).effort)

    def test_key_through_wrapper_env_not_argv(self):
        """The real launch argv run with a stand-in CLI: key in its environment only."""
        cli = self.tmp / 'cli/bin'
        cli.mkdir(parents=True)
        (cli / 'opencode').write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$OUT/argv"; env > "$OUT/env"; cat >/dev/null\n')
        (cli / 'opencode').chmod(0o755)
        (self.tmp / 'i.md').write_text('TASK\n')
        launch = ca.opencode_launch(api_key=KEY, proxy_url=PROXY, instruction_path=str(self.tmp / 'i.md'),
                                    model=FW + 'kimi-k3p1-pro', reasoning_effort='high',
                                    cli_dir=str(self.tmp / 'cli'), logs_dir=str(self.tmp / 'logs'))
        p = subprocess.run(launch.agent_argv, env=dict(launch.agent_env, OUT=str(self.tmp)),
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn(KEY, (self.tmp / 'argv').read_text())
        self.assertIn('FIREWORKS_API_KEY=' + KEY, (self.tmp / 'env').read_text().splitlines())


class DiagnosticKillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='wb-ap-s9a-'))
        self.env = LocalEnv(self.tmp / 'container')
        self.evidence = self.tmp / 'evidence'

    def tearDown(self):
        asyncio.run(self.env.kill_all())
        shutil.rmtree(self.tmp, ignore_errors=True)

    def script(self, name, steps):
        (self.env.root / 'opt/caesrbench' / name).write_text(json.dumps({'steps': steps}))
        return [sys.executable, '/opt/caesrbench/fake_agent.py', f'/opt/caesrbench/{name}', '--log-dir', '/logs/agent']

    def log(self):
        p = self.evidence / 'agent_logs' / 'fake-agent.jsonl'
        return [json.loads(x) for x in p.read_text().splitlines()]

    def test_kill_restart_and_background_survives(self):
        first = self.script('a.json', [
            {'op': 'write', 'path': 'submission/answer.txt', 'text': '42\n'},
            {'op': 'submit', 'stop_if_accepted': False},
            {'op': 'run', 'background': True, 'cmd': 'sleep 2.5; touch bg.alive'},
            {'op': 'hang'}])
        calls = []

        def resume(code, message):
            calls.append((code, message))
            return self.script('b.json', [
                {'op': 'run', 'cmd': 'for i in $(seq 100); do [ -e bg.alive ] && break; sleep 0.1; done; ls bg.alive'},
                {'op': 'finish'}, {'op': 'hang'}])
        res = asyncio.run(run_session(self.env, first, {}, 30, good_validator, self.evidence, resume,
                                      poll_interval=0.2, ack_grace=2.0, diagnostic_kill_cli_at=1.5))
        kill = res['diagnostic_cli_kill']
        self.assertEqual(res['diagnostic_kill_cli_at'], 1.5)
        self.assertEqual(kill['run'], 1)
        self.assertGreaterEqual(kill['at_seconds'], 1.5)
        self.assertEqual(len(kill['killed']), 1, kill)
        self.assertIn('python', kill['killed'][0]['cmd'])
        self.assertEqual(res['agent_runs'][0]['exit_code'], 137)
        self.assertTrue(res['agent_runs'][0]['diagnostic_kill'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], 137)
        self.assertEqual(res['ended_by'], 'finish')
        self.assertEqual(res['final'], {'source': 'explicit', 'n': 1})
        names = [json.loads(x)['event'] for x in (self.evidence / 'events.jsonl').read_text().splitlines()]
        self.assertEqual(names.count('diagnostic_cli_kill'), 1)
        self.assertLess(names.index('diagnostic_cli_kill'), names.index('agent_exited'))
        self.assertLess(names.index('agent_exited'), names.index('early_exit_resumed'))
        # the CLI's background process survived the kill: the restarted CLI saw its file
        runs = [r for r in self.log() if r['event'] == 'run' and not r.get('background')]
        self.assertEqual((runs[-1]['code'], runs[-1]['stdout'].strip()), (0, 'bg.alive'))

    def test_kill_reaches_cli_behind_launcher_shell(self):
        """A CLI started as ``/bin/sh -c 'printf | "$@"' wb-cli MSG CLI...`` (resume form) is killed itself."""
        inner = self.script('c.json', [{'op': 'hang'}])
        argv = ['/bin/sh', '-c', ca._FROM_TEXT, 'wb-cli', 'hello', *inner]
        res = asyncio.run(run_session(self.env, argv, {}, 4, good_validator, self.evidence, None,
                                      poll_interval=0.2, ack_grace=0.5, diagnostic_kill_cli_at=1.0))
        kill = res['diagnostic_cli_kill']
        self.assertEqual(['python' in k['cmd'].split()[0] for k in kill['killed']], [True], kill)
        self.assertEqual(res['ended_by'], 'cli_exit')          # no resume function
        self.assertEqual(res['early_exit_reason'], 'no_resume')

    def test_off_by_default(self):
        argv = self.script('d.json', [{'op': 'write', 'path': 'submission/answer.txt', 'text': '42\n'},
                                      {'op': 'submit', 'stop_if_accepted': False}, {'op': 'finish'}, {'op': 'hang'}])
        res = asyncio.run(run_session(self.env, argv, {}, 20, good_validator, self.evidence, None,
                                      poll_interval=0.2, ack_grace=1.0))
        self.assertIsNone(res['diagnostic_cli_kill'])
        self.assertIsNone(res['diagnostic_kill_cli_at'])
        with self.assertRaises(ValueError):
            asyncio.run(run_session(self.env, argv, {}, 20, good_validator, self.tmp / 'e2', None,
                                    diagnostic_kill_cli_at=-1))


class FakeResumeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='wb-ap-s9a-'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_spec_with_and_without_resume_script(self):
        (self.tmp / 's.json').write_text(json.dumps({'steps': []}))
        (self.tmp / 'r.json').write_text(json.dumps({'steps': [{'op': 'finish'}]}))
        spec = routes.fake_agent_spec(self.tmp / 's.json', self.tmp / 'run1')
        self.assertIsNone(spec.resume)
        spec = routes.fake_agent_spec(self.tmp / 's.json', self.tmp / 'run2', resume_script=self.tmp / 'r.json')
        self.assertTrue((spec.bundle_dir / 'resume.json').is_file())
        argv = spec.resume(137, 'restart message')
        self.assertEqual(argv, ['python3', '/opt/caesrbench/cli/fake/fake_agent.py',
                                '/opt/caesrbench/cli/fake/resume.json', '--resume-message', 'restart message'])
        self.assertEqual(spec.resume(1)[-1], ca.RESUME_MESSAGE)
        self.assertTrue(spec.info['resume_script'])

    def test_fake_agent_logs_message(self):
        (self.tmp / 'r.json').write_text(json.dumps({'steps': [{'op': 'message', 'text': 'hi'}]}))
        code = fake_agent.main([str(self.tmp / 'r.json'), '--log-dir', str(self.tmp / 'logs'),
                                '--resume-message', 'Your CLI exited'])
        self.assertEqual(code, 0)
        recs = [json.loads(x) for x in (self.tmp / 'logs/fake-agent.jsonl').read_text().splitlines()]
        self.assertEqual([r['event'] for r in recs], ['start', 'resume_message', 'message', 'exit'])
        self.assertTrue(recs[0]['resumed'])
        self.assertEqual(recs[1]['text'], 'Your CLI exited')
        code = fake_agent.main([str(self.tmp / 'r.json'), '--log-dir', str(self.tmp / 'logs2')])
        recs = [json.loads(x) for x in (self.tmp / 'logs2/fake-agent.jsonl').read_text().splitlines()]
        self.assertEqual([r['event'] for r in recs], ['start', 'message', 'exit'])
        self.assertFalse(recs[0]['resumed'])


Q11B = site_config.WORKSPACE / '.cache/harbor/agentpod/c1-q11b/d23-claude-q11b'


# agent -> (launcher, model, API host, key name) for the synthetic runs (per agent).
SYNTH = {'opencode': (ca.opencode_launch, FW + 'kimi-k3', 'api.fireworks.ai', 'FIREWORKS_API_KEY'),
         'codex': (ca.codex_launch, 'gpt-6.1-sol', 'api.openai.com', 'CODEX_API_KEY')}


def write_native_codex(d: Path, records):
    """Codex rollout with one turn_context per (model, effort); None leaves the field out."""
    roll = d / 'agent_logs/sessions/2026/11/11'
    roll.mkdir(parents=True, exist_ok=True)
    lines = [{'type': 'session_meta', 'payload': {'source': 'exec', 'thread_source': 'user'}}]
    for model, effort in records:
        pl = {k: v for k, v in (('model', model), ('effort', effort)) if v is not None}
        lines.append({'type': 'turn_context', 'payload': pl})
    (roll / 'rollout-x.jsonl').write_text(''.join(json.dumps(x) + '\n' for x in lines))


def write_run(d: Path, agent='codex', model=None, effort='high', native=True, **over):
    """A minimal synthetic run directory that passes every item (for ``codex`` with ``native``:
    a rollout recording the requested model and effort)."""
    d.mkdir(parents=True, exist_ok=True)
    launcher, default_model, host, key_name = SYNTH.get(agent, SYNTH['opencode'])
    model = model or default_model
    launch = launcher(api_key=KEY, proxy_url=PROXY, instruction_path='/w/i.md', model=model,
                      reasoning_effort=effort)
    info = {'cli': agent, 'model': model, 'reasoning_effort': effort, 'effort_via': launch.effort_via,
            'requested': {'model': model, 'effort': effort, 'model_slug': None},
            'allowed_hosts': [host], 'secret_env_names': [key_name],
            'launch': routes.launch_record(launch)}
    if agent == 'codex' and native:
        write_native_codex(d, [(model, effort), (model, effort)])
    run = {'agent': agent, 'run_id': 'x', 'agent_info': info, 'cleanup_all_gone': True,
           'key_scan_run_dir': {'files': {}, 'files_scanned': 10, 'hits': 0}}
    result = {'has_submission': True, 'ended_by': 'finish', 'final': {'n': 1, 'source': 'explicit'},
              'submissions': [{'n': 1, 'accepted': True}], 'key_scans': [{'hits': 0}],
              'reminder': {'enabled': True, 'mark_set_utc': 'a', 'mark_set_seconds': 1, 'shown_utc': 'b'},
              'agent_runs': [{'run': 1, 'start_seconds': 1}, {'run': 2, 'start_seconds': 5}]}
    events = [{'event': 'agent_started', 'run': 1, 'mono': 1, 'env_names': [key_name, 'HOME']},
              {'event': 'agent_started', 'run': 2, 'mono': 5, 'env_names': [key_name, 'HOME']},
              {'event': 'submit_request', 'mono': 6}, {'event': 'finish_response', 'mono': 7}]
    for k, v in over.items():
        target, _, key = k.partition('__')
        {'run': run, 'result': result, 'info': info}[target][key] = v
    (d / 'run.json').write_text(json.dumps(run))
    (d / 'result.json').write_text(json.dumps(result))
    (d / 'events.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in events))
    (d / 'proxy_access.log').write_text(''.join(json.dumps(x) + '\n' for x in (
        {'decision': 'allow', 'host': host},
        {'decision': 'deny', 'host': 'example.com', 'reason': 'host not allowed'})))
    (d / 'agent_pod.json').write_text(json.dumps({'spec': {'containers': [
        {'name': 'agent', 'securityContext': {'runAsUser': 1000}}]}}))
    (d / 'cli_version.json').write_text(json.dumps({'uid': '1000'}))
    (d / 'trajectory.json').write_text(json.dumps({'agent': {'name': agent}, 'steps': [{}],
                                                   'final_metrics': {'total_prompt_tokens': 5, 'total_cost_usd': 0.1}}))
    (d / 'cleanup.json').write_text(json.dumps({'all_gone': True, 'left_by_label': [],
                                                'confirmed_gone_by_uid': {'pod/a': True, 'pod/p': True}}))
    (d / 'uids.json').write_text(json.dumps({'agent_pod': 'u1', 'proxy_pod': 'u2'}))
    return d


class ConformanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='wb-ap-s9a-'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def statuses(self, d, **kw):
        out = conformance.check(d, **kw)
        return out, {k: v['status'] for k, v in out['items'].items()}

    def test_all_pass(self):
        out, st = self.statuses(write_run(self.tmp / 'ok'))
        self.assertTrue(out['ok'], out)
        self.assertEqual(set(st.values()), {'PASS'})
        self.assertEqual(len(st), 12)

    def test_failures(self):
        cases = {
            'key_not_in_evidence': dict(run__key_scan_run_dir={'files': {'x': 1}, 'files_scanned': 3, 'hits': 1}),
            'model_effort': dict(info__model='gpt-6-astra'),
            'finish_served': dict(result__ended_by='deadline'),
            'cli_restarted': dict(result__agent_runs=[{'run': 1, 'start_seconds': 1}],
                                  result__diagnostic_kill_cli_at=120.0),
            'reminder_shown': dict(result__reminder={'enabled': True, 'mark_set_utc': 'a', 'shown_utc': None}),
            'accepted_submission': dict(result__submissions=[{'n': 1, 'accepted': False}]),
            'proxy_hosts': dict(info__allowed_hosts=['api.openai.com', 'api.fireworks.ai']),
            'cleanup_by_uid': dict(run__cleanup_all_gone=False),
        }
        for item, over in cases.items():
            out, st = self.statuses(write_run(self.tmp / item, **over))
            self.assertEqual(st[item], 'FAIL', (item, out['items'][item]))
            self.assertFalse(out['ok'])
        # no kill scheduled and the CLI never exited (or exited too late to restart): not exercised
        for name, over in (('norestart', {}), ('late', dict(result__early_exit_reason='too_little_time'))):
            d2 = write_run(self.tmp / name, result__agent_runs=[{'run': 1, 'start_seconds': 1}],
                           result__diagnostic_kill_cli_at=None, **over)
            self.assertEqual(self.statuses(d2)[1]['cli_restarted'], 'NOT-EXERCISED')
        d2 = write_run(self.tmp / 'noresume', result__agent_runs=[{'run': 1, 'start_seconds': 1}],
                       result__diagnostic_kill_cli_at=None, result__early_exit_reason='no_resume')
        self.assertEqual(self.statuses(d2)[1]['cli_restarted'], 'FAIL')
        # web search not denied in the recorded config
        d = write_run(self.tmp / 'web', agent='opencode')
        run = json.loads((d / 'run.json').read_text())
        cfg = json.loads(run['agent_info']['launch']['env']['OPENCODE_CONFIG_CONTENT'])
        cfg['permission'] = {}
        run['agent_info']['launch']['env']['OPENCODE_CONFIG_CONTENT'] = json.dumps(cfg)
        (d / 'run.json').write_text(json.dumps(run))
        self.assertEqual(self.statuses(d)[1]['web_disabled'], 'FAIL')
        # a key assignment in the argv
        d = write_run(self.tmp / 'argv')
        run = json.loads((d / 'run.json').read_text())
        run['agent_info']['launch']['argv'].append('CODEX_API_KEY=x')
        (d / 'run.json').write_text(json.dumps(run))
        self.assertEqual(self.statuses(d)[1]['key_not_in_evidence'], 'FAIL')
        # proxy allowed another host
        d = write_run(self.tmp / 'proxy')
        with (d / 'proxy_access.log').open('a') as f:
            f.write(json.dumps({'decision': 'allow', 'host': 'evil.example'}) + '\n')
        self.assertEqual(self.statuses(d)[1]['proxy_hosts'], 'FAIL')
        # expected effort given on the command line
        out, st = self.statuses(write_run(self.tmp / 'exp'), expect_effort='low')
        self.assertEqual(st['model_effort'], 'FAIL')

    def test_native_effort_codex(self):
        d = write_run(self.tmp / 'codex', native=False)
        write_native_codex(d, [('gpt-6.1-sol', 'medium')])
        out, st = self.statuses(d)
        self.assertEqual(st['model_effort'], 'FAIL')
        self.assertIn("['medium']", out['items']['model_effort']['detail'])
        write_native_codex(d, [('gpt-6.1-sol', 'high')])
        self.assertEqual(self.statuses(d)[1]['model_effort'], 'PASS')

    def test_fake_not_exercised(self):
        d = write_run(self.tmp / 'fake', agent='fake', info__secret_env_names=[], run__key_scan_run_dir=None)
        (d / 'trajectory.json').unlink()
        (d / 'proxy_access.log').write_text(json.dumps({'decision': 'deny', 'host': 'example.com'}) + '\n')
        out, st = self.statuses(d)
        for item in ('key_not_in_evidence', 'web_disabled', 'trajectory_converted', 'usage_cost', 'model_effort'):
            self.assertEqual(st[item], 'NOT-EXERCISED', item)
        self.assertEqual(st['proxy_hosts'], 'PASS')
        self.assertTrue(out['ok'])

    def test_script_exit_codes(self):
        script = Path(__file__).resolve().parents[2] / 'scripts' / 'agentpod_conformance.py'
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        p = subprocess.run([sys.executable, str(script), str(write_run(self.tmp / 'ok'))], capture_output=True,
                           text=True, env=env, timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        lines = p.stdout.strip().splitlines()
        self.assertEqual(len(lines), 13)
        self.assertTrue(json.loads(lines[-1])['ok'])
        p = subprocess.run([sys.executable, str(script), str(write_run(self.tmp / 'bad', result__ended_by='x'))],
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(p.returncode, 1)

    @unittest.skipUnless((Q11B / 'run.json').is_file(), 'c1-q11b evidence not on this host')
    def test_q11b_real_claude_run(self):
        out, st = self.statuses(Q11B)
        self.assertEqual(st['model_effort'], 'FAIL')          # ran at the CLI default (medium), not high
        self.assertIn("['medium']", out['items']['model_effort']['detail'])
        self.assertEqual([k for k, v in st.items() if v != 'PASS'], ['model_effort'])


if __name__ == '__main__':
    unittest.main()
