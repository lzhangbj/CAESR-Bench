"""Real-scene preflight on the renderer that will serve the activated session.

The controller supervises journal deadlines from outside the simulator process.
Only detached render poses are perturbed; no action, reset or physics step runs.
"""
import copy
import hashlib
import os
import pickle
import random
import time
import types
from pathlib import Path

import numpy as np

from .startup_contract import StartupError


def _state(value, seen=None):
    """Capture Python histories/controllers/RNG plus native integration state."""
    seen = set() if seen is None else seen
    if value is None or isinstance(value, (str, int, float, bool, bytes)):
        return value
    if isinstance(value, np.ndarray):
        return (value.dtype.str, value.shape, value.tobytes())
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, (types.ModuleType, type)):
        return ('module_or_type', value.__name__)
    if isinstance(value, Path):
        return str(value)
    if id(value) in seen:
        return ('reference', type(value).__name__)
    seen.add(id(value))
    if isinstance(value, dict):
        return [(str(k), _state(v, seen)) for k, v in sorted(value.items(), key=lambda x: str(x[0]))]
    if isinstance(value, (list, tuple)):
        return [_state(v, seen) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_state(v, seen) for v in value), key=repr)
    if isinstance(value, np.random.Generator):
        return _state(value.bit_generator.state, seen)
    if isinstance(value, (random.Random, np.random.RandomState)):
        return _state(value.getstate() if hasattr(value, 'getstate') else value.get_state(), seen)
    module = type(value).__module__
    if module.startswith('mujoco'):
        if type(value).__name__ == 'MjModel':
            return ('model', hashlib.sha256(pickle.dumps(value, protocol=4)).hexdigest())
        if type(value).__name__ == 'MjData':
            # Include native integration and derived fields, warnings and contacts.
            return {key: _state(getattr(value, key), seen) for key in
                    ('time', 'qpos', 'qvel', 'act', 'ctrl', 'qacc_warmstart', 'qfrc_applied',
                     'xfrc_applied', 'mocap_pos', 'mocap_quat', 'userdata', 'sensordata',
                     'xpos', 'xquat', 'cam_xpos', 'cam_xmat', 'qacc')}
        return ('native', type(value).__name__)
    if module.startswith('jsbsim'):
        if hasattr(value, 'get_property_catalog'):
            properties = {}
            for entry in value.get_property_catalog():
                name, _, access = entry.partition(' ')
                if 'R' in access:
                    properties[name] = value[name]
            return properties
        return ('native', type(value).__name__)
    if hasattr(value, '__dict__'):
        # Renderer, cached frames and diagnostic timers are intentionally separate
        # from the authoritative logical state. Never omit task history or RNG.
        excluded = {'_render', '_pending_frame', '_frame_tick', '_sample_state', '_renderer', '_frames', '_pending_frames', '_sample_states', 'render_log',
                    'blender_env', 'blender', 'style', '_mesh_dir', '_mesh_temp', 'mesh_temp'}
        # These are task-specific image caches, not controller/judge histories.
        # Keep all other nested session state in the fingerprint.
        if module.startswith('caesrbench.tasks.d7_1_tool_assembly.interface'):
            excluded |= {'_camera_data', '_rendered_tick'}
        if module == 'caesrbench.tasks.d7_4_cooperative_navigation.interface':
            excluded |= {'_camera_data', '_rendered_frame_tick'}
        if module == 'caesrbench.tasks.d7_2_getup.session' and type(value).__name__ == 'GetupSession':
            excluded |= {'_rgb', '_rgb_time', '_image_state'}
        return {k: _state(v, seen) for k, v in sorted(vars(value).items())
                if k not in excluded and not isinstance(v, (types.FunctionType, types.MethodType,
                    types.BuiltinFunctionType, types.BuiltinMethodType))}
    return ('constant', type(value).__name__, repr(value))


def fingerprint(world):
    native = None
    if hasattr(world, 'model') and hasattr(world, 'data'):
        import mujoco
        flag = mujoco.mjtState.mjSTATE_INTEGRATION
        state = np.empty(mujoco.mj_stateSize(world.model, flag))
        mujoco.mj_getState(world.model, world.data, state, flag)
        native = state.tobytes()
    value = (_state(world), native, random.getstate(), np.random.get_state())
    return hashlib.sha256(pickle.dumps(value, protocol=4)).hexdigest()


def camera_specs(world, spec):
    if spec.adapter == 'native':
        return [('base_rgbd', 320, 240, True), ('wrist', 320, 240, True)]
    return [(c.name, c.width, c.height, c.depth) for c in world.spec.cameras]


def validate_observation(observation, cameras, *, rendered=True):
    if not isinstance(observation, dict):
        raise StartupError('Observation must be an object', category='interface')
    frames = observation.get('cameras', {})
    if not rendered:
        return {}
    if set(frames) != {c[0] for c in cameras}:
        raise StartupError('Declared camera set differs from received frames', category='interface')
    hashes = {}
    for name, width, height, depth in cameras:
        frame = frames[name]
        rgb = frame.get('rgb')
        if not isinstance(rgb, np.ndarray) or rgb.dtype != np.uint8 or rgb.shape != (height, width, 3):
            raise StartupError('Invalid RGB frame: '+name, category='interface')
        hashes[name] = hashlib.sha256(rgb.tobytes()).hexdigest()
        if depth:
            array = frame.get('depth_m', frame.get('depth'))
            if not isinstance(array, np.ndarray) or array.shape != (height, width) or array.dtype != np.float32:
                raise StartupError('Invalid depth frame: '+name, category='interface')
            if not np.isfinite(array).all() or (array < 0).any():
                raise StartupError('Nonfinite/negative depth: '+name, category='interface')
    return hashes


