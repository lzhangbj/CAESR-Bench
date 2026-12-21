"""Private native CLI API-key authentication, without account fallback.

Construction/identity never read credentials. Only an authorized native run
loads the explicit owner-only YAML into its trusted child environment or RPC.
"""
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit

from .schema import ContractError


def credential_path(value=None):
    value = value if value is not None else os.environ.get('CAESRBENCH_API_KEY_FILE')
    if value is None:
        return None
    if not isinstance(value, (str, Path)) or not str(value):
        raise ContractError('Explicit API-key YAML path required')
    return Path(value).absolute()


def provider_credentials(path, provider, *, key_name=None):
    from caesrbench.agents.credentials import load_api_keys
    if path is None:
        raise ContractError('Set credential_file or CAESRBENCH_API_KEY_FILE to the user API-key YAML')
    if provider not in ('openai', 'anthropic'):
        raise ContractError('Explicit supported native API provider required')
    name = key_name or provider.upper()+'_API_KEY'
    if type(name) is not str or not re.fullmatch(r'[A-Z][A-Z0-9_]*', name):
        raise ContractError('Explicit API-key entry name required')
    try:
        values = load_api_keys(path)
        key = values[name]
    except (ValueError, KeyError):
        raise ContractError('Native API-key YAML is unavailable or its selected entry is missing') from None
    endpoint = values.get(provider.upper()+'_BASE_URL')
    if endpoint is not None:
        try:
            url = urlsplit(endpoint)
            if (url.scheme not in ('https', 'http') or not url.hostname or url.username or url.password
                    or url.query or url.fragment or any(c.isspace() for c in endpoint)):
                raise ValueError()
            if url.scheme == 'http' and url.hostname not in ('localhost', '127.0.0.1', '::1'):
                raise ValueError()
            url.port
        except ValueError:
            raise ContractError('Native API endpoint must be an explicit HTTPS base URL without embedded credentials') from None
    return key, endpoint


def scoped_environment(run_root, provider, *, parent=None):
    """Create fresh private CLI state; never inherit credentials or API routes."""
    if provider not in ('openai', 'anthropic'):
        raise ContractError('Unsupported native CLI API provider')
    original = os.environ if parent is None else parent
    root = Path(run_root).absolute()
    if root == Path('/') or root.resolve() != root or any(p.is_symlink() for p in (root, *root.parents)):
        raise ContractError('Native API authentication requires a canonical controller run directory')
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = root.stat()
    if info.st_uid != os.getuid() or not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o022:
        raise ContractError('Native API controller run directory must be privately owned')
    state = root/'cli-state'
    state.mkdir(mode=0o700, exist_ok=False)
    env = {k: original[k] for k in ('PATH','HOME','LANG','LC_ALL','SSL_CERT_FILE','SSL_CERT_DIR') if k in original}
    directories = dict(XDG_CONFIG_HOME='config', XDG_CACHE_HOME='cache', XDG_DATA_HOME='data',
                       XDG_STATE_HOME='state', TMPDIR='tmp')
    if provider == 'openai':
        directories['CODEX_HOME'] = 'codex'
    elif provider == 'anthropic':
        directories.update(CLAUDE_CONFIG_DIR='claude', CLAUDE_CODE_TMPDIR='tmp',
                           CLAUDE_CODE_DEBUG_LOGS_DIR='debug', CLAUDE_CODE_PLUGIN_CACHE_DIR='plugins')
        env.update(DISABLE_AUTOUPDATER='1', DISABLE_UPDATES='1', DISABLE_TELEMETRY='1',
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1', ENABLE_CLAUDEAI_MCP_SERVERS='false',
                   ENABLE_TOOL_SEARCH='false')
    for variable, name in directories.items():
        target = state/name
        target.mkdir(mode=0o700, exist_ok=True)
        env[variable] = str(target)
    return env


def claude_environment(run_root, path, *, parent=None):
    key, endpoint = provider_credentials(path, 'anthropic')
    env = scoped_environment(run_root, 'anthropic', parent=parent)
    env['ANTHROPIC_API_KEY'] = key
    if endpoint is not None:
        env['ANTHROPIC_BASE_URL'] = endpoint
    return env, dict(state_root=str(Path(run_root).absolute()/'cli-state'),
        authentication='explicit_api_key_yaml', credential_file=str(path), credential_entry='ANTHROPIC_API_KEY',
        credential_copied_to_disk=False, refresh_enabled=False, home_modified=False,
        outside_write_audit_qualified=False)
