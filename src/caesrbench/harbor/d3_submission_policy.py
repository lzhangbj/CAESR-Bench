"""Isolated cap/science separation validators; no I/O, admission or worker wiring.

TrustedSource is a controller-supplied pin set, NOT a candidate attestation.
Callers must obtain it from their already authenticated source/profile inventory.
Matching metadata proves only those bytes/relationships, never reference payload
verification, runtime qualification, or permission to launch a task.

Science validators are imported from the selected caesrbench task runtime. The
caller must isolate and authenticate that runtime; D3.2 component contracts are
not interchangeable with the main-tree c1_scoring implementation. This module
does not select a runtime from candidate paths, patch imports, or bypass errors.
"""
from dataclasses import dataclass
import hashlib
import json
import math
import re

from .schema import ContractError, TaskProfile

POLICY_SCHEMA = 'harbor-d3-submission-policy-v1'
ORIGIN_SCHEMA = 'harbor-d3-reference-origin-v1'
SUBMISSION_BYTES = 512 * 1024**2
PARSER_BYTES = 256 * 1024**2
MAX_JSON_BYTES = 4 * 1024**2
SOURCE_CAPS = {'D3.2': 64 * 1024**2, 'D3.4': PARSER_BYTES}
FILES = ('mapping.json', 'scene.blend', 'summary.md')


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _hash(value):
    if type(value) is not str or re.fullmatch('[0-9a-f]{64}', value) is None:
        raise ContractError('Expected an explicit SHA256 pin')


def _json(raw):
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_JSON_BYTES:
        raise ContractError('Bounded JSON bytes required')
    def pairs(rows):
        result = {}
        for key, value in rows:
            if key in result:
                raise ContractError('Duplicate JSON field')
            result[key] = value
        return result
    def constant(_):
        raise ContractError('Nonfinite JSON value')
    def finite(value):
        if type(value) is float and not math.isfinite(value):
            raise ContractError('Nonfinite JSON value')
        if isinstance(value, dict):
            for item in value.values():
                finite(item)
        elif isinstance(value, list):
            for item in value:
                finite(item)
    try:
        value = json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
        finite(value)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ContractError('Invalid bounded JSON') from exc
    if type(value) is not dict:
        raise ContractError('JSON object required')
    return value


def _exact(value, expected):
    # JSON equality alone conflates true/1 and integral float/int.
    def same(a, b):
        if type(a) is not type(b):
            return False
        if isinstance(a, dict):
            return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
        if isinstance(a, list):
            return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
        return a == b
    if not same(value, expected):
        raise ContractError('Metadata differs from trusted fixed policy')


@dataclass(frozen=True)
class TrustedSource:
    """Explicit external pins. Construct ONLY from trusted publication metadata.

    No factory derives these pins from the submitted policy or supplied science
    bytes. This object is a trust input, not cryptographic proof of its own origin.
    """
    task_id: str
    profile_sha256: str
    source_release_sha256: str
    source_public_inventory_sha256: str
    science_contract_file_sha256: str
    evaluation_schedule_file_sha256: str
    task_policy_file_sha256: str | None = None
    reference_inventory_sha256: str | None = None
    reference_capture_file_sha256: str | None = None

    def __post_init__(self):
        if self.task_id not in SOURCE_CAPS:
            raise ContractError('Only D3.2 and D3.4 separation is supported')
        for value in (self.profile_sha256, self.source_release_sha256,
                      self.source_public_inventory_sha256,
                      self.science_contract_file_sha256, self.evaluation_schedule_file_sha256):
            _hash(value)
        if self.task_id == 'D3.2':
            _hash(self.task_policy_file_sha256)
            if self.reference_inventory_sha256 is not None or self.reference_capture_file_sha256 is not None:
                raise ContractError('D3.2 uses its original component reference protocol')
        else:
            if self.task_policy_file_sha256 is not None:
                raise ContractError('D3.4 has no separate task policy file')
            _hash(self.reference_inventory_sha256)
            _hash(self.reference_capture_file_sha256)


@dataclass(frozen=True)
class ValidatedSubmissionPolicy:
    """Immutable validation result; not an authority token or runtime admission."""
    source: TrustedSource
    policy_sha256: str
    science_contract_sha256: str
    evaluation_schedule_sha256: str
    submission_bytes: int = SUBMISSION_BYTES
    metadata_bytes_each: int = 16 * 1024**2
    files: tuple[str, ...] = FILES


