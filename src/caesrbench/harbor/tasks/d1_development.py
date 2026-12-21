"""Exact generic dependencies permitted in D1 development, never target evidence."""
from ..schema import ContractError

SMPLX_PREFIX = 'release/source/private_data/d1_dependencies/smplx/'
SMPLX_FILES = {
    **{f'models/SMPLX_{gender}.npz': f'stage/models/SMPLX_{gender}.npz'
       for gender in ('NEUTRAL', 'FEMALE', 'MALE')},
    'manifest.json': 'stage/model-licenses/manifest.json',
    'model_license.txt': 'stage/model-licenses/model_license.txt',
    'reference/smplx-0.1.28-LICENSE':
        'stage/model-licenses/reference/smplx-0.1.28-LICENSE',
}


def dependency_map(binding):
    """Map six explicitly bound generic files to read-only guest-relative paths.

    The reference/ member is the implementation license, not a body fit.
    No directory prefix, archive, scorer or other reference is publishable.
    Hashes remain the original binding identities, not live installation bytes.
    """
    if binding.task_id != 'D1.4':
        return {}
    selected = binding.stage_files('development')
    if selected['private'] or selected['metadata']:
        raise ContractError('D1 development must not expose private evidence')
    files = {f.path: f for f in selected['runtime']}
    if set(files) != {SMPLX_PREFIX + name for name in SMPLX_FILES}:
        raise ContractError('D1.4 development requires the exact generic SMPL-X files and licenses')
    return {target: dict(path=SMPLX_PREFIX + name,
                         sha256=files[SMPLX_PREFIX + name].sha256, mode=0o444)
            for name, target in SMPLX_FILES.items()}
