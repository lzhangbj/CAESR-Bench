"""Standalone known-contact smoke: two free triangles, no task cloth data.

Run with frozen pyuipc on PYTHONPATH. It only shows how contact_support.py is
wired into a native scene. The triangles carry the native `Empty` constitution
(mass and contact radius, no elastic response): it is not a cloth model and
says nothing about the cloth. Solver settings are left at the library defaults
and imply nothing about the reference solution. The fixture tests normal
contact only.
"""

import argparse
import json
from pathlib import Path
import time
import numpy as np
import uipc
from uipc import Logger
from uipc.core import Engine, World, Scene, FiniteElementStateAccessorFeature
from uipc.geometry import trimesh
from uipc.constitution import Empty
from contact_support import (
    CONTACT,
    configure_scene_config,
    configure_scene,
    enable_surface_contact,
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    Logger.set_level(Logger.Level.Warn)
    start = time.monotonic()
    cfg = configure_scene_config(Scene.default_config())
    cfg["gravity"] = [[0.0], [0.0], [0.0]]
    assert cfg["contact"]["d_hat"] == CONTACT["activation_gap_m"]
    assert cfg["contact"]["eps_velocity"] == CONTACT["friction_velocity_m_s"]
    scene = Scene(cfg)
    configure_scene(scene)
    positions = np.array(
        [
            [0, 0, -0.0015],
            [0.1, 0, -0.0015],
            [0, 0.1, -0.0015],
            [0, 0, 0.0015],
            [0.1, 0, 0.0015],
            [0, 0.1, 0.0015],
        ]
    )
    mesh = trimesh(positions, np.array([[0, 1, 2], [3, 4, 5]], dtype=np.int32))
    # Fixture mass only; the contact radius goes in as the `thickness` argument.
    Empty().apply_to(mesh, mass_density=1000.0, thickness=CONTACT["radius_m"])
    enable_surface_contact(scene, mesh)
    scene.objects().create("public contact fixture").geometries().create(mesh)
    engine = Engine("cuda", str(args.output / "workspace"))
    world = World(engine)
    world.init(scene)
    assert world.is_valid()
    accessor = world.features().find(FiniteElementStateAccessorFeature)
    buffer = accessor.create_geometry()
    for name in (uipc.builtin.position, uipc.builtin.velocity):
        if buffer.vertices().find(name) is None:
            buffer.vertices().create(name, uipc.Vector3.Zero())
    trajectories = [positions]
    for _ in range(10):
        world.advance()
        world.retrieve()
        assert world.is_valid()
        accessor.copy_to(buffer)
        state = np.asarray(buffer.positions().view()).reshape(-1, 3).copy()
        assert np.isfinite(state).all()
        trajectories.append(state)
    x = np.stack(trajectories)
    gaps = x[:, 3:, 2].mean(1) - x[:, :3, 2].mean(1)
    assert np.min(gaps) >= 0.002 - 1e-8 and gaps[-1] > 0.003 + 1e-8, gaps
    np.savez_compressed(args.output / "fixture_states.npz", positions=x)
    (args.output / "receipt.json").write_text(
        json.dumps(
            dict(
                passed=True,
                build=uipc.build_info(),
                steps=10,
                initial_gap_m=float(gaps[0]),
                final_gap_m=float(gaps[-1]),
                minimum_gap_m=float(gaps.min()),
                wall_seconds=time.monotonic() - start,
                contact_config=cfg["contact"],
                limitations="Normal-contact smoke only; not a friction, full cloth or full task qualification.",
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
