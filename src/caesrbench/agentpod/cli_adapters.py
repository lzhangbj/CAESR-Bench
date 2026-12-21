"""Launch specifications for real agent CLIs inside the agent Pod.

Each ``*_launch`` function returns a :class:`CliLaunch` with exactly what
:func:`caesrbench.agentpod.session.run_session` needs:

* ``agent_argv``  non-interactive run of the instruction read from a file
  (fed on the CLI's stdin, never put in argv), explicit model, the CLI's own
  permission prompts and sandbox off (the container is the sandbox), web
  search/fetch off, auto-update and telemetry off, session logs under
  ``/logs/agent``;
* ``agent_env``   the route key under the name the CLI expects, proxy, HOME,
  ``SHELL=/bin/bash``, ``BASH_ENV`` = the reminder hook;
* ``resume``      ``resume(exit_code, message=None) -> argv`` continuing the same
  session (the continuation message, :data:`RESUME_MESSAGE` unless ``message``
  is given, is again fed on stdin);
* ``convert_trace(logs_dir, out_dir=None)`` turns the pulled ``/logs/agent``
  into Harbor's unified trajectory (ATIF) dict.

Harbor 0.25.0 reuse. The bundles are delivered pre-installed, so Harbor's
``install()`` is never called. Trajectory conversion calls Harbor's own
``ClaudeCode.convert_trajectory`` / ``Codex.convert_trajectory`` (Harbor's
interpreter required). The flags are restated here, because the Harbor
``run()`` methods are shell strings bound to a Harbor environment; the
restatement keeps Harbor's tokens verbatim (``build_cli_flags()`` with
``disable_web_search=True``, i.e. Harbor's ``set_web_tools_disabled`` effect)
and a test compares them with Harbor's output whenever Harbor is importable.

The key value only ever appears in ``agent_env`` (which the session passes on
exec stdin and redacts from evidence); it is never put in argv and the CLIs
are configured so they do not write it under ``/logs/agent``.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

CLI_ROOT = '/opt/caesrbench/cli'
BIN_DIR = '/opt/caesrbench/bin'
REMINDER = BIN_DIR + '/reminder.sh'
LOGS_DIR = '/logs/agent'
HOME = '/work/home'
SHELL = '/bin/bash'
BASE_PATH = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'

CLAUDE_DEFAULT_MODEL = 'claude-opus-5-5'
CODEX_DEFAULT_MODEL = 'gpt-6.1-sol'
RESUME_MESSAGE = ('Your previous run ended without an accepted submission. The deadline is unchanged '
                  '(run `caesrbench-time`). Continue the task and run `caesrbench-submit` when your '
                  'outputs are in place.')

# Harbor 0.25.0 ``ClaudeCode(disable_web_search=True).build_cli_flags()`` tokens.
HARBOR_CLAUDE_FLAGS = ('--disallowedTools', 'WebSearch,WebFetch', '--permission-mode=bypassPermissions')
# Harbor 0.25.0 ``Codex.run`` fixed tokens and ``Codex(disable_web_search=True).build_cli_flags()``.
HARBOR_CODEX_FIXED = ('--dangerously-bypass-approvals-and-sandbox', '--skip-git-repo-check', '--json',
                      '--enable', 'unified_exec')
HARBOR_CODEX_FLAGS = ('-c', 'web_search=disabled')

# Feed a file (initial instruction) or a string (continuation) on the CLI's stdin.
_FROM_FILE = 'f=$1; shift; exec "$@" <"$f"'
_FROM_TEXT = 'm=$1; shift; printf "%s\\n" "$m" | "$@"'


@dataclass(frozen=True)
class CliLaunch:
    name: str
    model: str
    agent_argv: list[str]
    agent_env: dict[str, str] = field(repr=False)
    resume: Callable[..., list[str] | None] | None   # resume(exit_code, message=None)
    convert_trace: Callable[..., dict | None]
    session_logs: str  # in-container directory holding the CLI's native session files
    secret_env: tuple[str, ...] = ()  # names in agent_env whose values are secrets (redact only these)
    effort: str | None = None         # reasoning effort requested from the CLI (None: CLI default)
    effort_via: str = 'not passed (CLI default)'   # how the effort reaches the CLI (recorded in run.json)


def _check_common(api_key, proxy_url, instruction_path, model):
    if not isinstance(api_key, str) or not api_key.strip() or any(c in api_key for c in '\r\n\0'):
        raise ValueError('api_key must be a non-empty single-line string')
    if not isinstance(proxy_url, str) or not proxy_url.startswith('http://'):
        raise ValueError('proxy_url must be an http:// CONNECT proxy URL')
    if not isinstance(instruction_path, str) or not instruction_path.startswith('/'):
        raise ValueError('instruction_path must be an absolute in-container path')
    if not isinstance(model, str) or not model or model.startswith('-') or len(model) > 200:
        raise ValueError('explicit model required')


def _base_env(*, proxy_url, home, path, ca_bundle):
    env = {
        'HOME': home, 'SHELL': SHELL, 'BASH_ENV': REMINDER, 'PATH': path,
        'HTTPS_PROXY': proxy_url, 'https_proxy': proxy_url,
        'NO_PROXY': 'localhost,127.0.0.1', 'no_proxy': 'localhost,127.0.0.1',
        # bash skips BASH_ENV (sources ~/.bashrc instead) when stdin is a socket and
        # SHLVL < 2 ("run by rshd" rule). Claude Code's tool shells have a socket stdin;
        # SHLVL=1 here makes them level 2, so the reminder hook runs (verified locally).
        'SHLVL': '1',
    }
    if ca_bundle:
        env.update(SSL_CERT_FILE=ca_bundle, NODE_EXTRA_CA_CERTS=ca_bundle)
    return env


# ---------------------------------------------------------------- Claude Code

@dataclass(frozen=True)
class AnthropicEndpoint:
    """A vendor's Anthropic-compatible Messages API used by Claude Code."""
    vendor: str
    base_url: str                 # ANTHROPIC_BASE_URL (the CLI appends /v1/messages)
    key_entry: str                # api_key.yaml entry
    auth: str                     # 'bearer': ANTHROPIC_AUTH_TOKEN (Authorization: Bearer); 'x-api-key': ANTHROPIC_API_KEY
    efforts: tuple                # levels accepted for --effort on this route (see CLAUDE_VENDOR_ENDPOINTS)
    # the model's documented limits (None: undocumented, CLI default 200k / 32000 kept).
    context_window: int | None = None      # CLAUDE_CODE_AUTO_COMPACT_WINDOW, with --model <id>[1m]
    max_output_tokens: int | None = None   # CLAUDE_CODE_MAX_OUTPUT_TOKENS (max_tokens of each request)
    limits_source: str = ''

    @property
    def cli_suffix(self) -> str:
        """Suffix for the model name given to the CLI (never sent to the API; see claude_vendor_env)."""
        return '[1m]' if self.context_window and self.context_window > CLAUDE_UNKNOWN_MODEL_WINDOW else ''

    @property
    def host(self) -> str:
        return self.base_url.split('://', 1)[1].split('/', 1)[0]

    @property
    def key_env(self) -> str:
        return 'ANTHROPIC_AUTH_TOKEN' if self.auth == 'bearer' else 'ANTHROPIC_API_KEY'


CLAUDE_VENDOR_ENDPOINTS: dict = {}       # model id sent to the API -> AnthropicEndpoint (filled below)
# Claude Code 2.1.322 on a model name it does not know (offline stub, reported input growing):
# context window 200000 (auto-compaction once the reported context reaches about 167k) and max_tokens 32000.
# CLAUDE_CODE_AUTO_COMPACT_WINDOW alone cannot raise the window above 200000 for such a model (it still
# compacts at about 167k); with the model name suffixed "[1m]" (the CLI's long-context opt-in, stripped
# before the request: the API and the session records see the plain id) it compacts at about
# AUTO_COMPACT_WINDOW - 33k, and without AUTO_COMPACT_WINDOW it never compacts. CLAUDE_CODE_MAX_OUTPUT_TOKENS
# sets max_tokens and does not move the compaction point. Moonshot's own Claude Code guide uses the same
# pair (kimi-k3[1m], CLAUDE_CODE_AUTO_COMPACT_WINDOW=1000000).
CLAUDE_UNKNOWN_MODEL_WINDOW = 200000
CLAUDE_MAX_OUTPUT_CAP = 128000           # what the Anthropic models get in 2.1.322 (max_tokens 128000)


