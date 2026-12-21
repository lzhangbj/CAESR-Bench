"""Model-free tests: model and effort as the CLI itself recorded them
(``conformance.observed_model_effort``) and the ``model_effort`` item (unconfirmed is
NOT-EXERCISED, mismatch FAILs)."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from caesrbench.agentpod import cli_adapters as ca
from caesrbench.agentpod import conformance as cf

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agentpod_s9a import Q11B, write_native_codex, write_run  # noqa: E402

FW = 'fireworks-ai/accounts/fireworks/models/'
OPUS = 'claude-opus-5-5'


def base_run(d: Path, agent: str, model: str, effort: str | None = 'high') -> Path:
    d.mkdir(parents=True, exist_ok=True)
    (d / 'run.json').write_text(json.dumps({'agent': agent, 'agent_info': {
        'cli': agent, 'model': model, 'requested': {'model': model, 'effort': effort}}}))
    return d


def jsonl(path: Path, recs) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(r) + '\n' for r in recs))


def claude_turn(model=OPUS, effort='high', qs='sdk', resp_model=None, sidechain=False):
    req = {'type': 'api-request', 'querySource': qs, 'params': {'model': model}}
    if effort is not None:
        req['params']['output_config'] = {'effort': effort}
    asst = {'type': 'assistant', 'isSidechain': sidechain, 'message': {'model': resp_model or model}}
    if effort is not None:
        asst['effort'] = effort
    return [req, asst]


def claude_session(d: Path, turns, extra=(), name='s1.jsonl'):
    recs = [r for t in turns for r in t] + list(extra)
    jsonl(d / 'agent_logs/sessions/projects/-work' / name, recs)


def gemini_request(model='gemini-4-carbon', level='HIGH', method='streamGenerateContent', rid='a'):
    body = {'contents': [], 'generationConfig': {}}
    if level is not None:
        body['generationConfig']['thinkingConfig'] = {'includeThoughts': True, 'thinkingLevel': level}
    return {'type': 'network', 'payload': {
        'id': rid, 'method': 'POST', 'pending': True, 'body': json.dumps(body),
        'url': f'https://generativelanguage.googleapis.com/v1beta/models/{model}:{method}?alt=sse',
        'headers': {'x-goog-api-key': '[REDACTED]'}}}


def opencode_db(d: Path, messages, parents=None):
    db = d / 'agent_logs/opencode/xdg-data/opencode/opencode.db'
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.execute('create table session (id text primary key, parent_id text)')
    con.execute('create table message (id text primary key, session_id text, time_created integer, data text)')
    for sid, parent in (parents or {'s1': None}).items():
        con.execute('insert into session values (?, ?)', (sid, parent))
    for i, (sid, data) in enumerate(messages):
        con.execute('insert into message values (?, ?, ?, ?)', (f'm{i}', sid, i, json.dumps(data)))
    con.commit()
    con.close()


def oc_assistant(model=FW + 'kimi-k3', variant='high'):
    prov, _, mid = model.partition('/')
    return {'role': 'assistant', 'providerID': prov, 'modelID': mid, 'variant': variant}


class ObservedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='wb-ap-s9c-'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def obs(self, d, **kw):
        return cf.observed_model_effort(d, **kw)

    # ------------------------------------------------------------ Claude Code
    def test_claude_all_high_confirmed(self):
        d = base_run(self.tmp / 'c', 'claude', OPUS)
        claude_session(d, [claude_turn(), claude_turn(), claude_turn()])
        o = self.obs(d)
        self.assertEqual(o['status'], 'confirmed', o)
        self.assertEqual((o['efforts'], o['models'], o['turns']), (['high'], [OPUS], 6))
        self.assertEqual(o['other_models'], {})
        self.assertTrue(any('api-request' in s for s in o['source']['records']))

    def test_claude_one_turn_medium_mismatch(self):
        d = base_run(self.tmp / 'c', 'claude', OPUS)
        claude_session(d, [claude_turn(), claude_turn(effort='medium'), claude_turn()])
        o = self.obs(d)
        self.assertEqual(o['status'], 'mismatch')
        self.assertEqual(o['efforts'], ['high', 'medium'])
        self.assertIn("'medium'", o['reason'])

    def test_claude_no_effort_field_unconfirmed(self):
        d = base_run(self.tmp / 'c', 'claude', OPUS)
        claude_session(d, [claude_turn(), claude_turn(effort=None)])
        o = self.obs(d)
        self.assertEqual(o['status'], 'unconfirmed')
        self.assertEqual(o['counts']['without_effort'], 2)

    def test_claude_wrong_model_mismatch(self):
        d = base_run(self.tmp / 'c', 'claude', OPUS)
        claude_session(d, [claude_turn(), claude_turn(model='claude-fable-5-1')])   # e.g. a fallback model
        self.assertEqual(self.obs(d)['status'], 'mismatch')
        # the server reporting another model than was sent is a mismatch as well
        claude_session(d, [claude_turn(resp_model='claude-fable-5-2')])
        self.assertEqual(self.obs(d)['status'], 'mismatch')

    def test_claude_side_models_reported_not_ignored(self):
        d = base_run(self.tmp / 'c', 'claude', OPUS)
        side = claude_turn(model='claude-haiku-4-5', effort=None, qs='generate_session_title')[:1]
        cost = {'type': 'cost-state', 'modelUsage': {OPUS: {}, 'claude-haiku-4-5': {}, 'claude-mini-x': {}}}
        claude_session(d, [claude_turn(), side], extra=[cost])
        o = self.obs(d)
        self.assertEqual(o['status'], 'confirmed', o)
        self.assertEqual(sorted(o['other_models']), ['claude-haiku-4-5', 'claude-mini-x'])
        self.assertEqual(o['other_models']['claude-haiku-4-5']['kinds'], ['querySource=generate_session_title'])
        self.assertEqual(o['other_models']['claude-mini-x']['kinds'], ['side'])
        # a request of another model WITHOUT a querySource cannot be told apart: checked, mismatch
        claude_session(d, [claude_turn(), claude_turn(model='claude-haiku-4-5', qs=None)])
        self.assertEqual(self.obs(d)['status'], 'mismatch')

    def test_claude_subagent_file_separate(self):
        d = base_run(self.tmp / 'c', 'claude', OPUS)
        claude_session(d, [claude_turn()])
        jsonl(d / 'agent_logs/sessions/projects/-work/s1/subagents/agent-1.jsonl',
              claude_turn(model='claude-haiku-4-5', effort='low', qs='agent:custom', sidechain=True))
        o = self.obs(d)
        self.assertEqual(o['status'], 'confirmed')
        self.assertEqual(o['other_models']['claude-haiku-4-5']['kinds'], ['subagent'])

    def test_claude_synthetic_records_skipped(self):
        d = base_run(self.tmp / 'c', 'claude', OPUS)
        claude_session(d, [claude_turn()], extra=[{'type': 'assistant', 'message': {'model': '<synthetic>'}}])
        self.assertEqual(self.obs(d)['status'], 'confirmed')

    def test_nothing_readable_unconfirmed(self):
        for agent, model in (('claude', OPUS), ('codex', 'gpt-6.1-sol'), ('gemini', 'gemini-4-carbon'),
                             ('opencode', FW + 'kimi-k3')):
            o = self.obs(base_run(self.tmp / agent, agent, model))
            self.assertEqual(o['status'], 'unconfirmed', agent)
            self.assertEqual(o['turns'], 0)
            self.assertTrue(o['reason'])

    def test_requested_values(self):
        d = base_run(self.tmp / 'c', 'claude', OPUS, effort=None)     # no requested effort: high
        claude_session(d, [claude_turn(effort='medium')])
        o = self.obs(d)
        self.assertEqual((o['requested']['effort'], o['status']), ('high', 'mismatch'))
        self.assertEqual(self.obs(d, expect_effort='medium')['status'], 'confirmed')
        self.assertEqual(self.obs(d, expect_effort='medium', expect_model='claude-fable-5-1')['status'],
                         'mismatch')

    # ------------------------------------------------------------------ Codex
    def test_codex(self):
        d = base_run(self.tmp / 'x', 'codex', 'gpt-6.1-sol')
        write_native_codex(d, [('gpt-6.1-sol', 'high')] * 3)
        o = self.obs(d)
        self.assertEqual((o['status'], o['turns']), ('confirmed', 3))
        write_native_codex(d, [('gpt-6.1-sol', 'high'), ('gpt-6.1-sol', 'medium')])
        self.assertEqual(self.obs(d)['status'], 'mismatch')
        write_native_codex(d, [('gpt-6.1-sol', 'high'), ('gpt-6.1-sol', None)])    # no effort field
        self.assertEqual(self.obs(d)['status'], 'unconfirmed')
        write_native_codex(d, [('gpt-6-astra', 'high')])
        self.assertEqual(self.obs(d)['status'], 'mismatch')
        write_native_codex(d, [(None, 'high')])
        self.assertEqual(self.obs(d)['status'], 'unconfirmed')

    def test_codex_subagent_rollout_separate(self):
        d = base_run(self.tmp / 'x', 'codex', 'gpt-6.1-sol')
        write_native_codex(d, [('gpt-6.1-sol', 'high')])
        jsonl(d / 'agent_logs/sessions/2026/11/11/rollout-sub.jsonl', [
            {'type': 'session_meta', 'payload': {'source': {'subagent': {'thread_spawn': {}}}}},
            {'type': 'turn_context', 'payload': {'model': 'gpt-6-mini', 'effort': 'low'}}])
        o = self.obs(d)
        self.assertEqual(o['status'], 'confirmed', o)
        self.assertEqual(o['other_models']['gpt-6-mini']['kinds'], ['subagent'])

    # ------------------------------------------------------------- Gemini CLI
    def test_gemini(self):
        d = base_run(self.tmp / 'g', 'gemini', 'gemini-4-carbon')
        act = d / 'agent_logs' / cf.GEMINI_ACTIVITY_LOG
        jsonl(act, [gemini_request(rid='a'), gemini_request(rid='a') | {'type': 'network'},
                    gemini_request(rid='b'), {'type': 'console', 'payload': {'content': 'x'}}])
        o = self.obs(d)
        self.assertEqual((o['status'], o['turns'], o['efforts']), ('confirmed', 2, ['high']), o)
        jsonl(act, [gemini_request(rid='a'), gemini_request(level='LOW', rid='b')])
        self.assertEqual(self.obs(d)['status'], 'mismatch')
        jsonl(act, [gemini_request(rid='a'), gemini_request(level=None, rid='b')])
        self.assertEqual(self.obs(d)['status'], 'unconfirmed')
        jsonl(act, [gemini_request(model='gemini-3.8-flash', rid='a')])
        self.assertEqual(self.obs(d)['status'], 'mismatch')

    def test_gemini_side_calls_and_chat_models(self):
        d = base_run(self.tmp / 'g', 'gemini', 'gemini-4-carbon')
        jsonl(d / 'agent_logs' / cf.GEMINI_ACTIVITY_LOG, [
            gemini_request(rid='a'),
            gemini_request(model='gemini-3.8-flash-lite', level=None, method='generateContent', rid='b')])
        chat = d / 'agent_logs/gemini-tmp/work/chats/session-1.jsonl'
        jsonl(chat, [{'sessionId': 's', 'kind': 'main'}, {'type': 'user'},
                     {'type': 'gemini', 'model': 'gemini-4-carbon'}])
        o = self.obs(d)
        self.assertEqual(o['status'], 'confirmed', o)
        self.assertEqual(o['other_models']['gemini-3.8-flash-lite']['kinds'], ['side:generateContent'])
        self.assertEqual(o['counts']['model_only_records'], 1)
        # the chat record shows another model for a main reply (e.g. a fallback): mismatch
        jsonl(chat, [{'sessionId': 's', 'kind': 'main'}, {'type': 'gemini', 'model': 'gemini-3.8-flash'}])
        self.assertEqual(self.obs(d)['status'], 'mismatch')

    def test_gemini_without_activity_log_unconfirmed(self):
        d = base_run(self.tmp / 'g', 'gemini', 'gemini-4-carbon')
        jsonl(d / 'agent_logs/gemini-tmp/work/chats/session-1.jsonl', [{'type': 'gemini', 'model': 'gemini-4-carbon'}])
        o = self.obs(d)
        self.assertEqual(o['status'], 'unconfirmed')
        self.assertIn('thinking level', o['reason'])

    def test_gemini_activity_log_off_by_default(self):
        kw = dict(api_key='dummy-key-123456', proxy_url='http://192.0.2.1:3128', instruction_path='/w/i.md',
                  model='gemini-4-carbon', reasoning_effort='high', logs_dir='/logs/agent')
        launch = ca.gemini_cli_launch(**kw)
        self.assertNotIn('GEMINI_CLI_ACTIVITY_LOG_TARGET', launch.agent_env)
        self.assertNotIn('GEMINI_CLI_ACTIVITY_LOG_TARGET', ' '.join(launch.agent_argv))
        diag = ca.gemini_cli_launch(**kw, activity_log=True)       # diagnostic (wire check) only
        self.assertEqual(diag.agent_env['GEMINI_CLI_ACTIVITY_LOG_TARGET'], '/logs/agent/' + cf.GEMINI_ACTIVITY_LOG)
        self.assertEqual(ca.GEMINI_ACTIVITY_LOG, cf.GEMINI_ACTIVITY_LOG)
        self.assertEqual({k: v for k, v in diag.agent_env.items() if k != 'GEMINI_CLI_ACTIVITY_LOG_TARGET'},
                         launch.agent_env)
        self.assertEqual(diag.agent_argv, launch.agent_argv)

    # --------------------------------------------------------------- OpenCode
    def test_opencode_variant_is_not_proof(self):
        d = base_run(self.tmp / 'o', 'opencode', FW + 'kimi-k3')
        opencode_db(d, [('s1', {'role': 'user'}), ('s1', oc_assistant()), ('s1', oc_assistant())])
        o = self.obs(d)
        self.assertEqual((o['status'], o['efforts'], o['turns']), ('unconfirmed', ['high'], 2), o)
        self.assertIn('variant', o['reason'])

    def test_opencode_mismatch(self):
        d = base_run(self.tmp / 'o', 'opencode', FW + 'kimi-k3')
        opencode_db(d, [('s1', oc_assistant()), ('s1', oc_assistant(variant='medium'))])
        self.assertEqual(self.obs(d)['status'], 'mismatch')
        d = base_run(self.tmp / 'o2', 'opencode', FW + 'kimi-k3')
        opencode_db(d, [('s1', oc_assistant(model=FW + 'glm-5p3-flash'))])
        self.assertEqual(self.obs(d)['status'], 'mismatch')
        d = base_run(self.tmp / 'o3', 'opencode', FW + 'kimi-k3')
        opencode_db(d, [('s1', oc_assistant()), ('s2', oc_assistant(model=FW + 'glm-5p3-flash'))],
                    parents={'s1': None, 's2': 's1'})
        o = self.obs(d)
        self.assertEqual(o['status'], 'unconfirmed')
        self.assertEqual(o['other_models'][FW + 'glm-5p3-flash']['kinds'], ['subagent'])

    # ---------------------------------------------------------------- the item
    def test_item_outcomes(self):
        _, st = self._check(write_run(self.tmp / 'ok'))
        self.assertEqual(st, 'PASS')                                   # confirmed
        d = write_run(self.tmp / 'noeff', native=False)
        write_native_codex(d, [('gpt-6.1-sol', None)])
        out, st = self._check(d)
        self.assertEqual(st, 'NOT-EXERCISED')                          # unconfirmed: visible, not a failure
        self.assertIn('unconfirmed', out['items']['model_effort']['detail'])
        self.assertTrue(out['ok'])
        out, st = self._check(write_run(self.tmp / 'none', native=False))
        self.assertEqual(st, 'NOT-EXERCISED')
        out, st = self._check(write_run(self.tmp / 'oc', agent='opencode'))
        self.assertEqual(st, 'NOT-EXERCISED')
        d = write_run(self.tmp / 'mm', native=False)
        write_native_codex(d, [('gpt-6.1-sol', 'high'), ('gpt-6.1-sol', 'medium')])
        out, st = self._check(d)
        self.assertEqual(st, 'FAIL')                                   # mismatch
        self.assertIn('mismatch', out['items']['model_effort']['detail'])
        self.assertFalse(out['ok'])
        d = write_run(self.tmp / 'lm', native=False, info__model='gpt-6-astra')
        self.assertEqual(self._check(d)[1], 'FAIL')                    # launched another model

    def test_fake_agent_not_exercised(self):
        d = write_run(self.tmp / 'fake', agent='fake', info__secret_env_names=[], run__key_scan_run_dir=None)
        self.assertEqual(self._check(d)[1], 'NOT-EXERCISED')
        self.assertEqual(self.obs(d)['status'], 'unconfirmed')

    def _check(self, d):
        out = cf.check(d)
        return out, out['items']['model_effort']['status']

    def test_script_observed(self):
        script = Path(__file__).resolve().parents[2] / 'scripts' / 'agentpod_conformance.py'
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        p = subprocess.run([sys.executable, str(script), str(write_run(self.tmp / 'ok')), '--observed'],
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)['status'], 'confirmed')
        p = subprocess.run([sys.executable, str(script), str(write_run(self.tmp / 'ok')), '--observed',
                            '--expect-effort', 'medium'], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)['status'], 'mismatch')

    @unittest.skipUnless((Q11B / 'run.json').is_file(), 'c1-q11b evidence not on this host')
    def test_q11b_real_claude_run_ran_at_medium(self):
        o = self.obs(Q11B)
        self.assertEqual((o['status'], o['efforts'], o['models']), ('mismatch', ['medium'], [OPUS]))
        self.assertEqual(self.obs(Q11B, expect_effort='medium')['status'], 'confirmed')
        self.assertGreater(o['turns'], 100)


if __name__ == '__main__':
    unittest.main()
