"""the batch launcher checks, per model, that the credential file has the entry the launch uses.

Model-free; only temporary fake credential files with obviously fake values (never the real file).
"""
from __future__ import annotations

import json

import pytest

from caesrbench.agentpod import batch as B
from caesrbench.agentpod.routes import MODEL_KEY_ENTRIES, MODELS, route_auth

import test_agentpod_batch as T  # noqa: E402  (the fake cell commands and the Env helper)

FAKE = 'FAKE-S27-NOT-A-KEY-0123456789'


def write_creds(path, *, drop=(), extra=''):
    entries = [e for e in T.all_entries() if e not in drop]
    path.write_text(''.join(f'{e}: {FAKE}\n' for e in entries) + extra)
    return path


def assert_no_value(env, *texts):
    blobs = ['\n'.join(env.out), *texts]
    for p in (env.state / 'plan.json', env.state / 'state.json', env.state / 'events.jsonl'):
        if p.exists():
            blobs.append(p.read_text())
    for b in blobs:
        assert FAKE not in b and FAKE[:12] not in b


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('FAKE_SCENARIO', '')
    return T.Env(tmp_path)


def test_check_entry_present(tmp_path):
    f = write_creds(tmp_path / 'k.yaml')
    res = B.credential_check(list(MODELS), f)
    assert res == {s: None for s in MODELS}


def test_check_missing_for_one_model_of_several(tmp_path):
    f = write_creds(tmp_path / 'k.yaml', drop=('ANTHROPIC_API_KEY',))
    res = B.credential_check(['gpt-6.1-sol', 'claude-opus-5.5', 'gemini-4-argon'], f)
    assert res['gpt-6.1-sol'] is None and res['gemini-4-argon'] is None
    miss = res['claude-opus-5.5']
    assert miss['entry'] == 'ANTHROPIC_API_KEY' and miss['file'] == str(f)
    assert FAKE not in json.dumps(res)


def test_model_key_entries_override_is_honoured(tmp_path):
    assert MODEL_KEY_ENTRIES[('gemini', 'gemini-3.8-flash')] == 'GEMINI_API_KEY_2'
    f = write_creds(tmp_path / 'k.yaml', drop=('GEMINI_API_KEY_2',))
    res = B.credential_check(['gemini-3.8-flash', 'gemini-4-argon', 'gemini-4-carbon'], f)
    assert res['gemini-3.8-flash']['entry'] == 'GEMINI_API_KEY_2'
    assert res['gemini-4-argon'] is None and res['gemini-4-carbon'] is None
    # the other way round: only the plain entry missing leaves gemini-3.8-flash runnable (no fallback either way)
    f2 = write_creds(tmp_path / 'k2.yaml', drop=('GEMINI_API_KEY',))
    res2 = B.credential_check(['gemini-3.8-flash', 'gemini-4-argon'], f2)
    assert res2['gemini-3.8-flash'] is None and res2['gemini-4-argon']['entry'] == 'GEMINI_API_KEY'


def test_entry_resolution_is_the_launch_one():
    for s, m in MODELS.items():
        assert route_auth(m.route, m.model)[1] in T.all_entries()


@pytest.mark.parametrize('extra', ['ANTHROPIC_API_KEY: ""\n', 'ANTHROPIC_API_KEY:\n', 'ANTHROPIC_API_KEY: "   "\n',
                                   f'ANTHROPIC_API_KEY: "{FAKE}\\n{FAKE}"\n',
                                   f'ANTHROPIC_API_KEY: |\n  {FAKE}\n  {FAKE}\n'])
def test_empty_or_multiline_value_counts_as_missing(tmp_path, extra):
    f = write_creds(tmp_path / 'k.yaml', drop=('ANTHROPIC_API_KEY',), extra=extra)
    res = B.credential_check(['claude-opus-5.5', 'gpt-6.1-sol'], f)
    assert res['claude-opus-5.5']['entry'] == 'ANTHROPIC_API_KEY' and res['gpt-6.1-sol'] is None
    assert FAKE not in json.dumps(res)


def test_unreadable_file_marks_every_model(tmp_path):
    res = B.credential_check(['gpt-6.1-sol', 'claude-opus-5.5'], tmp_path / 'absent.yaml')
    assert all(m and m['entry'] for m in res.values())


