"""Tests for the batch launcher (caesrbench.agentpod.batch, scripts/agentpod_batch.py).

Model-free and cluster-free: every cell command is the fake ``agentpod_batch_fake_cell.py``.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from caesrbench.agentpod import batch as B

ROOT = Path(__file__).resolve().parents[2]
FAKE = Path(__file__).with_name('agentpod_batch_fake_cell.py')
COMMIT = 'a' * 40
GPT = ['gpt-6.1-sol', 'gpt-6-astra', 'gpt-5.6-sol']          # route codex
CLAUDE = ['claude-opus-5.5', 'claude-fable-5.2']             # route claude


def all_entries():
    from caesrbench.agentpod.routes import MODELS, route_auth
    return sorted({route_auth(m.route, m.model)[1] for m in MODELS.values()})


class Env:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.records = tmp / 'records'
        self.state = tmp / 'state'
        self.cg = tmp / 'cgroup'
        self.cg.mkdir()
        self.set_memory(100)
        (self.cg / 'memory.max').write_text('1000000\n')
        (self.cg / 'cpu.pressure').write_text('some avg10=0.00 avg60=0.00 avg300=0.00 total=1\n'
                                              'full avg10=0.00 avg60=0.00 avg300=0.00 total=1\n')
        self.table = tmp / 'table.json'
        cmd = {'argv': [sys.executable, '-B', str(FAKE)], 'node_flag': True}
        self.table.write_text(json.dumps({c: {**cmd, 'eval_attempt_flag': c == 'C2'} for c in ('C1', 'C2')}))
        self.scenario = {'root': str(tmp), 'default': {}, 'cells': {}}
        # a fake credential file with every entry name the models need (never the real file)
        self.creds = tmp / 'fake_api_key.yaml'
        self.creds.write_text(''.join(f'{e}: fake-value-not-a-key\n' for e in all_entries()))
        self.out = []

    def set_memory(self, anon):
        (self.cg / 'memory.stat').write_text(f'anon {anon}\nfile 5\nshmem 0\nslab 0\n')

    def write_scenario(self):
        p = self.tmp / 'scenario.json'
        p.write_text(json.dumps(self.scenario))
        os.environ['FAKE_SCENARIO'] = str(p)

    def cell(self, key, **kw):
        self.scenario['cells'][key] = kw

    def record(self, budget, task, slug, **kw):
        p = self.records / str(budget) / task / f'{slug}.json'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({'started_utc': B.utc(), 'updated_utc': B.utc(), 'attempt': 1, **kw}))

    def common(self):
        return ['--repo', str(ROOT), '--records-root', str(self.records), '--node', 'node1',
                '--command-table', str(self.table), '--jobs', '4', '--credential-file', str(self.creds)]

    def plan(self, tasks, slugs, budgets='1800', phase='all', extra=()):
        self.write_scenario()
        code = B.main(['plan', '--name', 't', '--state-dir', str(self.state), *self.common(), '--tasks', tasks,
                       '--model-slugs', ','.join(slugs), '--budgets', budgets, '--phase', phase, *extra],
                      out=self.out.append)
        assert code == 0, self.out
        return json.loads((self.state / 'plan.json').read_text())

    def run_args(self, gpus=8, pods=16, cells=4, per_model=4, cost=1000, unpriced=10, extra=()):
        return ['run', '--plan', str(self.state / 'plan.json'), *self.common(), '--commit', COMMIT,
                '--max-gpus', str(gpus), '--max-pods', str(pods), '--max-cells', str(cells),
                '--max-per-model', str(per_model), '--max-cost-usd', str(cost), '--max-unpriced', str(unpriced),
                '--poll-seconds', '0.05', '--cgroup-root', str(self.cg), '--scratch-path', str(self.tmp),
                '--root-path', str(self.tmp), '--min-scratch-free-gib', '0', *extra]

    def run(self, **kw):
        self.write_scenario()
        code = B.main(self.run_args(**kw), out=self.out.append)
        return code

    def events(self, kind=None):
        p = self.state / 'events.jsonl'
        ev = [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []
        return [e for e in ev if kind is None or e['event'] == kind]

    def calls(self, mode=None):
        p = self.tmp / 'calls.jsonl'
        c = [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []
        return [x for x in c if mode is None or x['mode'] == mode]

    def state_cells(self):
        return json.loads((self.state / 'state.json').read_text())['cells']

    def intervals(self):
        ev = [json.loads(l) for l in (self.tmp / 'intervals.jsonl').read_text().splitlines()]
        start = {e['key']: e for e in ev if e['ev'] == 'start'}
        return [(start[e['key']]['t'], e['t'], start[e['key']]) for e in ev if e['ev'] == 'end']


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('FAKE_SCENARIO', '')
    return Env(tmp_path)


def peak(intervals, f):
    """max over time of sum(f(cell)) for cells running at that time."""
    pts = sorted({t for a, b, _ in intervals for t in (a, b)})
    return max(sum(f(c) for a, b, c in intervals if a <= t < b) for t in pts)


def test_limits_never_exceeded(env):
    slugs = GPT + CLAUDE[:1]
    env.scenario['default'] = {'sleep': 0.4}
    env.cell('1800/D1.1/gpt-6.1-sol', dev_gpus=2, dev_pods=3)
    env.cell('1800/D1.2/gpt-6-astra', eval_gpus=3, eval_pods=1)
    env.cell('1800/D4.1/claude-opus-5.5', dev_gpus=2, dev_pods=2)
    plan = env.plan('D1.1,D1.2,D4.1', slugs)
    assert plan['totals']['cells_to_run'] == 12
    assert env.run(gpus=4, pods=6, cells=3, per_model=1) == 0
    iv = env.intervals()
    assert len(iv) == 12
    assert peak(iv, lambda c: c['gpus']) <= 4
    assert peak(iv, lambda c: c['pods']) <= 6
    assert peak(iv, lambda c: 1) <= 3
    for s in slugs:
        assert peak(iv, lambda c, s=s: c['model'] == s) <= 1
    assert all(c['outcome'] == 'scored' for c in env.state_cells().values())
    # every run got the batch commit and this machine's node
    assert {(c['commit'], c['node']) for c in env.calls('run')} == {(COMMIT, 'node1')}


def test_launcher_counts_max_of_both_phases(env):
    env.cell('1800/D1.1/gpt-6.1-sol', dev_gpus=1, eval_gpus=3)
    env.plan('D1.1', ['gpt-6.1-sol'])
    row = json.loads((env.state / 'plan.json').read_text())['rows'][0]
    assert B.needs(row['wb_plan'], 'all') == (3, 2)
    assert B.needs(row['wb_plan'], 'dev') == (1, 2)
    assert B.needs(row['wb_plan'], 'eval') == (3, 1)


def test_order_round_robin_and_budget_first():
    cells = [{'model_slug': s, 'budget': b, 'task': t, 'phase': 'all', 'route': 'x'}
             for b in (3600, 1800) for t in ('D1.2', 'D1.1') for s in ('m2', 'm1')]
    rr = B.order_cells(cells, 'model-round-robin', ['m1', 'm2'])
    assert [c['model_slug'] for c in rr] == ['m1', 'm2'] * 4
    assert [(c['budget'], c['task']) for c in rr[:4]] == [(1800, 'D1.1'), (1800, 'D1.1'), (1800, 'D1.2'),
                                                          (1800, 'D1.2')]
    bf = B.order_cells(cells, 'budget', ['m1', 'm2'])
    assert [c['budget'] for c in bf] == [1800] * 4 + [3600] * 4
    assert [c['model_slug'] for c in bf[:2]] == ['m1', 'm2']


def test_launch_interval_spaces_the_launches(env):
    # --launch-interval-seconds: a wave does not create all its Pods at once
    env.scenario['default'] = {'sleep': 0.05}
    env.plan('D1.1,D1.2', GPT[:2])
    assert env.run(cells=4, per_model=4, extra=('--launch-interval-seconds', '0.4')) == 0
    starts = sorted(iv[0] for iv in env.intervals())
    assert len(starts) == 4
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert all(g >= 0.35 for g in gaps), gaps
    assert all(c['outcome'] == 'scored' for c in env.state_cells().values())
    # the default (0) keeps today's behaviour: launches are not spaced
    assert env.run_args()[-1] != '--launch-interval-seconds'
    assert B.main([*env.run_args(extra=('--launch-interval-seconds', '-1'))], out=env.out.append) == 2


def test_launch_order_in_a_run_is_round_robin(env):
    env.scenario['default'] = {'sleep': 0.05}
    env.plan('D1.1,D1.2', GPT[:2])
    assert env.run(cells=1) == 0
    order = [e['cell'] for e in env.events('launch')]
    assert [k.split('/')[2] for k in order] == ['gpt-6.1-sol', 'gpt-6-astra'] * 2


def test_cost_stop_at_fraction(env):
    env.scenario['default'] = {'sleep': 0.05, 'cost': 1.0}
    env.plan('D1.1,D1.2,D1.3', GPT[:2])
    assert env.run(cells=1, cost=2.5) == 0             # stop at >= 2.0
    st = env.state_cells()
    assert len(env.calls('run')) == 2
    assert sum(c.get('cost_usd') or 0 for c in st.values()) == 2.0
    assert any('cost 2.00 USD' in e['all'][0] for e in env.events('stops'))
    text = B.status_text(env.state)
    assert 'cost so far: 2.00 USD over 2 priced' in text and 'STOP all' in text and 'remaining (not launched): 4' in text


def test_running_cells_finish_after_cost_stop(env):
    env.scenario['default'] = {'sleep': 0.6, 'cost': 5.0}
    env.plan('D1.1,D1.2', GPT[:2])
    assert env.run(cells=2, cost=1) == 0
    st = env.state_cells()
    assert len(st) == 2 and all(c['outcome'] == 'scored' for c in st.values())


def test_unpriced_stop(env):
    env.scenario['default'] = {'sleep': 0.05, 'cost': None}
    env.plan('D1.1,D1.2,D1.3', GPT[:1])
    assert env.run(cells=1, unpriced=1) == 0
    st = env.state_cells()
    assert len(st) == 2 and all(c['priced'] is False for c in st.values())
    assert 'unpriced' in B.status_text(env.state)


def test_eval_phase_is_not_priced(env):
    env.scenario['default'] = {'sleep': 0.05, 'cost': None}
    env.record(1800, 'D1.1', 'gpt-6.1-sol', status='submitted_eval_pending', commit=COMMIT)
    env.plan('D1.1', GPT[:1], phase='eval')
    assert env.run(cells=1, unpriced=0) == 0
    c = env.state_cells()['1800/D1.1/gpt-6.1-sol/eval']
    assert c['outcome'] == 'scored' and c['priced'] is None
    assert env.calls('run')[0]['phase'] == 'eval' and env.calls('run')[0]['commit'] is None


def test_eval_phase_refuses_other_commit(env):
    env.record(1800, 'D1.1', 'gpt-6.1-sol', status='submitted_eval_pending', commit='b' * 40)
    env.plan('D1.1', GPT[:1], phase='eval')
    assert env.run(cells=1) == 0
    assert env.calls('run') == []
    assert env.state_cells()['1800/D1.1/gpt-6.1-sol/eval']['outcome'] == 'commit_mismatch'


def test_run_refuses_commit_other_than_plan(env):
    env.plan('D1.1', GPT[:1], extra=['--commit', 'b' * 40])
    assert env.run() == 2
    assert 'differs from the plan' in env.out[-1]


def test_model_stop_on_consecutive_errors(env):
    env.scenario['default'] = {'sleep': 0.05}
    for t in ('D1.1', 'D1.2', 'D1.3'):
        env.cell(f'1800/{t}/gpt-6.1-sol', status='error')
        env.cell(f'1800/{t}/claude-opus-5.5', exit=1, status='in_progress')
    env.plan('D1.1,D1.2,D1.3', ['gpt-6.1-sol', 'gpt-6-astra', 'claude-opus-5.5'])
    assert env.run(cells=1) == 0
    runs = [c['key'] for c in env.calls('run')]
    assert sum(k.endswith('gpt-6.1-sol') for k in runs) == 2
    assert sum(k.endswith('claude-opus-5.5') for k in runs) == 2
    assert sum(k.endswith('gpt-6-astra') for k in runs) == 3
    st = env.state_cells()
    failed = st['1800/D1.1/claude-opus-5.5/all']
    assert failed['outcome'] == 'command_failed' and failed['exit_code'] == 1
    assert any('fake cell done' in l for l in failed['tail'])
    text = B.status_text(env.state)
    assert 'STOP model gpt-6.1-sol' in text and 'STOP model claude-opus-5.5' in text


def test_route_stop_after_m_models(env):
    env.scenario['default'] = {'sleep': 0.05}
    for s in GPT[:2]:
        for t in ('D1.1', 'D1.2'):
            env.cell(f'1800/{t}/{s}', status='error')
    env.plan('D1.1,D1.2', GPT + ['claude-opus-5.5'])
    # gpt-5.6-sol is last in round-robin order inside each task: by then both other codex models failed twice
    assert env.run(cells=1, extra=['--route-models', '2']) == 0
    runs = [c['key'] for c in env.calls('run')]
    assert sum(k.endswith('gpt-5.6-sol') for k in runs) == 1      # D1.1 ran before the route stop
    assert sum(k.endswith('claude-opus-5.5') for k in runs) == 2
    assert 'STOP route codex' in B.status_text(env.state)


def test_infra_errors_do_not_stop_a_model_but_stop_everything_past_the_limit(env):
    env.scenario['default'] = {'sleep': 0.05, 'status': 'infra_error'}
    env.plan('D1.1,D1.2,D1.3,D1.4', GPT[:1])
    assert env.run(cells=1, extra=['--max-infra-errors', '2']) == 0
    assert len(env.calls('run')) == 3
    text = B.status_text(env.state)
    assert 'STOP model' not in text and '3 infra_error cells' in text


def test_no_relaunch_of_recorded_cells_and_restart(env):
    env.scenario['default'] = {'sleep': 0.05}
    env.record(1800, 'D1.1', 'gpt-6.1-sol', status='scored')
    env.record(1800, 'D1.2', 'gpt-6.1-sol', status='error')
    plan = env.plan('D1.1,D1.2,D1.3', GPT[:1])
    verdicts = {r['task']: r['verdict'] for r in plan['rows']}
    assert verdicts == {'D1.1': 'recorded', 'D1.2': 'existing_retryable', 'D1.3': 'runnable'}
    assert plan['totals']['skipped'] == {'existing_retryable:error': 1, 'recorded:scored': 1}
    assert env.run(cells=2) == 0
    assert [c['key'] for c in env.calls('run')] == ['1800/D1.3/gpt-6.1-sol']
    assert env.run(cells=2) == 0                       # restart: nothing new
    assert len(env.calls('run')) == 1


def test_allow_existing_reruns_error_cell_once(env):
    env.scenario['default'] = {'sleep': 0.05}
    env.record(1800, 'D1.2', 'gpt-6.1-sol', status='error')
    plan = env.plan('D1.2', GPT[:1], extra=['--allow-existing', 'error'])
    assert plan['rows'][0]['verdict'] == 'runnable'
    assert env.run() == 0 and env.run() == 0
    assert len(env.calls('run')) == 1


def test_cell_recorded_between_plan_and_launch_is_skipped(env):
    env.plan('D1.1', GPT[:1])
    env.record(1800, 'D1.1', 'gpt-6.1-sol', status='scored')
    assert env.run() == 0
    assert env.calls('run') == []
    assert env.state_cells()['1800/D1.1/gpt-6.1-sol/all']['outcome'] == 'recorded'


def test_stale_without_flag_is_reported_not_recovered(env):
    env.record(1800, 'D1.1', 'gpt-6.1-sol', status='in_progress')
    plan = env.plan('D1.1', GPT[:1])
    assert plan['rows'][0]['verdict'] == 'stale'
    assert env.run() == 0
    assert env.calls('recover') == [] and env.calls('run') == []
    assert env.state_cells()['1800/D1.1/gpt-6.1-sol/all']['outcome'] == 'stale_not_recovered'


def test_stale_with_flag_recovers_then_runs(env):
    env.scenario['default'] = {'sleep': 0.05}
    env.record(1800, 'D1.1', 'gpt-6.1-sol', status='in_progress')
    env.record(1800, 'D1.2', 'gpt-6.1-sol', status='in_progress')
    env.cell('1800/D1.2/gpt-6.1-sol', recover_exit=4)
    env.plan('D1.1,D1.2', GPT[:1])
    assert env.run(extra=['--recover-stale']) == 0
    assert [c['key'] for c in env.calls('recover')] == ['1800/D1.1/gpt-6.1-sol', '1800/D1.2/gpt-6.1-sol']
    assert [c['key'] for c in env.calls('run')] == ['1800/D1.1/gpt-6.1-sol']
    st = env.state_cells()
    assert st['1800/D1.1/gpt-6.1-sol/all']['outcome'] == 'scored'
    assert st['1800/D1.2/gpt-6.1-sol/all']['outcome'] == 'recover_failed'


def test_stale_eval_with_flag(env):
    env.scenario['default'] = {'sleep': 0.05}
    env.record(1800, 'D4.1', 'gpt-6.1-sol', status='submitted_eval_pending', commit=COMMIT, attempt=2)
    env.cell('1800/D4.1/gpt-6.1-sol', stale_eval=True)
    plan = env.plan('D4.1', GPT[:1], phase='eval')
    assert plan['rows'][0]['verdict'] == 'stale'
    assert env.run(extra=['--recover-stale']) == 0
    assert len(env.calls('recover')) == 1
    assert env.state_cells()['1800/D4.1/gpt-6.1-sol/eval']['outcome'] == 'scored'


def test_cell_bigger_than_max_gpus_is_skipped_and_reported(env):
    env.scenario['default'] = {'sleep': 0.05}
    env.cell('1800/D1.1/gpt-6.1-sol', dev_gpus=5)
    env.plan('D1.1,D1.2', GPT[:1])
    assert env.run(gpus=4) == 0
    st = env.state_cells()
    assert st['1800/D1.1/gpt-6.1-sol/all']['outcome'] == 'too_big'
    assert 'needs 5 GPUs > --max-gpus 4' in st['1800/D1.1/gpt-6.1-sol/all']['reason']
    assert st['1800/D1.2/gpt-6.1-sol/all']['outcome'] == 'scored'


def test_host_refusal_waits_and_logs(env):
    env.scenario['default'] = {'sleep': 0.05}
    env.set_memory(900000)                              # 0.9 of the 1000000-byte limit
    env.plan('D1.1', GPT[:1])
    timer = threading.Timer(1.0, env.set_memory, args=(100,))
    timer.start()
    try:
        assert env.run() == 0
    finally:
        timer.cancel()
    ev = env.events()
    kinds = [e['event'] for e in ev]
    assert 'host_refusal' in kinds and kinds.index('host_refusal') < kinds.index('launch')
    assert 'unreclaimable memory' in env.events('host_refusal')[0]['reasons'][0]


def test_host_refusal_rules():
    ok = {'memory_limit_bytes': 100 * B.GIB, 'memory_unreclaimable_bytes': 10 * B.GIB, 'cpu_pressure_avg60': 1.0,
          'scratch_free_bytes': 400 * B.GIB, 'root_free_bytes': 300 * B.GIB}
    kw = {'max_memory_fraction': 0.5, 'min_scratch_free_gib': 350, 'root_baseline_bytes': 300 * B.GIB}
    assert B.host_refusal(ok, **kw) == []
    for change, text in (({'memory_unreclaimable_bytes': 51 * B.GIB}, 'unreclaimable memory'),
                         ({'cpu_pressure_avg60': 10.5}, 'cpu.pressure'),
                         ({'scratch_free_bytes': 349 * B.GIB}, 'scratch free'),
                         ({'root_free_bytes': 289 * B.GIB}, 'dropped more than 10'),
                         ({'memory_limit_bytes': None}, 'no memory limit')):
        why = B.host_refusal({**ok, **change}, **kw)
        assert len(why) == 1 and text in why[0], (change, why)
    assert B.host_refusal({**ok, 'root_free_bytes': 291 * B.GIB}, **kw) == []
    assert 'cannot read memory' in B.host_refusal({**ok, 'memory_error': 'x'}, **kw)[0]


def test_host_reading_uses_cgroup(env):
    h = B.host_reading(env.cg, env.tmp, env.tmp)
    assert h['memory_limit_bytes'] == 1000000 and h['memory_unreclaimable_bytes'] == 100
    assert h['cpu_pressure_avg60'] == 0.0 and h['scratch_free_bytes'] > 0


def _launcher(env, **kw):
    env.write_scenario()
    return subprocess.Popen([sys.executable, '-B', str(ROOT / 'scripts' / 'agentpod_batch.py'), *env.run_args(**kw)],
                            cwd=ROOT, env={**os.environ, 'PYTHONPATH': str(ROOT / 'src')},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def _wait_for(pred, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def test_sigint_stops_launching_and_lets_cells_finish(env):
    env.scenario['default'] = {'sleep': 2.0}
    env.plan('D1.1,D1.2', GPT[:2])
    p = _launcher(env, cells=2)
    assert _wait_for(lambda: len(env.calls('run')) == 2)
    p.send_signal(signal.SIGINT)
    out = p.communicate(timeout=60)[0]
    assert p.returncode == 0, out
    assert 'interrupt: no new launches' in out
    st = env.state_cells()
    assert len(env.calls('run')) == 2
    assert sorted(c['outcome'] for c in st.values()) == ['scored', 'scored']
    assert 'remaining (not launched): 2' in B.status_text(env.state)


def test_second_sigint_detaches_and_restart_adopts(env):
    env.scenario['default'] = {'sleep': 3.0}
    env.plan('D1.1,D1.2', GPT[:1] + CLAUDE[:1])
    p = _launcher(env, cells=2)
    assert _wait_for(lambda: len(env.calls('run')) == 2)
    p.send_signal(signal.SIGINT)
    time.sleep(0.3)
    p.send_signal(signal.SIGINT)
    out = p.communicate(timeout=30)[0]
    assert p.returncode == 130, out
    running = [k for k, c in env.state_cells().items() if c['state'] == 'running']
    assert len(running) == 2
    # the cells survived the launcher: their records are still in_progress and the fakes hold their locks
    rec = json.loads((env.records / '1800' / 'D1.1' / 'gpt-6.1-sol.json').read_text())
    assert rec['status'] == 'in_progress'
    assert env.run(cells=2) == 0                         # restart: adopt, finish, launch the rest
    st = env.state_cells()
    assert len(st) == 4 and all(c['outcome'] == 'scored' for c in st.values())
    keys = [c['key'] for c in env.calls('run')]
    assert len(keys) == len(set(keys)) == 4             # nothing launched twice
    assert len(env.events('adopt')) == 2


def test_second_launcher_on_same_batch_is_refused(env):
    env.scenario['default'] = {'sleep': 2.0}
    env.plan('D1.1', GPT[:1])
    p = _launcher(env)
    assert _wait_for(lambda: len(env.calls('run')) == 1)
    assert env.run() == 2
    assert 'another launcher' in env.out[-1]
    p.communicate(timeout=60)


def test_dry_run_launches_nothing(env):
    env.cell('1800/D1.1/gpt-6.1-sol', dev_gpus=3)
    env.record(1800, 'D1.3', 'gpt-6.1-sol', status='scored')
    env.plan('D1.1,D1.2,D1.3', GPT[:2])
    assert env.run(gpus=4, cells=2, extra=['--dry']) == 0
    text = '\n'.join(env.out)
    assert env.calls('run') == [] and not (env.state / 'state.json').exists()
    assert 'projected peak: 4 GPUs' in text
    assert 'not launched: 1800/D1.3/gpt-6.1-sol/all: recorded' in text
    assert '  1      +0:00  1800/D1.1/gpt-6.1-sol/all' in text
    assert 'totals: 5 cell(s) would launch' in text
    assert ('provider throttle: a finished cell that lost more than 300 s to provider errors or ended with '
            'provider_error_limit caps its model at 1 concurrent cell for new launches; a second such cell of that '
            'model launched after the cap took effect stops the model') in text


def test_real_run_needs_cost_and_unpriced_limits(env):
    env.plan('D1.1', GPT[:1])
    args = env.run_args()
    i = args.index('--max-cost-usd')
    del args[i:i + 2]
    assert B.main(args, out=env.out.append) == 2 and 'needs --max-cost-usd' in env.out[-1]


def test_plan_refuses_other_machines_categories(env):
    env.write_scenario()
    code = B.main(['plan', '--name', 't', '--state-dir', str(env.state), *env.common(), '--categories', 'C3'],
                  out=env.out.append)
    assert code == 2 and 'runs on node2' in env.out[-1]


def test_wrong_node_in_wb_plan(env):
    env.cell('1800/D1.1/gpt-6.1-sol', node='node2')
    plan = env.plan('D1.1', GPT[:1])
    assert plan['rows'][0]['verdict'] == 'wrong_node'


def test_category_node_default_unchanged(env, monkeypatch):
    """Without --category-node nothing changes: C2 is node1's, no machine variable is set."""
    monkeypatch.delenv('CAESRBENCH_AGENTPOD_MACHINE', raising=False)
    plan = env.plan('D4.1', GPT[:1])
    assert plan['category_node_override'] == {} and plan['rows'][0]['verdict'] == 'runnable'
    assert [c['machine_env'] for c in env.calls('plan')] == [None]
    assert [c['work_dir'] for c in env.calls('plan')] == [None] and plan['c2_work_dir'] is None
    args = [a if a != 'node1' else 'node2' for a in env.common()]
    for extra in ([], ['--categories', 'C2']):
        code = B.main(['plan', '--name', 't2', '--state-dir', str(env.tmp / 's2'), *args, '--tasks', 'D4.1',
                       '--model-slugs', GPT[0], '--budgets', '1800', *extra], out=env.out.append)
        assert code == 2 and ('category C2 runs on node1' if extra else "categories ['C3', 'C4']") in env.out[-1]


