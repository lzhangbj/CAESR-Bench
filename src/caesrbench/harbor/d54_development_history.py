"""Support-owned stopped work publication for the current original D54 run.

These helpers do not finish a facade call, run a scorer, or authorize a lease.
The controller only relays an entire stopped tree; support independently checks
its current session, both process receipts and every received file byte.
"""
import base64
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re

from . import artifact_stream as stream, d54_native_control as control
from .d54_development_archive import SCHEMA as ARCHIVE, WORK_BYTES, LOG_BYTES, ENTRIES, METADATA, _exited
from .d54_development_facade import FacadeRequest, D54DevelopmentSnapshot
from .d54_development_remote import D54RemoteFacadeSession
from .d54_development_remote_projection import verify_static, validate_partition, _usage
from .d54_development_remote_witness import D54RemoteProjectionWitness
from .d54_development_worker import verify_regular_log
from .d54_native_pair import D54PreparedPair
from .budgets import Deadline
from .schema import ContractError, canonical_bytes, digest

RESERVATION='harbor-d54-history-reservation-v1'
PUBLISHED='harbor-d54-history-published-v1'
ENVELOPE=METADATA+65536
CONTROL_RESERVE=256*1024**2


def _envelope(value):
    raw=canonical_bytes(value)
    if len(raw)>ENVELOPE:raise ContractError('D54 history metadata exceeds explicit bounded envelope')
    return raw


def _current(session,inputs,partition):
    if type(session) is not D54RemoteFacadeSession:
        raise ContractError('Exact current D54 support session required')
    if (session._projection_inputs!=canonical_bytes(inputs) or session._partition!=canonical_bytes(partition)
            or session.paused or session._projection_record is None):
        raise ContractError('D54 history changed current support projection or partition')
    verify_static(session,inputs);capacity=validate_partition(partition)
    request=session.pending;snapshot=session.facade._snapshot
    if (type(request) is not FacadeRequest or request is not session.facade._pending or request.kind!='run_development'
            or request.development_deadline!=session.deadline.end or type(snapshot) is not D54DevelopmentSnapshot
            or Path(request.path)!=session.root/'development/work'/('run_'+format(request.run_sequence,'03d'))):
        raise ContractError('D54 history requires the same suspended original run and snapshot')
    snapshot_data=snapshot.verify(request);record=json.loads(session._projection_record)['record'];claim=session.mailbox.claim
    owner=claim.get('owner_scope')
    if type(owner) is not dict or set(owner)!={'lease_id','launch_sha256'}:
        raise ContractError('D54 history requires the exact owned remote facade launch')
    witness=D54RemoteProjectionWitness(canonical_bytes(dict(schema='harbor-d54-remote-projection-witness-v1',
        inputs=inputs,claim=claim,request=asdict(request),snapshot=snapshot_data,record=record,
        lease_id=owner['lease_id'],launch_sha256=owner['launch_sha256'],payload_sha256=claim['payload_sha256'])).decode())
    witness.verify()
    return request,witness,capacity


def _pair(session,witness,pair,issued,receipts):
    if type(pair) is not dict or type(issued) is not dict or type(receipts) is not dict:
        raise ContractError('Exact D54 pair, issued requests and stopped receipts required')
    # Reconstruct with the *already issued* timestamps, never a new live clock.
    # Replacing only the freshly generated nonce permits a byte-exact comparison
    # with the original preparation, including all fixed paths and policy fields.
    try:
        setup=pair['prepares']['learner']['setup_seconds']
        wall=pair['prepares']['learner']['setup_expires_at_unix']-setup
        expected=D54PreparedPair.for_remote_development(projection=witness,lease_id=witness.data['lease_id'],
            development_deadline=Deadline(pair['development_deadline_monotonic']),setup_seconds=setup,
            now=pair['setup_started'],wall_now=wall)
        data=expected.data;nonce=pair['prepares']['learner']['request']['request_id']
        if type(nonce) is not str or re.fullmatch('[0-9a-f]{32}',nonce) is None:raise ValueError('nonce')
        for role,prepare in data['prepares'].items():
            prefix='/control/' if role=='learner' else '/workspace/control/'
            prepare['directory']=prefix+'static-'+nonce
            prepare['request']['request_id']=nonce;prepare['request']['control_directory']=prefix+nonce
        if canonical_bytes(data)!=canonical_bytes(pair):raise ContractError('D54 history received a substituted preparation')
        expected._json=canonical_bytes(data).decode()
        scope=issued['scope'];seconds=issued['messages']['learner']['request']['seconds']
        wall=issued['messages']['learner']['request']['expires_at_unix']-seconds
        expected.start(issued['ready'],seconds=seconds,now=scope['started_monotonic'],wall_now=wall)
        if expected._issued.encode()!=canonical_bytes(issued):raise ContractError('D54 history changed issued activity ownership')
        stopped=expected.stopped(**receipts)
    except (KeyError,TypeError,ValueError) as exc:
        raise ContractError('D54 history pair/stop authentication failed') from exc
    if stopped.get('process_writers_stopped') is not True:
        raise ContractError('Both original D54 writers must be stopped before history transfer')
    # The support process is local. Its actual files and PID identity must agree
    # with the transported receipt, not just with another supplied JSON object.
    static,active=control.paths('support',nonce)
    if (static!=session.root/'control'/('static-'+nonce) or active!=session.root/'control'/nonce):
        raise ContractError('D54 history support control path differs from current volume')
    launch=control.read(static.parent/('launch-'+nonce+'.json'))
    if (canonical_bytes(control.read(static/'static-ready.json'))!=canonical_bytes(issued['ready']['support'])
            or canonical_bytes(control.read(static/'activity-started.json'))!=canonical_bytes(receipts['support_started'])
            or canonical_bytes(control.read(static/'finished.json'))!=canonical_bytes(receipts['support_finished'])
            or launch.get('worker_process')!=receipts['support_started']['worker_process']
            or launch.get('prepare_sha256')!=digest(pair['prepares']['support'])):
        raise ContractError('D54 history local support process receipts changed')
    return stopped,_exited(launch['worker_process']),verify_regular_log(
        receipts['learner_started']['effective_request'],receipts['learner_finished']['result'])


