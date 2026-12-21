"""Model-free tests of the Kimi Code CLI route: launch argv/env/config, the wrapper with a
fake CLI binary, routes/model table, the conformance record reader, the trajectory converter (Harbor's
interpreter) and the pinned bundle's manifest (when built on this host)."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

from caesrbench.agentpod import cli_adapters as ca, conformance, routes

KEY = 'sk-test-' + 'Kz4' * 10   # dummy, not a credential
PROXY = 'http://192.0.2.123:3128'
INSTR = '/work/.caesrbench/instruction.md'

try:
    import harbor  # noqa: F401
    HAVE_HARBOR = True
except ImportError:
    HAVE_HARBOR = False


def kimi(**kw):
    return ca.kimi_code_launch(api_key=KEY, proxy_url=PROXY, instruction_path=INSTR, **kw)


def tmpdir(test):
    return Path(test.enterContext(tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR') or None)))


class KimiLaunchTests(unittest.TestCase):
    def test_argv_and_resume(self):
        launch = kimi(reasoning_effort='high')
        cli = '/opt/caesrbench/cli/kimi/bin/kimi'
        argv = launch.agent_argv
        self.assertEqual(argv[:2], ['/bin/sh', '-c'])
        self.assertEqual(argv[3:], ['wb-cli', INSTR, cli, '--output-format', 'stream-json', '--model', 'kimi-k3'])
        r = launch.resume(1)
        self.assertEqual(r[3:], ['wb-cli', ca.RESUME_MESSAGE, cli, '--continue', '--output-format', 'stream-json',
                                 '--model', 'kimi-k3'])
        self.assertEqual(launch.resume(1, 'go on')[4], 'go on')
        self.assertEqual(launch.name, 'kimi')
        self.assertEqual(launch.session_logs, '/logs/agent/.kimi-code')
        self.assertIn('thinking.effort', launch.effort_via)
        self.assertIs(ca.LAUNCHERS['kimi'], ca.kimi_code_launch)

    def test_key_only_in_env(self):
        launch = kimi(model='kimi-k3.1-pro', reasoning_effort='max')
        for argv in (launch.agent_argv, launch.resume(1)):
            self.assertNotIn(KEY, ' '.join(argv))
        self.assertNotIn(KEY, repr(launch))
        self.assertEqual([k for k, v in launch.agent_env.items() if v == KEY], ['KIMI_API_KEY'])
        self.assertEqual(launch.secret_env, ('KIMI_API_KEY',))
        self.assertNotIn(KEY, launch.agent_env['WB_CLI_SETTINGS'])

    def test_env(self):
        env = kimi().agent_env
        self.assertEqual(env['HTTPS_PROXY'], PROXY)
        self.assertEqual(env['HOME'], '/work/home')
        self.assertEqual(env['SHELL'], '/bin/sh')            # login-PATH probe must not run BASH_ENV
        self.assertEqual(env['BASH_ENV'], '/opt/caesrbench/bin/reminder.sh')
        self.assertEqual(env['SHLVL'], '1')
        self.assertEqual(env['KIMI_CODE_HOME'], '/logs/agent/.kimi-code')
        self.assertEqual(env['WB_SETTINGS_FILE'], '/logs/agent/.kimi-code/config.toml')
        self.assertTrue(env['PATH'].startswith('/opt/caesrbench/cli/kimi/bin:/opt/caesrbench/cli/kimi/rg-path:'))
        for k, v in ca.KIMI_ENV.items():
            self.assertEqual(env[k], v)

    def test_config(self):
        cfg = tomllib.loads(kimi(model='kimi-k3.1-pro', reasoning_effort='high').agent_env['WB_CLI_SETTINGS'])
        self.assertEqual(cfg['default_model'], 'kimi-k3.1-pro')
        self.assertIs(cfg['telemetry'], False)
        self.assertEqual(cfg['providers'], {'moonshot': {'type': 'kimi', 'base_url': 'https://api.moonshot.ai/v1',
                                                         'api_key_env': 'KIMI_API_KEY'}})
        m = cfg['models']['kimi-k3.1-pro']
        self.assertEqual((m['provider'], m['model'], m['max_context_size']), ('moonshot', 'kimi-k3.1-pro', 1048576))
        self.assertIn('high', m['support_efforts'])
        self.assertEqual(cfg['thinking'], {'enabled': True, 'effort': 'high'})
        self.assertEqual(cfg['tools'], {'disabled': ['WebSearch', 'FetchURL']})
        self.assertNotIn('effort', tomllib.loads(kimi().agent_env['WB_CLI_SETTINGS'])['thinking'])

    def test_rejects(self):
        with self.assertRaises(ValueError):
            kimi(model='kimi-k2')                              # no metadata
        with self.assertRaises(ValueError):
            kimi(reasoning_effort='medium')                    # not in support_efforts
        with self.assertRaises(ValueError):
            ca.kimi_code_launch(api_key=KEY, proxy_url='socks5://x', instruction_path=INSTR)
        with self.assertRaises(ValueError):
            ca.kimi_code_launch(api_key='a\nb', proxy_url=PROXY, instruction_path=INSTR)


class KimiWrapperTests(unittest.TestCase):
    """The real argv with a fake ``kimi`` binary: --prompt from the file, config.toml written, helper
    variables removed, oversized instruction refused."""

    def setUp(self):
        self.tmp = tmpdir(self)
        (self.tmp / 'cli/bin').mkdir(parents=True)
        fake = self.tmp / 'cli/bin/kimi'
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$OUT/argv"; env > "$OUT/env"\n')
        fake.chmod(0o755)
        self.instr = self.tmp / 'instruction.md'
        self.launch = ca.kimi_code_launch(api_key=KEY, proxy_url=PROXY, instruction_path=str(self.instr),
                                          cli_dir=str(self.tmp / 'cli'), logs_dir=str(self.tmp / 'logs'),
                                          home=str(self.tmp / 'home'), reasoning_effort='high')

    def run_argv(self, argv):
        return subprocess.run(argv, env=dict(self.launch.agent_env, OUT=str(self.tmp)), stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=30)

    def test_wrapper(self):
        self.instr.write_text('TASK "TEXT"\n$HOME `x`\n')
        for argv in (self.launch.agent_argv, self.launch.resume(1), self.launch.resume(1)):
            p = self.run_argv(argv)
            self.assertEqual(p.returncode, 0, p.stderr)
        p = self.run_argv(self.launch.agent_argv)
        argv = (self.tmp / 'argv').read_text().split('\n')
        self.assertEqual(argv[:6], ['--output-format', 'stream-json', '--model', 'kimi-k3', '--prompt',
                                    'TASK "TEXT"'])
        self.assertEqual(argv[6], '$HOME `x`')                 # passed verbatim, no shell expansion
        env = (self.tmp / 'env').read_text().splitlines()
        self.assertIn('KIMI_API_KEY=' + KEY, env)
        self.assertFalse([line for line in env if line.startswith('WB_')])
        cfg = (self.tmp / 'logs/.kimi-code/config.toml').read_text()
        self.assertEqual(cfg, self.launch.agent_env['WB_CLI_SETTINGS'] + '\n')
        self.run_argv(self.launch.resume(1))
        rargv = (self.tmp / 'argv').read_text().splitlines()
        self.assertEqual(rargv[0], '--continue')
        self.assertIn('caesrbench-submit', ' '.join(rargv))

    def test_oversized_instruction_refused(self):
        self.instr.write_text('x' * (ca.KIMI_MAX_INSTRUCTION_BYTES + 1))
        p = self.run_argv(self.launch.agent_argv)
        self.assertEqual(p.returncode, 2)
        self.assertIn('over the --prompt argument limit', p.stderr)
        self.assertFalse((self.tmp / 'argv').exists())
        self.instr.write_text('x' * ca.KIMI_MAX_INSTRUCTION_BYTES)
        self.assertEqual(self.run_argv(self.launch.agent_argv).returncode, 0)


class KimiRouteTests(unittest.TestCase):
    def test_route(self):
        r = routes.ROUTES['kimi']
        self.assertIs(r.launcher, ca.kimi_code_launch)
        self.assertEqual((r.bundle, r.key_entry, r.hosts), ('s29/cli/kimi-code-2.6.2', 'KIMI_API_KEY',
                                                            ('api.moonshot.ai',)))
        self.assertEqual(routes.route_auth('kimi', None), ('kimi-k3', 'KIMI_API_KEY', ('api.moonshot.ai',)))
        self.assertTrue(callable(getattr(ca, r.converter)))

    def test_scored_table_unchanged(self):
        self.assertEqual(len([m for m in routes.MODELS.values() if m.route != 'claude'
                              or m.model not in ca.CLAUDE_VENDOR_ENDPOINTS]), 16)   # + the Claude Code entries and the two GPT 6.2 entries
        self.assertEqual(routes.MODELS['kimi-k3'].route, 'opencode')
        self.assertEqual(routes.MODELS['kimi-k3.1-pro'].model, 'fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro')
        self.assertFalse([m for m in routes.MODELS.values() if m.route == 'kimi'])
        self.assertFalse(set(routes.EXTRA_MODELS) & set(routes.MODELS))

    def test_extra_slugs(self):
        self.assertEqual(routes.select_model(None, None, 'kimi-k3@kimi-code')[:2], ('kimi', 'kimi-k3'))
        self.assertEqual(routes.select_model(None, None, 'kimi-k3.1-pro@kimi-code')[:2], ('kimi', 'kimi-k3.1-pro'))
        self.assertEqual(routes.select_model('kimi', 'kimi-k3.1-pro', None)[2].slug, 'kimi-k3.1-pro@kimi-code')
        with self.assertRaises(ValueError):
            routes.select_model('opencode', None, 'kimi-k3@kimi-code')
        with self.assertRaises(ValueError):
            routes.select_model('kimi', 'kimi-k9', None)
        self.assertEqual(routes.supported_efforts('kimi', 'kimi-k3'), ('low', 'high', 'max'))
        routes.check_effort('kimi', 'kimi-k3', 'high')
        with self.assertRaises(ValueError):
            routes.check_effort('kimi', 'kimi-k3', 'xhigh')
        self.assertEqual(routes.EFFORTS, ('low', 'medium', 'high', 'xhigh', 'max'))
        for m in routes.EXTRA_MODELS.values():
            if m.route != 'kimi':                  # the extra table also has Claude Code entries
                continue
            self.assertIn(m.model, ca.KIMI_MODEL_METADATA)
            self.assertTrue(set(routes.supported_efforts('kimi', m.model)) <= set(ca.KIMI_MODEL_METADATA[m.model]['support_efforts']))

    def test_real_agent_spec(self):
        tmp = tmpdir(self)
        y = tmp / 'k.yaml'
        y.write_text(f'KIMI_API_KEY: {KEY}\nOTHER: x\n')
        b = tmp / 'bundle'
        b.mkdir()
        (b / 'bundle.json').write_text(json.dumps({'name': 'kimi', 'version': '2.6.2', 'entry': 'bin/kimi',
                                                   'files': {'bin/kimi': {'sha256': '0' * 64}}}))
        spec = routes.real_agent_spec('kimi', credential_file=y, bundle_dir=b, model_slug='kimi-k3@kimi-code')
        self.assertEqual(spec.allowed_hosts, ['api.moonshot.ai'])
        self.assertEqual((spec.info['model'], spec.info['model_slug'], spec.info['reasoning_effort']),
                         ('kimi-k3', 'kimi-k3@kimi-code', 'high'))
        self.assertEqual(spec.info['credential_source'], f'{y} entry KIMI_API_KEY')
        spec.configure(spec, PROXY, {'PATH': ca.BASE_PATH})
        self.assertEqual(spec.env['KIMI_API_KEY'], KEY)
        self.assertEqual(spec.secret_env, ('KIMI_API_KEY',))
        self.assertNotIn(KEY, json.dumps(spec.info['launch']))
        y.write_text('OTHER: x\n')
        with self.assertRaises(routes.CredentialError):           # no fallback to another entry
            routes.real_agent_spec('kimi', credential_file=y, bundle_dir=b)


class KimiConformanceTests(unittest.TestCase):
    def test_records(self):
        run = tmpdir(self)
        sess = run / 'agent_logs/.kimi-code/sessions/wd_work_x/session_1/agents'
        (sess / 'main').mkdir(parents=True)
        (sess / 'agent-0').mkdir()
        line = lambda **o: json.dumps(o) + '\n'
        (sess / 'main/wire.jsonl').write_text(
            line(type='profile.bind', agentId='main', modelAlias='kimi-k3', thinkingEffort='high')
            + line(type='usage.record', agentId='main', model='kimi-k3', usage={'inputOther': 1, 'output': 1}) * 3)
        (sess / 'agent-0/wire.jsonl').write_text(
            line(type='profile.bind', thinkingEffort='low') + line(type='usage.record', model='kimi-k3.1-pro'))
        (run / 'run.json').write_text(json.dumps({'agent': 'kimi', 'agent_info': {
            'cli': 'kimi', 'model': 'kimi-k3', 'requested': {'model': 'kimi-k3', 'effort': 'high'}}}))
        o = conformance.observed_model_effort(run)
        self.assertEqual((o['status'], o['turns'], o['efforts'], o['models']), ('confirmed', 3, ['high'], ['kimi-k3']))
        self.assertEqual(o['other_models']['kimi-k3.1-pro']['kinds'], ['subagent'])


@unittest.skipUnless(HAVE_HARBOR, 'needs Harbor 0.25.0 interpreter')
class KimiConvertTests(unittest.TestCase):
    def test_convert(self):
        logs = tmpdir(self) / 'logs'
        sdir = logs / '.kimi-code/sessions/wd_work_x/session_abc'
        (sdir / 'agents/main').mkdir(parents=True)
        (sdir / 'agents/agent-0').mkdir()
        line = lambda **o: json.dumps(o) + '\n'
        ev = lambda t, **e: line(type='context.append_loop_event', time=1794591338000, event=dict(type=t, **e))
        u = {'inputOther': 60, 'output': 7, 'inputCacheRead': 40, 'inputCacheCreation': 0}
        main = (line(type='metadata', protocol_version='1.5')
                + line(type='profile.bind', modelAlias='kimi-k3', thinkingEffort='high', profileName='agent')
                + line(type='turn.prompt', turnId='0', time=1794591337000, input=[{'type': 'text', 'text': 'go'}])
                + ev('step.begin', turnId='0', step=1)
                + ev('tool.call', toolCallId='c1', name='Bash', args={'command': 'ls'})
                + ev('tool.result', toolCallId='c1', result={'output': 'a'})
                + line(type='usage.record', model='kimi-k3', usage=u)
                + ev('step.end', usage=u, finishReason='tool_use')
                + line(type='turn.ended', durationMs=10)
                # a --continue restart: second turn in the same journal
                + line(type='turn.prompt', turnId='1', time=1794591339000, input=[{'type': 'text', 'text': 'go on'}])
                + ev('step.begin', turnId='1', step=1)
                + ev('content.part', part={'type': 'text', 'text': 'done'})
                + line(type='usage.record', model='kimi-k3', usage=u)
                + ev('step.end', usage=u, finishReason='stop')
                + line(type='turn.ended', durationMs=10))
        (sdir / 'agents/main/wire.jsonl').write_text(main)
        (sdir / 'agents/agent-0/wire.jsonl').write_text(line(type='usage.record', model='kimi-k3', usage=u))
        (logs / '.kimi-code/session_index.jsonl').write_text(line(sessionId='session_abc', sessionDir=str(sdir)))
        (logs / 'agent-1.stdout').write_text(line(role='meta', type='system.version', version='2.6.2'))
        out = logs.parent / 'out'
        t = ca.convert_kimi_code_trajectory(logs, out, model='kimi-k3')
        self.assertTrue(t['schema_version'].startswith('ATIF'))
        self.assertEqual(t['agent']['version'], '2.6.2')
        self.assertEqual([c['function_name'] for s in t['steps'] for c in s.get('tool_calls') or []], ['Bash'])
        self.assertFalse([s for s in t['steps'] if s.get('is_copied_context')])      # both turns count
        self.assertEqual({s.get('reasoning_effort') for s in t['steps'] if s['source'] == 'agent'}, {'high'})
        fm = t['final_metrics']
        self.assertEqual((fm['total_prompt_tokens'], fm['total_completion_tokens']), (300, 21))   # 2 main + 1 sub
        self.assertEqual(fm['extra']['subagent_usage']['agents'], 1)
        self.assertEqual(json.loads((out / 'trajectory.json').read_text()), t)
        self.assertIsNone(ca.convert_kimi_code_trajectory(logs.parent / 'empty'))


BUNDLE = routes.bundle_root() / routes.ROUTES['kimi'].bundle


@unittest.skipUnless((BUNDLE / 'bundle.json').is_file(), 'kimi bundle not built on this host')
class KimiBundleTests(unittest.TestCase):
    def test_manifest(self):
        m = json.loads((BUNDLE / 'bundle.json').read_text())
        self.assertEqual((m['name'], m['version'], m['entry'], m['install_path']),
                         ('kimi', '2.6.2', 'bin/kimi', '/opt/caesrbench/cli/kimi'))
        on_disk = sorted(str(p.relative_to(BUNDLE)) for p in BUNDLE.rglob('*') if p.is_file() and p.name != 'bundle.json')
        self.assertEqual(on_disk, sorted(m['files']))
        for rel, f in m['files'].items():
            p = BUNDLE / rel
            self.assertFalse(p.is_symlink(), rel)
            self.assertTrue(p.stat().st_mode & 0o004, rel)
            self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), f['sha256'], rel)
        self.assertTrue(os.access(BUNDLE / 'rg-path/rg', os.X_OK))
        integ = {s.get('package'): s.get('npm_integrity') for s in m['sources']}
        self.assertTrue(integ['@moonshot-ai/kimi-code@2.6.2'].startswith('sha512-'))
        self.assertTrue(all(s['url'].startswith('https://') and len(s['sha256']) == 64 for s in m['sources']))



class KimiExitClassTests(unittest.TestCase):
    """Exit classification of the kimi route (literal stderr lines; identifiers are placeholders)."""

    SEE_LOG = 'See log: /logs/agent/.kimi-code/logs/kimi-code.log\n'

    def cls(self, stderr, rc=1, stdout=''):
        from caesrbench.agentpod import exit_class as xc
        r = xc.classify_exit('kimi', rc, stdout, stderr)
        return r['exit_class'], r['kind'], r['source']

    def line(self, msg):
        return f'error: failed to run prompt: {msg}\n' + self.SEE_LOG

    def test_account_and_auth_end_the_session(self):
        from caesrbench.agentpod import exit_class as xc
        suspended = ('provider.api_error: Your account <id> is suspended due to insufficient balance, please '
                     'recharge your account or check your plan and billing details')
        self.assertEqual(self.cls(self.line(suspended)), (xc.AUTH_ERROR, 'billing', 'kimi_record'))
        self.assertEqual(self.cls(self.line('provider.auth_error: Invalid Authentication'))[:2],
                         (xc.AUTH_ERROR, 'auth'))
        self.assertEqual(self.cls(self.line('provider.api_error: Error code: 401 - Invalid Authentication'))[:2],
                         (xc.AUTH_ERROR, 'auth'))
        self.assertEqual(self.cls(self.line('provider.api_error: status 402 Payment Required'))[:2],
                         (xc.AUTH_ERROR, 'billing'))
        self.assertEqual(self.cls(self.line('provider.api_error: status 403 permission_error'))[:2],
                         (xc.AUTH_ERROR, 'auth'))
        self.assertEqual(self.cls(self.line('provider.api_error: invalid api key'))[:2], (xc.AUTH_ERROR, 'auth'))

    def test_provider_errors_are_not_counted(self):
        from caesrbench.agentpod import exit_class as xc
        P = xc.PROVIDER_ERROR
        self.assertEqual(self.cls(self.line('provider.rate_limit: Your account <id> request reached max request '
                                            'per minute'))[:2], (P, 'rate_limit'))
        self.assertEqual(self.cls(self.line('provider.api_error: The engine is currently busy'))[:2],
                         (P, 'api_error'))
        self.assertEqual(self.cls(self.line('provider.overloaded: engine overloaded'))[:2], (P, 'overload'))
        self.assertEqual(self.cls(self.line('provider.connection_error: Connection error.'))[:2], (P, 'network'))
        # a transport failure without the prompt line: stderr text decides
        self.assertEqual(self.cls('Error: fetch failed (ECONNRESET)\n')[:2], (P, 'network'))
        self.assertEqual(self.cls(self.line('provider.api_error: status 500 Internal Server Error'))[:2],
                         (P, 'server_error'))

    def test_other_exits(self):
        from caesrbench.agentpod import exit_class as xc
        self.assertEqual(self.cls(self.line('context.overflow: too long'))[0], xc.OTHER)
        self.assertEqual(self.cls(self.line('provider.filtered: blocked'))[0], xc.OTHER)
        self.assertEqual(self.cls('', rc=0)[0], xc.FINISHED_TURN)
        self.assertEqual(self.cls('some unrelated failure\n')[0], xc.OTHER)
        # the last prompt failure wins
        self.assertEqual(self.cls(self.line('provider.rate_limit: slow down') +
                                  self.line('provider.auth_error: Invalid Authentication'))[0], xc.AUTH_ERROR)


if __name__ == '__main__':
    unittest.main()
