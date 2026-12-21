"""Current task adapter; all task state remains simulator-private."""

from pathlib import Path
import json, math, os, tempfile, shutil
import numpy as np
import mujoco
import mujoco as mj
from caesrbench.tasks.c3_common.interface_spec import (
    ActionField,
    InstrumentField,
    CameraSpec,
)
from caesrbench.tasks.c3_common.task_world import TaskWorld
from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer
from caesrbench.tasks.c3_common.d9_shared import SharedSpec, configure

ASSETS = Path(__file__).with_name("assets")
from . import robot
from .task import Task, CHECKPOINT_WEIGHTS, REFERENCE_TICKS, SCORING_ID
from .family import CASES, public_family

TASK_ID = "D9.5"
PROFILE = "d95-absolem-policy"
STYLE = str(Path(__file__).with_name("blender_style.py"))
SPEC = SharedSpec(
    task_id="D9.5",
    profile="d95-absolem-policy",
    control_dt_s=0.05,
    physics_dt_s=0.0025,
    actions=(
        ActionField(
            name="track_speed_m_s",
            size=2,
            low=(-0.4, -0.4),
            high=(0.4, 0.4),
            unit="m/s",
            description="Left/right belt targets; finite provisional torque cap 15 Nm/side, acceleration slew 3 m/s².",
            rate_limit=None,
            response_tau_s=None,
            allowed_values=None,
        ),
        ActionField(
            name="flipper_angle_rad",
            size=4,
            low=(-6.283185, -6.283185, -6.283185, -6.283185),
            high=(6.283185, 6.283185, 6.283185, 6.283185),
            unit="rad",
            description="Front left/right, rear left/right. 0 horizontal; positive tip up. Absolute unwrapped target in a bounded command window; joint physically continuous.",
            rate_limit=0.785398,
            response_tau_s=None,
            allowed_values=None,
        ),
    ),
    instruments=(
        InstrumentField(
            name="imu_rpy_rad",
            size=3,
            unit="rad",
            description="Roll/pitch/yaw; negative pitch is nose up.",
            kind="float",
        ),
        InstrumentField(
            name="imu_gyro_rad_s",
            size=3,
            unit="rad/s",
            description="Body IMU angular velocity.",
            kind="float",
        ),
        InstrumentField(
            name="imu_accel_m_s2",
            size=3,
            unit="m/s²",
            description="Body IMU specific force.",
            kind="float",
        ),
        InstrumentField(
            name="track_angle_rad",
            size=2,
            unit="rad",
            description="Sprocket encoders.",
            kind="float",
        ),
        InstrumentField(
            name="track_rate_rad_s",
            size=2,
            unit="rad/s",
            description="Sprocket rate; slip is possible.",
            kind="float",
        ),
        InstrumentField(
            name="flipper_angle_rad",
            size=4,
            unit="rad",
            description="Absolute unwrapped anatomical encoder angles.",
            kind="float",
        ),
        InstrumentField(
            name="flipper_rate_rad_s",
            size=4,
            unit="rad/s",
            description="Anatomical encoder rates.",
            kind="float",
        ),
    ),
    cameras=(
        CameraSpec(
            name="front",
            width=640,
            height=480,
            fovy_deg=70,
            mount_body="base_link",
            every_ticks=2,
            depth=False,
            description="Benchmark mount [0.14,0,0.43], 20° downward.",
        ),
        CameraSpec(
            name="rear",
            width=320,
            height=240,
            fovy_deg=70,
            mount_body="base_link",
            every_ticks=2,
            depth=False,
            description="Benchmark mount [-0.32,0,0.32], 20° downward.",
        ),
    ),
    own_base_pose=False,
    notes=(
        "Shared D9 protocol; configured feedback, independent final cases. See INTERFACE.md.",
    ),
    schema_version="c3-interface-v2",
    batch_max_actions=20,
    accept_real_action_scalars=False,
)
PUBLIC_GOAL = "Traverse stairs, a confined turn and an equal-bank gap using RGB and own IMU/encoders, then stop the whole robot inside the green destination for one second. Submit one reusable policy."
from caesrbench.tasks.c3_common.current_scoring import final_action_limit
POLICY_CASE_TICKS = final_action_limit(TASK_ID)
REDACT_ROOT_POSE = True
SIMULATOR_SOURCE_MAX_BYTES = 33554432
FAULT_DISQUALIFIES_SUCCESS = True
BUDGET_STATUS = "current candidate; reference solutions and model runs deferred"
PUBLIC_FILES = {
    name: ASSETS / relative
    for name, relative in {"robot_assets.zip": "public/robot_assets.zip"}.items()
}
SIMULATOR_ASSET_FILES = {
    str(p.relative_to(ASSETS)): p for p in ASSETS.rglob("*") if p.is_file()
}
POLICY_MODULE = __package__ + ".policy_eval"
PUBLIC_DOCS_ROOT = (
    Path(__file__).resolve().parents[4] / "doc/release/task_spec" / TASK_ID
)


