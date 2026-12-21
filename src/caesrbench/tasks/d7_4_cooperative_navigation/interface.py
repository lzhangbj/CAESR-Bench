"""Development-only online adapter: two Fetch robots, one clock, RGB/proprio/contact."""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks

from caesrbench.tasks.c3_common.scoring_math import efficiency_fraction

from pathlib import Path
import tempfile,math
import numpy as np
import mujoco
from caesrbench.tasks.c3_common.interface_spec import ActionField,CameraSpec,InstrumentField,InterfaceSpec
from .gateway import Gateway, FeedbackConfig
from .instructions import PUBLIC_GOAL, AGENT_INSTRUCTIONS, FINALIZATION_GUIDANCE
from .fetch_probe import Probe,ARM,FINGERS
from .full_scene import initialize
from .recovery_scene import build
from .evaluation import Judge

PROFILE='d74-fetch-recovery-online-dev-v2'
CONTENT_VERSION = '2026-11-01-c3-runtime-v3'
ONLINE_CHECKPOINT_PROTOCOL=True
PUBLIC_CLIENT_FILE=Path(__file__).with_name('client.py')
BATCH_IMAGE_DESCRIPTION='Last actual observation only; include_images=False omits arrays; acquisition tick is retained.'
BUDGET_STATUS='development-candidate-unqualified'
ACTIVE_STAGE_SECONDS=6000
PROGRESS_WEIGHTS={'T1':20.,'T2':20.,'T3':20.}
SCORING_ID='d74-base-current-r1000-20261101'
REFERENCE_TICKS=reference_ticks('D7.4')  # 50 simulated seconds design scale, not measured difficulty
REDACT_ROOT_POSE=True
from .assets import resolve,staging_files
SOURCE=resolve()
SIMULATOR_ASSET_FILES=staging_files()
SIMULATOR_SOURCE_MAX_BYTES=64*1024**2
ENCODERS=['l_wheel_joint','r_wheel_joint','torso_lift_joint','head_pan_joint','head_tilt_joint']+ARM+FINGERS
JOINTS=['torso_lift_joint','head_pan_joint','head_tilt_joint']+ARM

class RecoveryInterfaceSpec(InterfaceSpec):
    def observation_schema(self):
        out=super().observation_schema()
        out['lifecycle_fields']=['schema_version','episode_id','tick','time_s','feedback']
        out['feedback']=dict(terminated='episode is closed',can_continue='actions remain permitted',valid='not invalidated by simulator/infrastructure fault',
            success='only when enabled by trusted feedback.json',checkpoints='current device arrivals, only with progress enabled',
            note='Missing feedback is unavailable, not false. No efficiency or total score in any public reply.')
        out['sdk_reply_fields']=['ok','error','terminal','observation','requested_actions','executed_actions','control_ticks']
        for camera in out['cameras'].values():camera['note']='tick/time_s are acquisition time; last actual state only, optionally omitted arrays. No intermediate batch observations.'
        return out


