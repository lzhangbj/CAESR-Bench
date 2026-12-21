"""Fixed support facade transport, separate from agent tools and release proof.

The launcher accepts only its compiled-in original facade payload. Every later
exchange binds the same launch, process birth, private mailbox inode and claim.
A stopped process is observed independently; this never proves Pod release or
the stopping of a separately owned scientific child or either case writer.
"""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time

from . import d54_native_control as control,d54_development_remote_payload as payload
from .d54_development_mailbox import D54FacadeMailbox,SCHEMA,MESSAGE_BYTES,CONTROL_BYTES,LEDGER_BYTES,_decode,_owned,_plain
from .schema import ContractError,canonical_bytes,digest

LAUNCH_SCHEMA='harbor-d54-support-facade-launch-v1'
PROJECT_SCHEMA='harbor-d54-support-facade-launch-v2'
HISTORY_SCHEMA='harbor-d54-support-facade-launch-v3'
RECEIPT_SCHEMA='harbor-d54-owned-support-facade-v1'
LOG_BYTES=32*1024**2

# The explicit closure exceeds Linux's per-argument limit. Supply source and
# input through stdin, authenticating its exact installed digest before exec.
# This bootstrap is called only by the trusted task transport, never a tool.
BOOTSTRAP='''import sys,json,hashlib,io
def unique(rows):
    result={}
    for key,value in rows:
        if key in result:raise ValueError('Duplicate D54 bound payload member')
        result[key]=value
    return result
raw=sys.stdin.buffer.read(64*1024**2+1)
if len(raw)>64*1024**2:raise ValueError('D54 bound payload transport exceeded')
value=json.loads(raw,object_pairs_hook=unique,parse_constant=lambda x:(_ for _ in ()).throw(ValueError(x)))
if type(value) is not dict or set(value)!={'source','input'} or type(value['source']) is not str:raise ValueError('Exact D54 bound payload required')
if hashlib.sha256(value['source'].encode()).hexdigest()!=sys.argv[1]:raise ValueError('D54 installed payload bytes changed')
sys.stdin=io.TextIOWrapper(io.BytesIO(json.dumps(value['input'],sort_keys=True,separators=(',',':'),allow_nan=False,ensure_ascii=False).encode()),encoding='utf-8')
sys.argv=[sys.argv[0],*sys.argv[2:]]
exec(compile(value['source'],'<d54-fixed-transport>','exec'),{'__name__':'__main__'})
'''


def bound_command(source,arguments,value):
    if type(source) is not str or type(arguments) is not list or any(type(s) is not str for s in arguments):
        raise ContractError('Fixed D54 source and explicit trusted arguments required')
    raw=canonical_bytes(dict(source=source,input=value))
    if len(raw)>MESSAGE_BYTES:raise ContractError('D54 source plus message exceeds explicit control protection')
    return ['/usr/bin/python3','-c',BOOTSTRAP,hashlib.sha256(source.encode()).hexdigest(),*arguments],raw


def paths(nonce):
    if type(nonce) is not str or len(nonce)!=32 or any(c not in '0123456789abcdef' for c in nonce):
        raise ContractError('Exact D54 persistent facade nonce required')
    root=_plain('/workspace/control')
    return root/('facade-start-'+nonce),root/('facade-'+nonce),root/('facade-launch-'+nonce+'.json')


def alive(identity):
    if (type(identity) is not dict or set(identity)!={'pid','start'}
            or any(type(v) is not int or v<=0 for v in identity.values())):
        raise ContractError('Exact D54 facade process birth required')
    try:
        row=Path('/proc/'+str(identity['pid'])+'/stat').read_text().rpartition(')')[2].split()
        return int(row[19])==identity['start'] and row[0] not in ('Z','X')
    except FileNotFoundError:return False


def _bytes(path):
    path=_plain(path);before=path.lstat();_owned(before)
    if before.st_size>MESSAGE_BYTES:raise ContractError('D54 facade transport message exceeds protection')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        from .d54_development_mailbox import _fingerprint
        if _fingerprint(os.fstat(fd))!=_fingerprint(before):raise ContractError('D54 facade transport inode changed')
        with os.fdopen(fd,'rb',closefd=False) as stream:raw=stream.read(MESSAGE_BYTES+1)
        if (len(raw)>MESSAGE_BYTES or _fingerprint(os.fstat(fd))!=_fingerprint(before)
                or _fingerprint(path.lstat())!=_fingerprint(before)):
            raise ContractError('D54 facade transport bytes changed while reading')
    finally:os.close(fd)
    return raw