def _clear_frames(world):
    for name in ('_frames', '_pending_frames', '_sample_states'):
        if hasattr(world, name):
            setattr(world, name, {})


def _finite(world, spec):
    if spec.adapter == 'flight':
        state = world.physics.state()
        if any(not np.isfinite(v).all() for v in state.values() if isinstance(v, (float, int, np.ndarray))):
            raise StartupError('Nonfinite flight state', category='implementation')
    else:
        for field in ('qpos', 'qvel', 'qacc', 'ctrl'):
            if not np.isfinite(getattr(world.data, field)).all():
                raise StartupError('Nonfinite physical state: '+field, category='implementation')
        if np.any(world.data.warning.number):
            raise StartupError('MuJoCo initialization warning', category='implementation')


def _render_changed(world, spec, names):
    renderer = world._renderer
    if spec.adapter == 'flight':
        pose = copy.deepcopy(world.physics.state())
        pose['psi'] += .08
        return {n: {'rgb': rgb} for n, rgb in renderer.render(pose, names).items()}
    import mujoco
    pose = copy.copy(world.data)
    # Camera translation modifies only the detached render pose, never physics.
    pose.cam_xpos[:, 0] += .25
    if spec.adapter == 'native':
        frames = {}
        for name in names:
            renderer.update_scene(pose, camera=name)
            rgb = renderer.render().copy()
            renderer.enable_depth_rendering()
            depth = renderer.render().copy()
            renderer.disable_depth_rendering()
            frames[name] = dict(rgb=rgb, depth_m=depth)
        return frames
    renderer.sync(pose)
    return {n: dict(rgb=rgb, depth_m=depth) for n, (rgb, depth) in renderer.render(names).items()}


def check_world(world, spec, journal):
    if spec.adapter == 'd7_wrapped':
        from .startup_d7 import check_world as check_d7
        return check_d7(world, spec, journal)
    if spec.adapter == 'd75':
        from caesrbench.tasks.d7_5_table_tennis.startup import check_world as check_d75
        return check_d75(world,spec,journal)
    cameras = camera_specs(world, spec)
    rendered = getattr(world, 'renderer_kind', 'native') is not None and getattr(world, '_render_enabled', True)
    journal.begin('scene')
    _finite(world, spec)
    before = fingerprint(world)
    case = getattr(world, 'case', getattr(getattr(world, 'task', None), 'case', getattr(getattr(world, 'task', None), 'name', None)))
    actual_case = case if isinstance(case, str) else getattr(case, 'name', None)
    if spec.representative_case != 'initial' and actual_case != spec.representative_case:
        raise StartupError('Representative dev case identity differs: '+str(actual_case), category='configuration')
    journal.finish(state_sha256=before, representative_case=spec.representative_case,
                   formal_case=actual_case or 'fixed_initial', cameras=cameras)
    if not rendered:
        journal.report['render_checks'] = 'not_applicable'
        journal.begin('initial_observation')
        observation = world.observe()
    else:
        journal.begin('first_render')
        _clear_frames(world)
        observation = world.observe()
        first = validate_observation(observation, cameras)
        renderer = world._renderer
        process = getattr(renderer, 'process', None)
        identity = (id(renderer), process.pid if process is not None else os.getpid())
        receipt = copy.deepcopy(getattr(renderer, 'last_startup_receipt', None))
        journal.finish(frame_sha256=first, renderer_identity=identity, render_receipt=receipt)
        journal.begin('subsequent_render')
        changed = _render_changed(world, spec, [c[0] for c in cameras])
        hashes = validate_observation({'cameras': changed}, cameras)
        if any(hashes[name] == first[name] for name in first):
            raise StartupError('Detached camera change did not reach every rendered frame', category='interface')
        current_process = getattr(world._renderer, 'process', None)
        current = (id(world._renderer), current_process.pid if current_process is not None else os.getpid())
        if current != identity:
            raise StartupError('Renderer restarted during startup', category='implementation')
        next_receipt = copy.deepcopy(getattr(renderer, 'last_startup_receipt', None))
        if spec.adapter in ('mujoco_bridge', 'flight') and (not receipt or not next_receipt or
                                               receipt['request_id'] == next_receipt['request_id']):
            raise StartupError('Missing independent renderer completion receipt', category='interface')
        journal.finish(frame_sha256=hashes, renderer_identity=current, render_receipt=next_receipt,
                       detached_pose_change='camera translation .25m / flight yaw .08rad')
        journal.begin('initial_observation')
        _clear_frames(world)
        observation = world.observe()
        validate_observation(observation, cameras)
        if id(world._renderer) != identity[0] or (process is not None and world._renderer.process.pid != identity[1]):
            raise StartupError('Renderer restarted while restoring initial observation')
    after = fingerprint(world)
    if before != after:
        raise StartupError('Startup changed authoritative state/RNG/history', category='implementation')
    journal.finish(state_before=before, state_after=after, formal_initial_observation=True)
    # Freeze this initial observation for preactivation transport; no extra rendering
    # or gateway accounting is allowed on the trusted read path.
    journal.report.update(status='passed', cameras=cameras, rendered=rendered)
    from .startup_contract import write_report
    write_report(journal.path, journal.report)
    return observation
