"""Versioned D8.2 constants, shared by scoring and public contract generation."""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks, final_action_limit

from dataclasses import dataclass, asdict

PROFILE = 'd82-heavy-lift-offline-dev-v4'
SCORING_ID = 'd82-historical-r300-20261101'
STAGES = ('lifted', 'placed', 'released_stable')

@dataclass(frozen=True)
class Rules:
    control_dt_s: float = .05
    physics_dt_s: float = .001
    lift_clearance_m: float = .015
    lift_seconds: float = .5
    carry_x_min: float = .1
    carry_x_max: float = .8
    carry_y_abs_max: float = .4
    carry_speed_m_s: float = .3
    target_x_min: float = .418
    target_x_max: float = .758
    target_y_abs_max: float = .358
    box_height_error_m: float = .003
    box_tilt_rad: float = .15
    shelf_weight_fraction: float = .8
    box_speed_m_s: float = .02
    box_spin_rad_s: float = .1
    hand_gap_m: float = .015
    pelvis_tilt_rad: float = .12
    base_speed_m_s: float = .03
    base_spin_rad_s: float = .15
    window_samples: int = 21
    foot_distance_m: float = .03
    foot_duration_s: float = .1
    fallen_height_m: float = .45
    reference_ticks: int = reference_ticks('D8.2')
    final_max_ticks: int = final_action_limit('D8.2')
    active_seconds: int = 6000
    replay_seconds: int = 1800

RULES = Rules()
PLACE_CHECKS = ('inside_target','box_height_ok','box_level','shelf_support_ok',
                'box_linear_speed_ok','box_angular_speed_ok')
STABLE_CHECKS = PLACE_CHECKS + ('hands_clear','robot_upright','robot_linear_speed_ok','robot_angular_speed_ok')

def metadata():
    return dict(id=SCORING_ID,formula='60*P + 40*G*min(1,300/max(N,1))',
                subgoals=[dict(name=n,weight=1,points=20,fraction=False) for n in STAGES],
                reference_ticks=RULES.reference_ticks,exponent_k=1.,completion_max=60.,success_bonus=0.,efficiency_max=40.,
                window_samples=RULES.window_samples,window_seconds=1.,control_dt_s=RULES.control_dt_s,
                stage_credit='Historical milestones on the current effective branch; reset clears and rewind restores history.',
                success='All milestones earned AND eligible branch AND current full stable terminal window.',
                reference_status='R=300 is an efficiency target, not a demonstrated optimal solution.',thresholds=asdict(RULES))
