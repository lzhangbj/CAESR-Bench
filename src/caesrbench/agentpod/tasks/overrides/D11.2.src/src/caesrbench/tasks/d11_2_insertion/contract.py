"""Public D11.2 finite controls and simultaneous three-view RGB contract."""
from copy import deepcopy
from .resources import resource_contract,response_slot
from .cameras import AGENT_VIEWS,WRIST_CAMERAS,OBSERVATION_RESOLUTION
VERSION='d11.2-insertion-engineering-v1'
PHYSICS_DT=1/1200
CONTROL_DT=1/30
CAMERAS={name:list(OBSERVATION_RESOLUTION) for name in AGENT_VIEWS}
from caesrbench.tasks.c4_common.interaction import hidden_contract

@hidden_contract
def interface():
    from .control import INITIAL_COMMAND,JOINT_LIMITS,ARM_SLEW,FINGER_WIDTH_SLEW
    return dict(version=VERSION,task_id='D11.2',resources=resource_contract(),
        physics=dict(engine='MuJoCo',version='3.17.0',physics_dt_s=PHYSICS_DT,control_dt_s=CONTROL_DT,
            substeps=40,integrator='implicitfast',solver='Newton',iterations=60,tolerance=1e-09,cone='elliptic',mating_solref=[-320000,-1150],other_solref=[0.004,1]),
        action_order=[f'{side}_{name}' for side in ('left','right') for name in ('q1','q2','q3','q4','q5','q6','q7','gripper_width_m')],
        action_ranges=[*JOINT_LIMITS,[0.0,0.08]]*2,initial_command=list(INITIAL_COMMAND),
        action='16 finite position commands: seven joint angles in radians and total jaw opening in metres per arm; 1/30 s per action',
        arm_slew_rad_s=ARM_SLEW,gripper_width_slew_m_s=FINGER_WIDTH_SLEW,
        control_assistance='Finite-effort joint PD plus robot gravity compensation; public robot-only inverse-kinematics utility. No grasp weld, target-pose accessor or experiment macro.',
        drive_caps=dict(arm_Nm=[87,87,87,87,12,12,12],each_finger_N=30),
        observations='RGB and command-derived tick/time/applied_target only; no measured joints, object/wrist poses, contact force, touch, success labels, render timings or depth.',
        cameras=CAMERAS,calibration=dict(overview=dict(position_m=[1.85,-2.35,1.95],look_at_m=[0,-0.02,0.91],lens_mm=48,sensor_width_mm=36),
            wrist=deepcopy(WRIST_CAMERAS),coordinates='Wrist extrinsics fixed in the corresponding hand-body frame; moving measured camera extrinsics are not returned.'),
        renderer=dict(blender='4.5.3',engine='Cycles',device='CUDA',samples=8,denoiser='OPENIMAGEDENOISE',gpu_denoising=True,cpu_fallback=False),
        operations=['observe','step','execute','reset','get_time','time_left','end_episode','finish'],
        execute='1..20 actions; last completed state only, no event-based early stopping',allow_rewind=False,
        reset='Same world and deterministic initial state; deadline and total action count persist',
        target_changes='The hidden world differs from this package in some numeric physical quantities; which and how many is not given',
        deadline='6000 active wall seconds including startup, local work, target interaction, rendering, transfer and submission; reset/reconnect/retry cannot renew it',
        transport='Immediate publication after compute/render/encoding; bounded brokered RPC; compute limits and the original deadline remain enforced',
        response_compute_limits_s=dict(observe=response_slot('observe'),step=response_slot('step',1),execute_20=response_slot('execute',20),reset=response_slot('reset')),
        scope='Independent rigid workpieces with unilateral contacts; robot intra-arm collision filtering matches the complete original model. Camera housings are ideal optical mounts, not additional collision bodies.')
