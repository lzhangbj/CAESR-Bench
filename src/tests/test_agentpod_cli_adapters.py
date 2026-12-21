"""Model-free tests for the agent CLI launch adapters.

Run with system ``python3`` (argv/env/wrapper checks) and with Harbor's
interpreter (additionally: flag drift against Harbor 0.25.0 and trajectory
conversion through Harbor's own converters).
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path

from caesrbench.agentpod import cli_adapters as ca

KEY = 'sk-test-' + 'Q9v' * 10   # dummy, not a credential
PROXY = 'http://192.0.2.123:3128'
INSTR = '/work/.caesrbench/instruction.md'
REPO = Path(__file__).resolve().parents[2]
BUNDLES = REPO / '.cache/harbor/agentpod/s2a/cli'

try:
    import harbor  # noqa: F401
    HAVE_HARBOR = True
except ImportError:
    HAVE_HARBOR = False


def claude(**kw):
    return ca.claude_code_launch(api_key=KEY, proxy_url=PROXY, instruction_path=INSTR, **kw)


def codex(**kw):
    return ca.codex_launch(api_key=KEY, proxy_url=PROXY, instruction_path=INSTR, **kw)


def flag_value(argv, flag):
    return argv[argv.index(flag) + 1]


class CommonTests(unittest.TestCase):
    def test_key_only_in_env(self):
        for launch in (claude(), codex()):
            for argv in (launch.agent_argv, launch.resume(1)):
                self.assertNotIn(KEY, ' '.join(argv))
            self.assertNotIn(KEY, repr(launch))
            self.assertEqual([k for k, v in launch.agent_env.items() if v == KEY], list(launch.secret_env))

    def test_common_env(self):
        for launch in (claude(), codex()):
            env = launch.agent_env
            self.assertEqual(env['HTTPS_PROXY'], PROXY)
            self.assertEqual(env['https_proxy'], PROXY)
            self.assertEqual(env['HOME'], '/work/home')
            self.assertEqual(env['SHELL'], '/bin/bash')
            self.assertEqual(env['BASH_ENV'], '/opt/caesrbench/bin/reminder.sh')
            self.assertEqual(env['SHLVL'], '1')
            self.assertTrue(env['PATH'].startswith(f'/opt/caesrbench/cli/{launch.name}/bin:'))
            self.assertNotIn('SSL_CERT_FILE', env)
        env = claude(ca_bundle='/etc/ssl/certs/ca-certificates.crt').agent_env
        self.assertEqual(env['SSL_CERT_FILE'], env['NODE_EXTRA_CA_CERTS'])

    def test_instruction_from_file_on_stdin(self):
        for launch in (claude(), codex()):
            argv = launch.agent_argv
            self.assertEqual(argv[:2], ['/bin/sh', '-c'])
            self.assertIn('<"$f"', argv[2])
            self.assertEqual(argv[3:5], ['wb-cli', INSTR])

    def test_rejects_bad_inputs(self):
        for fn in (ca.claude_code_launch, ca.codex_launch):
            for bad in (dict(api_key=''), dict(api_key='a\nb'), dict(proxy_url='https://x:1'),
                        dict(instruction_path='rel.md'), dict(model='--evil'), dict(model=''),
                        dict(reasoning_effort='extreme')):
                kw = dict(api_key=KEY, proxy_url=PROXY, instruction_path=INSTR)
                kw.update(bad)
                with self.assertRaises(ValueError, msg=(fn.__name__, bad)):
                    fn(**kw)


class ClaudeTests(unittest.TestCase):
    def test_argv(self):
        launch = claude()
        argv = launch.agent_argv
        cli = argv.index('/opt/caesrbench/cli/claude/bin/claude')
        tail = argv[cli:]
        for token in ('--print', '--output-format=stream-json', '--verbose', '--permission-mode=bypassPermissions',
                      '--no-chrome'):
            self.assertIn(token, tail)
        self.assertEqual(flag_value(tail, '--model'), 'claude-opus-5-5')
        self.assertEqual(flag_value(tail, '--disallowedTools'), 'WebSearch,WebFetch')
        self.assertEqual(flag_value(tail, '--setting-sources'), '')
        self.assertEqual(json.loads(flag_value(tail, '--settings')), {'disableAllHooks': True})
        sid = flag_value(tail, '--session-id')
        self.assertNotIn('--effort', tail)
        self.assertEqual(flag_value(claude(reasoning_effort='high').agent_argv, '--effort'), 'high')
        # resume continues the same session once, message on stdin
        r = launch.resume(0)
        self.assertEqual(flag_value(r, '--resume'), sid)
        self.assertNotIn('--session-id', r)
        self.assertEqual(r[3], 'wb-cli')
        self.assertIn('caesrbench-submit', r[4])

    def test_env(self):
        env = claude(model='claude-x').agent_env
        self.assertEqual(env['ANTHROPIC_API_KEY'], KEY)
        self.assertEqual(env['ANTHROPIC_MODEL'], 'claude-x')
        self.assertEqual(env['CLAUDE_CONFIG_DIR'], '/logs/agent/sessions')
        for name in ('CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC', 'DISABLE_AUTOUPDATER', 'DISABLE_TELEMETRY',
                     'DISABLE_ERROR_REPORTING'):
            self.assertEqual(env[name], '1')
        self.assertFalse([k for k in env if k in ('ANTHROPIC_BASE_URL', 'CLAUDE_CODE_OAUTH_TOKEN')])


class CodexTests(unittest.TestCase):
    def test_argv(self):
        launch = codex()
        argv = launch.agent_argv
        cli = argv.index('/opt/caesrbench/cli/codex/bin/codex')
        tail = argv[cli:]
        self.assertEqual(tail[1], 'exec')
        self.assertEqual(tail[-1], '-')
        for token in ('--dangerously-bypass-approvals-and-sandbox', '--skip-git-repo-check', '--json',
                      '--strict-config'):
            self.assertIn(token, tail)
        self.assertEqual(flag_value(tail, '--model'), 'gpt-6.1-sol')
        configs = [tail[i + 1] for i, t in enumerate(tail) if t == '-c']
        for item in ('web_search=disabled', 'check_for_update_on_startup=false', 'analytics.enabled=false',
                     'otel.exporter="none"'):
            self.assertIn(item, configs)
        disabled = [tail[i + 1] for i, t in enumerate(tail) if t == '--disable']
        self.assertIn('browser_use', disabled)
        self.assertIn('model_reasoning_effort=high', codex(reasoning_effort='high').agent_argv)
        r = launch.resume(None)
        rt = r[r.index('/opt/caesrbench/cli/codex/bin/codex'):]
        self.assertEqual(rt[1:4], ['exec', 'resume', '--last'])
        self.assertEqual(rt[-1], '-')

    def test_env(self):
        launch = codex()
        env = launch.agent_env
        self.assertEqual(env['CODEX_API_KEY'], KEY)
        self.assertNotIn('OPENAI_API_KEY', env)
        # CODEX_HOME (whose shell snapshot holds the env) stays out of the pulled /logs/agent.
        self.assertEqual(env['CODEX_HOME'], '/work/home/.codex')
        self.assertFalse(env['CODEX_HOME'].startswith('/logs/'))
        self.assertEqual(launch.session_logs, '/logs/agent/sessions')


class WrapperTests(unittest.TestCase):
    """Run the real argv with a fake CLI binary: stdin, argv and Codex session link."""

    def run_fake(self, launch_fn, name):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cli_dir = tmp / 'cli'
            (cli_dir / 'bin').mkdir(parents=True)
            fake = cli_dir / 'bin' / name
            fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$OUT/argv"; cat > "$OUT/stdin"; '
                            'env > "$OUT/env"\n')
            fake.chmod(0o755)
            instr = tmp / 'instruction.md'
            instr.write_text('TASK TEXT\n')
            launch = launch_fn(api_key=KEY, proxy_url=PROXY, instruction_path=str(instr), cli_dir=str(cli_dir),
                               logs_dir=str(tmp / 'logs'), home=str(tmp / 'home'))
            env = dict(launch.agent_env, OUT=str(tmp))
            results = []
            for argv in (launch.agent_argv, launch.resume(1)):
                p = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
                results.append(((tmp / 'argv').read_text().splitlines(), (tmp / 'stdin').read_text(),
                                (tmp / 'env').read_text()))
            return tmp, launch, results

    def test_claude_wrapper(self):
        _, launch, ((argv, stdin, env), (rargv, rstdin, _)) = self.run_fake(ca.claude_code_launch, 'claude')
        self.assertEqual(stdin, 'TASK TEXT\n')
        self.assertIn('--print', argv)
        self.assertIn('caesrbench-submit', rstdin)
        self.assertIn('--resume', rargv)
        self.assertIn('ANTHROPIC_API_KEY=' + KEY, env.splitlines())

    def test_codex_wrapper(self):
        _, launch, ((argv, stdin, env), (rargv, rstdin, _)) = self.run_fake(ca.codex_launch, 'codex')
        self.assertEqual(stdin, 'TASK TEXT\n')
        self.assertEqual(argv[-1], '-')
        self.assertEqual(rargv[:3], ['exec', 'resume', '--last'])
        self.assertIn('caesrbench-submit', rstdin)
        lines = env.splitlines()
        self.assertIn('CODEX_API_KEY=' + KEY, lines)
        self.assertFalse([l for l in lines if l.startswith('WB_SESSIONS=')])

    def test_codex_sessions_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            launch = ca.codex_launch(api_key=KEY, proxy_url=PROXY, instruction_path=str(tmp / 'i'),
                                     cli_dir=str(tmp / 'none'), logs_dir=str(tmp / 'logs'), home=str(tmp / 'home'))
            (tmp / 'i').write_text('x')
            argv = list(launch.agent_argv)
            argv[argv.index(str(tmp / 'none/bin/codex'))] = 'true'
            for _ in range(2):   # idempotent (resume runs it again)
                p = subprocess.run(argv, env=launch.agent_env, stdin=subprocess.DEVNULL, capture_output=True,
                                   timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
            link = tmp / 'home/.codex/sessions'
            self.assertTrue(link.is_symlink())
            self.assertEqual(os.readlink(link), str(tmp / 'logs/sessions'))
            self.assertTrue((tmp / 'logs/sessions').is_dir())


@unittest.skipUnless(HAVE_HARBOR, 'needs Harbor 0.25.0 interpreter')
class HarborTests(unittest.TestCase):
    def test_flags_match_harbor(self):
        from harbor.agents.installed.claude_code import ClaudeCode
        from harbor.agents.installed.codex import Codex
        with tempfile.TemporaryDirectory() as tmp:
            c = ClaudeCode(logs_dir=Path(tmp), model_name='anthropic/claude-opus-5-5', disable_web_search=True)
            x = Codex(logs_dir=Path(tmp), model_name='openai/gpt-6.1-sol', disable_web_search=True)
            self.assertEqual(tuple(shlex.split(c.build_cli_flags())), ca.HARBOR_CLAUDE_FLAGS)
            self.assertEqual(tuple(shlex.split(x.build_cli_flags())), ca.HARBOR_CODEX_FLAGS)

    def test_convert_claude(self):
        sid = '11111111-2222-3333-4444-555555555555'
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / 'logs/sessions/projects/-work'
            d.mkdir(parents=True)
            base = dict(sessionId=sid, cwd='/work', version='2.1.322')
            lines = [
                dict(base, type='user', uuid='u1', parentUuid=None, timestamp='2026-11-11T00:00:01Z',
                     message={'role': 'user', 'content': 'do it'}),
                dict(base, type='assistant', uuid='a1', parentUuid='u1', timestamp='2026-11-11T00:00:02Z',
                     message={'id': 'm1', 'role': 'assistant', 'model': 'claude-opus-5-5',
                              'content': [{'type': 'tool_use', 'id': 't1', 'name': 'Bash', 'input': {'command': 'ls'}}],
                              'usage': {'input_tokens': 3, 'output_tokens': 2}}),
                dict(base, type='user', uuid='u2', parentUuid='a1', timestamp='2026-11-11T00:00:03Z',
                     message={'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 't1', 'content': 'a'}]}),
            ]
            (d / f'{sid}.jsonl').write_text(''.join(json.dumps(l) + '\n' for l in lines))
            out = Path(tmp) / 'out'
            t = ca.convert_claude_code_trajectory(Path(tmp) / 'logs', out)
            self.assertTrue(t['schema_version'].startswith('ATIF'))
            calls = [c['function_name'] for s in t['steps'] for c in s.get('tool_calls') or []]
            self.assertEqual(calls, ['Bash'])
            self.assertEqual(json.loads((out / 'trajectory.json').read_text()), t)
            self.assertIsNone(ca.convert_claude_code_trajectory(Path(tmp) / 'empty'))

    def test_convert_codex(self):
        sid = '11111111-2222-3333-4444-555555555555'
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / 'logs/sessions/2026/11/11'
            d.mkdir(parents=True)
            ts = '2026-11-11T00:00:0%dZ'
            lines = [
                {'timestamp': ts % 1, 'type': 'session_meta',
                 'payload': {'id': sid, 'timestamp': ts % 1, 'cwd': '/work', 'cli_version': '0.166.0'}},
                {'timestamp': ts % 2, 'type': 'response_item',
                 'payload': {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': 'go'}]}},
                {'timestamp': ts % 3, 'type': 'response_item',
                 'payload': {'type': 'function_call', 'name': 'exec_command', 'arguments': '{"cmd":"ls"}',
                             'call_id': 'c1'}},
                {'timestamp': ts % 4, 'type': 'response_item',
                 'payload': {'type': 'function_call_output', 'call_id': 'c1', 'output': 'a'}},
            ]
            (d / f'rollout-2026-11-11T00-00-01-{sid}.jsonl').write_text(''.join(json.dumps(l) + '\n' for l in lines))
            t = ca.convert_codex_trajectory(Path(tmp) / 'logs', Path(tmp) / 'out')
            calls = [c['function_name'] for s in t['steps'] for c in s.get('tool_calls') or []]
            self.assertEqual(calls, ['exec_command'])


@unittest.skipUnless(BUNDLES.is_dir() and os.access(BUNDLES, os.R_OK), 'bundles not built on this host')
class BundleManifestTests(unittest.TestCase):
    def test_manifests(self):
        for name, version in (('claude', '2.1.322'), ('codex', '0.166.0')):
            d = BUNDLES / f'{name}-{version}'
            m = json.loads((d / 'bundle.json').read_text())
            self.assertEqual((m['name'], m['version'], m['entry']), (name, version, f'bin/{name}'))
            on_disk = sorted(str(p.relative_to(d)) for p in d.rglob('*') if p.is_file() and p.name != 'bundle.json')
            self.assertEqual(on_disk, sorted(m['files']))
            for rel, f in m['files'].items():
                self.assertEqual((d / rel).stat().st_size, f['bytes'])
                self.assertEqual(len(f['sha256']), 64)


class ResumeMessageTests(unittest.TestCase):
    """every adapter's resume takes the continuation message as an optional second argument."""

    def test_all_four(self):
        launches = [claude(), codex(),
                    ca.gemini_cli_launch(api_key=KEY, proxy_url=PROXY, instruction_path=INSTR),
                    ca.opencode_launch(api_key=KEY, proxy_url=PROXY, instruction_path=INSTR,
                                       model='anthropic/claude-opus-5-5')]
        for launch in launches:
            default, given = launch.resume(1), launch.resume(1, 'Your CLI exited, but go on.')
            self.assertIn(ca.RESUME_MESSAGE, default, launch.name)
            self.assertIn('Your CLI exited, but go on.', given, launch.name)
            self.assertNotIn(ca.RESUME_MESSAGE, given, launch.name)
            self.assertEqual(launch.resume(None, message='m'), launch.resume(None, 'm'))
            # only the message differs
            self.assertEqual([a for a in default if a != ca.RESUME_MESSAGE],
                             [a for a in given if a != 'Your CLI exited, but go on.'])


