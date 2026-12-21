"""Current D8.2 interface. One implementation and one registered task contract."""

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

TASK_ID = 'D8.2'

PROFILE = 'd82-heavy-lift-offline-dev-v5'

CONTENT_VERSION = '2026-11-01-short-process-r1'

D8_SHARED_PROTOCOL = 'd8-fixed-actions-v1'

ACTIVE_STAGE_SECONDS = 6000

from caesrbench.tasks.c3_common.current_scoring import final_action_limit
FINAL_MAX_TICKS = final_action_limit(TASK_ID)

FINAL_EVALUATION_SECONDS = 1800

DEVELOPMENT_WALL_ONLY = True

BUDGET_STATUS = 'engineering candidate; qualification incomplete'

PUBLIC_GOAL = ('Lift the 4 kg box, place it on the upper shelf, then withdraw both hands and keep box and robot '
 'stable. Three historical stages earn partial credit; pursue full success with fewer actions.')

INFORMATION_BOUNDARY = 'Declared sensors and configured feedback; no runtime total/efficiency score or private diagnostics.'

FINALIZATION_GUIDANCE = ('Export current branch; validate and explicitly submit fixed action data before deadline. No automatic '
 'hold or submission; invalid submissions may be corrected.')

AGENT_INSTRUCTIONS = ('Lift the 4 kg box, place it on the upper shelf, then withdraw both hands and keep box and robot '
 'stable. Three historical stages earn partial credit; pursue full success with fewer actions. Read TASK.md, INTERFACE.md and EVALUATION.md for all thresholds, units, windows '
 'and failure rules. Develop a fixed action sequence in one deterministic scene. Final evaluation '
 'replays only the frozen actions from a fresh initial state. Use observe, step, execute, reset, '
 'get_time and export_actions. Batches return only the last actually executed observation and counts. '
 'Success does not stop execution; later actions can change the result. end_episode stops the current '
 'branch without advancing or submitting. Rewind is available only when feedback.json enables '
 'allow_rewind; it restores simulator/controller/sensor/scoring history and truncates the branch, not '
 'program memory, files or elapsed wall time. Final replay forbids reset/rewind. Sensors/basic '
 'execution receipts/interface errors are always supplied. feedback.json declares the fixed run '
 'switches: task_success controls overall success, task_progress controls completion '
 'points/checkpoints, task_failure_details controls categorical failure explanations. Optional missing '
 'fields mean unavailable, not false or zero. All numerical scores and their deltas are never '
 'returned. Failure explanations never append measured force, distance, pose, excess or private substep '
 'timestamps. Public rule constants remain available. Development has only the wall-clock budget in '
 'budget.json. Reminders every 20 minutes and at 10 minutes remaining; get_time reports actual '
 'remaining time. Use the last 10 minutes to package, briefly validate and explicitly submit. Save '
 'submission.json, the declared actions JSON and optional summary.md. public_check checks format only; '
 'host submit validates and freezes data, ends development on acceptance, and permits correction after '
 'rejection before deadline. There is no automatic submission or added hold. No run_policy, policy '
 'callbacks or final program execution. Final maximum: 6000 complete actions. Numerical/infrastructure '
 'faults are invalid runs, not task zeros.')

SIMULATOR_SOURCE_MAX_BYTES = 67108864

PUBLIC_DOCS_ROOT = ROOT / 'doc/release/task_spec' / TASK_ID

PUBLIC_CLIENT_FILE = HERE.parent / 'c3_common/d8_client.py'

PUBLIC_SDK_EXAMPLE_FILE = HERE / 'sdk_example.py'

STYLE = str(HERE / 'visual_packstation_r4.py')

SPEC = SharedSpec(**vars(spec_from_dict(_CONTRACT['interface'])))

_PUBLIC_SPEC = _CONTRACT['scene']

from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    return deepcopy(_PUBLIC_SPEC)

PUBLIC_FILES = {'ROBOT_LICENSE.txt': ROOT / 'data/d8/assets/g1/LICENSE'}

