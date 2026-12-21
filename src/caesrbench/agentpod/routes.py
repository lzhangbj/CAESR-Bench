"""Agent routes in one place: agent name -> CLI adapter, pinned bundle, key entry in
the user's ``api_key.yaml``, exact proxy allowlist, default model.

Bundles are read in place (never copied) under one configurable root, default
``.cache/harbor/agentpod`` of the repository, overridable with ``CAESRBENCH_AGENTPOD_BUNDLE_ROOT``.
The key is read in-process only for the chosen route (no fallback to any other source) and
reaches the container only through the exec environment on stdin.
"""
from __future__ import annotations

import re
import hashlib
import importlib.util
import json
import os
import secrets
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from caesrbench import site_config
from typing import Callable

from caesrbench.agentpod import cli_adapters, fake_agent, stub_agent, trace
from caesrbench.agentpod.runner import INSTRUCTION_PATH, AgentSpec

REPO = Path(__file__).resolve().parents[3]
CREDENTIAL_FILE = site_config.CREDENTIAL_FILE
HARBOR_PYTHON = site_config.UV_HOME / 'tools/harbor/bin/python'
# Harbor's venv interpreter is a link into one machine's scratch disk, so it does not run on
# other machines. Fallback: a Python 3.12 from the shared tool store plus Harbor's site-packages.
HARBOR_SITE = site_config.UV_HOME / 'tools/harbor/lib/python3.12/site-packages'
HARBOR_PYTHON_FALLBACKS = (
    site_config.UV_HOME / 'python/cpython-3.12.14-linux-x86_64-gnu/bin/python3.12',
)


def harbor_python() -> tuple[Path, Path | None]:
    """(interpreter, extra site-packages or None) for running Harbor's converters on this host.

    ``CAESRBENCH_AGENTPOD_HARBOR_PYTHON`` overrides the interpreter (then ``HARBOR_SITE``, or
    ``CAESRBENCH_AGENTPOD_HARBOR_SITE``, is added to its path).  Otherwise Harbor's own venv
    interpreter is used when it can be executed, else the first runnable fallback."""
    site = Path(os.environ.get('CAESRBENCH_AGENTPOD_HARBOR_SITE') or HARBOR_SITE)
    override = os.environ.get('CAESRBENCH_AGENTPOD_HARBOR_PYTHON')
    if override:
        return Path(override), site
    if os.access(HARBOR_PYTHON, os.X_OK):          # follows the link: false when its target is missing
        return HARBOR_PYTHON, None
    if _docker_controller_has_harbor():            # Docker: the controller's own environment holds Harbor
        return Path(sys.executable), None
    for candidate in HARBOR_PYTHON_FALLBACKS:
        if os.access(candidate, os.X_OK):
            return candidate, site
    return HARBOR_PYTHON, None


def _docker_controller_has_harbor() -> bool:
    """Single-host container backend only (the Kubernetes path keeps its separate Harbor interpreter):
    the running interpreter can import Harbor (installed with requirements/constraints-py312.txt)."""
    try:
        from caesrbench.agentpod.backend import is_container_backend
        if not is_container_backend():
            return False
    except Exception:  # noqa: BLE001 - no backend decision: keep the old order
        return False
    return _harbor_importable()


def _harbor_importable() -> bool:
    return importlib.util.find_spec('harbor') is not None
# The CLI bundles are host-wide material, not part of the code and not part of a task's material
# tree: --materials sets CAESRBENCH_WORKSPACE per task (tree-ws), so the workspace must not decide
# where they are. Public release: next to the code; CAESRBENCH_AGENTPOD_BUNDLE_ROOT overrides.
WORKSPACE = site_config.WORKSPACE
DEFAULT_BUNDLE_ROOT = REPO / '.cache/harbor/agentpod'
RESUME_MIN_REMAINING = 120.0
ALLOWED_HOSTS = ('api.anthropic.com', 'api.openai.com', 'generativelanguage.googleapis.com', 'api.fireworks.ai',
                 'api.moonshot.ai',       # Kimi Code route (only that route's allowlist has it)
                 # Claude Code on vendor endpoints (cli_adapters.CLAUDE_VENDOR_ENDPOINTS); each
                 # model's allowlist has only its own endpoint's host.
                 'api.deepseek.com', 'api.z.ai')


def bundle_root() -> Path:
    return Path(os.environ.get('CAESRBENCH_AGENTPOD_BUNDLE_ROOT') or DEFAULT_BUNDLE_ROOT)


@dataclass(frozen=True)
class Route:
    name: str
    launcher: Callable                 # cli_adapters.*_launch
    bundle: str                        # relative to bundle_root()
    key_entry: str | None              # api_key.yaml entry; None: by OpenCode provider
    hosts: tuple | None                # exact proxy allowlist; None: by OpenCode provider
    default_model: str | None          # None: --model required
    converter: str                     # cli_adapters function producing the ATIF trajectory


