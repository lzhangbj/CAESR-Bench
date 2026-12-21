"""Model-free tests: gpt-6.2-sol and gpt-6.2-astra on the Codex route, and their prices."""
import importlib.util
import sys
import unittest
from pathlib import Path

from caesrbench.agentpod import cli_adapters as ca, routes

NEW = {'gpt-6.2-sol': 'GPT 6.2 Sol', 'gpt-6.2-astra': 'GPT 6.2 Astra'}


def _scores():
    path = Path(__file__).resolve().parents[2] / 'scripts' / 'agentpod_scores.py'
    spec = importlib.util.spec_from_file_location('agentpod_scores_s42', path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class FakeLiteLLM:
    """Stands in for ``litellm``: a model_cost table and register_model."""

    def __init__(self, table=None):
        self.model_cost = dict(table or {})
        self.registered = []

    def register_model(self, entries):
        print('Provider List: noise')            # LiteLLM prints this; must not reach stdout
        self.registered.append(dict(entries))
        self.model_cost.update(entries)


class Routes(unittest.TestCase):
    def test_entries(self):
        for slug, display in NEW.items():
            e = routes.MODELS[slug]
            self.assertEqual((e.display, e.route, e.model), (display, 'codex', slug))
            self.assertEqual(routes.select_model(None, None, slug)[:2], ('codex', slug))
            self.assertEqual(routes.select_model('codex', slug, None)[2], e)     # listed: no --allow-unlisted

    def test_efforts(self):
        # Not in the pinned Codex 0.167.1 catalog: the unlisted-model levels; high is accepted.
        for slug in NEW:
            self.assertNotIn(slug, routes.MODEL_EFFORTS)
            self.assertEqual(routes.supported_efforts('codex', slug), ('low', 'medium', 'high', 'xhigh'))
            routes.check_effort('codex', slug, routes.DEFAULT_EFFORT)
            with self.assertRaises(ValueError):
                routes.check_effort('codex', slug, 'max')

    def test_auth(self):
        for slug in NEW:
            self.assertEqual(routes.route_auth('codex', slug), (slug, 'OPENAI_API_KEY', ('api.openai.com',)))

    def test_scores_names_and_order(self):
        if not (Path(__file__).resolve().parents[2] / 'scripts' / 'agentpod_scores.py').is_file():
            self.skipTest('the result-table script is not part of this tree')
        sc = _scores()
        slugs = [s for s, _ in sc.MODELS]
        self.assertEqual(slugs[:5], ['gpt-6.2-sol', 'gpt-6.2-astra', 'gpt-6.1-sol', 'gpt-6-astra', 'gpt-5.6-sol'])
        for slug, display in NEW.items():
            self.assertEqual(sc.MODEL_NAMES[slug], display)
            self.assertIn((slug, display), sc.MAIN_MODELS)


class Prices(unittest.TestCase):
    def test_table(self):
        self.assertEqual(ca.CODEX_EXTRA_PRICES['gpt-6.2-sol'][:6], (2.00, 0.10, 10.00, 4.00, 0.20, 15.00))
        self.assertEqual(ca.CODEX_EXTRA_PRICES['gpt-6.2-astra'][:6], (8.00, 0.40, 40.00, 16.00, 0.80, 60.00))
        for p in ca.CODEX_EXTRA_PRICES.values():                    # assumed cache write: 1.25 x input
            self.assertEqual(p[6:], (p[0] * 1.25, p[3] * 1.25))

    def test_litellm_entry(self):
        e = ca.codex_litellm_entry('gpt-6.2-astra')
        self.assertAlmostEqual(e['input_cost_per_token'], 8e-6)
        self.assertAlmostEqual(e['cache_read_input_token_cost'], 4e-7)
        self.assertAlmostEqual(e['output_cost_per_token'], 4e-5)
        self.assertAlmostEqual(e['input_cost_per_token_above_272k_tokens'], 1.6e-5)
        self.assertAlmostEqual(e['cache_read_input_token_cost_above_272k_tokens'], 8e-7)
        self.assertAlmostEqual(e['output_cost_per_token_above_272k_tokens'], 6e-5)
        self.assertEqual(e['litellm_provider'], 'openai')

    def test_register_only_missing_and_quiet(self):
        import contextlib
        import io
        fake = FakeLiteLLM({'gpt-6.2-sol': {'input_cost_per_token': 1.0}})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            got = ca.register_codex_prices(fake)
        self.assertEqual(got, ['gpt-6.2-astra'])
        self.assertEqual(fake.model_cost['gpt-6.2-sol'], {'input_cost_per_token': 1.0})   # existing entry kept
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(ca.register_codex_prices(fake), [])                              # idempotent

    def test_real_litellm_cost(self):
        """With LiteLLM installed: the per-request cost, including the >272K tier."""
        try:
            import litellm
        except ImportError:
            self.skipTest('litellm not installed in this interpreter')
        ca.register_codex_prices(litellm)
        cases = {('gpt-6.2-sol', 1_000_000): 0.315, ('gpt-6.2-sol', 200_000): 0.09,
                 ('gpt-6.2-astra', 1_000_000): 1.26, ('gpt-6.2-astra', 200_000): 0.36}
        for (model, cached), want in cases.items():
            a, b = litellm.cost_per_token(model=model, prompt_tokens=cached + 10_000, completion_tokens=5_000,
                                          cache_read_input_tokens=cached, cache_creation_input_tokens=0)
            self.assertAlmostEqual(a + b, want, places=9)


if __name__ == '__main__':
    unittest.main()
