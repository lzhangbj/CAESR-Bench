"""The fifteen current C3 execution profiles; retired profiles are unsupported."""
import importlib

PROFILES = {'d71-mixer-quick-service-dev-v1': {'task_id': 'D7.1', 'module': 'caesrbench.tasks.d7_1_tool_assembly.interface_mixer_quick', 'mode': 'online'}, 'd74-fetch-recovery-online-dev-v2': {'task_id': 'D7.4', 'module': 'caesrbench.tasks.d7_4_cooperative_navigation.interface', 'mode': 'online'}, 'd75-g1-table-tennis-online-dev-v12': {'task_id': 'D7.5', 'module': 'caesrbench.tasks.d7_5_table_tennis.interface', 'mode': 'online'}, 'd72-g1-getup-online-dev-v3': {'task_id': 'D7.2', 'module': 'caesrbench.tasks.d7_2_getup.interface', 'mode': 'online'}, 'd73-bdouble-checkpoints-online-dev-v4': {'task_id': 'D7.3', 'module': 'caesrbench.tasks.d7_3_bdouble.interface', 'mode': 'online'}, 'd82-heavy-lift-offline-dev-v5': {'task_id': 'D8.2', 'module': 'caesrbench.tasks.d8_2_heavy_lift.interface', 'submission_module': 'caesrbench.tasks.d8_2_heavy_lift.submission', 'mode': 'offline', 'shared_d8': True}, 'd83-deadstick-offline-dev-v5': {'task_id': 'D8.3', 'module': 'caesrbench.tasks.d8_3_deadstick.interface', 'submission_module': 'caesrbench.tasks.d8_3_deadstick.submission', 'mode': 'offline', 'shared_d8': True}, 'd84-beam-installation-offline-dev-v4': {'task_id': 'D8.4', 'module': 'caesrbench.tasks.d8_4_beam_installation.interface', 'submission_module': 'caesrbench.tasks.d8_4_beam_installation.submission', 'mode': 'offline', 'shared_d8': True}, 'd85-tiago-vestibule-offline-dev-v4': {'task_id': 'D8.5', 'module': 'caesrbench.tasks.d8_5_vestibule.interface', 'submission_module': 'caesrbench.tasks.d8_5_vestibule.submission', 'mode': 'offline', 'shared_d8': True}, 'd91-inhand-policy': {'task_id': 'D9.1', 'module': 'caesrbench.tasks.d9_1_inhand.interface', 'mode': 'policy', 'shared_d9': True}, 'd92-load-passage-policy': {'task_id': 'D9.2', 'module': 'caesrbench.tasks.d9_2_load_passage.interface', 'mode': 'policy', 'shared_d9': True}, 'd93-docking-policy': {'task_id': 'D9.3', 'module': 'caesrbench.tasks.d9_3_docking.interface', 'mode': 'policy', 'shared_d9': True}, 'd94-slung-load-policy': {'task_id': 'D9.4', 'module': 'caesrbench.tasks.d9_4_slung_load.interface', 'mode': 'policy', 'shared_d9': True}, 'd95-absolem-policy': {'task_id': 'D9.5', 'module': 'caesrbench.tasks.d9_5_absolem.interface', 'mode': 'policy', 'shared_d9': True}, 'd81-cable-assembly-offline-dev-v7': {'task_id': 'D8.1', 'module': 'caesrbench.tasks.d8_1_cable_assembly.interface', 'submission_module': 'caesrbench.tasks.d8_1_cable_assembly.submission', 'mode': 'offline', 'shared_d8': True}}

TASK_PROFILES = {'D7.1': 'd71-mixer-quick-service-dev-v1',
 'D7.2': 'd72-g1-getup-online-dev-v3',
 'D7.3': 'd73-bdouble-checkpoints-online-dev-v4',
 'D7.4': 'd74-fetch-recovery-online-dev-v2',
 'D7.5': 'd75-g1-table-tennis-online-dev-v12',
 'D8.1': 'd81-cable-assembly-offline-dev-v7',
 'D8.2': 'd82-heavy-lift-offline-dev-v5',
 'D8.3': 'd83-deadstick-offline-dev-v5',
 'D8.4': 'd84-beam-installation-offline-dev-v4',
 'D8.5': 'd85-tiago-vestibule-offline-dev-v4',
 'D9.1': 'd91-inhand-policy',
 'D9.2': 'd92-load-passage-policy',
 'D9.3': 'd93-docking-policy',
 'D9.4': 'd94-slung-load-policy',
 'D9.5': 'd95-absolem-policy'}

