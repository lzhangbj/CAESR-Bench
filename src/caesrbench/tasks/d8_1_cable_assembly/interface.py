"""Current D8.1 interface. One implementation and one registered task contract."""

import json, math, shutil, tempfile, time

from copy import deepcopy

from pathlib import Path

import numpy as np

from caesrbench.tasks.c3_common.interface_spec import spec_from_dict

from caesrbench.tasks.c3_common.d9_shared import SharedSpec

from caesrbench.tasks.c3_common.d8_gateway import Gateway as _Gateway

from caesrbench.tasks.c3_common.task_world import TaskWorld

from caesrbench.tasks.c3_common.public_model import export_model

HERE = Path(__file__).resolve().parent

ROOT = HERE.parents[3]
CONTRACT_PATH = HERE / 'contract.json'
if not CONTRACT_PATH.is_file():
    CONTRACT_PATH = HERE / 'assets/_contract.json'
_CONTRACT = json.loads(CONTRACT_PATH.read_text())

TASK_ID = 'D8.1'

PROFILE = 'd81-cable-assembly-offline-dev-v7'

CONTENT_VERSION = '2026-11-01-short-process-r1'

D8_SHARED_PROTOCOL = 'd8-fixed-actions-v1'

ACTIVE_STAGE_SECONDS = 6000

from caesrbench.tasks.c3_common.current_scoring import final_action_limit
FINAL_MAX_TICKS = final_action_limit(TASK_ID)

FINAL_EVALUATION_SECONDS = 6000

FINAL_REPLAY_ONCE = True

UNBOUNDED_ACTION_BYTES = True

DEVELOPMENT_WALL_ONLY = True

BUDGET_STATUS = 'engineering candidate; qualification incomplete'

PUBLIC_GOAL = ('Place cable inside both A and B slots in either order, seat the plug and physically lock its collar. '
 'Four current checkpoints earn partial credit. No release or hold required. Submit fixed actions for fresh '
 'replay.')

INFORMATION_BOUNDARY = 'Declared sensors and configured feedback; no runtime total/efficiency score or private diagnostics.'

FINALIZATION_GUIDANCE = ('Export current branch; validate and explicitly submit fixed action data before deadline. No automatic '
 'hold or submission; invalid submissions may be corrected.')

AGENT_INSTRUCTIONS = ('Place cable inside both A and B slots in either order, seat the plug and physically lock its collar. '
 'Four current checkpoints earn partial credit. No release or hold required. Submit fixed actions for fresh '
 'replay. Read TASK.md, INTERFACE.md and EVALUATION.md for all thresholds, units, windows and failure '
 'rules. Develop a fixed action sequence in one deterministic scene. Final evaluation replays only the '
 'frozen actions from a fresh initial state. Use observe, step, execute, reset, get_time and '
 'export_actions. Batches return only the last actually executed observation and counts. Success does '
 'not stop execution; later actions can change the result. end_episode stops the current branch without '
 'advancing or submitting. Rewind is available only when feedback.json enables allow_rewind; it '
 'restores simulator/controller/sensor/scoring history and truncates the branch, not program memory, '
 'files or elapsed wall time. Final replay forbids reset/rewind. Sensors/basic execution '
 'receipts/interface errors are always supplied. feedback.json declares the fixed run switches: '
 'task_success controls overall success, task_progress controls checkpoint states, '
 'task_failure_details controls categorical failure explanations. Optional missing fields mean '
 'unavailable, not false or zero. All numerical scores and their deltas are never returned. Failure '
 'explanations never append measured force, distance, pose, excess or private substep timestamps. '
 'Public rule constants remain available. Development has only the wall-clock budget in budget.json. '
 'Reminders every 20 minutes and at 10 minutes remaining; get_time reports actual remaining time. Use '
 'the last 10 minutes to package, briefly validate and explicitly submit. Save submission.json, the '
 'declared actions JSON and optional summary.md. public_check checks format only; host submit validates '
 'and freezes data, ends development on acceptance, and permits correction after rejection before '
 'deadline. There is no automatic submission or added hold. No run_policy, policy callbacks or final '
 'program execution. Final maximum: 20000 complete actions. Numerical/infrastructure faults are invalid '
 'runs, not task zeros.')

SIMULATOR_SOURCE_MAX_BYTES = 134217728

PUBLIC_DOCS_ROOT = ROOT / 'doc/release/task_spec' / TASK_ID

PUBLIC_CLIENT_FILE = HERE.parent / 'c3_common/d8_client.py'

PUBLIC_SDK_EXAMPLE_FILE = HERE / 'sdk_example.py'