ROUTES = {
    'claude': Route('claude', cli_adapters.claude_code_launch, 's2a/cli/claude-2.1.322', 'ANTHROPIC_API_KEY',
                    ('api.anthropic.com',), cli_adapters.CLAUDE_DEFAULT_MODEL, 'convert_claude_code_trajectory'),
    # Codex CLI 0.167.1 (npm @openai/codex, registry integrity verified); 0.166.0 stays in the s2a bundle.
    'codex': Route('codex', cli_adapters.codex_launch, 's9a/cli/codex-0.167.1', 'OPENAI_API_KEY',
                   ('api.openai.com',), cli_adapters.CODEX_DEFAULT_MODEL, 'convert_codex_trajectory'),
    'gemini': Route('gemini', cli_adapters.gemini_cli_launch, 's3b/cli/gemini-0.68.0', 'GEMINI_API_KEY',
                    (cli_adapters.GEMINI_API_HOST,), cli_adapters.GEMINI_DEFAULT_MODEL,
                    'convert_gemini_cli_trajectory'),
    'opencode': Route('opencode', cli_adapters.opencode_launch, 's3b/cli/opencode-1.19.5', None, None, None,
                      'convert_opencode_trajectory'),
    # Kimi Code CLI 2.6.2 (npm @moonshot-ai/kimi-code, registry integrity verified) on Moonshot's
    # own API; diagnostic route, its models are in EXTRA_MODELS (not scored).
    'kimi': Route('kimi', cli_adapters.kimi_code_launch, 's29/cli/kimi-code-2.6.2', 'KIMI_API_KEY',
                  (cli_adapters.KIMI_API_HOST,), cli_adapters.KIMI_DEFAULT_MODEL, 'convert_kimi_code_trajectory'),
}
AGENTS = ('fake', *ROUTES)


# ------------------------------------------------------------- scored model table

@dataclass(frozen=True)
class ModelEntry:
    slug: str           # short name used in run names and reports
    display: str        # display name
    route: str          # key of ROUTES
    model: str          # the model id the route passes to its CLI


# The target models, all at reasoning effort "high".
# gpt-6.2-sol and gpt-6.2-astra: Codex, effort high; prices: codex_prices.
MODELS = {m.slug: m for m in (
    ModelEntry('gpt-6.2-sol', 'GPT 6.2 Sol', 'codex', 'gpt-6.2-sol'),
    ModelEntry('gpt-6.2-astra', 'GPT 6.2 Astra', 'codex', 'gpt-6.2-astra'),
    ModelEntry('gpt-6.1-sol', 'GPT 6.1 Sol', 'codex', 'gpt-6.1-sol'),
    ModelEntry('gpt-6-astra', 'GPT 6 Astra', 'codex', 'gpt-6-astra'),
    ModelEntry('gpt-5.6-sol', 'GPT 5.6 Sol', 'codex', 'gpt-5.6-sol'),
    ModelEntry('claude-opus-5.5', 'Claude Opus 5.5', 'claude', 'claude-opus-5-5'),
    ModelEntry('claude-fable-5.2', 'Claude Fable 5.2', 'claude', 'claude-fable-5-2'),
    ModelEntry('claude-fable-5.1', 'Claude Fable 5.1', 'claude', 'claude-fable-5-1'),
    ModelEntry('gemini-4-carbon', 'Gemini 4 Carbon', 'gemini', 'gemini-4-carbon'),
    ModelEntry('gemini-4-argon', 'Gemini 4 Argon', 'gemini', 'gemini-4-argon'),
    ModelEntry('gemini-3.8-flash', 'Gemini 3.8 Flash', 'gemini', 'gemini-3.8-flash'),
    ModelEntry('deepseek-v4.1-flash-1017', 'DeepSeek V4.1 Flash 1017', 'opencode',
               'fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash-1017'),
    ModelEntry('deepseek-v4.1-flash', 'DeepSeek V4.1 Flash', 'opencode',
               'fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash'),
    ModelEntry('kimi-k3', 'Kimi K3', 'opencode', 'fireworks-ai/accounts/fireworks/models/kimi-k3'),
    ModelEntry('kimi-k3.1-pro', 'Kimi K3.1 Pro', 'opencode', 'fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro'),
    ModelEntry('glm-5.3-flash', 'GLM 5.3 Flash', 'opencode', 'fireworks-ai/accounts/fireworks/models/glm-5p3-flash'),
    # The same models a second time, with Claude Code as the harness on
    # each vendor's own Anthropic-compatible API (cli_adapters.CLAUDE_VENDOR_ENDPOINTS); own score columns.
    # Kimi K3.1 Pro: on Fireworks' Anthropic-compatible API.
    ModelEntry('kimi-k3.1-pro-claude-code', 'Kimi K3.1 Pro (Claude Code)', 'claude',
               'accounts/fireworks/models/kimi-k3p1-pro'),
    # DeepSeek's own API serves the V4.1-Flash-1017 build as deepseek-flash (since 2026-10-17).
    ModelEntry('deepseek-v4.1-flash-1017-claude-code', 'DeepSeek V4.1 Flash 1017 (Claude Code)', 'claude',
               'deepseek-flash'),
    # Z.ai (Zhipu) own API. An account without balance answers HTTP 429 code 1113 (no balance / no
    # resource package).
    ModelEntry('glm-5.3-flash-claude-code', 'GLM 5.3 Flash (Claude Code)', 'claude', 'glm-5.3-flash'),
)}
DEFAULT_EFFORT = 'high'