SIMULATOR_ASSET_FILES = {'CHANGELOG.md': ROOT / 'data/d8/assets/g1/CHANGELOG.md',
'LICENSE': ROOT / 'data/d8/assets/g1/LICENSE',
'README.md': ROOT / 'data/d8/assets/g1/README.md',
'assets/head_link.STL': ROOT / 'data/d8/assets/g1/assets/head_link.STL',
'assets/left_ankle_pitch_link.STL': ROOT / 'data/d8/assets/g1/assets/left_ankle_pitch_link.STL',
'assets/left_ankle_roll_link.STL': ROOT / 'data/d8/assets/g1/assets/left_ankle_roll_link.STL',
'assets/left_elbow_link.STL': ROOT / 'data/d8/assets/g1/assets/left_elbow_link.STL',
'assets/left_hand_index_0_link.STL': ROOT / 'data/d8/assets/g1/assets/left_hand_index_0_link.STL',
'assets/left_hand_index_1_link.STL': ROOT / 'data/d8/assets/g1/assets/left_hand_index_1_link.STL',
'assets/left_hand_middle_0_link.STL': ROOT / 'data/d8/assets/g1/assets/left_hand_middle_0_link.STL',
'assets/left_hand_middle_1_link.STL': ROOT / 'data/d8/assets/g1/assets/left_hand_middle_1_link.STL',
'assets/left_hand_palm_link.STL': ROOT / 'data/d8/assets/g1/assets/left_hand_palm_link.STL',
'assets/left_hand_thumb_0_link.STL': ROOT / 'data/d8/assets/g1/assets/left_hand_thumb_0_link.STL',
'assets/left_hand_thumb_1_link.STL': ROOT / 'data/d8/assets/g1/assets/left_hand_thumb_1_link.STL',
'assets/left_hand_thumb_2_link.STL': ROOT / 'data/d8/assets/g1/assets/left_hand_thumb_2_link.STL',
'assets/left_hip_pitch_link.STL': ROOT / 'data/d8/assets/g1/assets/left_hip_pitch_link.STL',
'assets/left_hip_roll_link.STL': ROOT / 'data/d8/assets/g1/assets/left_hip_roll_link.STL',
'assets/left_hip_yaw_link.STL': ROOT / 'data/d8/assets/g1/assets/left_hip_yaw_link.STL',
'assets/left_knee_link.STL': ROOT / 'data/d8/assets/g1/assets/left_knee_link.STL',
'assets/left_rubber_hand.STL': ROOT / 'data/d8/assets/g1/assets/left_rubber_hand.STL',
'assets/left_shoulder_pitch_link.STL': ROOT / 'data/d8/assets/g1/assets/left_shoulder_pitch_link.STL',
'assets/left_shoulder_roll_link.STL': ROOT / 'data/d8/assets/g1/assets/left_shoulder_roll_link.STL',
'assets/left_shoulder_yaw_link.STL': ROOT / 'data/d8/assets/g1/assets/left_shoulder_yaw_link.STL',
'assets/left_wrist_pitch_link.STL': ROOT / 'data/d8/assets/g1/assets/left_wrist_pitch_link.STL',
'assets/left_wrist_roll_link.STL': ROOT / 'data/d8/assets/g1/assets/left_wrist_roll_link.STL',
'assets/left_wrist_yaw_link.STL': ROOT / 'data/d8/assets/g1/assets/left_wrist_yaw_link.STL',
'assets/logo_link.STL': ROOT / 'data/d8/assets/g1/assets/logo_link.STL',
'assets/pelvis.STL': ROOT / 'data/d8/assets/g1/assets/pelvis.STL',
'assets/pelvis_contour_link.STL': ROOT / 'data/d8/assets/g1/assets/pelvis_contour_link.STL',
'assets/right_ankle_pitch_link.STL': ROOT / 'data/d8/assets/g1/assets/right_ankle_pitch_link.STL',
'assets/right_ankle_roll_link.STL': ROOT / 'data/d8/assets/g1/assets/right_ankle_roll_link.STL',
'assets/right_elbow_link.STL': ROOT / 'data/d8/assets/g1/assets/right_elbow_link.STL',
'assets/right_hand_index_0_link.STL': ROOT / 'data/d8/assets/g1/assets/right_hand_index_0_link.STL',
'assets/right_hand_index_1_link.STL': ROOT / 'data/d8/assets/g1/assets/right_hand_index_1_link.STL',
'assets/right_hand_middle_0_link.STL': ROOT / 'data/d8/assets/g1/assets/right_hand_middle_0_link.STL',
'assets/right_hand_middle_1_link.STL': ROOT / 'data/d8/assets/g1/assets/right_hand_middle_1_link.STL',
'assets/right_hand_palm_link.STL': ROOT / 'data/d8/assets/g1/assets/right_hand_palm_link.STL',
'assets/right_hand_thumb_0_link.STL': ROOT / 'data/d8/assets/g1/assets/right_hand_thumb_0_link.STL',
'assets/right_hand_thumb_1_link.STL': ROOT / 'data/d8/assets/g1/assets/right_hand_thumb_1_link.STL',
'assets/right_hand_thumb_2_link.STL': ROOT / 'data/d8/assets/g1/assets/right_hand_thumb_2_link.STL',
'assets/right_hip_pitch_link.STL': ROOT / 'data/d8/assets/g1/assets/right_hip_pitch_link.STL',
'assets/right_hip_roll_link.STL': ROOT / 'data/d8/assets/g1/assets/right_hip_roll_link.STL',
'assets/right_hip_yaw_link.STL': ROOT / 'data/d8/assets/g1/assets/right_hip_yaw_link.STL',
'assets/right_knee_link.STL': ROOT / 'data/d8/assets/g1/assets/right_knee_link.STL',
'assets/right_rubber_hand.STL': ROOT / 'data/d8/assets/g1/assets/right_rubber_hand.STL',
'assets/right_shoulder_pitch_link.STL': ROOT / 'data/d8/assets/g1/assets/right_shoulder_pitch_link.STL',
'assets/right_shoulder_roll_link.STL': ROOT / 'data/d8/assets/g1/assets/right_shoulder_roll_link.STL',
'assets/right_shoulder_yaw_link.STL': ROOT / 'data/d8/assets/g1/assets/right_shoulder_yaw_link.STL',
'assets/right_wrist_pitch_link.STL': ROOT / 'data/d8/assets/g1/assets/right_wrist_pitch_link.STL',
'assets/right_wrist_roll_link.STL': ROOT / 'data/d8/assets/g1/assets/right_wrist_roll_link.STL',
'assets/right_wrist_yaw_link.STL': ROOT / 'data/d8/assets/g1/assets/right_wrist_yaw_link.STL',
'assets/torso_link_rev_1_0.STL': ROOT / 'data/d8/assets/g1/assets/torso_link_rev_1_0.STL',
'assets/waist_roll_link_rev_1_0.STL': ROOT / 'data/d8/assets/g1/assets/waist_roll_link_rev_1_0.STL',
'assets/waist_yaw_link_rev_1_0.STL': ROOT / 'data/d8/assets/g1/assets/waist_yaw_link_rev_1_0.STL',
'g1_with_hands.xml': ROOT / 'data/d8/assets/g1/g1_with_hands.xml',
'scene_with_hands.xml': ROOT / 'data/d8/assets/g1/scene_with_hands.xml',
'manifest.json': ROOT / 'data/d8/assets/g1/manifest.json',
'structural_r2/geometry.blend': HERE / 'structural_assets/geometry.blend',
'structural_r2/manifest.json': HERE / 'structural_assets/manifest.json'}