SHARED_D9_PROFILES = {'D9.1': 'd91-inhand-policy', 'D9.2': 'd92-load-passage-policy', 'D9.3': 'd93-docking-policy', 'D9.4': 'd94-slung-load-policy', 'D9.5': 'd95-absolem-policy'}

def shared_d8(profile):
    return bool(PROFILES.get(profile, {}).get("shared_d8"))

def shared_d9(profile):
    return bool(PROFILES.get(profile, {}).get('shared_d9'))


def online_checkpoints(profile):
    return profile in ('d71-mixer-quick-service-dev-v1', 'd74-fetch-recovery-online-dev-v2', 'd72-g1-getup-online-dev-v3', 'd73-bdouble-checkpoints-online-dev-v4', 'd75-g1-table-tennis-online-dev-v12')


def async_policy_control(profile):
    return shared_d9(profile)


def automatic_online_end(profile):
    """Lifecycle capability, independent of optional live checkpoint feedback."""
    return online_checkpoints(profile) or profile == 'd71-mixer-quick-service-dev-v1'


ACTIVE_SECONDS = 6000
DEVELOPMENT_TICKS = 60000
DEVELOPMENT_EPISODES = 64
POLICY_CASE_TICKS = 3000          # per-case tick horizon in policy trials and final cases (draft)
D8_REPLAY_MAX_TICKS = 60000
SERVICE_SECONDS = 1800
POLICY_LIMITS = dict(init_s=60.0, callback_s=10.0, lifetime_s=900.0)


def evaluation_stage_seconds(case_count, limits=POLICY_LIMITS):
    """Active-stage clock of a D9 evaluation session: every case may use its full policy lifetime plus a
    staging margin, within the gateway's 6000 s stage bound (budget.Budget)."""
    return int(min(ACTIVE_SECONDS, case_count * (float(limits['lifetime_s']) + 60.0)))


def policy_limits(profile):
    """Task-specific measured limits; existing profiles retain the shared defaults."""
    return dict(getattr(task_module(profile), 'POLICY_LIMITS', POLICY_LIMITS))


def task_module(profile):
    if profile not in PROFILES:
        raise ValueError('Unknown wave-1 profile %r' % profile)
    return importlib.import_module(PROFILES[profile]['module'])


def mode(profile):
    return PROFILES[profile]['mode']


def _sibling(profile, name):
    return importlib.import_module(PROFILES[profile]['module'].rsplit('.', 1)[0] + '.' + name)


def submission_module(profile):
    """D8 authority for the fixed-sequence artifact: validate / freeze / replay (task_dir/submission.py)."""
    if mode(profile) != 'offline':
        raise ValueError('%s is not an offline profile' % profile)
    if 'submission_module' in PROFILES[profile]:
        return importlib.import_module(PROFILES[profile]['submission_module'])
    return _sibling(profile, 'submission')


def policy_module(profile):
    """D9 authority for the final cases and their aggregation (task_dir/policy_eval.py)."""
    if mode(profile) != 'policy':
        raise ValueError('%s is not a policy profile' % profile)
    override = getattr(task_module(profile), 'POLICY_MODULE', None)
    return importlib.import_module(override) if override else _sibling(profile, 'policy_eval')


def build_world(profile, *, renderer='blender', **kw):
    return task_module(profile).World(renderer=renderer, **kw)


