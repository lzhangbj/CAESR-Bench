"""Explicit roster metadata. Registration is not a live-access certificate."""

from dataclasses import dataclass, asdict
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


@dataclass(frozen=True)
class AgentConfig:
    key: str
    display_name: str
    provider: str
    family: str
    endpoint: str | None
    credential_env: str
    model_id: str | None
    native_images: bool | None
    status: str
    source_urls: tuple[str, ...]
    priority: str = 'core'
    notes: str = ''

    def __post_init__(self):
        if not re.fullmatch(r'[a-z0-9][a-z0-9_.-]*', self.key):
            raise ValueError('invalid registry key')
        if self.family not in {'responses', 'anthropic', 'gemini', 'chat_completions'}:
            raise ValueError('unsupported protocol family')
        if not re.fullmatch(r'[A-Z][A-Z0-9_]*', self.credential_env):
            raise ValueError('credential_env must be a variable name, never a secret')
        if self.endpoint is not None:
            url = urlsplit(self.endpoint)
            if (url.scheme != 'https' or not url.hostname or url.username or url.password
                    or url.query or url.fragment or any(c.isspace() for c in self.endpoint)):
                raise ValueError('endpoint must be an HTTPS URL without credentials/query')
            if '{' in self.endpoint or '}' in self.endpoint:
                if self.family != 'gemini' or self.endpoint.count('{model}') != 1:
                    raise ValueError('only Gemini model template is supported')
                if any(c in self.endpoint.replace('{model}', '') for c in '{}'):
                    raise ValueError('invalid endpoint template')
        if self.model_id is not None and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./:-]*', self.model_id):
            raise ValueError('invalid model ID')
        if self.native_images is not None and type(self.native_images) is not bool:
            raise ValueError('native_images must be boolean or null')
        if self.status not in {'access_unverified', 'unresolved'}:
            raise ValueError('registry does not assert live qualification')
        if self.status == 'access_unverified' and (not self.model_id or not self.endpoint):
            raise ValueError('unresolved endpoint/model must be marked unresolved')
        if not self.source_urls or any(not s.startswith('https://') for s in self.source_urls):
            raise ValueError('official source URLs required')
        if self.priority not in {'core', 'extended'}:
            raise ValueError('invalid priority')
        object.__setattr__(self, 'source_urls', tuple(self.source_urls))

    def require_ready(self):
        """Resolve configuration only; caller must opt into paid, access-unverified use."""
        if self.status == 'unresolved' or self.model_id is None or self.endpoint is None:
            raise ValueError(f'{self.key}: endpoint/model unresolved; no fallback permitted')
        return self

    def to_dict(self):
        return asdict(self)


def load_registry(path=None) -> dict[str, AgentConfig]:
    path = Path(path) if path else Path(__file__).parents[1] / 'configs' / 'agents.json'
    payload = json.loads(path.read_text())
    if payload.get('schema_version') != 1 or not isinstance(payload.get('agents'), list):
        raise ValueError('unsupported registry schema')
    result = {}
    for row in payload['agents']:
        config = AgentConfig(**row)
        if config.key in result:
            raise ValueError('duplicate registry key')
        result[config.key] = config
    return result
