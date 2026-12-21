"""D65 trusted outer-worker timeout receipts. No guest or scientific imports."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import time
import uuid

SCOPE = 'harbor-d65-issued-command-v1'
STARTED = 'harbor-d65-command-started-v1'
FINISHED = 'harbor-d65-command-stopped-v1'
STOP_SECONDS = 30
ROLES = ('solver', 'material')
BASE = Path('/workspace/session')


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def finite(value):return type(value) in (int, float) and math.isfinite(value)


def token(value, size):
    return type(value) is str and re.fullmatch('[0-9a-f]{'+str(size)+'}', value) is not None


def read(path, *, missing=False, limit=16*1024**2):
    path = Path(path)
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('Linked D65 control receipt')
    try:fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        if missing:return None
        raise
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise ValueError('D65 control receipt is not a bounded independent file')
        raw = stream.read(limit+1)
    if len(raw)>limit:raise ValueError('D65 control receipt exceeds protection')
    return json.loads(raw)


def publish(path, value):
    """Exclusive atomic publication; a reader never sees partial JSON."""
    path = Path(path)
    if any(p.is_symlink() for p in (path.parent, *path.parent.parents)):
        raise ValueError('Linked D65 control directory')
    temporary = path.with_name('.'+path.name+'.'+uuid.uuid4().hex)
    try:
        with temporary.open('xb') as stream:
            stream.write(canonical(value)+b'\n');stream.flush();os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:temporary.unlink(missing_ok=True)


def process(pid):
    fields = (Path('/proc')/str(pid)/'stat').read_text().rsplit(')',1)[1].split()
    return dict(pid=pid, start=int(fields[19]), state=fields[0])


def scope(value):
    fields = {'schema','command_id','nonce','pod_uid','case_id','binding_sha256',
        'accepted_receipt_sha256','runtime_manifest_sha256','extension_sha256',
        'config_sha256','controller_started_monotonic','controller_deadline_monotonic',
        'process_stop_seconds'}
    if (type(value) is not dict or set(value)!=fields or value['schema']!=SCOPE
            or not token(value['command_id'],32) or not token(value['nonce'],32)
            or type(value['pod_uid']) is not str or str(uuid.UUID(value['pod_uid']))!=value['pod_uid']
            or value['case_id'] not in tuple('N'+str(i) for i in range(1,7))+tuple('C'+str(i) for i in range(1,7))
            or any(not token(value[k],64) for k in fields if k.endswith('_sha256'))
            or not finite(value['controller_started_monotonic']) or not finite(value['controller_deadline_monotonic'])
            or value['controller_deadline_monotonic']!=value['controller_started_monotonic']+1200
            or type(value['process_stop_seconds']) is not int or value['process_stop_seconds']!=STOP_SECONDS):
        raise ValueError('Exact issued D65 timeout scope required')
    return value


def directory(identifier, base=BASE):
    if not token(identifier,32):raise ValueError('Exact D65 command ID required')
    return Path(base)/'command-jobs'/identifier


def observe(identifier, nonce, base=BASE):
    """Read only this issued command; live identity is independently sampled."""
    root = directory(identifier, base)
    request = read(root/'request.json', missing=True)
    if request is None:return {'status':'missing'}
    issued = scope(request.get('d65_scope'))
    if issued['nonce']!=nonce or issued['command_id']!=identifier:
        raise ValueError('Foreign D65 command observation')
    started = read(root/'d65-started.json', missing=True, limit=1024**2)
    live = None
    if started is not None:
        try:live = process(started['worker']['pid'])
        except FileNotFoundError:pass
    result = read(root/'result.json', missing=True)
    return dict(status='observed',request=request,started=started,live_worker=live,result=result)


def control(identifier, nonce, action, value, base=BASE):
    root = directory(identifier, base)
    row = observe(identifier, nonce, base)
    if row['status']!='observed' or row['started'] is None:
        raise ValueError('D65 worker did not establish its issued identity')
    issued = scope(row['request']['d65_scope'])
    expected = dict(command_id=identifier,nonce=nonce,scope_sha256=digest(issued),
        started_sha256=digest(row['started']))
    if action=='ack':
        live=row['live_worker'];worker=row['started']['worker']
        if (live is None or live['state']=='Z' or live['pid']!=worker['pid'] or live['start']!=worker['start']
                or value!=expected):raise ValueError('D65 launch acknowledgement lost live worker identity')
        name='d65-ack.json'
    elif action=='stop':
        if (type(value) is not dict or set(value)!=set(expected)|{'reason','controller_observed_monotonic'}
                or any(value[k]!=v for k,v in expected.items())
                or value['reason'] not in ('controller_deadline','external_cancel')
                or not finite(value['controller_observed_monotonic'])):
            raise ValueError('D65 stop request is not bound to the issued command')
        if (value['reason']=='controller_deadline'
                and not issued['controller_deadline_monotonic']<=value['controller_observed_monotonic']
                    <issued['controller_deadline_monotonic']+STOP_SECONDS):
            raise ValueError('D65 timeout stop is outside its controller control interval')
        name='d65-stop.json'
    else:raise ValueError('Unknown D65 control action')
    previous=read(root/name,missing=True,limit=1024**2)
    if previous is None:publish(root/name,value)
    elif previous!=value:raise ValueError('D65 control message cannot change or renew')
    if action=='stop':(Path(base)/('cancel-'+identifier)).touch(exist_ok=True)
    return dict(accepted=True,message_sha256=digest(value))


class WorkerAudit:
    """A same-worker activity record; it grants no controller authorization."""
    def __init__(self, request, context):
        self.context=context;self.issued=scope(request.get('d65_scope'));self.request=request
        self.root=directory(self.issued['command_id'],context.base)
        original=read(self.root/'request.json')
        if (original.get('d65_scope')!=self.issued or original.get('command_id')!=request.get('command_id')
                or original.get('argv')!=request.get('argv') or original.get('expires_at')!=request.get('expires_at')
                or not finite(request.get('seconds')) or not 0<request['seconds']<=original['seconds']
                or digest(context.config)!=self.issued['config_sha256']
                or digest(context.config['task_extension'])!=self.issued['extension_sha256']
                or context.config['argv'][6]!='/public/cases/'+self.issued['case_id']+'/inputs.json'):
            raise ValueError('D65 worker request/config changed after issue')
        worker=process(os.getpid());worker.pop('state')
        self.started=dict(schema=STARTED,command_id=request['command_id'],nonce=self.issued['nonce'],
            scope_sha256=digest(self.issued),request_sha256=digest(original),worker=worker,
            clock_domain='Pod host monotonic',started_monotonic=context.started,
            activity_deadline_monotonic=context.effective_deadline,effective_seconds=request['seconds'])
        self.rows={};self.cause=None;self.cause_observed=None;self.stop=None
        publish(self.root/'d65-started.json',self.started)
        expected=dict(command_id=request['command_id'],nonce=self.issued['nonce'],
            scope_sha256=digest(self.issued),started_sha256=digest(self.started))
        while True:
            context.remaining()
            if context.cancel_event.is_set() or (Path(context.base)/('cancel-'+request['command_id'])).exists():
                raise ValueError('D65 command cancelled before launch acknowledgement')
            ack=read(self.root/'d65-ack.json',missing=True,limit=1024**2)
            if ack is not None:
                if ack!=expected:raise ValueError('D65 worker received a foreign acknowledgement')
                break
            time.sleep(.01)

    def observed(self, role, identities):
        if role not in ROLES or type(identities) is not dict:raise ValueError('Unknown D65 role observation')
        rows=self.rows.setdefault(role,{})
        for pid,started in identities.items():
            if type(pid) is not int or pid<=0 or type(started) is not int or started<0:
                raise ValueError('Invalid D65 observed process identity')
            if str(pid) in rows and rows[str(pid)]!=started:raise ValueError('D65 role PID reused')
            rows[str(pid)]=started

    def deadline(self):
        now=time.monotonic()
        if now<self.context.effective_deadline:raise ValueError('D65 deadline was not reached')
        if self.stop is not None and self.stop.get('reason')=='external_cancel':
            raise ValueError('External cancellation cannot become D65 deadline failure')
        self.cause='worker_deadline';self.cause_observed=now

    def cancellation(self):
        stop=read(self.root/'d65-stop.json',missing=True,limit=1024**2)
        if stop is None:return
        expected=dict(command_id=self.request['command_id'],nonce=self.issued['nonce'],
            scope_sha256=digest(self.issued),started_sha256=digest(self.started))
        if any(stop.get(k)!=v for k,v in expected.items()):raise ValueError('Foreign D65 cancellation')
        self.stop=stop
        if stop.get('reason')=='controller_deadline':
            end=self.issued['controller_deadline_monotonic'];seen=stop.get('controller_observed_monotonic')
            if not finite(seen) or not end<=seen<end+STOP_SECONDS:raise ValueError('D65 cancellation clock changed')
            self.cause='controller_deadline';self.cause_observed=time.monotonic()

    def receipt(self, results, clean, errors):
        selected=('status','exit_code','cleanup_confirmed','cleanup_errors','pipe_eof','launched',
            'process_identity_captured','surviving_host_processes','execution_wall_limit_seconds',
            'elapsed_seconds','cleanup_allowance_seconds','protocol')
        return dict(schema=FINISHED,started_sha256=digest(self.started),scope_sha256=digest(self.issued),
            command_id=self.request['command_id'],nonce=self.issued['nonce'],worker=self.started['worker'],
            clock_domain='Pod host monotonic',activity_deadline_monotonic=self.context.effective_deadline,
            deadline_cause=self.cause,cause_observed_monotonic=self.cause_observed,
            process_stop_observed_monotonic=time.monotonic(),stop_request=self.stop,
            role_identities=self.rows,roles={r:{k:v.get(k) for k in selected} for r,v in results.items()},
            cleanup_confirmed=clean,errors=list(errors))
