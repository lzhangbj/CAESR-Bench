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
from .task import Task, SUBGOALS, WEIGHTS
from .family import CASES, DEV_CASES

TASK_ID = "D9.4"
CONTENT_VERSION = '2026-11-01-short-process-r1'
PROFILE = "d94-slung-load-policy"
STYLE = str(Path(__file__).with_name("blender_style.py"))
SPEC = SharedSpec(
    task_id="D9.4",
    profile="d94-slung-load-policy",
    control_dt_s=0.02,
    physics_dt_s=0.002,
    actions=(
        ActionField(
            name="motor_rpm",
            size=4,
            low=(0.0, 0.0, 0.0, 0.0),
            high=(9000.0, 9000.0, 9000.0, 9000.0),
            unit="rpm",
            description="Four rotor speed targets in published motor order",
            rate_limit=None,
            response_tau_s=0.04,
            allowed_values=None,
        ),
        ActionField(
            name="release",
            size=1,
            low=(0.0,),
            high=(1.0,),
            unit="flag",
            description="Irreversible hook release; repeated 1 is idempotent",
            rate_limit=None,
            response_tau_s=None,
            allowed_values=(0, 1),
        ),
    ),
    instruments=(
        InstrumentField(
            name="imu_quaternion",
            size=4,
            unit="wxyz",
            description="Body attitude",
            kind="float",
        ),
        InstrumentField(
            name="imu_gyro",
            size=3,
            unit="rad/s",
            description="Body angular rate",
            kind="float",
        ),
        InstrumentField(
            name="imu_acceleration",
            size=3,
            unit="m/s2",
            description="Specific force at hook IMU",
            kind="float",
        ),
        InstrumentField(
            name="altitude",
            size=1,
            unit="m",
            description="Barometric altitude; idealized vertical channel",
            kind="float",
        ),
        InstrumentField(
            name="odometry",
            size=3,
            unit="m",
            description="Position with unknown bounded initial bias and drift; not truth position",
            kind="float",
        ),
        InstrumentField(
            name="cable_tension",
            size=1,
            unit="N",
            description="Nonnegative hook axial load",
            kind="float",
        ),
        InstrumentField(
            name="motor_speed",
            size=4,
            unit="rpm",
            description="Actual motor speeds",
            kind="float",
        ),
        InstrumentField(
            name="voltage",
            size=1,
            unit="V",
            description="Declared ideal constant 22.2 V supply",
            kind="float",
        ),
        InstrumentField(
            name="hook_released",
            size=1,
            unit="flag",
            description="Release latch state",
            kind="bool",
        ),
    ),
    cameras=(
        CameraSpec(
            name="forward",
            width=640,
            height=360,
            fovy_deg=72.0,
            mount_body="drone",
            every_ticks=10,
            depth=False,
            description="",
        ),
        CameraSpec(
            name="downward",
            width=640,
            height=360,
            fovy_deg=85.0,
            mount_body="drone",
            every_ticks=10,
            depth=False,
            description="",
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
PUBLIC_GOAL = "Carry the suspended box through gates 01, 02, 03 in order; place the complete box inside the marked platform area, release only after support, and climb clear while the box remains stable."
from caesrbench.tasks.c3_common.current_scoring import final_action_limit
POLICY_CASE_TICKS = final_action_limit(TASK_ID)
REDACT_ROOT_POSE = True
RENDER_PREFLIGHT = True
RENDER_PREFLIGHT_SECONDS = 600
PUBLIC_BODIES = ["drone"]
PUBLIC_WORLD_GEOMS = []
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
    style = STYLE
    defer_blender_frames = True

    def _ensure_base_renderer(self):
        if self._renderer is None and self.renderer_kind == "blender":
            from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer

            self._renderer = BlenderRenderer(
                self.model,
                {c.name: (c.width, c.height) for c in SPEC.cameras},
                style=self.style,
                blender=self.blender,
                env=self.blender_env,
                depth_mode="none",
                eevee_samples=8,
                process_threads=4,
                render_threads=4,
            )
        return (
            self._renderer
            if self._renderer is not None
            else TaskWorld._ensure_renderer(self)
        )

    def __init__(self, case="dev_1", **kw):
        TaskWorld.__init__(self, Task(case), **kw)

    @property
    def case(self):
        return self.task.case

    def select_case(self, case):
        self.close()
        self.task = Task(case)
        self._frames = {}
        self._pending_frames = {}

    def public_case(self):
        return dict(name=self.case, goal=PUBLIC_GOAL)

    def apply(self, row):
        self.task.step(SPEC.validate_action(SPEC.action_dict(row)))

    def instruments(self):
        o = self.task.world.observation()
        return dict(
            imu_quaternion=o["imu"]["quaternion"],
            imu_gyro=o["imu"]["gyro"],
            imu_acceleration=o["imu"]["specific_force"],
            altitude=[o["barometric_altitude"]],
            odometry=o["odometry"],
            cable_tension=[o["cable_tension"]],
            motor_speed=o["motor_rpm"],
            voltage=[o["battery_voltage"]],
            hook_released=[o["hook_released"]],
        )

    def _ensure_renderer(self):
        if self._renderer is None and self.renderer_kind == "blender":
            import tempfile
            from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer

            self._renderer = BlenderRenderer(
                self.model,
                {c.name: (c.width, c.height) for c in SPEC.cameras},
                style=self.style,
                blender=self.blender,
                env=self.blender_env,
                depth_mode="none",
                eevee_samples=8,
                process_threads=4,
                render_threads=4,
                shader_cache_dir=Path(tempfile.gettempdir())
                / "d94-blender-shader-cache-v4",
            )
        return (
            self._renderer
            if self._renderer is not None
            else self._ensure_base_renderer()
        )

    def reset(self):
        TaskWorld.reset(self)
        self.task.world.rope_pose()
        mj.mj_forward(self.model, self.data)

    def step(self, row):
        TaskWorld.step(self, row)
        mj.mj_forward(self.model, self.data)

    def feedback(self):
        s = self.task.score()
        reasons = list(self.task.judge.invalid)
        reasons += [
            name + "_not_met"
            for name, value in s["subgoals"].items()
            if not value["credit"]
        ]
        j = self.task.judge
        window = j.window
        full = bool(window and window[-1][0] - window[0][0] >= 1.9999)
        details = dict(
            hook_released=bool(self.task.world.released),
            release_valid=bool(j.release_valid),
            cargo_stable_final_window=full and all((x[2] for x in window)),
            aircraft_clear_final_window=full and all((x[3] for x in window)),
        )
        if not details["hook_released"]:
            reasons.append("hook_still_attached")
        if not details["cargo_stable_final_window"]:
            reasons.append("cargo_final_stability_window_not_met")
        if not details["aircraft_clear_final_window"]:
            reasons.append("aircraft_final_clearance_window_not_met")
        return dict(
            score=s["score"],
            score_delta=0.0,
            success=s["success"],
            subgoals=s["subgoals"],
            efficiency_score=s["efficiency_score"],
            branch_valid=not bool(self.task.failure),
            reasons=reasons,
            details=details,
            terminated=bool(self.task.terminated),
            termination_reason=self.task.failure,
        )


def public_robot_model():
    from caesrbench.tasks.c3_common.public_model import export_model

    w = World(renderer=None)
    try:
        result = export_model(w.model, PUBLIC_BODIES)
        root = result["bodies"]["drone"]
        root.pop("pos_in_parent_m", None)
        root.pop("quat_in_parent_wxyz", None)
        result["note"] = (
            "Robot-local geometry; root world placement deliberately omitted."
        )
        return result
    finally:
        w.close()


from .preflight import check_renderer as renderer_preflight


from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    out = json.loads((ASSETS / "public_rules.json").read_text())
    out["profile"] = PROFILE
    return out


POLICY_TEMPLATE = "from c3_policy_sdk import serve\nclass Policy:\n    def __init__(self, public_root, case, seed): pass\n    def act(self, observation):\n        # Protocol-only example; None stops at the current state.\n        return None\nif __name__ == '__main__': serve(Policy)\n"
SIMULATOR_SOURCE_FILES = [
    "__init__.py",
    "blender_style.py",
    "evaluation.py",
    "family.py",
    "initialization.py",
    "interface.py",
    "policy_eval.py",
    "preflight.py",
    "scene.py",
    "task.py",
]
configure(globals())
