"""Public RGB-only experiment contract; no target truth."""
from .model import VERSION, CONTROL_DT, PHYSICS_DT, IMAGE_SIZE, SUPPORTS, SUPPORT_HEIGHT
from .resources import resource_contract

from caesrbench.tasks.c4_common.interaction import hidden_contract

@hidden_contract
def interface():
    return dict(version=VERSION,task_id='D11.1',
        control_dt_s=CONTROL_DT,physics_dt_s=PHYSICS_DT,
        physics={'engine':'MuJoCo 3.3.2','integrator':'implicitfast','cone':'elliptic',
                 'iterations':80,'tolerance':1e-10,'gravity_m_s2':[0,0,-9.81],
                 'initialization':'3 s deterministic passive settling; identical code for every model'},
        controls=['q1','q2','q3','q4','q5','q6','q7','gripper_width_m'],
        joint_target_slew_rad_s=0.5,gripper_slew_m_s=0.04,gripper_width_range_m=[0,0.08],
        operations=['observe','step','execute','reset','get_time','finish'],allow_rewind=False,
        execute_max=500,execute_observations='last actually executed state only',
        cameras=['overview','wrist'],camera_size=list(IMAGE_SIZE),camera_channels=['rgb'],
        rendering={'blender':'4.5.3 LTS','engine':'Cycles','samples':8,
                   'device':'CUDA GPU','denoiser':'GPU OpenImageDenoise',
                   'cpu_fallback':False,'persistent':True},
        sensors=[],
        observation_keys=['tick','time_s','applied_target','cameras'],
        applied_target='Slew-limited command, computed only from action history; NOT a measured joint position',
        calibration='Camera intrinsics, fixed overview pose and wrist mount are in the public model; no measured wrist extrinsics',
        geometry={'tool_axis':'+x toward navy end','origin':'fixed shaft-frame datum x=0 (no grip feature)',
                  'orientation_lines':{'+z':'red','+y':'green','-z':'blue','-y':'yellow'}},
        support={'type':'two independent fixed upward-open U cradles',
                 'centres_m':[[x,0.0,SUPPORT_HEIGHT] for x,_ in SUPPORTS],
                 'inner_radii_m':[radius for _,radius in SUPPORTS],
                 'mechanism':'World-fixed placement cradles with unilateral contacts and axial end stops; no springs, balance, moving rack or weighing scale',
                 'purpose':'Repeatable placement and recovery; experiments use gripper interaction with the bare rod'},
        recovery='reset retains the total action count and deadline; rewind forbidden',
        observations='Paused while idle; no depth, pose, force, touch, measured joints, support state or success labels',
        stopping='Drops, workspace exits and failed grasps do not stop actions or produce labels; inspect RGB',
        resources=resource_contract(),
        status='engineering candidate; agent run and difficulty review deferred')