if __name__ == '__main__':
    unittest.main()


# ======================================================== Gemini CLI, OpenCode

S3B_BUNDLES = REPO / '.cache/harbor/agentpod/s3b/cli'
OC_MODEL = 'fireworks-ai/accounts/fireworks/models/kimi-k3'


def gemini(**kw):
    return ca.gemini_cli_launch(api_key=KEY, proxy_url=PROXY, instruction_path=INSTR, **kw)


def opencode(**kw):
    kw.setdefault('model', OC_MODEL)
    return ca.opencode_launch(api_key=KEY, proxy_url=PROXY, instruction_path=INSTR, **kw)


def cli_tail(argv, name):
    return argv[argv.index(f'/opt/caesrbench/cli/{name}/bin/{name}'):]


class S3bCommonTests(unittest.TestCase):
    def launches(self):
        return (gemini(), opencode(), opencode(model='anthropic/claude-opus-5-5'))

    def test_key_only_in_env(self):
        for launch in self.launches():
            for argv in (launch.agent_argv, launch.resume(1)):
                self.assertNotIn(KEY, ' '.join(argv))
            self.assertNotIn(KEY, repr(launch))
            self.assertEqual([k for k, v in launch.agent_env.items() if v == KEY], list(launch.secret_env))
            self.assertFalse([k for k, v in launch.agent_env.items() if k not in launch.secret_env and KEY in v])

    def test_common_env(self):
        for launch in self.launches():
            env = launch.agent_env
            self.assertEqual((env['HTTPS_PROXY'], env['https_proxy']), (PROXY, PROXY))
            self.assertEqual((env['HOME'], env['SHELL'], env['SHLVL']), ('/work/home', '/bin/bash', '1'))
            self.assertEqual(env['BASH_ENV'], '/opt/caesrbench/bin/reminder.sh')
            self.assertTrue(env['PATH'].startswith(f'/opt/caesrbench/cli/{launch.name}/bin:'))

    def test_instruction_from_file_on_stdin(self):
        for launch in self.launches():
            argv = launch.agent_argv
            self.assertEqual(argv[:2], ['/bin/sh', '-c'])
            self.assertIn('<"$f"', argv[2])
            self.assertEqual(argv[3:5], ['wb-cli', INSTR])
            self.assertIn('caesrbench-submit', launch.resume(0)[4])

    def test_rejects_bad_inputs(self):
        for fn, extra in ((ca.gemini_cli_launch, {}), (ca.opencode_launch, {'model': OC_MODEL})):
            for bad in (dict(api_key=''), dict(api_key='a\nb'), dict(proxy_url='https://x:1'),
                        dict(instruction_path='rel.md'), dict(model='--evil'), dict(model='')):
                kw = dict(api_key=KEY, proxy_url=PROXY, instruction_path=INSTR, **extra)
                kw.update(bad)
                with self.assertRaises(ValueError, msg=(fn.__name__, bad)):
                    fn(**kw)

    def test_registered(self):
        self.assertIs(ca.LAUNCHERS['gemini'], ca.gemini_cli_launch)
        self.assertIs(ca.LAUNCHERS['opencode'], ca.opencode_launch)


