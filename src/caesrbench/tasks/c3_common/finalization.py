"""Finalization guidance from the current task contract, without a second roster."""
from .wave1_profiles import TASK_PROFILES, task_module, mode


def guidance(task_id, *, seconds=6000):
    profile = TASK_PROFILES[task_id]
    module = task_module(profile)
    text = getattr(module, 'FINALIZATION_GUIDANCE', None)
    if text is None and mode(profile) == 'online':
        from importlib import import_module
        text = import_module(module.__package__ + '.instructions').FINALIZATION_GUIDANCE
    if text is None:
        if mode(profile) == 'policy':
            text = 'Read TASK/EVALUATION. Explicit submit freezes the reusable policy for the declared evaluation cases.'
        else:
            raise ValueError('Missing finalization contract: ' + task_id)
    return text + f' Fixed {seconds:,}-second active budget; get_time() does not advance physics.'
