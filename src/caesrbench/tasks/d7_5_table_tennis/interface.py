"""Trusted live D7.5 adapter. No ball truth in public observations."""
from pathlib import Path
import copy
import numpy as np
from .scene import *
from .physics import Physics,CONTROL_DT,DRAG_COEFFICIENT,AIR_DENSITY
from .rendering import Renderer
from .gateway import Gateway, FeedbackConfig
from .instructions import AGENT_INSTRUCTIONS, PUBLIC_GOAL, FINALIZATION_GUIDANCE
from .geometry import apertures
from .game import SCORING_ID,SUBGOAL_WEIGHTS,REFERENCE_TICKS
from caesrbench.tasks.c3_common.interface_spec import ActionField,CameraSpec,InstrumentField,InterfaceSpec
from caesrbench.tasks.c3_common.public_model import export_model
PROFILE='d75-g1-table-tennis-online-dev-v12'
CONTENT_VERSION = '2026-11-01-c3-runtime-v3'
ONLINE_CHECKPOINT_PROTOCOL=True
PUBLIC_CLIENT_FILE=Path(__file__).with_name('client.py')
PUBLIC_SDK_EXAMPLE_FILE=Path(__file__).with_name('sdk_example.py')
ACTIVE_STAGE_SECONDS=6000
BUDGET_STATUS='development-v12-candidate'
SIMULATOR_SOURCE_MAX_BYTES=64*1024**2
PUBLIC_FILES={'LICENSE-G1.txt':SOURCE/'LICENSE'}
SIMULATOR_ASSET_FILES={Path(n).name:SOURCE/n if (SOURCE/n).is_file() else SOURCE/Path(n).name for n in list(verify_source()['files'])+['manifest.json']}
_DERIVED=Path(__file__).with_name('derived')
SIMULATOR_ASSET_FILES.update({n:(_DERIVED/n if (_DERIVED/n).is_file() else SOURCE/n) for n in ('compact_head.obj','visual_v10.blend','visual_v10.json')})

def make_spec(m):
 return InterfaceSpec('D7.5',PROFILE,CONTROL_DT,float(m.opt.timestep),
  actions=(ActionField('joint_targets_rad',19,tuple(map(float,m.actuator_ctrlrange[:19,0])),tuple(map(float,m.actuator_ctrlrange[:19,1])),'rad'),ActionField('gripper_opening_m',1,(0.,),(.06,),'m')),
  instruments=(InstrumentField('joint_position_rad',19,'rad'),InstrumentField('joint_velocity_rad_s',19,'rad/s'),InstrumentField('applied_target',20,'rad/m'),InstrumentField('actuator_force',20,'Nm/N'),InstrumentField('gripper_opening_m',1,'m'),InstrumentField('motor_saturated',20,'bool',kind='bool')),
  cameras=tuple(CameraSpec(n,960 if n=='head_rgb' else 640,720 if n=='head_rgb' else 480,float(m.cam_fovy[m.camera(n).id]),m.body(int(m.cam_bodyid[m.camera(n).id])).name,every_ticks=2,depth=False) for n in ['head_rgb','left_wrist_rgb']),
  notes=('refresh_ball is a separate atomic ball-only RPC; accepted refresh advances one ordinary tick.','Call observe() before controlling from a new Client/process to synchronize episode and tick. D7.5 does not support include_images=False; execute batches already omit intermediate images and defer their rendering.','No root motion, ball state, contact classifications, automatic grasp/hit/aim, resets or rollback.'))