def test_category_node_override_c2_on_node2(env, monkeypatch):
    """--category-node C2=node2 plans C2 on node2, is recorded in plan.json, and every C2 command
    (plan and run) gets CAESRBENCH_AGENTPOD_MACHINE=node2."""
    monkeypatch.delenv('CAESRBENCH_AGENTPOD_MACHINE', raising=False)
    env.scenario['default'] = {'node': 'node2'}
    env.write_scenario()
    args = [a if a != 'node1' else 'node2' for a in env.common()]
    code = B.main(['plan', '--name', 't', '--state-dir', str(env.state), *args, '--tasks', 'D4.1,D5.1',
                   '--model-slugs', GPT[0], '--budgets', '1800', '--category-node', 'C2=node2',
                   '--c2-work-dir', str(env.tmp / 'wd')], out=env.out.append)
    assert code == 0, env.out
    plan = json.loads((env.state / 'plan.json').read_text())
    assert plan['c2_work_dir'] == str(env.tmp / 'wd')
    assert plan['node'] == 'node2' and plan['category_node_override'] == {'C2': 'node2'}
    assert [r['verdict'] for r in plan['rows']] == ['runnable', 'runnable']
    assert {c['machine_env'] for c in env.calls('plan')} == {'node2'}
    run = [a if a != 'node1' else 'node2' for a in env.run_args()]
    assert B.main(run, out=env.out.append) == 0, env.out
    runs = env.calls('run')
    assert len(runs) == 2 and {c['machine_env'] for c in runs} == {'node2'}
    assert {c['work_dir'] for c in env.calls()} == {str(env.tmp / 'wd')}
    # a WB_PLAN that names the other machine is still wrong_node
    env.cell('1800/D4.2/gpt-6.1-sol', node='node1')
    env.write_scenario()
    code = B.main(['plan', '--name', 't3', '--state-dir', str(env.tmp / 's3'), *args, '--tasks', 'D4.2',
                   '--model-slugs', GPT[0], '--budgets', '1800', '--category-node', 'C2=node2'],
                  out=env.out.append)
    assert code == 0
    assert json.loads((env.tmp / 's3/plan.json').read_text())['rows'][0]['verdict'] == 'wrong_node'