def prepare_policy_document(*, trusted, profile, contract_bytes,
                            schedule_bytes, task_policy_bytes=None):
    """Build a byte-bound declaration; NOT scientific validation or admission."""
    if type(trusted) is not TrustedSource or not isinstance(profile, TaskProfile):
        raise ContractError('Explicit trusted pins and target TaskProfile required')
    if profile.task_id != trusted.task_id or profile.sha256 != trusted.profile_sha256:
        raise ContractError('Target profile differs from trusted pin')
    cap = profile.data.get('limits', {}).get('submission_bytes')
    if type(cap) is not int or cap != SUBMISSION_BYTES:
        raise ContractError('Target profile must require exactly 512 MiB')
    for value, pin in ((contract_bytes, trusted.science_contract_file_sha256),
                       (schedule_bytes, trusted.evaluation_schedule_file_sha256)):
        if type(value) is not bytes or len(value) > MAX_JSON_BYTES or _sha(value) != pin:
            raise ContractError('Science bytes differ from trusted source')
    spec, schedule = _json(contract_bytes), _json(schedule_bytes)
    if (spec.get('task_id') != trusted.task_id or spec.get('profile') != profile.data['profile']
            or type(spec.get('limits', {}).get('package_bytes')) is not int
            or spec['limits']['package_bytes'] != SOURCE_CAPS[trusted.task_id]):
        raise ContractError('Original science task/profile/cap required')
    if spec.get('render', {}).get('device') != 'CPU':
        raise ContractError('This version does not authorize CUDA migration')
    from caesrbench.tasks.d3_construction.evaluation_schedule import digest
    if schedule.get('task_id') != trusted.task_id or schedule.get('contract_sha256') != digest(spec):
        raise ContractError('Original schedule binding differs')
    if trusted.task_id == 'D3.2':
        if (type(task_policy_bytes) is not bytes or len(task_policy_bytes) > MAX_JSON_BYTES
                or _sha(task_policy_bytes) != trusted.task_policy_file_sha256):
            raise ContractError('Original task policy bytes required')
        if _json(task_policy_bytes).get('evaluation_schedule') != schedule:
            raise ContractError('Original nested schedule differs')
    elif task_policy_bytes is not None:
        raise ContractError('Unexpected task policy bytes')
    expected = dict(schema=POLICY_SCHEMA, task_id=trusted.task_id,
        profile_sha256=trusted.profile_sha256, source_release_sha256=trusted.source_release_sha256,
        source_public_inventory_sha256=trusted.source_public_inventory_sha256,
        science_contract_sha256=digest(spec),
        science_contract_file_sha256=trusted.science_contract_file_sha256,
        evaluation_schedule_file_sha256=trusted.evaluation_schedule_file_sha256,
        task_policy_file_sha256=trusted.task_policy_file_sha256,
        submission_bytes=SUBMISSION_BYTES, metadata_bytes_each=16 * 1024**2,
        files=list(FILES), override_scope='submission-aggregate-bytes-only')
    return expected


def validate_submission_policy(raw, *, trusted, profile, contract_bytes,
                               schedule_bytes, task_policy_bytes=None):
    """Check external byte pins AND original scientific semantics."""
    expected = prepare_policy_document(trusted=trusted, profile=profile,
        contract_bytes=contract_bytes, schedule_bytes=schedule_bytes,
        task_policy_bytes=task_policy_bytes)
    _exact(_json(raw), expected)
    from caesrbench.tasks.d3_construction.evaluation_schedule import digest, validate_schedule
    spec, schedule = _json(contract_bytes), _json(schedule_bytes)
    validate_schedule(schedule, spec)
    if trusted.task_id == 'D3.2':
        from caesrbench.tasks.d3_construction.workshop_interior import validate_policy
        validate_policy(spec, _json(task_policy_bytes))
    return ValidatedSubmissionPolicy(trusted, _sha(raw), digest(spec), digest(schedule))


@dataclass(frozen=True)
class ValidatedReferenceOrigin:
    """Only small metadata relationships were checked, never array/image payloads."""
    origin_sha256: str
    source: TrustedSource
    submission_policy_sha256: str
    capture_parser_bytes: int = PARSER_BYTES
    payload_verified: bool = False
    runtime_qualified: bool = False


def validate_reference_origin(raw, *, trusted, policy_bytes, profile, contract_bytes,
                              schedule_bytes, reference_capture_bytes):
    """Revalidate policy from bytes/pins; do not trust a caller-constructed result."""
    policy = validate_submission_policy(policy_bytes, trusted=trusted, profile=profile,
        contract_bytes=contract_bytes, schedule_bytes=schedule_bytes)
    if trusted.task_id != 'D3.4':
        raise ContractError('Reference origin relation is D3.4-only')
    if (type(reference_capture_bytes) is not bytes or len(reference_capture_bytes) > MAX_JSON_BYTES
            or _sha(reference_capture_bytes) != trusted.reference_capture_file_sha256):
        raise ContractError('Reference metadata differs from trusted source')
    capture = _json(reference_capture_bytes)
    spec = _json(contract_bytes)
    required = dict(version='d3-native-samples-v2', task_id='D3.4',
        contract_sha256=policy.science_contract_sha256,
        evaluation_schedule_sha256=policy.evaluation_schedule_sha256,
        render_policy=spec['render'], blender='4.5.3 LTS', benchmark_eligible=False)
    _exact({key: capture.get(key) for key in required}, required)
    expected = dict(schema=ORIGIN_SCHEMA, task_id='D3.4',
        source_release_sha256=trusted.source_release_sha256,
        source_reference_inventory_sha256=trusted.reference_inventory_sha256,
        science_contract_sha256=policy.science_contract_sha256,
        evaluation_schedule_sha256=policy.evaluation_schedule_sha256,
        reference_capture_file_sha256=trusted.reference_capture_file_sha256,
        relation='byte-identical-reference', capture_parser_bytes=PARSER_BYTES,
        submission_policy_sha256=policy.policy_sha256)
    _exact(_json(raw), expected)
    return ValidatedReferenceOrigin(_sha(raw), trusted, policy.policy_sha256)
