"""Necessary address-space floor for the unchanged original D1 acceptance parser.

This rejects declarations that cannot even allocate the original limit+1 read.
It is not a sufficient memory estimate for a legal document or JSON expansion.
"""
from .pipeline import ControlLimits
from .schema import ContractError, TaskBinding, TaskProfile

D1_TASKS = ('D1.1', 'D1.2', 'D1.3', 'D1.4', 'D1.5')


def require_d1_parser_capacity(binding, profile, controls):
    from .registry import load_profiles
    if (type(binding) is not TaskBinding or type(profile) is not TaskProfile
            or type(controls) is not ControlLimits or binding.task_id not in D1_TASKS
            or profile.task_id != binding.task_id
            or profile.sha256 != load_profiles(revision='round2')[binding.task_id].sha256
            or binding.profile_sha256 != profile.sha256):
        raise ContractError('Exact original D1 profile and typed controller controls required')
    limit = profile.data['limits']['submission_bytes']
    address_space = controls.controller_memory_mib * 1024**2
    if address_space <= limit:
        raise ContractError(
            'D1 controller address space cannot hold the original submission_bytes+1 parser read; '
            'declare adequate controller memory before acceptance (the generic default is16GiB). '
            'Exceeding this necessary floor does not prove maximum JSON capacity.')
    return dict(original_submission_bytes=limit, original_read_request_bytes=limit+1,
        declared_controller_address_space_bytes=address_space, necessary_floor_only=True,
        maximum_legal_document_capacity_proven=False)
