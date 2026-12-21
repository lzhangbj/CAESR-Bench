"""Pause the original facade and export its sole stopped submission directory.

A same-volume move into the monitored transfer namespace creates no second
candidate workspace. Rejection restores that exact directory and original
instance within the existing session; neither path issues acceptance or release.
"""
import json
from pathlib import Path
import uuid
from . import artifact_stream as stream
from .d54_development_remote import D54RemoteFacadeSession
from .d54_development_remote_projection import verify_static,validate_partition,_usage
from .schema import ContractError,canonical_bytes,digest

SCHEMA='harbor-d54-paused-original-submission-v1'
MAX_BYTES=5*1024**3


def protection(value):
    if (type(value) is not dict or set(value)!={'max_bytes','max_entries','max_metadata_bytes'}
            or any(type(n) is not int or n<=0 for n in value.values())
            or value['max_bytes']<MAX_BYTES or value['max_metadata_bytes']>16*1024**2):
        raise ContractError('D54 requires explicit original5GiB submission and bounded metadata transport')
    return value


def _verify(session,inputs,partition):
    if type(session) is not D54RemoteFacadeSession:raise ContractError('Exact original D54 facade required')
    session.verify();verify_static(session,inputs);capacity=validate_partition(partition)
    if (canonical_bytes(inputs)!=session._projection_inputs or canonical_bytes(partition)!=session._partition
            or session.pending is not None or session.facade._pending is not None or session._case_projection is not None):
        raise ContractError('D54 submission needs idle original tools and retired role writers')
    if _usage(session.root,session.deadline.end)>capacity['support_capacity_bytes']:
        raise ContractError('D54 original support workspace capacity exceeded')
    limits=protection(json.loads(session._submission_protection));limits=dict(limits,max_bytes=MAX_BYTES,
        seconds=session.deadline.end-session.clock())
    return limits


def pause(session,inputs,partition):
    limits=_verify(session,inputs,partition)
    if session.paused or getattr(session,'_paused_submission',None) is not None:
        raise ContractError('D54 original submission cannot pause twice')
    session.facade.freeze();session.paused=True
    source=session.facade.submission;expected=session.root/'development/work/submission'
    if source!=expected:raise ContractError('D54 original submission namespace differs')
    inventory,raw=stream.inventory(source,limits,session.deadline.end)
    nonce=uuid.uuid4().hex;target=session.root/'session/work'/('d54-submission-'+nonce)
    if target.exists() or target.is_symlink() or source.stat().st_dev!=target.parent.stat().st_dev:
        raise ContractError('D54 stopped submission transfer must use its same owned volume')
    scope=dict(schema=SCHEMA,nonce=nonce,claim_sha256=digest(session.mailbox.claim),worker_process=session._process,
        source=str(source),root=str(target),inventory=inventory,inventory_sha256=__import__('hashlib').sha256(raw).hexdigest(),
        bytes=sum(r['bytes'] for r in inventory['files'].values()),files=len(inventory['files']),
        entries=len(inventory['files'])+len(inventory['directories']),
        original_deadline_monotonic=session.deadline.end,accepted=False,resource_release_confirmed=False)
    # Set one-use state before mutation. Any failure is terminal to the owning
    # session and can only proceed to independent bounded resource cleanup.
    session._paused_submission=canonical_bytes(scope)
    source.rename(target)
    after,after_raw=stream.inventory(target,limits,session.deadline.end)
    if after!=inventory or after_raw!=raw:raise ContractError('D54 original stopped submission changed during export')
    session.verify();return scope


def verify_paused(session,inputs,partition,*,snapshot_sha256):
    limits=_verify(session,inputs,partition)
    if not session.paused or getattr(session,'_paused_submission',None) is None:
        raise ContractError('D54 original stopped submission is unavailable')
    scope=json.loads(session._paused_submission)
    if (digest(scope)!=snapshot_sha256 or scope['claim_sha256']!=digest(session.mailbox.claim)
            or scope['worker_process']!=session._process or scope['original_deadline_monotonic']!=session.deadline.end
            or Path(scope['source'])!=session.facade.submission or Path(scope['source']).exists()):
        raise ContractError('D54 paused submission escaped its current original instance')
    inventory,raw=stream.inventory(scope['root'],limits,session.deadline.end)
    if inventory!=scope['inventory'] or __import__('hashlib').sha256(raw).hexdigest()!=scope['inventory_sha256']:
        raise ContractError('D54 paused original submission changed during transfer')
    session.verify();return scope


def resume(session,inputs,partition,*,snapshot_sha256):
    scope=verify_paused(session,inputs,partition,snapshot_sha256=snapshot_sha256)
    Path(scope['root']).rename(scope['source']);session.verify()
    session.facade._session.frozen=False;session.paused=False;session._paused_submission=None
    return dict(resumed=True,original_deadline_monotonic=session.deadline.end,renewed=False,
        snapshot_sha256=snapshot_sha256,accepted=False,resource_release_confirmed=False)
