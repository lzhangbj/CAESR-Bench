"""Exact mode-selected completion guidance for the existing native harnesses."""
from __future__ import annotations

from copy import deepcopy

from .schema import ContractError

ONLINE_SUBMIT = ('Finish the current live episode and stop its writers. No submission '
                 'artifact is accepted; prose does not finish the episode.')
PROGRAM_SUBMIT = ('Stop writers, validate and freeze /work/submission within the original '
                  'deadline. A rejected freeze ends this run; prose is not submission.')
ONLINE_GUIDANCE = ('Work on the live task through the isolated guest and its public SDK. '
    'Read /public/TASK.md and the public interface first. Use only public evidence. '
    'The submit tool means finish this live episode; no submission artifact or packaging '
    'is required. Prose does not finish the episode. Keep agent-authored working notes '
    'in /work/memory and use compact_context with your own summary when needed. '
    'Compaction, retries and time queries never extend the fixed deadline. '
    'No background model calls or other agents.')


def mode_for(controller):
    """An arbitrary controller flag cannot change the model's tool contract."""
    if getattr(controller, 'c3_mode', None) is None:
        return None
    from .c3_agent_controller import C3AgentController
    if type(controller) is not C3AgentController:
        raise ContractError('Only the exact C3 agent controller selects completion semantics')
    controller.verify_scope()
    return controller.c3_mode


def native_tools(controller=None, *, mode=None):
    from .development_run import TOOLS
    if controller is not None:
        if mode is not None:raise ContractError('Tool mode must come from the owned controller')
        mode=mode_for(controller)
    if mode not in (None, 'online', 'development'):
        raise ContractError('Exact C3 development or online tool mode required')
    result=deepcopy(list(TOOLS))
    if mode is not None:
        result[-1]['description']=ONLINE_SUBMIT if mode=='online' else PROGRAM_SUBMIT
    return result


def hosted_tools(controller):
    from caesrbench.agents.common_tools import TOOLS
    return hosted_tools_for_mode(mode_for(controller))


def hosted_tools_for_mode(mode):
    from caesrbench.agents.common_tools import TOOLS
    if mode not in (None,'online','development'):raise ContractError('Exact C3 tool mode required')
    result=deepcopy([row for row in TOOLS if row['name']!='public_check'])
    if mode is not None:
        for row in result:
            if row['name']=='submit':row['description']=ONLINE_SUBMIT if mode=='online' else PROGRAM_SUBMIT
    return result
