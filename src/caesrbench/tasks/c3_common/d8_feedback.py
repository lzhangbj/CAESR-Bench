"""D8 public projection. Unknown diagnostics are never copied to the agent.

The configuration type is shared with D9; the fixed-action envelope is separate
from the policy envelope. Call only with trusted, declared sensor payloads.
"""
from .d9_feedback import FeedbackConfig
from .scoring_disclosure import checkpoint_states

EXECUTION_REASONS = frozenset((None, 'end_episode', 'reset', 'sequence_complete',
    'stage_timeout', 'development_deadline', 'action_limit', 'horizon', 'finished',
    'numerical_failure', 'observation_failure', 'simulator_failure', 'transport_error'))
TASK_REASONS = frozenset(('fallen', 'tipped', 'safety_tilt', 'terrain_airframe_contact',
    'nonwheel_geometry_contact', 'structure_contact', 'gear_overload',
    'left_foot_out_of_bounds', 'right_foot_out_of_bounds', 'touchdown_zone',
    'touchdown_lateral_position', 'touchdown_sink', 'touchdown_yaw',
    'touchdown_lateral_speed', 'contact_body_lateral_speed', 'subsequent_contact_sink',
    'subsequent_contact_yaw', 'subsequent_contact_lateral_speed', 'runway_excursion',
    'rollout_heading', 'rollout_ground_track', 'rollout_body_lateral_speed',
    'rollout_centerline', 'rollout_airframe_excursion'))
BASIC = frozenset(('episode_id','tick','time_s','task_id','profile','mode','control_ticks',
    'terminated','execution_stopped','can_continue','requested_actions','executed_actions','episode_actions'))
CONDITION_REASONS = frozenset(('insufficient_cable_inside_slot','axial_fit','transverse_fit',
    'orientation_fit','plug_not_seated','collar_angle','lug_retention','both_hands_contact',
    'clearance_met','no_fixture_contact','inside_carry_region','carry_speed_ok','lift_duration',
    'inside_target','box_height_ok','box_level','shelf_support_ok','box_linear_speed_ok',
    'box_angular_speed_ok','hands_clear','robot_upright','robot_linear_speed_ok',
    'robot_angular_speed_ok','requires_lifted','requires_placed','placement_window',
    'stable_window','branch_ineligible','bearing_position','beam_alignment','beam_quiet',
    'end_support_load','requires_both_ends','combined_support_load','other_contact_load',
    'requires_independent_support','mechanical_detachment','hook_clear_zone'))


def reason(value, config):
    if isinstance(value, (str,type(None))) and value in EXECUTION_REASONS:
        return value
    return value if config.task_failure_details and isinstance(value,str) and value in TASK_REASONS else 'task_ended'


def result(value, config):
    out = {k:v for k,v in value.items() if k in BASIC}
    for k in ('stop_reason','termination_reason'):
        if k in value:out[k]=reason(value[k],config)
    if config.task_success and 'success' in value:out['success']=bool(value['success'])
    if config.task_progress:
        if isinstance(value.get('subgoals'),dict):
            out['subgoals']=checkpoint_states(value['subgoals'])
    if config.task_failure_details:
        violations=value.get('violations',[])
        codes=[v.get('reason') if isinstance(v,dict) else v for v in violations]
        out['violations']=[c for c in codes if isinstance(c,str) and c in TASK_REASONS]
        if isinstance(value.get('reasons'),dict):
            out['reasons']={k:[c for c in codes if isinstance(c,str) and c in CONDITION_REASONS]
                            for k,codes in value['reasons'].items() if k in
                            ('guide_A','guide_B','plug_inserted','locked','lifted','placed','released_stable',
                             'end_a','end_b','independent_support','clear_hook')
                            and isinstance(codes,list)}
    return out


def visible(value, config=None, *, instruments=()):
    config=config if isinstance(config,FeedbackConfig) else FeedbackConfig.parse(config)
    out={k:v for k,v in value.items() if k in BASIC or k in ('ok','schema_version','budget',
        'total_seconds','elapsed_seconds','remaining_seconds','deadline_monotonic')}
    for key in ('feedback','terminal','previous_terminal','result'):
        if isinstance(value.get(key),dict):out[key]=result(value[key],config)
    if isinstance(value.get('observation'),dict):
        obs=value['observation']
        out['observation']=visible(obs,config,instruments=instruments)
    for name in (*instruments,'cameras'):
        if name in value:out[name]=value[name]
    for key in ('stop_reason','termination_reason'):
        if key in value:out[key]=reason(value[key],config)
    if 'actions' in value:
        out['actions']={k:v for k,v in value['actions'].items() if k in ('control_dt_s','columns','action_chunks','rows')}
    if isinstance(value.get('error'),dict):
        error=value['error'];code=error.get('code','interface_error')
        out['error']={k:error[k] for k in ('code','batch_index','index_base','field') if k in error}
        # Never relay a raw simulator exception, even with failure details enabled.
        safe={'invalid_action':'Invalid action; check the indicated field and public schema.',
              'stale_tick':'Episode or expected tick changed; observe before retrying.',
              'episode_stopped':'Branch stopped; reset or permitted rewind before acting.',
              'forbidden':'Operation disabled for this run or stage.',
              'retry_conflict':'Request ID already used for a different payload.',
              'response_expired':'Request already processed; observe without repeating it.'}
        out['error']['message']=safe.get(code,'Interface or simulator error; consult the public protocol. Private diagnostics withheld.')
    return out
