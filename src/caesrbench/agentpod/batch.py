"""Batch launcher for the scored agent-in-Pod runs.

One launcher per machine; it never uses ssh, git (apart from a read-only ``rev-parse`` of
``--commit``), the cluster or a model itself. It runs the four category commands (one cell =
task x model slug x budget) as detached subprocesses under explicit limits:

    plan    build the cell table for this machine, call each cell's ``--plan-only`` (read-only,
            bounded parallelism) and write ``<state dir>/plan.json`` with the ``WB_PLAN`` rows
            and totals (cells to run, skipped by status, GPU-hour bounds, peaks for N at once).
    run     launch the plan's runnable cells (``--dry``: ``--plan-only`` calls only, print the
            simulated schedule and peaks).
    status  human-readable state of a batch.

Contract with the category commands:
``--task T --model-slug S --budget B [--commit C] [--dev-only | --eval-only] [--plan-only]``;
``--plan-only`` prints ``WB_PLAN=<json>`` as its last ``WB_PLAN=`` line and exits 0, or 3 when the
cell already has a blocking record or is locked; a run exits 0 when it wrote its record for the
step (any status), 3 when it did not run because of an existing record, anything else when it
could not bring the record to the end of the step; ``--recover-stale`` cleans up after a dead
owner. Records: ``<records root>/<budget>/<task>/<slug>.json``; cost: the development
``run.json`` the record's ``run_dir`` points to (``after_session.final_metrics.total_cost_usd``,
``...final_metrics.extra.cost_source``).

Nothing here reruns anything: a cell this batch launched is never launched again, and a cell
with a record is never launched (except ``--allow-existing error,infra_error`` given to ``plan``,
and a cell whose stale record ``--recover-stale`` turned into ``infra_error``).

Provider throttle: each finished cell's ``provider_error_exits``,
``provider_error_lost_seconds`` and ``early_exit_reason`` are read from the same ``run.json``
(key ``session``, written by the runner). A cell that lost more than
``--provider-loss-seconds`` (default 300) to provider errors, or ended with ``early_exit_reason
= provider_error_limit``, is rate-limited. The first rate-limited cell of a model caps that model
at 1 concurrent cell for new launches; a later rate-limited cell of the same model that was launched
after that first one had finished stops the model ("rate-limited at concurrency 1"). Derived from
the finished cells like every other stop; ``--no-provider-throttle`` switches the rule off.

Assumed cost: ``--assumed-cost SLUG=USD`` (repeatable). A finished cell without a cost
figure whose model has an assumed cost counts that amount toward ``--max-cost-usd`` instead of
toward ``--max-unpriced`` (``cost_assumed: true`` in the state); a measured figure always wins.

Credential entries: ``plan``, ``run --dry`` and ``run`` check, per model slug, that the
credential file the category commands read (``routes.CREDENTIAL_FILE``) has the entry the launch will
use (``routes.route_auth``, which honours ``routes.MODEL_KEY_ENTRIES``) as a non-empty single-line
string (``routes.read_api_key``, value discarded at once; only entry names and the file path are ever
reported). A model without it gets one ``CREDENTIAL`` line, its runnable/stale cells get the verdict
``credential_entry_missing`` (``plan.json`` key ``credentials``), and ``run`` launches none of its cells
(skipped with that outcome, not counted as infra errors or model failures). As for every other
non-runnable verdict, ``plan`` still exits 0.

Category on the other machine: ``plan --category-node C2=node2`` is the only way to plan a
category on a machine other than its home in ``CATEGORY_NODE`` (never automatic; the default table is
unchanged). The override is written to ``plan.json`` (``category_node_override``) and ``run`` takes it from
there; for every cell of an overridden category, the plan and run commands get
``CAESRBENCH_AGENTPOD_MACHINE=<this machine>`` (what ``c2_official`` records as the record's ``node``; it
refuses a value that differs from the host's address). Load slots stay per machine (``load_slots``).
``plan --c2-work-dir DIR`` (absolute; recorded in ``plan.json`` as ``c2_work_dir``) passes ``--work-dir DIR`` to
every C2 command, e.g. so that the attempts land where that machine's evidence backup looks
(``<workspace>/.cache/harbor/agentpod/c2-official``) while the commands run from another checkout.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import datetime
import fcntl
import heapq
import json
import math
import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from caesrbench import site_config

REPO = Path(__file__).resolve().parents[3]
PLAN_SCHEMA = 'caesrbench-agentpod/batch-plan/1'
STATE_SCHEMA = 'caesrbench-agentpod/batch-state/1'
DEFAULT_STATE_ROOT = Path('.cache/harbor/agentpod/batch')
BUDGETS = (1800, 3600)
PHASES = ('all', 'dev', 'eval')
CATEGORY_DIMS = {'C1': (1, 2, 3), 'C2': (4, 5, 6), 'C3': (7, 8, 9), 'C4': (10, 11, 12)}
CATEGORY_NODE = {'C1': 'node1', 'C2': 'node1', 'C3': 'node2', 'C4': 'node2'}
TASKS = tuple(f'D{d}.{i}' for c in ('C1', 'C2', 'C3', 'C4') for d in CATEGORY_DIMS[c] for i in range(1, 6))
NODE2_ADDRESSES = site_config.NODE2_ADDRESSES        # as caesrbench.agentpod.tasks.c4_official.machine_node
RETRYABLE = ('error', 'infra_error')        # statuses a category command may start a new attempt over
LOG_ROTATE_BYTES = 25 * 1024 ** 2           # live log + one rotated copy: at most 50 MiB per cell
SCRATCH = site_config.SCRATCH
CGROUP = Path('/sys/fs/cgroup')
GIB = 1024 ** 3
CREDENTIAL_MISSING = 'credential_entry_missing'


def utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def parse_utc(s):
    try:
        return datetime.datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc).timestamp()
    except (TypeError, ValueError):
        try:
            return datetime.datetime.fromisoformat(str(s).replace('Z', '+00:00')).timestamp()
        except ValueError:
            return None


def category_of(task: str) -> str:
    m = re.fullmatch(r'D(\d+)\.[1-5]', task)
    dim = int(m.group(1)) if m else -1
    for c, dims in CATEGORY_DIMS.items():
        if dim in dims:
            return c
    raise ValueError(f'unknown task {task!r}')


def task_key(task: str):
    d, i = task[1:].split('.')
    return int(d), int(i)


def model_routes() -> dict:
    """slug -> route, in the order of ``routes.MODELS`` (imported lazily: the wrapper never needs it).

    a Claude Code model on a vendor's own API is ``claude@<vendor>`` (e.g. ``claude@moonshot``),
    so the per-route limit and the "M stopped models stop their route" rule group it with its provider,
    not with the Anthropic models. The launch itself uses the slug only."""
    from caesrbench.agentpod.cli_adapters import CLAUDE_VENDOR_ENDPOINTS
    from caesrbench.agentpod.routes import MODELS
    return {slug: (f'{m.route}@{CLAUDE_VENDOR_ENDPOINTS[m.model].vendor}'
                   if m.route == 'claude' and m.model in CLAUDE_VENDOR_ENDPOINTS else m.route)
            for slug, m in MODELS.items()}


def this_node() -> str:
    try:
        addrs = subprocess.run(['hostname', '-I'], capture_output=True, text=True, timeout=10).stdout.split()
    except (OSError, subprocess.SubprocessError):
        addrs = []
    return 'node2' if set(addrs) & set(NODE2_ADDRESSES) else 'node1'


def read_json(path: Path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def write_atomic(path: Path, obj) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp')
    with open(tmp, 'w') as fh:
        fh.write(json.dumps(obj, indent=2, sort_keys=True, default=str) + '\n')
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


# --------------------------------------------------------------------------- category commands
@dataclass(frozen=True)
class CategoryCommand:
    argv: tuple                 # prefix, e.g. (python, -B, -m, caesrbench.agentpod.tasks.c3_official, run)
    node_flag: bool             # takes --node
    eval_attempt_flag: bool     # --eval-only needs --attempt N (C2)


def default_commands() -> dict:
    py = (sys.executable, '-B', '-m')
    return {'C1': CategoryCommand(py + ('caesrbench.agentpod.tasks.c1_official',), True, False),
            'C2': CategoryCommand(py + ('caesrbench.agentpod.tasks.c2_official',), False, True),
            'C3': CategoryCommand(py + ('caesrbench.agentpod.tasks.c3_official', 'run'), True, False),
            'C4': CategoryCommand(py + ('caesrbench.agentpod.tasks.c4_official',), False, False)}


def load_commands(path) -> dict:
    """``--command-table FILE`` (tests): ``{"C1": {"argv": [...], "node_flag": bool, "eval_attempt_flag": bool}}``."""
    cmds = default_commands()
    if path:
        for cat, d in json.loads(Path(path).read_text()).items():
            cmds[cat] = CategoryCommand(tuple(d['argv']), bool(d.get('node_flag')), bool(d.get('eval_attempt_flag')))
    return cmds


@dataclass
class Ctx:
    repo: Path
    node: str
    records_root: Path | None           # None: the commands' default (results/records); read from repo
    commands: dict
    commit: str | None = None
    plan_timeout: float = 600.0
    machine_categories: tuple = ()      # categories planned here by --category-node
    c2_work_dir: str | None = None      # --work-dir for every C2 command
    credential_file: Path | None = None   # None: routes.CREDENTIAL_FILE (what the category commands read)

    def credentials(self) -> Path:
        if self.credential_file is not None:
            return Path(self.credential_file)
        from caesrbench.agentpod.routes import CREDENTIAL_FILE
        return CREDENTIAL_FILE

    @property
    def records_dir(self) -> Path:
        r = self.records_root or Path('results/records')
        return r if r.is_absolute() else self.repo / r

    def env(self, cell: dict | None = None) -> dict:
        env = dict(os.environ)
        if cell is not None and cell.get('category') in self.machine_categories:
            env['CAESRBENCH_AGENTPOD_MACHINE'] = self.node
        src = str(self.repo / 'src')
        env['PYTHONPATH'] = src + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        return env

    def record(self, cell: dict):
        return read_json(self.records_dir / str(cell['budget']) / cell['task'] / f'{cell["model_slug"]}.json')

    def argv(self, cell: dict, mode: str) -> list:
        """mode: plan | run | recover."""
        cmd = self.commands[cell['category']]
        a = [*cmd.argv, '--task', cell['task'], '--model-slug', cell['model_slug'], '--budget', str(cell['budget'])]
        if cmd.node_flag:
            a += ['--node', self.node]
        if self.c2_work_dir and cell['category'] == 'C2':
            a += ['--work-dir', self.c2_work_dir]
        if self.records_root is not None:
            a += ['--records-root', str(self.records_root)]
        if mode == 'recover':
            return a + ['--recover-stale']
        if cell['phase'] == 'eval':        # evaluation uses the attempt's own commit (checked by the launcher)
            a.append('--eval-only')
            if cmd.eval_attempt_flag:
                rec = self.record(cell) or {}
                if rec.get('attempt') is not None:
                    a += ['--attempt', str(rec['attempt'])]
        else:
            if self.commit:
                a += ['--commit', self.commit]
            if cell['phase'] == 'dev':
                a.append('--dev-only')
        if mode == 'plan':
            a.append('--plan-only')
        return a


def cell_key(c: dict) -> str:
    return f'{c["budget"]}/{c["task"]}/{c["model_slug"]}/{c["phase"]}'


def parse_category_node(items) -> dict:
    """``--category-node CAT=NODE`` (repeatable) -> ``{CAT: NODE}``; only entries that differ from the default."""
    out = {}
    for item in items or ():
        cat, sep, node = str(item).partition('=')
        if not sep or cat not in CATEGORY_NODE or node not in ('node1', 'node2') or cat in out:
            raise ValueError(f'--category-node takes CAT=node1|node2 once per category, not {item!r}')
        out[cat] = node
    return {c: n for c, n in out.items() if n != CATEGORY_NODE[c]}


def build_cells(*, node: str, categories, tasks, slugs, budgets, phase: str, routes: dict,
                category_node: dict | None = None) -> list[dict]:
    homes = {**CATEGORY_NODE, **(category_node or {})}
    cats = list(categories or [c for c, n in homes.items() if n == node])
    for c in cats:
        if c not in CATEGORY_NODE:
            raise ValueError(f'unknown category {c}')
        if homes[c] != node:
            raise ValueError(f'category {c} runs on {homes[c]}, not on this machine ({node})')
    tasks = list(tasks or [t for t in TASKS if category_of(t) in cats])
    for t in tasks:
        if t not in TASKS:
            raise ValueError(f'unknown task {t}')
        if category_of(t) not in cats:
            raise ValueError(f'task {t} is not in the selected categories {cats}')
    slugs = list(slugs or routes)
    for s in slugs:
        if s not in routes:
            raise ValueError(f'unknown model slug {s} (routes.MODELS)')
    budgets = [int(b) for b in (budgets or BUDGETS)]
    for b in budgets:
        if b not in BUDGETS:
            raise ValueError(f'budget {b} is not one of {BUDGETS}')
    if phase not in PHASES:
        raise ValueError(f'phase {phase}')
    return [{'category': category_of(t), 'task': t, 'model_slug': s, 'route': routes[s], 'budget': b, 'phase': phase}
            for b in budgets for t in tasks for s in slugs]


# --------------------------------------------------------------------------- credential entries
def credential_check(slugs, credential_file: Path) -> dict:
    """slug -> None (the entry its launch uses is present as a non-empty single-line string) or
    ``{'entry': NAME, 'file': path, 'reason': text}``. Uses the launch's own resolution
    (``routes.route_auth``) and validity test (``routes.read_api_key``); the value is never kept,
    returned or printed, and the reason texts carry only entry names, the path and line numbers."""
    from caesrbench.agentpod.routes import MODELS, CredentialError, read_api_key, route_auth
    out = {}
    for slug in dict.fromkeys(slugs):
        m = MODELS[slug]
        try:
            _, entry, _ = route_auth(m.route, m.model)
        except ValueError as exc:
            out[slug] = {'entry': None, 'file': str(credential_file), 'reason': f'no credential entry: {exc}'}
            continue
        try:
            read_api_key(credential_file, entry)          # validity only; the returned value is dropped here
        except CredentialError as exc:
            out[slug] = {'entry': entry, 'file': str(credential_file), 'reason': str(exc)}
        else:
            out[slug] = None
    return out


def credential_line(slug: str, miss: dict, cells: int, what: str) -> str:
    return (f'CREDENTIAL model {slug}: needs entry {miss["entry"]} in {miss["file"]} ({miss["reason"]}); '
            f'{cells} cell(s) {what} ({CREDENTIAL_MISSING})')


def apply_credentials(rows: list, missing: dict) -> None:
    """Runnable and stale rows of a model without its entry become ``credential_entry_missing``."""
    for r in rows:
        miss = missing.get(r['model_slug'])
        if miss and r['verdict'] in ('runnable', 'stale'):
            r['reason'] = (f'entry {miss["entry"]} missing or invalid in {miss["file"]}'
                           + (f' (plan verdict {r["verdict"]}: {r["reason"]})' if r['reason'] else ''))
            r['verdict'] = CREDENTIAL_MISSING


def drop_model_cells(b, queue: list, slug: str, miss: dict, out) -> int:
    """Remove every queued cell of ``slug`` without launching it: state ``skipped``, outcome
    ``credential_entry_missing`` (not in ``finish_order``, so no stop rule counts it); one output line."""
    gone = [c for c in queue if c['model_slug'] == slug]
    for cell in gone:
        key = cell_key(cell)
        b.state['cells'][key] = {**{k: cell[k] for k in ('category', 'task', 'model_slug', 'route', 'budget',
                                                          'phase')},
                                 'key': key, 'state': 'skipped', 'outcome': CREDENTIAL_MISSING,
                                 'reason': f'entry {miss["entry"]} missing or invalid in {miss["file"]}',
                                 'end_utc': utc()}
        queue.remove(cell)
    if gone:
        b.event('credential_missing', model=slug, entry=miss['entry'], file=miss['file'], cells=len(gone))
        b.save()
        out(credential_line(slug, miss, len(gone), 'not launched'))
    return len(gone)


# --------------------------------------------------------------------------- --plan-only
def call_plan(ctx: Ctx, cell: dict) -> dict:
    argv = ctx.argv(cell, 'plan')
    try:
        r = subprocess.run(argv, cwd=ctx.repo, env=ctx.env(cell), capture_output=True, text=True,
                           timeout=ctx.plan_timeout, stdin=subprocess.DEVNULL)
        code, out, err = r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        code, out, err = None, '', f'--plan-only timed out after {ctx.plan_timeout} s'
    except OSError as exc:
        code, out, err = None, '', f'{type(exc).__name__}: {exc}'
    wb = None
    for line in out.splitlines():
        if line.startswith('WB_PLAN='):
            try:
                wb = json.loads(line[len('WB_PLAN='):])
            except ValueError:
                wb = None
    tail = '\n'.join((out + '\n' + err).strip().splitlines()[-5:])
    return {'plan_exit': code, 'wb_plan': wb, 'plan_tail': None if wb is not None and code in (0, 3) else tail}


def needs(wb: dict, phase: str):
    """GPUs and Pods a cell is counted for while it runs (conservative: ``all`` = max of both phases)."""
    try:
        dg, dp = int(wb['dev']['gpus']), int(wb['dev']['pods'])
        eg, ep = int(wb['eval']['gpus_peak']), int(wb['eval']['pods_peak'])
    except (KeyError, TypeError, ValueError):
        return None
    if phase == 'dev':
        return dg, dp
    if phase == 'eval':
        return eg, ep
    return max(dg, eg), max(dp, ep)


def classify(ctx: Ctx, cell: dict, res: dict, allow_existing=()) -> tuple[str, str]:
    """verdict, reason. Verdicts: runnable, existing_retryable, recorded, running_elsewhere, stale,
    wrong_node, plan_failed, commit_mismatch, unknown_resources (``credential_entry_missing`` is set
    afterwards by :func:`apply_credentials`)."""
    wb, code = res.get('wb_plan'), res.get('plan_exit')
    if wb is None or code not in (0, 3):
        return 'plan_failed', f'--plan-only exit {code}: {res.get("plan_tail") or "no WB_PLAN line"}'
    if wb.get('node') not in (None, ctx.node):
        return 'wrong_node', f'WB_PLAN node {wb.get("node")} is not this machine ({ctx.node})'
    if (wb.get('task'), wb.get('model_slug'), wb.get('budget_seconds'), wb.get('phase')) != (
            cell['task'], cell['model_slug'], cell['budget'], cell['phase']):
        return 'plan_failed', f'WB_PLAN is for another cell: {wb}'
    if needs(wb, cell['phase']) is None:
        return 'unknown_resources', f'WB_PLAN gives no GPU/Pod numbers: {wb.get("dev")} {wb.get("eval")}'
    st = wb.get('existing_status')
    if wb.get('stale_eval') is True or (st == 'in_progress' and wb.get('owner_alive') is False):
        return 'stale', f'record {st}, owner_alive {wb.get("owner_alive")}, stale_eval {wb.get("stale_eval")}'
    if st == 'in_progress':
        return 'running_elsewhere', 'record in_progress and its owner is alive'
    if code == 3:
        return 'recorded', f'record {st}'
    if cell['phase'] == 'eval':
        rec = ctx.record(cell) or {}
        if ctx.commit and not str(rec.get('commit') or '') == ctx.commit:
            return 'commit_mismatch', f'the attempt to evaluate is at commit {rec.get("commit")}, not {ctx.commit}'
    if st is None or (cell['phase'] == 'eval' and st == 'submitted_eval_pending'):
        return 'runnable', ''
    if st in RETRYABLE:
        return ('runnable' if st in allow_existing else 'existing_retryable'), f'record {st}'
    return 'recorded', f'record {st} (exit {code})'


def plan_rows(ctx: Ctx, cells: list, jobs: int, allow_existing=()) -> list[dict]:
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as ex:
        results = list(ex.map(lambda c: call_plan(ctx, c), cells))
    rows = []
    for c, res in zip(cells, results):
        verdict, reason = classify(ctx, c, res, allow_existing)
        rows.append({**c, **res, 'verdict': verdict, 'reason': reason})
    return rows


def totals(rows: list, peak_ns=(1, 2, 4, 8)) -> dict:
    run = [r for r in rows if r['verdict'] in ('runnable', 'stale')]
    skipped = collections.Counter(r['verdict'] if r['verdict'] not in ('recorded', 'existing_retryable')
                                  else f'{r["verdict"]}:{(r["wb_plan"] or {}).get("existing_status")}' for r in rows
                                  if r not in run)
    dev_h = sum(r['budget'] * r['wb_plan']['dev']['gpus'] for r in run if r['phase'] != 'eval') / 3600
    ev_lo = ev_hi = 0.0
    unknown_time = 0
    for r in run:
        if r['phase'] == 'dev':
            continue
        e = r['wb_plan']['eval']
        if e.get('typical_seconds') is None or e.get('worst_seconds') is None:
            unknown_time += 1
        ev_lo += (e.get('typical_seconds') or 0) * e['gpus_peak'] / 3600
        ev_hi += (e.get('worst_seconds') or 0) * e['gpus_peak'] / 3600
    sizes = [needs(r['wb_plan'], r['phase']) for r in run]
    g = sorted((s[0] for s in sizes), reverse=True)
    p = sorted((s[1] for s in sizes), reverse=True)
    return {'cells': len(rows), 'cells_to_run': len(run), 'stale_to_recover': sum(r['verdict'] == 'stale' for r in run),
            'skipped': dict(sorted(skipped.items())), 'dev_gpu_hours_upper': round(dev_h, 2),
            'eval_gpu_hours_typical': round(ev_lo, 2), 'eval_gpu_hours_worst': round(ev_hi, 2),
            'eval_cells_without_time': unknown_time,
            'peak_if_n_at_once': {str(n): {'gpus': sum(g[:n]), 'pods': sum(p[:n])} for n in peak_ns}}


# --------------------------------------------------------------------------- ordering and limits
def order_cells(cells: list, order: str, model_order: list) -> list:
    rank = {s: i for i, s in enumerate(model_order)}

    def rr(group):
        by_model = collections.defaultdict(list)
        for c in sorted(group, key=lambda c: (c['budget'], task_key(c['task']))):
            by_model[c['model_slug']].append(c)
        queues = [by_model[s] for s in sorted(by_model, key=lambda s: rank.get(s, 999))]
        out = []
        while any(queues):
            for q in queues:
                if q:
                    out.append(q.pop(0))
        return out

    if order == 'model-round-robin':
        return rr(cells)
    if order == 'budget':
        return [c for b in sorted({c['budget'] for c in cells}) for c in rr([c for c in cells if c['budget'] == b])]
    if order == 'task':
        return sorted(cells, key=lambda c: (task_key(c['task']), c['budget'], rank.get(c['model_slug'], 999)))
    raise ValueError(f'order {order}')


@dataclass
class Limits:
    max_gpus: int
    max_pods: int
    max_cells: int
    max_per_model: int
    max_per_route: int | None = None

    def too_big(self, need) -> str | None:
        if need[0] > self.max_gpus:
            return f'needs {need[0]} GPUs > --max-gpus {self.max_gpus}'
        if need[1] > self.max_pods:
            return f'needs {need[1]} Pods > --max-pods {self.max_pods}'
        return None

    def fits(self, cell: dict, need, running: list, model_caps: dict | None = None) -> str | None:
        """None when ``cell`` can start next to ``running`` (dicts with need, model_slug, route).
        ``model_caps``: slug -> lower concurrency cap in force (the provider throttle)."""
        if len(running) + 1 > self.max_cells:
            return 'max-cells'
        if sum(r['need'][0] for r in running) + need[0] > self.max_gpus:
            return 'max-gpus'
        if sum(r['need'][1] for r in running) + need[1] > self.max_pods:
            return 'max-pods'
        if sum(r['model_slug'] == cell['model_slug'] for r in running) + 1 > self.max_per_model:
            return 'max-per-model'
        if self.max_per_route is not None and sum(r['route'] == cell['route'] for r in running) + 1 > self.max_per_route:
            return 'max-per-route'
        cap = (model_caps or {}).get(cell['model_slug'])
        if cap is not None and sum(r['model_slug'] == cell['model_slug'] for r in running) + 1 > cap:
            return 'provider-throttle'
        return None


# --------------------------------------------------------------------------- host safety
def host_reading(cgroup: Path = CGROUP, scratch: Path = SCRATCH, root: Path = Path('/')) -> dict:
    """This machine's own cgroup (as scripts/agentpod_host_check.sh; never /proc/loadavg, free, nproc)."""
    out = {'time_utc': utc()}
    try:
        lim = (cgroup / 'memory.max').read_text().split()[0]
        out['memory_limit_bytes'] = None if lim == 'max' else int(lim)
        stat = dict(l.split()[:2] for l in (cgroup / 'memory.stat').read_text().splitlines() if l.strip())
        out['memory_unreclaimable_bytes'] = sum(int(stat.get(k, 0)) for k in ('anon', 'shmem', 'slab'))
    except (OSError, ValueError, IndexError) as exc:
        out['memory_error'] = f'{type(exc).__name__}: {exc}'
    try:
        first = (cgroup / 'cpu.pressure').read_text().splitlines()[0]
        out['cpu_pressure_avg60'] = float(re.search(r'avg60=([0-9.]+)', first).group(1))
    except (OSError, ValueError, IndexError, AttributeError) as exc:
        out['cpu_error'] = f'{type(exc).__name__}: {exc}'
    for name, path in (('scratch', scratch), ('root', root)):
        try:
            st = os.statvfs(path)
            out[f'{name}_free_bytes'] = st.f_bavail * st.f_frsize
        except OSError as exc:
            out[f'{name}_error'] = f'{type(exc).__name__}: {exc}'
    return out


