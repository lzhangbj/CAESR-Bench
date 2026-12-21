"""D7.3 public contract and trusted world adapter. No private initial pose exports."""
import math
from pathlib import Path

from caesrbench.tasks.c3_common.interface_spec import ActionField, CameraSpec, InstrumentField, InterfaceSpec
from caesrbench.tasks.c3_common.task_world import TaskWorld
from caesrbench.tasks.c3_common.public_model import export_model
from .scene import TruckWorld, CONTROL_DT, PHYSICS_DT, STEER_RATIO, STEER_LIMIT
from .task import D73Task, PROFILE, SUBGOALS, contract
from .yard import PAINT, public_layout, BAY_BOUNDS, LANE_BOUNDS, TARGET_XY, TARGET_TOLERANCE, YAW_TOLERANCE
from .gateway import Gateway, FeedbackConfig
from .instructions import AGENT_INSTRUCTIONS, PUBLIC_GOAL, FINALIZATION_GUIDANCE

TASK_ID='D7.3'
CONTENT_VERSION='2026-11-01-c3-runtime-v3'
ACTIVE_STAGE_SECONDS=6000
BUDGET_STATUS='engineering-v4'
ONLINE_CHECKPOINT_PROTOCOL=True
PUBLIC_CLIENT_FILE=Path(__file__).with_name('client.py')
REDACT_ROOT_POSE=True
STYLE=str(Path(__file__).with_name('blender_style.py'))
ASSET_ROOT=Path(__file__).resolve().parents[4]/'data/c3/assets/bdouble'
SIMULATOR_ASSET_FILES={n:ASSET_ROOT/n for n in ('industrial_sunset_02_2k.hdr','asset_receipt.json')}
PUBLIC_BODIES=('tractor','lead','rear')
PUBLIC_WORLD_GEOMS=('ground','dock_back','dock_pillar_0','dock_pillar_1',
                    'lane_mark_0','lane_mark_1')+tuple(n for n,_,_ in PAINT)

SPEC=InterfaceSpec(TASK_ID,PROFILE,CONTROL_DT,PHYSICS_DT,
    actions=(
        ActionField('steering_wheel_target_rad',1,(-STEER_LIMIT*STEER_RATIO,),(STEER_LIMIT*STEER_RATIO,),
                    'rad','Steering wheel target, positive left; 18:1 centre-road-wheel ratio; Ackermann front steering',
                    rate_limit=.4*STEER_RATIO),
        ActionField('throttle',1,(0.,),(1.,),'fraction','Drive-wheel torque demand, 0.3 s response, multiplied by (1-brake)'),
        ActionField('brake',1,(0.,),(1.,),'fraction','Up to 1600 N m dry friction per wheel joint, on all axles'),
        ActionField('gear',1,(-1.,),(1.,),'enum','-1 reverse, 0 neutral, +1 forward; opposite gear waits for a new request below 0.15 m/s',
                    allowed_values=(-1,0,1)),
    ),
    instruments=(InstrumentField('road_speed_m_s',1,'m/s','Signed own longitudinal body speed'),
                 InstrumentField('steering_wheel_angle_rad',1,'rad','Equivalent steering wheel position from actual front steering angles'),
                 InstrumentField('gear',1,'enum','Actual gear: -1, 0 or 1',kind='int')),
    cameras=tuple(CameraSpec(n,896,672,58 if n=='front' else 68,'tractor',every_ticks=2,depth=False,
                  description='Fixed tractor-mounted RGB; no camera tracking or depth; native image orientation, not flipped')
                  for n in ('front','mirror_left','mirror_right')),
    own_base_pose=False,
    notes=('Only these three cameras and instruments are observations. No articulation encoders, IMU, depth or global pose.',
           'Time advances only with accepted actions. A stale camera retains its original timestamp.',
           'Steering target does not set wheel angles instantaneously. Brake has priority over drive demand.',
           'No demonstrations, private state or task-specific automatic driving assistance is supplied.'))