def test_category_node_override_refusals(env):
    for bad in ('C2', 'C9=node2', 'C2=node3', 'C2=node2,C3=node1'):
        code = B.main(['plan', '--name', 't', '--state-dir', str(env.state), *env.common(), '--tasks', 'D4.1',
                       '--model-slugs', GPT[0], '--category-node', bad], out=env.out.append)
        assert code == 2 and '--category-node' in env.out[-1], (bad, env.out[-1])
    # an override to another machine does not let this machine plan it
    code = B.main(['plan', '--name', 't', '--state-dir', str(env.state), *env.common(), '--tasks', 'D4.1',
                   '--model-slugs', GPT[0], '--category-node', 'C2=node2', '--categories', 'C2'], out=env.out.append)
    assert code == 2 and 'category C2 runs on node2' in env.out[-1]
    code = B.main(['plan', '--name', 't', '--state-dir', str(env.state), *env.common(), '--tasks', 'D4.1',
                   '--model-slugs', GPT[0], '--c2-work-dir', 'relative/wd'], out=env.out.append)
    assert code == 2 and 'absolute' in env.out[-1]
    assert B.parse_category_node(['C2=node1']) == {} and B.parse_category_node(['C3=node1']) == {'C3': 'node1'}


def test_plan_totals(env):
    env.cell('1800/D1.1/gpt-6.1-sol', dev_gpus=2, eval_gpus=4)
    plan = env.plan('D1.1,D1.2', GPT[:1], budgets='1800,3600')
    t = plan['totals']
    # dev: 1800*2 + 1800*1 + 3600*1 + 3600*1 GPU-seconds (D1.1 at 3600 uses the default 1 GPU)
    assert t['dev_gpu_hours_upper'] == round((3600 + 1800 + 3600 + 3600) / 3600, 2)
    assert t['eval_gpu_hours_typical'] == round(100 * (4 + 1 + 1 + 1) / 3600, 2)
    assert t['eval_gpu_hours_worst'] == round(300 * 7 / 3600, 2)
    assert t['peak_if_n_at_once']['1'] == {'gpus': 4, 'pods': 2}
    assert t['peak_if_n_at_once']['2'] == {'gpus': 5, 'pods': 4}


