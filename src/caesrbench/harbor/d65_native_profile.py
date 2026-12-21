"""D6.5 original resources and the explicit reviewed 24-GiB diagnostic runtime."""
from .registry import load_profiles
from .schema import ContractError, TaskProfile
from .tasks.d6 import audit_profile

REVISION = 'harbor-d65-native-diagnostic-v1'


def diagnostic_profile(*, revision=None):
    from .tasks.d6_resources import REVISION
    if revision not in (None, REVISION):raise ContractError('Unknown CPU execution resource revision')
    if revision is not None:
        from .tasks.d6_resources import selected_profile as revised
        return revised('D6.5')
    original = load_profiles(revision='round2')['D6.5']
    value = original.data
    for stage in value['stages']:
        if stage['stage_id'] == 'execution':
            stage['resources']['runtime_mib'] = 24576
    value['diagnostic_revision'] = REVISION
    value['diagnostic_parent_sha256'] = original.sha256
    profile = TaskProfile.from_dict(value)
    if audit_profile(profile)['errors']:
        raise ContractError('D65 original resource/clock contract changed')
    return profile
