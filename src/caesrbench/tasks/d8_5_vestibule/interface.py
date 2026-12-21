"""Current D8.5 interface. One implementation and one registered task contract."""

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

TASK_ID = 'D8.5'

PROFILE = 'd85-tiago-vestibule-offline-dev-v4'

CONTENT_VERSION = '2026-11-01-short-process-r1'

D8_SHARED_PROTOCOL = 'd8-fixed-actions-v1'

from caesrbench.tasks.c3_common.current_scoring import final_action_limit
FINAL_MAX_TICKS = final_action_limit(TASK_ID)

FINAL_EVALUATION_SECONDS = 1800

DEVELOPMENT_WALL_ONLY = True

BUDGET_STATUS = 'engineering candidate; qualification incomplete'

PUBLIC_GOAL = ('Open the first door, pass through both doorways in order, and park the complete chassis in the marked '
 'goal with both doors closed and latched, arms stowed and robot stopped for one second.')

INFORMATION_BOUNDARY = 'Declared sensors and configured feedback; no runtime total/efficiency score or private diagnostics.'

FINALIZATION_GUIDANCE = ('Export current branch; validate and explicitly submit fixed action data before deadline. No automatic '
 'hold or submission; invalid submissions may be corrected.')

AGENT_INSTRUCTIONS = ('Open the first door, pass through both doorways in order, and park the complete chassis in the marked '
 'goal with both doors closed and latched, arms stowed and robot stopped for one second. Read TASK.md, '
 'INTERFACE.md and EVALUATION.md for all thresholds, units, windows and failure rules. Develop a fixed '
 'action sequence in one deterministic scene. Final evaluation replays only the frozen actions from a '
 'fresh initial state. Use observe, step, execute, reset, get_time and export_actions. Batches return '
 'only the last actually executed observation and counts. Success does not stop execution; later '
 'actions can change the result. end_episode stops the current branch without advancing or submitting. '
 'Rewind is available only when feedback.json enables allow_rewind; it restores '
 'simulator/controller/sensor/scoring history and truncates the branch, not program memory, files or '
 'elapsed wall time. Final replay forbids reset/rewind. Sensors/basic execution receipts/interface '
 'errors are always supplied. feedback.json declares the fixed run switches: task_success controls '
 'overall success, task_progress controls checkpoint states, task_failure_details controls '
 'categorical failure explanations. Optional missing fields mean unavailable, not false or zero. '
 'All numerical scores and their deltas are never returned. Failure explanations never append '
 'measured force, distance, pose, excess or private substep timestamps. Public rule constants remain '
 'available. Development has only the wall-clock budget in budget.json. Reminders every 20 minutes and '
 'at 10 minutes remaining; get_time reports actual remaining time. Use the last 10 minutes to package, '
 'briefly validate and explicitly submit. Save submission.json, the declared actions JSON and optional '
 'summary.md. public_check checks format only; host submit validates and freezes data, ends development '
 'on acceptance, and permits correction after rejection before deadline. There is no automatic '
 'submission or added hold. No run_policy, policy callbacks or final program execution. Final maximum: '
 '16000 complete actions. Numerical/infrastructure faults are invalid runs, not task zeros.')

SIMULATOR_SOURCE_MAX_BYTES = 33554432

PUBLIC_DOCS_ROOT = ROOT / 'doc/release/task_spec' / TASK_ID

PUBLIC_CLIENT_FILE = HERE.parent / 'c3_common/d8_client.py'

PUBLIC_SDK_EXAMPLE_FILE = HERE / 'sdk_example.py'

STYLE = str(HERE / 'visual_realism_r3.py')

SPEC = SharedSpec(**vars(spec_from_dict(_CONTRACT['interface'])))

_PUBLIC_SPEC = _CONTRACT['scene']

from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    from caesrbench.tasks.c3_common.current_scoring import public_scoring
    out = deepcopy(_PUBLIC_SPEC)
    out['scoring'] = public_scoring(TASK_ID, out['scoring'])
    return out

PUBLIC_FILES = {'ROBOT_LICENSE.txt': ROOT / 'data/d8/assets/tiago/LICENSE'}