def claude_code_launch(*, api_key: str, proxy_url: str, instruction_path: str,
                       model: str = CLAUDE_DEFAULT_MODEL, reasoning_effort: str | None = None,
                       session_id: str | None = None, cli_dir: str = CLI_ROOT + '/claude',
                       logs_dir: str = LOGS_DIR, home: str = HOME, path: str = BASE_PATH,
                       ca_bundle: str | None = None) -> CliLaunch:
    """Claude Code ``--print`` run; key in ``ANTHROPIC_API_KEY``; sessions in ``<logs_dir>/sessions``.

    A model of :data:`CLAUDE_VENDOR_ENDPOINTS` runs on that vendor's
    Anthropic-compatible API instead: :func:`claude_vendor_env` is added to the environment (base
    URL, the key under the endpoint's variable, every model alias set to this model, the endpoint's
    effort capability). Every other model keeps exactly the launch it had before."""
    _check_common(api_key, proxy_url, instruction_path, model)
    if reasoning_effort not in (None, 'low', 'medium', 'high', 'xhigh', 'max'):
        raise ValueError('invalid reasoning_effort')
    endpoint = CLAUDE_VENDOR_ENDPOINTS.get(model)
    if endpoint is not None and reasoning_effort is not None and reasoning_effort not in endpoint.efforts:
        raise ValueError(f'reasoning_effort {reasoning_effort!r} not supported on {endpoint.vendor} for {model}')
    session_id = session_id or str(uuid.uuid4())
    uuid.UUID(session_id)
    cli = cli_dir + '/bin/claude'

    cli_model = model + endpoint.cli_suffix if endpoint is not None else model

    def command(*extra):
        argv = [cli, '--verbose', '--output-format=stream-json', '--print', '--model', cli_model,
                *HARBOR_CLAUDE_FLAGS,
                # Ignore user/project/local settings files the agent could write; no hooks.
                '--setting-sources', '', '--settings', '{"disableAllHooks":true}', '--no-chrome']
        if reasoning_effort:
            argv += ['--effort', reasoning_effort]
        return argv + list(extra)

    argv = ['/bin/sh', '-c', _FROM_FILE, 'wb-cli', instruction_path, *command('--session-id', session_id)]

    def resume(exit_code=None, message=None):
        return ['/bin/sh', '-c', _FROM_TEXT, 'wb-cli', message or RESUME_MESSAGE, *command('--resume', session_id)]

    env = _base_env(proxy_url=proxy_url, home=home, path=cli_dir + '/bin:' + path, ca_bundle=ca_bundle)
    env.update({
        'ANTHROPIC_API_KEY': api_key,
        'ANTHROPIC_MODEL': model,                                 # Harbor run()
        'CLAUDE_CONFIG_DIR': logs_dir + '/sessions',              # Harbor run(): native session logs
        'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1',          # Harbor run(): telemetry etc.
        'IS_SANDBOX': '1',                                        # Harbor run()
        'DISABLE_AUTOUPDATER': '1', 'DISABLE_TELEMETRY': '1', 'DISABLE_ERROR_REPORTING': '1',
        'DISABLE_BUG_COMMAND': '1', 'BASH_MAX_TIMEOUT_MS': '1800000',   # settings of the first Claude Pod launch
    })
    if endpoint is None:
        return CliLaunch('claude', model, argv, env, resume, convert_claude_code_trajectory,
                         logs_dir + '/sessions', ('ANTHROPIC_API_KEY',), reasoning_effort,
                         # `claude --help` (2.1.322): "--effort <level>  Effort level for the current session".
                         f'argv --effort {reasoning_effort}' if reasoning_effort else 'not passed (CLI default)')
    del env['ANTHROPIC_API_KEY']
    env.update(claude_vendor_env(endpoint, model, api_key))
    return CliLaunch('claude', model, argv, env, resume, convert_claude_code_trajectory,
                     logs_dir + '/sessions', (endpoint.key_env,), reasoning_effort,
                     claude_vendor_effort_via(endpoint, model, reasoning_effort))


def convert_claude_code_trajectory(logs_dir: Path | str, out_dir: Path | str | None = None,
                                   model: str = CLAUDE_DEFAULT_MODEL) -> dict | None:
    """Harbor ``ClaudeCode.convert_trajectory`` on the pulled ``/logs/agent`` copy."""
    from harbor.agents.installed.claude_code import ClaudeCode
    if model not in CLAUDE_VENDOR_ENDPOINTS:
        return _convert(ClaudeCode, 'anthropic/' + model, Path(logs_dir), Path(logs_dir), out_dir)
    # vendor endpoint: cost from our price table (the CLI's own figure is a guess), and the
    # CLI's internal API retries counted, so a rate-limited run is visible in the trajectory.
    data = _convert(ClaudeCode, CLAUDE_VENDOR_ENDPOINTS[model].vendor + '/' + model, Path(logs_dir),
                    Path(logs_dir), out_dir)
    if data is None:
        return None
    vendor_cost(data, model)
    retries = claude_api_retries(logs_dir)
    data['final_metrics']['extra'] = dict(data['final_metrics'].get('extra') or {}, api_retries=retries)
    if out_dir is not None:          # rewrite _convert's file with the recomputed cost
        (Path(out_dir) / 'trajectory.json').write_text(_json.dumps(data, indent=1, ensure_ascii=False) + '\n')
    return data


# Every variable through which Claude Code 2.1.322 picks a model other than --model (read from the
# bundle: the MWt/settings env lists and the opus/sonnet/haiku/fable alias map ZS). On a vendor
# endpoint all are this one model, so no request can name a Claude model.
CLAUDE_MODEL_ALIAS_ENV = ('ANTHROPIC_MODEL', 'ANTHROPIC_DEFAULT_MODEL', 'ANTHROPIC_SMALL_FAST_MODEL',
                          'ANTHROPIC_DEFAULT_OPUS_MODEL', 'ANTHROPIC_DEFAULT_SONNET_MODEL',
                          'ANTHROPIC_DEFAULT_HAIKU_MODEL', 'ANTHROPIC_DEFAULT_FABLE_MODEL',
                          'CLAUDE_CODE_SUBAGENT_MODEL', 'CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL',
                          'CLAUDE_CODE_AUTO_MODE_MODEL', 'CLAUDE_CODE_BG_CLASSIFIER_MODEL')

# Claude Code on vendors' Anthropic-compatible Messages APIs, keyed by the model id sent to
# the API. Auth: every vendor's guide for Claude Code sets ANTHROPIC_AUTH_TOKEN (Fireworks says so
# explicitly); direct probes accepted Bearer on all four with the CLI's full first request
# (tools incl. defer_loading, context_management, thinking adaptive + display, output_config.effort,
# Claude Code's anthropic-beta list). Efforts: only "high" (the scored default) is admitted:
#   moonshot  accepts any output_config.effort value (also "bogus") -> the level is not validated and
#             probably ignored; thinking is on (thinking blocks) and honours type "disabled".
#   deepseek  parses output_config.effort (rejects "bogus": none/minimal/low/medium/high/xhigh/ultra/max).
#   fireworks parses output_config.effort (rejects "bogus"); GLM 5.3 is thinking-only.
#   zai       not probed with generation (account without balance at the time).
_MOONSHOT = ('moonshot', 'https://api.moonshot.ai/anthropic', 'KIMI_API_KEY')
_DEEPSEEK = ('deepseek', 'https://api.deepseek.com/anthropic', 'DEEPSEEK_API_KEY')
_FIREWORKS = ('fireworks', 'https://api.fireworks.ai/inference', 'FIREWORKS_API_KEY')
_ZAI = ('zai', 'https://api.z.ai/api/anthropic', 'GLM_API_KEY')
# documented limits (official pages, read 2026-11-13). Max output is capped at
# CLAUDE_MAX_OUTPUT_CAP (128000, the Anthropic models' max_tokens in this CLI) where the vendor allows more.
#   kimi-k3.1-pro  https://platform.kimi.ai/docs/guide/kimi-k3-1-pro-quickstart: "a 1-million-token context
#                  window"; "max_completion_tokens defaults to 131072 and can be set up to 1048576".
#                  https://platform.kimi.ai/docs/pricing/chat: "All K3 series models support a 1,048,576-token
#                  window". https://platform.kimi.ai/docs/guide/claude-code-kimi sets
#                  CLAUDE_CODE_AUTO_COMPACT_WINDOW=1000000 and model kimi-k3[1m]: we use 1000000 as well.
#   deepseek-flash https://api-docs.deepseek.com/quick_start/pricing: context length "1M", max output
#                  "MAXIMUM: 384K" -> 1000000 and the 128000 cap.
#   glm-5.3-flash  https://docs.z.ai/guides/vlm/glm-5.3-flash.md (found through docs.z.ai/llms.txt): context
#                  length "1M", maximum output tokens "128K" -> 1000000 and 128000. The same values are used
#                  for the Fireworks-hosted GLM 5.3 Flash (same model; Fireworks' own page not consulted).
#   kimi-k3        no Claude Code entry is scored; left at the CLI default.
# The compaction window passed to the CLI is the documented 1M context minus the
# output cap (1,000,000 - 128,000 = 872,000), so that a request just before compaction (window - 33k of
# input) plus its max_tokens allowance stays inside the vendor's window instead of relying on the vendor
# to accept input + max_tokens above it. The CLI compacts at about 839k; a 60-minute cell is estimated to
# reach 300k-650k per request, so the difference from 1,000,000 should not be reached in practice.
CLAUDE_VENDOR_COMPACT_WINDOW = 1000000 - CLAUDE_MAX_OUTPUT_CAP
_KIMI_LIMITS = (CLAUDE_VENDOR_COMPACT_WINDOW, CLAUDE_MAX_OUTPUT_CAP,
                'https://platform.kimi.ai/docs/guide/kimi-k3-1-pro-quickstart (2026-11-13): 1M context, output up '
                'to 1048576 (capped 128000); window 1000000 as https://platform.kimi.ai/docs/guide/claude-code-kimi')
