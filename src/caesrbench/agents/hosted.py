"""Task-independent hosted-model construction. No endpoint/model fallback."""
from dataclasses import replace
import hashlib
from pathlib import Path
from caesrbench.agents.credentials import load_api_key
from caesrbench.agents.providers import CODECS, ChatCompletionsCodec
from caesrbench.agents.registry import load_registry
from caesrbench.agents.transport import HostedModel, HTTPSJSONTransport, ProviderError


HOSTED_KEYS = {
    ('fireworks', 'deepseek-v4.1-flash-1017'): 'fireworks-deepseek-v4.1-flash',
    ('gemini', 'gemini-4-argon'): 'gemini-3.8-flash',
    ('fireworks', 'deepseek-v4.1-flash'): 'fireworks-deepseek-v4.1-flash',
    ('fireworks', 'glm-5.3-flash'): 'fireworks-glm-5.3-flash',
    ('fireworks', 'kimi-k3'): 'fireworks-kimi-k3',
    ('gemini', 'gemini-3.8-flash'): 'gemini-3.8-flash',
}


class FireworksToolCodec(ChatCompletionsCodec):
    """The controlled loop requires an action, as do the account JSON adapters."""
    def build(self, model, messages, tools, settings):
        body=super().build(model,messages,tools,settings)
        if tools:
            body['tool_choice']='required'
        return body


def hosted_settings(provider, model, effort, max_output_tokens=65536):
    if (provider, model) not in HOSTED_KEYS:
        raise ValueError('unsupported hosted provider/model pair')
    # Only expose settings deliberately supported by this integration; do not
    # silently map unsupported levels to a provider default.
    levels = ('low', 'high') if model == 'kimi-k3' else ('low', 'medium', 'high')
    if effort not in levels:
        raise ValueError('unsupported thinking effort for selected hosted model')
    return {'max_output_tokens': max_output_tokens,
            'reasoning': {'thinkingLevel' if provider == 'gemini' else 'effort': effort}}


class DeadlineRequestTransport(HTTPSJSONTransport):
    async def post(self, url, headers, payload, timeout):
        return await super().post(url, headers, payload, min(timeout, 600.0))


class ExactHostedModel(HostedModel):
    async def generate(self, request):
        result = await super().generate(request)
        if result.get('model_identity_match') is not True:
            raise ProviderError('native_model_identity_mismatch')
        return result


ROSTER_REGISTRY_SHA256 = '0bbdc2a5999ab23a39bdefbcc55f8fd7e5f33505454827406d0898da1233f329'


def hosted_config(provider, model):
    registry_path = Path(__file__).parents[1] / 'configs' / 'agents.json'
    if hashlib.sha256(registry_path.read_bytes()).hexdigest() != ROSTER_REGISTRY_SHA256:
        raise ValueError('Hosted roster registry changed; qualify a new provider revision')
    config = load_registry()[HOSTED_KEYS[provider, model]].require_ready()
    exact = {('fireworks', 'deepseek-v4.1-flash-1017'): 'accounts/fireworks/models/deepseek-v4p1-flash-1017',
             ('gemini', 'gemini-4-argon'): 'gemini-4-argon'}
    return replace(config, model_id=exact[provider, model]) if (provider, model) in exact else config


def create_hosted_model(provider, model, effort, credential_file, *, allow_live=False,
                        max_requests=None, max_output_tokens=65536, diagnostics_path=None):
    settings = hosted_settings(provider, model, effort, max_output_tokens)
    config = hosted_config(provider, model)
    credential = load_api_key(credential_file, config.credential_env)
    transport = DeadlineRequestTransport(allow_live=allow_live, max_requests=max_requests,
                                  max_request_bytes=None, max_response_bytes=8*1024*1024,
                                  stream_chat=(provider=='fireworks' and model=='kimi-k3'),
                                  diagnostics_path=diagnostics_path)
    codec=FireworksToolCodec() if provider=='fireworks' else CODECS[config.family]()
    return ExactHostedModel(config, codec, transport, credential=credential), settings
