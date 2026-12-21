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
from .scene import Case, THRUSTERS, THRUST, MASS, INERTIA, DT, CONTROL_DT
from .task import DockingTask, contract, SUBGOALS, MIN_USABLE_FUEL_KG, FUEL_TOLERANCE_KG
from .family import development_cases, held_out_cases, case_by_name, describe

TASK_ID = "D9.3"
CONTENT_VERSION = '2026-11-01-short-process-r1'
PROFILE = "d93-docking-policy"
STYLE = str(Path(__file__).with_name("blender_style.py"))
SPEC = SharedSpec(
    task_id="D9.3",
    profile="d93-docking-policy",
    control_dt_s=0.1,
    physics_dt_s=0.002,
    actions=(
        ActionField(
            name="pulse_s",
            size=12,
            low=(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
            high=(0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1),
            unit="s",
            description="12 simultaneous-start on-times; nonzero >=10ms, 2ms quantum",
            rate_limit=None,
            response_tau_s=None,
            allowed_values=(
                0.0,
                0.01,
                0.012,
                0.014,
                0.016,
                0.018,
                0.02,
                0.022,
                0.024,
                0.026,
                0.028,
                0.03,
                0.032,
                0.034,
                0.036,
                0.038,
                0.04,
                0.042,
                0.044,
                0.046,
                0.048,
                0.05,
                0.052,
                0.054,
                0.056,
                0.058,
                0.06,
                0.062,
                0.064,
                0.066,
                0.068,
                0.07,
                0.072,
                0.074,
                0.076,
                0.078,
                0.08,
                0.082,
                0.084,
                0.086,
                0.088,
                0.09,
                0.092,
                0.094,
                0.096,
                0.098,
                0.1,
            ),
        ),
        ActionField(
            name="lock",
            size=1,
            low=(0,),
            high=(1,),
            unit="boolean number",
            description="0 opens / 1 closes both station port jaw sets; finite-force servos, no pose trigger",
            rate_limit=None,
            response_tau_s=None,
            allowed_values=(0, 1),
        ),
    ),
    instruments=(
        InstrumentField(
            name="attitude_wxyz",
            size=4,
            unit="unit quaternion",
            description="Ideal own inertial attitude star tracker",
            kind="float",
        ),
        InstrumentField(
            name="angular_rate_rad_s",
            size=3,
            unit="rad/s",
            description="Ideal body IMU gyro",
            kind="float",
        ),
        InstrumentField(
            name="specific_force_m_s2",
            size=3,
            unit="m/s2",
            description="Ideal body IMU at COM; no gravity",
            kind="float",
        ),
        InstrumentField(
            name="ranges_m",
            size=9,
            unit="m",
            description="3x3 rays at +/-5 degrees from forward camera; 1mm quantization; -1 is no return",
            kind="float",
        ),
        InstrumentField(
            name="fuel_kg",
            size=1,
            unit="kg",
            description="Constant-mass short-duration propellant bookkeeping",
            kind="float",
        ),
        InstrumentField(
            name="last_pulses_s",
            size=12,
            unit="s",
            description="Actual actuator on-times of previous tick",
            kind="float",
        ),
        InstrumentField(
            name="ring_contact",
            size=1,
            unit="bool",
            description="Local docking ring contact switch; no object ID",
            kind="bool",
        ),
        InstrumentField(
            name="jaw_position_m",
            size=6,
            unit="m",
            description="1mm-quantized joint encoders via mechanism link: A0,A1,A2,B0,B1,B2; not capture confirmation",
            kind="float",
        ),
        InstrumentField(
            name="port_slide_m",
            size=2,
            unit="m",
            description="1mm-quantized compliant slide encoders via mechanism link: A,B",
            kind="float",
        ),
        InstrumentField(
            name="lock_command",
            size=1,
            unit="bool",
            description="Last commanded lock state; not proof of connection",
            kind="bool",
        ),
    ),
    cameras=(
        CameraSpec(
            name="left",
            width=640,
            height=480,
            fovy_deg=60.0,
            mount_body="vehicle",
            every_ticks=5,
            depth=False,
            description="",
        ),
        CameraSpec(
            name="right",
            width=640,
            height=480,
            fovy_deg=60.0,
            mount_body="vehicle",
            every_ticks=5,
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
PUBLIC_GOAL = "Approach selected port A/B, align, physically capture and retain a stable lock for final 2 s. Use declared sensors and the feedback enabled in feedback.json; submit one frozen policy for all six cases."
from caesrbench.tasks.c3_common.current_scoring import final_action_limit
POLICY_CASE_TICKS = final_action_limit(TASK_ID)
REDACT_ROOT_POSE = True
PUBLIC_BODIES = ["vehicle"]
PUBLIC_WORLD_GEOMS = []
BUDGET_STATUS = "engineering acceptance; reference solutions, model runs and difficulty grading excluded by user; solvability not certified"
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

    def _initialize_scene(self, task=None, case=None, **kw):
        if isinstance(case, str):
            case = case_by_name(case)
        TaskWorld.__init__(
            self, task or DockingTask(case or development_cases()[0]), **kw
        )

    def __init__(self, task=None, case=None, **kw):
        if isinstance(case, str):
            case = case_by_name(case)
        self._initialize_scene(
            task=task or DockingTask(case or development_cases()[0]), **kw
        )

    @property
    def model(self):
        return self.task.world.m

    @property
    def data(self):
        return self.task.world.d

    def select_case(self, case):
        if isinstance(case, str):
            case = case_by_name(case)
        self.close()
        self.task = DockingTask(case)
        self._frames = {}
        self._pending_frames = {}

    def public_case(self):
        return describe(self.task.case)

    def apply(self, row):
        if len(row) != 13 or row[-1] not in (0, 1):
            raise ValueError("13 action values required")
        self.task.step(row[:12], bool(row[12]))

    def instruments(self):
        w = self.task.world
        o = w.observe()
        R = w.d.xmat[w.vehicle].reshape(3, 3)
        origin = w.d.cam_xpos[w.m.camera("left").id]
        ranges = []
        for b in [-5.0, 0.0, 5.0]:
            for a in [-5.0, 0.0, 5.0]:
                ray = np.array(
                    [-1.0, math.tan(math.radians(a)), math.tan(math.radians(b))]
                )
                ray = R @ (ray / np.linalg.norm(ray))
                gid = np.array([-1], dtype=np.int32)
                dist = mujoco.mj_ray(w.m, w.d, origin, ray, None, 1, w.vehicle, gid)
                ranges.append(round(float(dist), 3) if 0 <= dist <= 20 else -1.0)
        return dict(
            attitude_wxyz=o["star_tracker_wxyz"],
            angular_rate_rad_s=o["gyro"],
            specific_force_m_s2=o["accelerometer"],
            ranges_m=ranges,
            fuel_kg=o["fuel_kg"],
            last_pulses_s=o["last_pulses_s"],
            ring_contact=o["contact"],
            lock_command=o["lock_command"],
            jaw_position_m=[
                round(float(x), 3) for port in ("A", "B") for x in w.jaws(port)
            ],
            port_slide_m=[
                round(float(w.d.qpos[w.m.joint("compliance_" + port).qposadr[0]]), 3)
                for port in ("A", "B")
            ],
        )

    def _ensure_renderer(self):
        if self._renderer is not None or self.renderer_kind is None:
            return self._renderer
        if self.renderer_kind != "blender":
            return TaskWorld._ensure_renderer(self)
        from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer

        self._renderer = BlenderRenderer(
            self.model,
            {c.name: (c.width, c.height) for c in self.spec.cameras},
            style=self.style,
            blender=self.blender,
            env=self.blender_env,
            depth_mode="none",
            eevee_samples=self.eevee_samples,
            render_threads=4,
            process_threads=4,
        )
        return self._renderer

    def feedback(self):
        s = self.task.score()
        p = self.task.world.predicates()
        reasons = []
        if self.task.failure:
            reasons.append(self.task.failure)
        if not p[0]:
            reasons.append("selected_port_alignment_not_met")
        if not p[1]:
            reasons.append("selected_port_capture_not_met")
        if not s["subgoals"]["stable_lock"]["credit"]:
            reasons.append("final_stable_lock_window_not_met")
        return dict(
            score=s["score"],
            success=s["success"],
            subgoals=s["subgoals"],
            efficiency_score=s["efficiency_score"],
            branch_valid=not bool(self.task.failure),
            reasons=reasons,
            terminated=bool(self.task.failure),
            termination_reason=self.task.failure,
            fuel_exhausted=self.task.fuel_exhausted,
        )


def public_robot_model():
    # Static body-local specification only. No current pose or case initialization.
    return dict(
        schema_version="d93-own-model-v1",
        body="vehicle",
        mass_kg=MASS,
        inertia_diagonal_kg_m2=INERTIA.tolist(),
        bus_half_m=[0.65, 0.55, 0.55],
        docking_ring_center_body_m=[-1.05, 0, 0],
        docking_ring_outer_radius_m=0.43,
        thrusters=[
            dict(
                id=i,
                position_body_m=r.tolist(),
                direction_body=f.tolist(),
                force_N=THRUST,
            )
            for i, (r, f) in enumerate(THRUSTERS)
        ],
    )


def public_camera_calibration():
    return {
        "schema_version": "d93-body-cameras-v1",
        "body": "vehicle",
        "cameras": {
            c.name: dict(
                intrinsics=c.intrinsics(),
                position_body_m=[-0.75, 0.22 if c.name == "left" else -0.22, 0.68],
                right_body=[0, 1, 0],
                up_body=[0, 0, 1],
                forward_body=[-1, 0, 0],
                period_s=0.5,
            )
            for c in SPEC.cameras
        },
    }


from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    out = json.loads((ASSETS / "public_rules.json").read_text())
    out["profile"] = PROFILE
    out["scoring"] = contract().metadata()
    return out


POLICY_TEMPLATE = "from c3_policy_sdk import serve\nclass Policy:\n def __init__(self,public_root,case,seed):pass\n def act(self,observation):return None\nif __name__=='__main__':serve(Policy)\n"
SIMULATOR_SOURCE_FILES = [
    "__init__.py",
    "blender_style.py",
    "family.py",
    "interface.py",
    "policy_eval.py",
    "scene.py",
    "task.py",
    "visual_geometry.py",
    "visual_assembly.py",
]
configure(globals())
