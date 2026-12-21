"""Pure D54 timeout proof checks; this module does not open the pipeline gate.

Only a future exact native backend context may present this proof to the shared
controller. Normal/late successes cannot use it. Remote stop observations keep
their actual remote monotonic values; parent acknowledgement has a separate
clock domain and cannot backdate an observed stop to the activity deadline.
"""
import math
import json
from .d54_native_pair import D54PreparedPair
from .schema import ContractError,digest

CLOCK='harbor-d54-original-activity-clock-v1'


def _finite(value):return type(value) in (int,float) and math.isfinite(value)


def timeout_proof(pair,*,activity_deadline,activity_closed,observed,cleanup_seconds,
                  learner_started,learner_finished,support_started,support_finished):
    if (type(pair) is not D54PreparedPair or any(not _finite(v) for v in
            (activity_deadline,activity_closed,observed,cleanup_seconds))
            or activity_deadline!=pair.deadline or not 0<cleanup_seconds<=120
            or not activity_deadline<=activity_closed<=observed<activity_deadline+cleanup_seconds):
        raise ContractError('D54 timeout requires the original activity end and one bounded cleanup interval')
    values=dict(learner_started=learner_started,learner_finished=learner_finished,
        support_started=support_started,support_finished=support_finished)
    stopped=pair.stopped(**values)
    if stopped['status']!='timeout':raise ContractError('Only authenticated original D54 timeout may finish after activity')
    left_request,left=pair.authenticate('learner',learner_started,learner_finished)
    right_request,right=pair.authenticate('support',support_started,support_finished)
    for request,row in ((left_request,left),(right_request,right)):
        if (row.get('clock_evidence_schema')!=CLOCK
                or any(not _finite(row.get(k)) for k in
                    ('started_monotonic','activity_deadline_monotonic','process_stop_observed_monotonic'))
                or not row['started_monotonic']<row['activity_deadline_monotonic']<=row['started_monotonic']+request['seconds']
                or row['process_stop_observed_monotonic']<row['started_monotonic']):
            raise ContractError('D54 original worker clock or actual stopped observation is missing')
    runsc=left.get('runsc');reasons=left.get('operational_failures')
    if (type(runsc) is not dict or runsc.get('status') not in ('timeout','cancelled')
            or runsc.get('cleanup_confirmed') is not True or runsc.get('process_identity_captured') is not True
            or runsc.get('surviving_host_processes')!=[] or runsc.get('cleanup_errors')!=[]
            or runsc.get('pipe_eof') is not True or runsc.get('launched') is not True
            or runsc.get('cleanup_allowance_seconds')!=5 or type(runsc.get('exit_code')) is not int
            or reasons not in ([],['activity_deadline'])
            or not _finite(runsc.get('execution_wall_limit_seconds'))
            or not 0<runsc['execution_wall_limit_seconds']<=left_request['seconds']
            or not _finite(runsc.get('elapsed_seconds')) or runsc['elapsed_seconds']<0
            or runsc['status']=='timeout' and runsc['elapsed_seconds']<runsc['execution_wall_limit_seconds']
            or not _finite(left.get('finished_monotonic'))
            or not left['activity_deadline_monotonic']<=left['process_stop_observed_monotonic']<=left['finished_monotonic']
            or left.get('original_prediction_validated') is not False):
        raise ContractError('D54 learner timeout or independently stopped runsc tree is unconfirmed')
    deadline_observed=left.get('activity_deadline_observed_monotonic')
    if runsc['status']=='cancelled' or reasons:
        if (reasons!=['activity_deadline'] or not _finite(deadline_observed)
                or not left['activity_deadline_monotonic']<=deadline_observed<=left['process_stop_observed_monotonic']):
            raise ContractError('D54 external cancellation cannot be relabeled as original timeout')
    return dict(schema='harbor-d54-bounded-timeout-proof-v1',prepared_pair_sha256=pair.sha256,
        lease_id=pair.data['lease_id'],case_id=pair.data['projection']['case_id'],status='timeout',
        activity_deadline_monotonic=activity_deadline,activity_transport_closed_monotonic=activity_closed,
        cleanup_deadline_monotonic=activity_deadline+cleanup_seconds,parent_observed_monotonic=observed,
        remote_stop_observations=dict(learner=left['process_stop_observed_monotonic'],
            support=right['process_stop_observed_monotonic']),remote_clock_domain='Pod host monotonic; not parent monotonic',
        stopped_rollout_sha256=digest(stopped),process_writers_stopped=True,resource_lease_released=False,
        judge_authorized=False,normal_output_accepted=False)