SIMULATOR_ASSET_FILES = {'tiago_dual_velocity.xml': ROOT / 'data/d8/assets/tiago/tiago_dual_velocity.xml',
'scene_velocity.xml': ROOT / 'data/d8/assets/tiago/scene_velocity.xml',
'README.md': ROOT / 'data/d8/assets/tiago/README.md',
'LICENSE': ROOT / 'data/d8/assets/tiago/LICENSE',
'tiago_dual_position.xml': ROOT / 'data/d8/assets/tiago/tiago_dual_position.xml',
'tiago_dual.xml': ROOT / 'data/d8/assets/tiago/tiago_dual.xml',
'tiago_dual_motor.xml': ROOT / 'data/d8/assets/tiago/tiago_dual_motor.xml',
'scene_position.xml': ROOT / 'data/d8/assets/tiago/scene_position.xml',
'manifest.json': ROOT / 'data/d8/assets/tiago/manifest.json',
'scene_motor.xml': ROOT / 'data/d8/assets/tiago/scene_motor.xml',
'CHANGELOG.md': ROOT / 'data/d8/assets/tiago/CHANGELOG.md',
'tiago_dual.png': ROOT / 'data/d8/assets/tiago/tiago_dual.png',
'assets/torso/torso_fix.stl': ROOT / 'data/d8/assets/tiago/assets/torso/torso_fix.stl',
'assets/torso/torso_lift_dual_arm.stl': ROOT / 'data/d8/assets/tiago/assets/torso/torso_lift_dual_arm.stl',
'assets/gripper/gripper_link.stl': ROOT / 'data/d8/assets/tiago/assets/gripper/gripper_link.stl',
'assets/gripper/gripper_finger_link.stl': ROOT / 'data/d8/assets/tiago/assets/gripper/gripper_finger_link.stl',
'assets/dock/dock_collision.stl': ROOT / 'data/d8/assets/tiago/assets/dock/dock_collision.stl',
'assets/dock/dock.stl': ROOT / 'data/d8/assets/tiago/assets/dock/dock.stl',
'assets/objects/cover.stl': ROOT / 'data/d8/assets/tiago/assets/objects/cover.stl',
'assets/objects/antenna.stl': ROOT / 'data/d8/assets/tiago/assets/objects/antenna.stl',
'assets/sensors/sick_tim551.stl': ROOT / 'data/d8/assets/tiago/assets/sensors/sick_tim551.stl',
'assets/arm/arm_4.stl': ROOT / 'data/d8/assets/tiago/assets/arm/arm_4.stl',
'assets/arm/arm_5-wrist-2017.stl': ROOT / 'data/d8/assets/tiago/assets/arm/arm_5-wrist-2017.stl',
'assets/arm/arm_2.stl': ROOT / 'data/d8/assets/tiago/assets/arm/arm_2.stl',
'assets/arm/arm_6-wrist-2017.stl': ROOT / 'data/d8/assets/tiago/assets/arm/arm_6-wrist-2017.stl',
'assets/arm/arm_3.stl': ROOT / 'data/d8/assets/tiago/assets/arm/arm_3.stl',
'assets/arm/arm_1.stl': ROOT / 'data/d8/assets/tiago/assets/arm/arm_1.stl',
'assets/wheels/wheel_link.stl': ROOT / 'data/d8/assets/tiago/assets/wheels/wheel_link.stl',
'assets/head/head_1.stl': ROOT / 'data/d8/assets/tiago/assets/head/head_1.stl',
'assets/head/head_2.stl': ROOT / 'data/d8/assets/tiago/assets/head/head_2.stl',
'assets/base/base_link.stl': ROOT / 'data/d8/assets/tiago/assets/base/base_link.stl',
'assets/base/base_antena_link.stl': ROOT / 'data/d8/assets/tiago/assets/base/base_antena_link.stl',
'assets/base/base_dock_link.stl': ROOT / 'data/d8/assets/tiago/assets/base/base_dock_link.stl',
'structural_r2/geometry.blend': HERE / 'structural_assets/geometry.blend',
'structural_r2/manifest.json': HERE / 'structural_assets/manifest.json',
'realism_r3/Wood049_1K-JPG_Color.jpg': HERE / 'realism_assets/Wood049_1K-JPG_Color.jpg',
'realism_r3/Wood049_1K-JPG_Roughness.jpg': HERE / 'realism_assets/Wood049_1K-JPG_Roughness.jpg',
'realism_r3/Wood049_1K-JPG_NormalGL.jpg': HERE / 'realism_assets/Wood049_1K-JPG_NormalGL.jpg',
'realism_r3/manifest.json': HERE / 'realism_assets/manifest.json'}

