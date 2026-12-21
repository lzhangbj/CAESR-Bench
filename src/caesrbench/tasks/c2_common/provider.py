"""Explicit account routing for all C2 native and shared launchers.

Factory construction is not model access verification. Provider response metadata
must confirm the requested identity during a real diagnostic.
"""
from caesrbench.tasks.d4_1_rigid_collision.session import (
    create_agent as _create_agent, provider_configuration, provider_preflight)


def create_agent(output, settings=None, *, allow_live=False):
    if not allow_live:
        raise ValueError('Live C2 provider requires explicit allow_live')
    agent, route = _create_agent(output, provider_configuration(settings))
    from .agent_tools import TOOLS, compile_action
    agent.tools, agent.action_compiler = TOOLS, compile_action
    if hasattr(agent.model, 'output_schema'):
        import copy
        agent.model.output_schema = copy.deepcopy(agent.model.output_schema)
        agent.model.output_schema['properties']['tool']['enum'] = [t['name'] for t in TOOLS]
    elif route['backend'] in ('claude', 'claude-local'):
        import json
        from caesrbench.agents.providers.claude_account import SCHEMA
        import copy
        schema = copy.deepcopy(SCHEMA)
        schema['properties']['tool']['enum'] = [t['name'] for t in TOOLS]
        schema['properties']['arguments']['anyOf'] = [t['parameters'] for t in TOOLS]
        agent.model.argv[agent.model.argv.index('--json-schema')+1] = json.dumps(schema)
    route = dict(route, identity_verified=False,
                 identity_verification='pending actual provider response')
    return agent, route


def create_model(output, *, provider='claude-local', model='claude-opus-5-5',
                 effort='high', allow_live=False, credential_file=None, tool_schema=None):
    agent, route = create_agent(output, dict(provider=provider, model=model,
        effort=effort, credential_file=credential_file), allow_live=allow_live)
    from copy import deepcopy
    # Native task loops inherit adapter settings, never task-specific token caps.
    agent.model.default_settings = deepcopy(getattr(agent, 'settings', {}))
    if tool_schema is not None:
        import copy, json
        if provider == 'codex':
            schema = copy.deepcopy(tool_schema)
            schema['properties'].pop('arguments', None)
            schema['properties']['arguments_json'] = {'type':'string'}
            schema['required'] = ['tool','arguments_json','summary']
            agent.model.output_schema = schema
        elif provider in ('claude','claude-local'):
            argv = agent.model.argv
            argv[argv.index('--json-schema') + 1] = json.dumps(tool_schema)
        elif provider in ('gemini', 'fireworks'):
            # Hosted adapters use the explicit native tools supplied on each request.
            # The JSON action envelope is specific to account CLI adapters.
            pass
        else:
            raise ValueError('Custom C2 tool schema unsupported for requested provider')
    return agent.model, route


def resolve_launch_settings(diagnostic_seconds, provider=None, model=None, effort=None):
    """Formal roster is chosen explicitly at launch, never inherited from diagnostics."""
    values=dict(provider=provider,model=model,effort=effort)
    if diagnostic_seconds is None and any(not isinstance(v,str) or not v.strip() for v in values.values()):
        raise ValueError('Formal launch requires explicit provider, model and effort')
    if diagnostic_seconds is not None and (type(diagnostic_seconds) is not int or not 1<=diagnostic_seconds<=900):
        raise ValueError('Diagnostic duration must be 1..900 seconds')
    defaults=dict(provider='claude-local',model='claude-opus-5-5',effort='high')
    return {k:defaults[k] if v is None else v for k,v in values.items()}