def make_spec():
    import xml.etree.ElementTree as ET
    urdf=ET.parse(SOURCE/'fetch.urdf').getroot();bounds={}
    for j in urdf.findall('joint'):
        lim=j.find('limit')
        if lim is not None:bounds[j.get('name')]=(float(lim.get('lower',-math.pi)),float(lim.get('upper',math.pi)))
    actions=[];instruments=[];cameras=[]
    for i in range(2):
        prefix=f'r{i}_'
        actions.extend([ActionField(prefix+'base',2,(-.35,-.7),(.35,.7),'m/s, rad/s','Forward and yaw velocity requests; finite wheel torque and traction'),ActionField(prefix+'joints',10,tuple(bounds[n][0] for n in JOINTS),tuple(bounds[n][1] for n in JOINTS),'m, rad','Order: '+', '.join(JOINTS)),ActionField(prefix+'gripper',1,(0.,),(.08,),'m','Total finger aperture, finite-force contact')])
        instruments.extend([InstrumentField(prefix+'position',14,'m/rad','Joint order: '+', '.join(ENCODERS)),InstrumentField(prefix+'velocity',14,'m/s or rad/s'),InstrumentField(prefix+'contact_N',3,'N','Sum of normal contact magnitudes: base shell, left finger, right finger; no object identities')])
        cameras.extend([CameraSpec(f'r{i}_head_rgb',640,480,60,f'r{i}/head_camera_rgb_optical_frame',every_ticks=4,depth=False),CameraSpec(f'r{i}_wrist_rgb',640,480,65,f'r{i}/gripper_link',every_ticks=4,depth=False)])
    return RecoveryInterfaceSpec('D7.4',PROFILE,.05,.0005,tuple(actions),tuple(instruments),tuple(cameras),own_base_pose=False,batch_max_actions=500,notes=('Both robots advance together; all controls are mandatory on every tick.','Planar mobile bases and planar equipment; no lifting, adhesion or automatic grabbing.','RGB 5 Hz; encoders/contact 20 Hz. No map, poses, depth, object identities or unconfigured task feedback.','observe, step and execute accept include_images=False to omit RGB arrays while retaining proprioception, contact and camera timestamps; default is True. Camera sampling and physics timing do not change.'))
SPEC=make_spec()

class World:
    def __init__(self,*,renderer='blender',source=None,render_directory=None,blender=None,blender_env=None,defer_startup=False):
        if renderer not in ('blender',None):raise ValueError('Only Blender or explicit model-free diagnostic mode')
        self._temp=tempfile.TemporaryDirectory(prefix='d74_world_');directory=Path(self._temp.name)
        path,self.layout=build(Path(source or SOURCE),directory/'scene');self.probe=Probe(path,Path(source or SOURCE));initialize(self.probe,self.layout)
        self.model=self.probe.m;self.data=self.probe.d;self.spec=SPEC;self.tick=0;self.terminated=False;self._renderer=None;self._frames={};self._frame_tick=None;self._rendered_frame_tick=None;self._camera_data=mujoco.MjData(self.model)
        self.judge=Judge(self.model,self.layout);self.judge.update(self.data)
        self.invalid=False;self.last_complete=self._checkpoint()
        self.renderer_kind=renderer
        def start_renderer():
            if renderer=='blender' and self._renderer is None:
                from .rendering import WarehouseRenderer
                self._renderer=WarehouseRenderer(self.model,Path(render_directory or directory)/'meshes',blender=blender,blender_env=blender_env)
                self._capture()
        self.start_renderer=start_renderer
        if not defer_startup:
            try:self.start_renderer()
            except BaseException:self.close();raise

    def _capture(self):
        if self._renderer:
            self._camera_data.qpos[:]=self.data.qpos;self._camera_data.time=self.data.time;mujoco.mj_forward(self.model,self._camera_data);self._frame_tick=self.tick
    def _checkpoint(self):
        return dict(tick=self.tick,time_s=float(self.data.time),qpos=self.data.qpos.tolist(),qvel=self.data.qvel.tolist())
    def step(self,row):
        if self.invalid or self.terminated:raise RuntimeError('World is closed')
        # Validate direct trusted calls too; malformed actions must never advance the clock.
        values=self.spec.action_dict(list(row));row=self.spec.validate_action(values)
        for i in range(2):
            k=i*13;self.probe.commands[i]=tuple(row[k:k+2]);self.probe.set_targets(i,dict(zip(JOINTS,row[k+2:k+12])));self.probe.set_targets(i,{n:row[k+12]/2 for n in FINGERS})
        try:
            for _ in range(round(self.spec.control_dt_s/self.model.opt.timestep)):
                self.probe.step()
                self.judge.update(self.data)
        except Exception:
            self.invalid=True
            raise
        self.tick+=1;self.last_complete=self._checkpoint()
        if self.judge.success:self.terminated=True
        if self.tick%self.spec.cameras[0].every_ticks==0:self._capture()
    def observe(self,include_arrays=True):
        if include_arrays and self._renderer and self._rendered_frame_tick!=self._frame_tick:
            self._frames=self._renderer(self._camera_data);self._rendered_frame_tick=self._frame_tick
        obs={}
        for i in range(2):
            joints=[self.model.joint(f'r{i}/'+n) for n in ENCODERS]
            obs[f'r{i}_position']=[float(self.data.qpos[j.qposadr[0]]) for j in joints];obs[f'r{i}_velocity']=[float(self.data.qvel[j.dofadr[0]]) for j in joints]
            contact=[0.,0.,0.]
            for k,c in enumerate(self.data.contact):
                names=[self.model.geom(g).name for g in (c.geom1,c.geom2)]
                # Physical local skin sensors report contact without the other geometry's name.
                for j,part in enumerate(('base_link','l_gripper_finger','r_gripper_finger')):
                    if any(n.startswith(f'r{i}/'+part) for n in names):
                        f=np.zeros(6);mujoco.mj_contactForce(self.model,self.data,k,f);contact[j]+=abs(float(f[0]))
            obs[f'r{i}_contact_N']=contact
        self.spec.validate_instruments(obs)
        obs['cameras']={}
        for camera in self.spec.cameras:
            frame=dict(tick=self._frame_tick,time_s=None if self._frame_tick is None else self._frame_tick*self.spec.control_dt_s,fresh=self._frame_tick==self.tick)
            if include_arrays and camera.name in self._frames:frame['rgb']=self._frames[camera.name]
            else:frame['omitted']=True
            obs['cameras'][camera.name]=frame
        obs['feedback']=dict(terminated=False,termination_reason=None)
        return obs
    def public_result(self):
        p={k:self.judge.predicates[k] for k in PROGRESS_WEIGHTS};progress=sum(PROGRESS_WEIGHTS[k]*v for k,v in p.items())/sum(PROGRESS_WEIGHTS.values());g=float(self.judge.success);eff=40*efficiency_fraction(g,self.tick,REFERENCE_TICKS)
        return dict(score=60*progress+eff,success=bool(g),completion_score=60*progress,success_score=0.,efficiency_score=eff,progress=progress,subgoals={k:dict(weight=PROGRESS_WEIGHTS[k],credit=float(v)) for k,v in p.items()},scoring_id=SCORING_ID,reference_ticks=REFERENCE_TICKS,exponent_k=1.,control_ticks=self.tick)
    def result(self):
        diagnostics=dict(quiet_seconds=self.judge.quiet_seconds,max_penetration=self.probe.max_penetration,max_speed_ratio=self.probe.max_speed_ratio)
        # Fault evidence must remain serializable even if a diagnostic overflowed.
        return {**self.public_result(),'private_diagnostics':{k:float(v) if np.isfinite(v) else None for k,v in diagnostics.items()}}
    def close(self):
        if self._renderer:self._renderer.close()
        self._temp.cleanup()

