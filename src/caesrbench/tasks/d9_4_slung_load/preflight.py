"""Warm the exact allocated RGB renderer before activating the development clock."""

import hashlib, time
import numpy as np


def check_renderer(world):
    began = time.monotonic()
    frames = None
    for attempt in range(2):
        if attempt:
            world.reset()
        obs = world.observe()
        if world.tick != 0:
            raise RuntimeError("Render preparation advanced physics")
        current = {}
        for camera in world.spec.cameras:
            rgb = obs["cameras"][camera.name]["rgb"]
            if rgb.shape != (camera.height, camera.width, 3) or rgb.dtype != np.uint8:
                raise RuntimeError("Invalid initial RGB frame: " + camera.name)
            current[camera.name] = hashlib.sha256(rgb.tobytes()).hexdigest()
        if frames is not None and frames != current:
            raise RuntimeError("Reset RGB changed during render preparation")
        frames = current
    return dict(
        status="passed",
        elapsed_s=time.monotonic() - began,
        before_active_budget=True,
        checks=["both RGB cameras", "reset images identical", "tick remains zero"],
        frame_sha256=frames,
    )