_DEEPSEEK_LIMITS = (CLAUDE_VENDOR_COMPACT_WINDOW, CLAUDE_MAX_OUTPUT_CAP,
                    'https://api-docs.deepseek.com/quick_start/pricing (2026-11-13): context 1M, max output 384K '
                    '(capped 128000)')
_GLM_LIMITS = (CLAUDE_VENDOR_COMPACT_WINDOW, 128000,
               'https://docs.z.ai/guides/vlm/glm-5.3-flash.md (2026-11-13): context 1M, max output 128K')
# Kimi K3.1 Pro under the Claude Code method runs on Fireworks' Anthropic-compatible API (Moonshot counts
# cache reads in full toward its 3M TPM limit). Facts, read 2026-11-13:
#   https://fireworks.ai/models/fireworks/kimi-k3p1-pro: context length "1040k tokens"; maximum output not
#     stated (Moonshot's own page allows up to 1048576), so the 128000 cap; function calling and image input
#     "Supported"; $2.00 / $0.20 / $10.00 per MTok (input / cached input / output); cache writes not stated.
#   https://docs.fireworks.ai/tools-sdks/anthropic-compatibility: base URL .../inference, ANTHROPIC_AUTH_TOKEN;
#     output_config.effort low/medium/high/max map to reasoning_effort ("output_config.effort wins");
#     thinking type "adaptive" accepted; usage input_tokens excludes cache hits (cache_read_input_tokens),
#     "cache_creation_input_tokens is always 0"; server-side tools not supported.
#   https://docs.fireworks.ai/guides/prompt-caching: caching "enabled by default for all Fireworks models".
#   https://docs.fireworks.ai/guides/querying-vision-language-models: at most 120 images per request,
#     counting images of earlier messages that are resent (base64 images < 10 MB per request).
#   https://docs.fireworks.ai/serverless/rate-limits.md: headers X-Ratelimit-Limit-Tokens-Prompt (cached +
#     uncached), -Uncached-Prompt, -Generated and -Cache-Adjusted-Prompt ("a separate limit"; not defined).
#   Effort check (3 requests, adaptive thinking, same prompt): thinking text 78 / 181 / 215 characters and
#   output tokens 37 / 76 / 91 at low / high / max.
# Window: 1,040,000 - 128,000 = 912,000 (documented context minus the output cap, as for the others).
_KIMI_FIREWORKS_LIMITS = (1040000 - CLAUDE_MAX_OUTPUT_CAP, CLAUDE_MAX_OUTPUT_CAP,
                          'https://fireworks.ai/models/fireworks/kimi-k3p1-pro (2026-11-13): context 1040k, max output '
                          'not stated (capped 128000)')
CLAUDE_VENDOR_ENDPOINTS.update({
    'kimi-k3': AnthropicEndpoint(*_MOONSHOT, 'bearer', ('high',)),
    # Moonshot endpoint kept so that earlier runs made on it stay interpretable; no MODELS entry
    # uses it (see the Fireworks note above).
    'kimi-k3.1-pro': AnthropicEndpoint(*_MOONSHOT, 'bearer', ('high',), *_KIMI_LIMITS),
    'accounts/fireworks/models/kimi-k3p1-pro': AnthropicEndpoint(*_FIREWORKS, 'bearer', ('high',),
                                                                 *_KIMI_FIREWORKS_LIMITS),
    'deepseek-flash': AnthropicEndpoint(*_DEEPSEEK, 'bearer', ('high',), *_DEEPSEEK_LIMITS),
    'accounts/fireworks/models/glm-5p3-flash': AnthropicEndpoint(*_FIREWORKS, 'bearer', ('high',), *_GLM_LIMITS),
    'glm-5.3-flash': AnthropicEndpoint(*_ZAI, 'bearer', ('high',), *_GLM_LIMITS),
})


@dataclass(frozen=True)
class VendorPrice:
    """USD per million tokens. ``cache_write``: a cache-creation token (Anthropic usage field
    ``cache_creation_input_tokens``). ``peak``: (multiplier, weekdays Mon=0.., UTC hour ranges)."""
    input: float
    cached_input: float
    output: float
    cache_write: float
    source: str
    peak: tuple | None = None


# prices of the vendor endpoints (Claude Code knows none: its own costUSD for these models
# is a guess with costBasis "unknown" and is replaced). A model without an entry: cost None, "no price".
CLAUDE_VENDOR_PRICES = {
    # https://platform.kimi.ai/docs/pricing/chat (read 2026-11-13): kimi-k3 input $3.00, output $15.00,
    # cached input $0.30, 5m cache writes $3.00 / MTok (Claude Code's writes use the default 5m TTL).
    'kimi-k3': VendorPrice(3.00, 0.30, 15.00, 3.00, 'https://platform.kimi.ai/docs/pricing/chat (2026-11-13)'),
    # same page: kimi-k3.1-pro input $2.00, output $10.00, cached input $0.20, 5m writes $2.00 / MTok.
    'kimi-k3.1-pro': VendorPrice(2.00, 0.20, 10.00, 2.00,
                                 'https://platform.kimi.ai/docs/pricing/chat (2026-11-13)'),
    # https://api-docs.deepseek.com/quick_start/pricing (read 2026-11-13): deepseek-flash (V4.1-Flash-1017)
    # off-peak cache hit $0.003, cache miss $0.15, output $0.6; peak (01-04 and 06-10 UTC, Mon-Fri,
    # Chinese public holidays excepted - not modelled, so a holiday is priced as peak) twice that.
    # DeepSeek reports no cache writes (misses are input).
    'deepseek-flash': VendorPrice(0.15, 0.003, 0.60, 0.15,
                                  'https://api-docs.deepseek.com/quick_start/pricing (2026-11-13)',
                                  peak=(2.0, (0, 1, 2, 3, 4), ((1, 4), (6, 10)))),
    # https://fireworks.ai/pricing (read 2026-11-13), serverless standard tier: GLM 5.3 Flash input $0.15,
    # cached input $0.03, output $0.50 / MTok.
    'accounts/fireworks/models/glm-5p3-flash': VendorPrice(0.15, 0.03, 0.50, 0.15,
                                                           'https://fireworks.ai/pricing (2026-11-13)'),
    # https://docs.z.ai/guides/overview/pricing (read 2026-11-13): GLM-5.3-Flash input $0.15, cached input
    # $0.03, output $0.50 / MTok; cached input storage "Limited-time Free" (so cache writes as input).
    'glm-5.3-flash': VendorPrice(0.15, 0.03, 0.50, 0.15, 'https://docs.z.ai/guides/overview/pricing (2026-11-13)'),
    # https://fireworks.ai/models/fireworks/kimi-k3p1-pro (read 2026-11-13): $2.00 input, $0.20 cached input,
    # $10.00 output / MTok. Fireworks reports cache_creation_input_tokens as 0 (anthropic-compatibility page).
    'accounts/fireworks/models/kimi-k3p1-pro': VendorPrice(2.00, 0.20, 10.00, 2.00,
                                                           'https://fireworks.ai/models/fireworks/kimi-k3p1-pro '
                                                           '(2026-11-13)'),
}


def _peak_factor(price: VendorPrice, timestamp) -> float:
    if price.peak is None:
        return 1.0
    factor, days, hours = price.peak
    from datetime import datetime, timezone
    try:
        t = datetime.fromisoformat(str(timestamp).replace('Z', '+00:00')).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return factor                      # unknown time: the higher price
    return factor if t.weekday() in days and any(a <= t.hour < b for a, b in hours) else 1.0


def vendor_cost(trajectory: dict, model: str) -> dict:
    """Recompute ``total_cost_usd`` (and per-step ``cost_usd``) of a Claude Code trajectory on a
    vendor endpoint from its token usage and :data:`CLAUDE_VENDOR_PRICES`; modifies and returns it.
    Step usage (Harbor's Claude converter): ``prompt_tokens`` = input + cache read + cache creation,
    ``cached_tokens`` = cache read, ``extra.cache_creation_input_tokens``."""
    price = CLAUDE_VENDOR_PRICES.get(model)
    fm = trajectory.get('final_metrics')
    if not isinstance(fm, dict):
        fm = trajectory['final_metrics'] = {}
    extra = dict(fm.get('extra') or {})
    extra['cli_reported_cost_usd'] = fm.get('total_cost_usd')
    if price is None:
        fm['total_cost_usd'] = None
        extra.update(cost_source='no price', price_model=model)
        for s in trajectory.get('steps') or []:
            if isinstance(s.get('metrics'), dict):
                s['metrics']['cost_usd'] = None
        fm['extra'] = extra
        return trajectory
    total = 0.0
    for s in trajectory.get('steps') or []:
        m = s.get('metrics')
        if not isinstance(m, dict):
            continue
        sx = m.get('extra') or {}
        read = m.get('cached_tokens') or 0
        write = sx.get('cache_creation_input_tokens') or 0
        fresh = max(0, (m.get('prompt_tokens') or 0) - read - write)
        cost = (fresh * price.input + read * price.cached_input + write * price.cache_write
                + (m.get('completion_tokens') or 0) * price.output) / 1e6 * _peak_factor(price, s.get('timestamp'))
        m['cost_usd'] = cost
        total += cost
    fm['total_cost_usd'] = total
    extra.update(cost_source='caesrbench price table (cli_adapters.CLAUDE_VENDOR_PRICES)',
                 price_source=price.source, price_model=model,
                 price_per_mtok={'input': price.input, 'cached_input': price.cached_input,
                                 'cache_write': price.cache_write, 'output': price.output,
                                 **({'peak_factor': price.peak[0]} if price.peak else {})})
    fm['extra'] = extra
    return trajectory


