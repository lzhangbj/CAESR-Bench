"""Current D8.3 interface. One implementation and one registered task contract."""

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

TASK_ID = 'D8.3'

PROFILE = 'd83-deadstick-offline-dev-v5'

CONTENT_VERSION = '2026-11-01-short-process-r1'

D8_SHARED_PROTOCOL = 'd8-fixed-actions-v1'

ACTIVE_STAGE_SECONDS = 6000

from caesrbench.tasks.c3_common.current_scoring import final_action_limit
FINAL_MAX_TICKS = final_action_limit(TASK_ID)

FINAL_EVALUATION_SECONDS = 1800

DEVELOPMENT_WALL_ONLY = True

BUDGET_STATUS = 'engineering verified; reference/agent and full-run budget qualification deferred'

PUBLIC_GOAL = ('Plan an unpowered approach around the published terrain, land aligned northbound in the marked '
 'touchdown zone, maintain directional control throughout rollout, and stop legally. Submit a fixed '
 'action sequence. Read terrain_r3.py and VISUAL_R3.md for the natural ridge and approved '
 'aircraft/airfield appearance.')

INFORMATION_BOUNDARY = 'Declared sensors and configured feedback; no runtime total/efficiency score or private diagnostics.'

FINALIZATION_GUIDANCE = ('Export current branch; validate and explicitly submit fixed action data before deadline. No automatic '
 'hold or submission; invalid submissions may be corrected.')

AGENT_INSTRUCTIONS = ('Plan an unpowered approach around the published terrain, land aligned northbound in the marked '
 'touchdown zone, maintain directional control throughout rollout, and stop legally. Submit a fixed '
 'action sequence. Read terrain_r3.py and VISUAL_R3.md for the natural ridge and approved '
 'aircraft/airfield appearance. Read TASK.md, INTERFACE.md and EVALUATION.md for all thresholds, units, '
 'windows and failure rules. Develop a fixed action sequence in one deterministic scene. Final '
 'evaluation replays only the frozen actions from a fresh initial state. Use observe, step, execute, '
 'reset, get_time and export_actions. Batches return only the last actually executed observation and '
 'counts. Success does not stop execution; later actions can change the result. end_episode stops the '
 'current branch without advancing or submitting. Rewind is available only when feedback.json enables '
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
 'callbacks or final program execution. Final maximum: 20000 complete actions. Numerical/infrastructure '
 'faults are invalid runs, not task zeros.')

SIMULATOR_SOURCE_MAX_BYTES = 67108864

PUBLIC_DOCS_ROOT = ROOT / 'doc/release/task_spec' / TASK_ID

PUBLIC_CLIENT_FILE = HERE.parent / 'c3_common/d8_client.py'

PUBLIC_SDK_EXAMPLE_FILE = HERE / 'sdk_example.py'

STYLE = str(HERE / 'blender_scene.py')

SPEC = SharedSpec(**vars(spec_from_dict(_CONTRACT['interface'])))

_PUBLIC_SPEC = _CONTRACT['scene']

from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    from caesrbench.tasks.c3_common.current_scoring import public_scoring
    out = deepcopy(_PUBLIC_SPEC)
    out['scoring'] = public_scoring(TASK_ID, out['scoring'])
    return out

PUBLIC_FILES = {'aircraft_model.xml': HERE / 'assets/aircraft/d83_c172p/d83_c172p.xml',
'VISUAL_GUIDE.md': ROOT / 'doc/release/task_spec/D8.3/VISUAL_GUIDE.md',
'VISUAL_LEGEND.png': ROOT / 'doc/release/task_spec/D8.3/VISUAL_LEGEND.png',
'VISUAL_LEGEND.svg': ROOT / 'doc/release/task_spec/D8.3/VISUAL_LEGEND.svg',
'terrain_r3.py': HERE / 'terrain_r3.py',
'VISUAL_R3.md': ROOT / 'doc/release/task_spec/D8.3/VISUAL_R3.md'}