def _archive(archive,scope,pair,receipts,capture):
    expected=dict(schema=ARCHIVE,worker_nonce=pair['prepares']['learner']['request']['request_id'],
        started_sha256=digest(receipts['learner_started']),finished_sha256=digest(receipts['learner_finished']),pair_sha256=digest(pair))
    if (type(scope) is not dict or scope!=expected or type(archive) is not dict
            or archive.get('schema')!=ARCHIVE or archive.get('scope_sha256')!=digest(scope)
            or type(archive.get('root')) is not str
            or re.fullmatch('/workspace/session/work/harbor-d54-history-[0-9a-f]{32}',archive['root']) is None
            or archive.get('learner_process_stopped') is not True or archive.get('original_work_filtered') is not False
            or archive.get('resource_release_confirmed') is not False or archive.get('regular_log')!=capture):
        raise ContractError('D54 stopped whole-work archive identity changed')
    inventory=archive.get('inventory');raw=stream._canonical(inventory)
    if len(raw)>METADATA:raise ContractError('D54 history inventory metadata exceeded')
    total=stream._validate(inventory,dict(max_bytes=WORK_BYTES,max_entries=ENTRIES))
    if (any(type(archive.get(k)) is not int for k in ('bytes','files','entries'))
            or archive.get('inventory_sha256')!=hashlib.sha256(raw).hexdigest() or archive.get('bytes')!=total
            or archive.get('files')!=len(inventory['files'])
            or archive.get('entries')!=len(inventory['files'])+len(inventory['directories'])):
        raise ContractError('D54 archive inventory counts or bytes changed')
    return inventory


