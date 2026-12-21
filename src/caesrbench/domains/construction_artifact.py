"""Bounded native D3 candidate packages; never opens Blender or executes submissions."""
import hashlib
import json
import stat
from pathlib import Path
from caesrbench.tasks.d3_construction.contract import read_json, validate_mapping

VERSION = 'd3-native-artifact-v2'
FILES = {'scene.blend', 'mapping.json', 'summary.md'}


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024**2), b''): result.update(chunk)
    return result.hexdigest()


def inspect_package(root, contract):
    return _inspect_package(root, contract, None)


def _inspect_package(root, contract, package_bytes):
    """Shared checks; only the explicitly selected aggregate ceiling varies."""
    root = Path(root)
    if root.is_symlink() or not root.is_dir(): raise ValueError('Package must be an ordinary directory')
    if {p.name for p in root.iterdir()} != FILES: raise ValueError('Package requires exactly scene.blend, mapping.json, summary.md')
    total = 0; records = {}
    for name in sorted(FILES):
        path = root / name
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size == 0:
            raise ValueError('Unsafe/empty package file: ' + name)
        total += info.st_size
        if total > (contract['limits']['package_bytes'] if package_bytes is None else package_bytes): raise ValueError('Package byte limit')
        if name != 'scene.blend' and info.st_size > 16 * 1024**2: raise ValueError('Metadata byte limit')
        records[name] = dict(bytes=info.st_size, sha256=digest(path))
    mapping = validate_mapping(read_json(root/'mapping.json'), contract)
    # Compressed .blend files have different magic; Blender is the authoritative
    # parser in the isolated worker. Extension/magic are not a security boundary.
    return dict(version=VERSION, task_id=contract['task_id'], files=records, bytes=total), mapping


def verify_receipt(root, contract, receipt):
    current, mapping = inspect_package(root, contract)
    if current != receipt: raise ValueError('Native submission changed after acceptance')
    return mapping


SEPARATE_RECEIPT_VERSION = 'harbor-d3-separated-inspection-v1'


def _receipt_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def inspect_package_separate(root, *, trusted, profile, policy_bytes, contract_bytes,
                             schedule_bytes, task_policy_bytes=None):
    """Explicit cap-only inspection; requires trusted pins and original science.

    No ValidatedSubmissionPolicy is accepted as authority. The caller selects an
    authenticated scientific runtime; original semantics are revalidated here.
    Nothing changes the original contract or grants worker/runtime admission.
    """
    from caesrbench.harbor.d3_submission_policy import validate_submission_policy
    policy = validate_submission_policy(policy_bytes, trusted=trusted, profile=profile,
        contract_bytes=contract_bytes, schedule_bytes=schedule_bytes,
        task_policy_bytes=task_policy_bytes)
    contract = json.loads(contract_bytes)
    receipt, mapping = _inspect_package(root, contract, policy.submission_bytes)
    binding = dict(schema=SEPARATE_RECEIPT_VERSION, task_id=trusted.task_id,
        profile_sha256=trusted.profile_sha256, source_release_sha256=trusted.source_release_sha256,
        source_public_inventory_sha256=trusted.source_public_inventory_sha256,
        science_contract_sha256=policy.science_contract_sha256,
        evaluation_schedule_sha256=policy.evaluation_schedule_sha256,
        submission_policy_sha256=policy.policy_sha256,
        native_receipt_sha256=_receipt_digest(receipt))
    return receipt, mapping, binding


def verify_receipt_separate(root, receipt, binding, **trusted_inputs):
    """Reinspect original bytes/policy; an outer binding never replaces checks."""
    current, mapping, expected = inspect_package_separate(root, **trusted_inputs)
    # Canonical JSON distinguishes bool/integer/float and rejects nonfinite data.
    if _receipt_digest(current) != _receipt_digest(receipt) or _receipt_digest(expected) != _receipt_digest(binding):
        raise ValueError('Separated native submission or binding changed after acceptance')
    return mapping