def seal_original_validation(pair,*,activity_deadline,observed,learner_started,learner_finished):
    """Seal an authenticated original validation observed before activity expiry.

    The returned canonical string is kept only by the exact task driver. It is
    not standalone authority: completion also requires this pair's dual stop,
    and the exact backend later authenticates the driver/launch/deadline itself.
    """
    from .schema import canonical_bytes
    if (type(pair) is not D54PreparedPair or activity_deadline!=pair.deadline
            or not _finite(observed) or not json.loads(pair._issued)['scope']['started_monotonic']<=observed<activity_deadline
            or pair.data['prepares']['learner']['schema']!='harbor-d54-static-ready-process-v3'):
        raise ContractError('D54 normal completion must be observed under the same original activity')
    request,result=pair.authenticate('learner',learner_started,learner_finished)
    validation=result.get('original_validation');finish=result.get('validation_finished_monotonic');end=result.get('validation_activity_deadline_monotonic')
    if (result.get('status')!='output_pending' or result.get('cleanup_confirmed') is not True
            or type(validation) is not dict or validation.get('status') not in ('valid','invalid_submission')
            or result.get('validator_resource_role')!='learner' or result.get('validation_within_activity') is not True
            or not _finite(finish) or not _finite(end) or not 0<=finish<end
            or result.get('clock_evidence_schema')!=CLOCK or not _finite(result.get('started_monotonic'))
            or not result['started_monotonic']<end<=result['started_monotonic']+request['seconds']):
        raise ContractError('D54 same-worker original output validation is not sealed within activity')
    from .d54_native_policy import SOURCE_PINS
    if (validation.get('schema')!='harbor-d54-original-prediction-validation-v1'
            or validation.get('original_sources')!=dict(SOURCE_PINS)
            or validation.get('original_prediction_validated') is not (validation['status']=='valid')):
        raise ContractError('D54 sealed original validator identity/outcome differs')
    output=validation.get('prediction_sha256')
    if validation['status']=='valid':
        from .schema import FileIdentity
        FileIdentity('prediction.npz',output)
    elif output is not None:raise ContractError('Invalid D54 output cannot carry an accepted capture')
    return canonical_bytes(dict(schema='harbor-d54-original-validation-seal-v1',pair_sha256=pair.sha256,
        activity_deadline_monotonic=activity_deadline,parent_observed_monotonic=observed,
        learner_started=learner_started,learner_finished=learner_finished,prediction_sha256=output)).decode()


def validated_completion_proof(pair,seal,*,activity_closed,observed,cleanup_seconds,support_started,support_finished):
    import json
    if type(seal) is not str:raise ContractError('Immutable D54 validation seal required')
    row=json.loads(seal);end=row.get('activity_deadline_monotonic');seen=row.get('parent_observed_monotonic')
    if (row.get('schema')!='harbor-d54-original-validation-seal-v1' or row.get('pair_sha256')!=pair.sha256
            or any(not _finite(v) for v in (end,seen,activity_closed,observed,cleanup_seconds))
            or end!=pair.deadline or not 0<cleanup_seconds<=120
            or not seen<=activity_closed<=observed<min(end+cleanup_seconds,activity_closed+cleanup_seconds)):
        raise ContractError('D54 validated completion exceeds original cleanup protection')
    expected=seal_original_validation(pair,activity_deadline=end,observed=seen,
        learner_started=row['learner_started'],learner_finished=row['learner_finished'])
    if seal!=expected:raise ContractError('D54 original validation seal changed')
    validation=row['learner_finished']['result']['original_validation']
    stopped=pair.stopped(learner_started=row['learner_started'],learner_finished=row['learner_finished'],
        support_started=support_started,support_finished=support_finished,validation=validation,validation_finished=seen)
    # Stop observations belong to the Pod clock; never substitute the earlier
    # validation timestamp for either actual role's stopped observation.
    _,left=pair.authenticate('learner',row['learner_started'],row['learner_finished'])
    _,right=pair.authenticate('support',support_started,support_finished)
    for role_result in (left,right):
        if (role_result.get('clock_evidence_schema')!=CLOCK
                or not _finite(role_result.get('process_stop_observed_monotonic'))
                or not _finite(role_result.get('started_monotonic'))
                or role_result['process_stop_observed_monotonic']<role_result['started_monotonic']):
            raise ContractError('D54 actual role stop observation missing')
    return dict(schema='harbor-d54-bounded-validated-completion-v1',prepared_pair_sha256=pair.sha256,
        validation_seal_sha256=digest(row),lease_id=pair.data['lease_id'],case_id=pair.data['projection']['case_id'],
        status=stopped['status'],prediction_sha256=row['prediction_sha256'],activity_deadline_monotonic=end,
        validation_parent_observed_monotonic=seen,activity_transport_closed_monotonic=activity_closed,
        parent_observed_monotonic=observed,cleanup_deadline_monotonic=min(end+cleanup_seconds,activity_closed+cleanup_seconds),
        remote_stop_observations=dict(learner=left['process_stop_observed_monotonic'],support=right['process_stop_observed_monotonic']),
        stopped_rollout_sha256=digest(stopped),process_writers_stopped=True,resource_lease_released=False,
        judge_authorized=False,normal_output_accepted=stopped['status']=='valid')


def verify_sealed_capture(proof,directory):
    """Authenticate copied output against the digest sealed before activity end."""
    from pathlib import Path
    from .schema import FileIdentity
    if (type(proof) is not dict or proof.get('schema')!='harbor-d54-bounded-validated-completion-v1'
            or proof.get('process_writers_stopped') is not True or proof.get('normal_output_accepted') is not True):
        raise ContractError('D54 capture requires the validated stopped completion')
    root=Path(directory)
    if {p.name for p in root.iterdir()}!={'prediction.npz'}:raise ContractError('D54 sealed capture inventory changed')
    FileIdentity('prediction.npz',proof['prediction_sha256']).verify(root)
    info=(root/'prediction.npz').stat()
    if info.st_nlink!=1 or info.st_size>1024**2:raise ContractError('D54 sealed capture is aliased or exceeds original bound')
    return proof['prediction_sha256']
