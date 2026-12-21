"""Versioned independent parent ownership for 24 cloth case-stage leases.

Uses shared exact-UID recovery and existing stage scheduling, not a scheduler.
The parent must publish this scope before starting its monitored worker.
"""
import asyncio
import math
import os
import re
from pathlib import Path
import threading
import time

from .d43_native_owner import read, process_start, validate_release
from .artifact_groups import _trusted
from .owner_messages import write
from .schema import ContractError, digest

SCHEMA = 'harbor-d43-case-owner-v1'
LIMITS = {'execution': 180, 'judge': 300}


def validate_scope(scope):
    required = {'schema','case_ids','case_chain_slots','post_units','audit_directories','cleanup_seconds',
                'not_before','expires_at','binding_sha256','profile_sha256','accepted_receipt_sha256',
                'admission_sha256','owner_pid','owner_start'}
    if type(scope) is not dict or set(scope) != required or scope['schema'] != SCHEMA:
        raise ContractError('Exact finite D43 twelve-case owner scope required')
    cases = scope['case_ids']; audits = scope['audit_directories']
    if (type(cases) is not list or len(cases) != 12
            or any(type(c) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', c) for c in cases)
            or len(set(cases)) != 12 or type(audits) is not dict
            or set(audits) != {c+'/'+s for c in cases for s in LIMITS}
            or any(type(p) is not str or not p.startswith('/') or '\0' in p or '..' in Path(p).parts for p in audits.values())
            or len(set(audits.values())) != 24):
        raise ContractError('Exact finite D43 twelve-case owner scope required')
    for key, expected in (('case_chain_slots',2),('post_units',24)):
        if type(scope[key]) is not int or scope[key] != expected:
            raise ContractError('Exact finite D43 twelve-case owner scope required')
    if any(type(scope[k]) is not int or scope[k] <= 0 for k in ('owner_pid','owner_start','cleanup_seconds')) or scope['cleanup_seconds'] > 600:
        raise ContractError('Exact positive owner process and cleanup limits required')
    if (any(type(scope[k]) not in (int,float) or not math.isfinite(scope[k]) for k in ('not_before','expires_at'))
            or not 0 <= scope['not_before'] < scope['expires_at']):
        raise ContractError('Finite owner authorization times required')
    for key in ('binding_sha256', 'profile_sha256', 'accepted_receipt_sha256', 'admission_sha256'):
        if type(scope[key]) is not str or not re.fullmatch('[0-9a-f]{64}', scope[key]):
            raise ContractError('Exact case owner identity required')
    return scope


def proof_for(proof, case, stage, scope_sha):
    validate_release(proof, stage=stage, scope_sha256=scope_sha)
    if proof.get('case_id') != case or proof.get('case_owner_schema') != SCHEMA:
        raise ContractError('D43 release belongs to another case')
    return proof


class CaseOwnerClient:
    def __init__(self, root, scope_sha256):
        self.root = _trusted(root)
        self.scope = validate_scope(read(self.root / 'case-owner-scope.json'))
        self.scope_sha256 = scope_sha256
        if digest(self.scope) != scope_sha256:
            raise ContractError('D43 case owner scope changed')

    def check(self, allocation=True):
        if digest(read(self.root / 'case-owner-scope.json')) != self.scope_sha256:
            raise ContractError('D43 case owner scope changed')
        ready = read(self.root / 'controller_monitor_ready.json')
        if (self.scope['owner_pid'] != os.getppid() or self.scope['owner_start'] != process_start(os.getppid())
                or ready['pid'] != os.getppid() or ready['worker_pid'] != os.getpid()
                or ready['worker_start'] != process_start(os.getpid())):
            raise ContractError('Independent case owner is not monitoring this worker')
        if allocation and ((self.root / 'owner-stop.json').exists()
                or not self.scope['not_before'] <= time.time() < self.scope['expires_at']):
            raise ContractError('Case owner allocation window closed')

    def folder(self, case, stage):
        if case not in self.scope['case_ids'] or stage not in LIMITS:
            raise ContractError('Unknown case/stage')
        return self.root / 'case-owner' / case / stage

    def before_allocate(self, case, stage, directory):
        self.check()
        key = case + '/' + stage
        if _trusted(directory) / 'backend' != _trusted(self.scope['audit_directories'][key]):
            raise ContractError('Case resource audit directory changed')
        if stage == 'judge':
            proof_for(read(self.folder(case, 'execution') / 'release.json'), case, 'execution', self.scope_sha256)

    def begin(self, case, stage, start, deadline):
        self.check()
        if not start < deadline <= start + LIMITS[stage]:
            raise ContractError('Case activity deadline exceeds original allowance')
        folder = self.folder(case, stage); folder.mkdir(parents=True, exist_ok=True)
        write(folder / 'budget.json', dict(case_id=case, stage_id=stage, scope_sha256=self.scope_sha256,
              started_monotonic=start, deadline_monotonic=deadline))

    def finish(self, case, stage):
        self.check(allocation=False)
        write(self.folder(case, stage) / 'finished.json', dict(scope_sha256=self.scope_sha256,
              finished_monotonic=time.monotonic()))

    async def release(self, case, stage):
        self.check(allocation=False)
        folder = self.folder(case, stage); folder.mkdir(parents=True, exist_ok=True)
        identity = read(Path(self.scope['audit_directories'][case + '/' + stage]) / 'ownership.json')
        request = dict(scope_sha256=self.scope_sha256, case_id=case, stage_id=stage,
                       lease_id=identity['uid'], worker_pid=os.getpid(), worker_start=process_start(os.getpid()))
        write(folder / 'release-request.json', request)
        end = time.monotonic() + self.scope['cleanup_seconds']
        while not (folder / 'release.json').exists():
            self.check(allocation=False)
            if time.monotonic() >= end:raise TimeoutError('Independent case release timed out')
            await asyncio.sleep(.025)
        proof = proof_for(read(folder / 'release.json'), case, stage, self.scope_sha256)
        if proof.get('request_sha256') != digest(request):raise ContractError('Case release request changed')
        return proof


class CaseOwnerService:
    def __init__(self, root, scope, *, api_factory=None, clock=time.monotonic):
        self.root = _trusted(root); self.scope = validate_scope(scope); self.scope_sha256 = digest(scope)
        if scope.get('owner_pid') != os.getpid() or scope.get('owner_start') != process_start(os.getpid()):
            raise ContractError('Case owner must run in its declared independent parent')
        self.clock, self.api_factory = clock, api_factory
        self.released = set(); self.released_uids = set(); self.budgets = {}; self.stop = threading.Event(); self.thread = None; self.error = None
        for path in scope['audit_directories'].values():
            if not _trusted(path).is_relative_to(self.root):raise ContractError('Case audit escaped owner root')

    def recover(self, keys=None):
        from .harbor_supervisor import cleanup_resources
        keys = self.scope['audit_directories'] if keys is None else keys
        return cleanup_resources(self.root, (), seconds=self.scope['cleanup_seconds'], api_factory=self.api_factory,
            _audit_directories=tuple(_trusted(self.scope['audit_directories'][key]) for key in keys))

    def tick(self):
        active = set()
        for case in self.scope['case_ids']:
            for stage, limit in LIMITS.items():
                key = case + '/' + stage; folder = self.root / 'case-owner' / case / stage
                if key in self.released:continue
                if stage == 'judge' and folder.exists() and case + '/execution' not in self.released:
                    raise ContractError('Judge before independent case execution release')
                budget_path = folder / 'budget.json'
                completed = False
                if budget_path.exists():
                    budget = read(budget_path); a, b = budget.get('started_monotonic'), budget.get('deadline_monotonic')
                    if (budget.get('scope_sha256') != self.scope_sha256 or budget.get('case_id') != case
                            or budget.get('stage_id') != stage or type(a) not in (int, float)
                            or type(b) not in (int, float) or not math.isfinite(a) or not math.isfinite(b)
                            or not a < b <= a + limit or a > self.clock() + .1):
                        raise ContractError('Invalid independent case deadline')
                    if key in self.budgets and self.budgets[key] != digest(budget):
                        raise ContractError('Case deadline cannot reset')
                    self.budgets[key] = digest(budget)
                    finished = folder / 'finished.json'
                    if finished.exists():
                        row = read(finished)
                        if row.get('scope_sha256') != self.scope_sha256 or not a <= row.get('finished_monotonic', -1) < b:
                            raise ContractError('Case completion exceeds original deadline')
                        completed = True
                    elif self.clock() >= b:
                        raise TimeoutError('Independent case deadline exceeded')
                    active.add(case)
                if case + '/execution' in self.released and case + '/judge' not in self.released:active.add(case)
                request_path = folder / 'release-request.json'
                if not request_path.exists():continue
                request = read(request_path); ready = read(self.root / 'controller_monitor_ready.json')
                identity = read(Path(self.scope['audit_directories'][key]) / 'ownership.json')
                if (request.get('scope_sha256') != self.scope_sha256 or request.get('case_id') != case
                        or request.get('stage_id') != stage or not identity.get('uid') or request.get('lease_id') != identity['uid']
                        or request.get('worker_pid') != ready['worker_pid'] or request.get('worker_start') != ready['worker_start']
                        or ready.get('pid') != os.getpid() or request.get('worker_pid') == os.getpid()
                        or identity['uid'] in self.released_uids):
                    raise ContractError('Independent case release identity changed')
                cleanup = self.recover((key,))
                proof = dict(schema='harbor-d43-owner-release-v1', case_owner_schema=SCHEMA, case_id=case,
                    scope_sha256=self.scope_sha256, request_sha256=digest(request), stage_id=stage,
                    lease_id=identity['uid'], pod_identity=identity, admission_sha256=self.scope['admission_sha256'],
                    owner_pid=os.getpid(), owner_start=self.scope['owner_start'], worker_pid=ready['worker_pid'],
                    cleanup=cleanup, cleanup_confirmed=cleanup.get('cleanup_confirmed') is True, activity_completed=completed)
                proof_for(proof, case, stage, self.scope_sha256)
                write(folder / 'release.json', proof); self.released.add(key); self.released_uids.add(identity['uid'])
                if stage == 'judge':active.discard(case)
        if len(active) > 2:raise ContractError('Independent owner observed more than two case chains')

    def start(self):
        if self.thread is not None:raise ContractError('Case owner cannot restart')
        def serve():
            try:
                while not self.stop.wait(.025):self.tick()
            except BaseException as exc:
                self.error = type(exc).__name__
                write(self.root / 'owner-stop.json', dict(reason='case_owner_error', error_type=self.error))
                try:self.recover()
                finally:self.stop.set()
        self.thread = threading.Thread(target=serve, name='d43-case-owner', daemon=True); self.thread.start()

    def cleanup(self, _root=None):
        self.stop.set()
        if self.thread is not None:self.thread.join(timeout=self.scope['cleanup_seconds'])
        if self.thread is not None and self.thread.is_alive():return dict(cleanup_confirmed=False)
        return self.recover()
