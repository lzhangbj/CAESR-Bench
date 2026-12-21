"""Trusted D9 visibility boundary. Internal scores never depend on these switches."""
from dataclasses import asdict, dataclass
import re
from .scoring_disclosure import PRIVATE_FIELDS, checkpoint_states


@dataclass(frozen=True)
class FeedbackConfig:
    task_success: bool = True
    task_progress: bool = False
    task_failure_details: bool = False
    allow_rewind: bool = True

    @classmethod
    def parse(cls, value=None):
        value = {} if value is None else dict(value)
        if set(value) - set(cls.__dataclass_fields__) or any(type(v) is not bool for v in value.values()):
            raise ValueError('Feedback requires four named boolean switches')
        return cls(**value)

    def to_dict(self):
        return asdict(self)


# These are execution/interface outcomes, not task-specific failure predicates.
EXECUTION_REASONS = {None, 'reset', 'finish', 'policy_stop', 'end_episode', 'stopped', 'max_steps',
    'horizon', 'stage_timeout', 'development_deadline', 'user_stop', 'policy_fault',
    'agent_fault', 'protocol_fault', 'resource_limit', 'policy_timeout',
    'invalid', 'simulator_failure', 'infrastructure_error', 'transport_error', 'world_terminal'}
RESULT_FIELDS = {'episode_id', 'tick', 'time_s', 'task_id', 'profile', 'mode', 'case',
    'valid', 'content_version', 'physics_revision', 'control_ticks', 'terminated', 'can_continue', 'requested_actions', 'executed_actions'}


def reason(value, config):
    if value == 'success' and config.task_success:return value
    if value is None or isinstance(value,str) and value in EXECUTION_REASONS:return value
    # Runtime reason fields are identifiers, never interpolated measurements.
    if config.task_failure_details and isinstance(value,str) and re.fullmatch(r'[a-z][a-z0-9_]{0,127}',value):return value
    return 'task_ended'


def failure_description(value, config):
    """Only adapter-declared rule text and object labels, no measured quantities.

    `rule` must come from the task's public static rule table, never runtime
    formatting. All numeric event data and arbitrary nested diagnostics are dropped.
    """
    if value is None:return None
    if isinstance(value,str):return reason(value,config)
    if not isinstance(value,dict):return None
    out={}
    for key in ('code','reason'):
        if key in value:out[key]=reason(value[key],config)
    if isinstance(value.get('rule'),str):out['rule']=value['rule']
    affected=value.get('affected')
    if isinstance(affected,str):out['affected']=affected
    elif isinstance(affected,list) and all(isinstance(x,str) for x in affected):out['affected']=list(affected)
    return out



def feedback(value, config):
    """Whitelist structured task feedback; unknown/private diagnostics fail closed."""
    out = {k: value[k] for k in ('terminated', 'can_continue') if k in value}
    if 'termination_reason' in value:
        out['termination_reason'] = reason(value['termination_reason'], config)
    if config.task_success and 'success' in value:
        out['success'] = value['success']
    if config.task_progress:
        if isinstance(value.get('subgoals'), dict):
            out['subgoals'] = checkpoint_states(value['subgoals'])
    if config.task_failure_details:
        for key in ('failure', 'task_failure', 'branch_valid'):
            if key in value:
                out[key] = value[key] if key=='branch_valid' else failure_description(value[key],config)
        if config.task_progress:
            for key in ('reasons', 'details'):
                if key in value:
                    out[key] = ([reason(x,config) for x in value[key]] if key=='reasons' else
                                {name:v for name,v in value[key].items() if type(v) is bool})
    return out


def result(value, config):
    out = {k: value[k] for k in RESULT_FIELDS if k in value}
    out.update(feedback(value, config))
    for key in ('stop_reason', 'run_stop_reason'):
        if key in value:
            out[key] = reason(value[key], config)
    return out


def visible(value, config=None):
    """Filter protocol envelopes before writing to ANY untrusted mailbox/file.

    Sensor and camera payloads pass through unchanged. Task results and feedback
    are allowlisted, so nested diagnostics/aliases cannot reintroduce total scores.
    """
    config = config if isinstance(config, FeedbackConfig) else FeedbackConfig.parse(config)
    if not isinstance(value, dict):
        return value
    out = {}
    for key, item in value.items():
        if key == 'error' and isinstance(item,dict) and item.get('code') in ('simulator_failure','infrastructure_error','transport_error'):
            out[key]={'code':item['code'],'message':'Simulator or transport failure; run invalid. Full diagnostics are maintainer-only.'}
        elif key == 'feedback':
            out[key] = feedback(item, config)
        elif key in ('terminal', 'previous_terminal', 'result') and isinstance(item, dict):
            out[key] = result(item, config)
        elif key == 'observations':
            out[key] = [visible(x, config) for x in item]
        elif key == 'observation':
            out[key] = visible(item, config)
        elif key in ('stop_reason', 'termination_reason', 'run_stop_reason'):
            out[key] = reason(item, config)
        elif key in PRIVATE_FIELDS or key in ('diagnostics', 'private_diagnostics'):
            continue
        elif key == 'subgoals':
            if config.task_progress and isinstance(item, dict):out[key] = checkpoint_states(item)
        else:
            out[key] = item
    return out