class Gateway(_Gateway):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, final_max_ticks=FINAL_MAX_TICKS, **kwargs)

from .scene import LiftWorld

from .sensors import Instruments

from .task import D82Task

_fixture = LiftWorld()

JOINT_NAMES = _fixture.names

PUBLIC_BODIES = tuple(_fixture.model.body(i).name for i in range(1, _fixture.model.nbody) if _fixture.model.body(i).name != 'load_box')

PUBLIC_WORLD_GEOMS = tuple(_fixture.model.geom(g).name for g in range(_fixture.model.ngeom) if _fixture.model.geom_bodyid[g] == 0)

def make_task(scoring=None):
    return D82Task()

_SHADER_CACHE = None

class World(TaskWorld):
    spec = SPEC
    style = STYLE
    defer_blender_frames = True
    def __init__(self,task=None,**kwargs):
     self._mesh_dir=None
     super().__init__(task or make_task(),**kwargs)
     self._instruments=Instruments(self.task.world)

    def public_result(self):
        return self.task.score()

    def apply(self,row):
     row=SPEC.validate_action(SPEC.action_dict(row))
     self.task.step(height=row[0],lean=row[1:3],shift=row[3:5],upper=row[5:])

    def instruments(self):return self._instruments.read()

    def _ensure_renderer(self):
     if self.renderer_kind!='blender' or self._renderer is not None:return super()._ensure_renderer()
     from caesrbench.tasks.c3_common.blender_bridge import CameraGroupRenderer
     import copy
     m=copy.copy(self.model);self._mesh_dir=Path(tempfile.mkdtemp(prefix='d82_rgb_meshes_'))
     for i in range(m.nmesh):
      v=m.mesh_vert[m.mesh_vertadr[i]:m.mesh_vertadr[i]+m.mesh_vertnum[i]]
      f=m.mesh_face[m.mesh_faceadr[i]:m.mesh_faceadr[i]+m.mesh_facenum[i]]
      with (self._mesh_dir/(m.mesh(i).name+'.obj')).open('w') as out:
       for vertex in v:out.write('v '+' '.join(map(str,vertex))+'\n')
       for face in f:out.write('f '+' '.join(str(int(x)+1) for x in face)+'\n')
     for g in range(m.ngeom):
      if m.geom_matid[g]>=0:m.geom_rgba[g]=m.mat_rgba[m.geom_matid[g]]
     self._renderer=CameraGroupRenderer(m,{c.name:(c.width,c.height) for c in SPEC.cameras},workers=2,style=self.style,
         blender=self.blender,env=self.blender_env,mesh_dir=self._mesh_dir,geom_filter=lambda model,g:model.geom_group[g]!=3,
         depth_mode='none',eevee_samples=self.eevee_samples,
         rgb_format='TARGA_RAW',shader_cache_dir=_shader_cache_dir())
     return self._renderer

    def close(self):
     super().close()
     if self._mesh_dir is not None:shutil.rmtree(self._mesh_dir,ignore_errors=True);self._mesh_dir=None

    def feedback(self):
        return self.task.score()