def test_log_rotation(env, monkeypatch):
    monkeypatch.setattr(B, 'LOG_ROTATE_BYTES', 20000)
    env.scenario['default'] = {'sleep': 4.5, 'spam': 60000}
    env.plan('D1.1', GPT[:1])
    assert env.run() == 0
    log = Path(env.state_cells()['1800/D1.1/gpt-6.1-sol/all']['log'])
    assert Path(str(log) + '.1').exists()
    assert log.stat().st_size < 20000 and 'log rotated' in log.read_text()


# --------------------------------------------------------------------------- provider throttle, assumed cost
RL = {'provider_error_exits': 3, 'provider_error_lost_seconds': 400.0, 'early_exit_reason': None}
LIMIT = {'provider_error_exits': 4, 'provider_error_lost_seconds': 120.0, 'early_exit_reason': 'provider_error_limit'}
OK_S = {'provider_error_exits': 1, 'provider_error_lost_seconds': 60.0, 'early_exit_reason': None}


def _iv(env):
    return {s['key']: (a, b) for a, b, s in env.intervals()}


def test_throttle_applies_only_to_launches_after_the_rate_limited_cell(env):
    m = 'gpt-6.1-sol'
    env.scenario['default'] = {'sleep': 0.3, 'session': OK_S}
    env.cell(f'1800/D1.1/{m}', sleep=1.0, session=RL)
    env.cell(f'1800/D1.2/{m}', sleep=3.0)
    env.plan('D1.1,D1.2,D1.3,D1.4', [m])
    assert env.run(cells=2, per_model=2) == 0
    iv = _iv(env)
    k = lambda t: f'1800/{t}/{m}'
    assert iv[k('D1.2')][0] < iv[k('D1.1')][1]               # before the throttle: two at once
    assert iv[k('D1.3')][0] >= iv[k('D1.2')][1]              # after it: D1.3 waited for D1.2, not for a free slot
    assert iv[k('D1.4')][0] >= iv[k('D1.3')][1]
    th = env.events('throttle')
    assert [(e['model'], e['cell']) for e in th] == [(m, k('D1.1') + '/all')]
    assert any(l.startswith(f'THROTTLE model {m}') for l in env.out)
    st = env.state_cells()
    c1 = st[k('D1.1') + '/all']
    assert c1['rate_limited'] is True and c1['provider_error_lost_seconds'] == 400.0
    assert c1['provider_error_exits'] == 3 and c1['early_exit_reason'] is None
    assert [st[k(t) + '/all']['rate_limited'] for t in ('D1.2', 'D1.3', 'D1.4')] == [False] * 3
    assert all(c['outcome'] == 'scored' for c in st.values())
    text = B.status_text(env.state)
    assert (f'  model {m}: finished 4, rate-limited 1, provider-error lost 580 s; throttled to 1 by {k("D1.1")}/all '
            f'(lost 400 s to provider errors > 300 s)') in text
    assert 'STOP model' not in text