class World(TaskWorld):
    spec = SPEC
    defer_blender_frames = True
    style = str(Path(__file__).with_name("blender_style.py"))
    visual_snapshot_fields = ("qpos",)

    def _ensure_base_renderer(self):
        if self._renderer is not None or self.renderer_kind != "blender":
            return TaskWorld._ensure_renderer(self)
        from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer

        self._mesh_temp = tempfile.TemporaryDirectory(prefix="d95-mesh-")
        export_meshes(self.model, self._mesh_temp.name)
        self._renderer = BlenderRenderer(
            self.model,
            {c.name: (c.width, c.height) for c in self.spec.cameras},
            style=self.style,
            blender=self.blender,
            env=self.blender_env,
            eevee_samples=self.eevee_samples,
            mesh_dir=self._mesh_temp.name,
            depth_mode="none",
            process_threads=4,
            render_threads=4,
            shader_cache_dir=str(Path(tempfile.gettempdir()) / "d95-shader-cache"),
        )
        return self._renderer

    def _public_case_metadata(self):
        return dict(
            profile=PROFILE,
            case_name=(
                self.task.case.name
                if self.task.case.name.startswith("dev_")
                else "evaluation"
            ),
            goal=PUBLIC_GOAL,
        )

    def __init__(self, case=None, **kwargs):
        self._mesh_temp = None
        kwargs.setdefault("eevee_samples", 16)
        case = case or CASES[0]
        if isinstance(case, str):
            case = next((c for c in CASES if c.name == case))
        TaskWorld.__init__(self, Task(case), **kwargs)

    def apply(self, row):
        self.task.step(row[:2], row[2:])

    def instruments(self):
        w = self.task.world
        d = w.data
        return {
            "imu_rpy_rad": w.rpy().tolist(),
            "imu_gyro_rad_s": d.sensor("imu_gyro").data.tolist(),
            "imu_accel_m_s2": d.sensor("imu_acc").data.tolist(),
            "track_angle_rad": d.qpos[w.tq].tolist(),
            "track_rate_rad_s": d.qvel[w.tv].tolist(),
            "flipper_angle_rad": w.flippers().tolist(),
            "flipper_rate_rad_s": (d.qvel[w.fv] * w.sign).tolist(),
        }

    def _ensure_renderer(self):
        if self._renderer is not None or self.renderer_kind != "blender":
            return self._ensure_base_renderer()
        import tempfile
        from .interface import export_meshes
        from .visual_renderer import VisualRenderer

        self._mesh_temp = tempfile.TemporaryDirectory(prefix="d95-visual-v3-")
        export_meshes(self.model, self._mesh_temp.name)
        self._renderer = VisualRenderer(
            self.model,
            {c.name: (c.width, c.height) for c in self.spec.cameras},
            style=self.style,
            blender=self.blender,
            env=self.blender_env,
            eevee_samples=self.eevee_samples,
            mesh_dir=self._mesh_temp.name,
            depth_mode="none",
            process_threads=4,
            render_threads=4,
            shader_cache_dir=str(Path(tempfile.gettempdir()) / "d95-shader-cache"),
        )
        return self._renderer

    def close(self):
        TaskWorld.close(self)
        if self._mesh_temp is not None:
            self._mesh_temp.cleanup()
            self._mesh_temp = None

    def select_case(self, name):
        self.close()
        self.task = Task(next((c for c in CASES if c.name == name)))
        self.reset()

    def public_case(self):
        out = self._public_case_metadata()
        out["profile"] = PROFILE
        return out

    def adjust_terminal_result(self, out, reason):
        if reason in (
            "stage_timeout",
            "agent_fault",
            "protocol_fault",
            "resource_limit",
        ):
            out.update(
                success=False,
                success_score=0.0,
                efficiency_score=0.0,
                score=out["completion_score"],
            )
        return out

    def feedback(self):
        s = self.task.score()
        return dict(
            success=s["success"],
            subgoals=s["subgoals"],
            completion_score=s["completion_score"],
            terminated=self.terminated,
            termination_reason=self.termination_reason,
            failure=self.termination_reason,
        )


def public_robot_model():
    from caesrbench.tasks.c3_common.public_model import export_model

    w = World(renderer=None)
    try:
        out = export_model(
            w.model, [w.model.body(i).name for i in range(1, w.model.nbody)]
        )
        out["bodies"]["base_link"]["pos_in_parent_m"] = [0, 0, 0]
        out["bodies"]["base_link"]["quat_in_parent_wxyz"] = [1, 0, 0, 0]
        out["note"] = "Own robot only; normalized root, no course geometry."
        return out
    finally:
        w.close()


def export_meshes(model, path):
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    for i in range(model.nmesh):
        va = model.mesh_vertadr[i]
        fa = model.mesh_faceadr[i]
        with (path / (model.mesh(i).name + ".obj")).open("w") as f:
            for v in model.mesh_vert[va : va + model.mesh_vertnum[i]]:
                f.write("v " + " ".join(map(str, v)) + "\n")
            for face in model.mesh_face[fa : fa + model.mesh_facenum[i]]:
                f.write("f " + " ".join((str(int(v) + 1) for v in face)) + "\n")


SIMULATOR_DEPENDENCIES = (
    (
        Path(__file__).resolve().parents[4] / "data/d9_shared/dependencies",
        {"shapely": ("shapely", "2.2.0"), "shapely.libs": ("shapely", "2.2.0")},
    ),
)


from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    out = json.loads((ASSETS / "public_rules.json").read_text())
    out["profile"] = PROFILE
    return out


POLICY_TEMPLATE = "from c3_policy_sdk import serve\nclass Policy:\n    def __init__(self, public_root, case, seed):\n        pass\n    def act(self, observation):\n        return None\nif __name__ == '__main__':\n    serve(Policy)\n"
SIMULATOR_SOURCE_FILES = [
    "__init__.py",
    "blender_style.py",
    "family.py",
    "interface.py",
    "policy_eval.py",
    "robot.py",
    "scene.py",
    "task.py",
    "visual_belts.py",
    "visual_materials.py",
    "visual_renderer.py",
    "visual_realism.py",
    "compact_body.py",
    "visual_compact.py",
]
configure(globals())
