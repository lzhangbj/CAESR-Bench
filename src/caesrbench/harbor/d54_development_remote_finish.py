"""Authenticate the original support scorer and retired pair before feedback.

A result supplied by the controller is never accepted. Read only the current
fixed support owner/worker receipts and original score bytes, bound at launch.
The controller separately authenticates learner retirement through its owned
role transport. Neither process evidence nor this response proves Pod release.
"""
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
import os
import stat

from . import artifact_stream as stream,d54_native_control as control
from .d54_development_facade import FacadeRequest
from .d54_development_remote import D54RemoteFacadeSession,validate_scorer_sources
from .d54_development_remote_projection import verify_static
from .d54_native_pair import D54PreparedPair
from .schema import ContractError,canonical_bytes,digest


def _read(path,limit=4*1024**2+65536):
    path=control.plain(path);fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        before=os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_size>limit:
            raise ContractError('D54 final evidence is not an independent bounded file')
        with os.fdopen(fd,'rb',closefd=False) as source:raw=source.read(limit+1)
        after=os.fstat(fd)
        fields=lambda r:(r.st_dev,r.st_ino,r.st_size,r.st_mtime_ns,r.st_ctime_ns,r.st_mode,r.st_nlink)
        if len(raw)!=before.st_size or fields(before)!=fields(after) or fields(after)!=fields(path.lstat()):
            raise ContractError('D54 final evidence changed during read')
    finally:os.close(fd)
    return raw


def _json(path,limit=4*1024**2+65536):return stream._json(_read(path,limit))


def _exited(process):
    if type(process) is not dict or set(process)!={'pid','start'} or any(type(v) is not int or v<=0 for v in process.values()):
        raise ContractError('Exact D54 stopped process birth required')
    try:
        row=Path('/proc/'+str(process['pid'])+'/stat').read_text().rpartition(')')[2].split()
        return int(row[19])!=process['start'] or row[0] in ('Z','X')
    except FileNotFoundError:return True


