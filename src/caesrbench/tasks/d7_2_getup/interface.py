"""Trusted C3 gateway adapter, development only; not registered as a release.

Development design scale; no reference controller is supplied.
"""
from caesrbench.tasks.c3_common.scoring_math import efficiency_fraction

from pathlib import Path
import tempfile
import numpy as np
import mujoco as mj
from caesrbench.tasks.c3_common.interface_spec import ActionField, CameraSpec, InstrumentField, InterfaceSpec
from .candidate import load_candidate, place, settle
from .session import GetupSession
from .rendering import HeadRenderer

PROFILE='d72-g1-getup-online-dev-v3'
ONLINE_CHECKPOINT_PROTOCOL=True
CAPTURE_SERVICE_DIAGNOSTICS=True
RENDER_PREFLIGHT=True
RENDER_PREFLIGHT_SECONDS=180

def renderer_preflight(world):
    frame=world.observe()['cameras']['head_rgb']
    if frame['rgb'].shape != (480,640,3) or frame['rgb'].dtype != np.uint8:
        raise ValueError('Invalid initial head image')
    return dict(status='passed',before_active_budget=True,frame_tick=frame['tick'],
                renderer='Blender 4.5.3 LTS EEVEE',initial_image_cached=True)

CONTENT_VERSION = '2026-11-01-short-process-r1'
from .gateway import Gateway, FeedbackConfig
from .instructions import AGENT_INSTRUCTIONS, FINALIZATION_GUIDANCE, PUBLIC_GOAL
PUBLIC_CLIENT_FILE=Path(__file__).with_name('client.py')
from .contract import REFERENCE_TICKS, ACTIVE_STAGE_SECONDS, public_spec, public_robot_model
from .assets import staging_files
BUDGET_STATUS='development-candidate'
REDACT_ROOT_POSE=True
SIMULATOR_ASSET_FILES=staging_files()
SIMULATOR_SOURCE_MAX_BYTES=64*1024**2  # pinned G1 meshes plus trusted source


def make_spec(model, servo):
    return InterfaceSpec('D7.2',PROFILE,.02,float(model.opt.timestep),
        actions=(ActionField('joint_targets_rad',len(servo.names),tuple(map(float,servo.limits[:,0])),tuple(map(float,servo.limits[:,1])),'rad','All declared joint position targets, finite torque and per-joint slew'),),
        instruments=(InstrumentField('joint_position_rad',len(servo.names),'rad'),InstrumentField('joint_velocity_rad_s',len(servo.names),'rad/s'),InstrumentField('applied_target_rad',len(servo.names),'rad'),InstrumentField('motor_saturated',len(servo.names),'bool',kind='bool'),InstrumentField('imu_gyro_rad_s',3,'rad/s','Pelvis-mounted raw gyro'),InstrumentField('imu_specific_force_m_s2',3,'m/s2','Pelvis-mounted raw accelerometer'),InstrumentField('tactile_force_N',12,'N','Left sole, left palm, right sole, right palm; body-local xyz'),InstrumentField('tactile_contact',4,'bool',kind='bool')),
        cameras=(CameraSpec('head_rgb',640,480,float(model.cam_fovy[model.camera('head_rgb').id]),model.body(int(model.cam_bodyid[model.camera('head_rgb').id])).name,every_ticks=5,depth=False),),own_base_pose=False,
        notes=('Ideal declared tactile instruments; no root pose or global velocity; completion feedback follows feedback.json.','Static sensor mounts, clipping limits and tactile boxes are in scene.json.instrument_calibration.','One continuing episode; no resets, stand-up assistance or policy weights.'))