class Gateway(_Gateway):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, final_max_ticks=FINAL_MAX_TICKS, **kwargs)

from .robot import TiagoWorld

from .task import Task

def make_task(scoring=None):
    return Task()

_fixture = TiagoWorld()

PUBLIC_BODIES = tuple(_fixture.model.body(i).name for i in sorted({int(_fixture.model.geom_bodyid[g]) for g in _fixture.robot_geoms}))

PUBLIC_WORLD_GEOMS = tuple(_fixture.model.geom(g).name for g in range(_fixture.model.ngeom) if _fixture.model.geom_bodyid[g] == 0)

del _fixture

class _VestibuleSpec(type(SPEC)):
    def observation_schema(self):
        out=super().observation_schema()
        out['sdk_reply_fields']=['ok','error','terminal','observation','requested_actions','executed_actions','episode_actions']
        for camera in out['cameras'].values():
            camera['note']='tick/time_s identify the sampled frame; fresh means rendered at the current tick. execute returns only the last executed observation; include_images=false omits RGB arrays.'
        return out

SPEC = _VestibuleSpec(**vars(SPEC))

class World(TaskWorld):
    spec = SPEC
    style = STYLE
    defer_blender_frames = True
    def __init__(self, **kwargs):
        self._mesh_dir = None
        super().__init__(Task(), **kwargs)

    def apply(self,row):self.task.step_row(SPEC.validate_action(SPEC.action_dict(row)))

    def _due(self,cam):
        from caesrbench.tasks.c3_common.task_world import TaskWorld
        return TaskWorld._due(self,cam)

    def instruments(self):
     w=self.task.world;m=w.model;d=w.data
     def q(n):return float(d.qpos[m.joint(n).qposadr[0]])
     r=d.xmat[w.base].reshape(3,3)
     return {'wheel_rate_rad_s':[float(d.qvel[m.joint('wheel_'+n+'_joint').dofadr[0]]) for n in ['front_left','front_right','rear_left','rear_right']],
      'base_gyro_rad_s':d.sensor('base_gyro').data.tolist(),
      'base_tilt_rad':[math.atan2(r[2,1],r[2,2]),math.asin(float(np.clip(-r[2,0],-1,1)))],
      'arm_angle_rad':np.concatenate([d.qpos[w.arms[s]['q']] for s in w.arms]).tolist(),
      'arm_rate_rad_s':np.concatenate([d.qvel[w.arms[s]['v']] for s in w.arms]).tolist(),
      'gripper_opening_m':[float(sum(d.qpos[j.qposadr[0]] for j in w.fingers[s])) for s in w.arms],
      'grip_force_N':[float(np.mean([abs(d.actuator_force[m.actuator(j.name).id]) for j in w.fingers[s]])) for s in w.arms],
      'torso_height_m':[q('torso_lift_joint')], 'head_angle_rad':[q('head_'+str(i)+'_joint') for i in [1,2]],
      'wrist_wrench':np.concatenate([d.sensor(s+'_'+typ).data for s in w.arms for typ in ['force','torque']]).tolist(),
      'servo_targets':np.r_[w.base_target,w.target['left'],w.target['right'],w.grip_target['left'],w.grip_target['right'],w.torso_target,w.head_target].tolist()}

    def _ensure_renderer(self):
        if Path(self.style).name not in ('visual_realism.py','visual_rebuild.py','visual_realism_r3.py') or self.renderer_kind!='blender' or self._renderer is not None:
            return self._make_renderer()
        import tempfile
        from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer
        self._mesh_dir=Path(tempfile.mkdtemp(prefix='d85_meshes_'));m=self.model
        for i in range(m.nmesh):
            vs=m.mesh_vert[m.mesh_vertadr[i]:m.mesh_vertadr[i]+m.mesh_vertnum[i]]
            fs=m.mesh_face[m.mesh_faceadr[i]:m.mesh_faceadr[i]+m.mesh_facenum[i]]
            (self._mesh_dir/(m.mesh(i).name+'.obj')).write_text(''.join('v '+' '.join(map(str,v))+'\n' for v in vs)+''.join('f '+' '.join(str(int(x)+1) for x in f)+'\n' for f in fs))
        self._renderer=BlenderRenderer(m,{c.name:(c.width,c.height) for c in SPEC.cameras},style=self.style,
            blender=self.blender,env=self.blender_env,mesh_dir=self._mesh_dir,depth_mode='none',
            eevee_samples=16,process_threads=8,render_threads=8,png_compression=0)
        return self._renderer

    def close(self):
     super().close()
     if self._mesh_dir is not None:shutil.rmtree(self._mesh_dir,ignore_errors=True);self._mesh_dir=None

    def feedback(self):return self.task.score()

    def public_result(self):return self.task.score()

    def _make_renderer(self):
     if self.renderer_kind!='blender' or self._renderer is not None:return super()._ensure_renderer()
     from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer
     self._mesh_dir=Path(tempfile.mkdtemp(prefix='d85_meshes_'));m=self.model
     for i in range(m.nmesh):
      vs=m.mesh_vert[m.mesh_vertadr[i]:m.mesh_vertadr[i]+m.mesh_vertnum[i]];fs=m.mesh_face[m.mesh_faceadr[i]:m.mesh_faceadr[i]+m.mesh_facenum[i]]
      (self._mesh_dir/(m.mesh(i).name+'.obj')).write_text(''.join('v '+' '.join(map(str,v))+'\n' for v in vs)+''.join('f '+' '.join(str(int(x)+1) for x in f)+'\n' for f in fs))
     self._renderer=BlenderRenderer(m,{c.name:(c.width,c.height) for c in SPEC.cameras},style=self.style,blender=self.blender,env=self.blender_env,mesh_dir=self._mesh_dir,depth_mode='none',eevee_samples=self.eevee_samples)
     return self._renderer