STYLE = str(HERE / 'visual_workcell.py')

SPEC = SharedSpec(**vars(spec_from_dict(_CONTRACT['interface'])))

_PUBLIC_SPEC = _CONTRACT['scene']

from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    from caesrbench.tasks.c3_common.current_scoring import public_scoring
    out = deepcopy(_PUBLIC_SPEC)
    out['scoring'] = public_scoring(TASK_ID, out['scoring'])
    return out

PUBLIC_FILES = {'PANDA_LICENSE.txt': ROOT / 'data/d8/assets/panda/franka_emika_panda/LICENSE',
'mechanics.png': ROOT / 'doc/release/task_spec/D8.1/public/mechanics.png',
'mechanics.svg': ROOT / 'doc/release/task_spec/D8.1/public/mechanics.svg'}

SIMULATOR_ASSET_FILES = {'wonik_allegro/left_hand.xml': ROOT / 'data/d8/assets/panda/wonik_allegro/left_hand.xml',
'wonik_allegro/right_hand.xml': ROOT / 'data/d8/assets/panda/wonik_allegro/right_hand.xml',
'wonik_allegro/LICENSE': ROOT / 'data/d8/assets/panda/wonik_allegro/LICENSE',
'wonik_allegro/README.md': ROOT / 'data/d8/assets/panda/wonik_allegro/README.md',
'franka_emika_panda/panda_nohand.xml': ROOT / 'data/d8/assets/panda/franka_emika_panda/panda_nohand.xml',
'franka_emika_panda/LICENSE': ROOT / 'data/d8/assets/panda/franka_emika_panda/LICENSE',
'franka_emika_panda/README.md': ROOT / 'data/d8/assets/panda/franka_emika_panda/README.md',
'franka_emika_panda/assets/link0.stl': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link0.stl',
'franka_emika_panda/assets/link0_0.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link0_0.obj',
'franka_emika_panda/assets/link0_1.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link0_1.obj',
'franka_emika_panda/assets/link0_10.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link0_10.obj',
'franka_emika_panda/assets/link0_11.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link0_11.obj',
'franka_emika_panda/assets/link0_2.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link0_2.obj',
'franka_emika_panda/assets/link0_3.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link0_3.obj',
'franka_emika_panda/assets/link0_4.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link0_4.obj',
'franka_emika_panda/assets/link0_5.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link0_5.obj',
'franka_emika_panda/assets/link0_7.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link0_7.obj',
'franka_emika_panda/assets/link0_8.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link0_8.obj',
'franka_emika_panda/assets/link0_9.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link0_9.obj',
'franka_emika_panda/assets/link1.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link1.obj',
'franka_emika_panda/assets/link1.stl': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link1.stl',
'franka_emika_panda/assets/link2.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link2.obj',
'franka_emika_panda/assets/link2.stl': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link2.stl',
'franka_emika_panda/assets/link3.stl': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link3.stl',
'franka_emika_panda/assets/link3_0.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link3_0.obj',
'franka_emika_panda/assets/link3_1.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link3_1.obj',
'franka_emika_panda/assets/link3_2.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link3_2.obj',
'franka_emika_panda/assets/link3_3.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link3_3.obj',
'franka_emika_panda/assets/link4.stl': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link4.stl',
'franka_emika_panda/assets/link4_0.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link4_0.obj',
'franka_emika_panda/assets/link4_1.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link4_1.obj',
'franka_emika_panda/assets/link4_2.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link4_2.obj',
'franka_emika_panda/assets/link4_3.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link4_3.obj',
'franka_emika_panda/assets/link5_0.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link5_0.obj',
'franka_emika_panda/assets/link5_1.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link5_1.obj',
'franka_emika_panda/assets/link5_2.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link5_2.obj',
'franka_emika_panda/assets/link5_collision_0.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link5_collision_0.obj',
'franka_emika_panda/assets/link5_collision_1.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link5_collision_1.obj',
'franka_emika_panda/assets/link5_collision_2.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link5_collision_2.obj',
'franka_emika_panda/assets/link6.stl': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6.stl',
'franka_emika_panda/assets/link6_0.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_0.obj',
'franka_emika_panda/assets/link6_1.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_1.obj',
'franka_emika_panda/assets/link6_10.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_10.obj',
'franka_emika_panda/assets/link6_11.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_11.obj',
'franka_emika_panda/assets/link6_12.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_12.obj',
'franka_emika_panda/assets/link6_13.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_13.obj',
'franka_emika_panda/assets/link6_14.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_14.obj',
'franka_emika_panda/assets/link6_15.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_15.obj',
'franka_emika_panda/assets/link6_16.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_16.obj',
'franka_emika_panda/assets/link6_2.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_2.obj',
'franka_emika_panda/assets/link6_3.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_3.obj',
'franka_emika_panda/assets/link6_4.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_4.obj',
'franka_emika_panda/assets/link6_5.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_5.obj',
'franka_emika_panda/assets/link6_6.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_6.obj',
'franka_emika_panda/assets/link6_7.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_7.obj',
'franka_emika_panda/assets/link6_8.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_8.obj',
'franka_emika_panda/assets/link6_9.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link6_9.obj',
'franka_emika_panda/assets/link7.stl': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link7.stl',
'franka_emika_panda/assets/link7_0.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link7_0.obj',
'franka_emika_panda/assets/link7_1.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link7_1.obj',
'franka_emika_panda/assets/link7_2.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link7_2.obj',
'franka_emika_panda/assets/link7_3.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link7_3.obj',
'franka_emika_panda/assets/link7_4.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link7_4.obj',
'franka_emika_panda/assets/link7_5.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link7_5.obj',
'franka_emika_panda/assets/link7_6.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link7_6.obj',
'franka_emika_panda/assets/link7_7.obj': ROOT / 'data/d8/assets/panda/franka_emika_panda/assets/link7_7.obj',
'wonik_allegro/assets/base_link.stl': ROOT / 'data/d8/assets/panda/wonik_allegro/assets/base_link.stl',
'wonik_allegro/assets/base_link_left.stl': ROOT / 'data/d8/assets/panda/wonik_allegro/assets/base_link_left.stl',
'wonik_allegro/assets/link_0.0.stl': ROOT / 'data/d8/assets/panda/wonik_allegro/assets/link_0.0.stl',
'wonik_allegro/assets/link_1.0.stl': ROOT / 'data/d8/assets/panda/wonik_allegro/assets/link_1.0.stl',
'wonik_allegro/assets/link_12.0_left.stl': ROOT / 'data/d8/assets/panda/wonik_allegro/assets/link_12.0_left.stl',
'wonik_allegro/assets/link_12.0_right.stl': ROOT / 'data/d8/assets/panda/wonik_allegro/assets/link_12.0_right.stl',
'wonik_allegro/assets/link_13.0.stl': ROOT / 'data/d8/assets/panda/wonik_allegro/assets/link_13.0.stl',
'wonik_allegro/assets/link_14.0.stl': ROOT / 'data/d8/assets/panda/wonik_allegro/assets/link_14.0.stl',
'wonik_allegro/assets/link_15.0.stl': ROOT / 'data/d8/assets/panda/wonik_allegro/assets/link_15.0.stl',
'wonik_allegro/assets/link_15.0_tip.stl': ROOT / 'data/d8/assets/panda/wonik_allegro/assets/link_15.0_tip.stl',
'wonik_allegro/assets/link_2.0.stl': ROOT / 'data/d8/assets/panda/wonik_allegro/assets/link_2.0.stl',
'wonik_allegro/assets/link_3.0.stl': ROOT / 'data/d8/assets/panda/wonik_allegro/assets/link_3.0.stl',
'wonik_allegro/assets/link_3.0_tip.stl': ROOT / 'data/d8/assets/panda/wonik_allegro/assets/link_3.0_tip.stl',
'manifest.json': ROOT / 'data/d8/assets/panda/manifest.json',
'workcell_v7/geometry.blend': HERE / 'workcell_assets/geometry.blend',
'workcell_v7/manifest.json': HERE / 'workcell_assets/manifest.json',
'workcell_v7/collisions.json': HERE / 'workcell_assets/collisions.json',
'workcell_v7/settled_state.npz': HERE / 'workcell_assets/settled_state.npz'}