def host_refusal(h: dict, *, max_memory_fraction: float, min_scratch_free_gib: float, root_baseline_bytes,
                 root_drop_gib: float = 10.0, max_cpu_pressure: float = 10.0) -> list[str]:
    why = []
    for k in ('memory_error', 'cpu_error', 'scratch_error', 'root_error'):
        if k in h:
            why.append(f'cannot read {k[:-6]}: {h[k]}')
    lim, mem = h.get('memory_limit_bytes'), h.get('memory_unreclaimable_bytes')
    if 'memory_error' not in h:
        if lim is None:
            why.append('the cgroup has no memory limit to compare against')
        elif mem > max_memory_fraction * lim:
            why.append(f'unreclaimable memory {mem / GIB:.1f} GiB > {max_memory_fraction} of {lim / GIB:.1f} GiB')
    if h.get('cpu_pressure_avg60') is not None and h['cpu_pressure_avg60'] > max_cpu_pressure:
        why.append(f'cpu.pressure avg60 {h["cpu_pressure_avg60"]} > {max_cpu_pressure}')
    if h.get('scratch_free_bytes') is not None and h['scratch_free_bytes'] < min_scratch_free_gib * GIB:
        why.append(f'scratch free {h["scratch_free_bytes"] / GIB:.1f} GiB < {min_scratch_free_gib} GiB')
    if (h.get('root_free_bytes') is not None and root_baseline_bytes is not None
            and h['root_free_bytes'] < root_baseline_bytes - root_drop_gib * GIB):
        why.append(f'/ free {h["root_free_bytes"] / GIB:.1f} GiB dropped more than {root_drop_gib} GiB below its '
                   f'baseline {root_baseline_bytes / GIB:.1f} GiB')
    return why