class World(TaskWorld):
    # Preserve sensor-time poses; only rasterize RGB returned by the gateway.
    defer_blender_frames = True

    def __init__(self,*,renderer='blender',spec=None,**kw):
        super().__init__(D73Task(spec),SPEC,renderer=renderer,style=STYLE,eevee_samples=8,**kw)
        self.camera_frames(include_arrays=False)

    def step(self, row):
        super().step(row)
        # Sample transforms at every declared sensor boundary, even mid-batch.
        self.camera_frames(include_arrays=False)

    def _due(self, cam):
        frame=(self._pending_frames.get(cam.name) if self.defer_blender_frames else None) or self._frames.get(cam.name)
        return frame is None or (self.tick % cam.every_ticks == 0 and frame['tick'] != self.tick)

    def _ensure_renderer(self):
        if self.renderer_kind != 'blender':
            return super()._ensure_renderer()
        if self._renderer is None:
            from caesrbench.tasks.c3_common.blender_bridge import CameraGroupRenderer
            self._renderer=CameraGroupRenderer(self.model,{c.name:(c.width,c.height) for c in self.spec.cameras},workers=3,
                 style=self.style,blender=self.blender,env=self.blender_env,eevee_samples=self.eevee_samples,
                 # Bound Blender's CPU workers on large hosts and avoid PNG
                 # compression for private local transport. RGB stays lossless.
                 depth_mode='none',rgb_format='TARGA_RAW')
        return self._renderer

    def apply(self,row):
        steer,throttle,brake,gear=row
        self.task.step([steer/STEER_RATIO,throttle,brake,gear])

    def instruments(self):
        angles=[float(self.data.joint(n).qpos[0]) for n in ('tractor_a2_l_steer','tractor_a2_r_steer')]
        return {'road_speed_m_s':self.task.world.speed(),
                'steering_wheel_angle_rad':sum(angles)/2*STEER_RATIO,'gear':self.task.world.gear}


def public_robot_model():
    world=TruckWorld()
    names=[world.model.body(i).name for i in range(1,world.model.nbody)]
    out=export_model(world.model,names,PUBLIC_WORLD_GEOMS)
    root=out['bodies']['tractor']
    root.pop('pos_in_parent_m');root.pop('quat_in_parent_wxyz')
    root['root_pose']='Not supplied: infer vehicle placement from the declared images'
    out['note']='Own-machine geometry and fixed yard geometry only; no current poses, joint angles or private initial-state measurements'
    return out


from caesrbench.tasks.c3_common.scoring_disclosure import public_specification

@public_specification
def public_spec():
    return {'schema_version':'d73-scene-dev-v4','task_id':TASK_ID,'profile':PROFILE,
            'mechanics':{'backend':'MuJoCo 3.3.2','approximation':'Low-speed flat-ground rigid vehicle; yaw-only couplings, constrained relative pitch/roll',
                         'units':'SI; x forward, y left, z up','body_masses_kg':[7000,7000,10000],
                         'wheel_mass_kg':90,'steer_carrier_mass_kg':25,'wheel_radius_m':.5,
                         'tractor_axle_x_m':[-.65,.65,3.7],'tractor_hitch_x_m':.3,
                         'lead_axle_x_m':[-6.6,-7.8],'lead_second_hitch_x_m':-8.8,
                         'rear_axle_x_m':[-8.5,-9.7,-10.9],'track_m':2.08,
                         'body_width_m':2.5,'articulation_limit_rad':1.05,'wheel_friction':[.9,.005,.0005],
                         'contact_solref':[.012,1.],'contact_solimp':[.95,.99,.001],
                         'wheel_joint_damping':8.,'articulation_damping':100.,
                         'body_inertias_kg_m2':[[6000,18000,19000],[8000,60000,62000],[11000,125000,128000]],
                         'body_com_local_m':[[1.4,0,.7],[-3.8,0,.8],[-4.7,0,.8]],
                         'steering_position_kp':90000,'steering_kv':10000,'steer_joint_damping':400,
                         'steering_torque_limit_Nm':14000,'drive_torque_per_wheel_Nm':2400,
                         'drive_law':'4 drive wheels; requested torque = 2400*gear*throttle*(1-brake)*max(0,1-abs(speed)/3); 0.3s first-order response',
                         'gear_rule':'neutral accepted at any speed; opposite gear accepted only when abs(speed)<0.15 m/s; otherwise retains current gear, request again after braking'},
            'goal':{'rear_hitch_xy_m':list(TARGET_XY),'rear_position_tolerance_xy_m':list(TARGET_TOLERANCE),
                    'rear_yaw_rad':0.,'rear_yaw_tolerance_rad':YAW_TOLERANCE,
                    'bay_xy_limits_m':list(BAY_BOUNDS),'lane_xy_limits_m':list(LANE_BOUNDS),
                    'linear_rest_m_s':.03,'angular_rest_rad_s':.01},
            'yard':public_layout(),
            'initial_state':'Fixed for this task; current poses/articulation inferred from RGB, not provided numerically',
            'terminal_conditions':['Full current docking and one-second rest automatically finish; optional finish or active wall-time expiry also end the episode',
                                   'Crossing apron lines, collision and rollover have no penalty and do not end the episode; simulator faults invalidate the run'],
            'subgoals':[{'name':s.name,'weight':s.weight,'fraction':s.fraction,'description':s.description} for s in SUBGOALS],
            'scoring':contract().metadata()}

# Current simulator source closure; maintainer checks are not deployed.
SIMULATOR_SOURCE_FILES = ('__init__.py', 'blender_style.py', 'client.py', 'gateway.py', 'instructions.py', 'interface.py', 'scene.py', 'task.py', 'yard.py')
