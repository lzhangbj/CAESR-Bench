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
from .scene import ROOT, DT
from .task import PassageTask, FAILURES, metadata
from .locomotion import POLICY_DT
from .sensors import Instruments
from .observation_options import CAMERA_NAMES, validate_observation_options
from .family import development_names

MODEL = json.loads((ASSETS / "robot_model.json").read_text())
PUBLIC_ASSET_FILES = {
    "robot/g1_with_hands.xml": ASSETS / "robot/g1_with_hands.xml",
    "robot/LICENSE": ASSETS / "robot/LICENSE",
    "robot/README.md": ASSETS / "robot/README.md",
    **{
        "robot/assets/" + path.name: path
        for path in sorted((ASSETS / "robot/assets").glob("*.STL"))
    },
}
UPPER = MODEL["joints"][12:]
TASK_ID = "D9.2"
PROFILE = "d92-load-passage-policy"
# Case changes rebuild four Blender workers. Finish trusted preparation before
# launching the policy; it still consumes the unchanged active session budget.
PREPARE_FINAL_CASE_BEFORE_POLICY = True
STYLE = str(Path(__file__).with_name("blender_style.py"))
SPEC = SharedSpec(
    task_id="D9.2",
    profile="d92-load-passage-policy",
    control_dt_s=0.02,
    physics_dt_s=0.002,
    actions=(
        ActionField(
            name="velocity",
            size=3,
            low=(-0.5, -0.3, -0.5),
            high=(0.5, 0.3, 0.5),
            unit="m/s,m/s,rad/s",
            description="Own-body vx, vy, yaw-rate; screening envelope, not qualified tracking accuracy",
            rate_limit=None,
            response_tau_s=None,
            allowed_values=None,
        ),
        ActionField(
            name="upper_targets",
            size=31,
            low=(
                -2.618,
                -0.52,
                -0.52,
                -3.0892,
                -1.5882,
                -2.618,
                -1.0472,
                -1.97222,
                -1.61443,
                -1.61443,
                -1.0472,
                -0.724312,
                0.0,
                -1.5708,
                -1.74533,
                -1.5708,
                -1.74533,
                -3.0892,
                -2.2515,
                -2.618,
                -1.0472,
                -1.97222,
                -1.61443,
                -1.61443,
                -1.0472,
                -1.0472,
                -1.74533,
                0.0,
                0.0,
                0.0,
                0.0,
            ),
            high=(
                2.618,
                0.52,
                0.52,
                2.6704,
                2.2515,
                2.618,
                2.0944,
                1.97222,
                1.61443,
                1.61443,
                1.0472,
                1.0472,
                1.74533,
                0.0,
                0.0,
                0.0,
                0.0,
                2.6704,
                1.5882,
                2.618,
                2.0944,
                1.97222,
                1.61443,
                1.61443,
                1.0472,
                0.724312,
                0.0,
                1.5708,
                1.74533,
                1.5708,
                1.74533,
            ),
            unit="rad",
            description="Waist, arms, fingers in published actuator order",
            rate_limit=1.5,
            response_tau_s=None,
            allowed_values=None,
        ),
    ),
    instruments=(
        InstrumentField(
            name="joint_position_rad",
            size=43,
            unit="rad",
            description="Encoders",
            kind="float",
        ),
        InstrumentField(
            name="joint_velocity_rad_s",
            size=43,
            unit="rad/s",
            description="Encoder velocities",
            kind="float",
        ),
        InstrumentField(
            name="pelvis_orientation_wxyz",
            size=4,
            unit="quaternion",
            description="Own inertial attitude",
            kind="float",
        ),
        InstrumentField(
            name="pelvis_gyro_rad_s",
            size=3,
            unit="rad/s",
            description="Pelvis local IMU",
            kind="float",
        ),
        InstrumentField(
            name="pelvis_accelerometer_m_s2",
            size=3,
            unit="m/s2",
            description="Pelvis local proper acceleration",
            kind="float",
        ),
        InstrumentField(
            name="body_velocity_estimate_m_s",
            size=3,
            unit="m/s",
            description="Derived from own stance-foot Jacobians, joint velocities and IMU; assumes loaded foot stationary; not ground-truth translation",
            kind="float",
        ),
        InstrumentField(
            name="foot_normal_force_N",
            size=2,
            unit="N",
            description="Left/right total local sole contact normal force",
            kind="float",
        ),
        InstrumentField(
            name="wrist_wrench",
            size=12,
            unit="N,Nm",
            description="Left then right: force xyz, torque xyz in each wrist site frame",
            kind="float",
        ),
        InstrumentField(
            name="hand_touch_normal_force_N",
            size=16,
            unit="N",
            description="Eight own links per hand; all contacts including self/environment. Nonzero does NOT prove box grasp; no object identity",
            kind="float",
        ),
        InstrumentField(
            name="upper_command_rad",
            size=31,
            unit="rad",
            description="Last requested upper targets; initialized to the known holding preset",
            kind="float",
        ),
        InstrumentField(
            name="servo_target_rad",
            size=43,
            unit="rad",
            description="Current bounded actuator targets",
            kind="float",
        ),
        InstrumentField(
            name="joint_effort_Nm",
            size=43,
            unit="Nm",
            description="Measured actuator generalized force",
            kind="float",
        ),
    ),
    cameras=(
        CameraSpec(
            name=CAMERA_NAMES[0],
            width=640,
            height=480,
            fovy_deg=75.0,
            mount_body="torso_link",
            every_ticks=1,
            depth=False,
            description="",
        ),
        CameraSpec(
            name=CAMERA_NAMES[1],
            width=640,
            height=480,
            fovy_deg=75.0,
            mount_body="torso_link",
            every_ticks=1,
            depth=False,
            description="",
        ),
        CameraSpec(
            name=CAMERA_NAMES[2],
            width=640,
            height=480,
            fovy_deg=85.0,
            mount_body="left_wrist_yaw_link",
            every_ticks=1,
            depth=False,
            description="",
        ),
        CameraSpec(
            name=CAMERA_NAMES[3],
            width=640,
            height=480,
            fovy_deg=85.0,
            mount_body="right_wrist_yaw_link",
            every_ticks=1,
            depth=False,
            description="",
        ),
    ),
    own_base_pose=False,
    notes=(
        "Shared D9 protocol; configured feedback, independent final cases. See INTERFACE.md.",
    ),
    schema_version="c3-interface-v2",
    batch_max_actions=50,
    accept_real_action_scalars=False,
)
PUBLIC_GOAL = "Carry the 2 kg box through the doorway and 90-degree L turn. Finish with the entire robot and box inside the marked goal while still holding it. No stopping, orientation or dwell requirement. Arrival does not stop actions: return None when ready. Five physical failures terminate; previously earned door/corner credit survives. Submit one reusable policy for all six cases."
from caesrbench.tasks.c3_common.current_scoring import final_action_limit
POLICY_CASE_TICKS = final_action_limit(TASK_ID)
REDACT_ROOT_POSE = True
SIMULATOR_SOURCE_MAX_BYTES = 134217728
BUDGET_STATUS = "current candidate; reference solutions and model runs deferred"
PUBLIC_FILES = {name: ASSETS / relative for name, relative in {}.items()}
SIMULATOR_ASSET_FILES = {
    str(p.relative_to(ASSETS)): p for p in ASSETS.rglob("*") if p.is_file()
}
POLICY_MODULE = __package__ + ".policy_eval"
PUBLIC_DOCS_ROOT = (
    Path(__file__).resolve().parents[4] / "doc/release/task_spec" / TASK_ID
)