def complete_case(session,inputs,*,retired):
    if type(session) is not D54RemoteFacadeSession:raise ContractError('Exact original D54 support facade required')
    verify_static(session,inputs);pending=session.pending
    if (type(pending) is not FacadeRequest or pending is not session.facade._pending or pending.kind!='run_development'
            or session.paused or session._scorer_sources is None or session._projection_record is None
            or getattr(session,'_history_reservation',None) is None or getattr(session,'_history_published',None) is None):
        raise ContractError('D54 completion requires current original history and scientific suspension')
    pins=validate_scorer_sources(json.loads(session._scorer_sources));reservation=json.loads(session._history_reservation)
    published=json.loads(session._history_published);request_sha=digest(asdict(pending));nonce=pending.nonce
    record=json.loads(session._projection_record)['record'];home=Path(pending.path)
    if (reservation['facade_request_sha256']!=request_sha or published['facade_request_sha256']!=request_sha
            or published['pair_sha256']!=reservation['pair_sha256'] or _json(home/'history-published.json')!=published):
        raise ContractError('D54 original history publication changed')
    launch=session.root/'control'/('scorer-launch-'+nonce);owner=session.root/'control'/('scorer-owner-'+nonce)
    scorer=session.root/'control'/('scorer-'+nonce)
    request=_json(launch/'request.json');launched=_json(launch/'launched.json')
    if (request.get('schema')!='harbor-d54-remote-development-scoring-worker-v2'
            or request.get('request_nonce')!=nonce or request.get('facade_request_sha256')!=request_sha
            or request.get('lease_id')!=session.mailbox.claim['owner_scope']['lease_id']
            or request.get('facade_nonce')!=session.mailbox.nonce or request.get('facade_claim_sha256')!=digest(session.mailbox.claim)
            or request.get('facade_worker_process')!=session._process or request.get('session_deadline_monotonic')!=session.deadline.end
            or request.get('projection')!=record['projection'] or request.get('projection_sha256')!=digest(record['projection'])
            or request.get('payload_sources_sha256')!=pins['payload_sources_sha256']
            or launched.get('request_sha256')!=digest(request) or launched.get('owner_source_sha256')!=pins['owner_source_sha256']
            or launched.get('payload_sources_sha256')!=pins['payload_sources_sha256']
            or hashlib.sha256(_read(launch/'owner.py')).hexdigest()!=pins['owner_source_sha256']):
        raise ContractError('D54 original scorer escaped its fixed facade/source/role')
    if any(path.exists() for path in (launch/'cancel.json',owner/'cancel.json',scorer/'cancel.json',scorer/'failed.json')):
        raise ContractError('D54 cancelled/failed scorer cannot complete a tool')
    child=_json(owner/'child.json');ready=_json(scorer/'ready.json');finished=_json(scorer/'finished.json')
    stopped=_json(owner/'finished.json');resume=_json(scorer/'resume.json')
    process={'pid':child.get('pid'),'start':child.get('start')}
    if (ready.get('request_sha256')!=digest(request) or ready.get('worker_process')!=process
            or stopped.get('request_sha256')!=digest(request) or stopped.get('owner_process')!=launched.get('owner_process')
            or stopped.get('cleanup_confirmed') is not True or stopped.get('reason')!='completed' or stopped.get('returncode')!=0
            or stopped.get('errors')!=[] or stopped.get('surviving_processes')!={}
            or type(stopped.get('child_processes')) is not dict or stopped['child_processes'].get(str(process['pid']))!=process['start']
            or finished.get('request_sha256')!=digest(request) or finished.get('worker_process')!=process
            or finished.get('lease_id')!=request['lease_id'] or finished.get('projection_sha256')!=request['projection_sha256']
            or resume.get('request_sha256')!=digest(request) or resume.get('pair')!=reservation['pair']
            or resume.get('issued')!=reservation['issued'] or resume.get('receipts')!=reservation['receipts']
            or finished.get('result',{}).get('execution')!=resume.get('execution')):
        raise ContractError('D54 original scorer completion lacks the same authenticated pair/owner')
    for field in ('cleanup_started_monotonic','process_stop_observed_monotonic','cleanup_deadline_monotonic'):
        if type(stopped.get(field)) not in (int,float) or not math.isfinite(stopped[field]):
            raise ContractError('D54 original scorer cleanup time missing')
    if (not stopped['cleanup_started_monotonic']<=stopped['process_stop_observed_monotonic']<stopped['cleanup_deadline_monotonic']
            or stopped['process_stop_observed_monotonic']>=session.deadline.end
            or not _exited(launched['owner_process']) or not _exited(process)
            or any(not _exited({'pid':int(pid),'start':birth}) for pid,birth in stopped['child_processes'].items())):
        raise ContractError('D54 original scorer processes have not actually stopped within this session')
    pair=object.__new__(D54PreparedPair);pair._json=canonical_bytes(resume['pair']).decode();pair._issued=canonical_bytes(resume['issued']).decode()
    terminal=pair.stopped(**resume['receipts'])
    if (pair.sha256!=reservation['pair_sha256'] or resume['execution'].get('status')!=terminal['status']
            or resume['execution'].get('cleanup') is not True or resume['execution'].get('model_calls')!=0
            or resume['execution'].get('case')!=pending.case_id):
        raise ContractError('D54 original execution record does not describe its stopped pair')
    if type(retired) is not dict or set(retired)!={'learner','support'}:raise ContractError('D54 both role retirements required')
    for role,row in retired.items():
        scope=dict(schema='harbor-d54-development-current-case-v1',request_nonce=nonce,
            projection_sha256=pair.data['remote_projection_witness_sha256'],pair_sha256=pair.sha256,
            worker_nonce=pair.data['prepares'][role]['request']['request_id'])
        if (row.get('schema')!='harbor-d54-retired-case-v1' or row.get('role')!=role or row.get('scope_sha256')!=digest(scope)
                or row.get('worker_process_stopped') is not True or row.get('control_evidence_retained') is not True
                or row.get('case_inputs_removed') is not (role=='support') or row.get('scratch_removed') is not (role=='learner')
                or row.get('resource_release_confirmed') is not False):
            raise ContractError('D54 current case retirement identity differs')
    if _json(session.root/'control'/('retired-'+nonce+'.json'))!=retired['support']:
        raise ContractError('D54 independently observed support retirement changed')
    limits=dict(max_bytes=64*1024**2,max_entries=32768,max_metadata_bytes=4*1024**2,seconds=session.deadline.end-session.clock())
    inventory,_=stream.inventory(home/'work',limits,session.deadline.end)
    if inventory!=published['inventory']:raise ContractError('D54 original whole history changed before feedback')
    capture=reservation['archive']['regular_log'];log=_read(home/'learner.log',16*1024**2)
    if len(log)!=capture['bytes'] or hashlib.sha256(log).hexdigest()!=capture['sha256']:
        raise ContractError('D54 original combined log changed before feedback')
    score_raw=_read(scorer/'score.json');score=stream._json(score_raw)
    if score!=finished['result']['score']:raise ContractError('D54 original score bytes differ from the completed worker')
    # Only known original pre-validation placeholders may be replaced. The
    # candidate cannot write this parent of its own work/submission snapshots.
    placeholders={'execution.json':dict(status='preparing',cleanup=True,pid=None,cleanup_basis='no_owned_processes_before_validation'),
        'service_cleanup.json':dict(pid=None,exited=True,reason='no_owned_processes_before_validation')}
    for name,expected in placeholders.items():
        if _json(home/name)!=expected:raise ContractError('D54 original no-process marker was changed')
    session.verify()
    with (home/'score.json').open('xb') as output:output.write(score_raw)
    for name,value in (('execution.json',resume['execution']),('service_cleanup.json',resume['receipts']['support_finished'])):
        target=home/name;temp=home/('.final-'+name)
        with temp.open('xb') as output:output.write(canonical_bytes(value));output.flush();os.fsync(output.fileno())
        temp.replace(target)
    session.verify();value=session.facade.complete(pending,finished['result'])
    session.pending=None;session._case_projection=None;session._projection_record=None
    session._history_reservation=None;session._history_published=None
    return dict(kind='tool_result',value=value)