class GeminiTests(unittest.TestCase):
    def test_argv(self):
        launch = gemini()
        tail = cli_tail(launch.agent_argv, 'gemini')
        self.assertEqual(tail, ['/opt/caesrbench/cli/gemini/bin/gemini', '--yolo', '--model=gemini-3.8-flash'])
        self.assertEqual(launch.model, 'gemini-3.8-flash')
        r = cli_tail(launch.resume(1), 'gemini')
        self.assertEqual(r[1:], ['--yolo', '--resume', 'latest', '--model=gemini-3.8-flash'])
        self.assertIn('--model=runtime-gemini-3.8-flash-high', gemini(reasoning_effort='high').agent_argv)

    def test_reasoning_rules(self):          # Harbor's GeminiCli._validate_reasoning_effort
        for kw in (dict(reasoning_effort='max'), dict(model='gemini-2.5-pro', reasoning_effort='low'),
                   dict(model='gemini-4-argon', reasoning_effort='medium')):
            with self.assertRaises(ValueError, msg=kw):
                gemini(**kw)
        gemini(model='gemini-4-argon', reasoning_effort='high')

    def test_env_and_settings(self):
        launch = gemini()
        env = launch.agent_env
        self.assertEqual(env['GEMINI_API_KEY'], KEY)
        self.assertEqual(launch.secret_env, ('GEMINI_API_KEY',))
        self.assertEqual((env['GEMINI_CLI_TRUST_WORKSPACE'], env['GEMINI_SANDBOX'], env['GEMINI_TELEMETRY_ENABLED']),
                         ('true', 'false', 'false'))
        self.assertFalse([k for k in env if k in ('GOOGLE_API_KEY', 'GOOGLE_GEMINI_BASE_URL', 'GOOGLE_GENAI_USE_VERTEXAI')])
        self.assertEqual(env['WB_SETTINGS_FILE'], '/work/home/.gemini/settings.json')
        self.assertEqual((env['WB_LINK'], env['WB_SESSIONS']), ('/work/home/.gemini/tmp', '/logs/agent/gemini-tmp'))
        s = json.loads(env['WB_CLI_SETTINGS'])
        self.assertEqual(s['security']['auth']['selectedType'], 'gemini-api-key')
        self.assertEqual(s['tools']['exclude'], ['google_web_search', 'web_fetch'])
        self.assertIs(s['general']['enableAutoUpdate'], False)
        self.assertIs(s['privacy']['usageStatisticsEnabled'], False)
        self.assertIs(s['telemetry']['enabled'], False)
        self.assertNotIn('modelConfigs', s)
        self.assertEqual(launch.session_logs, '/logs/agent/gemini-tmp')

    def test_s12_single_process_and_read_dirs(self):
        launch = gemini()
        env = launch.agent_env
        self.assertEqual(env['GEMINI_CLI_NO_RELAUNCH'], 'true')      # no relaunched second node process
        self.assertEqual(env['WB_READ_DIRS'].split(), list(ca.GEMINI_READ_DIRS))
        for d in ('/public', '/opt', '/tmp'):
            self.assertIn(d, ca.GEMINI_READ_DIRS)
        self.assertNotIn('/', ca.GEMINI_READ_DIRS)
        self.assertNotIn('/logs', ca.GEMINI_READ_DIRS)
        self.assertNotIn('context', json.loads(env['WB_CLI_SETTINGS']))   # settings unchanged
        self.assertIn(ca._GEMINI_DIRS, launch.agent_argv[2])
        self.assertIn(ca._GEMINI_DIRS, launch.resume(1)[2])
        self.assertEqual(launch.agent_argv[3], 'wb-cli')                  # DIAG_KILL_SCRIPT relies on it
        self.assertEqual(gemini(read_dirs=()).agent_env['WB_READ_DIRS'], '')
        for bad in (('public',), ('/a b',), ('/x*',), (None,)):
            with self.assertRaises(ValueError):
                gemini(read_dirs=bad)


