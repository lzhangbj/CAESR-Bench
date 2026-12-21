"""Online quick-service adapter: joint-only actions and cached two-camera RGB."""
from caesrbench.tasks.c3_common.scoring_math import efficiency_fraction

from pathlib import Path
import tempfile
import mujoco,numpy as np
from caesrbench.tasks.c3_common.interface_spec import ActionField,CameraSpec,InstrumentField,InterfaceSpec
from caesrbench.tasks.c3_common.public_model import export_model
from caesrbench.tasks.c3_common.subgoal_gateway import Gateway as BaseGateway
from caesrbench.tasks.c3_common.online_feedback import FeedbackConfig
from caesrbench.tasks.c3_common.d9_feedback import visible, feedback
from .mixer_quick import PROFILE,CONTROL_DT,PHYSICS_DT,PHYSICS_REVISION,REFERENCE_SECONDS,make_world
from .mixer_quick_judge import QuickJudge,CHECKPOINTS,LID_OPEN_ANGLE
from .robot import ASSETS,verify_assets
from .observation import ObservationRenderer

ACTIVE_STAGE_SECONDS=6000
REFERENCE_TICKS=round(REFERENCE_SECONDS/CONTROL_DT)
SCORING_ID='d71-quick-service-checkpoints-v4-r5000'
CONTENT_VERSION='d71-quick-service-contract-v4'
BUDGET_STATUS='development-candidate'
BATCH_IMAGE_DESCRIPTION='Final observation only; step/observe include RGB unless include_images=False. 10 Hz sampling cache; rendering on demand.'
PUBLIC_GOAL='Open the hinged service lid, replace the installed gearbox with the distinct spare, place the removed gearbox in the tray marked REMOVED, close the lid, and withdraw both hands. Hold the completed assembly independently and quietly for one second. One continuous episode without reset.'
CAMERAS={'side':(640,480),'right_wrist':(640,480)}
AGENT_INSTRUCTIONS='''Solve D7.1 by acting in one live, irreversible episode. Read TASK.md, INTERFACE.md and EVALUATION.md in /public, then use the public SDK and declared observations.
The committed live actions and terminal state are your submission. No files, controller package, reset, rollback or action replay are required or accepted. Full success automatically ends the run; no submit call is needed afterward. Client.finish() or the submit tool is optional early stopping and immediately scores the current episode.
Open the lid, return the old assembly to REMOVED, install the distinct new assembly, then close the lid. These four checkpoints retain credit when earned. Full success requires the correct current assembly, returned old part, closed lid, hands clear by more than 0.2 mm, and a quiet one-second hold. Execute actual holding actions: observe, get_time and finish do not advance physics.
Control both arms and hands through finite-effort joint targets. Use RGB and own-body instruments; no external part state is supplied. Read feedback.json: success is enabled by default; checkpoint progress and task failure details are optional and disabled by default. Total and efficiency scores are never returned on the public runtime channel. Batches accept at most 100 actions and return images only in the final observation; include_images=False skips rendering. Use one SDK action writer. After an ambiguous timeout call observe() to recover before issuing new actions; do not repeat a move with a fresh request ID.
Malformed or out-of-range actions are recoverable errors with zero physics steps. An invalid simulator state ends the run and is not a scored task failure. Use the actual budget.json wall-time budget; There is no cumulative action cap. get_time reports the remaining original deadline without extending it.'''
FINALIZATION_GUIDANCE='Success ends automatically. No submission package is required; finish is optional early stopping.'
SIMULATOR_SOURCE_FILES=('__init__.py','interface_mixer_quick.py','mixer_quick.py','mixer_appliance.py','mixer_appliance_asset.py','mixer_quick_judge.py','mixer_probes.py','robot.py','compact.py','assembly.py','scene.py','observation.py','visual_style_quick.py','visual_style.py')
SIMULATOR_ASSET_FILES={name:ASSETS/name for name in (*verify_assets(ASSETS)['files'],'manifest.json')}
SIMULATOR_SOURCE_MAX_BYTES=64*1024**2
PUBLIC_FILES={'robot_kinematics.py':Path(__file__).with_name('public_kinematics.py')}
class Gateway(BaseGateway):
    ALLOW_IMAGE_OMISSION=True
    REQUEST_LIMIT=None

    def __init__(self, *args, feedback_config=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.visibility = FeedbackConfig.parse(feedback_config)

    def observation(self, include_arrays=True):
        out = super().observation(include_arrays)
        out.pop('budget', None)
        state = self.world.public_result()
        out['feedback'] = feedback(dict(
            terminated=self.finished or self.terminal is not None,
            can_continue=not self.finished and self.terminal is None,
            termination_reason=self.terminal,
            success=state['success'], completion_score=state['completion_score'],
            progress=state['progress'], subgoals=state['subgoals']), self.visibility)
        return out

    def _handle(self, request):
        # Filter before caching so retries have the identical public receipt.
        out = super()._handle(request)
        filtered = visible(out, self.visibility)
        out.clear()
        out.update(filtered)
        return out

    def result(self):
        return {**super().result(), 'valid':not self.world.invalid,
                **({'fault':dict(self.world.fault)} if self.world.fault is not None else {}),
                'terminated':self.terminal is not None, 'can_continue':self.terminal is None and not self.finished,
                'physics_revision':PHYSICS_REVISION, 'content_version':CONTENT_VERSION}

    def _dispatch(self,request,op):
        if op == 'get_time':
            elapsed = max(0., self.budget.clock() - self.budget.start)
            return dict(ok=True, elapsed_seconds=elapsed,
                        remaining_seconds=max(0., self.budget.stage_seconds - elapsed),
                        deadline_monotonic=self.budget.start + self.budget.stage_seconds,
                        control_ticks=self.tick)
        try:
            return super()._dispatch(request,op)
        except (RuntimeError,FloatingPointError):
            if not self.world.invalid:raise
            self.finished=True
            self._end('invalid')
            return self._error('simulator_failure','Simulator state is invalid; episode ended.',True)

def make_spec(m,groups):
    actions=[];instruments=[]
    for side in ('left','right'):
        for kind in ('arm','hand'):
            ids=groups[side][kind];bounds=m.actuator_ctrlrange[ids]
            actions.append(ActionField(side+'_'+kind,len(ids),tuple(map(float,bounds[:,0])),tuple(map(float,bounds[:,1])),'rad','Finite-effort joint position targets with gravity feedforward',rate_limit=.5 if kind=='arm' else 1.))
        instruments.extend([InstrumentField(side+'_position',23,'rad'),InstrumentField(side+'_velocity',23,'rad/s'),InstrumentField(side+'_effort',23,'Nm'),InstrumentField(side+'_wrist_wrench',6,'N, Nm'),InstrumentField(side+'_fingertip_load',4,'N')])
    cameras=tuple(CameraSpec(n,w,h,float(m.cam_fovy[m.camera(n).id]),m.body(int(m.cam_bodyid[m.camera(n).id])).name,every_ticks=5,depth=False) for n,(w,h) in CAMERAS.items())
    return InterfaceSpec('D7.1',PROFILE,CONTROL_DT,PHYSICS_DT,tuple(actions),tuple(instruments),cameras,own_base_pose=False,batch_max_actions=100,notes=('Both robots advance together; no reset, grasp macros or automatic seating.','RGB sampled at 10 Hz, rendered on demand; batches return only their final observation.'))

class World:
    def __init__(self,*,seed=11,renderer='blender',render_directory=None,blender_env=None,blender=None,defer_startup=False):
        if renderer not in ('blender',None):raise ValueError('Use Blender or explicit model-free diagnostic mode')
        self.robot=make_world();self.model,self.data=self.robot.model,self.robot.data;self.spec=make_spec(self.model,self.robot.groups)
        self._action_ids=np.concatenate([self.robot.groups[s][k] for s in ('left','right') for k in ('arm','hand')])
        self._judge=QuickJudge(self.model);self.tick=0;self.terminated=False;self.termination_reason=None;self.invalid=False;self.fault=None
        self._temp=tempfile.TemporaryDirectory(prefix='d71_quick_');self._renderer=None;self.renderer_kind=renderer
        self._frames={};self._frame_tick=None;self._rendered_tick=None;self._camera_data=mujoco.MjData(self.model)
        def start_renderer():
            if renderer=='blender' and self._renderer is None:
                self._renderer=ObservationRenderer(self.robot,Path(render_directory or self._temp.name)/'observations',cameras=CAMERAS,env=blender_env,blender=blender,style_path=Path(__file__).with_name('visual_style_quick.py'),eevee_samples=16,rgb_format='TARGA_RAW',process_threads=4,render_threads=4)
                self._capture()
        self.start_renderer=start_renderer
        if not defer_startup:
            try:self.start_renderer()
            except BaseException:self.close();raise
    def _capture(self):
        if self._renderer:
            self._camera_data.qpos[:]=self.data.qpos;mujoco.mj_kinematics(self.model,self._camera_data);mujoco.mj_camlight(self.model,self._camera_data);self._frame_tick=self.tick
    def step(self,row):
        if self.terminated or self.invalid:raise RuntimeError('Episode has ended')
        values=self.spec.action_dict(list(row));values=self.spec.validate_action(values)
        target=np.empty(self.model.nu);target[self._action_ids]=values
        try:
            for _ in range(round(CONTROL_DT/PHYSICS_DT)):
                self.robot.step(target+self.data.qfrc_bias[self.robot.dadr]/self.model.actuator_gainprm[:,0])
                if np.any(self.data.warning.number) or not np.isfinite(self.data.qpos).all() or not np.isfinite(self.data.qvel).all():raise RuntimeError('Simulator warning or nonfinite state')
            self._judge.update(self.data)
        except BaseException as exc:
            if self.fault is None:
                self.fault=dict(type=type(exc).__name__,message=str(exc)[:1000],completed_tick=self.tick,action=[float(x) for x in row])
            self.invalid=True;self.terminated=True;self.termination_reason='invalid';raise
        self.tick+=1
        if self.tick%5==0:self._capture()
        if self._judge.success:self.terminated=True;self.termination_reason='success'
    def observe(self,include_arrays=True):
        if include_arrays and self._renderer and self._rendered_tick!=self._frame_tick:
            self._renderer.renderer.sync(self._camera_data);images=self._renderer.renderer.render()
            self._frames={n:images[n][0].copy() for n in CAMERAS};self._rendered_tick=self._frame_tick
        result={}
        for side in ('left','right'):
            ids=np.r_[self.robot.groups[side]['arm'],self.robot.groups[side]['hand']]
            result[side+'_position']=self.data.qpos[self.robot.qadr[ids]].tolist();result[side+'_velocity']=self.data.qvel[self.robot.dadr[ids]].tolist();result[side+'_effort']=self.data.actuator_force[ids].tolist()
            result[side+'_wrist_wrench']=np.r_[self.data.sensor(side+'_wrist_force').data,self.data.sensor(side+'_wrist_torque').data].tolist()
            tips={self.model.body(side+'_hand_'+f+'_tip').id:i for i,f in enumerate(('ff','mf','rf','th'))};loads=np.zeros(4)
            for i,c in enumerate(self.data.contact):
                for g in c.geom:
                    finger=tips.get(int(self.model.geom_bodyid[g]))
                    if finger is not None:
                        force=np.zeros(6);mujoco.mj_contactForce(self.model,self.data,i,force);loads[finger]+=max(0.,float(force[0]))
            result[side+'_fingertip_load']=loads.tolist()
        self.spec.validate_instruments(result)
        result['cameras']={n:dict(tick=self._frame_tick,time_s=None if self._frame_tick is None else self._frame_tick*CONTROL_DT,fresh=self._frame_tick==self.tick,**({'rgb':self._frames[n].copy()} if include_arrays and n in self._frames else {'omitted':True})) for n in CAMERAS}
        result['feedback']=dict(terminated=self.terminated,termination_reason=self.termination_reason)
        return result
    def public_result(self):
        progress=sum(self._judge.checkpoints.values())/4;success=self._judge.success and not self.invalid;efficiency=40*efficiency_fraction(success,self.tick,REFERENCE_TICKS)
        completion=60*progress if not self.invalid else 0.
        return dict(success=success,score=completion+efficiency,completion_score=completion,success_score=0.,efficiency_score=efficiency,progress=progress,subgoals={k:dict(weight=15.,credit=float(v)) for k,v in self._judge.checkpoints.items()},scoring_id=SCORING_ID,reference_ticks=REFERENCE_TICKS,control_ticks=self.tick,exponent_k=1.,valid=not self.invalid)
    def result(self):return {**self.public_result(),'private_diagnostics':dict(hands_clear=self._judge.hands_clear,quiet=self._judge.quiet,stable_since=self._judge.since,current_conditions=dict(self._judge.predicates),checkpoint_times=dict(self._judge.checkpoint_times))}
    def finish(self):
        if not self.terminated:self.terminated=True;self.termination_reason='explicit_finish'
        return self.result()
    def close(self):
        if self._renderer:self._renderer.close();self._renderer=None
        self._temp.cleanup()

from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    return dict(task_id='D7.1',profile=PROFILE,physics_revision=PHYSICS_REVISION,content_version=CONTENT_VERSION,units='SI',subgoals=[dict(name=n,weight=15.) for n in CHECKPOINTS],scoring=dict(id=SCORING_ID,formula='60*P + 40*G*min(1,R/max(N,1))',reference_ticks=REFERENCE_TICKS,exponent_k=1.,window_seconds=1.,reference_status='5000-action engineering efficiency target; no episode tick cap.',partial_credit='Four checkpoints, latched when reached at a control boundary. Closing credit requires the replacement seated AND the old part currently returned; initial closure earns nothing. Later regression keeps checkpoint credit but prevents full success and efficiency credit. Full success requires all checkpoints plus the correct current assembly, returned old part, closed lid, hands clear and quiet for one second.'),mechanics=dict(parts='Two distinct preassembled worm-wheel transmission carriers with nylon wheel, steel worm, bearings and drive spindle; pins and shims are not separately serviced.',cover='One passive hinged lid; no separate fasteners or tools.',interaction='All parts move through ordinary robot contact; no assisted grasp or seating.'),terminal_conditions=['Distinct spare seated and aligned in the receiver.','Original cassette placed in the tray marked REMOVED.','Lid closed, hands clear and all joints quiet for one second.'],tolerances=dict(seated_position_m=.002,seated_orientation_deg=5,return_position_m=.004,lid_angle_rad=.03,lid_open_angle_rad=LID_OPEN_ANGLE,hands_clearance_m=.0002),operation='One live episode; 50 Hz joint commands, no reset; automatic success or optional early finish.')

def public_robot_model():
    w=World(renderer=None)
    try:
        names=[w.model.body(i).name for i in range(1,w.model.nbody) if w.model.body(i).name.startswith(('left_','right_'))];result=export_model(w.model,names)
        result['actuators']=[dict(name=w.model.actuator(int(i)).name,joint=w.model.joint(int(w.model.actuator_trnid[i,0])).name,force_range=w.model.actuator_forcerange[i].tolist(),target_slew_rad_s=float(w.robot.slew[i])) for i in w._action_ids]
        return result
    finally:w.close()
_world=World(renderer=None);SPEC=_world.spec;_world.close();del _world