# --------------------------------------------------------------------------- the detached cell wrapper
# Runs as `python3 -I -B -c WRAPPER exit_file pid_file log max_bytes cwd argv...` in its own session.
# The cell command writes straight to the log file (no pipe: it survives the wrapper); the wrapper
# rotates the log (copy to .1, truncate) above max_bytes and writes the exit file atomically.
WRAPPER = r'''
import datetime, json, os, shutil, signal, subprocess, sys
def utc(): return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
def atomic(p, o):
    with open(p + '.tmp', 'w') as f:
        f.write(json.dumps(o)); f.flush(); os.fsync(f.fileno())
    os.replace(p + '.tmp', p)
exit_file, pid_file, log, maxb, cwd = sys.argv[1:6]; argv = sys.argv[6:]; maxb = int(maxb)
for s in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM): signal.signal(s, signal.SIG_IGN)
start = utc(); atomic(pid_file, {'pid': os.getpid(), 'start_utc': start})
def child_signals():
    for s in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM): signal.signal(s, signal.SIG_DFL)
fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
rotations, rc = 0, None
try:
    p = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=fd, stderr=fd, preexec_fn=child_signals)
except OSError as e:
    os.write(fd, ('batch wrapper: could not start the cell command: %s\n' % e).encode()); p, rc = None, 127
os.close(fd)
while p is not None:
    try:
        rc = p.wait(timeout=2); break
    except subprocess.TimeoutExpired:
        pass
    try:
        if os.path.getsize(log) > maxb:
            shutil.copyfile(log, log + '.1'); os.truncate(log, 0); rotations += 1
            with open(log, 'a') as f: f.write('[batch: log rotated to %s.1 at %s]\n' % (log, utc()))
    except OSError:
        pass
try:
    with open(log, 'rb') as f:
        f.seek(max(0, os.path.getsize(log) - 8192)); tail = f.read().decode('utf-8', 'replace').splitlines()[-30:]
except OSError:
    tail = []
atomic(exit_file, {'exit_code': rc, 'start_utc': start, 'end_utc': utc(), 'log_rotations': rotations, 'tail': tail})
'''