class World(TaskWorld):
    spec = SPEC
    style = str(Path(__file__).with_name("blender_style.py"))
    defer_blender_frames = True

    def __init__(self, case="dev_1", **kw):
        kw.setdefault("eevee_samples", 8)
        self.mesh_temp = None
        self.case = case
        self.requested_cameras = {c.name for c in self.spec.cameras}
        TaskWorld.__init__(self, PassageTask(case), **kw)
        self.sensors = Instruments(self.task.world)

    def apply(self, row):
        self.spec.action_dict(row)
        self.task.step(row[:3], row[3:])

    def instruments(self):
        return self.sensors.read() | {
            "upper_command_rad": self.task.last_upper_command.tolist(),
            "body_velocity_estimate_m_s": self.task.world.own_state().estimated_velocity.tolist(),
        }

    def camera_frames(self, include_arrays=True):
        if include_arrays and self.renderer_kind is not None:
            missing = [
                c.name
                for c in self.spec.cameras
                if c.name in self.requested_cameras
                and (
                    c.name not in self._frames
                    or self._frames[c.name]["tick"] != self.tick
                )
            ]
            if missing:
                self.render(missing)
                for n in missing:
                    self._frames[n]["time_s"] = float(self.data.time)
        out = {}
        for c in self.spec.cameras:
            frame = self._frames.get(c.name)
            if (
                frame is None
                or not include_arrays
                or c.name not in self.requested_cameras
            ):
                out[c.name] = dict(tick=None, time_s=None, fresh=False, omitted=True)
            else:
                out[c.name] = {
                    **frame,
                    "rgb": frame["rgb"].copy(),
                    "fresh": frame["tick"] == self.tick,
                }
        return out

    def _ensure_renderer(self):
        if self._renderer is not None or self.renderer_kind is None:
            return self._renderer
        if self.renderer_kind != "blender":
            return TaskWorld._ensure_renderer(self)
        from caesrbench.tasks.c3_common.blender_bridge import CameraGroupRenderer
        from .rendering import export_meshes

        self.mesh_temp = tempfile.TemporaryDirectory(prefix="d92-render-meshes-")
        import copy
        render_model = copy.copy(self.model)
        meshes = export_meshes(render_model, self.mesh_temp.name)
        for g in range(render_model.ngeom):
            if render_model.geom_matid[g] >= 0:
                render_model.geom_rgba[g] = render_model.mat_rgba[render_model.geom_matid[g]]
        self._renderer = CameraGroupRenderer(
            render_model,
            {c.name: (c.width, c.height) for c in self.spec.cameras},
            workers=4,
            style=self.style,
            mesh_dir=meshes,
            geom_filter=lambda m, g: m.geom_group[g] != 3,
            blender=self.blender,
            env=self.blender_env,
            depth_mode="none",
            eevee_samples=self.eevee_samples,
            # Four persistent camera workers share an eight-CPU budget.
            rgb_format="TARGA_RAW",
        )
        return self._renderer

    def close(self):
        TaskWorld.close(self)
        if self.mesh_temp is not None:
            self.mesh_temp.cleanup()
            self.mesh_temp = None

    def select_case(self, case):
        from .family import case_names

        if case not in case_names():
            raise ValueError("Unknown case")
        self.close()
        self.case = case
        self.task = PassageTask(case)
        self.sensors = Instruments(self.task.world)
        self._frames = {}
        self._pending_frames = {}

    def public_case(self):
        from .family import public_case

        return public_case(self.task.case)

    def feedback(self):
        from .task import FAILURES

        r = self.task.score()
        reason = self.task.failure
        failure = dict(FAILURES[reason]) if reason else None
        if reason == "outside_passage":
            failure["affected"] = self.task.monitor.logic.last.get(
                "outside_entities", ["robot or box"]
            )
        if reason == "environment_support":
            failure["affected"] = [
                name
                for i, name in enumerate(("robot", "box"))
                if self.task.monitor.logic.support_window[i] + 1e-10 >= 0.5
            ]
        return dict(
            score=r["score"],
            success=r["success"],
            subgoals=r["subgoals"],
            efficiency_score=r["efficiency_score"],
            branch_valid=reason is None,
            reasons=[reason] if reason else [],
            terminated=bool(reason),
            termination_reason=reason,
            failure=failure,
            task_status="failed" if reason else "arrived" if r["success"] else "active",
            executed_actions=self.tick,
            physics_time_s=float(self.data.time),
            recovery=(
                "dev may rewind/reset; final evaluation cannot recover"
                if reason
                else None
            ),
        )


def public_robot_model():
    return MODEL


World.execution_time_s = property(lambda self: float(self.data.time))
World.validate_observation_options = staticmethod(validate_observation_options)


from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    out = json.loads((ASSETS / "public_rules.json").read_text())
    out["profile"] = PROFILE
    return out


POLICY_TEMPLATE = "\"\"\"Protocol example: holds for one tick, then stops. Replace with your controller.\"\"\"\nfrom c3_policy_sdk import serve\n\nclass Policy:\n    def __init__(self, public_root, case, seed):\n        self.case = case\n        self.ticks = 0\n\n    def act(self, observation):\n        if self.ticks >= 1:\n            return None\n        self.ticks += 1\n        return {'velocity': [0.,0.,0.], 'upper_targets': observation['upper_command_rad']}\n\nif __name__ == '__main__':\n    serve(Policy)\n"
SIMULATOR_SOURCE_FILES = [
    "__init__.py",
    "blender_style.py",
    "evaluation.py",
    "family.py",
    "geometry.py",
    "interface.py",
    "locomotion.py",
    "observation_options.py",
    "policy_eval.py",
    "rendering.py",
    "scene.py",
    "sensors.py",
    "task.py",
]
configure(globals())
