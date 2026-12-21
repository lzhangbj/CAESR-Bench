"""Physics-only and selected-frame rendering of a local hypothesis record."""
import json
import math
from pathlib import Path
import time

import mujoco
import numpy as np

from .runtime import World


def replay_record(folder, *, sample_hz=None, render_frames=(),
                  collect_state=True, deadline=None):
    """Replay only public controls in this package's local world.

    Target videos are never opened. Frame zero follows the first integration
    subdivision; returned physical timestamps make that offset explicit.
    A supplied deadline is the existing outer deadline, not a new budget.
    """
    folder = Path(folder)
    record = json.loads((folder/'record.json').read_text())
    reset = json.loads((folder/'reset.json').read_text())
    configuration = json.loads((folder/'configuration.json').read_text())
    commands = np.load(folder/'commands.npz')['commands']
    hz = record['fps'] if sample_hz is None else sample_hz
    if type(hz) is not int or hz not in (1, 2, 5, 10, 20, 25, 50, 100, 200):
        raise ValueError('unsupported sample rate')
    # Prepared recordings sample a 100 Hz integration grid, with frame zero
    # at 0.01 s even when the video is 50 fps. Using lcm(50, hz) shifts such
    # replays by one subdivision and misaligns local images with target RGB.
    grid_hz = math.lcm(100, hz)
    substeps, stride = grid_hz//50, grid_hz//hz
    frame_count = (len(commands)*substeps-1)//stride+1
    render_frames = set(render_frames)
    if any(type(i) is not int or not 0 <= i < frame_count for i in render_frames):
        raise ValueError('render frame outside this sample schedule')
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError('existing development deadline reached')
    world = World(timestep=record['timestep'], configuration=configuration)
    world.reset(commands[0, :6], warmup=reset.get('warmup_seconds', 0.8),
                initial_joints=reset.get('initial_joints'),
                initial_bodies=reset.get('initial_bodies'))
    renderer = None
    render_data = None
    times, positions, velocities, images = [], [], [], {}
    tick = 0
    try:
        for command in commands:
            for _ in range(substeps):
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError('existing development deadline reached')
                world.step(command, 1/grid_hz)
                if tick % stride == 0:
                    index = len(times)
                    times.append(float(world.data.time))
                    if collect_state:
                        positions.append(world.data.qpos.copy())
                        velocities.append(world.data.qvel.copy())
                    if index in render_frames:
                        if renderer is None:
                            from .render_backend import Renderer
                            renderer = Renderer(world.model, height=record['height'], width=record['width'], deadline=deadline)
                            render_data = mujoco.MjData(world.model)
                        # mj_step leaves derived poses at the pre-integration state.
                        # Forward a separate render state so observing cannot alter
                        # the next controller input or solver warm-start state.
                        render_data.qpos[:] = world.data.qpos
                        mujoco.mj_forward(world.model, render_data)
                        images[index] = {}
                        for camera in record['cameras']:
                            images[index][camera] = renderer.render(render_data,camera)
                tick += 1
    finally:
        if renderer is not None:
            renderer.close()
    return {'world': world, 'time': np.array(times),
            'qpos': np.array(positions) if collect_state else None,
            'qvel': np.array(velocities) if collect_state else None,
            'rgb': images}
