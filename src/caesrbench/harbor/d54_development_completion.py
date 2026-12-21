"""Exact remote D54 timeout tail inside the still-live original3600s session.

The original dual-clock/time/cancellation checks remain explicit. The current
remote pair authenticates OwnedRegularLog, actual process stop and FD closure;
pipe_eof remains false. This proof never opens the generic late-result gate.
"""
from .d54_native_pair import D54PreparedPair
from .d54_native_completion import _finite,CLOCK
from .schema import ContractError,digest


def remote_timeout_proof(pair,*,activity_deadline,activity_closed,observed,cleanup_seconds,
                  learner_started,learner_finished,support_started,support_finished):
    if (type(pair) is not D54PreparedPair or pair.data.get('schema')!='harbor-d54-remote-development-prepared-pair-v2'
            or not _finite(pair.data.get('development_deadline_monotonic'))
            or not _finite(observed) or observed>=pair.data['development_deadline_monotonic']
            or any(not _finite(v) for v in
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
            or runsc.get('pipe_eof') is not False or runsc.get('launched') is not True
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
    return dict(schema='harbor-d54-remote-development-timeout-proof-v1',
        development_deadline_monotonic=pair.data['development_deadline_monotonic'],prepared_pair_sha256=pair.sha256,
        lease_id=pair.data['lease_id'],case_id=pair.data['projection']['case_id'],status='timeout',
        activity_deadline_monotonic=activity_deadline,activity_transport_closed_monotonic=activity_closed,
        cleanup_deadline_monotonic=activity_deadline+cleanup_seconds,parent_observed_monotonic=observed,
        remote_stop_observations=dict(learner=left['process_stop_observed_monotonic'],
            support=right['process_stop_observed_monotonic']),remote_clock_domain='Pod host monotonic; not parent monotonic',
        stopped_rollout_sha256=digest(stopped),process_writers_stopped=True,resource_lease_released=False,
        judge_authorized=False,normal_output_accepted=False)