class Gateway(_Gateway):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, final_max_ticks=FINAL_MAX_TICKS, **kwargs)

import mujoco

from functools import lru_cache

from .control import JointControl

from .task import D81Task

from .scene import World as SceneWorld

from .robot_scene import Spec as SceneSpec

@lru_cache(maxsize=1)
def _robot_fixture():
    return SceneWorld(robots=True, spec=SceneSpec(instrumented=True))

class World(TaskWorld):
    spec = SPEC
    style = STYLE
    defer_blender_frames = True
    @property
    def data(self):return self.task.observation_data

    def apply(self,row):
        values=SPEC.validate_action(SPEC.action_dict(row));self.task.step(values)

    def instruments(self):
        w=self.task.world;m=w.m;d=self.data;out={}
        for side in ['left','right']:
            for kind in ['arm','hand']:
                ids=self.task.control.groups[side][kind];prefix=side+'_'+kind
                out[prefix+'_position']=d.qpos[w.qadr[ids]].tolist();out[prefix+'_velocity']=d.qvel[w.dadr[ids]].tolist();out[prefix+'_effort']=d.actuator_force[ids].tolist();out[prefix+'_servo_target']=d.ctrl[ids].tolist()
            out[side+'_wrist_wrench']=np.r_[d.sensor(side+'_wrist_force').data,d.sensor(side+'_wrist_torque').data].tolist()
            pads={m.body(side+'_hand_'+name).id:i for i,name in enumerate(['positive','negative'])};loads=np.zeros(2)
            for ci,c in enumerate(d.contact):
                for g in [c.geom1,c.geom2]:
                    index=pads.get(int(m.geom_bodyid[g]))
                    if index is not None:
                        force=np.zeros(6);mujoco.mj_contactForce(m,d,ci,force);loads[index]+=max(0.,float(force[0]))
            out[side+'_pad_normal_load']=loads.tolist()
        return out

    def _ensure_renderer(self):
        if self._renderer is not None:return self._renderer
        if self.renderer_kind!='blender':return super()._ensure_renderer()
        import tempfile
        from .rendering import make_renderer
        self._mesh_dir=Path(tempfile.mkdtemp(prefix='d81v5_rgb_'))
        self._renderer=make_renderer(self.model,SPEC.cameras,self._mesh_dir,self.style,self.blender,self.blender_env,self.eevee_samples)
        return self._renderer

    def close(self):
        super().close()
        if self._mesh_dir is not None:shutil.rmtree(self._mesh_dir,ignore_errors=True);self._mesh_dir=None

    def feedback(self):return dict(self.task.score(),terminated=self.terminated,termination_reason=self.termination_reason)

    def public_result(self):return self.feedback()

    def __init__(self, task=None, **kwargs):
        self._mesh_dir = None
        kwargs.setdefault('eevee_samples', 8)
        super().__init__(task or D81Task(), **kwargs)