SIMULATOR_ASSET_FILES = {'manifest.json': HERE / 'assets/manifest.json',
'engine/eng_io320.xml': HERE / 'assets/engine/eng_io320.xml',
'engine/prop_75in2f.xml': HERE / 'assets/engine/prop_75in2f.xml',
'visual_r3/aerial_grass_rock_diff_2k.jpg': HERE / 'assets/visual_r3/aerial_grass_rock_diff_2k.jpg',
'visual_r3/aerial_grass_rock_nor_gl_2k.jpg': HERE / 'assets/visual_r3/aerial_grass_rock_nor_gl_2k.jpg',
'visual_r3/brown_mud_03_rough_2k.jpg': HERE / 'assets/visual_r3/brown_mud_03_rough_2k.jpg',
'visual_r3/asphalt_track_nor_gl_2k.jpg': HERE / 'assets/visual_r3/asphalt_track_nor_gl_2k.jpg',
'visual_r3/asphalt_track_diff_2k.jpg': HERE / 'assets/visual_r3/asphalt_track_diff_2k.jpg',
'visual_r3/sparse_grass_nor_gl_2k.jpg': HERE / 'assets/visual_r3/sparse_grass_nor_gl_2k.jpg',
'visual_r3/sparse_grass_diff_2k.jpg': HERE / 'assets/visual_r3/sparse_grass_diff_2k.jpg',
'visual_r3/rock_face_rough_2k.jpg': HERE / 'assets/visual_r3/rock_face_rough_2k.jpg',
'visual_r3/rock_face_diff_2k.jpg': HERE / 'assets/visual_r3/rock_face_diff_2k.jpg',
'visual_r3/brown_mud_03_diff_2k.jpg': HERE / 'assets/visual_r3/brown_mud_03_diff_2k.jpg',
'visual_r3/sparse_grass_rough_2k.jpg': HERE / 'assets/visual_r3/sparse_grass_rough_2k.jpg',
'visual_r3/asphalt_track_rough_2k.jpg': HERE / 'assets/visual_r3/asphalt_track_rough_2k.jpg',
'visual_r3/brown_mud_03_nor_gl_2k.jpg': HERE / 'assets/visual_r3/brown_mud_03_nor_gl_2k.jpg',
'visual_r3/manifest.json': HERE / 'assets/visual_r3/manifest.json',
'visual_r3/inset_ground.json.gz': HERE / 'assets/visual_r3/inset_ground.json.gz',
'visual_r3/aerial_grass_rock_rough_2k.jpg': HERE / 'assets/visual_r3/aerial_grass_rock_rough_2k.jpg',
'visual_r3/rock_face_nor_gl_2k.jpg': HERE / 'assets/visual_r3/rock_face_nor_gl_2k.jpg',
'visual_r3/kloppenheim_05_puresky_2k.hdr': HERE / 'assets/visual_r3/kloppenheim_05_puresky_2k.hdr',
'aircraft/d83_c172p/d83_c172p.xml': HERE / 'assets/aircraft/d83_c172p/d83_c172p.xml'}

SIMULATOR_DEPENDENCIES = ((ROOT / 'data/d8/runtime/jsbsim-1.2.3',{'jsbsim': ('jsbsim', '1.2.3')}),)

class Gateway(_Gateway):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, final_max_ticks=FINAL_MAX_TICKS, **kwargs)

from dataclasses import replace

from . import evaluation, physics

from .flight_rules import Scene

def scene():
    return Scene(case=PROFILE, north_m=-1100., east_m=300., altitude_m=150.,
                 heading_deg=-55., terrain_enabled=True)

class World:
    spec = SPEC
    style = STYLE
    defer_blender_frames = True
    def __init__(self, *, renderer='blender', blender=None, blender_env=None, visual_version='detailed-v1', **kwargs):
        if renderer not in ('blender', None):
            raise ValueError('D8.3 uses Blender only')
        if visual_version != 'detailed-v1':
            raise ValueError('Use the current aircraft visual contract')
        self.visual_version = 'terrain-v4'
        self.renderer_kind = renderer
        self.blender = blender
        self.blender_env = blender_env
        self._renderer = None
        self.render_log = []
        self.reset()

    def reset(self):
        self.physics=physics.World(replace(scene(),case=PROFILE));self._frames={};self._sample_states={};self.rows=[]

    @property
    def tick(self):return self.physics.tick

    @property
    def terminated(self):return self.physics.stop_reason is not None

    @property
    def termination_reason(self):return self.physics.stop_reason

    def step(self,row):
        if self.terminated:raise RuntimeError('Stopped branch')
        self.physics.step(row);self.rows.append(list(row))

    def observe(self,include_arrays=True):
        if self.renderer_kind and include_arrays and self._renderer is None:
            from .rendering import Renderer
            self._renderer = Renderer(blender=self.blender, env=self.blender_env, visual_version='terrain-v4')
        obs=self.physics.observe();obs.pop('time');obs.pop('tick');gnss=obs.pop('gnss')
        obs['gnss_position_ne_m']=[gnss['north_m'],gnss['east_m']]
        obs['ground_velocity_ned_mps']=gnss['ground_velocity_ned_mps']
        SPEC.validate_instruments(obs)
        if self.renderer_kind:
            # Keep the exact pose that the eager renderer would sample, including
            # the last even tick before an odd-tick batch endpoint. Do not render
            # arrays omitted by the public batch protocol.
            names=[c.name for c in SPEC.cameras if c.name not in self._sample_states or
                   (self.tick%c.every_ticks==0 and self._sample_states[c.name]['tick']!=self.tick)]
            if names:
                sampled={'tick':self.tick,'state':self.physics.state()}
                for name in names:self._sample_states[name]=sampled
            if include_arrays:
                pending={}
                for name,state in self._sample_states.items():
                    if name not in self._frames or self._frames[name]['tick']!=state['tick']:
                        pending.setdefault(state['tick'],[]).append(name)
                if pending and self._renderer is None:
                    from .rendering import Renderer
                    self._renderer=Renderer(blender=self.blender,env=self.blender_env,visual_version=self.visual_version)
                for tick,names in pending.items():
                    began=time.monotonic()
                    for name,rgb in self._renderer.render(self._sample_states[names[0]]['state'],names).items():
                        self._frames[name]={'rgb':rgb,'tick':tick,'time_s':tick*.05,'renderer':'blender-eevee'}
                    self.render_log.append((tick,time.monotonic()-began))
        obs['cameras']={}
        for cam in SPEC.cameras:
            state=self._sample_states.get(cam.name)
            if state is None:obs['cameras'][cam.name]={'tick':None,'time_s':None,'fresh':False,'omitted':True}
            elif include_arrays:obs['cameras'][cam.name]={**self._frames[cam.name],'fresh':state['tick']==self.tick}
            else:obs['cameras'][cam.name]={'tick':state['tick'],'time_s':state['tick']*.05,'fresh':False,'omitted':True}
        obs['feedback']={'terminated':self.terminated,'termination_reason':self.termination_reason}
        return obs

    def result(self):return self.public_result()

    def public_result(self):
        result=self.physics.result()
        # A single body-lateral incident may match both landing and rollout rules.
        # Keep all private events; public categorical feedback reports it once.
        times={e['reason']:e['time_s'] for e in self.physics.events}
        if ('contact_body_lateral_speed' in times and
                times.get('rollout_body_lateral_speed')==times['contact_body_lateral_speed']):
            result['violations']=[r for r in result['violations'] if r!='rollout_body_lateral_speed']
        return result

    def close(self):
        if self._renderer:self._renderer.close();self._renderer=None

    def snapshot(self):return len(self.rows)

    def restore(self,count):
        rows=self.rows[:count];self.reset()
        for row in rows:self.step(row)

