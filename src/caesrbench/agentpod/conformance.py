"""Conformance check of one agent-in-Pod development run directory.

    python3 scripts/agentpod_conformance.py RUN_DIR [--expect-model M] [--expect-effort E] [--json-only]

Reads only the run's evidence files (never a key, never the cluster) and prints one line per item,
``PASS``, ``FAIL`` or ``NOT-EXERCISED`` (the run did not exercise it, e.g. no trajectory for the
fake agent), then one JSON summary line. Exit status 0 only when no item FAILs.

Items: ``key_not_in_evidence`` (run key scan clean, key names delivered through the exec
environment on stdin, no key assignment in a recorded argv), ``proxy_hosts`` (connections the
proxy allowed are exactly the route's API host(s)), ``web_disabled`` (recorded launch
configuration; Claude runs without one: the CLI's init tool list), ``uid_1000``,
``accepted_submission``, ``finish_served``, ``reminder_shown``, ``cli_restarted``
(at least one restart and activity after it; a session ended by a provider-side
failure makes ``finish_served`` NOT-EXERCISED, an auth error or the provider-error cap makes
``cli_restarted`` NOT-EXERCISED, and both state the provider-error counts), ``trajectory_converted``, ``usage_cost``,
``model_effort`` (:func:`observed_model_effort`, the model and effort the CLI itself
recorded per request, against the requested ones, default effort ``high``; ``confirmed`` PASS,
``mismatch`` FAIL, ``unconfirmed`` NOT-EXERCISED with the reason),
``cleanup_by_uid``.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PASS, FAIL, NOT = 'PASS', 'FAIL', 'NOT-EXERCISED'
DEFAULT_EFFORT = 'high'
PROBE_DENIED = {'example.com'}            # the runner's own network probe
ROUTE_HOSTS = {'claude': {'api.anthropic.com'}, 'codex': {'api.openai.com'},
               'gemini': {'generativelanguage.googleapis.com'}}
OPENCODE_HOSTS = {'anthropic': 'api.anthropic.com', 'openai': 'api.openai.com',
                  'google': 'generativelanguage.googleapis.com', 'fireworks-ai': 'api.fireworks.ai'}
WEB_TOOLS_CLAUDE = ('WebSearch', 'WebFetch')
NATIVE_LIMIT = 64 << 20                    # bytes read per native log file


def _json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def _jsonl(path: Path) -> list:
    out = []
    try:
        for line in Path(path).read_text(errors='replace').splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    except OSError:
        pass
    return out


class Run:
    def __init__(self, run_dir: Path):
        self.dir = Path(run_dir)
        self.run = _json(self.dir / 'run.json', {}) or {}
        self.result = _json(self.dir / 'result.json', {}) or {}
        self.events = _jsonl(self.dir / 'events.jsonl')
        self.info = self.run.get('agent_info') or {}
        self.agent = self.run.get('agent') or self.info.get('cli')
        self.launch = self.info.get('launch') or None

    def ev(self, name: str) -> list:
        return [e for e in self.events if e.get('event') == name]

    def files(self, pattern: str) -> list:
        logs = self.dir / 'agent_logs'
        return sorted(p for p in logs.glob(pattern) if p.is_file() and not p.is_symlink()) if logs.is_dir() else []


# ---------------------------------------------------------------- items

def key_not_in_evidence(r: Run):
    names = r.info.get('secret_env_names') or []
    scan = r.run.get('key_scan_run_dir')
    if r.agent == 'fake' or (not names and scan is None):
        return NOT, 'no secret in this run (fake agent)'
    problems = []
    if not isinstance(scan, dict) or not scan.get('files_scanned'):
        problems.append('no run-directory key scan recorded')
    elif scan.get('hits'):
        problems.append(f'run key scan hits={scan["hits"]} files={sorted(scan.get("files") or {})[:5]}')
    hits = [k for k in r.result.get('key_scans') or [] if k.get('hits')]
    if hits:
        problems.append(f'{len(hits)} submission key scan(s) with hits')
    if r.run.get('failure') == 'secret_in_evidence' or r.result.get('failure') == 'secret_in_evidence':
        problems.append('run marked secret_in_evidence')
    started = r.ev('agent_started')
    if not names:
        problems.append('secret_env_names not recorded')
    for e in started:
        missing = [n for n in names if n not in (e.get('env_names') or [])]
        if missing:
            problems.append(f'run {e.get("run")}: key names {missing} not in the exec environment')
    if not started:
        problems.append('no agent_started event')
    argv = (r.launch or {}).get('argv') or []
    for n in names:
        if any(f'{n}=' in str(a) for a in argv):
            problems.append(f'{n}= appears in the recorded argv')
    if r.launch and any(n in (r.launch.get('env') or {}) for n in names):
        problems.append('a key value is in the recorded launch environment')
    if problems:
        return FAIL, '; '.join(problems)
    return PASS, (f'run scan {scan["files_scanned"]} files 0 hits; {len(r.result.get("key_scans") or [])} '
                  f'submission scans clean; {names} via exec env (stdin) in {len(started)} launch(es)'
                  + ('; argv recorded, no key' if argv else '; argv not recorded'))


def claude_vendor_host(model) -> str | None:
    """the host of a Claude Code vendor endpoint for ``model`` (None: Anthropic's API)."""
    from caesrbench.agentpod.cli_adapters import CLAUDE_VENDOR_ENDPOINTS
    ep = CLAUDE_VENDOR_ENDPOINTS.get(str(model or ''))
    return ep.host if ep else None


def expected_hosts(r: Run) -> set | None:
    if r.agent == 'claude' and claude_vendor_host(r.info.get('model')):
        return {claude_vendor_host(r.info.get('model'))}
    if r.agent in ROUTE_HOSTS:
        return ROUTE_HOSTS[r.agent]
    if r.agent == 'opencode':
        host = OPENCODE_HOSTS.get(str(r.info.get('model') or '').partition('/')[0])
        return {host} if host else None
    return None


def proxy_hosts(r: Run):
    path = r.dir / 'proxy_access.log'
    if not path.is_file():
        return FAIL, 'no proxy_access.log'
    recs = _jsonl(path)
    allowed = sorted({x.get('host') for x in recs if x.get('decision') == 'allow'})
    denied = sorted({str(x.get('host')) for x in recs if x.get('decision') == 'deny' and x.get('host')}
                    - PROBE_DENIED)
    configured = set(r.info.get('allowed_hosts') or [])
    want = expected_hosts(r)
    if r.agent == 'fake':
        if allowed:
            return FAIL, f'fake agent run, yet the proxy allowed {allowed}'
        return PASS, f'no allowed connection (fake agent); {len(recs)} log lines'
    problems = []
    if want is None:
        problems.append(f'no known API host for agent {r.agent} model {r.info.get("model")}')
    else:
        if configured != want:
            problems.append(f'allowlist {sorted(configured)} != route host(s) {sorted(want)}')
        extra = [h for h in allowed if h not in want]
        if extra:
            problems.append(f'allowed hosts outside the route: {extra}')
        if not allowed:
            problems.append('no allowed connection to the route host')
    if problems:
        return FAIL, '; '.join(problems)
    return PASS, (f'allowed {allowed} (allowlist {sorted(configured)})'
                  + (f'; denied attempts: {denied}' if denied else ''))


def _flag_value(argv, flag):
    for i, a in enumerate(argv):
        if a == flag and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(flag + '='):
            return a[len(flag) + 1:]
    return None


def web_disabled(r: Run):
    if r.agent == 'fake':
        return NOT, 'fake agent'
    argv = [str(a) for a in (r.launch or {}).get('argv') or []]
    env = (r.launch or {}).get('env') or {}
    if r.agent == 'claude':
        if argv:
            v = _flag_value(argv, '--disallowedTools') or ''
            ok = all(t in v.split(',') for t in WEB_TOOLS_CLAUDE)
            return (PASS if ok else FAIL), f'argv --disallowedTools {v!r}'
        tools = None
        for p in r.files('agent-*.stdout'):
            for rec in _jsonl(p):
                if rec.get('type') == 'system' and rec.get('subtype') == 'init':
                    tools = rec.get('tools') or []
                    break
            if tools is not None:
                break
        if tools is None:
            return FAIL, 'no launch configuration recorded and no init tool list'
        bad = [t for t in tools if t in WEB_TOOLS_CLAUDE]
        return (FAIL if bad else PASS), ('no launch configuration recorded; CLI init tool list '
                                         + (f'contains {bad}' if bad else f'has no {list(WEB_TOOLS_CLAUDE)}'))
    if not r.launch:
        return FAIL, 'no launch configuration recorded'
    if r.agent == 'codex':
        ok = any(argv[i] == '-c' and argv[i + 1] == 'web_search=disabled' for i in range(len(argv) - 1))
        return (PASS if ok else FAIL), 'argv -c web_search=disabled' + ('' if ok else ' missing')
    if r.agent == 'gemini':
        try:
            exclude = set(json.loads(env.get('WB_CLI_SETTINGS') or '{}').get('tools', {}).get('exclude') or [])
        except ValueError:
            exclude = set()
        ok = {'google_web_search', 'web_fetch'} <= exclude
        return (PASS if ok else FAIL), f'settings tools.exclude {sorted(exclude)}'
    if r.agent == 'opencode':
        try:
            perm = json.loads(env.get('OPENCODE_CONFIG_CONTENT') or '{}').get('permission') or {}
        except ValueError:
            perm = {}
        ok = perm.get('websearch') == 'deny' and perm.get('webfetch') == 'deny'
        return (PASS if ok else FAIL), f'config permission {perm}'
    return FAIL, f'unknown agent {r.agent}'


def uid_1000(r: Run):
    spec = _json(r.dir / 'agent_pod.json', {}) or {}
    uid = None
    for c in (spec.get('spec') or {}).get('containers') or []:
        if c.get('name') == 'agent':
            sc = c.get('securityContext') or {}
            uid = sc.get('runAsUser', ((spec.get('spec') or {}).get('securityContext') or {}).get('runAsUser'))
    ver = _json(r.dir / 'cli_version.json')
    seen = None if not isinstance(ver, dict) else ver.get('uid')
    single_uid = isinstance(ver, dict) and bool(ver.get('single_uid'))
    if uid != 1000:
        return FAIL, f'agent container runAsUser={uid}'
    if single_uid and seen == '0':
        return PASS, 'agent container runAsUser 1000; single-UID rootless Podman userns (id -u: 0)'
    if seen is not None and str(seen) != '1000':
        return FAIL, f'id -u in the Pod gave {seen}'
    return PASS, 'agent container runAsUser 1000' + (f'; id -u in the Pod: {seen}' if seen is not None else '')


def accepted_submission(r: Run):
    if r.result.get('has_submission') is False:
        return NOT, 'task without submission'
    subs = r.result.get('submissions') or []
    acc = [s['n'] for s in subs if s.get('accepted')]
    if not acc:
        return FAIL, f'{len(subs)} submission(s), none accepted'
    final = r.result.get('final') or {}
    return PASS, f'{len(acc)} of {len(subs)} accepted; final #{final.get("n")} ({final.get("source")})'


def _provider_counts(r: Run) -> str:
    """the provider-error exits of the run, for the details."""
    res = r.result
    n = res.get('provider_error_exits')
    if not n:
        return ''
    return (f'; provider-error exits {n} (restarts after them {res.get("provider_error_resumes")}, '
            f'not counted toward the limit; backoff waited {res.get("provider_error_wait_seconds")} s, '
            f'CLI retries {res.get("provider_error_cli_retry_seconds")} s)')


def _ended_by_provider_error(r: Run) -> bool:
    """The session ended because of a provider-side failure, not by the agent: the last CLI run
    exited with a provider error and was not started again (cap, too little time after the
    backoff, or the deadline during the backoff)."""
    runs = r.result.get('agent_runs') or []
    return bool(runs) and runs[-1].get('exit_class') == 'provider_error' and r.result.get('ended_by') != 'finish'


def finish_served(r: Run):
    resp = r.ev('finish_response')
    if r.result.get('ended_by') == 'finish' and resp:
        return PASS, f'finish_response at {resp[-1].get("mono")} s; ended_by finish' + _provider_counts(r)
    if _ended_by_provider_error(r):
        return NOT, (f'ended_by {r.result.get("ended_by")} after a provider-error exit '
                     f'(early_exit_reason {r.result.get("early_exit_reason")})' + _provider_counts(r))
    return FAIL, f'ended_by {r.result.get("ended_by")}; finish_response events {len(resp)}' + _provider_counts(r)


def reminder_shown(r: Run):
    rem = r.result.get('reminder') or {}
    if not rem.get('enabled'):
        return NOT, 'reminder not enabled (budget not longer than the lead)'
    if rem.get('mark_set_utc') and rem.get('shown_utc'):
        return PASS, f'mark set {rem["mark_set_utc"]} ({rem.get("mark_set_seconds")} s), shown {rem["shown_utc"]}'
    # A session that ended before the reminder was due (budget minus the lead) has nothing to show.
    try:
        due = float(r.result['seconds']) - float(rem['lead_seconds'])
        ended = float(r.result['wall_seconds'])
    except (KeyError, TypeError, ValueError):
        due = ended = None
    if not rem.get('mark_set_utc') and due is not None and ended < due:
        return NOT, (f'session ended ({r.result.get("ended_by")}) after {ended:.0f} s, before the reminder was due '
                     f'at {due:.0f} s')
    return FAIL, f'mark_set_utc={rem.get("mark_set_utc")} shown_utc={rem.get("shown_utc")}'


def cli_restarted(r: Run):
    runs = r.result.get('agent_runs') or []
    if len(runs) < 2:
        # A restart is expected only when the CLI was killed for the test or exited by itself and
        # the session could not start it again. A run in which the CLI never exited, or exited
        # with too little time left for a restart (the rule), has nothing to show here.
        kill_at = r.result.get('diagnostic_kill_cli_at')
        reason = r.result.get('early_exit_reason')
        if kill_at is None and reason in (None, 'too_little_time'):
            why = ('CLI exited with too little time left for a restart' if reason
                   else 'no diagnostic kill scheduled and the CLI never exited')
            return NOT, f'{len(runs)} CLI run(s); {why}' + _provider_counts(r)
        if reason == 'auth_error' or (_ended_by_provider_error(r) and reason == 'provider_error_limit'):
            # not restarted by rule (auth error) or the provider-error cap
            return NOT, f'{len(runs)} CLI run(s); not restarted by rule (early_exit_reason {reason})' + _provider_counts(r)
        return FAIL, (f'{len(runs)} CLI run(s), no restart'
                      + (f' (diagnostic kill at {kill_at} s)' if kill_at is not None else '')
                      + (f' (early_exit_reason {reason})' if reason else ''))
    start = runs[1].get('start_seconds') or 0
    after = [e['event'] for e in r.events if (e.get('mono') or 0) > start
             and e.get('event') in ('submit_request', 'finish_request')]
    out = r.dir / 'agent_logs' / 'agent-2.stdout'
    out_bytes = out.stat().st_size if out.is_file() else 0
    fake_after = []
    fake_log = r.dir / 'agent_logs' / 'fake-agent.jsonl'
    if fake_log.is_file():
        recs = _jsonl(fake_log)
        k = next((i for i, x in enumerate(recs) if x.get('event') == 'start' and x.get('resumed')), None)
        if k is not None:
            fake_after = [x.get('event') for x in recs[k + 1:]]
    did = bool(after or out_bytes or fake_after)
    detail = (f'{len(runs)} runs; after restart: requests {after[:6]}, agent-2.stdout {out_bytes} bytes'
              + (f', fake events {fake_after[:8]}' if fake_after else '')
              + (f'; counted restarts {r.result.get("early_exit_resumes_counted")}'
                 if r.result.get('early_exit_resumes_counted') is not None else '')
              + _provider_counts(r))
    return (PASS if did else FAIL), detail


def _trajectory(r: Run):
    return _json(r.dir / 'trajectory.json')


def trajectory_converted(r: Run):
    t = _trajectory(r)
    if t is None:
        if r.agent == 'fake':
            return NOT, 'fake agent: no CLI trajectory'
        conv = _json(r.dir / 'trajectory_convert.json', {}) or {}
        return FAIL, f'no trajectory.json (convert rc={conv.get("rc")})'
    steps = len(t.get('steps') or [])
    return (PASS if steps else FAIL), f'{steps} steps, agent {(t.get("agent") or {}).get("name")}'


def usage_cost(r: Run):
    t = _trajectory(r)
    if t is None:
        return (NOT, 'fake agent: no usage') if r.agent == 'fake' else (FAIL, 'no trajectory.json')
    m = t.get('final_metrics') or {}
    if (m.get('extra') or {}).get('cost_source') == 'no price' and (m.get('total_prompt_tokens') or 0) > 0:
        return NOT, (f'prompt {m.get("total_prompt_tokens")} completion {m.get("total_completion_tokens")} '
                     f'tokens, no price for {(m.get("extra") or {}).get("price_model")}')
    ok = (m.get('total_prompt_tokens') or 0) > 0 and m.get('total_cost_usd') is not None
    return (PASS if ok else FAIL), (f'prompt {m.get("total_prompt_tokens")} completion '
                                    f'{m.get("total_completion_tokens")} tokens, cost ${m.get("total_cost_usd")}')


# ------------------------------------------------ observed model and effort
#
# What the CLI itself recorded about each model request, never our argv/env. Per CLI
# (verified offline against a local stub API):
#
# claude   Session jsonl ``sessions/projects/**/*.jsonl``. ``api-request`` records hold the
#          request parameters as sent (``params.model``, ``params.output_config.effort``) and a
#          ``querySource``; ``assistant`` records hold the server-reported ``message.model`` and
#          ``effort``. Main conversation: querySource ``sdk``/``repl_main_thread`` (or none: cannot
#          be told apart, so checked), ``isSidechain`` false, not under ``subagents/``. Other
#          querySources and sub-agent files are reported separately. ``cost-state.modelUsage``
#          lists every model the CLI paid for; one never seen in a main record is a side model.
# codex    Rollout ``sessions/**/rollout-*.jsonl``: one ``turn_context`` per turn with ``model`` and
#          ``effort`` (absent when no effort was set). A rollout whose ``session_meta`` says it is
#          a sub-agent thread is reported separately.
# gemini   The CLI's activity log (``GEMINI_CLI_ACTIVITY_LOG_TARGET`` -> ``gemini-activity.jsonl``; only
#          with the diagnostic ``gemini_cli_launch(activity_log=True)``, off in normal runs):
#          every outgoing request with URL and body. Main chat requests are
#          ``:streamGenerateContent`` (model from the URL, ``generationConfig.thinkingConfig.
#          thinkingLevel``); utility calls (``:generateContent``, e.g. loop detection, compression)
#          are side records. Chat files (``gemini-tmp/**/chats/session-*``) add the model per reply
#          (no effort). Without the activity log there is no record of the thinking level.
# opencode Session database ``opencode/xdg-data/opencode/opencode.db``: assistant messages carry
#          ``providerID``/``modelID`` and the ``variant`` NAME. The variant name is not proof of the
#          effort sent: OpenCode records an unknown variant as given and then sends no effort
#          (shown offline), and its title calls run at ``low`` without any record. So OpenCode is
#          never ``confirmed`` (``unconfirmed`` unless a recorded variant or model differs).

CONFIRMED, MISMATCH, UNCONFIRMED = 'confirmed', 'mismatch', 'unconfirmed'
CLAUDE_MAIN_SOURCES = {'sdk', 'repl_main_thread'}
GEMINI_ACTIVITY_LOG = 'gemini-activity.jsonl'
DB_LIMIT = 512 << 20


def _lines(path: Path, limit: int = NATIVE_LIMIT):
    """JSON objects of a jsonl file, at most ``limit`` bytes read; a truncated read is reported."""
    out, truncated = [], False
    try:
        with Path(path).open('rb') as fh:
            data = fh.read(limit + 1)
    except OSError:
        return out, truncated
    if len(data) > limit:
        data, truncated = data[:limit].rsplit(b'\n', 1)[0], True
    for line in data.splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out, truncated


def _rec(model, effort, where, kind='main'):
    return {'model': model if isinstance(model, str) and model else None,
            'effort': effort.lower() if isinstance(effort, str) and effort else None,
            'where': where, 'kind': kind}


def _claude_records(r: Run):
    main, other, aux, notes = [], [], [], []
    files = r.files('sessions/projects/**/*.jsonl')
    paid: set = set()
    for p in files:
        rel = p.relative_to(r.dir).as_posix()
        sub = '/subagents/' in rel
        recs, trunc = _lines(p)
        if trunc:
            notes.append(f'{rel}: read limit reached')
        usage = None
        for x in recs:
            t = x.get('type')
            if t == 'api-request':
                params = x.get('params') or {}
                qs = x.get('querySource')
                kind = ('subagent' if sub else
                        'main' if qs is None or qs in CLAUDE_MAIN_SOURCES else f'querySource={qs}')
                rec = _rec(params.get('model'), (params.get('output_config') or {}).get('effort'),
                           f'{rel} api-request params.model/params.output_config.effort', kind)
                (main if kind == 'main' else other).append(rec)
            elif t == 'assistant':
                m = (x.get('message') or {}).get('model')
                if m == '<synthetic>':          # a CLI-made placeholder (error/interrupt), no request
                    continue
                kind = 'subagent' if sub or x.get('isSidechain') else 'main'
                rec = _rec(m, x.get('effort'), f'{rel} assistant message.model/effort', kind)
                (main if kind == 'main' else other).append(rec)
            elif t == 'cost-state' and isinstance(x.get('modelUsage'), dict):
                usage = x['modelUsage']
        if usage:
            paid.update(k for k in usage if isinstance(k, str))
    seen = {x['model'] for x in main + other}
    for m in sorted(paid - seen):
        other.append(_rec(m, None, 'sessions cost-state.modelUsage (request not in the transcript)', 'side'))
    return main, other, aux, notes, len(files)


def _codex_records(r: Run):
    main, other, notes = [], [], []
    files = r.files('sessions/**/rollout-*.jsonl')
    for p in files:
        rel = p.relative_to(r.dir).as_posix()
        recs, trunc = _lines(p)
        if trunc:
            notes.append(f'{rel}: read limit reached')
        kind = 'main'
        for x in recs:
            if x.get('type') == 'session_meta':
                meta = x.get('payload') or {}
                src, ts = meta.get('source'), meta.get('thread_source')
                if (isinstance(src, dict) and 'subagent' in src) or src == 'subagent' or ts == 'subagent':
                    kind = 'subagent'
            elif x.get('type') == 'turn_context':
                pl = x.get('payload') or {}
                rec = _rec(pl.get('model'), pl.get('effort'), f'{rel} turn_context model/effort', kind)
                (main if kind == 'main' else other).append(rec)
    return main, other, [], notes, len(files)


def _gemini_model_from_url(url: str):
    m = re.search(r'/models/([^/:?]+):', url or '')
    return m.group(1) if m else None


def _gemini_records(r: Run):
    main, other, aux, notes = [], [], [], []
    logs = r.dir / 'agent_logs'
    act = logs / GEMINI_ACTIVITY_LOG
    n_files = 0
    if act.is_file() and not act.is_symlink():
        n_files += 1
        recs, trunc = _lines(act, NATIVE_LIMIT * 8)
        if trunc:
            notes.append(f'{GEMINI_ACTIVITY_LOG}: read limit reached')
        ids = set()
        for x in recs:
            pl = x.get('payload') if x.get('type') == 'network' else None
            if not isinstance(pl, dict) or pl.get('id') in ids or 'response' in pl or pl.get('method') != 'POST':
                continue
            ids.add(pl.get('id'))
            url = str(pl.get('url') or '')
            if ':streamGenerateContent' in url:
                kind = 'main'
            elif ':generateContent' in url:
                kind = 'side:generateContent'
            else:
                continue
            try:
                body = json.loads(pl.get('body') or 'null')
            except ValueError:
                body = None
            gen = body.get('generationConfig') if isinstance(body, dict) else None
            tc = (gen.get('thinkingConfig') if isinstance(gen, dict) else None) or {}
            rec = _rec(_gemini_model_from_url(url), tc.get('thinkingLevel'),
                       f'agent_logs/{GEMINI_ACTIVITY_LOG} request URL model / body '
                       'generationConfig.thinkingConfig.thinkingLevel', kind)
            (main if kind == 'main' else other).append(rec)
    else:
        notes.append(f'no {GEMINI_ACTIVITY_LOG}: Gemini CLI records no thinking level elsewhere')
    for p in r.files('gemini-tmp/**/session-*.json*'):
        n_files += 1
        rel = p.relative_to(r.dir).as_posix()
        if p.suffix == '.jsonl':
            recs, _ = _lines(p)
        else:
            doc = _json(p, {}) or {}
            recs = [doc] + list(doc.get('messages') or []) if isinstance(doc, dict) else []
        kind = 'main'
        for x in recs:
            if 'kind' in x and 'sessionId' in x and x.get('kind') not in (None, 'main'):
                kind = f'chat kind={x.get("kind")}'
            if x.get('type') == 'gemini' and x.get('model'):
                rec = _rec(x.get('model'), None, f'{rel} gemini message model', kind)
                (aux if kind == 'main' else other).append(rec)
    return main, other, aux, notes, n_files


def _opencode_records(r: Run):
    import sqlite3
    import shutil
    import tempfile
    main, other, notes = [], [], []
    db = r.dir / 'agent_logs/opencode/xdg-data/opencode/opencode.db'
    if not db.is_file() or db.is_symlink():
        return main, other, [], ['no opencode.db'], 0
    with tempfile.TemporaryDirectory(prefix='wb-oc-db-') as tmp:
        total = 0
        for suffix in ('', '-wal', '-shm'):
            src = Path(str(db) + suffix)
            if src.is_file() and not src.is_symlink():
                total += src.stat().st_size
                if total > DB_LIMIT:
                    return main, other, [], ['opencode.db over the read limit'], 1
                shutil.copyfile(src, Path(tmp) / ('opencode.db' + suffix))
        con = sqlite3.connect(Path(tmp) / 'opencode.db')
        try:
            parents = {sid: pid for sid, pid in con.execute('select id, parent_id from session')}
            rows = list(con.execute('select session_id, data from message order by time_created'))
        finally:
            con.close()
    for sid, data in rows:
        try:
            d = json.loads(data)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get('role') != 'assistant':
            continue
        prov, mid = d.get('providerID'), d.get('modelID')
        kind = 'main' if not parents.get(sid) else 'subagent'
        rec = _rec(f'{prov}/{mid}' if prov and mid else None, d.get('variant'),
                   'agent_logs/opencode/.../opencode.db message(assistant) providerID/modelID/variant', kind)
        (main if kind == 'main' else other).append(rec)
    return main, other, [], notes, 1


def _kimi_records(r: Run):
    """Kimi Code: one record per ``usage.record`` (one per model request) of each agent
    journal ``.kimi-code/sessions/*/*/agents/<id>/wire.jsonl``; model from that line, effort the
    agent's bound ``thinkingEffort`` (``profile.bind``, or a later line carrying the field)."""
    main, other, notes = [], [], []
    files = r.files('.kimi-code/sessions/*/*/agents/*/wire.jsonl')
    for p in files:
        rel = p.relative_to(r.dir).as_posix()
        kind = 'main' if p.parent.name == 'main' else 'subagent'
        recs, trunc = _lines(p)
        if trunc:
            notes.append(f'{rel}: read limit reached')
        effort = None
        for x in recs:
            if isinstance(x.get('thinkingEffort'), str):
                effort = x['thinkingEffort']
            if x.get('type') == 'usage.record':
                rec = _rec(x.get('model'), effort, f'{rel} usage.record model / profile.bind thinkingEffort', kind)
                (main if kind == 'main' else other).append(rec)
    return main, other, [], notes, len(files)


_COLLECTORS = {'claude': _claude_records, 'codex': _codex_records, 'gemini': _gemini_records,
               'opencode': _opencode_records, 'kimi': _kimi_records}
# CLIs whose recorded effort is a name we cannot tie to what was sent (see above).
EFFORT_NOT_PROOF = {'opencode': 'OpenCode records only the variant name it was given (also for a variant '
                                'the model lacks, when no effort is sent) and does not record its title '
                                'requests; no record shows the effort actually sent'}


def observed_model_effort(run_dir, expect_model=None, expect_effort=None) -> dict:
    """Model and reasoning effort as the CLI itself recorded them for the run in ``run_dir``.

    Returns ``{'agent', 'requested': {'model', 'effort'}, 'status', 'reason', 'efforts',
    'models', 'turns', 'source', 'other_models', 'counts', 'notes'}``. ``efforts``/``models`` are
    the sorted values read from the main-conversation records (plus model-only records), ``turns``
    the number of main records inspected, ``source`` where each was read, ``other_models``
    ``{model: {'kinds', 'records', 'efforts', 'source'}}`` for sub-agent/side records of a model
    other than the requested one. ``status``: ``confirmed`` only when at least one main record was
    inspected, every one carries a model and an effort, and all equal the requested ones;
    ``mismatch`` when any recorded model or effort differs; ``unconfirmed`` otherwise (nothing
    readable, a record without the field, or a CLI whose record is not proof). The requested
    values come from ``run.json`` (``agent_info.requested``) unless given; effort default ``high``.
    Never reads our own argv/env.
    """
    r = Run(Path(run_dir))
    req = r.info.get('requested') or {}
    want_model = expect_model or req.get('model') or r.info.get('model')
    want_effort = expect_effort or req.get('effort') or DEFAULT_EFFORT
    out = {'agent': r.agent, 'requested': {'model': want_model, 'effort': want_effort},
           'status': UNCONFIRMED, 'reason': '', 'efforts': [], 'models': [], 'turns': 0,
           'source': {}, 'other_models': {}, 'counts': {}, 'notes': []}
    collect = _COLLECTORS.get(r.agent)
    if collect is None:
        out['reason'] = f'no CLI record reader for agent {r.agent!r}'
        return out
    main, other, aux, notes, n_files = collect(r)
    out['notes'] = notes
    efforts = sorted({x['effort'] for x in main if x['effort']})
    models = sorted({x['model'] for x in main + aux if x['model']})
    out.update(efforts=efforts, models=models, turns=len(main),
               source={'files': n_files, 'records': sorted({x['where'] for x in main + aux})})
    om: dict = {}
    for x in other:
        if x['model'] and x['model'] != want_model:
            e = om.setdefault(x['model'], {'kinds': set(), 'records': 0, 'efforts': set(), 'source': set()})
            e['kinds'].add(x['kind'])
            e['records'] += 1
            e['efforts'].add(x['effort'])
            e['source'].add(x['where'])
    out['other_models'] = {m: {'kinds': sorted(v['kinds']), 'records': v['records'],
                               'efforts': sorted(v['efforts'], key=str), 'source': sorted(v['source'])}
                           for m, v in om.items()}
    no_eff = sum(1 for x in main if not x['effort'])
    no_model = sum(1 for x in main if not x['model'])
    out['counts'] = {'main_records': len(main), 'model_only_records': len(aux),
                     'other_records': len(other), 'without_effort': no_eff, 'without_model': no_model}
    problems = []
    if not want_model:
        out['reason'] = 'requested model unknown'
        return out
    bad_e = [e for e in efforts if e != want_effort]
    bad_m = [m for m in models if m != want_model]
    if bad_e:
        problems.append(f'effort {bad_e} != requested {want_effort!r}')
    if bad_m:
        problems.append(f'model {bad_m} != requested {want_model!r}')
    if problems:
        out.update(status=MISMATCH, reason='; '.join(problems))
    elif not main:
        out['reason'] = 'no CLI record of a model request' + (f' ({"; ".join(notes)})' if notes else '')
    elif no_eff or no_model:
        out['reason'] = f'{no_eff} of {len(main)} record(s) without effort, {no_model} without model'
    elif r.agent in EFFORT_NOT_PROOF:
        out['reason'] = EFFORT_NOT_PROOF[r.agent]
    else:
        out.update(status=CONFIRMED, reason=f'{len(main)} record(s): model {models}, effort {efforts}')
    return out


def native_efforts(r: Run) -> tuple[set, str] | None:
    """Kept for callers written before :func:`observed_model_effort` (which they should use):
    ``(efforts in the CLI's main-conversation records, where they were read)``, or ``None`` for an
    agent without a record reader or whose record is not proof of the effort sent."""
    collect = _COLLECTORS.get(r.agent)
    if collect is None or r.agent in EFFORT_NOT_PROOF:
        return None
    main, _other, _aux, _notes, _n = collect(r)
    return ({x['effort'] for x in main if x['effort']},
            ', '.join(sorted({x['where'] for x in main})) or f'{r.agent} records')


def model_effort(r: Run, expect_model=None, expect_effort=None):
    """From :func:`observed_model_effort`: ``confirmed`` -> PASS, ``mismatch`` -> FAIL,
    ``unconfirmed`` -> NOT-EXERCISED with the reason (not a failure:
    the launch is shown to specify the effort by the model-free wire check
    ``scripts/agentpod_effort_wire_check.py``). A launched model other than the requested one FAILs."""
    if r.agent == 'fake':
        return NOT, 'fake agent: no model'
    obs = observed_model_effort(r.dir, expect_model, expect_effort)
    want_model = obs['requested']['model']
    problems = []
    if want_model and r.info.get('model') != want_model:
        problems.append(f'launched model {r.info.get("model")!r} != requested {want_model!r}')
    if obs['status'] == MISMATCH:
        problems.append(f'observed mismatch: {obs["reason"]}')
    detail = (f'observed models {obs["models"]} efforts {obs["efforts"]} in {obs["turns"]} record(s)'
              + (f'; other models {sorted(obs["other_models"])}' if obs['other_models'] else '')
              + f'; launched effort {r.info.get("reasoning_effort")} via {r.info.get("effort_via")!r}')
    if r.agent == 'claude' and claude_vendor_host(r.info.get('model')):
        # on a vendor endpoint the record shows the effort the CLI requested; whether the vendor
        # honours it is not visible (Moonshot accepts any value).
        detail += f'; effort requested, not confirmed by the vendor ({claude_vendor_host(r.info.get("model"))})'
    if problems:
        return FAIL, '; '.join(problems) + f' [{detail}]'
    if obs['status'] != CONFIRMED:
        return NOT, f'unconfirmed (no CLI record shows the effort sent): {obs["reason"]} [{detail}]'
    return PASS, detail


def cleanup_by_uid(r: Run):
    c = _json(r.dir / 'cleanup.json')
    if not isinstance(c, dict):
        return FAIL, 'no cleanup.json'
    conf = c.get('confirmed_gone_by_uid') or {}
    uids = _json(r.dir / 'uids.json', {}) or {}
    ok = bool(c.get('all_gone')) and bool(conf) and all(conf.values()) and not c.get('left_by_label')
    ok = ok and bool(uids.get('agent_pod')) and bool(r.run.get('cleanup_all_gone'))
    return (PASS if ok else FAIL), (f'all_gone={c.get("all_gone")}; confirmed {sum(map(bool, conf.values()))}/'
                                    f'{len(conf)} by UID; left by label {c.get("left_by_label")}')


ITEMS = (('key_not_in_evidence', key_not_in_evidence), ('proxy_hosts', proxy_hosts),
         ('web_disabled', web_disabled), ('uid_1000', uid_1000), ('accepted_submission', accepted_submission),
         ('finish_served', finish_served), ('reminder_shown', reminder_shown), ('cli_restarted', cli_restarted),
         ('trajectory_converted', trajectory_converted), ('usage_cost', usage_cost),
         ('model_effort', model_effort), ('cleanup_by_uid', cleanup_by_uid))


def check(run_dir, expect_model=None, expect_effort=None) -> dict:
    r = Run(Path(run_dir))
    if not r.run:
        return {'run_dir': str(run_dir), 'ok': False, 'items': {'run_json': {'status': FAIL, 'detail': 'no run.json'}}}
    items = {}
    for name, fn in ITEMS:
        try:
            status, detail = (fn(r, expect_model, expect_effort) if fn is model_effort else fn(r))
        except Exception as exc:  # noqa: BLE001 - a broken file is a failed item
            status, detail = FAIL, f'check error {type(exc).__name__}: {exc}'[:300]
        items[name] = {'status': status, 'detail': detail}
    counts = {s: sum(1 for v in items.values() if v['status'] == s) for s in (PASS, FAIL, NOT)}
    return {'run_dir': str(Path(run_dir).resolve()), 'agent': r.agent, 'run_id': r.run.get('run_id'),
            'ok': counts[FAIL] == 0, 'counts': counts, 'items': items}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('run_dir', type=Path)
    ap.add_argument('--expect-model', default=None, help='requested model id (default: recorded request)')
    ap.add_argument('--expect-effort', default=None,
                    help='requested effort (default: recorded request, else high)')
    ap.add_argument('--json-only', action='store_true')
    ap.add_argument('--observed', action='store_true',
                    help='print only observed_model_effort() as JSON; exit 0 only if confirmed')
    args = ap.parse_args(argv)
    if args.observed:
        obs = observed_model_effort(args.run_dir, args.expect_model, args.expect_effort)
        print(json.dumps(obs, sort_keys=True))
        return 0 if obs['status'] == CONFIRMED else 1
    out = check(args.run_dir, args.expect_model, args.expect_effort)
    if not args.json_only:
        for name, v in out['items'].items():
            print(f'{v["status"]:<13} {name}: {v["detail"]}')
    print(json.dumps({k: out[k] for k in out if k != 'items'} | {
        'items': {k: v['status'] for k, v in out['items'].items()}}, sort_keys=True))
    return 0 if out['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