def public_robot_model(fixture=None):
    fixture=fixture or _robot_fixture()
    m=fixture.m;names=[m.body(i).name for i in range(1,m.nbody) if m.body(i).name.startswith(('left_','right_'))];out=export_model(m,names,['workbench']);meshes={}
    for name,body in out['bodies'].items():
        bid=m.body(name).id;body['inertia_diagonal_kg_m2']=m.body_inertia[bid].tolist();body['inertia_frame_wxyz']=m.body_iquat[bid].tolist()
        # Export the complete collision model, not megabytes of duplicate artwork.
        body['geoms']=[geom for geom in body['geoms'] if geom['collides']]
        for joint in body['joints']:
            jid=m.joint(joint['name']).id;dof=int(m.jnt_dofadr[jid])
            joint.update(armature=float(m.dof_armature[dof]),damping=float(m.dof_damping[dof]),frictionloss=float(m.dof_frictionloss[dof]))
        for geom in body['geoms']:
            if geom['type']=='mesh':
                gid=m.geom(geom['name']).id;mid=int(m.geom_dataid[gid]);key=m.mesh(mid).name;geom['mesh']=key
                if key not in meshes:meshes[key]=dict(collision_representation='convex hull',vertices=m.mesh_vert[m.mesh_vertadr[mid]:m.mesh_vertadr[mid]+m.mesh_vertnum[mid]].tolist(),triangles=m.mesh_face[m.mesh_faceadr[mid]:m.mesh_faceadr[mid]+m.mesh_facenum[mid]].tolist())
    out['model_scope']='Complete own-robot kinematics, inertia and collision geometry; render-only artwork omitted'
    out['gravity_m_s2']=m.opt.gravity.tolist()
    out['meshes']=meshes;out['actuators']=dict(names=[m.actuator(i).name for i in range(m.nu)],position_ranges=m.actuator_ctrlrange.tolist(),effort_ranges=m.actuator_forcerange.tolist(),gain=m.actuator_gainprm.tolist(),bias=m.actuator_biasprm.tolist(),target_slew=JointControl(fixture).slew.tolist())
    return out

SIMULATOR_ASSET_FILES['_contract.json'] = CONTRACT_PATH

# Current simulator source closure; maintainer checks are not deployed.
SIMULATOR_SOURCE_FILES = ('__init__.py', 'checkpoint_geometry.py', 'control.py', 'evaluation.py', 'initialization.py', 'interface.py', 'render_transport.py', 'rendering.py', 'robot_scene.py', 'scene.py', 'submission.py', 'task.py', 'visual_workcell.py')