class OpenCodeTests(unittest.TestCase):
    def test_model_required(self):
        with self.assertRaises(TypeError):
            ca.opencode_launch(api_key=KEY, proxy_url=PROXY, instruction_path=INSTR)
        for bad in ('kimi-k3', 'fireworks-ai/', 'mistral/x'):
            with self.assertRaises(ValueError, msg=bad):
                opencode(model=bad)
        with self.assertRaises(ValueError):
            opencode(variant='--x')

    def test_argv(self):
        launch = opencode()
        tail = cli_tail(launch.agent_argv, 'opencode')
        self.assertEqual(tail[1:], ['--model=' + OC_MODEL, 'run', '--format=json', '--thinking',
                                    '--dangerously-skip-permissions'])
        r = cli_tail(launch.resume(None), 'opencode')
        self.assertEqual(r[2:5], ['run', '--format=json', '--continue'])
        v = cli_tail(opencode(variant='high').agent_argv, 'opencode')
        self.assertEqual(flag_value(v, '--variant'), 'high')

    def test_key_names(self):
        for model, key in (('anthropic/claude-opus-5-5', 'ANTHROPIC_API_KEY'), ('openai/gpt-6.1-sol', 'OPENAI_API_KEY'),
                           ('google/gemini-3.8-flash', 'GEMINI_API_KEY'), (OC_MODEL, 'FIREWORKS_API_KEY')):
            launch = opencode(model=model)
            self.assertEqual(launch.secret_env, (key,))
            self.assertEqual(launch.agent_env[key], KEY)

    def test_env_and_config(self):
        env = opencode().agent_env
        for name in ('OPENCODE_DISABLE_AUTOUPDATE', 'OPENCODE_DISABLE_MODELS_FETCH', 'OPENCODE_DISABLE_DEFAULT_PLUGINS',
                     'OPENCODE_DISABLE_LSP_DOWNLOAD', 'OPENCODE_DISABLE_PROJECT_CONFIG'):
            self.assertEqual(env[name], '1')
        self.assertEqual(env['OPENCODE_FAKE_VCS'], 'git')
        self.assertEqual(env['XDG_DATA_HOME'], '/logs/agent/opencode/xdg-data')
        self.assertEqual(env['XDG_STATE_HOME'], '/logs/agent/opencode/xdg-state')
        cfg = json.loads(env['OPENCODE_CONFIG_CONTENT'])
        self.assertEqual(cfg['permission'], {'websearch': 'deny', 'webfetch': 'deny'})
        self.assertEqual(cfg['provider'], {'fireworks-ai': {'models': {'accounts/fireworks/models/kimi-k3': {}}}})
        self.assertEqual((cfg['autoupdate'], cfg['share'], cfg['snapshot']), (False, 'disabled', False))
        self.assertNotIn(KEY, env['OPENCODE_CONFIG_CONTENT'])


