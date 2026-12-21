"""Explicit resource revision routing; legacy descriptors retain their identity."""
from .schema import ContractError
from .tasks.d6_resources import REVISION
from .tasks.d4_case_config import VERSION as D4_REVISION


def resource_revision(profile):
    revision = profile.data.get('execution_resource_revision')
    if profile.data.get('topology', {}).get('schema') == D4_REVISION:
        if revision is not None or not profile.task_id.startswith('D4.'):
            raise ContractError('Cross-family resource revision')
        from .tasks.d4_case_config import case_profile
        from .registry import load_profiles
        if profile.sha256 != case_profile(load_profiles(revision='round2')[profile.task_id]).sha256:
            raise ContractError('Exact D4 two-chain profile required')
        return D4_REVISION
    if revision not in (None, REVISION) or revision == REVISION and not profile.task_id.startswith('D6.'):
        raise ContractError('Unknown or cross-family execution resource revision')
    return revision


def runtime_kind(legacy, revision):
    if revision not in (None, REVISION, D4_REVISION):
        raise ContractError('Unknown execution resource revision')
    return legacy if revision is None else legacy + ':' + revision


def runtime_revision(kind, legacy):
    if kind == legacy:
        return None
    for revision in (REVISION, D4_REVISION):
        if kind == runtime_kind(legacy, revision):
            return revision
    raise ContractError('Unknown resource-bound runtime kind')