from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    import xml.etree.ElementTree as ET
    joints={}
    for joint in ET.parse(SOURCE/'fetch.urdf').getroot().findall('joint'):
        limit=joint.find('limit');name=joint.get('name')
        if limit is not None and name in ENCODERS:
            joints[name]=dict(effort_limit=float(limit.get('effort')),velocity_limit=float(limit.get('velocity')))
    control=dict(joints=joints,joint_target_slew_fraction=.8,wheel_radius_m=.0603,wheel_half_track_m=.18738,wheel_traction_coefficient=.7,arm_pd=[500.,35.],joint_pd_overrides={'wrist_roll_joint':[500.,8.]},torso_pd=[3000.,150.],head_pd=[8.,1.],finger_velocity_servo_gain=800.,finger_velocity_request_limit_m_s=.04,gravity_feedforward='Bounded together with commanded effort',base_braking='Finite wheel torque and traction; no pose lock')
    from .evaluation import BASE_GEOMS, BASE_DIMENSIONS, BOUNDARY_EPS
    return dict(task_id='D7.4',status=BUDGET_STATUS,objective=PUBLIC_GOAL,
        mechanics=dict(control=control,bases='Planar differential drive; finite wheel torque and traction, no pose lock.',
            equipment='Planar rigid bodies with finite sliding/turning resistance; direction-dependent dry resistance for T2. Ordinary contact only; no automatic grasp. Collisions and lost grasps do not end the episode.'),
        observations='Four onboard RGB cameras, joint encoders and local contact forces. Wheel slip invalidates naive odometry. No map, external poses, depth or external object identities in sensors.',
        subgoals=[dict(name=k,weight=v,description=k+' base entirely inside its matching dock without touching the line; current state only') for k,v in PROGRESS_WEIGHTS.items()],
        terminal_conditions=['Full success automatically stops at the completed action boundary', 'Active wall deadline', 'Optional early finish'],
        budget=dict(active_seconds=6000,actions=None,calls=None,resets=False),
        forbidden=['reset','rewind','network','private simulator/evaluator data','other agents or background model calls'],
        scoring=dict(scoring_id=SCORING_ID,weights=PROGRESS_WEIGHTS,
            formula='20*(I_T1+I_T2+I_T3)+40*success*min(1,1000/max(control_ticks,1))',
            reference_ticks=REFERENCE_TICKS,reference_basis='Design scale, not an action limit or measured optimum',
            predicates=[k+' base inside dock without touching its boundary' for k in PROGRESS_WEIGHTS],
            success_conditions=['all three current arrival predicates','targets released','equipment continuously quiet for 2 s'],
            boundary='Entire base footprint strictly inside visible line inner edge. Touching is outside. Suspended handles excluded; physical collisions remain.',
            base_geoms=BASE_GEOMS,base_dimensions_m=BASE_DIMENSIONS,boundary_equality_band_m=BOUNDARY_EPS,
            quiet_translation_m_s=.02,quiet_rotation_rad_s=.03,release_force_N=1.,
            sampling='Every 0.0005 s physics substep, post-integration state; first qualifying sample starts the hold. Success ends at a complete 0.05 s action boundary. No robot arrival or velocity condition.'))

