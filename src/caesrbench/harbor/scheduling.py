"""Versioned, explicit finite Harbor queue scope and pre-POST creation claims.

A scope never reads environment overrides. Historical native callers remain
training/one attempt. New plan identities must include the canonical scope.
"""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import threading

from caesrbench.runtime.scheduling import QUEUE_ORDER, QUEUE_PRIORITIES, selected_queue_order
from .schema import ContractError, canonical_bytes, digest


@dataclass(frozen=True)
class SchedulingScope:
    _json: str

    @classmethod
    def create(cls, *, queue_start='training', units=1, max_attempts=1):
        if not isinstance(queue_start,str) or not queue_start or queue_start not in QUEUE_ORDER:
            raise ContractError('Harbor queue start must be an explicit nonempty allowlisted string')
        try:order=selected_queue_order(queue_start)
        except ValueError as exc:raise ContractError(str(exc)) from exc
        if type(units) is not int or not 1<=units<=10000:
            raise ContractError('Finite positive scheduling unit bound required')
        if type(max_attempts) is not int or not 1<=max_attempts<=len(order):
            raise ContractError('Queue attempt bound exceeds selected suffix')
        value=dict(schema='harbor-queue-scope-v1',queue_order=list(order),attempt_order=list(order[:max_attempts]),
            priorities={q:QUEUE_PRIORITIES[q] for q in order},preemption_policy='Never',
            units=units,max_attempts=max_attempts,max_pod_creations=units*max_attempts,
            queue_deadline_reset=False,allow_switch_after_runtime=False)
        return cls(canonical_bytes(value).decode())

    @classmethod
    def from_dict(cls,value):
        if not isinstance(value,dict) or not isinstance(value.get('queue_order'),list) or not value['queue_order']:
            raise ContractError('Exact Harbor scheduling scope required')
        try:result=cls.create(queue_start=value['queue_order'][0],units=value['units'],max_attempts=value['max_attempts'])
        except (KeyError,TypeError) as exc:raise ContractError('Incomplete Harbor scheduling scope') from exc
        if result.data!=value:raise ContractError('Harbor scheduling scope identity drift')
        return result

    @property
    def data(self):return json.loads(self._json)

    @property
    def sha256(self):return digest(self.data)


class PodCreationBudget:
    """Shared finite claim ledger; every possible real POST consumes one slot.

    Failed/ambiguous creations are never refunded. Existing ledger files cannot
    be reopened as a fresh budget; the outer launch claim guards whole-run replay.
    """
    def __init__(self,scope,*,ledger_path):
        if not isinstance(scope,SchedulingScope):raise ContractError('Scheduling scope required')
        SchedulingScope.from_dict(scope.data)
        self.scope=scope;self.path=Path(ledger_path).absolute();self.claims=[];self.lock=threading.Lock()
        if '..' in self.path.parts or any(p.is_symlink() for p in (self.path,*self.path.parents)):
            raise ContractError('Ordinary creation ledger path required')
        self.path.parent.mkdir(parents=True,exist_ok=True)
        value=dict(schema='harbor-pod-creation-ledger-v1',scope=scope.data,scope_sha256=scope.sha256,claims=[])
        fd=os.open(self.path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'wb') as out:out.write(canonical_bytes(value)+b'\n');out.flush();os.fsync(out.fileno())

    def claim(self,*,unit,pod,namespace,queue):
        with self.lock:
            data=json.loads(self.path.read_text())
            if data.get('scope_sha256')!=self.scope.sha256 or data.get('scope')!=self.scope.data or data.get('claims')!=self.claims:
                raise ContractError('Creation claim ledger changed')
            spec=self.scope.data
            if any(not isinstance(x,str) or not x for x in (unit,pod,namespace,queue)):
                raise ContractError('Exact unit and Pod identities required')
            units={row['unit'] for row in self.claims}
            prior=[row for row in self.claims if row['unit']==unit]
            if (len(self.claims)>=spec['max_pod_creations'] or len(prior)>=spec['max_attempts']
                    or (unit not in units and len(units)>=spec['units'])):
                raise ContractError('Finite actual Pod creation bound exhausted')
            if queue!=spec['attempt_order'][len(prior)] or any(row['pod']==pod and row['namespace']==namespace for row in self.claims):
                raise ContractError('Pod creation queue/order/name differs from finite scope')
            row=dict(index=len(self.claims)+1,unit=unit,pod=pod,namespace=namespace,queue=queue,
                     priority_class=QUEUE_PRIORITIES[queue],preemption_policy='Never',actual_post_may_have_started=True)
            claims=[*self.claims,row];data['claims']=claims
            temporary=self.path.with_name(self.path.name+'.pending')
            fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'wb') as out:out.write(canonical_bytes(data)+b'\n');out.flush();os.fsync(out.fileno())
            os.replace(temporary,self.path)
            directory=os.open(self.path.parent,os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(directory)
            finally:os.close(directory)
            self.claims=claims
            return row