def public_robot_model():
    return {'schema_version': 'd83-aircraft-public-v1',
     'mass_kg': 852.7536556,
     'span_m': 10.912,
     'source': 'JSBSim educational c172p derivative',
     'actuators': {'schema_version': 'c3-action-v2',
                   'control_dt_s': 0.05,
                   'fields': [{'name': 'aileron',
                               'size': 1,
                               'low': [-1.0],
                               'high': [1.0],
                               'unit': 'normalized',
                               'description': '',
                               'rate_limit': 2.0,
                               'response_tau_s': None},
                              {'name': 'elevator',
                               'size': 1,
                               'low': [-1.0],
                               'high': [1.0],
                               'unit': 'normalized',
                               'description': '',
                               'rate_limit': 2.0,
                               'response_tau_s': None},
                              {'name': 'rudder',
                               'size': 1,
                               'low': [-1.0],
                               'high': [1.0],
                               'unit': 'normalized',
                               'description': '',
                               'rate_limit': 2.0,
                               'response_tau_s': None},
                              {'name': 'flaps',
                               'size': 1,
                               'low': [0.0],
                               'high': [1.0],
                               'unit': 'normalized',
                               'description': '',
                               'rate_limit': 1.0,
                               'response_tau_s': None},
                              {'name': 'left_brake',
                               'size': 1,
                               'low': [0.0],
                               'high': [1.0],
                               'unit': 'normalized',
                               'description': '',
                               'rate_limit': 3.0,
                               'response_tau_s': None},
                              {'name': 'right_brake',
                               'size': 1,
                               'low': [0.0],
                               'high': [1.0],
                               'unit': 'normalized',
                               'description': '',
                               'rate_limit': 3.0,
                               'response_tau_s': None}],
                   'columns': ['aileron', 'elevator', 'rudder', 'flaps', 'left_brake', 'right_brake'],
                   'semantics': 'Targets address actuators with the published bounds, rate limits and '
                                'response dynamics; they never set body poses directly. Out-of-range values '
                                'are rejected (recoverable protocol error).'},
     'nose_steering': 'minus rudder command, source gear steering limit 10 degrees',
     'physics': '480 Hz; no hidden flight controller; fixed engine shutdown'}

def public_camera_calibration():
    return {'schema_version': 'd83-camera-calibration-v2',
     'frame': 'body forward/left/up',
     'cameras': {'forward': {'fx': 400.0,
                             'fy': 400.0,
                             'cx': 400.0,
                             'cy': 225.0,
                             'width': 800,
                             'height': 450,
                             'model': 'pinhole, no distortion',
                             'depth': False,
                             'position_m': [0.72, 0, 0.48],
                             'direction': [1, 0, -0.18],
                             'every_ticks': 2},
                 'downward': {'fx': 400.0,
                              'fy': 400.0,
                              'cx': 400.0,
                              'cy': 225.0,
                              'width': 800,
                              'height': 450,
                              'model': 'pinhole, no distortion',
                              'depth': False,
                              'position_m': [0.55, 0, -0.56],
                              'direction': [0.25, 0, -1],
                              'every_ticks': 2}}}

SIMULATOR_ASSET_FILES['_contract.json'] = CONTRACT_PATH

# Current simulator source closure; maintainer checks are not deployed.
SIMULATOR_SOURCE_FILES = ('__init__.py', 'aircraft_visuals.py', 'blender_scene.py', 'blender_worker.py', 'evaluation.py', 'flight_dynamics.py', 'flight_rules.py', 'interface.py', 'physics.py', 'rendering.py', 'submission.py', 'terrain_r3.py', 'terrain_v4.py', 'visual_config.py')
