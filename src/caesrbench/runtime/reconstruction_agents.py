"""Explicit model adapter selection for current reconstruction sessions."""
import json
from pathlib import Path

from caesrbench.agents.controlled import ControlledAgent

from caesrbench.agents.hosted import create_hosted_model

from caesrbench.agents.providers.codex_account import CodexAccountModel, credentials

from caesrbench.agents.providers.claude_account import ClaudeAccountModel

from caesrbench.agents.providers.claude_account_state import scoped_environment

MODELS = {
    'gpt-6.1-sol': 'codex', 'gpt-6-astra': 'codex', 'gpt-5.6-sol': 'codex',
    'claude-opus-5-5': 'claude', 'claude-opus-5': 'claude', 'claude-fable-5-1': 'claude',
    'kimi-k3': 'fireworks', 'glm-5.3-flash': 'fireworks',
    'deepseek-v4.1-flash': 'fireworks', 'gemini-3.8-flash': 'gemini',
}

def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(data, indent=2, allow_nan=False, default=str)+'\n')
    temporary.replace(path)

def create_agent(root, model, api_key_file, validity):
    provider = MODELS[model]
    if provider in ('fireworks', 'gemini'):
        native, settings = create_hosted_model(provider, model, 'high', api_key_file,
            allow_live=True, diagnostics_path=root/'provider/transport-events.jsonl')
        disclosure = dict(endpoint=native.config.endpoint, model_id=native.config.model_id,
                          settings=settings, stream_chat=native.transport.stream_chat)
    else:
        if provider == 'codex':
            credentials(min_valid_seconds=validity)
            cls = CodexAccountModel
        else:
            environment, _ = scoped_environment(root/'auth-preflight', min_valid_seconds=validity)
            del environment
            cls = ClaudeAccountModel
        native = cls(root/'provider', root/'unused-testing-ledger.json', allow_live=True,
            model=model, effort='high', max_requests=None, call_seconds=None, account_seconds=None)
        settings = {}
        disclosure = dict(authentication='existing_saved_account', refresh_enabled=False)
    disclosure.update(provider=provider, model=model, effort='high', max_requests=None,
                      provider_call_seconds=None, account_testing_seconds=None)
    write(root/'provider-settings.json', disclosure)
    return native, ControlledAgent(native, max_requests=None, max_context_bytes=None,
        max_retries=None, settings=settings, explicit_submission=True)