# models of routes that are not in the scored table (MODELS stays the 14 scored models and
# the score script's list). Selectable with --model-slug like the scored ones.
EXTRA_MODELS = {m.slug: m for m in (
    ModelEntry('kimi-k3@kimi-code', 'Kimi K3 (Kimi Code CLI)', 'kimi', 'kimi-k3'),
    ModelEntry('kimi-k3.1-pro@kimi-code', 'Kimi K3.1 Pro (Kimi Code CLI)', 'kimi', 'kimi-k3.1-pro'),
    # Claude Code on Fireworks' Anthropic-compatible API (diagnostic; the scored Claude Code entries
    # use the vendors' own APIs). Endpoint, key entry and host per model id: cli_adapters.CLAUDE_VENDOR_ENDPOINTS.
    ModelEntry('glm-5.3-flash-claude-code-fireworks', 'GLM 5.3 Flash (Claude Code, Fireworks API)', 'claude',
               'accounts/fireworks/models/glm-5p3-flash'),
)}


def model_entry(slug: str) -> ModelEntry | None:
    """The scored or extra table entry of ``slug``."""
    return MODELS.get(slug) or EXTRA_MODELS.get(slug)

# Reasoning-effort levels each pinned CLI itself defines (read from the CLI, offline):
#   claude   2.1.322  `claude --help`: "--effort <level> ... (low, medium, high, xhigh, max)"; same for every model.
#   codex    0.167.1  `codex debug models` (bundled catalog) supported_reasoning_levels per model; the three
#                     listed models: low, medium, high, xhigh, max, ultra. "ultra" is left out: the CLI
#                     records it but sends another level (xhigh for gpt-6.1-sol/gpt-6-astra, max for
#                     gpt-5.6-sol; wire check, offline). Unlisted models: the levels every catalog model
#                     shares (low, medium, high, xhigh).
#                     gpt-6.2-sol and gpt-6.2-astra are NOT in the 0.167.1 catalog, so they get the
#                     unlisted-model levels (ROUTE_EFFORTS['codex']); wire check, offline: effort high is sent
#                     as reasoning.effort "high" for both.
#   gemini   0.68.0   the bundled @google/genai ThinkingLevel enum has only LOW and HIGH (docs show HIGH only);
#                     no medium/minimal/max.
#   opencode 1.19.5   `opencode models fireworks-ai --verbose` variants per model (kimi-k3p1-pro: from our
#                     registered metadata, OPENCODE_MODEL_METADATA). Unlisted models: high only.
ROUTE_EFFORTS = {
    'claude': ('low', 'medium', 'high', 'xhigh', 'max'),
    'codex': ('low', 'medium', 'high', 'xhigh'),
    'gemini': ('low', 'high'),
    'opencode': ('high',),
    # kimi 2.6.2: config [thinking].effort accepts low/medium/high/xhigh/max, sent only when it is in the
    # model's support_efforts (cli_adapters.KIMI_MODEL_METADATA: low, high, max; unverified for Moonshot).
    'kimi': ('low', 'high', 'max'),
}
_CODEX_CATALOG = ('low', 'medium', 'high', 'xhigh', 'max')
MODEL_EFFORTS = {
    'gpt-6.1-sol': _CODEX_CATALOG, 'gpt-6-astra': _CODEX_CATALOG, 'gpt-5.6-sol': _CODEX_CATALOG,
    'deepseek-v4.1-flash-1017': ('low', 'high', 'max'), 'deepseek-v4.1-flash': ('low', 'high', 'max'),
    'kimi-k3': ('low', 'medium', 'high', 'max'), 'kimi-k3.1-pro': ('low', 'medium', 'high', 'max'),
    'glm-5.3-flash': ('low', 'high', 'max'),
}
# Every level some route accepts (for help texts).
EFFORTS = tuple(dict.fromkeys(e for v in (*ROUTE_EFFORTS.values(), *MODEL_EFFORTS.values()) for e in v))


def supported_efforts(route: str, model: str) -> tuple:
    """Effort levels the route's pinned CLI defines for ``model`` (listed models: per model; Claude Code
    on a vendor endpoint: the levels verified for that endpoint)."""
    if route == 'claude' and model in cli_adapters.CLAUDE_VENDOR_ENDPOINTS:
        return cli_adapters.CLAUDE_VENDOR_ENDPOINTS[model].efforts
    listed = listed_model(route, model)
    if listed is not None and listed.slug in MODEL_EFFORTS:
        return MODEL_EFFORTS[listed.slug]
    return ROUTE_EFFORTS[route]