def _read(path):return _decode(_bytes(path))


def _publish(path,value):
    path=_plain(path);raw=canonical_bytes(value)
    if len(raw)>MESSAGE_BYTES:raise ContractError('D54 facade launch exceeds transport protection')
    temporary=path.with_name(path.name+'.publish-'+str(os.getpid()))
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
        control.exclusive_rename(temporary,path)
    finally:temporary.unlink(missing_ok=True)


def _scope(nonce,expected):
    start,mailbox,request=paths(nonce)
    if type(expected) is not dict or set(expected)!={'launch_sha256','receipt_sha256'}:
        raise ContractError('D54 transport requires its original fixed launch scope')
    value=_read(request);receipt=_read(start/'launched.json')
    if (digest(value)!=expected['launch_sha256'] or digest(receipt)!=expected['receipt_sha256']
            or receipt.get('schema')!=RECEIPT_SCHEMA or receipt.get('launch_sha256')!=digest(value)
            or value.get('nonce')!=nonce or value.get('payload_sha256')!=PAYLOAD_SHA
            or receipt.get('server_sha256')!=SERVER_SHA or receipt.get('payload_sha256')!=PAYLOAD_SHA):
        raise ContractError('D54 facade transport launch/source scope changed')
    if {p.name for p in start.iterdir()}!={'server.py','server.log','launched.json'}:
        raise ContractError('D54 facade launch namespace changed')
    if hashlib.sha256(_bytes(start/'server.py')).hexdigest()!=SERVER_SHA:
        raise ContractError('D54 facade executable source changed after launch')
    log=(start/'server.log').lstat();_owned(log)
    if log.st_size>LOG_BYTES:raise ContractError('D54 facade operational log protection exceeded')
    return value,receipt,mailbox


def _mailbox(path,value,receipt,expected):
    # This is a fresh transport view, never a replacement consumer/session.
    # Its methods can publish only a request or acknowledgement below; original
    # sequence effects and durable consumption remain in the live child.
    path=_plain(path);info=path.stat();_owned(info,directory=True)
    view=object.__new__(D54FacadeMailbox)
    view.root=path;view._root_identity=(info.st_dev,info.st_ino)
    view._ancestors=tuple((str(p),p.stat().st_dev,p.stat().st_ino) for p in path.parents)
    claim=view.read('claim.json')
    if (claim.get('schema')!='harbor-d54-support-facade-mailbox-v2' or claim.get('nonce')!=value['nonce']
            or claim.get('owner_scope')!={'lease_id':value['lease_id'],'launch_sha256':digest(value)}
            or claim.get('context_sha256')!=value['inputs']['context_sha256']
            or claim.get('payload_sha256')!=PAYLOAD_SHA or claim.get('worker_process')!=receipt['worker_process']
            or claim.get('message_bytes')!=MESSAGE_BYTES or claim.get('control_bytes')!=CONTROL_BYTES
            or claim.get('storage_owner')!='support-work' or claim.get('resource_release_confirmed') is not False):
        raise ContractError('D54 facade mailbox is not owned by the launched support process')
    lock_info=(path/'.transport-lock').lstat();_owned(lock_info)
    scope=dict(claim_sha256=digest(claim),device=info.st_dev,inode=info.st_ino,
        lock_device=lock_info.st_dev,lock_inode=lock_info.st_ino)
    if expected is not None and scope!=expected:raise ContractError('D54 facade mailbox/claim was replaced')
    return view,claim,scope


def dispatch(action,nonce,message):
    _,mailbox,_=paths(nonce)
    if action in ('launch','signal'):return _dispatch(action,nonce,message)
    if not mailbox.exists():
        if (action!='observe' or type(message) is not dict or set(message)!={'expected','mailbox_scope'}
                or message['mailbox_scope'] is not None):
            raise ContractError('D54 facade mailbox is unavailable or removed')
        # The child can create the directory during this observation. Return
        # only the independently read launch/PID state; never inspect that new
        # mailbox without taking its lock on the next call.
        _,receipt,_=_scope(nonce,message['expected'])
        return dict(launch=receipt,running=alive(receipt['worker_process']),mailbox=None)
    view=object.__new__(D54FacadeMailbox);view.root=mailbox
    # Initial creation may have made the directory before the lock. No claim or
    # result is accepted until all members are visible under this same lock.
    if not (mailbox/'.transport-lock').exists():return dict(busy=True)
    # A new creator still has to acquire this lock and publish its claim. An
    # early observer must not win that race and make the creator fail closed.
    # Readiness is only a precheck; the locked checks below remain authoritative.
    if action=='observe' and not (mailbox/'ready.json').exists():return dict(busy=True)
    with view.transaction() as acquired:
        if not acquired:return dict(busy=True)
        if not (mailbox/'ready.json').exists() and action=='observe':return dict(busy=True)
        return _dispatch(action,nonce,message)