class S3bWrapperTests(unittest.TestCase):
    """Real argv with a fake CLI binary: stdin, settings file, session link, helper vars removed."""

    def run_fake(self, launch_fn, name, tmp_kw=None, **kw):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        if tmp_kw:
            kw.update(tmp_kw(tmp))
        (tmp / 'cli/bin').mkdir(parents=True)
        fake = tmp / 'cli/bin' / name
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$OUT/argv"; cat > "$OUT/stdin"; env > "$OUT/env"\n')
        fake.chmod(0o755)
        (tmp / 'instruction.md').write_text('TASK TEXT\n')
        launch = launch_fn(api_key=KEY, proxy_url=PROXY, instruction_path=str(tmp / 'instruction.md'),
                           cli_dir=str(tmp / 'cli'), logs_dir=str(tmp / 'logs'), home=str(tmp / 'home'), **kw)
        results = []
        for argv in (launch.agent_argv, launch.resume(1), launch.resume(1)):   # idempotent relaunch
            p = subprocess.run(argv, env=dict(launch.agent_env, OUT=str(tmp)), stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=30)
            self.assertEqual(p.returncode, 0, p.stderr)
            results.append(((tmp / 'argv').read_text().splitlines(), (tmp / 'stdin').read_text(),
                            (tmp / 'env').read_text().splitlines()))
        return tmp, launch, results

    def test_gemini_wrapper(self):
        def dirs(tmp):
            (tmp / 'pub').mkdir()
            (tmp / 'opt').mkdir()
            return {'read_dirs': (str(tmp / 'pub'), str(tmp / 'missing'), str(tmp / 'opt'))}
        tmp, launch, ((argv, stdin, env), (rargv, rstdin, renv), _) = self.run_fake(
            ca.gemini_cli_launch, 'gemini', tmp_kw=dirs)
        self.assertEqual(stdin, 'TASK TEXT\n')
        # one --include-directories per existing read dir (a missing one would abort the CLI)
        inc = ['--include-directories', str(tmp / 'pub'), '--include-directories', str(tmp / 'opt')]
        self.assertEqual(argv, ['--yolo', '--model=gemini-3.8-flash', *inc])
        self.assertEqual(rargv, ['--yolo', '--resume', 'latest', '--model=gemini-3.8-flash', *inc])
        self.assertIn('GEMINI_CLI_NO_RELAUNCH=true', env)
        self.assertIn('caesrbench-submit', rstdin)
        self.assertIn('GEMINI_API_KEY=' + KEY, env)
        self.assertFalse([l for l in env + renv if l.startswith('WB_')])
        settings = json.loads((tmp / 'home/.gemini/settings.json').read_text())
        self.assertEqual(settings, json.loads(launch.agent_env['WB_CLI_SETTINGS']))
        link = tmp / 'home/.gemini/tmp'
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), str(tmp / 'logs/gemini-tmp'))
        self.assertTrue((tmp / 'logs/gemini-tmp').is_dir())

    def test_opencode_wrapper(self):
        tmp, launch, ((argv, stdin, env), (rargv, rstdin, _), _) = self.run_fake(
            ca.opencode_launch, 'opencode', model='anthropic/claude-opus-5-5')
        self.assertEqual(stdin, 'TASK TEXT\n')
        self.assertEqual(argv[:3], ['--model=anthropic/claude-opus-5-5', 'run', '--format=json'])
        self.assertIn('--continue', rargv)
        self.assertIn('caesrbench-submit', rstdin)
        self.assertIn('ANTHROPIC_API_KEY=' + KEY, env)
        self.assertFalse((tmp / 'home').exists())    # nothing written by the wrapper