def public_robot_model():
    from caesrbench.tasks.c3_common.public_model import export_model
    w=World(renderer=None)
    try:
        out=export_model(w.model,[w.model.body(i).name for i in range(1,w.model.nbody) if w.model.body(i).name.startswith(('r0/','r1/'))],())
        for i in range(2):
            root=out['bodies'][f'r{i}/base_link'];root.pop('pos_in_parent_m',None);root.pop('quat_in_parent_wxyz',None)
        # Exact compiled mesh coordinates in each geom frame, deduplicated.
        meshes={}
        for body in out['bodies'].values():
            for geom in body['geoms']:
                if geom['type']!='mesh':continue
                gid=w.model.geom(geom['name']).id;mid=int(w.model.geom_dataid[gid]);key=w.model.mesh(mid).name
                geom['mesh']=key
                if key not in meshes:
                    va=w.model.mesh_vertadr[mid];fa=w.model.mesh_faceadr[mid]
                    meshes[key]=dict(vertices_m=w.model.mesh_vert[va:va+w.model.mesh_vertnum[mid]].tolist(),
                        faces=w.model.mesh_face[fa:fa+w.model.mesh_facenum[mid]].tolist())
        out['meshes']=meshes
        out['mesh_convention']='Compiled vertices in geom frame; transform by geom local pose then body kinematics. MuJoCo collision uses convex hull.'
        out['encoder_order']=ENCODERS;out['joint_action_order']=JOINTS
        out['source']=dict(revision='d22b98f6c21577895f4d2e3a8bd54e329083732b',license='CC-BY-NC-SA-4.0',modifications='Planar base, task wrist camera, bounded equivalent traction, finger contact boxes.')
        return out
    finally:w.close()

# Current simulator source closure; maintainer checks are not deployed.
SIMULATOR_SOURCE_FILES = ('__init__.py', 'assets.py', 'blender_style.py', 'case_handles.py', 'client.py', 'evaluation.py', 'fetch_probe.py', 'full_scene.py', 'gateway.py', 'instructions.py', 'interface.py', 'recovery_devices.py', 'recovery_scene.py', 'rendering.py', 'retaining_handles.py')
