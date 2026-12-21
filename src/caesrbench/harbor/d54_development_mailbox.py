"""One-use, bounded support-work mailbox for the persistent D54 facade.

This primitive is not an allocation/acceptance/cleanup capability. Its directory
must be provisioned inside the support-work volume by the exact development
factory. The 256MiB protection is a subset of that volume, not extra storage or
the learner's separate control volume. Only acknowledged transport copies are
removed; original facade submission/run histories never enter this directory.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import threading
from contextlib import contextmanager
import fcntl

from .d54_native_control import exclusive_rename,process_start
from .schema import ContractError,canonical_bytes,digest

SCHEMA='harbor-d54-support-facade-mailbox-v1'
MESSAGE_BYTES=64*1024**2
CONTROL_BYTES=256*1024**2
LEDGER_BYTES=16*1024**2
_FILES=frozenset(('claim.json','ready.json','challenge.json','request.json','response.json','ack.json','ledger.jsonl','closed.json','worker-finished.json','.transport-lock'))


def _plain(path):
    path=Path(path)
    if not path.is_absolute() or path==Path('/') or path.resolve()!=path or any(p.is_symlink() for p in (path,*path.parents)):
        raise ContractError('D54 facade mailbox requires a canonical private path')
    return path


def _fingerprint(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns,info.st_mode,info.st_nlink,info.st_uid)


def _owned(info,*,directory=False):
    if (not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
            or info.st_uid!=os.geteuid() or info.st_mode&0o077
            or not directory and info.st_nlink!=1):
        raise ContractError('D54 facade control entry is not private, owned and independent')


def _decode(raw):
    def unique(rows):
        result={}
        for key,value in rows:
            if key in result:raise ContractError('Duplicate D54 facade control field')
            result[key]=value
        return result
    value=json.loads(raw,object_pairs_hook=unique,parse_constant=lambda x:(_ for _ in ()).throw(ContractError(x)))
    if canonical_bytes(value)!=raw:raise ContractError('D54 facade control message must use canonical JSON')
    return value


class D54FacadeMailbox:
    """A single process consumes each sequence once; restart is always refused."""
    def __init__(self,directory,*,nonce,context_sha256,payload_sha256,owner_scope=None):
        for name,value,length in (('nonce',nonce,32),('context',context_sha256,64),('payload',payload_sha256,64)):
            if type(value) is not str or len(value)!=length or any(c not in '0123456789abcdef' for c in value):
                raise ContractError('Invalid D54 facade '+name+' identity')
        if owner_scope is not None:
            if (type(owner_scope) is not dict or set(owner_scope)!={'lease_id','launch_sha256'}
                    or type(owner_scope['lease_id']) is not str or not 0<len(owner_scope['lease_id'])<=200
                    or type(owner_scope['launch_sha256']) is not str or len(owner_scope['launch_sha256'])!=64
                    or any(c not in '0123456789abcdef' for c in owner_scope['launch_sha256'])):
                raise ContractError('Exact D54 facade lease/launch scope required')
        root=_plain(directory)
        if root.name!='facade-'+nonce or root.exists():raise ContractError('D54 facade mailbox cannot restart/replay')
        root.mkdir(mode=0o700)
        fd=os.open(root/'.transport-lock',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600);os.close(fd)
        self.root=root;self.nonce=nonce;self.context_sha256=context_sha256;self.payload_sha256=payload_sha256
        lock_info=(root/'.transport-lock').stat();self._transport_lock_identity=(lock_info.st_dev,lock_info.st_ino)
        self._root_identity=(root.stat().st_dev,root.stat().st_ino)
        self._ancestors=tuple((str(p),p.stat().st_dev,p.stat().st_ino) for p in root.parents)
        self.sequence=0;self.pending=None;self.response_sha=None;self.previous='0'*64;self.closed=False
        self._lock=threading.Lock()
        process=dict(pid=os.getpid(),start=process_start(os.getpid()))
        if process['start'] is None:raise ContractError('D54 facade worker process identity unavailable')
        claim=dict(schema=SCHEMA,nonce=nonce,context_sha256=context_sha256,payload_sha256=payload_sha256,
            worker_process=process,message_bytes=MESSAGE_BYTES,control_bytes=CONTROL_BYTES,
            storage_owner='support-work',resource_release_confirmed=False)
        if owner_scope is not None:claim.update(schema='harbor-d54-support-facade-mailbox-v2',owner_scope=owner_scope)
        self._claim=canonical_bytes(claim)
        with self.transaction() as acquired:
            if not acquired:raise ContractError('D54 new facade mailbox lock is already owned')
            self.publish('claim.json',self.claim)

    @property
    def claim(self):return json.loads(self._claim)

    @contextmanager
    def transaction(self):
        """Nonblocking process serialization; busy never authorizes a result.

        The persistent server and each fixed transport invocation hold this
        across a whole exchange. Nested read/verify/publish keep all original
        checks. No await or subprocess execution occurs under this lock.
        """
        path=_plain(self.root)/'.transport-lock';fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
        try:
            info=os.fstat(fd);_owned(info)
            if info.st_size or _fingerprint(info)!=_fingerprint(path.lstat()):
                raise ContractError('D54 facade transport lock changed')
            if hasattr(self,'_transport_lock_identity') and (info.st_dev,info.st_ino)!=self._transport_lock_identity:
                raise ContractError('D54 persistent facade transport lock was replaced')
            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:yield False
            else:
                try:yield True
                finally:fcntl.flock(fd,fcntl.LOCK_UN)
        finally:os.close(fd)

    def verify(self):
        root=_plain(self.root);info=root.stat();_owned(info,directory=True)
        if (info.st_dev,info.st_ino)!=self._root_identity:raise ContractError('D54 facade mailbox root replaced')
        if tuple((str(p),p.stat().st_dev,p.stat().st_ino) for p in root.parents)!=self._ancestors:
            raise ContractError('D54 facade mailbox ancestor replaced')
        usage=0
        for path in root.iterdir():
            if path.name not in _FILES:raise ContractError('Unknown D54 facade mailbox member')
            info=path.lstat();_owned(info);usage+=info.st_size
            if info.st_size>(LEDGER_BYTES if path.name=='ledger.jsonl' else MESSAGE_BYTES):
                raise ContractError('D54 facade mailbox member exceeds protection')
        if usage>CONTROL_BYTES:raise ContractError('D54 facade mailbox storage protection exceeded')
        return usage

    def read(self,name):
        if name not in _FILES:raise ContractError('Unknown D54 facade mailbox path')
        self.verify();path=self.root/name
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
        try:
            before=os.fstat(fd);_owned(before)
            if before.st_size>MESSAGE_BYTES:raise ContractError('D54 facade message exceeds protection')
            with os.fdopen(fd,'rb',closefd=False) as stream:raw=stream.read(MESSAGE_BYTES+1)
            after=os.fstat(fd)
            if len(raw)>MESSAGE_BYTES or _fingerprint(before)!=_fingerprint(after) or _fingerprint(path.lstat())!=_fingerprint(after):
                raise ContractError('D54 facade mailbox message changed while reading')
        finally:os.close(fd)
        self.verify();return _decode(raw)

    def publish(self,name,value):
        if name not in _FILES or name in ('ledger.jsonl','.transport-lock'):raise ContractError('Unknown D54 facade publication')
        raw=canonical_bytes(value);usage=self.verify()
        if len(raw)>MESSAGE_BYTES or usage+len(raw)>CONTROL_BYTES:raise ContractError('D54 facade publication exceeds operational storage protection')
        path=self.root/name;temporary=self.root/('.publish-'+str(os.getpid()))
        fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        try:
            with os.fdopen(fd,'wb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
            exclusive_rename(temporary,path)
        finally:temporary.unlink(missing_ok=True)
        self.verify()

    def _record(self,row):
        raw=canonical_bytes(dict(row,previous_sha256=self.previous))+b'\n';self.verify()
        path=self.root/'ledger.jsonl';size=path.stat().st_size if path.exists() else 0
        if size+len(raw)>LEDGER_BYTES or self.verify()+len(raw)>CONTROL_BYTES:
            raise ContractError('D54 facade sequence ledger exceeds operational protection')
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW,0o600)
        try:
            before=os.fstat(fd);_owned(before)
            if before.st_size!=size:raise ContractError('D54 facade sequence ledger changed')
            with os.fdopen(fd,'wb',closefd=False) as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
            after=os.fstat(fd)
            if after.st_size!=size+len(raw) or (after.st_dev,after.st_ino)!=(before.st_dev,before.st_ino):
                raise ContractError('D54 facade sequence append changed')
        finally:os.close(fd)
        self.previous=hashlib.sha256(raw).hexdigest();self.verify()

    def consume(self):
        if not self._lock.acquire(blocking=False):raise ContractError('D54 facade tools are serialized')
        try:
            if self.closed or self.pending is not None:raise ContractError('D54 facade mailbox is pending or closed')
            value=self.read('request.json')
            if (type(value) is not dict or set(value)!={'schema','nonce','sequence','claim_sha256','operation','arguments'}
                    or value['schema']!=SCHEMA or value['nonce']!=self.nonce or value['claim_sha256']!=digest(self.claim)
                    or type(value['sequence']) is not int or value['sequence']!=self.sequence+1
                    or type(value['operation']) is not str or type(value['arguments']) is not dict):
                raise ContractError('D54 facade request is foreign, replayed or malformed')
            # Durable consume precedes every original tool side effect. A crash
            # cannot authorize a new worker or a repeated original dispatch.
            self._record(dict(event='consume',sequence=value['sequence'],request_sha256=digest(value)))
            self.sequence=value['sequence'];self.pending=canonical_bytes(value);return value
        finally:self._lock.release()

    def respond(self,result):
        if self.pending is None or self.response_sha is not None or self.closed:
            raise ContractError('D54 facade response needs one consumed current request')
        value=dict(schema=SCHEMA,nonce=self.nonce,sequence=self.sequence,claim_sha256=digest(self.claim),
            request_sha256=hashlib.sha256(self.pending).hexdigest(),result=result)
        self.publish('response.json',value);self.response_sha=digest(value)
        return value

    def acknowledge(self):
        if self.pending is None or self.response_sha is None:raise ContractError('No D54 facade response to acknowledge')
        expected=dict(schema=SCHEMA,nonce=self.nonce,sequence=self.sequence,response_sha256=self.response_sha)
        if self.read('ack.json')!=expected or digest(self.read('response.json'))!=self.response_sha:
            raise ContractError('D54 facade acknowledgement differs from exact response')
        if canonical_bytes(self.read('request.json'))!=self.pending:raise ContractError('D54 facade request changed before acknowledgement')
        self._record(dict(event='ack',sequence=self.sequence,response_sha256=self.response_sha))
        for name in ('ack.json','response.json','request.json'):(self.root/name).unlink()
        self.pending=None;self.response_sha=None;self.verify()

    def close(self,reason):
        if self.closed:raise ContractError('D54 facade mailbox already closed')
        if reason not in ('cancelled','expired','failed','accepted'):raise ContractError('Unknown D54 facade close reason')
        self.closed=True
        self.publish('closed.json',dict(schema=SCHEMA,nonce=self.nonce,sequence=self.sequence,reason=reason,
            process_stop_confirmed=False,resource_release_confirmed=False))
