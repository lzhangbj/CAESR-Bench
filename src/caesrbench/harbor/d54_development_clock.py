"""Serial original D54 rollouts inside one immutable development session.

Pure protocol accounting only: a stopped pair is not a Pod release or accepted
artifact. The task backend must own actual role transports and process receipts.
"""
from .d5_time_policy import EXECUTION_SECONDS
import json
from .development import DevelopmentSession
from .d54_development_context import D54DevelopmentContext
from .d54_native_pair import D54PreparedPair
from .schema import ContractError,digest


class D54DevelopmentRollouts:
    def __init__(self,*,session,context,package_root,lease_id):
        if (type(session) is not DevelopmentSession or type(context) is not D54DevelopmentContext
                or session.binding.task_id!='D5.4' or type(lease_id) is not str or not lease_id
                or session.closed or session.accepted is not None):
            raise ContractError('Exact live D54 session/context and owned lease required')
        context.verify(session.binding,package_root)
        self.session=session;self.context=context;self.package_root=package_root;self.lease_id=lease_id
        self.deadline=session.deadline;self._context_sha=context.sha256;self._binding=session.binding
        self.active=None;self._pair_sha=None;self._issued=None
        self.seen=set();self.closed=False;self.closed_activity=None;self.receipts=[]

    def verify(self):
        if (self.session.deadline is not self.deadline or self.session.budget.deadline!=self.deadline.end
                or self.context.sha256!=self._context_sha or self.session.binding is not self._binding):
            raise ContractError('D54 original development clock/context changed')
        self.context.verify(self.session.binding,self.package_root)

    def start(self,pair,ready,*,wall_now,activity_deadline=None):
        self.verify();now=self.session.clock()
        if self.closed or self.session.closed or self.session.accepted is not None or now>=self.deadline.end:
            raise ContractError('D54 development tools are closed or original deadline expired')
        if self.active is not None or type(pair) is not D54PreparedPair:
            raise ContractError('D54 development admits one original rollout at a time')
        data=pair.data;projection=data['projection'];nonce=data.get('facade_request_nonce')
        if (data.get('schema')!='harbor-d54-development-prepared-pair-v1' or data['lease_id']!=self.lease_id
                or data.get('development_deadline_monotonic')!=self.deadline.end
                or projection.get('schema')!='harbor-d54-development-case-projection-v1'
                or projection.get('context_sha256')!=self._context_sha
                or projection.get('binding_sha256')!=self.session.binding.sha256
                or projection.get('case_id') not in self.context.data['public_cases']
                or projection.get('request_nonce')!=nonce or nonce in self.seen):
            raise ContractError('D54 rollout escaped original public session or repeated a request')
        # Original static checks/freeze already consumed session time. Service
        # and model startup have not occurred: both ready records prove that.
        if activity_deadline is None:end=min(now+EXECUTION_SECONDS,self.deadline.end)
        else:
            from .budgets import Deadline
            if type(activity_deadline) is not Deadline or not now<activity_deadline.end<=min(now+EXECUTION_SECONDS,self.deadline.end):
                raise ContractError('D54 child activity must remain within its issued original session')
            end=activity_deadline.end
        messages=pair.start(ready,seconds=end-now,now=now,wall_now=wall_now)
        self.active=pair;self._pair_sha=pair.sha256;self._issued=pair._issued
        self.closed_activity=None;self.seen.add(nonce)
        return messages

    def close_activity(self,pair):
        self.verify()
        if pair is not self.active or pair.sha256!=self._pair_sha or pair._issued!=self._issued:
            raise ContractError('D54 closes only the current original pair')
        if self.closed_activity is None:self.closed_activity=self.session.clock()
        # Ordinary intermediate cleanup consumes3600s. Once the session expires,
        # only the separate final backend cleanup may recover resources; no
        # feedback or next case can use that final cleanup interval.
        return min(self.closed_activity+120,pair.deadline+120,self.deadline.end)

    def stopped(self,pair,**receipts):
        self.verify();now=self.session.clock()
        if pair is not self.active or pair.sha256!=self._pair_sha or pair._issued!=self._issued or self.closed_activity is None:
            raise ContractError('D54 stop proof is not for the closed current activity')
        end=min(self.closed_activity+120,pair.deadline+120,self.deadline.end)
        if now>=end:
            self.closed=True
            raise TimeoutError('D54 intermediate cleanup cannot extend the original session')
        proof=pair.stopped(**receipts)
        if proof.get('process_writers_stopped') is not True:raise ContractError('D54 original dual stop remains unknown')
        now=self.session.clock()
        if now>=end:
            self.closed=True
            raise TimeoutError('D54 stop authentication finished after original cleanup/session deadline')
        row=dict(schema='harbor-d54-development-stopped-pair-v1',pair_sha256=pair.sha256,
            development_deadline_monotonic=self.deadline.end,activity_deadline_monotonic=pair.deadline,
            activity_closed_monotonic=self.closed_activity,stop_observed_monotonic=now,cleanup_deadline_monotonic=end,
            original_stopped_proof_sha256=digest(proof),status=proof['status'],process_writers_stopped=True,
            resource_release_confirmed=False,accepted_artifact=False,feedback_authorized=False,
            session_open=not self.closed and not self.session.closed and self.session.accepted is None)
        # A genuine feedback result additionally requires the task driver's
        # authenticated terminal/validation observation before activity expiry.
        self.receipts.append(json.dumps(row,sort_keys=True));self.active=None;self._pair_sha=None;self._issued=None;return row

    def cancel(self):
        self.closed=True
        if self.active is not None and self.closed_activity is None:self.closed_activity=self.session.clock()