def wrapper_alive(pid_file: Path, exit_file: Path) -> bool:
    info = read_json(pid_file) or {}
    pid = info.get('pid')
    if not isinstance(pid, int):
        return False
    try:
        cmd = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
        stat = Path(f'/proc/{pid}/stat').read_text()
    except OSError:
        return False
    if stat.rsplit(')', 1)[-1].split()[0] == 'Z':        # a zombie child of ours: finished
        return False
    return str(exit_file).encode() in cmd


# --------------------------------------------------------------------------- cost
def load_run_json(ctx: Ctx, rec: dict | None, *, since: float | None):
    """(run.json dict or None, info): the development ``run.json`` of ``rec``'s attempt, if this launch made it."""
    if not isinstance(rec, dict):
        return None, {'cost_usd': None, 'cost_note': 'no record'}
    started = parse_utc(rec.get('started_utc'))
    if since is not None and (started is None or started < since - 120):
        return None, {'cost_usd': None,
                      'cost_note': f'record attempt started {rec.get("started_utc")}, before this launch'}
    rd = rec.get('run_dir')
    if not rd:
        return None, {'cost_usd': None, 'cost_note': 'record has no run_dir'}
    p = Path(rd)
    p = (p if p.is_absolute() else ctx.repo / p) / 'run.json'
    run = read_json(p)
    if not isinstance(run, dict):
        return None, {'cost_usd': None, 'cost_note': f'no readable {p}', 'run_json': str(p)}
    return run, {'run_json': str(p)}


def read_cost(ctx: Ctx, rec: dict | None, *, since: float | None) -> dict:
    """The cost the harness recorded for the development run of ``rec`` (never invented)."""
    run, info = load_run_json(ctx, rec, since=since)
    return cost_of(run, info)


def cost_of(run, info: dict) -> dict:
    if run is None:
        return info
    p = info['run_json']
    fm =((run.get('after_session') or {}).get('final_metrics') or {}) if isinstance(run.get('after_session'), dict) else {}
    cost = fm.get('total_cost_usd')
    src = (fm.get('extra') or {}).get('cost_source') if isinstance(fm.get('extra'), dict) else None
    if isinstance(cost, bool) or not isinstance(cost, (int, float)):
        return {'cost_usd': None, 'cost_note': 'run.json has no after_session.final_metrics.total_cost_usd',
                'run_json': str(p)}
    return {'cost_usd': float(cost), 'cost_source': src, 'run_json': str(p)}


# --------------------------------------------------------------------------- provider errors
PROVIDER_FIELDS = ('provider_error_exits', 'provider_error_lost_seconds', 'early_exit_reason')


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def read_provider(run) -> dict:
    """``provider_error_exits``, ``provider_error_lost_seconds``, ``early_exit_reason`` from ``run.json``
    ``session`` (the runner copies the session result there); None when absent (older runs)."""
    s = run.get('session') if isinstance(run, dict) else None
    s = s if isinstance(s, dict) else {}
    r = s.get('early_exit_reason')
    return {'provider_error_exits': _num(s.get('provider_error_exits')),
            'provider_error_lost_seconds': _num(s.get('provider_error_lost_seconds')),
            'early_exit_reason': r if isinstance(r, str) else None}


def rate_limit_reason(c: dict, loss_seconds: float) -> str | None:
    """Why a finished cell counts as rate-limited by its provider, or None."""
    if c.get('early_exit_reason') == 'provider_error_limit':
        return 'early_exit_reason provider_error_limit'
    lost = _num(c.get('provider_error_lost_seconds'))
    if lost is not None and lost > loss_seconds:
        return f'lost {lost:g} s to provider errors > {loss_seconds:g} s'
    return None


# --------------------------------------------------------------------------- stops
@dataclass
class StopRules:
    max_cost_usd: float | None
    cost_stop_fraction: float = 0.8
    max_unpriced: int | None = None
    model_failures: int = 2
    route_models: int = 3
    max_infra_errors: int = 5
    provider_loss_seconds: float = 300.0
    provider_throttle: bool = True
    assumed_cost: dict = field(default_factory=dict)        # slug -> USD per cell without a cost figure


def mark_cells(state: dict, rules: StopRules) -> None:
    """Write ``rate_limited`` and ``cost_assumed``/``assumed_cost_usd`` into every finished cell, from its raw
    fields and ``rules`` (the same functions :func:`derive_stops` uses, so state and stops agree)."""
    for c in state['cells'].values():
        if c.get('state') != 'done':
            continue
        c['rate_limited'] = rate_limit_reason(c, rules.provider_loss_seconds) is not None
        a = rules.assumed_cost.get(c['model_slug']) if c.get('priced') is False else None
        c['cost_assumed'] = a is not None
        c['assumed_cost_usd'] = a


def _started_after(c: dict, thr: dict) -> bool:
    """Was cell ``c`` launched after the throttle cell had finished? Exact via ``finished_before_launch`` (the
    length of ``finish_order`` at launch); for cells without it (adopted, or launched by an older launcher) by time."""
    fb = c.get('finished_before_launch')
    if isinstance(fb, int) and not isinstance(fb, bool):
        return fb > thr['index']
    a, e = parse_utc(c.get('launch_utc')), parse_utc(thr.get('end_utc'))
    return a is not None and e is not None and a > e


def derive_stops(state: dict, rules: StopRules) -> dict:
    """Stops in force, derived from the finished cells (so a restart sees the same)."""
    order = [k for k in state['finish_order'] if k in state['cells']]
    done = [state['cells'][k] for k in order]
    streak, stopped_models, throttled = collections.Counter(), {}, {}
    infra = 0
    for i, c in enumerate(done):
        m = c['model_slug']
        kind = c.get('failure_kind')
        if kind == 'infra':
            infra += 1
        elif kind == 'failure':
            streak[m] += 1
            if streak[m] >= rules.model_failures and m not in stopped_models:
                stopped_models[m] = (f'{rules.model_failures} consecutive cells ended with status error '
                                     f'or a failed command (last {c["key"]})')
        elif kind == 'ok':
            streak[m] = 0
        why = rate_limit_reason(c, rules.provider_loss_seconds) if rules.provider_throttle else None
        if why is None:
            continue
        if m not in throttled:
            throttled[m] = {'cell': c['key'], 'index': i, 'end_utc': c.get('end_utc'), 'reason': why}
        elif _started_after(c, throttled[m]) and m not in stopped_models:
            stopped_models[m] = (f'rate-limited at concurrency 1: {c["key"]} ({why}) was launched after the '
                                 f'throttle set by {throttled[m]["cell"]}')
    routes = collections.defaultdict(set)
    for c in done:
        if c['model_slug'] in stopped_models:
            routes[c['route']].add(c['model_slug'])
    stopped_routes = {r: f'{len(ms)} models stopped: {sorted(ms)}' for r, ms in routes.items()
                      if len(ms) >= rules.route_models}
    priced = [c for c in done if c.get('priced') is True]
    assumed = [c for c in done if c.get('priced') is False and c['model_slug'] in rules.assumed_cost]
    unpriced = [c for c in done if c.get('priced') is False and c['model_slug'] not in rules.assumed_cost]
    measured = sum(c['cost_usd'] for c in priced)
    assumed_usd = sum(float(rules.assumed_cost[c['model_slug']]) for c in assumed)
    total = measured + assumed_usd
    stop_all = []
    if rules.max_cost_usd is not None and total >= rules.max_cost_usd * rules.cost_stop_fraction:
        stop_all.append(f'cost {total:.2f} USD >= {rules.cost_stop_fraction} x {rules.max_cost_usd} USD'
                        + (f' (measured {measured:.2f} + assumed {assumed_usd:.2f})' if assumed else ''))
    if rules.max_unpriced is not None and len(unpriced) > rules.max_unpriced:
        stop_all.append(f'{len(unpriced)} finished cells have no cost figure (> --max-unpriced {rules.max_unpriced})')
    if infra > rules.max_infra_errors:
        stop_all.append(f'{infra} infra_error cells (> --max-infra-errors {rules.max_infra_errors})')
    return {'models': stopped_models, 'routes': stopped_routes, 'all': stop_all, 'cost_usd': round(measured, 6),
            'assumed_usd': round(assumed_usd, 6), 'counted_usd': round(total, 6), 'assumed': len(assumed),
            'priced': len(priced), 'unpriced': len(unpriced), 'infra_errors': infra,
            'throttled': {m: {k: t[k] for k in ('cell', 'reason')} for m, t in throttled.items()}}


# --------------------------------------------------------------------------- state
class Batch:
    def __init__(self, state_dir: Path, plan: dict):
        self.dir = Path(state_dir)
        (self.dir / 'cells').mkdir(parents=True, exist_ok=True)
        self.plan = plan
        self.state = read_json(self.dir / 'state.json') or {
            'schema': STATE_SCHEMA, 'plan': plan.get('name'), 'created_utc': utc(), 'cells': {},
            'finish_order': [], 'root_free_baseline_bytes': None}
        self._events = open(self.dir / 'events.jsonl', 'a')

    def event(self, kind: str, **kw) -> None:
        self._events.write(json.dumps({'time_utc': utc(), 'event': kind, **kw}, default=str) + '\n')
        self._events.flush()

    def save(self) -> None:
        self.state['updated_utc'] = utc()
        write_atomic(self.dir / 'state.json', self.state)

    def files(self, key: str) -> dict:
        base = self.dir / 'cells' / key.replace('/', '_')
        return {'log': Path(f'{base}.log'), 'exit': Path(f'{base}.exit.json'), 'pid': Path(f'{base}.pid.json'),
                'recover_log': Path(f'{base}.recover.log')}


