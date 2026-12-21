"""Current D8.4 interface. One implementation and one registered task contract."""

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

TASK_ID = 'D8.4'

PROFILE = 'd84-beam-installation-offline-dev-v4'

CONTENT_VERSION = '2026-11-01-short-process-r1'

D8_SHARED_PROTOCOL = 'd8-fixed-actions-v1'

ACTIVE_STAGE_SECONDS = 6000

from caesrbench.tasks.c3_common.current_scoring import final_action_limit
FINAL_MAX_TICKS = final_action_limit(TASK_ID)

FINAL_EVALUATION_SECONDS = 6000

DEVELOPMENT_WALL_ONLY = True

BUDGET_STATUS = 'engineering candidate; qualification incomplete'

PUBLIC_GOAL = ('Install the same beam on the matching final supports: red A on red, blue B on blue. Leave it aligned, '
 'quiet and independently supported; detach and withdraw the hook to the clear zone. Submit fixed '
 'actions for fresh replay. No prescribed intermediate route.')

INFORMATION_BOUNDARY = 'Declared sensors and configured feedback; no runtime total/efficiency score or private diagnostics.'

FINALIZATION_GUIDANCE = ('Export current branch; validate and explicitly submit fixed action data before deadline. No automatic '
 'hold or submission; invalid submissions may be corrected.')

AGENT_INSTRUCTIONS = ('Install the same beam on the matching final supports: red A on red, blue B on blue. Leave it aligned, '
 'quiet and independently supported; detach and withdraw the hook to the clear zone. Submit fixed '
 'actions for fresh replay. No prescribed intermediate route. Read TASK.md, INTERFACE.md and '
 'EVALUATION.md for all thresholds, units, windows and failure rules. Develop a fixed action sequence '
 'in one deterministic scene. Final evaluation replays only the frozen actions from a fresh initial '
 'state. Use observe, step, execute, reset, get_time and export_actions. Batches return only the last '
 'actually executed observation and counts. Success does not stop execution; later actions can change '
 'the result. end_episode stops the current branch without advancing or submitting. Rewind is available '
 'only when feedback.json enables allow_rewind; it restores simulator/controller/sensor/scoring history '
 'and truncates the branch, not program memory, files or elapsed wall time. Final replay forbids '
 'reset/rewind. Sensors/basic execution receipts/interface errors are always supplied. feedback.json '
 'declares the fixed run switches: task_success controls overall success, task_progress controls '
 'checkpoint states, task_failure_details controls categorical failure explanations. '
 'Optional missing fields mean unavailable, not false or zero. All numerical scores and their deltas '
 'are never returned. Failure explanations never append measured force, distance, pose, excess or '
 'private substep timestamps. Public rule constants remain available. Development has only the '
 'wall-clock budget in budget.json. Reminders every 20 minutes and at 10 minutes remaining; get_time '
 'reports actual remaining time. Use the last 10 minutes to package, briefly validate and explicitly '
 'submit. Save submission.json, the declared actions JSON and optional summary.md. public_check checks '
 'format only; host submit validates and freezes data, ends development on acceptance, and permits '
 'correction after rejection before deadline. There is no automatic submission or added hold. No '
 'run_policy, policy callbacks or final program execution. Final maximum: 20000 complete actions. '
 'Numerical/infrastructure faults are invalid runs, not task zeros.')

PUBLIC_DOCS_ROOT = ROOT / 'doc/release/task_spec' / TASK_ID

PUBLIC_CLIENT_FILE = HERE.parent / 'c3_common/d8_client.py'

PUBLIC_SDK_EXAMPLE_FILE = HERE / 'sdk_example.py'

STYLE = str(HERE / 'visual_runtime_r4.py')

SPEC = SharedSpec(**vars(spec_from_dict(_CONTRACT['interface'])))

_PUBLIC_SPEC = _CONTRACT['scene']

from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    from caesrbench.tasks.c3_common.current_scoring import public_scoring
    out = deepcopy(_PUBLIC_SPEC)
    out['scoring'] = public_scoring(TASK_ID, out['scoring'])
    return out

PUBLIC_FILES = {}

SIMULATOR_ASSET_FILES = {'clarity_r4/geometry.blend': HERE / 'clarity_assets/geometry.blend',
'clarity_r4/manifest.json': HERE / 'clarity_assets/manifest.json'}

class Gateway(_Gateway):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, final_max_ticks=FINAL_MAX_TICKS, **kwargs)
    def _operate(self,request,op):
        if op=='reset' and 'case' in request:
            return self._error('invalid_case','D8.4 has one fixed initial scene; reset takes no case')
        return super()._operate(request,op)

from .scene import Command

from .flex_scene import World as Physics

from .evaluation import Judge

from .hook_geometry import PROFILE as HOOK_PROFILE

from caesrbench.tasks.c3_common import d8_state