def build_gateway(profile, world, *, session_id, stage_seconds=None, clock=None, stage='development', feedback_config=None, context=None):
    """Gateway for a session of this profile.

    stage 'development' (default): the agent's session; policy mode admits only the declared development cases.
    stage 'evaluation' (policy mode): the trusted final run of a frozen policy; every declared final case
    (development and held-out) may be selected by `reset(case=...)`, and the development counters are sized
    so that they never end a case. Only the maintainer's evaluation session is built this way (session.server).
    """
    import time
    from .subgoal_gateway import Gateway
    if stage not in ('development', 'evaluation'):
        raise ValueError('stage must be development or evaluation')
    m = mode(profile)
    if context is not None:
        from .effective_contract import resolve
        explicit=resolve(profile,context=context)
        expected_seconds=explicit.active_stage_seconds if stage=='development' else explicit.final_evaluation_seconds
        if expected_seconds is None or (stage_seconds is not None and stage_seconds!=expected_seconds):
            raise ValueError('Explicit gateway budget differs from its contract')
        stage_seconds=expected_seconds
    elif stage_seconds is None:
        stage_seconds = getattr(task_module(profile), 'ACTIVE_STAGE_SECONDS', ACTIVE_SECONDS)
    kw = dict(dev_ticks=DEVELOPMENT_TICKS, dev_episodes=DEVELOPMENT_EPISODES)
    if m == 'policy':
        mod = task_module(profile)
        kw['horizon'] = getattr(mod, 'POLICY_CASE_TICKS', POLICY_CASE_TICKS)
        if stage == 'evaluation':
            names = policy_module(profile).final_case_names()
            kw.update(case_names=names, dev_ticks=min(60000, 2 * len(names) * kw['horizon']), dev_episodes=min(64, 2 * len(names)))
        else:
            kw['case_names'] = mod.public_spec()['family']['development_cases']
    if getattr(task_module(profile),'DEVELOPMENT_WALL_ONLY',False):kw['stage']=stage
    if shared_d9(profile) or shared_d8(profile) or online_checkpoints(profile):kw['feedback_config']=feedback_config
    gateway_type = getattr(task_module(profile), 'Gateway', Gateway)
    if profile == TASK_PROFILES.get(PROFILES[profile]['task_id']):
        from .effective_contract import resolve
        from .contract_gateway import bind
        gateway_type = (bind(gateway_type,resolve(profile)) if context is None else
                        bind(gateway_type,resolve(profile,context=context),require_identity=True))
    return gateway_type(world, PROFILES[profile]['task_id'], mode=m, session_id=session_id, stage_seconds=stage_seconds,
                   profile=profile, clock=clock or time.monotonic, **kw)


def budget_metadata(profile):
    m = mode(profile)
    module = task_module(profile)
    spec = module.SPEC
    from .resource_limits import metadata as resources
    result = dict(schema_version='c3-budget-v2', task_id=PROFILES[profile]['task_id'], profile=profile, mode=m,
                status=getattr(module, 'BUDGET_STATUS', 'draft'),
                active_stage_seconds=getattr(module, 'ACTIVE_STAGE_SECONDS', ACTIVE_SECONDS),
                episode_ticks=None if getattr(module,'DEVELOPMENT_WALL_ONLY',False) else (getattr(module, 'POLICY_CASE_TICKS', POLICY_CASE_TICKS) if m == 'policy' else None),
                development_total_ticks=None if (m == 'online' or getattr(module,'DEVELOPMENT_WALL_ONLY',False)) else DEVELOPMENT_TICKS,
                development_trials=None if getattr(module,'DEVELOPMENT_WALL_ONLY',False) else (1 if m == 'online' else DEVELOPMENT_EPISODES),
                final_case_ticks={'online': None, 'offline': getattr(module, 'FINAL_MAX_TICKS', D8_REPLAY_MAX_TICKS), 'policy': getattr(module, 'POLICY_CASE_TICKS', POLICY_CASE_TICKS)}[m],
                final_evaluation_seconds=(None if m == 'online' else
                    evaluation_stage_seconds(getattr(module, 'EVALUATION_CASES_PER_SESSION', 1), policy_limits(profile))
                    if m == 'policy' else getattr(module, 'FINAL_EVALUATION_SECONDS', SERVICE_SECONDS)),
                evaluation_cases_per_session=getattr(module, 'EVALUATION_CASES_PER_SESSION', 1) if m == 'policy' else None,
                null_semantics=dict(episode_ticks='unbounded' if getattr(module,'DEVELOPMENT_WALL_ONLY',False) or m == 'online' else 'not_applicable',
                    development_total_ticks='unbounded', development_trials='unbounded',
                    final_case_ticks='not_applicable', final_evaluation_seconds='not_applicable',
                    policy_limits='not_applicable', evaluation_cases_per_session='not_applicable'),
                policy_limits=policy_limits(profile) if m == 'policy' else None,
                batch_max_actions=spec.batch_max_actions, images_in_batch=getattr(module,'BATCH_IMAGE_DESCRIPTION','last observation only; single step/observe always carry frames'),
                control_dt_s=spec.control_dt_s, physics_dt_s=spec.physics_dt_s,
                sensor_rates_hz={c.name: 1.0 / (spec.control_dt_s * c.every_ticks) for c in spec.cameras},
                **resources())
    result['null_semantics'] = {key: meaning for key, meaning in result['null_semantics'].items()
                                if result[key] is None}
    return result