def test_plan_marks_only_the_model_without_its_entry(env, capsys):
    write_creds(env.creds, drop=('GEMINI_API_KEY_2',))
    env.record(1800, 'D1.2', 'gemini-3.8-flash', status='scored')
    plan = env.plan('D1.1,D1.2', ['gpt-6.1-sol', 'gemini-3.8-flash', 'gemini-4-argon'])   # asserts exit 0
    v = {(r['task'], r['model_slug']): r['verdict'] for r in plan['rows']}
    assert v[('D1.1', 'gemini-3.8-flash')] == B.CREDENTIAL_MISSING
    assert v[('D1.2', 'gemini-3.8-flash')] == 'recorded'          # an existing record is reported as before
    assert {v[(t, s)] for t in ('D1.1', 'D1.2') for s in ('gpt-6.1-sol', 'gemini-4-argon')} == {'runnable'}
    assert plan['credentials']['missing']['gemini-3.8-flash']['entry'] == 'GEMINI_API_KEY_2'
    assert plan['credentials']['file'] == str(env.creds)
    assert plan['totals']['cells_to_run'] == 4 and plan['totals']['skipped'][B.CREDENTIAL_MISSING] == 1
    lines = [l for l in env.out if l.startswith('CREDENTIAL ')]
    assert len(lines) == 1
    assert 'gemini-3.8-flash' in lines[0] and 'GEMINI_API_KEY_2' in lines[0] and str(env.creds) in lines[0]
    cap = capsys.readouterr()
    assert_no_value(env, cap.out, cap.err)


def test_run_launches_no_cell_of_a_model_whose_entry_disappeared(env, capsys):
    plan = env.plan('D1.1,D1.2', ['gpt-6.1-sol', 'claude-opus-5.5'])
    assert plan['totals']['cells_to_run'] == 4 and not plan['credentials']['missing']
    write_creds(env.creds, drop=('ANTHROPIC_API_KEY',))
    assert env.run() == 0
    assert {c['key'].split('/')[2] for c in env.calls('run')} == {'gpt-6.1-sol'}
    cells = env.state_cells()
    cl = [c for c in cells.values() if c['model_slug'] == 'claude-opus-5.5']
    assert len(cl) == 2 and {(c['state'], c['outcome']) for c in cl} == {('skipped', B.CREDENTIAL_MISSING)}
    lines = [l for l in env.out if l.startswith('CREDENTIAL ')]
    assert len(lines) == 1 and 'claude-opus-5.5' in lines[0] and 'ANTHROPIC_API_KEY' in lines[0]
    st = json.loads((env.state / 'state.json').read_text())
    assert not set(st['finish_order']) & {c['key'] for c in cl}
    stops = B.derive_stops(st, B.StopRules(1000, 0.8, 10))
    assert stops['infra_errors'] == 0 and not stops['models'] and not stops['all']
    assert '0 infra_error' in env.out[-1]
    assert 'skipped at launch: ' + B.CREDENTIAL_MISSING + ' 2' in B.status_text(env.state)
    cap = capsys.readouterr()
    assert_no_value(env, cap.out, cap.err)


def test_run_reports_plan_marked_model_once(env, capsys):
    write_creds(env.creds, drop=('ANTHROPIC_API_KEY',))
    env.plan('D1.1,D1.2', ['gpt-6.1-sol', 'claude-opus-5.5'])
    env.out.clear()
    assert env.run() == 0
    assert {c['key'].split('/')[2] for c in env.calls('run')} == {'gpt-6.1-sol'}
    lines = [l for l in env.out if l.startswith('CREDENTIAL ')]
    assert len(lines) == 1 and 'claude-opus-5.5' in lines[0] and 'marked in the plan' in lines[0]
    cap = capsys.readouterr()
    assert_no_value(env, cap.out, cap.err)


def test_dry_run_reports_missing_entry(env, capsys):
    env.plan('D1.1', ['gpt-6.1-sol', 'gemini-3.8-flash'])
    write_creds(env.creds, drop=('GEMINI_API_KEY_2',))
    env.out.clear()
    assert env.run(extra=['--dry']) == 0
    text = '\n'.join(env.out)
    assert 'CREDENTIAL model gemini-3.8-flash: needs entry GEMINI_API_KEY_2' in text
    assert f'not launched: 1800/D1.1/gemini-3.8-flash/all: {B.CREDENTIAL_MISSING}' in text
    assert 'totals: 1 cell(s) would launch' in text
    cap = capsys.readouterr()
    assert_no_value(env, cap.out, cap.err)