def finish_cell(ctx: Ctx, b: Batch, key: str, exit_info: dict | None, rules: StopRules | None = None) -> dict:
    c = b.state['cells'][key]
    code = exit_info.get('exit_code') if exit_info else None
    rec = ctx.record(c)
    launched = parse_utc(c.get('launch_utc'))
    fresh = isinstance(rec, dict) and (parse_utc(rec.get('updated_utc')) or 0) >= (launched or 0) - 120
    status = rec.get('status') if fresh else None
    c.update(state='done', end_utc=utc(), exit_code=code, record_status=status,
             tail=(exit_info or {}).get('tail', [])[-15:] if code not in (0, 3) else None)
    if code == 3:
        c['outcome'], c['failure_kind'] = 'refused_existing', 'neutral'
    elif code == 0:
        c['outcome'] = status or 'no_fresh_record'
    else:
        c['outcome'] = 'command_failed'
        if exit_info is None:
            c['note'] = 'the wrapper ended without an exit file (exit code unknown)'
    if c['outcome'] != 'refused_existing':
        if status == 'infra_error':
            c['failure_kind'] = 'infra'
        elif code != 0 or status == 'error':
            c['failure_kind'] = 'failure'
        else:
            c['failure_kind'] = 'ok'
    # cost: only for steps that ran a development session; each run_dir counted once
    # provider errors: from the same run.json, under ``session``; None when absent
    provider = dict.fromkeys(PROVIDER_FIELDS)
    if c['phase'] != 'eval' and code != 3:
        run, info = load_run_json(ctx, rec, since=launched)
        cost = cost_of(run, info)
        counted = {x.get('run_json') for k, x in b.state['cells'].items() if k != key and x.get('priced')}
        if cost.get('cost_usd') is not None and cost.get('run_json') in counted:
            cost = {'cost_usd': None, 'cost_note': 'run.json already counted for another cell'}
            run = None
        c.update(cost)
        c['priced'] = cost.get('cost_usd') is not None
        if run is not None:
            provider = read_provider(run)
    else:
        c['priced'] = None
    c.update(provider)
    b.state['finish_order'].append(key)
    mark_cells(b.state, rules or StopRules(**(b.state.get('rules') or {'max_cost_usd': None})))
    b.event('finish', cell=key, exit_code=code, record_status=status, outcome=c['outcome'],
            cost_usd=c.get('cost_usd'), cost_source=c.get('cost_source'), cost_note=c.get('cost_note'),
            cost_assumed=c.get('cost_assumed'), rate_limited=c.get('rate_limited'),
            **{k: c.get(k) for k in PROVIDER_FIELDS}, tail=c.get('tail'))
    b.save()
    return c


