"""Dependency-free public D1.4 SMPL-X data contract."""
import json
import math
import re
from pathlib import Path

SCHEMA_VERSION = 'd1.4-smplx-v1'
MODEL_RELEASE = 'smplx-v1.1'
IMPLEMENTATION = 'smplx-0.1.28'
from .scene_limits import PACKAGE_BYTES

MAX_ARTIFACT_BYTES = PACKAGE_BYTES
MODEL_HASHES = {
    'neutral': '376021446ddc86e99acacd795182bbef903e61d33b76b9d8b359c2b0865bd992',
    'female': 'b2a3686c9d6d218ff6822fba411c607a3c8125a70af340f384ce68bebecabe0e',
    'male': 'ab318e3f37d2bfaae26abf4e6fab445c2a610e1d63714794d60379cc263bc2a5',
}
SHAPES = dict(betas=(10,), expression=(10,), body_pose=(21, 3),
              left_hand_pose=(15, 3), right_hand_pose=(15, 3),
              jaw_pose=(3,), leye_pose=(3,), reye_pose=(3,),
              global_orient=(3,), translation=(3,))
# Shared SMPL/SMPL-X kinematic joints. Fingers, feet, head and face excluded.
COMMON_JOINTS = ((0, 'pelvis'), (1, 'left_hip'), (2, 'right_hip'),
                (3, 'spine1'), (4, 'left_knee'), (5, 'right_knee'),
                (6, 'spine2'), (7, 'left_ankle'), (8, 'right_ankle'),
                (9, 'spine3'), (12, 'neck'), (16, 'left_shoulder'),
                (17, 'right_shoulder'), (18, 'left_elbow'),
                (19, 'right_elbow'), (20, 'left_wrist'), (21, 'right_wrist'))


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def load_artifact(path):
    """Read at most the published allowance; reject duplicate keys and NaN."""
    with Path(path).open('rb') as handle:
        raw = handle.read(MAX_ARTIFACT_BYTES + 1)
    if len(raw) > MAX_ARTIFACT_BYTES:
        raise ValueError('Body artifact exceeds byte allowance')
    try:
        payload = json.loads(raw, object_pairs_hook=_unique_object,
                             parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))
    except (UnicodeError, RecursionError) as exc:
        raise ValueError('Invalid body JSON') from exc
    validate_artifact(payload)
    return payload


def _numeric(value, shape):
    if shape:
        if not isinstance(value, (list, tuple)) or len(value) != shape[0]:
            raise ValueError('Expected numeric array with shape ' + str(shape))
        for item in value:
            _numeric(item, shape[1:])
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError('Expected finite numeric value')
    try:
        valid = math.isfinite(value) and abs(value) <= 3.4028234663852886e38
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError('Parameters exceed finite model arithmetic')
    return value


def validate_artifact(payload, mesh_person_ids=None):
    """Validate exact schema and optional bidirectional person geometry links."""
    if not isinstance(payload, dict) or set(payload) != {'schema_version', 'model_release', 'implementation', 'bodies'}:
        raise ValueError('Invalid body artifact fields')
    for field, expected in [('schema_version', SCHEMA_VERSION), ('model_release', MODEL_RELEASE), ('implementation', IMPLEMENTATION)]:
        if payload[field] != expected:
            raise ValueError('Unpinned ' + field)
    records = payload['bodies']
    if not isinstance(records, list) or not records:
        raise ValueError('Invalid body record count')
    ids = set()
    for record in records:
        if not isinstance(record, dict) or set(record) != set(SHAPES) | {'person_id', 'model_id', 'model_sha256', 'scene_scale'}:
            raise ValueError('Invalid body record fields')
        person = record['person_id']
        if not isinstance(person, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', person) or person in ids:
            raise ValueError('Invalid or duplicate person identifier')
        ids.add(person)
        model_id = record['model_id']
        if not isinstance(model_id, str) or model_id not in MODEL_HASHES or record['model_sha256'] != MODEL_HASHES[model_id]:
            raise ValueError('Unpinned model identity')
        for key, shape in SHAPES.items():
            _numeric(record[key], shape)
        scale = _numeric(record['scene_scale'], ())
        if scale <= 0:
            raise ValueError('Scene scale must be positive')
    if mesh_person_ids is not None:
        groups = set(mesh_person_ids)
        groups.discard(None)  # Explicit non-person context is checked by capture validator.
        if groups != ids:
            raise ValueError('Person geometry and body records do not match')
    return payload


def default_record(person_id, model_id='neutral'):
    """Generic zero-pose format example, with no target information."""
    return dict(person_id=person_id, model_id=model_id, model_sha256=MODEL_HASHES[model_id],
                scene_scale=1.0, **{key: _zeros(shape) for key, shape in SHAPES.items()})



def _zeros(shape):
    return [_zeros(shape[1:]) for _ in range(shape[0])] if shape else 0.0