@unittest.skipUnless(HAVE_HARBOR, 'needs Harbor 0.25.0 interpreter')
class S3bHarborTests(unittest.TestCase):
    def test_gemini_matches_harbor(self):
        from harbor.agents.installed.gemini_cli import GeminiCli
        with tempfile.TemporaryDirectory() as tmp:
            for effort in (None, 'high'):
                h = GeminiCli(logs_dir=Path(tmp), model_name='gemini/gemini-3.8-flash', disable_web_search=True,
                              reasoning_effort=effort)
                harbor_cfg, harbor_alias = h._build_settings_config('gemini-3.8-flash', auth_type='gemini-api-key')
                ours, run_model = ca.gemini_settings('gemini-3.8-flash', effort)
                self.assertEqual(run_model, harbor_alias or 'gemini-3.8-flash')
                self.assertEqual({k: ours[k] for k in harbor_cfg}, harbor_cfg)   # Harbor's settings kept verbatim
                self.assertEqual(h.build_cli_flags(), '')

    def test_opencode_matches_harbor(self):
        import shlex as _shlex
        from harbor.agents.installed.opencode import OpenCode
        with tempfile.TemporaryDirectory() as tmp:
            for model in (OC_MODEL, 'anthropic/claude-opus-5-5', 'openai/gpt-6.1-sol', 'google/gemini-3.8-flash'):
                h = OpenCode(logs_dir=Path(tmp), model_name=model, disable_web_search=True, variant='high')
                self.assertEqual(h._execution_model_name(), model)
                self.assertEqual(h.build_cli_flags(), '--variant high')
                cmd = h._build_register_config_command()
                harbor_cfg = json.loads(_shlex.split(cmd.split('&&', 1)[1])[1])
                ours = json.loads(opencode(model=model).agent_env['OPENCODE_CONFIG_CONTENT'])
                self.assertEqual({k: ours[k] for k in harbor_cfg}, harbor_cfg)

    def test_convert_gemini(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / 'logs/gemini-tmp/work/chats'
            d.mkdir(parents=True)
            lines = [
                {'sessionId': 's1', 'projectHash': 'h', 'startTime': '2026-11-11T00:00:00Z', 'kind': 'main'},
                {'id': 'u1', 'timestamp': '2026-11-11T00:00:01Z', 'type': 'user', 'content': [{'text': 'go'}]},
                {'id': 'g1', 'timestamp': '2026-11-11T00:00:02Z', 'type': 'gemini', 'content': '', 'model': 'gemini-3.8-flash',
                 'toolCalls': [{'id': 'c1', 'name': 'run_shell_command', 'args': {'command': 'ls'}, 'status': 'success',
                                'result': [{'functionResponse': {'id': 'c1', 'name': 'run_shell_command',
                                                                 'response': {'output': 'a'}}}]}],
                 'tokens': {'input': 3, 'output': 2, 'cached': 0, 'thoughts': 0, 'tool': 0, 'total': 5}},
            ]
            (d / 'session-2026-11-11T00-00-s1.jsonl').write_text(''.join(json.dumps(l) + '\n' for l in lines))
            out = Path(tmp) / 'out'
            t = gemini().convert_trace(Path(tmp) / 'logs', out)
            self.assertTrue(t['schema_version'].startswith('ATIF'))
            self.assertEqual([c['function_name'] for s in t['steps'] for c in s.get('tool_calls') or []],
                             ['run_shell_command'])
            self.assertEqual(json.loads((out / 'trajectory.json').read_text()), t)
            self.assertIsNone(ca.convert_gemini_cli_trajectory(Path(tmp) / 'empty'))

    def test_convert_opencode(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp) / 'logs'
            logs.mkdir()
            ev = lambda t, **p: json.dumps(dict(type=t, timestamp=1794000000000, sessionID='ses_1', **p)) + '\n'
            (logs / 'agent-1.stdout').write_text(
                ev('step_start', part={}) +
                ev('tool_use', part={'type': 'tool', 'tool': 'bash', 'callID': 'c1',
                                     'state': {'input': {'command': 'ls'}, 'output': 'a'}}) +
                ev('step_finish', part={'tokens': {'input': 3, 'output': 2}, 'cost': 0.001}) + 'not json\n')
            (logs / 'agent-2.stdout').write_text(
                ev('step_start', part={}) + ev('text', part={'type': 'text', 'text': 'done'}) +
                ev('step_finish', part={'tokens': {'input': 4, 'output': 1}}))
            t = opencode().convert_trace(logs, Path(tmp) / 'out')
            self.assertEqual([c['function_name'] for s in t['steps'] for c in s.get('tool_calls') or []], ['bash'])
            self.assertEqual(t['steps'][-1]['message'], 'done')
            self.assertEqual(t['final_metrics']['total_prompt_tokens'], 7)
            u = ca.convert_opencode_trajectory(logs, None, model=OC_MODEL, instruction='TASK')
            self.assertEqual((u['steps'][0]['source'], u['steps'][0]['message']), ('user', 'TASK'))
            self.assertIsNone(ca.convert_opencode_trajectory(Path(tmp) / 'empty'))


@unittest.skipUnless(S3B_BUNDLES.is_dir() and os.access(S3B_BUNDLES, os.R_OK), 's3b bundles not built on this host')
class S3bBundleManifestTests(unittest.TestCase):
    def test_manifests(self):
        for name, version in (('gemini', '0.68.0'), ('opencode', '1.19.5')):
            d = S3B_BUNDLES / f'{name}-{version}'
            m = json.loads((d / 'bundle.json').read_text())
            self.assertEqual((m['name'], m['version'], m['entry']), (name, version, f'bin/{name}'))
            self.assertEqual(m['install_path'], f'/opt/caesrbench/cli/{name}')
            on_disk = sorted(str(p.relative_to(d)) for p in d.rglob('*') if p.is_file() and p.name != 'bundle.json')
            self.assertEqual(on_disk, sorted(m['files']))
            for rel, f in m['files'].items():
                st = (d / rel).stat()
                self.assertEqual(st.st_size, f['bytes'])
                self.assertTrue(st.st_mode & 0o004, rel)          # readable by uid 1000 (other)
                self.assertEqual(len(f['sha256']), 64)
            self.assertTrue(m['sources'] and all(s['url'].startswith('https://') and len(s['sha256']) == 64
                                                 for s in m['sources']))
            self.assertTrue(os.access(d / m['entry'], os.X_OK))
