"""Public data-only body envelope; no source data or reference comparisons."""
import hashlib
from pathlib import Path
from .mesh_scene import parse_json

from .scene_limits import PACKAGE_BYTES

BODY_BYTES = PACKAGE_BYTES
SCHEMA = 'd1.4-capture-v1'


def read_artifact(path):
    path=Path(path)
    result=dict(schema_version=SCHEMA,bodies_json=None,bodies_sha256=None,artifact_error=None)
    if not path.exists():
        result['artifact_error']='missing_bodies';return result
    if path.is_symlink() or not path.is_file():
        result['artifact_error']='unsafe_bodies';return result
    with path.open('rb') as stream:data=stream.read(BODY_BYTES+1)
    if len(data)>BODY_BYTES:
        result['artifact_error']='body_byte_limit';return result
    result['bodies_sha256']=hashlib.sha256(data).hexdigest()
    try:result['bodies_json']=data.decode('utf-8')
    except UnicodeError:result['artifact_error']='body_encoding'
    return result


def validate_human(capture, *, expected_sha256=None, require_binding=False):
    """Raise body-only errors; callers preserve independently valid union geometry."""
    from .human_schema import validate_artifact
    h=capture.get('human')
    if capture.get('version')!='mesh-capture-v3-human-dev' or type(h) is not dict:
        raise ValueError('Missing human capture envelope')
    if set(h)!=set('schema_version mesh_person_ids bodies_json bodies_sha256 artifact_error'.split()) or h['schema_version']!=SCHEMA:
        raise ValueError('Invalid human capture envelope')
    if h['artifact_error'] is not None:raise ValueError('Missing or unreadable body artifact')
    raw=h['bodies_json']
    if type(raw) is not str or len(raw)>BODY_BYTES:raise ValueError('Body byte limit')
    data=raw.encode('utf-8')
    if len(data)>BODY_BYTES:raise ValueError('Body byte limit')
    digest=hashlib.sha256(data).hexdigest()
    if h['bodies_sha256']!=digest:raise ValueError('Captured body hash mismatch')
    if require_binding and (expected_sha256 is None or digest!=expected_sha256):
        raise ValueError('Captured body differs from accepted body artifact')
    ids=h['mesh_person_ids']
    if type(ids) is not list or len(ids)!=len(capture['meshes']):raise ValueError('Invalid mesh/person links')
    if any(x is not None and (type(x) is not str or not 1<=len(x)<=128) for x in ids):
        raise ValueError('Invalid mesh person ID')
    people={x for x in ids if x is not None}
    if not people:raise ValueError('No captured person geometry')
    artifact=parse_json(data)
    validate_artifact(artifact,mesh_person_ids=people)
    return artifact