def claude_api_retries(logs_dir: Path | str) -> dict | None:
    """Every ``system/api_retry`` event of Claude Code's stream-json stdout (``agent-<k>.stdout``):
    Claude Code retries 429/5xx itself without exiting, so these are the only trace of a run that was
    slowed down by rate limits. ``{events, by_status, wait_seconds}`` or None when there are none."""
    by_status: dict = {}
    events, wait = 0, 0.0
    for p in sorted(Path(logs_dir).glob('agent-*.stdout')):
        try:
            text = p.read_text(errors='replace')
        except OSError:
            continue
        for line in text.splitlines():
            if '"api_retry"' not in line:
                continue
            try:
                o = _json.loads(line)
            except ValueError:
                continue
            if o.get('type') != 'system' or o.get('subtype') != 'api_retry':
                continue
            events += 1
            k = str(o.get('error_status'))
            by_status[k] = by_status.get(k, 0) + 1
            wait += float(o.get('retry_delay_ms') or 0) / 1000.0
    return {'events': events, 'by_status': by_status, 'wait_seconds': round(wait, 1)} if events else None


def claude_vendor_env(endpoint: AnthropicEndpoint, model: str, api_key: str) -> dict:
    """Environment added for a vendor endpoint (the base launch's ANTHROPIC_API_KEY is removed). Every
    alias names the model with the endpoint's CLI suffix, so sub-agents get the same window."""
    env = {'ANTHROPIC_BASE_URL': endpoint.base_url, endpoint.key_env: api_key}
    env.update({k: model + endpoint.cli_suffix for k in CLAUDE_MODEL_ALIAS_ENV})
    if endpoint.context_window:
        env['CLAUDE_CODE_AUTO_COMPACT_WINDOW'] = str(endpoint.context_window)
    if endpoint.max_output_tokens:
        env['CLAUDE_CODE_MAX_OUTPUT_TOKENS'] = str(endpoint.max_output_tokens)
    return env


def claude_vendor_limits(model: str) -> dict | None:
    """The window and output cap a vendor-endpoint launch uses (for run evidence); None for other models."""
    ep = CLAUDE_VENDOR_ENDPOINTS.get(model)
    if ep is None:
        return None
    return {'vendor': ep.vendor, 'base_url': ep.base_url,          # which API the run used
            'context_window': ep.context_window or CLAUDE_UNKNOWN_MODEL_WINDOW,
            'max_output_tokens': ep.max_output_tokens or 32000,
            'cli_model': model + ep.cli_suffix,
            'source': ep.limits_source or 'Claude Code 2.1.322 default for an unrecognised model'}


def claude_vendor_effort_via(endpoint: AnthropicEndpoint, model: str, effort: str | None) -> str:
    if not effort:
        return 'not passed (CLI default)'
    # Offline wire check: for a model name it does not know, Claude Code 2.1.322 sends
    # thinking {"type": "adaptive"} and output_config {"effort": <level>} as for its own models.
    return (f'argv --effort {effort} (request body thinking.type=adaptive, output_config.effort={effort}; '
            f'requested, not confirmed by the vendor) on {endpoint.vendor} {endpoint.base_url}')


# ---------------------------------------------------------------------- Codex

# Off: web search (Harbor), update check, analytics/feedback/OTel export, history file,
# and the browser/computer/app tools that could reach the web.
CODEX_CONFIG = ('check_for_update_on_startup=false', 'analytics.enabled=false', 'feedback.enabled=false',
                'otel.exporter="none"', 'history.persistence="none"')
CODEX_DISABLED_FEATURES = ('browser_use', 'browser_use_external', 'in_app_browser', 'computer_use', 'apps')


