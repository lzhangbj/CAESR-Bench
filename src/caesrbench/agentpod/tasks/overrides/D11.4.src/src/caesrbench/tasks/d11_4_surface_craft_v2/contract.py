"""Versioned agent-visible task identities and experiment contract."""
import math
from .resources import resource_contract
from .model import H, CONTROL_DT, INITIAL_POSITION, INITIAL_YAW

VERSION = 'd11.4-offshore-engineering-v1'
EPISODE_STEPS = 200
MAX_BATCH = 100
ACTION_LOW = (0.0, -math.radians(25))
ACTION_HIGH = (100.0, math.radians(25))


from caesrbench.tasks.c4_common.interaction import hidden_contract

@hidden_contract
def interface():
    return dict(version=VERSION, resources=resource_contract(),
        physics=dict(model='approved reduced six-DoF boat', fixed_dt_s=H, control_dt_s=CONTROL_DT, integrator='RK4'),
        renderer=dict(blender='4.5.3', engine='CYCLES', device='CUDA', samples=8,
                      denoiser='OPENIMAGEDENOISE', gpu_denoising=True, cameras=['ego'], resolution=[800,450]),
        reset_state=dict(position_m=list(INITIAL_POSITION), yaw_rad=INITIAL_YAW, all_other_states_zero=True),
        action=dict(order=['shaft_command_rad_s','rudder_command_rad'], low=ACTION_LOW, high=ACTION_HIGH,
                    interval_s=CONTROL_DT, episode_steps=EPISODE_STEPS, batch_limit=MAX_BATCH),
        episode='200 actions = 10 simulated seconds, fixed by action count; reset required before further actions. Batches exceeding remaining steps are rejected atomically.',
        observation='Only ego lossless RGB, tick/time and input-driven shaft/rudder telemetry. No IMU, world pose, velocity, force, shoreline distance or collision flags.',
        cameras='Rigid full-six-DoF onboard camera; constant body mount is public, moving world transform is private. Shore views are maintainer-only.',
        reset='Identical initial state and fixed wave phase; the hidden world, total action count and wall deadline never reset.',
        retry='request_id binds exact request; four replies cached and used IDs tombstoned. Retry the identical request, not a new action id.',
        rewind=False,
        transport='Immediate publication after compute/render/encoding; bounded brokered RPC; compute limits and the original deadline remain enforced',
        cost_scope='Subsecond target applies to a single warm simulation+RGB step; cold start, broker/network and multi-action batches are reported separately.')