class World:
 def __init__(self,*,renderer='blender',blender=None,blender_env=None,defer_startup=False,**kw):
  if renderer not in ('blender',None):raise ValueError('Blender RGB or model-free diagnostics only')
  self.physics=Physics();self.model=self.physics.model;self.data=self.physics.data
  self.spec=make_spec(self.model);self.invalid_reason=None;self.tick=0;self._frame_tick=None;self._frames={};self._pending_frame=None;self._sample_state=None;self._render=None
  self.renderer_kind=renderer
  self._renderer_options=dict(blender=blender,blender_env=blender_env)
  if renderer and not defer_startup:self.start_renderer()
  if not defer_startup:self._refresh_images()
 def start_renderer(self):
  if self.renderer_kind and self._render is None:self._render=Renderer(self.model,**self._renderer_options)
 def startup_observation(self):
  self.start_renderer()
  self._refresh_images()
  return self.observe()

 @property
 def terminated(self):return self.physics.judge.hits==3
 @property
 def termination_reason(self):return 'all_targets' if self.terminated else None
 def _refresh_images(self,*,defer=False):
  if self._render and (self._frame_tick is None or self.tick%2==0):
   target=self.physics.judge.hits
   # Updating the visible target must not alter live solver/acceleration state.
   render_data=copy.copy(self.data)
   render_data.mocap_pos[0]=[WALL_X-.005,HOLES[target][1],HOLES[target][2]] if target<3 else [WALL_X,0,-10]
   # Keep only the newest sensor sample. An odd-tick observation must use
   # this snapshot, not the later live pose or later scoring indicator.
   self._pending_frame=render_data;self._frame_tick=self.tick
   self._sample_state=dict(tick=self.tick,time_s=self.tick*CONTROL_DT,
       joint_position_rad=render_data.qpos[self.physics.qadr].tolist(),
       gripper_opening_m=[float(sum(render_data.joint(n).qpos[0] for n in ('finger_a_slide','finger_b_slide')))])
  if not defer:self._materialize_images()
 def _materialize_images(self):
  if self._pending_frame is not None:
   render_data=self._pending_frame
   mj.mj_forward(self.model,render_data)
   frames=self._render(render_data)
   self._frames=frames;self._pending_frame=None
 def step(self,row):
  if self.invalid_reason:raise RuntimeError(self.invalid_reason)
  committed_judge=copy.deepcopy(self.physics.judge)
  try:
   self.physics.step(row,round(CONTROL_DT/self.model.opt.timestep));self.tick+=1;self._refresh_images(defer=True)
  except Exception as exc:
   self.physics.judge=committed_judge
   self.invalid_reason='invalid_simulation: '+str(exc);raise
 def refresh_ball(self):
  if self.invalid_reason:raise RuntimeError(self.invalid_reason)
  result=self.physics.refresh_ball()
  if result['status']=='refreshed':self.step(self.physics.target.copy())
  return result
 def observe(self,include_arrays=True):
  if self.invalid_reason:raise RuntimeError(self.invalid_reason)
  if include_arrays:
   try:self._materialize_images()
   except (RuntimeError,FloatingPointError) as exc:
    self.invalid_reason='invalid_simulation: '+str(exc);raise
  w=self.physics;m,d=self.model,self.data
  forces=np.r_[d.qfrc_actuator[w.dadr],d.actuator_force[-1]];limits=np.array([m.jnt_actfrcrange[m.joint(n).id,1] for n in UPPER]+[6.])
  obs={'joint_position_rad':d.qpos[w.qadr].tolist(),'joint_velocity_rad_s':d.qvel[w.dadr].tolist(),'applied_target':w.target.tolist(),'actuator_force':forces.tolist(),'gripper_opening_m':[float(sum(d.joint(n).qpos[0] for n in ['finger_a_slide','finger_b_slide']))],'motor_saturated':(np.abs(forces)>=limits-.001).tolist()}
  self.spec.validate_instruments(obs);obs['cameras']={}
  for camera in self.spec.cameras:
   frame={'tick':self._frame_tick,'time_s':None if self._frame_tick is None else self._frame_tick*CONTROL_DT,'fresh':self._frame_tick==self.tick,'renderer':'blender-eevee'}
   if self._sample_state is not None:frame['sampled_proprioception']=copy.deepcopy(self._sample_state)
   if include_arrays and camera.name in self._frames:frame['rgb']=self._frames[camera.name].copy()
   else:frame['omitted']=True
   obs['cameras'][camera.name]=frame
  obs['feedback']={**w.judge.public(),'terminated':self.terminated,'termination_reason':self.termination_reason}
  return obs
 def public_result(self):
  if self.invalid_reason:raise RuntimeError(self.invalid_reason)
  return self.physics.judge.result(self.tick)
 def result(self):
  # Trusted archival path must remain usable after an invalid simulation.
  r=self.physics.judge.result(self.tick)
  if self.invalid_reason:r.update(score=None,completion_score=None,efficiency_score=None,success=False,valid=False)
  return {**r,'private_diagnostics':{'events':self.physics.judge.events,'ball_generations':self.physics.judge.generation,'max_ball_speed_m_s':self.physics.max_ball_speed,'max_ball_penetration_m':self.physics.max_ball_penetration,'invalid_reason':self.invalid_reason}}

 def close(self):
  if self._render:self._render.close()