def codex_launch(*, api_key: str, proxy_url: str, instruction_path: str,
                 model: str = CODEX_DEFAULT_MODEL, reasoning_effort: str | None = None,
                 cli_dir: str = CLI_ROOT + '/codex', logs_dir: str = LOGS_DIR, home: str = HOME,
                 path: str = BASE_PATH, ca_bundle: str | None = None) -> CliLaunch:
    """``codex exec --json``; key in ``CODEX_API_KEY``; ``CODEX_HOME=<home>/.codex``; rollouts in ``<logs_dir>/sessions``."""
    _check_common(api_key, proxy_url, instruction_path, model)
    if reasoning_effort not in (None, 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'):
        raise ValueError('invalid reasoning_effort')
    cli = cli_dir + '/bin/codex'
    flags = [*HARBOR_CODEX_FIXED, '--strict-config', '--model', model, *HARBOR_CODEX_FLAGS]
    for item in CODEX_CONFIG:
        flags += ['-c', item]
    for feature in CODEX_DISABLED_FEATURES:
        flags += ['--disable', feature]
    if reasoning_effort:
        flags += ['-c', f'model_reasoning_effort={reasoning_effort}']    # Harbor option format
    # CODEX_HOME stays outside /logs/agent: its shell snapshot exports the whole env, key
    # included. Only the rollout directory is linked into /logs/agent/sessions (Harbor's layout).
    mk = ('mkdir -p "$CODEX_HOME" "$WB_SESSIONS" || exit 1; [ -L "$CODEX_HOME/sessions" ] || '
          'ln -s "$WB_SESSIONS" "$CODEX_HOME/sessions" || exit 1; unset WB_SESSIONS; ')
    argv = ['/bin/sh', '-c', mk + _FROM_FILE, 'wb-cli', instruction_path, cli, 'exec', *flags, '-']

    def resume(exit_code=None, message=None):
        return ['/bin/sh', '-c', mk + _FROM_TEXT, 'wb-cli', message or RESUME_MESSAGE,
                cli, 'exec', 'resume', '--last', *flags, '-']

    codex_home = home + '/.codex'
    env = _base_env(proxy_url=proxy_url, home=home,
                    path=cli_dir + '/bin:' + cli_dir + '/codex-path:' + path, ca_bundle=ca_bundle)
    env.update({
        # Exec-mode key: used directly, never written to auth.json (verified locally).
        'CODEX_API_KEY': api_key,
        'CODEX_HOME': codex_home,
        'WB_SESSIONS': logs_dir + '/sessions',
    })
    return CliLaunch('codex', model, argv, env, resume, convert_codex_trajectory, logs_dir + '/sessions',
                     ('CODEX_API_KEY',), reasoning_effort,
                     # config key model_reasoning_effort; the rollout's turn_context records it as "effort".
                     f'argv -c model_reasoning_effort={reasoning_effort}' if reasoning_effort
                     else 'not passed (CLI default)')


# Codex models LiteLLM's bundled price table (vendored with Harbor, not edited) does not
# know yet. Harbor's Codex converter prices each API call with ``litellm.cost_per_token``; these entries
# are registered with ``litellm.register_model`` before it runs, only for a model the table lacks, so
# LiteLLM's own per-request rules apply (prompt > 272,000 tokens: the whole request at the
# ``*_above_272k_tokens`` rates). USD per 1M tokens:
#   (input, cached input, output, input >272K, cached >272K, output >272K, cache write, cache write >272K).
# Input, cached input and output (both tiers): the provider's official pricing page, read 2026-11-18.
# Cache write is NOT on that page: ASSUMED 1.25 x input (the convention of LiteLLM's gpt-6-astra and
# gpt-6.1-sol entries). It matters: Codex 0.167.1 rollouts report cache_write_input_tokens (earlier
# gpt-6-astra runs: about the whole uncached input, e.g. D1.1 241K of 17.4M input tokens), which LiteLLM
# bills at the cache-write rate instead of the input rate (about +3% of a run's cost at 1.25x).
CODEX_EXTRA_PRICES = {
    'gpt-6.2-sol': (2.00, 0.10, 10.00, 4.00, 0.20, 15.00, 2.50, 5.00),
    'gpt-6.2-astra': (8.00, 0.40, 40.00, 16.00, 0.80, 60.00, 10.00, 20.00),
}
CODEX_EXTRA_PRICE_SOURCE = 'https://developers.openai.com/api/docs/pricing (read 2026-11-18); cache write assumed 1.25x input'


def codex_litellm_entry(model: str) -> dict:
    """The LiteLLM ``model_cost`` entry of a :data:`CODEX_EXTRA_PRICES` model (per-token USD)."""
    i, c, o, i2, c2, o2, w, w2 = (v / 1e6 for v in CODEX_EXTRA_PRICES[model])
    return {'litellm_provider': 'openai', 'mode': 'chat',
            'input_cost_per_token': i, 'cache_read_input_token_cost': c, 'output_cost_per_token': o,
            'cache_creation_input_token_cost': w,
            'input_cost_per_token_above_272k_tokens': i2, 'cache_read_input_token_cost_above_272k_tokens': c2,
            'output_cost_per_token_above_272k_tokens': o2, 'cache_creation_input_token_cost_above_272k_tokens': w2,
            'supports_prompt_caching': True, 'supports_reasoning': True, 'source': CODEX_EXTRA_PRICE_SOURCE}


def register_codex_prices(litellm=None) -> list:
    """Register :data:`CODEX_EXTRA_PRICES` models LiteLLM lacks; returns the names registered."""
    if litellm is None:
        try:
            import litellm
        except ImportError:
            return []
    missing = [m for m in CODEX_EXTRA_PRICES if not litellm.model_cost.get(m)]
    if missing:
        import contextlib
        import io
        # register_model prints LiteLLM's provider-list notice to stdout; the trajectory conversion
        # (routes.CONVERT) reports through stdout, so keep it out.
        with contextlib.redirect_stdout(io.StringIO()):
            litellm.register_model({m: codex_litellm_entry(m) for m in missing})
    return missing


def convert_codex_trajectory(logs_dir: Path | str, out_dir: Path | str | None = None,
                             model: str = CODEX_DEFAULT_MODEL) -> dict | None:
    """Harbor ``Codex.convert_trajectory`` on the pulled ``/logs/agent`` copy (``sessions/``)."""
    from harbor.agents.installed.codex import Codex
    register_codex_prices()
    return _convert(Codex, 'openai/' + model, Path(logs_dir), Path(logs_dir), out_dir)


def _convert(cls, model_name, native_dir, logs_dir, out_dir):
    out = Path(out_dir) if out_dir is not None else logs_dir
    out.mkdir(parents=True, exist_ok=True)
    agent = cls(logs_dir=out, model_name=model_name, disable_web_search=True)
    trajectory = agent.convert_trajectory(native_dir)
    if trajectory is None:
        return None
    data = trajectory.to_json_dict()
    if out_dir is not None:
        import json
        (out / 'trajectory.json').write_text(json.dumps(data, indent=1, ensure_ascii=False) + '\n')
    return data


LAUNCHERS = {'claude': claude_code_launch, 'codex': codex_launch}


# ================================================================ Gemini CLI and OpenCode
# Gemini CLI and OpenCode, same contract as above. Harbor 0.25.0's
# ``GeminiCli.run`` / ``OpenCode.run`` are restated with their tokens kept;
# their converters are Harbor's own ``_load_gemini_session`` +
# ``_convert_gemini_to_atif`` and ``_parse_stdout`` + ``_convert_events_to_trajectory``
# (Harbor's ``convert_trajectory`` is the base no-op for both agents).

import json as _json

# Writes the (non-secret) settings/config from WB_CLI_SETTINGS and links the CLI's
# session directory into /logs/agent; both variables are removed before exec.
_PREP = ('if [ -n "${WB_SETTINGS_FILE:-}" ]; then mkdir -p "$(dirname "$WB_SETTINGS_FILE")" && '
         'printf "%s\\n" "$WB_CLI_SETTINGS" >"$WB_SETTINGS_FILE" || exit 1; fi; '
         'if [ -n "${WB_LINK:-}" ]; then mkdir -p "$(dirname "$WB_LINK")" "$WB_SESSIONS" || exit 1; '
         '[ -L "$WB_LINK" ] || ln -s "$WB_SESSIONS" "$WB_LINK" || exit 1; fi; '
         'unset WB_SETTINGS_FILE WB_CLI_SETTINGS WB_LINK WB_SESSIONS; ')

# ---------------------------------------------------------------- Gemini CLI

# Repository roster default (doc/implementation/EVALUATION.md, src/caesrbench/configs/agents.json).
GEMINI_DEFAULT_MODEL = 'gemini-3.8-flash'
GEMINI_API_HOST = 'generativelanguage.googleapis.com'
# Harbor 0.25.0 ``GeminiCli.run``: ``gemini --yolo [--resume latest] <flags> --model=<m>``.
HARBOR_GEMINI_FIXED = ('--yolo',)
HARBOR_GEMINI_RESUME = ('--resume', 'latest')
# Harbor ``GeminiCli(disable_web_search=True)._build_settings_config(model, 'gemini-api-key')``.
HARBOR_GEMINI_WEB_EXCLUDE = ['google_web_search', 'web_fetch']
GEMINI_REASONING = ('minimal', 'low', 'medium', 'high')
GEMINI_ACTIVITY_LOG = 'gemini-activity.jsonl'      # under logs_dir; diagnostic activity_log only
# Ours on top: no auto-update, usage statistics, telemetry, checkpoints or hooks.
GEMINI_EXTRA_SETTINGS = {
    'general': {'enableAutoUpdate': False, 'enableAutoUpdateNotification': False,
                'checkpointing': {'enabled': False}},
    'privacy': {'usageStatisticsEnabled': False},
    'telemetry': {'enabled': False},
    'hooksConfig': {'enabled': False},
}
# Read-only (and scratch) directories a task may expose to the agent, made Gemini
# workspace directories (argv ``--include-directories D`` for each one that exists at launch: the
# CLI aborts on a missing one; the setting ``context.includeDirectories`` cannot be filtered).
# Two reasons: (1) read_file/list_directory/grep/glob refuse every path outside the workspace
# ("Path not in workspace", seen for /public in the first D2.3 run); (2) 0.68.0 refuses a
# shell command, even under --yolo, when it contains a path outside the workspace that appeared in
# an earlier tool output ("untrusted flags", ``ShellToolInvocation.hasTaintedOrBuildFileRisk``;
# non-interactive: "Tool execution denied by policy."). Paths inside the workspace are exempt.
# /work (the CLI's cwd) is always a workspace directory.
GEMINI_READ_DIRS = ('/public', '/opt', '/runtime', '/stage', '/usr/local/lib/python3.10/dist-packages',
                    '/tmp', '/dev/shm')
# Appends ``--include-directories D`` to the CLI argv for each existing D in WB_READ_DIRS.
_GEMINI_DIRS = ('for d in ${WB_READ_DIRS:-}; do [ -d "$d" ] && set -- "$@" --include-directories "$d"; done; '
                'unset WB_READ_DIRS; ')


def _deep_merge(base: dict, extra: dict) -> dict:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
    return base


def gemini_settings(model: str, reasoning_effort: str | None = None) -> tuple[dict, str]:
    """Gemini settings (Harbor's for API-key auth + web tools off, plus ours) and the ``--model`` value."""
    settings: dict = {'security': {'auth': {'selectedType': 'gemini-api-key'}}}
    run_model = model
    if reasoning_effort:      # Harbor ``_run_model_alias`` / ``customAliases``
        run_model = f'runtime-{model}-{reasoning_effort}'
        settings['modelConfigs'] = {'customAliases': {run_model: {'modelConfig': {
            'model': model, 'generateContentConfig': {'thinkingConfig': {
                'includeThoughts': True, 'thinkingLevel': reasoning_effort.upper()}}}}}}
    settings['tools'] = {'exclude': list(HARBOR_GEMINI_WEB_EXCLUDE)}
    settings['experimental'] = {'skills': True}
    return _deep_merge(settings, _json.loads(_json.dumps(GEMINI_EXTRA_SETTINGS))), run_model


def gemini_cli_launch(*, api_key: str, proxy_url: str, instruction_path: str,
                      model: str = GEMINI_DEFAULT_MODEL, reasoning_effort: str | None = None,
                      cli_dir: str = CLI_ROOT + '/gemini', logs_dir: str = LOGS_DIR, home: str = HOME,
                      path: str = BASE_PATH, ca_bundle: str | None = None,
                      activity_log: bool = False, read_dirs: tuple[str, ...] = GEMINI_READ_DIRS) -> CliLaunch:
    """Headless ``gemini --yolo`` (instruction on stdin); key in ``GEMINI_API_KEY``; chats in ``<logs_dir>/gemini-tmp``.

    ``activity_log`` (diagnostic only, off for normal runs; the effort wire check turns it on):
    the CLI's own activity log ``<logs_dir>/gemini-activity.jsonl`` with every outgoing request
    (URL, body; auth headers redacted by the CLI). It adds the header ``x-activity-request-id`` to
    each request and writes every request body.

    ``read_dirs``: extra workspace directories (:data:`GEMINI_READ_DIRS`; see there). The CLI runs
    as one process (``GEMINI_CLI_NO_RELAUNCH``; see there)."""
    _check_common(api_key, proxy_url, instruction_path, model)
    if any(not isinstance(d, str) or not d.startswith('/') or any(c.isspace() or c in '*?[' for c in d)
           for d in read_dirs):
        raise ValueError('read_dirs must be absolute paths without blanks or glob characters')
    if reasoning_effort not in (None, *GEMINI_REASONING):
        raise ValueError('invalid reasoning_effort')
    if reasoning_effort and ('2.5' in model or (reasoning_effort in ('minimal', 'medium') and 'flash' not in model)):
        raise ValueError('reasoning_effort not supported by this model')   # Harbor's rule
    settings, run_model = gemini_settings(model, reasoning_effort)
    cli = cli_dir + '/bin/gemini'
    flags = [*HARBOR_GEMINI_FIXED, '--model=' + run_model]
    argv = ['/bin/sh', '-c', _PREP + _GEMINI_DIRS + _FROM_FILE, 'wb-cli', instruction_path, cli, *flags]

    def resume(exit_code=None, message=None):
        return ['/bin/sh', '-c', _PREP + _GEMINI_DIRS + _FROM_TEXT, 'wb-cli', message or RESUME_MESSAGE, cli,
                HARBOR_GEMINI_FIXED[0], *HARBOR_GEMINI_RESUME, *flags[1:]]

    env = _base_env(proxy_url=proxy_url, home=home, path=cli_dir + '/bin:' + path, ca_bundle=ca_bundle)
    env.update({
        'GEMINI_API_KEY': api_key,
        'GEMINI_CLI_TRUST_WORKSPACE': 'true',                     # Harbor run(): else --yolo is ignored
        'GEMINI_SANDBOX': 'false',
        'GEMINI_TELEMETRY_ENABLED': 'false',
        # one CLI process. Without it bin/gemini's node starts a second node (the CLI
        # proper, with --max-old-space-size = half the host RAM) and only forwards signals to it, so
        # a SIGKILL of the first (diagnostic CLI kill) left the second running next to the restarted
        # CLI. With it the default V8 heap limit applies (about 4 GiB on the bundled Node 24).
        'GEMINI_CLI_NO_RELAUNCH': 'true',
        # Harbor's place (user settings), rewritten at every launch. Not the system-settings path:
        # Gemini ignores that file unless it and every parent directory are root-owned and not
        # group/other-writable, which a /work/home path never is.
        'WB_SETTINGS_FILE': home + '/.gemini/settings.json',
        'WB_CLI_SETTINGS': _json.dumps(settings, sort_keys=True),
        # ~/.gemini/tmp/<project>/chats/session-*.jsonl -> /logs/agent/gemini-tmp (rest of ~/.gemini stays out).
        'WB_LINK': home + '/.gemini/tmp',
        'WB_SESSIONS': logs_dir + '/gemini-tmp',
        'WB_READ_DIRS': ' '.join(read_dirs),
    })
    if activity_log:      # diagnostic only: not part of a normal launch
        env['GEMINI_CLI_ACTIVITY_LOG_TARGET'] = logs_dir + '/' + GEMINI_ACTIVITY_LOG
    via = (f'settings modelConfigs.customAliases["{run_model}"] generateContentConfig.thinkingConfig.thinkingLevel='
           f'{reasoning_effort.upper()} (model {model}); argv --model={run_model}' if reasoning_effort
           else 'not passed (CLI default)')
    return CliLaunch('gemini', model, argv, env, resume,
                     lambda logs, out=None: convert_gemini_cli_trajectory(logs, out, model=model),
                     logs_dir + '/gemini-tmp', ('GEMINI_API_KEY',), reasoning_effort, via)


def convert_gemini_cli_trajectory(logs_dir: Path | str, out_dir: Path | str | None = None,
                                  model: str = GEMINI_DEFAULT_MODEL) -> dict | None:
    """Harbor's Gemini session loader and ATIF converter on the latest pulled chat file."""
    from harbor.agents.installed.gemini_cli import GeminiCli
    logs_dir = Path(logs_dir)
    files = [p for p in logs_dir.glob('**/session-*.json*') if p.suffix in ('.json', '.jsonl') and p.is_file()]
    if not files:
        return None
    latest = max(files, key=lambda p: (p.stat().st_mtime, str(p)))
    out = Path(out_dir) if out_dir is not None else logs_dir
    out.mkdir(parents=True, exist_ok=True)
    agent = GeminiCli(logs_dir=out, model_name='gemini/' + model, disable_web_search=True)
    session = agent._load_gemini_session(latest)
    trajectory = agent._convert_gemini_to_atif(session) if session else None
    # Harbor's Gemini converter records token usage only; say so instead of leaving the cost silently out.
    return _write_trajectory(trajectory, out_dir, lambda d: mark_no_price(d, model))


def mark_no_price(data: dict, model: str) -> dict:
    """A trajectory without a cost gets the explicit marker the vendor-endpoint Claude Code route writes
    (:func:`vendor_cost`): ``total_cost_usd`` None, ``final_metrics.extra.cost_source = "no price"`` and
    ``price_model``. A recorded cost is left unchanged. No price is invented."""
    fm = data.get('final_metrics')
    if not isinstance(fm, dict):
        fm = data['final_metrics'] = {}
    if fm.get('total_cost_usd') is not None:
        return data
    extra = dict(fm.get('extra') or {})
    extra.setdefault('cost_source', 'no price')
    extra.setdefault('price_model', model)
    fm['total_cost_usd'] = None
    fm['extra'] = extra
    return data


def _write_trajectory(trajectory, out_dir, finish=None):
    if trajectory is None:
        return None
    data = trajectory.to_json_dict()
    if finish is not None:
        data = finish(data)
    if out_dir is not None:
        (Path(out_dir) / 'trajectory.json').write_text(_json.dumps(data, indent=1, ensure_ascii=False) + '\n')
    return data


# ------------------------------------------------------------------ OpenCode

# provider -> (key name OpenCode reads, API host). The yaml entries have the same names.
OPENCODE_PROVIDERS = {
    'anthropic': ('ANTHROPIC_API_KEY', 'api.anthropic.com'),
    'openai': ('OPENAI_API_KEY', 'api.openai.com'),
    'google': ('GEMINI_API_KEY', 'generativelanguage.googleapis.com'),
    'fireworks-ai': ('FIREWORKS_API_KEY', 'api.fireworks.ai'),
}
# Harbor 0.25.0 ``OpenCode.run``: ``opencode --model=<p/m> run --format=json [--continue] <flags>
# --thinking --dangerously-skip-permissions -- <instruction>``; flags = ``--variant``.
HARBOR_OPENCODE_RUN = ('run', '--format=json')
HARBOR_OPENCODE_TAIL = ('--thinking', '--dangerously-skip-permissions')
HARBOR_OPENCODE_RESUME = '--continue'
# Harbor ``_build_register_config_command`` with disable_web_search=True.
HARBOR_OPENCODE_PERMISSION = {'websearch': 'deny', 'webfetch': 'deny'}
OPENCODE_ENV = {
    'OPENCODE_FAKE_VCS': 'git',                       # Harbor run()
    'OPENCODE_DISABLE_AUTOUPDATE': '1',
    'OPENCODE_DISABLE_MODELS_FETCH': '1',             # no models.dev fetch; built-in snapshot + our registration
    'OPENCODE_DISABLE_DEFAULT_PLUGINS': '1',          # no npm plugin installs
    'OPENCODE_DISABLE_LSP_DOWNLOAD': '1',
    'OPENCODE_DISABLE_PROJECT_CONFIG': '1',           # ignore opencode.json the agent writes in /work
}


# Models of the scored roster that OpenCode 1.19.5's built-in models.dev snapshot does not list
# (``OPENCODE_DISABLE_MODELS_FETCH=1``: the snapshot is all it knows). Registered with metadata in
# the snapshot's own schema; ``reasoning_options`` is what OpenCode builds the ``--variant`` values
# from (for ``@ai-sdk/openai-compatible``, i.e. Fireworks: variant ``high`` -> providerOptions
# ``reasoningEffort: "high"``). Values copied from the snapshot entry of the predecessor
# ``kimi-k3`` (same family); to verify in the conformance run.
OPENCODE_MODEL_METADATA = {
    'fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro': {
        'name': 'Kimi K3.1 Pro', 'family': 'kimi-k3', 'attachment': True, 'reasoning': True,
        'reasoning_options': [{'type': 'effort', 'values': ['low', 'medium', 'high', 'max']}],
        'tool_call': True, 'interleaved': {'field': 'reasoning_content'}, 'temperature': False,
        'modalities': {'input': ['text', 'image'], 'output': ['text']},
        'limit': {'context': 1048576, 'output': 131072},
    },
}


def opencode_config(model: str) -> dict:
    """Inline config: Harbor's model registration + web denies, plus no autoupdate/share and no
    snapshots. A model missing from OpenCode's built-in list (:data:`OPENCODE_MODEL_METADATA`) is
    registered with its metadata; the others with ``{}`` (Harbor), which keeps the built-in entry.

    ``snapshot: false`` (1.19.5 schema: "Enable or disable snapshot tracking. When false,
    filesystem snapshots are not recorded and undoing or reverting will not undo/redo file
    changes"): OpenCode otherwise keeps a git object store of its working tree ``/work`` under
    ``$XDG_DATA_HOME/opencode/snapshot`` (``/logs/agent/...``). When ``/logs`` was inside ``/work``,
    every snapshot stored the previous ones again (seen: 115,756 files, 2.49 GB
    in 13 minutes). ``/logs`` is now outside ``/work``, which removes that cause (offline, with
    snapshots on, the store then grows only by the workspace's own changes), but the setting stays:
    snapshots only serve undo/revert and the session diff summary, are not part of what the model
    is sent, and would still keep a second copy of a large workspace on the same volume."""
    provider, _, model_id = model.partition('/')
    entry = _json.loads(_json.dumps(OPENCODE_MODEL_METADATA.get(model, {})))
    return {'autoupdate': False, 'share': 'disabled', 'snapshot': False,
            'provider': {provider: {'models': {model_id: entry}}},
            'permission': dict(HARBOR_OPENCODE_PERMISSION)}


def opencode_launch(*, api_key: str, proxy_url: str, instruction_path: str, model: str,
                    variant: str | None = None, reasoning_effort: str | None = None,
                    cli_dir: str = CLI_ROOT + '/opencode',
                    logs_dir: str = LOGS_DIR, home: str = HOME, path: str = BASE_PATH,
                    ca_bundle: str | None = None) -> CliLaunch:
    """``opencode run --format=json`` (instruction on stdin); ``model`` is required as ``provider/model``
    with provider in :data:`OPENCODE_PROVIDERS`; the key goes under that provider's name. The JSON
    event stream is the session's ``agent-<k>.stdout``; OpenCode's data/state dirs are under
    ``<logs_dir>/opencode`` (Harbor layout)."""
    _check_common(api_key, proxy_url, instruction_path, model)
    if reasoning_effort is not None:       # OpenCode's effort is its model variant (``--variant``)
        if variant is not None and variant != reasoning_effort:
            raise ValueError('give either variant or reasoning_effort')
        variant = reasoning_effort
    provider, sep, model_id = model.partition('/')
    if not sep or not model_id or provider not in OPENCODE_PROVIDERS:
        raise ValueError(f'model must be <provider>/<model>, provider one of {sorted(OPENCODE_PROVIDERS)}')
    if variant is not None and (not variant or variant.startswith('-') or not variant.replace('-', '').isalnum()):
        raise ValueError('invalid variant')
    key_name = OPENCODE_PROVIDERS[provider][0]
    cli = cli_dir + '/bin/opencode'

    def command(*extra):
        argv = [cli, '--model=' + model, *HARBOR_OPENCODE_RUN, *extra]
        if variant:
            argv += ['--variant', variant]
        return argv + list(HARBOR_OPENCODE_TAIL)

    argv = ['/bin/sh', '-c', _FROM_FILE, 'wb-cli', instruction_path, *command()]

    def resume(exit_code=None, message=None):
        return ['/bin/sh', '-c', _FROM_TEXT, 'wb-cli', message or RESUME_MESSAGE, *command(HARBOR_OPENCODE_RESUME)]

    env = _base_env(proxy_url=proxy_url, home=home, path=cli_dir + '/bin:' + path, ca_bundle=ca_bundle)
    env.update(OPENCODE_ENV)
    env.update({
        key_name: api_key,
        'OPENCODE_CONFIG_CONTENT': _json.dumps(opencode_config(model), sort_keys=True),
        'XDG_DATA_HOME': logs_dir + '/opencode/xdg-data',     # Harbor run(): session db, logs
        'XDG_STATE_HOME': logs_dir + '/opencode/xdg-state',
    })
    return CliLaunch('opencode', model, argv, env, resume,
                     lambda logs, out=None: convert_opencode_trajectory(logs, out, model=model),
                     logs_dir + '/opencode', (key_name,), variant,
                     # `opencode run --help` (1.19.5): "--variant  model variant (provider-specific
                     # reasoning effort, e.g., high, max, minimal)".
                     f'argv --variant {variant}' if variant else 'not passed (CLI default)')


def convert_opencode_trajectory(logs_dir: Path | str, out_dir: Path | str | None = None,
                                model: str = 'unknown/unknown', instruction: str | None = None) -> dict | None:
    """Harbor's OpenCode event converter on the pulled ``agent-<k>.stdout`` streams (in run order)."""
    import tempfile
    from harbor.agents.installed.opencode import OpenCode
    logs_dir = Path(logs_dir)

    def run_no(p):
        n = p.name[len('agent-'):-len('.stdout')]
        return int(n) if n.isdigit() else 0
    streams = sorted(logs_dir.glob('agent-*.stdout'), key=run_no)
    if not streams and (logs_dir / 'opencode.txt').is_file():
        streams = [logs_dir / 'opencode.txt']
    if not streams:
        return None
    out = Path(out_dir) if out_dir is not None else None
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / OpenCode._OUTPUT_FILENAME).write_bytes(b''.join(p.read_bytes() for p in streams))
        agent = OpenCode(logs_dir=Path(tmp), model_name=model, disable_web_search=True)
        agent._instruction = instruction
        trajectory = agent._convert_events_to_trajectory(agent._parse_stdout())
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
    return _write_trajectory(trajectory, out_dir)