def launch_cell(ctx: Ctx, b: Batch, cell: dict, need) -> None:
    key = cell_key(cell)
    f = b.files(key)
    for p in (f['exit'], f['pid']):
        if p.exists():
            p.replace(p.with_name(p.name + f'.old-{int(time.time())}'))
    argv = ctx.argv(cell, 'run')
    wrapper = [sys.executable, '-I', '-B', '-c', WRAPPER, str(f['exit']), str(f['pid']), str(f['log']),
               str(LOG_ROTATE_BYTES), str(ctx.repo), *argv]
    proc = subprocess.Popen(wrapper, cwd=ctx.repo, env=ctx.env(cell), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    b.state['cells'][key] = {**{k: cell[k] for k in ('category', 'task', 'model_slug', 'route', 'budget', 'phase')},
                             'key': key, 'state': 'running', 'need': list(need), 'launch_utc': utc(),
                             # cells finished before this launch (orders this launch against throttles)
                             'finished_before_launch': len(b.state['finish_order']),
                             'wrapper_pid': proc.pid, 'argv': argv, 'log': str(f['log'])}
    b.event('launch', cell=key, gpus=need[0], pods=need[1], argv=argv, wrapper_pid=proc.pid)
    b.save()
    return proc


def recover(ctx: Ctx, b: Batch, cell: dict) -> int | None:
    f = b.files(cell_key(cell))
    argv = ctx.argv(cell, 'recover')
    b.event('recover_start', cell=cell_key(cell), argv=argv)
    with open(f['recover_log'], 'a') as log:
        try:
            code = subprocess.run(argv, cwd=ctx.repo, env=ctx.env(cell), stdin=subprocess.DEVNULL, stdout=log,
                                  stderr=subprocess.STDOUT, timeout=3600).returncode
        except subprocess.TimeoutExpired:
            code = None
    b.event('recover_end', cell=cell_key(cell), exit_code=code, log=str(f['recover_log']))
    return code


# --------------------------------------------------------------------------- run
class Interrupt:
    def __init__(self):
        self.count = 0

    def __call__(self, signum, frame):
        self.count += 1


def resolve_commit(repo: Path, commit: str) -> str:
    if re.fullmatch(r'[0-9a-f]{40}', commit):
        return commit
    r = subprocess.run(['git', '-C', str(repo), 'rev-parse', '--verify', f'{commit}^{{commit}}'],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise ValueError(f'--commit {commit}: {r.stderr.strip()}')
    return r.stdout.strip()


def run_batch(ctx: Ctx, b: Batch, *, limits: Limits, rules: StopRules, order: str, model_order: list,
              recover_stale: bool, host_opts: dict, poll: float, host_reader=host_reading, out=print,
              launch_interval: float = 0.0) -> int:
    lockf = open(b.dir / 'run.lock', 'w')
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        out(f'another launcher is running this batch ({b.dir})')
        return 2
    intr = Interrupt()
    old = {s: signal.signal(s, intr) for s in (signal.SIGINT, signal.SIGTERM)}
    try:
        return _run(ctx, b, limits, rules, order, model_order, recover_stale, host_opts, poll, host_reader, intr, out,
                    launch_interval)
    finally:
        for s, h in old.items():
            signal.signal(s, h)
        lockf.close()


def _run(ctx, b, limits, rules, order, model_order, recover_stale, host_opts, poll, host_reader, intr, out,
         launch_interval: float = 0.0) -> int:
    st = b.state
    allow_existing = tuple(b.plan.get('allow_existing') or ())
    if st.get('root_free_baseline_bytes') is None:
        st['root_free_baseline_bytes'] = host_reader().get('root_free_bytes')
    b.event('run_start', pid=os.getpid(), limits=limits.__dict__, rules=rules.__dict__, order=order,
            commit=ctx.commit, recover_stale=recover_stale)
    procs = {}
    # adopt cells left running (or finished) by an earlier launcher, and wrapper files the state missed
    for row in b.plan['rows']:
        key = cell_key(row)
        f = b.files(key)
        c = st['cells'].get(key)
        if (c is None and f['pid'].exists()) or (c is not None and c.get('state') == 'running'):
            if c is None:
                st['cells'][key] = c = {**{k: row[k] for k in ('category', 'task', 'model_slug', 'route', 'budget',
                                                                'phase')}, 'key': key, 'state': 'running',
                                        'need': list(needs(row['wb_plan'], row['phase']) or (0, 0)),
                                        'launch_utc': (read_json(f['pid']) or {}).get('start_utc'),
                                        'log': str(f['log'])}
            b.event('adopt', cell=key)
    mark_cells(st, rules)               # this run's rules over the cells an earlier launcher finished
    b.save()
    queue = [r for r in order_cells([r for r in b.plan['rows'] if r['verdict'] in ('runnable', 'stale')],
                                    order, model_order) if cell_key(r) not in st['cells']]
    planned_missing = collections.Counter(r['model_slug'] for r in b.plan['rows']
                                          if r['verdict'] == CREDENTIAL_MISSING)
    for slug, n in sorted(planned_missing.items()):
        miss = ((b.plan.get('credentials') or {}).get('missing') or {}).get(slug) or {
            'entry': '?', 'file': '?', 'reason': 'marked in the plan'}
        out(credential_line(slug, miss, n, 'not launched (marked in the plan; plan again once the entry '
                                                 'exists)'))
    for slug, miss in credential_check([c['model_slug'] for c in queue], ctx.credentials()).items():
        if miss:
            drop_model_cells(b, queue, slug, miss, out)
    last_refusal, last_stops, last_throttled, said_stop = None, None, {}, False
    # --launch-interval-seconds: at least this long between two launches of this launcher, so that a wave of
    # cells does not create all its Pods in the same minute (observed: 10 of 36 simultaneous agent Pods sat
    # behind the Kueue topology scheduling gate and had to be recreated; 0 of 12 in the wave before).
    last_launch = None
    while True:
        # 1. finished cells
        for key, c in list(st['cells'].items()):
            if c.get('state') != 'running':
                continue
            f = b.files(key)
            p = procs.get(key)
            if p is not None:
                p.poll()
            if f['exit'].exists():
                finish_cell(ctx, b, key, read_json(f['exit']), rules)
                procs.pop(key, None)
            elif (p is not None and p.returncode is not None) or (
                    p is None and not wrapper_alive(f['pid'], f['exit'])
                    and time.time() - (parse_utc(c.get('launch_utc')) or 0) > 30):
                finish_cell(ctx, b, key, None, rules)
                procs.pop(key, None)
        running = [c for c in st['cells'].values() if c.get('state') == 'running']
        stops = derive_stops(st, rules)
        for m, t in stops['throttled'].items():
            if m not in last_throttled:
                b.event('throttle', model=m, cell=t['cell'], reason=t['reason'], cap=1)
                out(f'THROTTLE model {m}: at most 1 concurrent cell from now on ({t["cell"]}: {t["reason"]})')
        last_throttled = stops['throttled']
        caps = {m: 1 for m in stops['throttled']}
        view = {k: stops[k] for k in ('models', 'routes', 'all')}
        if view != last_stops:
            if any(view.values()):
                b.event('stops', **view)
                for k, v in view.items():
                    for line in (v.items() if isinstance(v, dict) else [(None, x) for x in v]):
                        out(f'STOP {k}{"" if line[0] is None else " " + line[0]}: {line[1]}')
            last_stops = view
        stopping = intr.count > 0 or bool(stops['all'])
        if intr.count >= 2:
            b.event('detach', running=[c['key'] for c in running])
            out(f'second interrupt: leaving {len(running)} running cell(s) detached; restart `run` to follow them')
            b.save()
            return 130
        if intr.count == 1 and not said_stop:
            said_stop = True
            b.event('interrupt', running=[c['key'] for c in running])
            out(f'interrupt: no new launches; waiting for {len(running)} running cell(s) (interrupt again to detach)')

        def held(cell):
            return cell['model_slug'] in stops['models'] or cell['route'] in stops['routes']
        launchable = [] if stopping else [c for c in queue if not held(c)]
        if not running and not launchable:
            break
        launched = False
        spaced = (launch_interval <= 0 or last_launch is None
                  or time.monotonic() - last_launch >= launch_interval)
        if launchable and spaced:
            launched = _try_launch(ctx, b, queue, launchable, running, limits, recover_stale, allow_existing,
                                   host_opts, host_reader, procs, out, caps)
            if isinstance(launched, list):          # a host refusal (list of reasons)
                if launched != last_refusal:
                    b.event('host_refusal', reasons=launched)
                    out('host refusal: ' + '; '.join(launched))
                last_refusal, launched = launched, False
            elif launched:
                last_refusal = None
                last_launch = time.monotonic()
        if not launched:
            # while only the launch interval holds a launch back, wake up when it has passed
            wait = poll
            if launchable and not spaced:
                wait = min(poll, max(0.01, launch_interval - (time.monotonic() - last_launch)))
            time.sleep(wait)
    stops = derive_stops(st, rules)
    left = [cell_key(c) for c in queue]
    b.event('run_end', remaining=left, stops={k: stops[k] for k in ('models', 'routes', 'all')},
            interrupted=intr.count > 0)
    b.save()
    out(f'batch ended: {len(left)} cell(s) not launched; cost {stops["cost_usd"]:.2f} USD over {stops["priced"]} '
        f'priced cell(s), {stops["unpriced"]} unpriced, {stops["infra_errors"]} infra_error'
        + (f'; assumed {stops["assumed_usd"]:.2f} USD over {stops["assumed"]} cell(s)' if stops['assumed'] else '')
        + (f'; throttled: {sorted(stops["throttled"])}' if stops['throttled'] else ''))
    return 0


def _try_launch(ctx, b, queue, launchable, running, limits, recover_stale, allow_existing, host_opts, host_reader,
                procs, out, caps=None):
    """Launch at most one cell. True: launched; False: nothing fits now; list: host refusal reasons."""
    st = b.state
    for cell in list(launchable):
        key = cell_key(cell)
        if not any(cell_key(c) == key for c in queue):       # dropped earlier in this pass
            continue
        need = needs(cell['wb_plan'], cell['phase'])
        big = limits.too_big(need)
        if big:
            _skip(b, queue, cell, 'too_big', big, out)
            continue
        if limits.fits(cell, need, running, caps):
            continue
        miss = credential_check([cell['model_slug']], ctx.credentials())[cell['model_slug']]
        if miss:                                            # the file changed after the plan / the run start
            drop_model_cells(b, queue, cell['model_slug'], miss, out)
            continue
        # this machine's memory and disk first (before any command of the cell runs), then a fresh
        # --plan-only right before the launch
        why = host_refusal(host_reader(), root_baseline_bytes=st.get('root_free_baseline_bytes'), **host_opts)
        if why:
            return why
        res = call_plan(ctx, cell)
        verdict, reason = classify(ctx, cell, res, allow_existing)
        if verdict == 'stale':
            if not recover_stale:
                _skip(b, queue, cell, 'stale_not_recovered', reason + ' (run with --recover-stale)', out)
                continue
            code = recover(ctx, b, cell)
            if code != 0:
                _skip(b, queue, cell, 'recover_failed', f'--recover-stale exit {code}', out)
                continue
            res = call_plan(ctx, cell)
            verdict, reason = classify(ctx, cell, res, allow_existing + ('infra_error',))
            st.setdefault('recovered', []).append(key)
        elif verdict == 'existing_retryable' and key in st.get('recovered', []):
            verdict = 'runnable'
        if verdict != 'runnable':
            _skip(b, queue, cell, verdict, reason, out)
            continue
        fresh = needs(res['wb_plan'], cell['phase'])
        if fresh != need:
            cell = {**cell, 'wb_plan': res['wb_plan']}
            need = fresh
            big = limits.too_big(need)
            if big:
                _skip(b, queue, cell, 'too_big', big, out)
                continue
            if limits.fits(cell, need, running, caps):
                continue
        why = host_refusal(host_reader(), root_baseline_bytes=st.get('root_free_baseline_bytes'), **host_opts)
        if why:
            return why
        procs[key] = launch_cell(ctx, b, cell, need)
        queue.remove(next(c for c in queue if cell_key(c) == key))
        out(f'launch {key} ({need[0]} GPUs, {need[1]} Pods; running {len(running) + 1})')
        return True
    return False


def _skip(b, queue, cell, outcome, reason, out):
    key = cell_key(cell)
    b.state['cells'][key] = {**{k: cell[k] for k in ('category', 'task', 'model_slug', 'route', 'budget', 'phase')},
                             'key': key, 'state': 'skipped', 'outcome': outcome, 'reason': reason, 'end_utc': utc()}
    queue.remove(next(c for c in queue if cell_key(c) == key))
    b.event('skip', cell=key, outcome=outcome, reason=reason)
    b.save()
    out(f'skip {key}: {outcome}: {reason}')


# --------------------------------------------------------------------------- dry run
def simulate(rows: list, limits: Limits, order: str, model_order: list, *, worst: bool = False) -> dict:
    """Event simulation of the launch order under the limits (durations: budget + evaluation time)."""
    queue = order_cells(rows, order, model_order)
    launches, skipped, running, t = [], [], [], 0.0
    peak_g = peak_p = 0
    heap = []

    def duration(r):
        e = r['wb_plan']['eval']
        ev = (e.get('worst_seconds') if worst else e.get('typical_seconds')) or 0
        return {'dev': r['budget'], 'eval': ev}.get(r['phase'], r['budget'] + ev)
    while queue or running:
        progressed = True
        while progressed:
            progressed = False
            for r in list(queue):
                need = needs(r['wb_plan'], r['phase'])
                big = limits.too_big(need)
                if big:
                    skipped.append((cell_key(r), big))
                    queue.remove(r)
                    continue
                cell = {**r, 'need': need}
                if limits.fits(cell, need, running) is None:
                    running.append(cell)
                    heapq.heappush(heap, (t + duration(r), id(cell), cell))
                    queue.remove(r)
                    launches.append({'start_s': t, 'key': cell_key(r), 'gpus': need[0], 'pods': need[1]})
                    peak_g = max(peak_g, sum(c['need'][0] for c in running))
                    peak_p = max(peak_p, sum(c['need'][1] for c in running))
                    progressed = True
                    break
        if not heap:
            break
        t, _, done = heapq.heappop(heap)
        running.remove(done)
    return {'launches': launches, 'skipped': skipped, 'peak_gpus': peak_g, 'peak_pods': peak_p, 'makespan_s': t}


def hms(s: float) -> str:
    s = int(s)
    return f'{s // 3600:d}:{s % 3600 // 60:02d}'


# --------------------------------------------------------------------------- status
def status_text(state_dir: Path) -> str:
    st = read_json(state_dir / 'state.json') or {'cells': {}, 'finish_order': []}
    plan = read_json(state_dir / 'plan.json') or {'rows': []}
    cells = st['cells']
    lines = [f'batch {state_dir}  (plan {plan.get("name")}, {len(plan["rows"])} cells; state updated '
             f'{st.get("updated_utc")})']
    run = [c for c in cells.values() if c.get('state') == 'running']
    lines.append(f'running: {len(run)}  GPUs {sum(c["need"][0] for c in run)}  Pods {sum(c["need"][1] for c in run)}')
    for c in sorted(run, key=lambda c: c.get('launch_utc') or ''):
        lines.append(f'  {c["key"]}  since {c.get("launch_utc")}  {c["need"][0]} GPUs {c["need"][1]} Pods')
    by = collections.Counter(c.get('outcome') for c in cells.values() if c.get('state') == 'done')
    lines.append('done: ' + (', '.join(f'{k} {v}' for k, v in sorted(by.items(), key=str)) or 'none'))
    sk = collections.Counter(c.get('outcome') for c in cells.values() if c.get('state') == 'skipped')
    lines.append('skipped at launch: ' + (', '.join(f'{k} {v}' for k, v in sorted(sk.items())) or 'none'))
    candidates = [r for r in plan['rows'] if r['verdict'] in ('runnable', 'stale')]
    remaining = [cell_key(r) for r in candidates if cell_key(r) not in cells]
    lines.append(f'remaining (not launched): {len(remaining)}')
    rules = StopRules(**(st.get('rules') or {'max_cost_usd': None}))
    s = derive_stops(st, rules)
    lines.append(f'cost so far: {s["cost_usd"]:.2f} USD over {s["priced"]} priced cell(s); unpriced cells: '
                 f'{s["unpriced"]}; infra_error: {s["infra_errors"]}'
                 + (f'; stop at {rules.cost_stop_fraction} x {rules.max_cost_usd} USD' if rules.max_cost_usd else ''))
    if rules.assumed_cost or s['assumed']:
        lines.append(f'assumed cost: {s["assumed_usd"]:.2f} USD over {s["assumed"]} cell(s) without a cost figure '
                     f'({", ".join(f"{k}={v:g}" for k, v in sorted(rules.assumed_cost.items()))} USD per cell); '
                     f'measured {s["cost_usd"]:.2f} USD; counted toward the cost limit {s["counted_usd"]:.2f} USD')
    for c in cells.values():
        if c.get('priced') is False:
            kind = 'assumed' if c['model_slug'] in rules.assumed_cost else 'unpriced'
            lines.append(f'  {kind} {c["key"]}: {c.get("cost_note")}')
    lines.append('provider throttle: ' + (f'on (rate-limited: lost > {rules.provider_loss_seconds:g} s or '
                                          f'provider_error_limit)' if rules.provider_throttle else 'off'))
    done = [c for c in cells.values() if c.get('state') == 'done']
    for m in sorted({c['model_slug'] for c in done}):
        mc = [c for c in done if c['model_slug'] == m]
        rl = [c for c in mc if rate_limit_reason(c, rules.provider_loss_seconds) is not None]
        lost = sum(_num(c.get('provider_error_lost_seconds')) or 0 for c in mc)
        line = f'  model {m}: finished {len(mc)}, rate-limited {len(rl)}, provider-error lost {lost:g} s'
        if m in s['models']:
            line += f'; stopped: {s["models"][m]}'
        if m in s['throttled']:
            line += f'; throttled to 1 by {s["throttled"][m]["cell"]} ({s["throttled"][m]["reason"]})'
        lines.append(line)
    for k in ('models', 'routes'):
        for name, why in s[k].items():
            lines.append(f'STOP {k[:-1]} {name}: {why}')
    for why in s['all']:
        lines.append(f'STOP all: {why}')
    failed = [c for c in cells.values() if c.get('outcome') == 'command_failed']
    for c in failed:
        lines.append(f'  command_failed {c["key"]}: exit {c.get("exit_code")}; log {c.get("log")}')
    return '\n'.join(lines)


# --------------------------------------------------------------------------- CLI
def _csv(s):
    return [x for x in (s or '').split(',') if x]


def _common(ap):
    ap.add_argument('--repo', type=Path, default=REPO, help='workspace the cell commands run in (default: this one)')
    ap.add_argument('--records-root', type=Path, default=None,
                    help='passed to every cell command; default: theirs (results/records)')
    ap.add_argument('--node', choices=('node1', 'node2'), default=None,
                    help='this machine (default: detected as c4_official does); must match the categories')
    ap.add_argument('--command-table', default=None, help=argparse.SUPPRESS)       # tests: fake cell commands
    ap.add_argument('--jobs', type=int, default=4, help='parallel --plan-only calls (default 4)')
    # tests: the credential file checked for entry names (the category commands always read routes.CREDENTIAL_FILE)
    ap.add_argument('--credential-file', type=Path, default=None, help=argparse.SUPPRESS)


def _limits_args(ap, required: bool):
    ap.add_argument('--max-gpus', type=int, required=required)
    ap.add_argument('--max-pods', type=int, required=required)
    ap.add_argument('--max-cells', type=int, required=required, help='concurrent cell commands on this machine')
    ap.add_argument('--max-per-model', type=int, required=required, help='concurrent cells per model slug')
    ap.add_argument('--max-per-route', type=int, default=None)
    ap.add_argument('--order', choices=('model-round-robin', 'budget', 'task'), default='model-round-robin')


def parser():
    ap = argparse.ArgumentParser(prog='scripts/agentpod_batch.py', description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('plan', help='cell table + --plan-only of every cell -> <state dir>/plan.json')
    _common(p)
    p.add_argument('--name', required=True)
    p.add_argument('--state-dir', type=Path, default=None, help=f'default {DEFAULT_STATE_ROOT}/<name>')
    p.add_argument('--categories', default=None, help='C1,C2 (default: this machine\'s)')
    p.add_argument('--tasks', default=None)
    p.add_argument('--model-slugs', default=None)
    p.add_argument('--budgets', default=None)
    p.add_argument('--phase', choices=PHASES, default='all')
    p.add_argument('--commit', default=None, help='passed to --plan-only; run --commit must be the same')
    p.add_argument('--allow-existing', default='', help='error,infra_error: also run cells whose record has '
                   'that status (a new attempt); default none')
    p.add_argument('--peak-n', default='1,2,4,8,16')
    p.add_argument('--category-node', action='append', default=[], metavar='CAT=NODE',
                   help='plan category CAT on NODE instead of its home machine (explicit, recorded in plan.json; '
                        'e.g. C2=node2)')
    p.add_argument('--c2-work-dir', type=Path, default=None,
                   help='absolute --work-dir for every C2 command (recorded in plan.json)')
    r = sub.add_parser('run', help='launch the plan\'s cells under the limits (or --dry)')
    _common(r)
    r.add_argument('--plan', type=Path, required=True)
    r.add_argument('--state-dir', type=Path, default=None, help='default: the plan file\'s directory')
    _limits_args(r, True)
    r.add_argument('--commit', required=True, help='one commit for every cell')
    r.add_argument('--dry', action='store_true')
    r.add_argument('--max-cost-usd', type=float, default=None, help='required unless --dry')
    r.add_argument('--cost-stop-fraction', type=float, default=0.8)
    r.add_argument('--max-unpriced', type=int, default=None, help='required unless --dry')
    r.add_argument('--model-failures', type=int, default=2, help='K consecutive failures stop a model')
    r.add_argument('--route-models', type=int, default=3, help='M stopped models stop their route')
    r.add_argument('--max-infra-errors', type=int, default=5)
    r.add_argument('--provider-loss-seconds', type=float, default=300.0,
                   help='a finished cell that lost more than X s to provider errors (or ended with '
                        'provider_error_limit) is rate-limited: its model drops to 1 concurrent cell, and a second '
                        'such cell launched after that stops the model (default 300; must be > 0)')
    r.add_argument('--no-provider-throttle', action='store_true', help='switch the provider throttle off')
    r.add_argument('--assumed-cost', action='append', default=[], metavar='SLUG=USD',
                   help='USD per finished cell without a cost figure for model SLUG: counted toward '
                        '--max-cost-usd instead of --max-unpriced (repeatable)')
    r.add_argument('--recover-stale', action='store_true')
    r.add_argument('--max-host-memory-fraction', type=float, default=0.5)
    r.add_argument('--min-scratch-free-gib', type=float, default=350.0)
    r.add_argument('--poll-seconds', type=float, default=10.0)
    r.add_argument('--launch-interval-seconds', type=float, default=0.0,
                   help='at least this long between two launches (default 0: no spacing)')
    r.add_argument('--cgroup-root', type=Path, default=CGROUP, help=argparse.SUPPRESS)
    r.add_argument('--scratch-path', type=Path, default=SCRATCH, help=argparse.SUPPRESS)
    r.add_argument('--root-path', type=Path, default=Path('/'), help=argparse.SUPPRESS)
    s = sub.add_parser('status', help='human-readable state of a batch')
    s.add_argument('--state-dir', type=Path, required=True)
    return ap


def parse_assumed_cost(items, routes: dict) -> dict:
    """``['SLUG=USD', ...]`` -> {slug: usd}; ValueError for an unknown slug, a malformed or non-positive value
    or a slug given twice."""
    out = {}
    for it in items or ():
        slug, sep, val = str(it).partition('=')
        slug = slug.strip()
        if not sep or not slug:
            raise ValueError(f'--assumed-cost {it!r}: expected SLUG=USD')
        if slug not in routes:
            raise ValueError(f'--assumed-cost {it!r}: unknown model slug {slug} (routes.MODELS)')
        try:
            usd = float(val)
        except ValueError:
            raise ValueError(f'--assumed-cost {it!r}: {val!r} is not a number') from None
        if not math.isfinite(usd) or usd <= 0:
            raise ValueError(f'--assumed-cost {it!r}: USD per cell must be a positive number')
        if slug in out:
            raise ValueError(f'--assumed-cost: {slug} given twice')
        out[slug] = usd
    return out


def provider_rule_text(rules: StopRules) -> str:
    if not rules.provider_throttle:
        return 'provider throttle: off (--no-provider-throttle)'
    return (f'provider throttle: a finished cell that lost more than {rules.provider_loss_seconds:g} s to provider '
            f'errors or ended with provider_error_limit caps its model at 1 concurrent cell for new launches; a '
            f'second such cell of that model launched after the cap took effect stops the model')


def _ctx(a, commit=None) -> Ctx:
    node = a.node or this_node()
    return Ctx(repo=a.repo.resolve(), node=node, records_root=a.records_root, commands=load_commands(a.command_table),
               commit=commit, credential_file=a.credential_file)


def main(argv=None, out=print) -> int:
    a = parser().parse_args(argv)
    if a.cmd == 'status':
        out(status_text(a.state_dir))
        return 0
    routes = model_routes()
    model_order = list(routes)
    if a.cmd == 'plan':
        ctx = _ctx(a, resolve_commit(a.repo, a.commit) if a.commit else None)
        try:
            override = parse_category_node(a.category_node)
        except ValueError as exc:
            out(f'refused: {exc}')
            return 2
        ctx.machine_categories = tuple(c for c, n in override.items() if n == ctx.node)
        if a.c2_work_dir is not None and not a.c2_work_dir.is_absolute():
            out('refused: --c2-work-dir must be an absolute path')
            return 2
        ctx.c2_work_dir = str(a.c2_work_dir) if a.c2_work_dir else None
        allow = tuple(_csv(a.allow_existing))
        if set(allow) - set(RETRYABLE):
            out(f'--allow-existing takes only {RETRYABLE}')
            return 2
        try:
            cells = build_cells(node=ctx.node, categories=_csv(a.categories), tasks=_csv(a.tasks),
                                slugs=_csv(a.model_slugs), budgets=_csv(a.budgets), phase=a.phase, routes=routes,
                                category_node=override)
        except ValueError as exc:
            out(f'refused: {exc}')
            return 2
        rows = plan_rows(ctx, cells, a.jobs, allow)
        cred = credential_check([c['model_slug'] for c in cells], ctx.credentials())
        missing = {s: m for s, m in cred.items() if m}
        apply_credentials(rows, missing)
        plan = {'schema': PLAN_SCHEMA, 'name': a.name, 'created_utc': utc(), 'node': ctx.node, 'repo': str(ctx.repo),
                'records_root': str(a.records_root) if a.records_root else None, 'commit': ctx.commit,
                'allow_existing': list(allow), 'category_node_override': override,
                'c2_work_dir': ctx.c2_work_dir, 'filters': {k: getattr(a, k) for k in (
                    'categories', 'tasks', 'model_slugs', 'budgets', 'phase')}, 'rows': rows,
                'credentials': {'file': str(ctx.credentials()), 'missing': missing,
                                'present': sorted(s for s, m in cred.items() if not m)},
                'totals': totals(rows, [int(n) for n in _csv(a.peak_n)])}
        sd = a.state_dir or (ctx.repo / DEFAULT_STATE_ROOT / a.name)
        sd.mkdir(parents=True, exist_ok=True)
        if (sd / 'state.json').exists():
            out(f'refused: {sd} already has a batch state; use another --name')
            return 2
        write_atomic(sd / 'plan.json', plan)
        out(f'plan written: {sd / "plan.json"}')
        out(json.dumps(plan['totals'], indent=2))
        for r in rows:
            if r['verdict'] not in ('runnable',):
                out(f'  {cell_key(r)}: {r["verdict"]} {r["reason"]}')
        for slug, miss in missing.items():
            out(credential_line(slug, miss, sum(r['model_slug'] == slug and r['verdict'] == CREDENTIAL_MISSING
                                                for r in rows), 'not runnable'))
        return 0
    # run
    plan = read_json(a.plan)
    if not isinstance(plan, dict) or plan.get('schema') != PLAN_SCHEMA:
        out(f'refused: {a.plan} is not a batch plan')
        return 2
    commit = resolve_commit(a.repo, a.commit)
    if plan.get('commit') and plan['commit'] != commit:
        out(f'refused: --commit {commit} differs from the plan\'s {plan["commit"]}')
        return 2
    ctx = _ctx(a, commit)
    if a.node is None:
        ctx.node = plan['node']
    if ctx.node != plan['node'] or (a.records_root and str(a.records_root) != plan.get('records_root')):
        out('refused: --node/--records-root differ from the plan')
        return 2
    ctx.records_root = Path(plan['records_root']) if plan.get('records_root') else None
    ctx.machine_categories = tuple(c for c, n in (plan.get('category_node_override') or {}).items() if n == ctx.node)
    ctx.c2_work_dir = plan.get('c2_work_dir')
    limits = Limits(a.max_gpus, a.max_pods, a.max_cells, a.max_per_model, a.max_per_route)
    if min(a.max_gpus, a.max_pods, a.max_cells, a.max_per_model) < 1 or (a.max_per_route is not None
                                                                        and a.max_per_route < 1):
        out('refused: every limit must be at least 1')
        return 2
    if not math.isfinite(a.provider_loss_seconds) or a.provider_loss_seconds <= 0:
        out(f'refused: --provider-loss-seconds must be a positive number (got {a.provider_loss_seconds:g}); '
            'use --no-provider-throttle to switch the rule off')
        return 2
    try:
        assumed = parse_assumed_cost(a.assumed_cost, routes)
    except ValueError as exc:
        out(f'refused: {exc}')
        return 2
    rules = StopRules(a.max_cost_usd, a.cost_stop_fraction, a.max_unpriced, a.model_failures, a.route_models,
                      a.max_infra_errors, a.provider_loss_seconds, not a.no_provider_throttle, assumed)
    if a.dry:
        return dry_run(ctx, plan, limits, a, model_order, out, rules)
    if a.max_cost_usd is None or a.max_unpriced is None:
        out('refused: a real run needs --max-cost-usd and --max-unpriced')
        return 2
    sd = a.state_dir or a.plan.parent
    if sd.resolve() != a.plan.parent.resolve() and not (sd / 'plan.json').exists():
        sd.mkdir(parents=True, exist_ok=True)
        write_atomic(sd / 'plan.json', plan)
    b = Batch(sd, plan)
    b.state['rules'] = rules.__dict__
    b.state['commit'] = commit
    host_opts = {'max_memory_fraction': a.max_host_memory_fraction, 'min_scratch_free_gib': a.min_scratch_free_gib}
    if not (a.launch_interval_seconds >= 0) or a.launch_interval_seconds == float('inf'):
        out('--launch-interval-seconds must be a finite number >= 0')
        return 2

    def reader():
        return host_reading(a.cgroup_root, a.scratch_path, a.root_path)
    return run_batch(ctx, b, limits=limits, rules=rules, order=a.order, model_order=model_order,
                     recover_stale=a.recover_stale, host_opts=host_opts, poll=a.poll_seconds, host_reader=reader,
                     out=out, launch_interval=a.launch_interval_seconds)


def dry_run(ctx: Ctx, plan: dict, limits: Limits, a, model_order: list, out, rules: StopRules | None = None) -> int:
    allow = tuple(plan.get('allow_existing') or ())
    cells = [{k: r[k] for k in ('category', 'task', 'model_slug', 'route', 'budget', 'phase')} for r in plan['rows']]
    rows = plan_rows(ctx, cells, a.jobs, allow)
    missing = {s: m for s, m in credential_check([c['model_slug'] for c in cells], ctx.credentials()).items() if m}
    apply_credentials(rows, missing)
    for slug, miss in missing.items():
        out(credential_line(slug, miss, sum(r['model_slug'] == slug and r['verdict'] == CREDENTIAL_MISSING
                                            for r in rows), 'would not be launched'))
    runnable = [r for r in rows if r['verdict'] == 'runnable']
    stale = [r for r in rows if r['verdict'] == 'stale']
    sim_rows = runnable + (stale if a.recover_stale else [])
    out(f'dry run: plan {plan["name"]} on {ctx.node}, commit {ctx.commit}, order {a.order}; limits gpus '
        f'{limits.max_gpus} pods {limits.max_pods} cells {limits.max_cells} per-model {limits.max_per_model}'
        + (f' per-route {limits.max_per_route}' if limits.max_per_route else ''))
    if rules is not None:
        out(provider_rule_text(rules))
        if rules.assumed_cost:
            out('assumed cost per cell without a cost figure (counted toward --max-cost-usd, not --max-unpriced): '
                + ', '.join(f'{k}={v:g} USD' for k, v in sorted(rules.assumed_cost.items())))
    for r in rows:
        if r['verdict'] not in ('runnable',) and not (r['verdict'] == 'stale' and a.recover_stale):
            out(f'  not launched: {cell_key(r)}: {r["verdict"]} {r["reason"]}'
                + (' (would need --recover-stale)' if r['verdict'] == 'stale' else ''))
    for r in stale if a.recover_stale else []:
        out(f'  would first run --recover-stale for {cell_key(r)} ({r["reason"]})')
    sim = simulate(sim_rows, limits, a.order, model_order)
    worst = simulate(sim_rows, limits, a.order, model_order, worst=True)
    out(f'{"#":>3} {"start(typ)":>10}  {"cell":<44} {"gpus":>4} {"pods":>4}')
    for i, l in enumerate(sim['launches'], 1):
        out(f'{i:>3} {"+" + hms(l["start_s"]):>10}  {l["key"]:<44} {l["gpus"]:>4} {l["pods"]:>4}')
    for key, why in sim['skipped']:
        out(f'  skipped (bigger than a limit): {key}: {why}')
    t = totals(rows)
    h = host_reading(a.cgroup_root, a.scratch_path, a.root_path)
    why = host_refusal(h, root_baseline_bytes=h.get('root_free_bytes'), max_memory_fraction=a.max_host_memory_fraction,
                       min_scratch_free_gib=a.min_scratch_free_gib)
    mem, lim = h.get('memory_unreclaimable_bytes'), h.get('memory_limit_bytes')
    out(f'host now: unreclaimable memory {(mem or 0) / GIB:.1f} of {(lim or 0) / GIB:.1f} GiB, cpu.pressure avg60 '
        f'{h.get("cpu_pressure_avg60")}, scratch free {(h.get("scratch_free_bytes") or 0) / GIB:.0f} GiB, / free '
        f'{(h.get("root_free_bytes") or 0) / GIB:.0f} GiB -> ' + ('; '.join(why) if why else 'launches allowed'))
    out(f'projected peak: {sim["peak_gpus"]} GPUs, {sim["peak_pods"]} Pods (limits {limits.max_gpus}/'
        f'{limits.max_pods}); makespan ~{hms(sim["makespan_s"])} typical, ~{hms(worst["makespan_s"])} worst')
    out(f'totals: {len(sim["launches"])} cell(s) would launch; {json.dumps({k: t[k] for k in ("skipped", "dev_gpu_hours_upper", "eval_gpu_hours_typical", "eval_gpu_hours_worst", "eval_cells_without_time")})}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