def check_effort(route: str, model: str, effort: str | None) -> None:
    """Refuse an effort the route's CLI does not define for this model (None: not passed)."""
    if effort is None:
        return
    ok = supported_efforts(route, model)
    if effort not in ok:
        raise ValueError(f'effort {effort!r} is not supported by the {route} CLI for model {model}; '
                         f'supported: {", ".join(ok)}')


def listed_model(route: str, model: str) -> ModelEntry | None:
    return next((m for m in (*MODELS.values(), *EXTRA_MODELS.values()) if m.route == route and m.model == model),
                None)


def select_model(agent: str | None, model: str | None, slug: str | None,
                 allow_unlisted: bool = False) -> tuple[str, str, ModelEntry | None]:
    """``(route, model id, table entry or None)`` for ``run``'s ``--agent/--model/--model-slug``.

    ``slug`` picks the route and model id (``agent`` must be that route or None; ``model``, when
    given, must be the slug's id). Without a slug the model is ``model`` or the route default and
    must be in :data:`MODELS` for that route unless ``allow_unlisted``."""
    if slug is not None:
        entry = model_entry(slug)
        if entry is None:
            raise ValueError(f'unknown --model-slug {slug!r}; one of {sorted([*MODELS, *EXTRA_MODELS])}')
        if agent is not None and agent != entry.route:
            raise ValueError(f'--model-slug {slug} belongs to route {entry.route}, not --agent {agent}')
        if model is not None and model != entry.model:
            raise ValueError(f'--model {model} does not match --model-slug {slug} ({entry.model})')
        return entry.route, entry.model, entry
    if agent is None:
        raise ValueError('--agent or --model-slug is required')
    if agent not in ROUTES:
        raise ValueError(f'unknown route {agent!r}')
    model = model or ROUTES[agent].default_model
    if not model:
        raise ValueError(f'--model or --model-slug is required for {agent}')
    entry = listed_model(agent, model)
    if entry is None and not allow_unlisted:
        raise ValueError(f'model {model!r} is not in the model table for route {agent} '
                         f'(use --allow-unlisted-model to run it anyway)')
    return agent, model, entry


class CredentialError(RuntimeError):
    pass


# The user's api_key.yaml has a second Gemini entry so that the two scored
# Gemini models do not share one key's rate limit: gemini-4-argon (and any other Gemini model) uses
# GEMINI_API_KEY, gemini-3.8-flash uses GEMINI_API_KEY_2. There is no fallback between the entries:
# a missing or empty GEMINI_API_KEY_2 is a CredentialError before any Pod exists. The CLI still gets
# the key in its own variable (GEMINI_API_KEY); the entry name is recorded in run.json (credential_source).
MODEL_KEY_ENTRIES = {('gemini', 'gemini-3.8-flash'): 'GEMINI_API_KEY_2'}

# The two Gemini entries belong to different Google projects,
# each with its own per-minute quota for gemini-3.8-flash. A launching process may
# therefore select the other entry for that model, so that two categories can run it at the same time
# without sharing one project's quota. Selection is explicit, per process, through this variable; only
# the two names below are accepted; unset or empty keeps MODEL_KEY_ENTRIES. The entry actually used is
# recorded in run.json (credential_source), as always. No fallback between entries.
FLASH_KEY_ENTRY_ENV = 'CAESRBENCH_AGENTPOD_GEMINI_FLASH_KEY_ENTRY'
FLASH_KEY_ENTRY_CHOICES = ('GEMINI_API_KEY_2', 'GEMINI_API_KEY')


def model_key_entry(name: str, model: str, default: str) -> str:
    """The api_key.yaml entry of ``(route, model)``: :data:`MODEL_KEY_ENTRIES`, else the route's entry;
    for gemini-3.8-flash an explicit ``$CAESRBENCH_AGENTPOD_GEMINI_FLASH_KEY_ENTRY`` (one of
    :data:`FLASH_KEY_ENTRY_CHOICES`) replaces it."""
    entry = MODEL_KEY_ENTRIES.get((name, model), default)
    if (name, model) == ('gemini', 'gemini-3.8-flash'):
        raw = (os.environ.get(FLASH_KEY_ENTRY_ENV) or '').strip()
        if raw:
            if raw not in FLASH_KEY_ENTRY_CHOICES:
                raise ValueError(f'{FLASH_KEY_ENTRY_ENV}={raw!r} is not one of {FLASH_KEY_ENTRY_CHOICES}')
            entry = raw
    return entry