def _rounded(inventory):
    return 4096*(1+len(inventory['directories']))+sum(((r['bytes']+4095)//4096)*4096 for r in inventory['files'].values())


def _capacity(session,capacity,*,extra):
    used=_usage(session.root,session.deadline.end)
    required=used+extra+CONTROL_RESERVE+2*ENVELOPE
    if required>capacity['support_capacity_bytes']:
        raise ContractError('D54 retained history, incoming work and log exceed original support volume')
    return dict(measured_support_bytes=used,additional_rounded_bytes=extra,
        control_reserve_bytes=CONTROL_RESERVE,metadata_reserve_bytes=2*ENVELOPE,
        required_support_bytes=required,support_capacity_bytes=capacity['support_capacity_bytes'])


def reserve_archive(session,inputs,partition,*,pair,issued,receipts,archive,archive_scope):
    request,witness,capacity=_current(session,inputs,partition)
    if getattr(session,'_history_reservation',None) is not None or getattr(session,'_history_published',None) is not None:
        raise ContractError('D54 history reservation is one-use for the current run')
    stopped,exited,capture=_pair(session,witness,pair,issued,receipts)
    inventory=_archive(archive,archive_scope,pair,receipts,capture)
    if not exited:return dict(ready=False,process_stop_confirmed=False)
    incoming=control.plain(session.root/'session/work'/('d54-history-'+request.nonce))
    target=control.plain(Path(request.path)/'work')
    if incoming.exists() or target.exists() or (target.parent/'learner.log').exists() or (target.parent/'history-published.json').exists():
        raise ContractError('D54 history cannot overwrite existing candidate work or a publication')
    measured=_capacity(session,capacity,extra=_rounded(inventory)+((capture['bytes']+4095)//4096)*4096)
    result=dict(schema=RESERVATION,incoming=str(incoming),target=str(target),archive_sha256=digest(archive),
        facade_request_sha256=digest(asdict(request)),pair_sha256=digest(pair),
        inputs_sha256=digest(inputs),partition_sha256=digest(partition),facade_claim_sha256=digest(session.mailbox.claim),
        pair=pair,issued=issued,receipts=receipts,archive=archive,archive_scope=archive_scope,
        capacity=measured,process_writers_stopped=True,original_history_retained=True,resource_release_confirmed=False)
    session.verify();session.facade._snapshot.verify(request)
    session._history_reservation=_envelope(result)
    return json.loads(session._history_reservation)


def _publish(path,value):
    raw=_envelope(value);path=control.plain(path);temporary=path.with_name('.'+path.name+'.publishing')
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        with os.fdopen(fd,'wb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
        control.exclusive_rename(temporary,path)
    finally:temporary.unlink(missing_ok=True)


def publish_archive(session,inputs,partition,*,reservation_sha256,relay_receipt,log_capture):
    request,witness,capacity=_current(session,inputs,partition)
    raw=getattr(session,'_history_reservation',None)
    if type(raw) is not bytes or getattr(session,'_history_published',None) is not None:
        raise ContractError('D54 history needs one current unused reservation')
    reservation=json.loads(raw)
    if (digest(reservation)!=reservation_sha256 or reservation['facade_request_sha256']!=digest(asdict(request))
            or reservation['inputs_sha256']!=digest(inputs) or reservation['partition_sha256']!=digest(partition)
            or reservation['facade_claim_sha256']!=digest(session.mailbox.claim)):
        raise ContractError('D54 history reservation belongs to another current call')
    # Any publication failure is terminal for this reservation, including partial
    # log/rename failures. Neither a changed tree nor a failed attempt can retry.
    session._history_published=b'publishing'
    stopped,exited,capture=_pair(session,witness,reservation['pair'],reservation['issued'],reservation['receipts'])
    if not exited:raise ContractError('D54 support process has not actually exited')
    archive=reservation['archive'];inventory=_archive(archive,reservation['archive_scope'],reservation['pair'],reservation['receipts'],capture)
    expected=dict(schema='harbor-file-stream-receipt-v1',bytes=archive['bytes'],files=archive['files'],entries=archive['entries'],
        inventory_sha256=archive['inventory_sha256'],remote_archive_bytes=0,chunk_bytes=stream.CHUNK)
    if canonical_bytes(relay_receipt)!=canonical_bytes(expected):raise ContractError('D54 complete work relay receipt changed')
    scope_sha=digest(reservation['archive_scope'])
    if (type(log_capture) is not dict or set(log_capture)!={'schema','scope_sha256','capture','log_base64','learner_process_stopped','resource_release_confirmed'}
            or log_capture['schema']!=ARCHIVE or log_capture['scope_sha256']!=scope_sha or log_capture['capture']!=capture
            or log_capture['learner_process_stopped'] is not True or log_capture['resource_release_confirmed'] is not False
            or type(log_capture['log_base64']) is not str or len(log_capture['log_base64'])>4*((LOG_BYTES+2)//3)):
        raise ContractError('D54 original complete regular log identity changed')
    try:log=base64.b64decode(log_capture['log_base64'],validate=True)
    except ValueError as exc:raise ContractError('D54 original log encoding malformed') from exc
    if len(log)!=capture['bytes'] or hashlib.sha256(log).hexdigest()!=capture['sha256']:
        raise ContractError('D54 original regular log bytes changed')
    incoming=control.plain(reservation['incoming']);target=control.plain(reservation['target'])
    if incoming!=session.root/'session/work'/('d54-history-'+request.nonce) or target!=Path(request.path)/'work':
        raise ContractError('D54 current history paths changed')
    current,encoded=stream.inventory(incoming,dict(max_bytes=WORK_BYTES,max_entries=ENTRIES,max_metadata_bytes=METADATA),session.deadline.end)
    if current!=inventory or hashlib.sha256(encoded).hexdigest()!=archive['inventory_sha256']:
        raise ContractError('D54 received whole work bytes differ from stopped archive')
    measured=_capacity(session,capacity,extra=((len(log)+4095)//4096)*4096)
    if incoming.stat().st_dev!=target.parent.stat().st_dev:raise ContractError('D54 history publication must stay on its original support volume')
    session.verify();session.facade._snapshot.verify(request)
    log_path=control.plain(target.parent/'learner.log')
    fd=os.open(log_path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'wb') as out:out.write(log);out.flush();os.fsync(out.fileno())
    control.exclusive_rename(incoming,target)
    after,after_raw=stream.inventory(target,dict(max_bytes=WORK_BYTES,max_entries=ENTRIES,max_metadata_bytes=METADATA),session.deadline.end)
    if after!=inventory or after_raw!=encoded:raise ContractError('D54 history bytes changed during atomic publication')
    session.verify();session.facade._snapshot.verify(request)
    result=dict(schema=PUBLISHED,facade_request_sha256=reservation['facade_request_sha256'],pair_sha256=reservation['pair_sha256'],
        reservation_sha256=reservation_sha256,archive_sha256=reservation['archive_sha256'],inventory=inventory,
        inventory_sha256=archive['inventory_sha256'],regular_log=dict(bytes=len(log),sha256=capture['sha256'],path=str(log_path)),
        capacity=measured,process_writers_stopped=True,original_work_filtered=False,resource_release_confirmed=False,
        publication='same_volume_exclusive_rename',original_history_retained=True)
    _publish(target.parent/'history-published.json',result)
    session._history_published=_envelope(result)
    return json.loads(session._history_published)