def _shader_cache_dir():
 global _SHADER_CACHE
 if _SHADER_CACHE is None:
  _SHADER_CACHE = tempfile.TemporaryDirectory(prefix='d82_shader_cache_')
 return _SHADER_CACHE.name

def public_robot_model():
 w=make_task().world;m=w.model;out=export_model(m,PUBLIC_BODIES,PUBLIC_WORLD_GEOMS);meshes={}
 for body in out['bodies'].values():
  for geom in body['geoms']:
   g=m.geom(geom['name']).id
   if geom['type']=='mesh':
    i=int(m.geom_dataid[g]);name=m.mesh(i).name;geom['mesh']=name
    if name not in meshes:
     meshes[name]=dict(vertices=m.mesh_vert[m.mesh_vertadr[i]:m.mesh_vertadr[i]+m.mesh_vertnum[i]].tolist(),
                       triangles=m.mesh_face[m.mesh_faceadr[i]:m.mesh_faceadr[i]+m.mesh_facenum[i]].tolist())
 out['meshes']=meshes
 out['actuators']=dict(joint_names=JOINT_NAMES,position_range_rad=w.limits.tolist(),effort_range_Nm=w.force_limits.tolist(),
                       target_speed_rad_s=w.speed.tolist(),gain=m.actuator_gainprm.tolist(),bias=m.actuator_biasprm.tolist(),home_targets_rad=w.home.tolist())
 return out

SIMULATOR_ASSET_FILES['_contract.json'] = CONTRACT_PATH

# Current simulator source closure; maintainer checks are not deployed.
SIMULATOR_SOURCE_FILES = ('__init__.py', 'assets.py', 'balance.py', 'blender_style_v4.py', 'contract.py', 'interface.py', 'robot.py', 'scene.py', 'sensors.py', 'standing.py', 'submission.py', 'task.py', 'visual_packstation_r3.py', 'visual_packstation_r4.py', 'visual_realism.py', 'visual_rebuild.py')