LAUNCHERS.update({'gemini': gemini_cli_launch, 'opencode': opencode_launch})


# ============================================================ Kimi Code CLI
# Kimi Code CLI (npm @moonshot-ai/kimi-code, Moonshot's own agent) on Moonshot's API. Harbor
# 0.25.0's ``KimiCode`` (installed/kimi_code.py) is the reference for the headless call
# (``kimi --prompt <text> --output-format stream-json``, ``--continue`` to resume) and its converter
# (installed/kimi_code_trajectory.py) reads the session journal ``agents/main/wire.jsonl``.
# Verified offline against a fake Moonshot API: tool shells are ``/bin/bash -c`` with a
# socket stdin, so BASH_ENV (the reminder hook) runs with SHLVL=1 as for the other CLIs.

KIMI_API_HOST = 'api.moonshot.ai'
KIMI_BASE_URL = 'https://api.moonshot.ai/v1'       # the CLI's own default for provider type "kimi"
KIMI_DEFAULT_MODEL = 'kimi-k3'
KIMI_KEY_ENV = 'KIMI_API_KEY'                       # read by the CLI through ``api_key_env`` (config.toml)
KIMI_HOME_DIR = '.kimi-code'                        # under logs_dir: Harbor's layout (KIMI_CODE_HOME)
# `kimi --prompt` takes the text only as an argument (no stdin form); one argv string may not exceed
# Linux MAX_ARG_STRLEN (131072 bytes). The launch refuses a larger instruction file before starting.
KIMI_MAX_INSTRUCTION_BYTES = 120000
# Model metadata the CLI needs for an API-key provider (it does not fetch it in print mode):
# context/modalities from the CLI's bundled models.dev snapshot (provider moonshotai, both 1048576
# tokens, text+image+video in); capabilities as the CLI's managed k3 entries. ``support_efforts``:
# the k3 family list of the CLI's documentation (config-files.md: low, high, max); Moonshot's own
# /models reasoning object was not read (only the ids were printed), so the list is unverified. Without a
# ``support_efforts`` list the CLI drops the configured effort and sends no ``thinking.effort``
# (seen offline).
KIMI_MODEL_METADATA = {
    'kimi-k3': {'display_name': 'Kimi K3', 'max_context_size': 1048576,
                'capabilities': ['thinking', 'always_thinking', 'image_in', 'video_in', 'tool_use'],
                'support_efforts': ['low', 'high', 'max']},
    'kimi-k3.1-pro': {'display_name': 'Kimi K3.1 Pro', 'max_context_size': 1048576,
                      'capabilities': ['thinking', 'always_thinking', 'image_in', 'video_in', 'tool_use'],
                      'support_efforts': ['low', 'high', 'max']},
}
# Off: the CLI's web tools (WebSearch is only offered with a search service, FetchURL falls back to
# local fetching), telemetry (also KIMI_DISABLE_TELEMETRY), session-title side requests, surveys.
KIMI_DISABLED_TOOLS = ('WebSearch', 'FetchURL')
KIMI_ENV = {
    'KIMI_DISABLE_TELEMETRY': '1',
    'KIMI_CODE_NO_AUTO_UPDATE': '1',
    'NO_COLOR': '1',
}
# The CLI starts ``$SHELL -l -c /usr/bin/env`` at every launch to merge the login PATH. With
# SHELL=/bin/bash that shell runs BASH_ENV and would consume a pending 10-minute reminder unseen (seen
# offline). /bin/sh (dash) ignores BASH_ENV; the CLI's own tool shell stays /bin/bash.
KIMI_SHELL = '/bin/sh'