def test_second_rate_limited_cell_after_throttle_stops_model_and_restart_sees_it(env):
    m, other = 'gpt-6.1-sol', 'gpt-6-astra'
    env.scenario['default'] = {'sleep': 0.05}
    env.cell(f'1800/D1.1/{m}', session=RL)
    env.cell(f'1800/D1.2/{m}', session=LIMIT)
    env.plan('D1.1,D1.2,D1.3', [m, other])
    assert env.run(cells=1, per_model=1) == 0
    runs = [c['key'] for c in env.calls('run')]
    assert sum(r.endswith(m) for r in runs) == 2 and sum(r.endswith(other) for r in runs) == 3
    st = env.state_cells()
    assert st[f'1800/D1.2/{m}/all']['finished_before_launch'] > st['1800/D1.1/gpt-6.1-sol/all'].get(
        'finished_before_launch', -1)
    text = B.status_text(env.state)
    assert f'STOP model {m}: rate-limited at concurrency 1: 1800/D1.2/{m}/all (early_exit_reason ' \
           f'provider_error_limit) was launched after the throttle set by 1800/D1.1/{m}/all' in text
    assert f'model {m}: finished 2, rate-limited 2' in text and f'STOP model {other}' not in text
    assert 'remaining (not launched): 1' in text
    stops_before = B.derive_stops(json.loads((env.state / 'state.json').read_text()),
                                  B.StopRules(**json.loads((env.state / 'state.json').read_text())['rules']))
    # restart: the same throttle and stop are derived from the state; nothing new is launched
    env.out.clear()
    assert env.run(cells=1, per_model=1) == 0
    assert len(env.calls('run')) == 5
    assert any(l.startswith(f'THROTTLE model {m}') for l in env.out)
    assert any(l.startswith(f'STOP models {m}: rate-limited at concurrency 1') for l in env.out)
    state = json.loads((env.state / 'state.json').read_text())
    stops_after = B.derive_stops(state, B.StopRules(**state['rules']))
    assert {k: stops_after[k] for k in ('models', 'throttled')} == {k: stops_before[k] for k in ('models', 'throttled')}


