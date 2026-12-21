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
from .scene import ASSETS, PALM_POS, PALM_R, CONTROL_DT
from .task import Case, case_names, development_names, public_case, metadata, SUBGOALS

TASK_ID = "D9.1"
CONTENT_VERSION = '2026-11-01-short-process-r1'
PROFILE = "d91-inhand-policy"
STYLE = str(Path(__file__).with_name("blender_style.py"))
SPEC = SharedSpec(
    task_id="D9.1",
    profile="d91-inhand-policy",
    control_dt_s=0.02,
    physics_dt_s=0.0001,
    actions=(
        ActionField(
            name="joint_targets_rad",
            size=16,
            low=(
                -0.47,
                -0.196,
                -0.174,
                -0.227,
                -0.47,
                -0.196,
                -0.174,
                -0.227,
                -0.47,
                -0.196,
                -0.174,
                -0.227,
                0.263,
                -0.105,
                -0.189,
                -0.162,
            ),
            high=(
                0.47,
                1.61,
                1.709,
                1.618,
                0.47,
                1.61,
                1.709,
                1.618,
                0.47,
                1.61,
                1.709,
                1.618,
                1.396,
                1.163,
                1.644,
                1.719,
            ),
            unit="rad",
            description="ff, mf, rf, th; four joints per digit, proximal to distal; finite position servos",
            rate_limit=1.0,
            response_tau_s=None,
            allowed_values=None,
        ),
    ),
    instruments=(
        InstrumentField(
            name="joint_position_rad", size=16, unit="rad", description="", kind="float"
        ),
        InstrumentField(
            name="joint_velocity_rad_s",
            size=16,
            unit="rad/s",
            description="",
            kind="float",
        ),
        InstrumentField(
            name="joint_target_rad",
            size=16,
            unit="rad",
            description="Current slew-limited servo target",
            kind="float",
        ),
        InstrumentField(
            name="actuator_torque_nm", size=16, unit="N*m", description="", kind="float"
        ),
        InstrumentField(
            name="tactile_normal_n",
            size=5,
            unit="N",
            description="Sum of local normal contact force at ff/mf/rf/th tip collision surfaces and palm; all contact sources included, no identities",
            kind="float",
        ),
    ),
    cameras=(
        CameraSpec(
            name="left",
            width=640,
            height=480,
            fovy_deg=48,
            mount_body="world",
            every_ticks=5,
            depth=False,
            description="",
        ),
        CameraSpec(
            name="right",
            width=640,
            height=480,
            fovy_deg=48,
            mount_body="world",
            every_ticks=5,
            depth=False,
            description="",
        ),
        CameraSpec(
            name="south",
            width=640,
            height=480,
            fovy_deg=48,
            mount_body="world",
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
PUBLIC_GOAL = "Start with open fingers and the object resting on the palm. Turn the bright blue face UP (+world Z) and its arrow NORTH (+world X), then hold for 2 s. East is -world Y; west is +world Y. The same target applies to every case; only the non-blue upward face and world-vertical rotation change. Submit one reusable policy."
from caesrbench.tasks.c3_common.current_scoring import final_action_limit
POLICY_CASE_TICKS = final_action_limit(TASK_ID)
STARTUP_STACK_DIAGNOSTICS = True
CAPTURE_SERVICE_DIAGNOSTICS = True
RENDER_STARTUP_ATTEMPTS = 3
RENDER_PREFLIGHT = True
RENDER_PREFLIGHT_SECONDS = 180
SIMULATOR_SOURCE_MAX_BYTES = 67108864
PUBLIC_BODIES = [
    "palm",
    "ff_base",
    "ff_proximal",
    "ff_medial",
    "ff_distal",
    "ff_tip",
    "mf_base",
    "mf_proximal",
    "mf_medial",
    "mf_distal",
    "mf_tip",
    "rf_base",
    "rf_proximal",
    "rf_medial",
    "rf_distal",
    "rf_tip",
    "th_base",
    "th_proximal",
    "th_medial",
    "th_distal",
    "th_tip",
]
PUBLIC_WORLD_GEOMS = []
BUDGET_STATUS = "current candidate; reference solutions and model runs deferred"
PUBLIC_FILES = {
    name: ASSETS / relative
    for name, relative in {
        "target_left.png": "public/target_left.png",
        "target_right.png": "public/target_right.png",
        "target_south.png": "public/target_south.png",
    }.items()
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
    style = STYLE
    defer_blender_frames = True

    def __init__(self, case="dev_1", task=None, **kw):
        self._mesh_dir = None
        TaskWorld.__init__(self, task or Case(case), **kw)

    def select_case(self, case):
        if case not in case_names():
            raise ValueError("Unknown case")
        self.close()
        self.task = Case(case)
        self._frames = {}
        self._pending_frames = {}

    def apply(self, row):
        self.task.step(row)

    def instruments(self):
        w = self.task.world
        m, d = (w.m, w.d)
        names = ("ff_tip", "mf_tip", "rf_tip", "th_tip", "palm")
        ids = {m.body(n).id: i for i, n in enumerate(names)}
        touch = np.zeros(5)
        for i, c in enumerate(d.contact):
            force = np.zeros(6)
            mujoco.mj_contactForce(m, d, i, force)
            for g in (c.geom1, c.geom2):
                b = m.geom_bodyid[g]
                if b in ids:
                    touch[ids[b]] += max(0, float(force[0]))
        return dict(
            joint_position_rad=d.qpos[w.qa].tolist(),
            joint_velocity_rad_s=d.qvel[w.va].tolist(),
            joint_target_rad=w.target.tolist(),
            actuator_torque_nm=d.actuator_force.tolist(),
            tactile_normal_n=touch.tolist(),
        )

    def public_case(self):
        return public_case(self.task)

    def feedback(self):
        result = self.task.score()
        s = self.task.sample()
        reasons = []
        if self.task.invalid_reason:
            reasons.append(self.task.invalid_reason)
        if not s["held"]:
            reasons.append("not_legally_supported")
        if not s["flip"]:
            reasons.append("blue_face_not_up")
        if not s["target"]:
            reasons.append("target_orientation_not_met")
        if not result["subgoals"]["stable"]["credit"]:
            reasons.append("final_stability_window_not_met")
        return dict(
            score=result["score"],
            success=result["success"],
            subgoals=result["subgoals"],
            efficiency_score=result["efficiency_score"],
            branch_valid=self.task.invalid_reason is None,
            reasons=reasons,
            terminated=False,
            termination_reason=None,
        )

    def _ensure_renderer(self):
        if self._renderer is not None or self.renderer_kind != "blender":
            return TaskWorld._ensure_renderer(self)
        m = self.model
        self._mesh_dir = Path(tempfile.mkdtemp(prefix="d91_mesh_"))
        for i in range(m.nmesh):
            vs = m.mesh_vert[m.mesh_vertadr[i] : m.mesh_vertadr[i] + m.mesh_vertnum[i]]
            fs = m.mesh_face[m.mesh_faceadr[i] : m.mesh_faceadr[i] + m.mesh_facenum[i]]
            (self._mesh_dir / (m.mesh(i).name + ".obj")).write_text(
                "".join(("v " + " ".join(map(str, v)) + "\n" for v in vs))
                + "".join(
                    ("f " + " ".join((str(int(v) + 1) for v in f)) + "\n" for f in fs)
                )
            )
        self._renderer = BlenderRenderer(
            m,
            {c.name: (c.width, c.height) for c in self.spec.cameras},
            style=self.style,
            blender=self.blender,
            env=self.blender_env,
            eevee_samples=self.eevee_samples,
            mesh_dir=self._mesh_dir,
            depth_mode="none",
            geom_filter=lambda m, g: m.geom_group[g] != 3,
            render_threads=4,
            process_threads=4,
            shader_cache_dir=Path(tempfile.gettempdir()) / "d91-shader-cache-v3",
        )
        return self._renderer

    def close(self):
        TaskWorld.close(self)
        if self._mesh_dir is not None:
            shutil.rmtree(self._mesh_dir, ignore_errors=True)
            self._mesh_dir = None


from .preflight import check_renderer as renderer_preflight


from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    out = json.loads((ASSETS / "public_rules.json").read_text())
    out["profile"] = PROFILE
    return out


POLICY_TEMPLATE = "from c3_policy_sdk import serve\nclass Policy:\n def __init__(self,public_root,case,seed):pass\n def act(self,observation):return None\nif __name__=='__main__':serve(Policy)\n"
SIMULATOR_SOURCE_FILES = [
    "__init__.py",
    "blender_style.py",
    "interface.py",
    "policy_eval.py",
    "preflight.py",
    "scene.py",
    "task.py",
]
configure(globals())