def _toml_value(v):
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return _json.dumps(v)                      # JSON string escapes are valid TOML basic strings
    if isinstance(v, (list, tuple)):
        return '[' + ', '.join(_toml_value(x) for x in v) + ']'
    raise TypeError(f'no TOML form for {type(v).__name__}')


def _toml(doc: dict) -> str:
    """TOML for a two-level dict of scalars/lists (top-level scalars, then ``[table]`` sections)."""
    lines = [f'{_json.dumps(k) if "." in k else k} = {_toml_value(v)}' for k, v in doc.items()
             if not isinstance(v, dict)]
    for name, table in doc.items():
        if not isinstance(table, dict):
            continue
        for sub, body in ([(name, table)] if not any(isinstance(x, dict) for x in table.values())
                          else [(f'{name}.{_json.dumps(k)}', b) for k, b in table.items()]):
            lines += ['', f'[{sub}]'] + [f'{k} = {_toml_value(v)}' for k, v in body.items()]
    return '\n'.join(lines) + '\n'


def kimi_config(model: str, reasoning_effort: str | None, base_url: str = KIMI_BASE_URL) -> str:
    """``config.toml`` (no secret): one ``kimi``-type provider reading the key from
    :data:`KIMI_KEY_ENV`, the model as alias = id, thinking effort, web tools/telemetry off."""
    meta = KIMI_MODEL_METADATA.get(model)
    if meta is None:
        raise ValueError(f'no Kimi Code model metadata for {model!r}; one of {sorted(KIMI_MODEL_METADATA)}')
    doc = {'default_model': model, 'telemetry': False, 'auto_session_title': False,
           'disable_feedback_survey': True,
           'providers': {'moonshot': {'type': 'kimi', 'base_url': base_url, 'api_key_env': KIMI_KEY_ENV}},
           'models': {model: {'provider': 'moonshot', 'model': model, **meta}},
           'thinking': {'enabled': True, **({'effort': reasoning_effort} if reasoning_effort else {})},
           'tools': {'disabled': list(KIMI_DISABLED_TOOLS)}}
    return _toml(doc)


