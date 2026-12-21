"""Claude Code on vendors' Anthropic-compatible APIs (Moonshot, DeepSeek, Fireworks, Z.ai).

Model-free. The last class launches the pinned Claude Code bundle in a loopback-only namespace
against a local stub (``claude_vendor_offline``); it is skipped when the bundle or ``unshare -rnm``
is not available.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from caesrbench.agentpod import cli_adapters as ca
from caesrbench.agentpod import conformance, exit_class, routes

KEY = 'k-dummy-not-a-credential'
PROXY = 'http://192.0.2.1:3128'
INSTR = '/work/instruction.md'
SID = '00000000-0000-4000-8000-000000000001'
# slug -> (API model, api_key.yaml entry, host, base URL)
VENDOR_SLUGS = {
    'glm-5.3-flash-claude-code': ('glm-5.3-flash', 'GLM_API_KEY', 'api.z.ai', 'https://api.z.ai/api/anthropic'),
    'deepseek-v4.1-flash-1017-claude-code': ('deepseek-flash', 'DEEPSEEK_API_KEY', 'api.deepseek.com',
                                             'https://api.deepseek.com/anthropic'),
    # served by Fireworks, not Moonshot
    'kimi-k3.1-pro-claude-code': ('accounts/fireworks/models/kimi-k3p1-pro', 'FIREWORKS_API_KEY', 'api.fireworks.ai',
                                  'https://api.fireworks.ai/inference'),
    'glm-5.3-flash-claude-code-fireworks': ('accounts/fireworks/models/glm-5p3-flash', 'FIREWORKS_API_KEY',
                                            'api.fireworks.ai', 'https://api.fireworks.ai/inference'),
}


def launch(model, effort='high'):
    return ca.claude_code_launch(api_key=KEY, proxy_url=PROXY, instruction_path=INSTR, model=model,
                                 reasoning_effort=effort, session_id=SID)


class AnthropicLaunchUnchanged(unittest.TestCase):
    def test_byte_identical_to_before_s30(self):
        """sha256 of the launches of the three Anthropic models, computed with the code before vendor routes were added."""
        out = {}
        for m in ('claude-opus-5-5', 'claude-fable-5-2', 'claude-fable-5-1'):
            for eff in (None, 'high', 'max'):
                l = ca.claude_code_launch(api_key='K-dummy', proxy_url='http://192.0.2.1:3128',
                                          instruction_path='/work/instruction.md', model=m,
                                          reasoning_effort=eff, session_id=SID)
                out[f'{m}|{eff}'] = {'argv': l.agent_argv, 'env': l.agent_env, 'resume': l.resume(1),
                                     'resume_msg': l.resume(None, 'hi'), 'secret': list(l.secret_env),
                                     'effort': l.effort, 'via': l.effort_via, 'logs': l.session_logs}
        self.assertEqual(hashlib.sha256(json.dumps(out).encode()).hexdigest(),
                         '40f993fce65c9be1dcb0ad68106256466e45c49884b231e16325a77997221690')

    def test_anthropic_models_not_vendor(self):
        for slug in ('claude-opus-5.5', 'claude-fable-5.2', 'claude-fable-5.1'):
            e = routes.MODELS[slug]
            self.assertNotIn(e.model, ca.CLAUDE_VENDOR_ENDPOINTS)
            self.assertEqual(routes.route_auth('claude', e.model), (e.model, 'ANTHROPIC_API_KEY', ('api.anthropic.com',)))


class VendorLaunch(unittest.TestCase):
    def test_entries(self):
        for slug, (model, entry, host, base) in VENDOR_SLUGS.items():
            e = routes.model_entry(slug)
            self.assertEqual((e.route, e.model), ('claude', model), slug)
            ep = ca.CLAUDE_VENDOR_ENDPOINTS[model]
            self.assertEqual((ep.key_entry, ep.host, ep.base_url), (entry, host, base))
            self.assertEqual(routes.route_auth('claude', model), (model, entry, (host,)))
            self.assertIn(host, routes.ALLOWED_HOSTS)
            self.assertEqual(routes.select_model(None, None, slug), ('claude', model, e))

    def test_env_and_argv(self):
        base = launch('claude-opus-5-5')
        for model, ep in ca.CLAUDE_VENDOR_ENDPOINTS.items():
            l = launch(model)
            env = l.agent_env
            self.assertEqual(env['ANTHROPIC_BASE_URL'], ep.base_url)
            self.assertEqual(ep.auth, 'bearer')
            self.assertEqual(env['ANTHROPIC_AUTH_TOKEN'], KEY)
            self.assertNotIn('ANTHROPIC_API_KEY', env)
            self.assertEqual(l.secret_env, ('ANTHROPIC_AUTH_TOKEN',))
            cli_model = model + ep.cli_suffix
            for k in ca.CLAUDE_MODEL_ALIAS_ENV:
                self.assertEqual(env[k], cli_model, k)
            self.assertFalse([v for k, v in env.items() if 'claude-' in v.lower() and k != 'PATH'], model)
            # Everything else of the Anthropic launch is kept (switches, hooks off, web tools off).
            for k, v in base.agent_env.items():
                if k not in ('ANTHROPIC_API_KEY', 'ANTHROPIC_MODEL'):
                    self.assertEqual(env[k], v, k)
            self.assertEqual(l.agent_argv, [cli_model if a == 'claude-opus-5-5' else a for a in base.agent_argv])
            # the documented window and output cap; nothing else is added.
            extra = set(env) - set(base.agent_env) - {'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL',
                                                      *ca.CLAUDE_MODEL_ALIAS_ENV}
            if ep.context_window:
                self.assertEqual(extra, {'CLAUDE_CODE_AUTO_COMPACT_WINDOW', 'CLAUDE_CODE_MAX_OUTPUT_TOKENS'})
                self.assertEqual(env['CLAUDE_CODE_AUTO_COMPACT_WINDOW'], str(ep.context_window))
                self.assertEqual(env['CLAUDE_CODE_MAX_OUTPUT_TOKENS'], str(ep.max_output_tokens))
                self.assertEqual(cli_model, model + '[1m]')
            else:
                self.assertEqual((extra, cli_model), (set(), model))
            self.assertIn('WebSearch,WebFetch', l.agent_argv)
            self.assertIn('--resume', l.resume(1))
            self.assertIn('output_config.effort=high', l.effort_via)
            self.assertNotIn(KEY, json.dumps(l.agent_argv + l.resume(1)))

    def test_documented_limits(self):
        want = {'kimi-k3.1-pro': (872000, 128000, 'platform.kimi.ai'),
                'deepseek-flash': (872000, 128000, 'api-docs.deepseek.com'),
                'glm-5.3-flash': (872000, 128000, 'docs.z.ai'),
                'accounts/fireworks/models/glm-5p3-flash': (872000, 128000, 'docs.z.ai'),
                'accounts/fireworks/models/kimi-k3p1-pro': (912000, 128000, 'fireworks.ai/models')}
        for model, (window, out, host) in want.items():
            ep = ca.CLAUDE_VENDOR_ENDPOINTS[model]
            self.assertEqual((ep.context_window, ep.max_output_tokens), (window, out), model)
            self.assertLessEqual(ep.max_output_tokens, ca.CLAUDE_MAX_OUTPUT_CAP)
            self.assertIn('https://' + host, ep.limits_source)
            self.assertIn('2026-11-13', ep.limits_source)
            self.assertEqual(ca.claude_vendor_limits(model)['context_window'], window)
        # kimi-k3 (no scored entry) keeps the CLI's default for an unrecognised model
        self.assertEqual(ca.claude_vendor_limits('kimi-k3'),
                         {'vendor': 'moonshot', 'base_url': 'https://api.moonshot.ai/anthropic',
                          'context_window': 200000, 'max_output_tokens': 32000, 'cli_model': 'kimi-k3',
                          'source': 'Claude Code 2.1.322 default for an unrecognised model'})
        self.assertIsNone(ca.claude_vendor_limits('claude-opus-5-5'))

    def test_kimi_on_fireworks(self):
        """the scored Kimi K3.1 Pro Claude Code entry runs on Fireworks; the Moonshot endpoint
        stays in the table for earlier evidence, unused by any entry."""
        e = routes.MODELS['kimi-k3.1-pro-claude-code']
        self.assertEqual((e.display, e.route, e.model),
                         ('Kimi K3.1 Pro (Claude Code)', 'claude', 'accounts/fireworks/models/kimi-k3p1-pro'))
        self.assertEqual(routes.route_auth('claude', e.model)[1:], ('FIREWORKS_API_KEY', ('api.fireworks.ai',)))
        lim = ca.claude_vendor_limits(e.model)
        self.assertEqual((lim['vendor'], lim['base_url'], lim['cli_model']),
                         ('fireworks', 'https://api.fireworks.ai/inference', e.model + '[1m]'))
        self.assertIn('kimi-k3.1-pro', ca.CLAUDE_VENDOR_ENDPOINTS)
        self.assertFalse([m for m in (*routes.MODELS.values(), *routes.EXTRA_MODELS.values())
                          if m.route == 'claude' and m.model == 'kimi-k3.1-pro'])
        p = ca.CLAUDE_VENDOR_PRICES[e.model]
        self.assertEqual((p.input, p.cached_input, p.output), (2.00, 0.20, 10.00))
        from caesrbench.agentpod import batch
        self.assertEqual(batch.model_routes()['kimi-k3.1-pro-claude-code'], 'claude@fireworks')

    def test_effort_only_high(self):
        for model in ca.CLAUDE_VENDOR_ENDPOINTS:
            self.assertEqual(routes.supported_efforts('claude', model), ('high',))
            routes.check_effort('claude', model, 'high')
            with self.assertRaises(ValueError):
                routes.check_effort('claude', model, 'max')
            with self.assertRaises(ValueError):
                launch(model, 'low')
        self.assertEqual(routes.supported_efforts('claude', 'claude-opus-5-5'), ('low', 'medium', 'high', 'xhigh', 'max'))

    def test_real_agent_spec_reads_vendor_entry(self):
        tmp = Path(tempfile.mkdtemp(prefix='wb-s30-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        b = tmp / 'claude'
        (b / 'bin').mkdir(parents=True)
        (b / 'bin/claude').write_text('x')
        (b / 'bundle.json').write_text(json.dumps({'name': 'claude', 'entry': 'bin/claude', 'version': '2.1.322',
                                                   'files': {'bin/claude': {'sha256': '0' * 64}}}))
        seen = []
        orig = routes.read_api_key
        routes.read_api_key = lambda path, entry: seen.append(entry) or KEY
        try:
            for slug, (model, entry, host, _) in VENDOR_SLUGS.items():
                spec = routes.real_agent_spec('claude', model=model, model_slug=slug, bundle_dir=b,
                                              credential_file=Path('/nonexistent'))
                self.assertEqual(spec.allowed_hosts, [host])
                self.assertTrue(spec.info['credential_source'].endswith('entry ' + entry))
                self.assertEqual(spec.info['model_slug'], slug)
                self.assertEqual(spec.info['vendor_context'], ca.claude_vendor_limits(model))
        finally:
            routes.read_api_key = orig
        self.assertEqual(seen, [v[1] for v in VENDOR_SLUGS.values()])


class KimiK3NotEntered(unittest.TestCase):
    def test_no_kimi_k3_claude_code_slug(self):
        # Kimi K3 is not run with Claude Code; the slug
        # kimi-k3-claude-code is off the score table and must not produce a record, so no entry has it.
        self.assertIsNone(routes.model_entry('kimi-k3-claude-code'))
        self.assertFalse([m for m in (*routes.MODELS.values(), *routes.EXTRA_MODELS.values())
                          if m.route == 'claude' and m.model == 'kimi-k3'])


class BatchGrouping(unittest.TestCase):
    def test_vendor_models_grouped_by_provider(self):
        from caesrbench.agentpod import batch
        r = batch.model_routes()
        self.assertEqual(r['claude-opus-5.5'], 'claude')
        for slug, (model, *_rest) in VENDOR_SLUGS.items():
            if slug in routes.MODELS:
                self.assertEqual(r[slug], 'claude@' + ca.CLAUDE_VENDOR_ENDPOINTS[model].vendor)


class Cost(unittest.TestCase):
    @staticmethod
    def traj(ts='2026-11-14T12:00:00Z'):
        return {'steps': [{'timestamp': ts, 'metrics': {
                    'prompt_tokens': 1_000_000 + 2_000_000 + 500_000, 'cached_tokens': 2_000_000,
                    'completion_tokens': 100_000, 'extra': {'cache_creation_input_tokens': 500_000,
                                                            'cache_read_input_tokens': 2_000_000}}},
                          {'timestamp': ts, 'source': 'user'}],
                'final_metrics': {'total_cost_usd': 0.42, 'extra': {}}}

    def test_kimi(self):
        t = ca.vendor_cost(self.traj(), 'kimi-k3')
        # 1M fresh * 3 + 2M read * 0.30 + 0.5M write * 3 + 0.1M out * 15
        self.assertAlmostEqual(t['final_metrics']['total_cost_usd'], 3 + 0.6 + 1.5 + 1.5)
        self.assertEqual(t['final_metrics']['extra']['cli_reported_cost_usd'], 0.42)
        self.assertIn('platform.kimi.ai', t['final_metrics']['extra']['price_source'])

    def test_deepseek_peak_and_off_peak(self):
        off = ca.vendor_cost(self.traj('2026-11-14T08:00:00Z'), 'deepseek-flash')    # Saturday
        peak = ca.vendor_cost(self.traj('2026-11-13T08:30:00Z'), 'deepseek-flash')   # Friday 08:30 UTC
        noon = ca.vendor_cost(self.traj('2026-11-13T12:00:00Z'), 'deepseek-flash')   # Friday 12:00 UTC
        want = 1 * 0.15 + 2 * 0.003 + 0.5 * 0.15 + 0.1 * 0.6
        self.assertAlmostEqual(off['final_metrics']['total_cost_usd'], want)
        self.assertAlmostEqual(noon['final_metrics']['total_cost_usd'], want)
        self.assertAlmostEqual(peak['final_metrics']['total_cost_usd'], 2 * want)

    def test_every_vendor_model_priced_with_source(self):
        for model in ca.CLAUDE_VENDOR_ENDPOINTS:
            p = ca.CLAUDE_VENDOR_PRICES[model]
            self.assertTrue(p.source.startswith('https://') and '2026-11-13' in p.source, model)

    def test_no_price(self):
        t = ca.vendor_cost(self.traj(), 'unknown-model')
        self.assertIsNone(t['final_metrics']['total_cost_usd'])
        self.assertEqual(t['final_metrics']['extra']['cost_source'], 'no price')
        self.assertIsNone(t['steps'][0]['metrics']['cost_usd'])

    def test_api_retries_counted(self):
        tmp = Path(tempfile.mkdtemp(prefix='wb-s30-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertIsNone(ca.claude_api_retries(tmp))
        lines = [{'type': 'system', 'subtype': 'api_retry', 'attempt': i, 'max_retries': 10,
                  'retry_delay_ms': 1000 * i, 'error_status': 429, 'error': 'rate_limit'} for i in (1, 2, 3)]
        lines.append({'type': 'system', 'subtype': 'api_retry', 'attempt': 1, 'retry_delay_ms': 500,
                      'error_status': 500})
        (tmp / 'agent-1.stdout').write_text(''.join(json.dumps(x) + '\n' for x in lines[:2]) + 'garbage\n')
        (tmp / 'agent-2.stdout').write_text(''.join(json.dumps(x) + '\n' for x in lines[2:]))
        self.assertEqual(ca.claude_api_retries(tmp), {'events': 4, 'by_status': {'429': 3, '500': 1},
                                                      'wait_seconds': 6.5})


def claude_error_stdout(status, text, label):
    """The last lines Claude Code 2.1.322 writes for an API error (shape seen offline)."""
    asst = {'type': 'assistant', 'message': {'model': '<synthetic>', 'role': 'assistant',
                                             'content': [{'type': 'text', 'text': text}]},
            'error': label, 'is_api_error_message': True, 'api_error_status': status}
    retry = {'type': 'system', 'subtype': 'api_retry', 'attempt': 1, 'max_retries': 10, 'retry_delay_ms': 548,
             'error_status': status, 'error': label}
    result = {'type': 'result', 'is_error': True, 'terminal_reason': 'api_error', 'api_error_status': status,
              'result': text}
    return ''.join(json.dumps(x, ensure_ascii=False) + '\n' for x in (retry, asst, result))


class ExitClass(unittest.TestCase):
    def cls(self, status, text, label):
        return exit_class.classify_exit('claude', 1, claude_error_stdout(status, text, label), '')

    def test_zai_no_balance_is_billing(self):
        for text in ('API Error: Request rejected (429) · [1113][Insufficient balance or no resource package. '
                     'Please recharge.][req-0000]',
                     'API Error: Request rejected (429) · 余额不足或无可用资源包,请充值。',
                     'API Error: 429 {"type":"error","error":{"type":"rate_limit_error","code":"1113","message":"x"}}'):
            r = self.cls(429, text, 'rate_limit')
            self.assertEqual((r['exit_class'], r['kind'], r['status']), ('auth_error', 'billing', 429), text)

    def test_plain_rate_limit_stays_provider_error(self):
        r = self.cls(429, 'API Error: Request rejected (429) · rate limit exceeded', 'rate_limit')
        self.assertEqual((r['exit_class'], r['kind']), ('provider_error', 'rate_limit'))
        self.assertEqual(r['cli_retry']['attempts'], 1)

    def test_other_statuses(self):
        self.assertEqual(self.cls(401, 'Not logged in · Please run /login', 'authentication_failed')['exit_class'],
                         'auth_error')
        r = self.cls(402, 'API Error: 402 insufficient balance', 'unknown')
        self.assertEqual((r['exit_class'], r['kind']), ('auth_error', 'billing'))
        r = self.cls(500, 'API Error: 500 internal server error.', 'server_error')
        self.assertEqual((r['exit_class'], r['kind']), ('provider_error', 'server_error'))
        r = self.cls(529, 'API Error: 529 overloaded', 'server_error')
        self.assertEqual((r['exit_class'], r['kind']), ('provider_error', 'overload'))


class Conformance(unittest.TestCase):
    def test_expected_hosts(self):
        class R:
            agent = 'claude'
            info = {'model': 'deepseek-flash'}
        self.assertEqual(conformance.expected_hosts(R), {'api.deepseek.com'})
        R.info = {'model': 'claude-opus-5-5'}
        self.assertEqual(conformance.expected_hosts(R), {'api.anthropic.com'})
        R.info = {'model': 'glm-5.3-flash'}
        self.assertEqual(conformance.expected_hosts(R), {'api.z.ai'})


def _offline_available():
    b = routes.bundle_root() / routes.ROUTES['claude'].bundle
    if not (b / 'bin/claude').is_file() or not shutil.which('unshare') or not shutil.which('ip'):
        return False
    try:
        return subprocess.run(['unshare', '-rnm', 'true'], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@unittest.skipUnless(_offline_available(), 'Claude Code bundle or unshare -rnm not available')
class OfflineCli(unittest.TestCase):
    """The pinned CLI against the local stub: one tool call, a resume; no other host; every request
    names the vendor model with the effort fields; no web or server tools offered."""

    def test_each_vendor_model(self):
        from caesrbench.agentpod import claude_vendor_offline as o
        tmp = Path(tempfile.mkdtemp(prefix='wb-s30-cli-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        bundle = routes.bundle_root() / routes.ROUTES['claude'].bundle
        for i, model in enumerate(ca.CLAUDE_VENDOR_ENDPOINTS):
            r = o.check(model, tmp / str(i), bundle,
                        answers=('agenth', 'ok', 'ok', 'ok'),
                        tool_calls={'agenth': ['Agent', {'description': 'look', 'prompt': 'List files.',
                                                         'subagent_type': 'general-purpose', 'model': 'haiku'}]})
            self.assertEqual([s['rc'] for s in r['inner']], [0, 0], model)
            reqs = r['requests']
            self.assertGreaterEqual(len(reqs), 4, model)           # main, sub-agent, main, resume
            self.assertEqual({q['model'] for q in reqs}, {model})     # no "[1m]" on the wire
            ep = ca.CLAUDE_VENDOR_ENDPOINTS[model]
            self.assertEqual({q['max_tokens'] for q in reqs}, {ep.max_output_tokens or 32000}, model)
            self.assertEqual({'context-1m-2025-08-07' in q['anthropic_beta'] for q in reqs}, {bool(ep.cli_suffix)})
            self.assertEqual({json.dumps(q['output_config']) for q in reqs}, {'{"effort": "high"}'})
            self.assertEqual({q['thinking']['type'] for q in reqs}, {'adaptive'})
            self.assertEqual({tuple(q['auth_headers']) for q in reqs}, {('authorization',)})
            path = '/' + ca.CLAUDE_VENDOR_ENDPOINTS[model].base_url.split('://')[1].partition('/')[2]
            self.assertTrue(all(q['path'].startswith(path.rstrip('/') + '/v1/messages') for q in reqs))
            tools = {t for q in reqs for t in q['tools']}
            self.assertFalse(tools & {'WebSearch', 'WebFetch', 'web_search', 'web_fetch', 'code_execution'})
            self.assertEqual([q['server_tools'] for q in reqs], [[]] * len(reqs))
            self.assertEqual((r['proxy_requests'], r['dns_names'], r['other_stub_requests']), ([], [], []))
            self.assertEqual(r['connect_addrs'], [f'127.0.0.1:{o.STUB_PORT}'])

    def test_compaction_point(self):
        """the stub reports a growing input size; the CLI's summary request comes at about
        the configured window minus about 33k (872k window: about 839k), not at the 200k default's ~167k."""
        from caesrbench.agentpod import claude_vendor_offline as o
        tmp = Path(tempfile.mkdtemp(prefix='wb-s30b-cli-'))
        self.addCleanup(shutil.rmtree, tmp, True)
        bundle = routes.bundle_root() / routes.ROUTES['claude'].bundle
        # deepseek-flash: 872k window; Kimi K3.1 Pro on Fireworks: 912k window
        for i, model in enumerate(('deepseek-flash', 'accounts/fireworks/models/kimi-k3p1-pro')):
            window = ca.CLAUDE_VENDOR_ENDPOINTS[model].context_window
            sizes = [100000 * k for k in range(1, 8)] + [window - 80000 + 10000 * k for k in range(1, 13)]
            r = o.check(model, tmp / str(i), bundle, answers=['tool'] * len(sizes), then='ok', resume=False,
                        input_tokens=sizes)
            qs = r['requests']
            first = next(k for k, q in enumerate(qs) if q['compaction'])
            before = qs[first - 1]['reported_input_tokens']
            self.assertTrue(window - 52000 <= before <= window, (model, before))
            self.assertFalse([q for q in qs[:first] if q['compaction']])
            self.assertEqual({q['model'] for q in qs}, {model})


if __name__ == '__main__':
    unittest.main()