def public_robot_model():
 w=TiagoWorld();m=w.model;out=export_model(m,PUBLIC_BODIES,PUBLIC_WORLD_GEOMS);meshes={}
 for body in out['bodies'].values():
  for geom in body['geoms']:
   if geom['type']!='mesh':continue
   i=int(m.geom_dataid[m.geom(geom['name']).id]);name=m.mesh(i).name;geom['mesh']=name
   if name not in meshes:meshes[name]=dict(vertices=m.mesh_vert[m.mesh_vertadr[i]:m.mesh_vertadr[i]+m.mesh_vertnum[i]].tolist(),triangles=m.mesh_face[m.mesh_faceadr[i]:m.mesh_faceadr[i]+m.mesh_facenum[i]].tolist())
 out['meshes']=meshes
 out['tcp']={s:dict(body='arm_'+s+'_7_link',pos_m=[0,0,(-1 if s=='left' else 1)*.23],quat_wxyz=[0,1,0,0] if s=='left' else [1,0,0,0]) for s in ['left','right']}
 return out

SIMULATOR_ASSET_FILES['_contract.json'] = CONTRACT_PATH

# Current simulator source closure; maintainer checks are not deployed.
SIMULATOR_SOURCE_FILES = ('__init__.py', 'blender_style.py', 'interface.py', 'robot.py', 'scene.py', 'submission.py', 'task.py', 'tiago_style.py', 'tiago_visual_v1.py', 'tiago_visual_v2.py', 'visual_realism.py', 'visual_realism_r3.py', 'visual_rebuild.py', 'visual_v4.py')
