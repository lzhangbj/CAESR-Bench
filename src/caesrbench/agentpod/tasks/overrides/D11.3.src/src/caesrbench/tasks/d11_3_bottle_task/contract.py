"""Versioned public task contract; no target values or experiment sequences."""
import json
from pathlib import Path
from .resources import resource_contract,TRANSPORT_MIN_SECONDS,TRANSPORT_BASE_SECONDS,TRANSPORT_ACTION_SECONDS
VERSION='d11.3-bottle-three-view-v4'
DT=0.0001
CONTROL_DT=0.05
from .camera_rig import CAMERAS
HERE=Path(__file__).resolve().parent
# Render scene and camera binding (only needed for RGB observations): the public data directory.
DATA=next((p for p in (HERE.parents[3]/'data/d11_3_bottle_task' if len(HERE.parents)>3 else None,Path('/public/data/d11_3_bottle_task')) if p is not None and p.is_dir()),Path('/public/data/d11_3_bottle_task'))
from caesrbench.tasks.c4_common.interaction import hidden_contract

@hidden_contract
def interface():
    metadata=json.loads((HERE/'model.json').read_text())
    return dict(version=VERSION,resources=resource_contract(),
        physics=dict(engine='MuJoCo',version='3.3.2',dt_s=DT,control_dt_s=CONTROL_DT,integrator='implicitfast',cone='elliptic',iterations=20),
        renderer=dict(blender='4.5.3',engine='CYCLES',device='CUDA',samples=8,denoiser='OPENIMAGEDENOISE',gpu_denoising=True,render_threads=8,png_compression=0,cameras=CAMERAS),
        joint_order=list(metadata['initial']),initial_command=list(metadata['initial'].values()),
        action='46 joint-position targets in radians, in published order and joint bounds; finite PD+bias-compensated torque drives; one action advances 50 ms',
        observation='Two hand-mounted first-person RGB views and one fixed side RGB view, all 960x720, plus command-derived tick/time/applied_target only. No measured joints, force, contact, object state, deformation, success flags or render timings.',
        control_assistance='None. No IK helper, grasp/twist macro, experiment routine, prerecorded evidence or target trace in the agent package.',
        execute='1..20 actions, last completed state RGB only; no contact/event early stopping',
        response_compute_limit_formula=dict(floor_s=TRANSPORT_MIN_SECONDS,base_s=TRANSPORT_BASE_SECONDS,per_action_s=TRANSPORT_ACTION_SECONDS,other_operations_s=60.0),
        allow_rewind=False,reset='Same initial state and same parameters; original deadline and cumulative action count persist',
        retry='Exact request_id and request bytes bind cached replies; expired responses cannot execute again',
        transport='Immediate publication after compute/render/encoding; bounded brokered RPC; compute limits and the original deadline remain enforced',
        operating_scope='Published approximate radial shell and analytic thread model; robot self/cross-arm collision filtered. Arbitrary controls are integrated without success or physical-event termination; physical boundaries are exactly the supplied model.')