class World(TaskWorld):
    spec = SPEC
    style = STYLE
    defer_blender_frames = True
    def __init__(self,*,renderer='blender',**kw):
        from .physics import World as Physics
        from caesrbench.tasks.c3_common.task_world import TaskWorld
        if renderer not in ('blender',None):raise ValueError('Use Blender for agent RGB')
        self.physics=Physics(True)
        TaskWorld.__init__(self,None,renderer=renderer,**kw)

    @property
    def model(self):return self.physics.m

    @property
    def data(self):return self.physics.d

    @property
    def tick(self):return self.physics.ticks

    @property
    def terminated(self):return False

    @property
    def termination_reason(self):return None

    def reset(self):
        self.physics.reset();self.judge=Judge();self._frames={};self._pending_frames={}

    def apply(self,row):self.physics.step(Command(*row));self.judge.update(self.physics)

    def instruments(self):
        w=self.physics;names=['slew','luff','hook_yaw','gate']
        return {'joint_position':[float(w.d.joint(n).qpos[0]) for n in names],
                'joint_velocity':[float(w.d.joint(n).qvel[0]) for n in names],
                'joint_targets':w.targets.tolist(),'hoist_length_m':[w.length],'hoist_tension_N':w.tensions.tolist()}

    def _due(self,cam):
        from caesrbench.tasks.c3_common.task_world import TaskWorld
        return TaskWorld._due(self,cam)

    def _ensure_renderer(self):
        if self._renderer is None and self.renderer_kind:
            from caesrbench.tasks.c3_common.blender_bridge import BlenderRenderer
            self._renderer=BlenderRenderer(self.model,{c.name:(c.width,c.height) for c in SPEC.cameras},style=self.style,blender=self.blender,env=self.blender_env,depth_mode='none',eevee_samples=8,process_threads=8,render_threads=8,png_compression=0)
        return self._renderer

    def public_result(self):return self.judge.result(self.tick)

    def result(self):return {**self.public_result(),'private_diagnostics':self.physics.private_state()}

    def snapshot(self):
        return dict(physics=d8_state.capture(self.model,self.data,('actuator_biasprm',)),
            controller={k:deepcopy(getattr(self.physics,k)) for k in ('targets','length','command','tensions','ticks','max_penetration')},
            judge=deepcopy(self.judge))

    def restore(self,s):
        d8_state.restore(self.model,self.data,s['physics'])
        for k,v in s['controller'].items():setattr(self.physics,k,deepcopy(v))
        self.judge=deepcopy(s['judge'])

def public_robot_model():
    return {'schema_version':'d84-crane-public-v1','base_world_m':[-4,0,.8],'boom_length_m':6.,
        'boom_mass_kg':250,'carrier_mass_kg':30,'hook_mass_kg':20,'line_anchor_local_m':[[6,-.5,0],[6,.5,0]],
        'carrier_line_anchor_m':[[0,-.5,.05],[0,.5,.05]],'hook_origin_in_carrier_m':[0,0,-.55],
        'servo_kp':[250000,350000,600,12000],'servo_kv':[18000,22000,55,180],
        'servo_force_limits':[30000,40000,180,500],'action_schema':SPEC.action_schema(),
        'hook_geometry_m':{'type':'forged curved profile with convex swept sections','profile_x_z_radius_halfthickness_m':HOOK_PROFILE,'section_vertices':16,'subdivisions_per_span':5,'keeper':'Powered transverse sliding rounded metal keeper. Closed ellipsoid center in gate frame (0,0,.05), radii (.018,.055,.15); gate frame in hook (.22,0,.20). Opens along +Y by .44 m.','swivel_shank':'Cylinder radius .055, half length .055, center (0,0,.555)','guide':'Capsule bridge from (0,0,.49) to (.22,0,.40), radius .035; rail from (.22,-.09,.40) to (.22,.54,.40), radius .018; moving bushing centered (.22,gate_m,.40), radius .033, half length .075 along Y'},
        'axes':'World Z up; slew about base Z, luff about boom -Y, hook yaw about carrier Z. Angles in radians.'}

def public_camera_calibration():
    from caesrbench.tasks.c3_common.public_model import export_cameras
    w=Physics(True)
    result=export_cameras(w.m,w.d,SPEC)
    result['convention']='Camera x right, y up, viewing along -z; pixel origin top-left. RGB only.'
    for c in result['cameras'].values():
        c.pop('world_pose_at_reset',None);c['intrinsics'].pop('depth',None);c['depth']=False
    return result

SIMULATOR_ASSET_FILES['_contract.json'] = CONTRACT_PATH

# Current simulator source closure; maintainer checks are not deployed.
SIMULATOR_SOURCE_FILES = ('__init__.py', 'evaluation.py', 'flex_scene.py', 'hook_geometry.py', 'interface.py', 'physics.py', 'scene.py', 'submission.py', 'visual_clarity_r4.py', 'visual_runtime_r4.py', 'visual_study_r3_cached.py')

# Baked asset manifest binds its current procedural geometry generators.
SIMULATOR_SOURCE_FILES += ('visual_study_r3.py', 'blender_style_v4.py', 'blender_style.py')