def _dispatch(action,nonce,message):
    start,mailbox,request=paths(nonce)
    if action=='launch':
        if type(message) is not dict or set(message)!={'request','server_source'}:
            raise ContractError('Exact D54 support facade launch required')
        value=message['request'];source=message['server_source']
        keys={'schema','nonce','lease_id','payload_sha256','inputs_sha256','inputs','setup_seconds'}
        if type(value) is dict and value.get('schema') in (PROJECT_SCHEMA,HISTORY_SCHEMA):
            keys|={'partition'}
            from .d54_development_remote_projection import validate_partition
            validate_partition(value.get('partition'))
        if type(value) is dict and value.get('schema')==HISTORY_SCHEMA:
            keys|={'scorer_sources','submission_protection'}
            from .d54_development_remote import validate_scorer_sources
            validate_scorer_sources(value.get('scorer_sources'))
            from .d54_development_submission import protection
            protection(value.get('submission_protection'))
        if (type(value) is not dict or set(value)!=keys or value['schema'] not in (LAUNCH_SCHEMA,PROJECT_SCHEMA,HISTORY_SCHEMA) or value['nonce']!=nonce
                or value['payload_sha256']!=PAYLOAD_SHA or digest(value['inputs'])!=value['inputs_sha256']
                or type(value['lease_id']) is not str or not 0<len(value['lease_id'])<=200
                or type(value['setup_seconds']) not in (int,float) or not 0<value['setup_seconds']<=3600
                or type(source) is not str or hashlib.sha256(source.encode()).hexdigest()!=SERVER_SHA):
            raise ContractError('D54 support facade source/request differs from the fixed launch')
        if start.exists() or mailbox.exists() or request.exists():raise ContractError('D54 support facade launch cannot replay')
        if len(canonical_bytes(value))>4*1024**2:raise ContractError('D54 fixed facade launch exceeds its original descriptor protection')
        # Two maximum transport copies, fixed log and full sequence ledger plus
        # original source/descriptor fit inside the same256MiB reservation.
        if len(canonical_bytes(value))+len(source.encode())+LOG_BYTES+LEDGER_BYTES+2*MESSAGE_BYTES+65536>CONTROL_BYTES:
            raise ContractError('D54 facade launch and mailbox exceed the declared control reservation')
        # The support-work volume starts empty. This trusted namespace is not
        # supplied by relocation (which publishes only the original inputs).
        root=_plain(start.parent);root.mkdir(mode=0o700,exist_ok=True)
        _plain(root);info=root.lstat();_owned(info,directory=True)
        if info.st_dev!=root.parent.stat().st_dev:
            raise ContractError('D54 facade control must remain on support-work volume')
        start.mkdir(mode=0o700);_publish(request,value)
        fd=os.open(start/'server.py',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'w') as stream:stream.write(source)
        argv,env=control.command('support');argv=argv[:argv.index('-m')]+[str(start/'server.py'),str(request),digest(value)]
        # Bounded trusted log only. Guest file-limit semantics are unrelated.
        argv=['/usr/bin/prlimit','--fsize='+str(LOG_BYTES),*argv]
        fd=os.open(start/'server.log',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'wb') as log:
            child=subprocess.Popen(argv,env=env,cwd=start,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                close_fds=True,start_new_session=True)
        identity=dict(pid=child.pid,start=control.process_start(child.pid))
        if identity['start'] is None:raise ContractError('D54 facade process identity unknown; independent owner cleanup required')
        receipt=dict(schema=RECEIPT_SCHEMA,launch_sha256=digest(value),worker_process=identity,
            server_sha256=SERVER_SHA,payload_sha256=PAYLOAD_SHA,resource_release_confirmed=False)
        _publish(start/'launched.json',receipt);return receipt
    if type(message) is not dict or not {'expected','mailbox_scope'}<=set(message):
        raise ContractError('D54 facade transport requires its fixed launch and mailbox identities')
    value,receipt,mailbox=_scope(nonce,message['expected'])
    running=alive(receipt['worker_process'])
    if action=='signal':
        if set(message)!={'expected','mailbox_scope'}:raise ContractError('D54 facade stop accepts no signal or process selector')
        # Fixed TERM is a stop request only. An independent observation must
        # subsequently prove exit, and the outer owner still releases the Pod.
        if running:os.kill(receipt['worker_process']['pid'],signal.SIGTERM)
        return dict(stop_requested=True,process_stop_confirmed=False,resource_release_confirmed=False)
    if not mailbox.exists():
        if action!='observe' or message['mailbox_scope'] is not None:
            raise ContractError('D54 facade mailbox is unavailable or removed')
        return dict(launch=receipt,running=running,mailbox=None)
    view,claim,scope=_mailbox(mailbox,value,receipt,message['mailbox_scope'])
    usage=view.verify()+request.stat().st_size+sum(p.stat().st_size for p in start.iterdir())
    if usage>CONTROL_BYTES:raise ContractError('D54 facade aggregate control reservation exceeded')
    if action=='observe':
        if set(message)!={'expected','mailbox_scope'}:raise ContractError('D54 facade observation accepts no extra authority')
        rows={name:view.read(name+'.json') for name in ('ready','challenge','response','closed','worker-finished')
            if (mailbox/(name+'.json')).exists()}
        return dict(launch=receipt,running=running,claim=claim,mailbox_scope=scope,mailbox=rows,
            request_pending=(mailbox/'request.json').exists(),ack_pending=(mailbox/'ack.json').exists())
    if not running or (mailbox/'closed.json').exists():raise ContractError('D54 facade process closed before control exchange')
    if message['mailbox_scope'] is None:raise ContractError('D54 facade request must bind its observed mailbox inode')
    if action=='request':
        if set(message)!={'expected','mailbox_scope','request'}:raise ContractError('Exact D54 mailbox request required')
        row=message['request']
        if (type(row) is not dict or set(row)!={'schema','nonce','sequence','claim_sha256','operation','arguments'}
                or row['schema']!=SCHEMA or row['nonce']!=nonce or row['claim_sha256']!=digest(claim)
                or type(row['sequence']) is not int or row['sequence']<=0
                or row['operation'] not in (('challenge','activate','call','pause','cancel','project')+
                    (('check_output','reserve_history','publish_history','complete_case','verify_submission','resume_tools') if value['schema']==HISTORY_SCHEMA else ())) or type(row['arguments']) is not dict
                or any((mailbox/n).exists() for n in ('request.json','response.json','ack.json'))):
            raise ContractError('D54 mailbox request is foreign or still has an unacknowledged exchange')
        view.publish('request.json',row);return dict(published=True,request_sha256=digest(row))
    if action=='ack':
        if set(message)!={'expected','mailbox_scope','response_sha256'}:raise ContractError('Exact D54 mailbox acknowledgement required')
        row=view.read('response.json');request=view.read('request.json')
        if (digest(row)!=message['response_sha256'] or row.get('request_sha256')!=digest(request)
                or row.get('claim_sha256')!=digest(claim) or row.get('nonce')!=nonce
                or row.get('sequence')!=request.get('sequence')):
            raise ContractError('D54 acknowledgement differs from current original exchange')
        view.publish('ack.json',dict(schema=SCHEMA,nonce=nonce,sequence=row['sequence'],response_sha256=digest(row)))
        return dict(acknowledged=True,response_sha256=digest(row))
    raise ContractError('Unknown fixed D54 facade transport action')


def program():
    source=Path(__file__).read_text()
    line='from . import d54_native_control as control,d54_development_remote_payload as payload\n'
    if source.count(line)!=1:raise ContractError('D54 facade transport source preimage changed')
    source=source.replace(line,'from caesrbench.harbor import d54_native_control as control\n').replace('from .','from caesrbench.harbor.')
    source=source.split('\n\ndef program():')[0]
    return (payload.program()+'\nSERVER_SHA='+repr(SERVER_SHA)+'\nPAYLOAD_SHA='+repr(PAYLOAD_SHA)+'\n'+source+'''
import sys
raw=sys.stdin.buffer.read(MESSAGE_BYTES+1)
if len(raw)>MESSAGE_BYTES:raise ContractError('D54 facade transport envelope exceeds protection')
value=dispatch(sys.argv[1],sys.argv[2],_decode(raw))
encoded=canonical_bytes(value)
if len(encoded)>MESSAGE_BYTES:raise ContractError('D54 facade response exceeds transport protection')
sys.stdout.buffer.write(encoded)
''')


SERVER_SHA=hashlib.sha256(payload.server_program().encode()).hexdigest()
PAYLOAD_SHA=digest(payload.identity())