class World:
    def __init__(self, *, reference_ticks=REFERENCE_TICKS, model_path=None, motor_spec_path=None, platform="g1", renderer='blender', render_directory=None, blender=None, blender_env=None, defer_startup=False):
        if renderer not in ('blender',None):raise ValueError('Only Blender RGB or explicit model-free diagnostic mode')
        if type(reference_ticks) is not int or reference_ticks<1:raise ValueError('Explicit positive development scoring scale required')
        if platform=='g1':
            from .g1_candidate import load_g1,settle_g1
            self.model,servo,default=load_g1()
            settle_fixture=settle_g1
            body_options=dict(pelvis_body='pelvis',torso_body='torso_link',hand_surface='palm')
        elif platform=='asimov':
            self.model,servo,default=load_candidate(model_path,motor_spec_path)
            settle_fixture=settle;body_options={}
        else:raise ValueError('Unknown candidate platform')
        self.data=mj.MjData(self.model)
        place(self.model,self.data,servo,default,'standing');height=float(self.data.qpos[2])
        place(self.model,self.data,servo,default,'prone');settle_fixture(self.model,self.data,servo)
        self.spec=make_spec(self.model,servo);self.reference_ticks=reference_ticks
        self._renderer=None
        self.renderer_kind=renderer
        self._session=GetupSession(self.model,self.data,servo,reference_height=height,render_rgb=None,**body_options)
        def start_renderer():
            if renderer=='blender' and self._renderer is None:
                directory=Path(render_directory or tempfile.mkdtemp(prefix='d72_mesh_parent_'))/'meshes'
                self._renderer=HeadRenderer(self.model,directory,blender=blender,blender_env=blender_env)
                self._session._render=self._renderer
                self._session._refresh_image()
        self.start_renderer=start_renderer
        if not defer_startup:
            try:
                self.start_renderer()
                if self._renderer is not None:self._session.observe()
            except BaseException:self.close();raise

    @property
    def tick(self):return self._session._world.ticks

    @property
    def terminated(self):return self._session._closed

    @property
    def termination_reason(self):return 'success' if self.checkpoints()['success'] else None

    def checkpoints(self):return self._session._window.terminal()

    def finish(self):return self._session.finish()

    def invalidate(self):
        # Observation faults invalidate comparability without rolling back any
        # already-completed action or its private checkpoint audit.
        self._session._world.failed=True
        self._session.finish()

    def fault_state(self):
        """Small trusted audit of the residual physics prefix, never public."""
        elapsed=float(self.data.time-self._session._origin)
        finite_time=bool(np.isfinite(elapsed))
        return dict(physics_time_s=elapsed if finite_time else None,
                    completed_action_time_s=self.tick*self.spec.control_dt_s,
                    uncommitted_time_s=max(0.,elapsed-self.tick*self.spec.control_dt_s) if finite_time else None,
                    warning_counts=self.data.warning.number.tolist(),
                    finite_qpos=bool(np.isfinite(self.data.qpos).all()),
                    finite_qvel=bool(np.isfinite(self.data.qvel).all()))

    def step(self,row):self._session.action(row,include_rgb=False)

    def observe(self,include_arrays=True):
        o=self._session.observe(include_rgb=include_arrays);j=o['joints'];contacts=list(o['tactile'].values())
        obs=dict(joint_position_rad=j['position_rad'],joint_velocity_rad_s=j['velocity_rad_s'],applied_target_rad=j['applied_target_rad'],motor_saturated=j['saturated'],imu_gyro_rad_s=o['imu']['angular_velocity_rad_s'],imu_specific_force_m_s2=o['imu']['specific_force_m_s2'],tactile_force_N=[v for c in contacts for v in c['force_N']],tactile_contact=[c['contact'] for c in contacts])
        self.spec.validate_instruments(obs)
        frame=o['rgb']
        if frame is None:camera=dict(tick=None,time_s=None,fresh=False,omitted=True)
        else:
            tick=self.tick-round(frame['age_s']/.02)
            camera=dict(tick=tick,time_s=tick*.02,fresh=tick==self.tick,renderer='blender-eevee')
            if include_arrays:camera['rgb']=frame['pixels']
            else:camera.update(omitted=True,fresh=False)
        obs['cameras']={'head_rgb':camera};obs['feedback']={'terminated':self.terminated}
        return obs

    def public_result(self):
        # Legacy maintainer API name; the gateway never sends this private view.
        result=self.checkpoints();p=result['persistent_fraction'];g=float(result['success'])
        valid=not self._session._world.failed
        efficiency=40*efficiency_fraction(g,self.tick,self.reference_ticks)
        return dict(score=60*p+efficiency if valid else None,success=bool(g) and valid,
            completion_score=60*p if valid else None,success_score=0. if valid else None,
            efficiency_score=efficiency if valid else None,progress=p,
            subgoals={k:dict(weight=1.,credit=float(v)) for k,v in result['predicates'].items()},
            scoring_id='d72-getup-r500-20261101',reference_ticks=self.reference_ticks,
            exponent_k=1.,control_ticks=self.tick,valid=valid,status='valid' if valid else 'invalid')

    def result(self):
        return {**self.public_result(),'private_diagnostics':self._session._window.diagnostics()}

    def close(self):
        if self._renderer is not None:self._renderer.close()


# A compiled model supplies the exact ordered bounds, without creating an episode.
from .g1_candidate import load_g1 as _load_spec_model
_spec_model, _spec_servo, _ = _load_spec_model()
SPEC=make_spec(_spec_model,_spec_servo)
del _spec_model, _spec_servo, _

# Current simulator source closure; maintainer checks are not deployed.
SIMULATOR_SOURCE_FILES = ('__init__.py', 'actuation.py', 'assets.py', 'blender_style.py', 'candidate.py', 'client.py', 'contract.py', 'evaluation.py', 'g1_candidate.py', 'gateway.py', 'instructions.py', 'interface.py', 'observations.py', 'rendering.py', 'room_layout.py', 'session.py')