def test_rate_limited_cell_started_before_throttle_does_not_stop_model(env):
    m = 'gpt-6.1-sol'
    env.scenario['default'] = {'sleep': 0.3}
    env.cell(f'1800/D1.1/{m}', sleep=1.0, session=RL)
    env.cell(f'1800/D1.2/{m}', sleep=3.0, session=LIMIT)
    env.plan('D1.1,D1.2,D1.3,D1.4', [m])
    assert env.run(cells=2, per_model=2) == 0
    assert len(env.calls('run')) == 4
    iv = _iv(env)
    assert iv[f'1800/D1.2/{m}'][0] < iv[f'1800/D1.1/{m}'][1]
    st = env.state_cells()
    assert st[f'1800/D1.2/{m}/all']['rate_limited'] is True
    text = B.status_text(env.state)
    assert 'STOP model' not in text and f'model {m}: finished 4, rate-limited 2' in text


def test_restart_derives_throttle_before_launching(env):
    m = 'gpt-6.1-sol'
    env.scenario['default'] = {'sleep': 0.5}
    env.cell(f'1800/D1.1/{m}', sleep=0.05, session=RL, status='infra_error')
    env.plan('D1.1,D1.2,D1.3', [m])
    assert env.run(cells=1, per_model=1, extra=['--max-infra-errors', '0']) == 0      # stop all after D1.1
    assert len(env.calls('run')) == 1
    env.out.clear()
    assert env.run(cells=2, per_model=2) == 0
    first_launch = next(i for i, l in enumerate(env.out) if l.startswith('launch '))
    assert any(l.startswith(f'THROTTLE model {m}') for l in env.out[:first_launch])
    iv = _iv(env)
    assert iv[f'1800/D1.3/{m}'][0] >= iv[f'1800/D1.2/{m}'][1]      # cap 1 although --max-per-model 2