def route_auth(name: str, model: str | None) -> tuple[str, str, tuple]:
    """``(model, api_key.yaml entry, allowed hosts)`` for a route; refuses hosts outside
    :data:`ALLOWED_HOSTS` (OpenCode: provider from ``provider/model``)."""
    r = ROUTES[name]
    model = model or r.default_model
    if not model:
        raise ValueError(f'--model is required for {name} (provider/model)')
    if r.key_entry is None:
        provider = model.partition('/')[0]
        if provider not in cli_adapters.OPENCODE_PROVIDERS:
            raise ValueError(f'OpenCode model must be <provider>/<model>, provider one of '
                             f'{sorted(cli_adapters.OPENCODE_PROVIDERS)}')
        entry, host = cli_adapters.OPENCODE_PROVIDERS[provider]
        hosts = (host,)
    elif name == 'claude' and model in cli_adapters.CLAUDE_VENDOR_ENDPOINTS:     # vendor endpoint
        ep = cli_adapters.CLAUDE_VENDOR_ENDPOINTS[model]
        entry, hosts = ep.key_entry, (ep.host,)
    else:
        entry, hosts = model_key_entry(name, model, r.key_entry), tuple(r.hosts)
    if not set(hosts) <= set(ALLOWED_HOSTS):
        raise ValueError(f'{name} with {model}: host {hosts} is not an allowed model API host')
    return model, entry, hosts


_FLAT_LINE = re.compile(r'([A-Za-z_][A-Za-z0-9_.-]*)[ \t]*:(?:[ \t]+(.*))?')


def parse_flat_yaml(text: str, path='credential file') -> dict:
    """Parser for a flat ``NAME: value`` file, used only when PyYAML is not installed. Accepts
    blank lines, ``#`` comment lines, plain values (an inline `` #`` comment is cut) and
    values in single or double quotes without escapes. Anything else (indentation, lists,
    block or multi-line values, escapes) is refused with the line number, never the content."""
    out: dict = {}
    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith('#') or line.strip() in ('---', '...'):
            continue
        m = _FLAT_LINE.fullmatch(line)
        if not m:
            raise CredentialError(f'{path} line {no}: not a flat "NAME: value" line (install PyYAML to read it)')
        name, value = m.group(1), (m.group(2) or '').strip()
        if value[:1] in ('"', "'"):
            q = value[0]
            end = value.find(q, 1)
            rest = value[end + 1:].strip() if end > 0 else 'x'
            if end < 0 or (rest and not rest.startswith('#')) or (q == '"' and '\\' in value[1:end]):
                raise CredentialError(f'{path} line {no}: unsupported quoting (install PyYAML to read it)')
            value = value[1:end]
        else:
            cut = value.find(' #')
            if cut >= 0:
                value = value[:cut].rstrip()
            if value[:1] in ('|', '>', '[', '{', '&', '*', '!', '%', '@', '`'):
                raise CredentialError(f'{path} line {no}: unsupported value form (install PyYAML to read it)')
        if name in out:
            raise CredentialError(f'{path} line {no}: entry {name} appears twice')
        out[name] = value
    return out


def read_api_key(path: Path, entry: str) -> str:
    """The value of ``entry`` in the YAML file; never echoed. No fallback to any other source."""
    try:
        text = Path(path).read_text()
    except OSError as exc:
        raise CredentialError(f'cannot read credential file {path} ({type(exc).__name__})') from None
    try:
        import yaml
    except ImportError:          # e.g. a host's system python3 has no PyYAML
        data = parse_flat_yaml(text, path)
    else:
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise CredentialError(f'cannot read credential file {path} ({type(exc).__name__})') from None
    value = data.get(entry) if isinstance(data, dict) else None
    if not isinstance(value, str) or not value.strip() or any(c in value for c in '\r\n\0'):
        raise CredentialError(f'entry {entry} missing or not a single-line string in {path}')
    return value.strip()


def _check_key(value, where: str) -> str:
    if not isinstance(value, str) or not value.strip() or any(c in value.strip() for c in '\r\n\0'):
        raise CredentialError(f'{where}: missing, empty or not a single-line key')
    return value.strip()


def key_from_env(name: str, environ=None) -> str:
    """The key in environment variable ``name`` (never echoed). The variable is removed from this
    process's environment (``os.environ``) once read, so that no child process (the Docker or
    kubectl client, the trajectory converter) inherits it."""
    env = os.environ if environ is None else environ
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name or ''):
        raise CredentialError(f'invalid environment variable name {name!r}')
    value = _check_key(env.get(name), f'environment variable {name}')
    env.pop(name, None)
    return value


def key_from_file(path: Path) -> str:
    """The key held by a file of its own (its whole content, one line; never echoed)."""
    try:
        text = Path(path).read_text()
    except (OSError, UnicodeDecodeError) as exc:
        raise CredentialError(f'cannot read key file {path} ({type(exc).__name__})') from None
    if len(text.strip().splitlines()) != 1:
        raise CredentialError(f'key file {path}: must hold exactly one non-empty line')
    return _check_key(text, f'key file {path}')


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


CONVERT = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
if sys.argv[6]:
    sys.path.append(sys.argv[6])
from caesrbench.agentpod import cli_adapters as ca
fn = getattr(ca, sys.argv[2])
t = fn(sys.argv[3], sys.argv[4], model=sys.argv[5])
print(json.dumps({'trajectory': t is not None, 'steps': len((t or {}).get('steps') or []),
                  'final_metrics': (t or {}).get('final_metrics')}, default=str))