from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
 m=Physics().model
 frames={}
 for name in ('grip_center','paddle_center'):
  site=m.site(name)
  frames[name]={'mount_body':m.body(int(m.site_bodyid[site.id])).name,
                'pos_in_mount_m':site.pos.tolist(),'quat_in_mount_wxyz':site.quat.tolist()}
 frames['grip_center'].update(approach_axis_in_mount=[1,0,0],opening_axis_in_mount=[0,1,0],
                             description='Geometric reference only; not a guaranteed grasp pose or ball position.')
 frames['paddle_center'].update(face_normal_axis_in_mount=[0,1,0],
                               description='Blade centre; either sign of the normal denotes a paddle face.')
 limits=[m.jnt_actfrcrange[m.joint(n).id].tolist() for n in UPPER]+[m.actuator_forcerange[-1].tolist()]
 return dict(robot={'channels':CHANNELS,'home_targets':HOME.tolist(),'target_slew_per_s':[1.]*3+[ARM_TARGET_SLEW]*14+[1.5,1.5]+[.1],'kp':[120.]*3+[120.]*4+[35.]*3+[120.]*4+[35.]*3+[12.,12.,250.],'kv':[8.]*3+[8.]*4+[2.]*3+[8.]*4+[2.]*3+[1.2,1.2,2.],
                    'effort_limits':{'range':limits,'units':['Nm']*19+['N'],
                                     'description':'Channel order. Upper joints: total applied actuator torque limits. Gripper: tendon actuator force limit; tendon length is the sum of both finger slides.'},
                    'tool_frames':frames,
                    'head':{'joints':UPPER[-2:],'mount_body':'moving_head','yaw_positive':'turn left','pitch_positive':'look down','range_rad':m.actuator_ctrlrange[17:19].tolist(),'mass_kg':.55,'neck_mass_kg':.08,'neck_mount_in_torso_m':[0,0,NECK_HEIGHT],'construction':'Task-specific compact two-axis neck; visible head, collision geometry and head_rgb move together.'},
                    'servo_semantics':'Position targets with finite effort and target slew. No gravity compensation; measured joint positions can differ from applied targets. Target slew is not a measured joint-velocity bound.'},scene={'reference_impact_m':REFERENCE_IMPACT.tolist(),'reference_impact_x_m':REFERENCE_IMPACT_X,'paddle_halfaxes_m':[.1105,.006,.0975],'paddle_mass_kg':.2028,'paddle_shape':'flat elliptical prism','paddle_boundary_segments':64,'paddle_face_axis_tool_frame':[0,1,0],'spawn_center_m':BALL.tolist(),'wall_x_m':WALL_X,'wall_thickness_m':WALL_THICKNESS,'holes_id_y_z':HOLES,'hole_radius_m':HOLE_RADIUS,'apertures':apertures()},ball={'radius_m':.02,'mass_kg':.0027,'air_density':AIR_DENSITY,'constant_drag_coefficient':DRAG_COEFFICIENT,'magnus':False,'contact_solref':[.0005,.3],'finger_contact_solref':[.003,1.],'finger_sliding_friction':.8,'validated_speed_envelope_m_s':30},scoring={'id':SCORING_ID,'formula':'20 * hits + 40 * G * min(1, 600 / max(N, 1))','reference_ticks':REFERENCE_TICKS,'success_bonus':0,'checkpoint_scope':'Each ordered full-ball crossing once; retained across refresh and misses. No grasp, release, paddle contact or flight-style prerequisite. One hit per ball generation.','efficiency_bonus':True,'refresh_penalty':False,'counting':'N includes every completed control action and each successful refresh tick; no separate refresh penalty.'},subgoals=[{'name':name,'weight':weight} for name,weight in SUBGOAL_WEIGHTS.items()],terminal_conditions=['three ordered full-ball crossings (automatic success)','optional early finish','active budget expiration'])

def public_robot_model():
 w=Physics();m=w.model
 from .geometry import public_model
 return public_model(m)
_spec=Physics();SPEC=make_spec(_spec.model);del _spec

# Current simulator source closure; maintainer checks are not deployed.
SIMULATOR_SOURCE_FILES = ('__init__.py', 'blender_style.py', 'client.py', 'game.py', 'gateway.py', 'geometry.py', 'instructions.py', 'interface.py', 'physics.py', 'rendering.py', 'scene.py', 'startup.py')
