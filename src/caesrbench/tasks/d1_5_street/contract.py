"""Private reference contract for a single frozen D1.5 scene state."""
import math
import re

VERSION = 'd1.5-native-forest-v3-16x4'
INPUT_COUNT = 16
HIDDEN_COUNT = 4


def validate_snapshot(reference):
    if (reference.get('task_id') != 'D1.5' or reference.get('version') != VERSION
            or reference.get('reference_kind') != 'points'
            or reference.get('reference_pipeline') != 'native-blender-forest-v1'):
        raise ValueError('D1.5 requires a native frozen forest snapshot; legacy cases are excluded')
    state = reference.get('snapshot', {})
    digest = state.get('scene_sha256', '')
    timestamp = state.get('simulation_time')
    if (not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest)
            or type(timestamp) not in (int, float) or not math.isfinite(timestamp)
            or type(state.get('frame')) is not int or state['frame'] != 1):
        raise ValueError('Invalid frozen D1.5 snapshot receipt')
    cameras = reference.get('cameras', {})
    inputs, hidden = cameras.get('inputs', []), cameras.get('hidden', [])
    if len(inputs) != INPUT_COUNT or len(hidden) != HIDDEN_COUNT:
        raise ValueError('D1.5 requires sixteen input and four hidden cameras')
    ids = [c['id'] for c in inputs + hidden]
    if len(set(ids)) != INPUT_COUNT + HIDDEN_COUNT:
        raise ValueError('D1.5 camera IDs must be disjoint and unique')
    for camera in inputs + hidden:
        if (type(camera.get('simulation_time')) not in (int,float)
                or camera.get('simulation_time') != timestamp
                or camera.get('scene_sha256') != digest or type(camera.get('frame')) is not int
                or camera.get('frame') != 1):
            raise ValueError('All D1.5 views must share exactly one frozen scene state and simulation time')
        if (camera.get('depth_kind') != 'synthetic_native_zbuffer'
                or camera.get('auxiliary_qualification') != 'synthetic_native_surface'):
            raise ValueError('D1.5 requires native synthetic reference passes')
    return state