def test_old_run_json_without_provider_fields(env):
    env.scenario['default'] = {'sleep': 0.05}
    env.cell('1800/D1.2/gpt-6.1-sol', cost=None)                     # no run.json at all
    env.plan('D1.1,D1.2', GPT[:1])
    assert env.run(cells=1) == 0
    st = env.state_cells()
    for t in ('D1.1', 'D1.2'):
        c = st[f'1800/{t}/gpt-6.1-sol/all']
        assert {k: c[k] for k in B.PROVIDER_FIELDS} == dict.fromkeys(B.PROVIDER_FIELDS)
        assert c['rate_limited'] is False
    assert st['1800/D1.1/gpt-6.1-sol/all']['cost_usd'] == 1.0
    assert env.events('throttle') == []
    assert 'model gpt-6.1-sol: finished 2, rate-limited 0, provider-error lost 0 s' in B.status_text(env.state)


def test_no_provider_throttle_switches_the_rule_off(env):
    m = 'gpt-6.1-sol'
    env.scenario['default'] = {'sleep': 0.05, 'session': LIMIT}
    env.plan('D1.1,D1.2,D1.3', [m])
    assert env.run(cells=1, extra=['--no-provider-throttle']) == 0
    assert len(env.calls('run')) == 3 and env.events('throttle') == []
    assert all(c['rate_limited'] is True for c in env.state_cells().values())
    text = B.status_text(env.state)
    assert 'provider throttle: off' in text and 'STOP' not in text


def test_derive_stops_fallback_by_time_for_cells_without_launch_order():
    def cell(key, launch, end, **kw):
        return {'key': key, 'model_slug': 'm', 'route': 'r', 'state': 'done', 'failure_kind': 'ok',
                'launch_utc': launch, 'end_utc': end, **kw}
    cells = {'a': cell('a', '2026-11-12T00:00:00Z', '2026-11-12T00:10:00Z', provider_error_lost_seconds=301),
             'b': cell('b', '2026-11-12T00:05:00Z', '2026-11-12T00:20:00Z', early_exit_reason='provider_error_limit'),
             'old': cell('old', '2026-11-12T00:11:00Z', '2026-11-12T00:30:00Z'),     # older run.json: no fields
             'c': cell('c', '2026-11-12T00:12:00Z', '2026-11-12T00:40:00Z', provider_error_lost_seconds=900)}
    rules = B.StopRules(None)
    s = B.derive_stops({'cells': cells, 'finish_order': ['a', 'b']}, rules)
    assert s['throttled'] == {'m': {'cell': 'a', 'reason': 'lost 301 s to provider errors > 300 s'}}
    assert s['models'] == {}                                    # b was launched before a finished
    s = B.derive_stops({'cells': cells, 'finish_order': ['a', 'b', 'old', 'c']}, rules)
    assert 'rate-limited at concurrency 1: c' in s['models']['m']
    # the exact launch order wins over the clock
    cells['c']['finished_before_launch'] = 0
    assert B.derive_stops({'cells': cells, 'finish_order': ['a', 'b', 'old', 'c']}, rules)['models'] == {}
    # a threshold of exactly the lost seconds is not exceeded; the rule off: nothing
    assert B.derive_stops({'cells': cells, 'finish_order': ['a']}, B.StopRules(None, provider_loss_seconds=301))[
        'throttled'] == {}
    assert B.derive_stops({'cells': cells, 'finish_order': ['a', 'b', 'old', 'c']},
                          B.StopRules(None, provider_throttle=False))['throttled'] == {}


