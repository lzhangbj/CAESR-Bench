"""Private, model-bound cache of the unchanged three-second settling procedure."""
import hashlib
import json
import platform
from zipfile import BadZipFile

import mujoco
import numpy as np

from .scene import assets

STATE = mujoco.mjtState.mjSTATE_INTEGRATION


def fingerprint(world):
    # Hash compiled numerical constants, not source paths: the identical model
    # moves into a private simulator package. Mesh vertices/faces remain covered.
    h = hashlib.sha256()
    for prefix, obj in [('model', world.m), ('option', world.m.opt), ('stat', world.m.stat)]:
        for name in sorted(dir(obj)):
            if name.startswith('_') or name in ('paths', 'npaths', 'nbuffer') or name.endswith('_pathadr'):
                continue
            value = getattr(obj, name)
            if isinstance(value, np.ndarray):
                h.update((prefix+'.'+name+str(value.dtype)+str(value.shape)).encode())
                h.update(value.tobytes())
            elif isinstance(value, (int, float)):
                h.update((prefix+'.'+name+'='+repr(value)).encode())
            elif isinstance(value, bytes):
                h.update((prefix+'.'+name).encode())
                h.update(value)
    initial = np.empty(mujoco.mj_stateSize(world.m, STATE))
    mujoco.mj_getState(world.m, world.d, initial, STATE)
    h.update(initial.tobytes())
    h.update(json.dumps(dict(schema=2,seconds=3,mujoco=mujoco.__version__,
                             machine=platform.machine(),system=platform.system()),sort_keys=True).encode())
    return h.hexdigest()


def settle(world, use_cache=True):
    key = fingerprint(world)
    path = assets() / 'settled_state.npz'
    state = None
    if use_cache and path.is_file():
        try:
            with np.load(path, allow_pickle=False) as saved:
                candidate = saved['state']
                digest = hashlib.sha256(candidate.tobytes()).hexdigest()
                if (str(saved['key']) == key and str(saved['sha256']) == digest
                        and candidate.shape == (mujoco.mj_stateSize(world.m, STATE),)
                        and candidate.dtype == np.float64 and np.isfinite(candidate).all()):
                    state = candidate.copy()
        except (OSError, ValueError, KeyError, EOFError, BadZipFile):
            pass  # An absent/stale cache changes cost, never the initial condition.
    if state is not None:
        mujoco.mj_setState(world.m, world.d, state, STATE)
    else:
        for _ in range(round(3 / world.m.opt.timestep)):
            world.step()
        world.d.time = 0
    warm = world.d.qacc_warmstart.copy()
    mujoco.mj_forward(world.m, world.d)
    world.d.qacc_warmstart[:] = warm
    return dict(cache_hit=state is not None, key=key)