# Refuse an oversized instruction, then pass it as the --prompt argument.
_KIMI_FROM_FILE = ('f=$1; shift; n=$(wc -c <"$f") || exit 1; '
                   f'[ "$n" -le {KIMI_MAX_INSTRUCTION_BYTES} ] || '
                   '{ echo "wb-cli: instruction file is $n bytes, over the --prompt argument limit" >&2; exit 2; }; '
                   'exec "$@" --prompt "$(cat "$f")"')
_KIMI_FROM_TEXT = 'm=$1; shift; exec "$@" --prompt "$m"'


def kimi_code_launch(*, api_key: str, proxy_url: str, instruction_path: str,
                     model: str = KIMI_DEFAULT_MODEL, reasoning_effort: str | None = None,
                     cli_dir: str = CLI_ROOT + '/kimi', logs_dir: str = LOGS_DIR, home: str = HOME,
                     path: str = BASE_PATH, ca_bundle: str | None = None,
                     base_url: str = KIMI_BASE_URL) -> CliLaunch:
    """Headless ``kimi --prompt ... --output-format stream-json`` (print mode: every tool runs, no
    approvals); key in ``KIMI_API_KEY``; ``KIMI_CODE_HOME=<logs_dir>/.kimi-code`` (config, sessions,
    logs); resume ``--continue`` (latest session of the working directory). ``base_url`` exists for
    the offline checks only."""
    _check_common(api_key, proxy_url, instruction_path, model)
    meta = KIMI_MODEL_METADATA.get(model)
    if meta is None:
        raise ValueError(f'no Kimi Code model metadata for {model!r}; one of {sorted(KIMI_MODEL_METADATA)}')
    if reasoning_effort is not None and reasoning_effort not in meta['support_efforts']:
        raise ValueError('invalid reasoning_effort')
    cli = cli_dir + '/bin/kimi'
    flags = ['--output-format', 'stream-json', '--model', model]
    kimi_home = logs_dir + '/' + KIMI_HOME_DIR
    argv = ['/bin/sh', '-c', _PREP + _KIMI_FROM_FILE, 'wb-cli', instruction_path, cli, *flags]

    def resume(exit_code=None, message=None):
        return ['/bin/sh', '-c', _PREP + _KIMI_FROM_TEXT, 'wb-cli', message or RESUME_MESSAGE,
                cli, '--continue', *flags]

    # rg-path: the bundled ripgrep (the CLI's Grep tool downloads rg from code.kimi.com otherwise).
    env = _base_env(proxy_url=proxy_url, home=home, path=cli_dir + '/bin:' + cli_dir + '/rg-path:' + path,
                    ca_bundle=ca_bundle)
    env.update(KIMI_ENV)
    env.update({
        'SHELL': KIMI_SHELL,
        KIMI_KEY_ENV: api_key,
        'KIMI_CODE_HOME': kimi_home,
        # config.toml is rewritten at every launch (the agent could edit the copy under /logs/agent).
        'WB_SETTINGS_FILE': kimi_home + '/config.toml',
        'WB_CLI_SETTINGS': kimi_config(model, reasoning_effort, base_url),
    })
    via = (f'config.toml [thinking] effort="{reasoning_effort}" with [models."{model}"] support_efforts='
           f'{meta["support_efforts"]} (request body thinking.effort)' if reasoning_effort
           else 'not passed (CLI default)')
    return CliLaunch('kimi', model, argv, env, resume,
                     lambda logs, out=None: convert_kimi_code_trajectory(logs, out, model=model),
                     kimi_home, (KIMI_KEY_ENV,), reasoning_effort, via)


def _kimi_cli_version(logs_dir: Path) -> str | None:
    for p in sorted(logs_dir.glob('agent-*.stdout')):
        try:
            with open(p, errors='replace') as fh:
                first = fh.readline(4096)
            obj = _json.loads(first)
        except (OSError, ValueError):
            continue
        if isinstance(obj, dict) and obj.get('type') == 'system.version':
            return obj.get('version')
    return None


def convert_kimi_code_trajectory(logs_dir: Path | str, out_dir: Path | str | None = None,
                                 model: str = KIMI_DEFAULT_MODEL) -> dict | None:
    """Harbor's Kimi Code journal parser on the pulled ``.kimi-code`` (latest indexed session).

    Differences from Harbor's ``build_trajectory``: every ``--prompt`` invocation of our session
    (first launch and ``--continue`` restarts) is part of the same run, so no step is marked as
    copied context and the totals cover all turns; usage of sub-agents (``agents/<id>/wire.jsonl``
    other than ``main``) is added to the totals and listed in ``final_metrics.extra``; the CLI version
    comes from the first ``agent-<k>.stdout`` line (``system.version``). Cost: the CLI reports none;
    Harbor's LiteLLM estimate is kept when LiteLLM prices the model, else ``total_cost_usd`` is None."""
    from harbor.agents.installed import kimi_code_trajectory as kt
    logs_dir = Path(logs_dir)
    wire = kt.find_wire_log(logs_dir)
    if wire is None:
        return None
    parsed = kt.parse_wire(wire)
    if not parsed.steps:
        return None
    # 2.6.2 writes no ``llm.request`` lines (Harbor's per-step effort source); the bound effort is in
    # ``profile.bind`` ``thinkingEffort``. Used for every agent step when the journal has one value.
    efforts = {o['thinkingEffort'] for o in kt._read_jsonl(wire) if isinstance(o.get('thinkingEffort'), str)}
    for s in parsed.steps:
        s.turn = 1
        if s.source == 'agent' and s.effort is None and len(efforts) == 1:
            s.effort = next(iter(efforts))
    parsed.version = parsed.version or _kimi_cli_version(logs_dir)
    trajectory = kt.to_trajectory(parsed, agent_name='kimi-code', agent_version=parsed.version,
                                  model_name=model)
    if trajectory is None:
        return None
    sub = {'prompt': 0, 'completion': 0, 'cache_read': 0, 'agents': 0}
    for p in sorted(wire.parent.parent.glob('*/wire.jsonl')):
        if p == wire:
            continue
        sub['agents'] += 1
        for obj in kt._read_jsonl(p):
            u = obj.get('usage') if obj.get('type') == 'usage.record' else None
            if isinstance(u, dict):
                m = kt._build_metrics(u)
                sub['prompt'] += m.prompt_tokens or 0
                sub['completion'] += m.completion_tokens or 0
                sub['cache_read'] += m.cached_tokens or 0
    fm = trajectory.final_metrics
    if fm is not None and sub['agents']:
        fm.total_prompt_tokens = (fm.total_prompt_tokens or 0) + sub['prompt']
        fm.total_completion_tokens = (fm.total_completion_tokens or 0) + sub['completion']
        fm.total_cached_tokens = (fm.total_cached_tokens or 0) + sub['cache_read']
        fm.total_cost_usd = None          # Harbor's estimate covered the main agent only
        fm.extra = dict(fm.extra or {}, subagent_usage=sub)
    if out_dir is not None:
        Path(out_dir).mkdir(parents=True, exist_ok=True)
    return _write_trajectory(trajectory, out_dir)


LAUNCHERS['kimi'] = kimi_code_launch
