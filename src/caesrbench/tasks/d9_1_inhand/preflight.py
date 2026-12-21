"""Validate real RGB readiness before starting the model's development budget."""

import hashlib
import time
import numpy as np


def check_renderer(world):
    started = time.monotonic()
    rows = []
    reference = None
    for label, limit in [("cold", 120.0), ("reset", 10.0)]:
        if label == "reset":
            world.reset()
        began = time.monotonic()
        observation = world.observe()
        elapsed = time.monotonic() - began
        if elapsed > limit:
            raise RuntimeError(
                f"D9.1 {label} rendering took {elapsed:.2f}s (limit {limit}s)"
            )
        if world.tick != 0:
            raise RuntimeError("D9.1 renderer preflight advanced physics")
        frames = {}
        for camera in world.spec.cameras:
            rgb = observation["cameras"][camera.name]["rgb"]
            if rgb.shape != (camera.height, camera.width, 3) or rgb.dtype != np.uint8:
                raise RuntimeError("Invalid initial RGB frame: " + camera.name)
            frames[camera.name] = hashlib.sha256(rgb.tobytes()).hexdigest()
        if set(frames) != {"left", "right", "south"}:
            raise RuntimeError("D9.1 requires all three camera views")
        if reference is not None and frames != reference:
            raise RuntimeError("D9.1 reset changed initial RGB pixels")
        reference = frames
        rows.append(dict(stage=label, elapsed_s=elapsed, frame_sha256=frames))
    return dict(
        status="passed",
        before_active_budget=True,
        elapsed_s=time.monotonic() - started,
        checks=[
            "three RGB cameras",
            "identical reset pixels",
            "zero physics ticks",
            "render latency",
        ],
        rows=rows,
    )