'''


def convert_trajectory(agent: AgentSpec, run_dir: Path) -> dict:
    """Harbor's own converter (Harbor's interpreter) on ``agent_logs`` -> ``run_dir/trajectory.json``."""
    work = run_dir / 'trajectory_work'
    python, site = harbor_python()
    try:
        # -B: -I makes Python ignore PYTHONDONTWRITEBYTECODE, and this imports from the source tree.
        r = subprocess.run([str(python), '-I', '-B', '-c', CONVERT, str(REPO / 'src'), ROUTES[agent.name].converter,
                            str(run_dir / 'agent_logs'), str(work), agent.info['model'], str(site or '')],
                           capture_output=True, text=True, timeout=600)
    except OSError as exc:      # no usable interpreter on this host: record it, convert later elsewhere
        out = {'rc': None, 'error': f'{type(exc).__name__}: {exc}', 'python': str(python)}
        (run_dir / 'trajectory_convert.json').write_text(json.dumps(out, indent=2, default=str))
        return out
    out = {'rc': r.returncode, 'stderr': r.stderr[-1500:], 'python': str(python), 'site': str(site) if site else None}
    try:
        out.update(json.loads(r.stdout.strip().splitlines()[-1]))
    except (ValueError, IndexError):
        out['stdout'] = r.stdout[-500:]
    if (work / 'trajectory.json').is_file():
        shutil.move(str(work / 'trajectory.json'), run_dir / 'trajectory.json')
        trace.summarise(run_dir)                  # re-derive summary.json from the unified trajectory
    shutil.rmtree(work, ignore_errors=True)
    (run_dir / 'trajectory_convert.json').write_text(json.dumps(out, indent=2, default=str))
    return out


def real_agent_spec(name: str, *, credential_file: Path = CREDENTIAL_FILE, model: str | None = None,
                    bundle_dir: Path | None = None, effort: str | None = DEFAULT_EFFORT,
                    model_slug: str | None = None, api_key: str | None = None,
                    credential_source: str | None = None) -> AgentSpec:
    """AgentSpec of a real CLI route. Reads the key before any Pod exists. ``effort`` (a level of
    :func:`supported_efforts` for this route/model; None: not passed, CLI default) is passed the way the CLI takes it
    (``CliLaunch.effort_via``, recorded in ``run.json``). ``api_key`` (with ``credential_source``, e.g.
    ``environment variable X``): a key the caller already read (:func:`key_from_env`, :func:`key_from_file`)
    instead of the ``credential_file`` entry."""
    route = ROUTES[name]
    model, entry, hosts = route_auth(name, model)
    check_effort(name, model, effort)                 # before the key is read
    launch_check(name, model, effort)
    listed =model_entry(model_slug) if model_slug else listed_model(name, model)
    if listed is not None and (listed.route != name or listed.model != model):
        raise ValueError(f'model slug {model_slug} is {listed.route} {listed.model}, not {name} {model}')
    bundle = Path(bundle_dir or bundle_root() / route.bundle)
    manifest = json.loads((bundle / 'bundle.json').read_text())
    if manifest.get('name') != name:
        raise ValueError(f'{bundle}/bundle.json is not the {name} bundle')
    if api_key is None:
        api_key = read_api_key(credential_file, entry)
        credential_source = f'{credential_file} entry {entry}'
    else:
        api_key = _check_key(api_key, credential_source or 'api_key')
        credential_source = f'{credential_source or "caller"} (as {entry})'
    cli = f'{cli_adapters.CLI_ROOT}/{name}/{manifest["entry"]}'

    def configure(spec: AgentSpec, proxy_url: str, container_env: dict) -> None:
        # The CLI's bin directory goes in front of the task runtime's PATH.
        launch = route.launcher(api_key=api_key, proxy_url=proxy_url, instruction_path=INSTRUCTION_PATH,
                                model=model, path=container_env.get('PATH', cli_adapters.BASE_PATH),
                                reasoning_effort=effort)
        spec.argv, spec.env, spec.resume = launch.agent_argv, launch.agent_env, launch.resume
        spec.secret_env = tuple(launch.secret_env)
        spec.info.update(reasoning_effort=launch.effort, effort_via=launch.effort_via,
                         launch=launch_record(launch))

    spec = AgentSpec(
        name=name, argv=[], bundle_dir=bundle, allowed_hosts=list(hosts), configure=configure,
        bundle_manifest=bundle / 'bundle.json', version_argv=[cli, '--version'],
        resume_min_remaining=RESUME_MIN_REMAINING, after_session=convert_trajectory,
        info={'cli': name, 'cli_version': manifest.get('version'), 'model': model,
              'model_slug': listed.slug if listed else None,
              'model_display': listed.display if listed else None, 'model_listed': listed is not None,
              'requested': {'model': model, 'model_slug': model_slug, 'effort': effort},
              'reasoning_effort': effort, 'effort_via': None, 'bundle_dir': str(bundle),
              'bundle_json_sha256': _sha256(bundle / 'bundle.json'),
              'entry_sha256': manifest['files'][manifest['entry']]['sha256'],
              'credential_source': credential_source})
    limits = cli_adapters.claude_vendor_limits(model) if name == 'claude' else None
    if limits is not None:            # the window and output cap this run uses
        spec.info['vendor_context'] = limits
    # The secret exists before configure() runs: keep it scannable from the start.
    spec.env, spec.secret_env = {'_api_key': api_key}, ('_api_key',)
    return spec


LAUNCH_CHECK_PROXY = 'http://launch-check.invalid:3128'


def launch_check(name: str, model: str, effort: str | None) -> None:
    """The route launcher's own refusals before any container exists (they would otherwise come only
    when the session configures the CLI, after the proxy and agent containers were started): e.g. a
    Kimi Code model without :data:`cli_adapters.KIMI_MODEL_METADATA`, or an effort Harbor's Gemini
    rule refuses for that model, both reachable with ``--allow-unlisted-model``. The launcher runs once
    with a placeholder key and proxy; its result is discarded. Raises ``ValueError``."""
    ROUTES[name].launcher(api_key='launch-check-placeholder', proxy_url=LAUNCH_CHECK_PROXY,
                          instruction_path=INSTRUCTION_PATH, model=model, path=cli_adapters.BASE_PATH,
                          reasoning_effort=effort)


def launch_record(launch) -> dict:
    """The launch configuration for ``run.json``: argv and the non-secret environment (values of
    ``secret_env`` names are left out, only their names are kept)."""
    secret = set(launch.secret_env)
    return {'argv': list(launch.agent_argv),
            'env': {k: v for k, v in sorted(launch.agent_env.items()) if k not in secret},
            'secret_env_names': sorted(secret), 'key_delivery': 'exec stdin (environment), never argv'}


STUB = 'stub'                      # TEST ONLY route: stub_agent.py, no model
STUB_HOST = 'stub-model-api.invalid'   # its proxy allowlist: one name that never resolves
STUB_MODELS = tuple(f'stub-{m}' for m in stub_agent.MODES)


def build_stub_bundle(dest: Path) -> Path:
    """The stub CLI bundle (``bin/stub-agent`` and ``bundle.json``, the layout of a real CLI bundle) in
    ``dest``, made from this repository's ``stub_agent.py``. Nothing is downloaded."""
    from caesrbench.agentpod import cli_bundles
    dest = Path(dest)
    (dest / 'bin').mkdir(parents=True, exist_ok=True)
    entry = dest / 'bin' / 'stub-agent'
    shutil.copyfile(stub_agent.__file__, entry)
    os.chmod(entry, 0o755)
    data = entry.read_bytes()
    manifest = {'schema': cli_bundles.BUNDLE_SCHEMA, 'name': STUB, 'version': stub_agent.VERSION,
                'entry': 'bin/stub-agent', 'test_only': True,
                'sources': [{'kind': 'repository', 'path': 'stub_agent.py',
                             'sha256': hashlib.sha256(data).hexdigest()}],
                'files': {'bin/stub-agent': {'sha256': hashlib.sha256(data).hexdigest(), 'mode': '0o755',
                                             'size': len(data)}},
                'built_by': 'caesrbench.agentpod.routes.build_stub_bundle'}
    (dest / 'bundle.json').write_bytes(cli_bundles.manifest_bytes(manifest))
    return dest


def stub_launch(*, api_key: str, proxy_url: str, instruction_path: str, model: str,
                cli_dir: str = cli_adapters.CLI_ROOT + '/' + STUB, path: str = cli_adapters.BASE_PATH):
    """The stub's launch, built like a real CLI's (:class:`cli_adapters.CliLaunch`): instruction on
    stdin, key in the exec environment only (``STUB_API_KEY``), logs under ``/logs/agent``, resume."""
    cli_adapters._check_common(api_key, proxy_url, instruction_path, model)
    if model not in STUB_MODELS:
        raise ValueError(f'stub model must be one of {STUB_MODELS}')
    mode = model[len('stub-'):]
    cli = cli_dir + '/bin/stub-agent'
    argv = ['/bin/sh', '-c', cli_adapters._FROM_FILE, 'wb-cli', instruction_path, cli, 'run', '--mode', mode]

    def resume(exit_code=None, message=None):
        return ['/bin/sh', '-c', cli_adapters._FROM_TEXT, 'wb-cli', message or cli_adapters.RESUME_MESSAGE,
                cli, 'run', '--mode', mode, '--resume', 'session']
    env = cli_adapters._base_env(proxy_url=proxy_url, home=cli_adapters.HOME, path=cli_dir + '/bin:' + path,
                                 ca_bundle=None)
    env[stub_agent.KEY_ENV] = api_key
    return cli_adapters.CliLaunch(STUB, model, argv, env, resume, None, cli_adapters.LOGS_DIR,
                                  (stub_agent.KEY_ENV,), None, 'not applicable (stub, no model)')


def _stub_after_session(agent: AgentSpec, run_dir: Path) -> dict:
    data = stub_agent.stub_trajectory(Path(run_dir) / 'agent_logs', Path(run_dir) / 'trajectory.json',
                                      agent.info['model'])
    if data is not None:
        trace.summarise(run_dir)
    out = {'converter': 'stub_agent.stub_trajectory', 'trajectory': data is not None,
           'steps': len((data or {}).get('steps') or []), 'final_metrics': (data or {}).get('final_metrics')}
    (Path(run_dir) / 'trajectory_convert.json').write_text(json.dumps(out, indent=2, default=str))
    return out


def stub_agent_spec(run_dir: Path, *, model: str = 'stub-example', api_key: str | None = None,
                    credential_source: str | None = None) -> AgentSpec:
    """TEST ONLY: the stub CLI through the installed-agent interface of the real routes (bundle mounted
    read-only and verified in the container, ``--version`` as the agent user before the clock, launch
    with the instruction on stdin, a key in the exec environment that the evidence scan looks for,
    resume). Without ``api_key`` a random fake key is made (it never leaves this run)."""
    if model not in STUB_MODELS:
        raise ValueError(f'stub model must be one of {STUB_MODELS}')
    if api_key is None:
        api_key, credential_source = 'stub-fake-key-' + secrets.token_hex(16), 'generated fake key (stub)'
    api_key = _check_key(api_key, credential_source or 'api_key')
    bundle = build_stub_bundle(Path(run_dir) / 'bundle' / STUB)
    manifest = json.loads((bundle / 'bundle.json').read_text())
    cli = f'{cli_adapters.CLI_ROOT}/{STUB}/{manifest["entry"]}'

    def configure(spec: AgentSpec, proxy_url: str, container_env: dict) -> None:
        launch = stub_launch(api_key=api_key, proxy_url=proxy_url, instruction_path=INSTRUCTION_PATH, model=model,
                             path=container_env.get('PATH', cli_adapters.BASE_PATH))
        spec.argv, spec.env, spec.resume = launch.agent_argv, launch.agent_env, launch.resume
        spec.secret_env = tuple(launch.secret_env)
        spec.info.update(launch=launch_record(launch), effort_via=launch.effort_via)

    spec = AgentSpec(
        name=STUB, argv=[], bundle_dir=bundle, allowed_hosts=[STUB_HOST], configure=configure,
        bundle_manifest=bundle / 'bundle.json', version_argv=[cli, '--version'],
        resume_min_remaining=RESUME_MIN_REMAINING, after_session=_stub_after_session,
        info={'cli': STUB, 'cli_version': manifest['version'], 'model': model, 'model_slug': None,
              'model_display': 'stub agent (TEST ONLY, no model)', 'model_listed': False, 'test_only': True,
              'requested': {'model': model}, 'reasoning_effort': None, 'bundle_dir': str(bundle),
              'bundle_json_sha256': _sha256(bundle / 'bundle.json'),
              'entry_sha256': manifest['files'][manifest['entry']]['sha256'],
              'credential_source': credential_source})
    spec.env, spec.secret_env = {'_api_key': api_key}, ('_api_key',)
    return spec


FAKE_DIR = '/opt/caesrbench/cli/fake'


def fake_agent_spec(script: Path, run_dir: Path, extra_files=(), resume_script: Path | None = None) -> AgentSpec:
    """The model-free scripted agent; ``extra_files`` are copied next to it
    (``/opt/caesrbench/cli/fake/<name>``). ``resume_script``: a second script run
    whenever the session starts the CLI again; it gets the restart message with
    ``--resume-message`` and logs it. Without it the fake agent has no resume function (a CLI
    exit ends the session, ``early_exit_reason = no_resume``)."""
    bundle = Path(run_dir) / 'bundle' / 'fake'
    bundle.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(fake_agent.__file__, bundle / 'fake_agent.py')
    json.loads(Path(script).read_text())  # must be valid JSON
    shutil.copyfile(script, bundle / 'script.json')
    for f in extra_files:
        shutil.copyfile(f, bundle / Path(f).name)
    resume = None
    if resume_script is not None:
        json.loads(Path(resume_script).read_text())
        shutil.copyfile(resume_script, bundle / 'resume.json')

        def resume(exit_code=None, message=None):
            return ['python3', f'{FAKE_DIR}/fake_agent.py', f'{FAKE_DIR}/resume.json',
                    '--resume-message', message or cli_adapters.RESUME_MESSAGE]
    return AgentSpec(name='fake', bundle_dir=bundle, resume=resume,
                     argv=['python3', f'{FAKE_DIR}/fake_agent.py', f'{FAKE_DIR}/script.json'],
                     info={'cli': 'fake', 'resume_script': resume_script is not None})