@pytest.mark.parametrize('extra, text', [
    (['--provider-loss-seconds', '0'], '--provider-loss-seconds must be a positive number'),
    (['--provider-loss-seconds', '-5'], '--provider-loss-seconds must be a positive number'),
    (['--provider-loss-seconds', 'nan'], '--provider-loss-seconds must be a positive number'),
    (['--assumed-cost', 'no-such-model=1'], 'unknown model slug no-such-model'),
    (['--assumed-cost', 'gpt-6.1-sol'], 'expected SLUG=USD'),
    (['--assumed-cost', 'gpt-6.1-sol=abc'], 'is not a number'),
    (['--assumed-cost', 'gpt-6.1-sol=0'], 'must be a positive number'),
    (['--assumed-cost', 'gpt-6.1-sol=-1'], 'must be a positive number'),
    (['--assumed-cost', 'gpt-6.1-sol=inf'], 'must be a positive number'),
    (['--assumed-cost', 'gpt-6.1-sol=1', '--assumed-cost', 'gpt-6.1-sol=2'], 'given twice'),
])
def test_option_validation(env, extra, text):
    env.plan('D1.1', GPT[:1])
    for dry in ([], ['--dry']):
        env.write_scenario()
        assert B.main(env.run_args(extra=[*extra, *dry]), out=env.out.append) == 2
        assert env.out[-1].startswith('refused:') and text in env.out[-1], env.out[-1]
    assert env.calls('run') == []


def test_dry_run_prints_provider_rule_and_assumed_cost(env):
    env.plan('D1.1', GPT[:1])
    env.write_scenario()
    assert B.main(env.run_args(extra=['--dry', '--provider-loss-seconds', '120', '--assumed-cost',
                                      'gpt-6.1-sol=2.5']), out=env.out.append) == 0
    text = '\n'.join(env.out)
    assert ('provider throttle: a finished cell that lost more than 120 s to provider errors or ended with '
            'provider_error_limit caps its model at 1 concurrent cell for new launches') in text
    assert 'gpt-6.1-sol=2.5 USD' in text
    env.out.clear()
    assert B.main(env.run_args(extra=['--dry', '--no-provider-throttle']), out=env.out.append) == 0
    assert 'provider throttle: off (--no-provider-throttle)' in env.out


def test_assumed_cost_counts_toward_cost_limit_not_unpriced(env):
    m, other = 'gpt-6.1-sol', 'gpt-6-astra'
    env.scenario['default'] = {'sleep': 0.05, 'cost': None}
    env.cell(f'1800/D1.1/{m}', cost=0.5)                       # a measured figure always wins
    env.plan('D1.1,D1.2,D1.3,D1.4', [m])
    # stop at >= 0.8 x 4 = 3.2: 0.5 + 1.5 = 2.0 after two cells, 3.5 after three
    assert env.run(cells=1, cost=4, unpriced=0, extra=['--assumed-cost', f'{m}=1.5']) == 0
    assert len(env.calls('run')) == 3
    st = env.state_cells()
    c1, c2 = st[f'1800/D1.1/{m}/all'], st[f'1800/D1.2/{m}/all']
    assert (c1['priced'], c1['cost_usd'], c1['cost_assumed'], c1['assumed_cost_usd']) == (True, 0.5, False, None)
    assert (c2['priced'], c2['cost_usd'], c2['cost_assumed'], c2['assumed_cost_usd']) == (False, None, True, 1.5)
    ev = [e for e in env.events('stops') if e['all']]
    assert ev and ev[0]['all'] == ['cost 3.50 USD >= 0.8 x 4.0 USD (measured 0.50 + assumed 3.00)']
    text = B.status_text(env.state)
    assert 'cost so far: 0.50 USD over 1 priced cell(s); unpriced cells: 0' in text
    assert (f'assumed cost: 3.00 USD over 2 cell(s) without a cost figure ({m}=1.5 USD per cell); measured 0.50 USD; '
            f'counted toward the cost limit 3.50 USD') in text
    assert f'  assumed 1800/D1.2/{m}/all:' in text and 'STOP all: cost 3.50' in text


def test_assumed_cost_arithmetic_and_unpriced_counter():
    def cell(key, slug, **kw):
        return {'key': key, 'model_slug': slug, 'route': 'r', 'state': 'done', 'failure_kind': 'ok', **kw}
    cells = {'a': cell('a', 'm1', priced=True, cost_usd=2.0),
             'b': cell('b', 'm1', priced=False), 'c': cell('c', 'm1', priced=False),
             'd': cell('d', 'm2', priced=False), 'e': cell('e', 'm2', priced=None)}      # e: eval, never counted
    st = {'cells': cells, 'finish_order': list(cells)}
    rules = B.StopRules(10.0, 0.8, 0, assumed_cost={'m1': 3.0})
    s = B.derive_stops(st, rules)
    assert (s['cost_usd'], s['assumed_usd'], s['counted_usd'], s['assumed'], s['priced'], s['unpriced']) == (
        2.0, 6.0, 8.0, 2, 1, 1)
    assert s['all'] == ['cost 8.00 USD >= 0.8 x 10.0 USD (measured 2.00 + assumed 6.00)',
                        '1 finished cells have no cost figure (> --max-unpriced 0)']
    B.mark_cells(st, rules)
    assert [cells[k]['cost_assumed'] for k in 'abcde'] == [False, True, True, False, False]
    # without the option the same cells are unpriced again (state and stops follow the run's rules)
    s = B.derive_stops(st, B.StopRules(10.0, 0.8, 5))
    assert (s['counted_usd'], s['unpriced'], s['all']) == (2.0, 3, [])
