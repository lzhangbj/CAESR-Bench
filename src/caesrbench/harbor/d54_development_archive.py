"""Task-owned stopped learner work/log archive, preserving original history.

Only the remote development driver uses this, after authenticating both role
stops. It independently checks the learner's actual PID exit and closed regular
log. The entire original work tree is moved, never filtered to prediction.npz.
Controller relay uses bounded pipes and does not materialize a second workspace.
"""
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import time
import uuid

from . import d54_native_control as control,artifact_stream as stream,d54_development_worker as worker
from .schema import ContractError,canonical_bytes,digest

SCHEMA='harbor-d54-development-work-archive-v1'
WORK_BYTES=64*1024**2
LOG_BYTES=16*1024**2
ENTRIES=32768
METADATA=4*1024**2


def _exited(identity):
    if type(identity) is not dict or set(identity)!={'pid','start'} or any(type(v) is not int or v<=0 for v in identity.values()):
        raise ContractError('Exact stopped D54 learner process required')
    try:
        row=Path('/proc/'+str(identity['pid'])+'/stat').read_text().rpartition(')')[2].split()
        return int(row[19])!=identity['start'] or row[0] in ('Z','X')
    except FileNotFoundError:return True


def _scope(value):
    if (type(value) is not dict or set(value)!={'schema','worker_nonce','started_sha256','finished_sha256','pair_sha256','seconds','expires_at_unix'}
            or value['schema']!=SCHEMA):raise ContractError('Exact D54 stopped archive scope required')
    for key,size in (('worker_nonce',32),('started_sha256',64),('finished_sha256',64),('pair_sha256',64)):
        item=value[key]
        if type(item) is not str or len(item)!=size or any(c not in '0123456789abcdef' for c in item):
            raise ContractError('D54 archive scope identity malformed')
    if (any(type(value[k]) not in (int,float) or not math.isfinite(value[k]) for k in ('seconds','expires_at_unix'))
            or not 0<value['seconds']<=3600 or not time.time()<value['expires_at_unix']<=time.time()+3600):
        raise ContractError('D54 archive must consume its original remaining development clock')
    end=min(time.monotonic()+value['seconds'],time.monotonic()+value['expires_at_unix']-time.time())
    static,active=control.paths('learner',value['worker_nonce'])
    started=control.read(static/'activity-started.json');finished=control.read(static/'finished.json')
    launch=control.read(static.parent/('launch-'+value['worker_nonce']+'.json'))
    request=started.get('effective_request');result=finished.get('result')
    if (digest(started)!=value['started_sha256'] or digest(finished)!=value['finished_sha256']
            or started.get('worker_process')!=launch.get('worker_process') or finished.get('worker_process')!=launch.get('worker_process')
            or started.get('prepare_sha256')!=launch.get('prepare_sha256') or finished.get('prepare_sha256')!=launch.get('prepare_sha256')
            or finished.get('cleanup_confirmed') is not True or type(request) is not dict or type(result) is not dict
            or request.get('schema')!=worker.SCHEMA or request.get('request_id')!=value['worker_nonce']
            or request.get('scratch')!='/workspace/session/work' or request.get('control_directory')!=str(active)
            or started.get('request_sha256')!=digest(request) or finished.get('request_sha256')!=digest(request)):
        raise ContractError('D54 archive belongs to another original role/request/result')
    capture=worker.verify_regular_log(request,result)
    return dict(started=started,finished=finished,launch=launch,request=request,capture=capture,
        end=end,active=active,static=static,ready=_exited(launch['worker_process']))


def _limits(seconds):return dict(max_bytes=WORK_BYTES,max_entries=ENTRIES,max_metadata_bytes=METADATA,seconds=seconds)


def _archive_identity(value):
    return {k:v for k,v in value.items() if k not in ('seconds','expires_at_unix')}


def dispatch(action,value):
    scope=_scope(value);end=scope['end'];stream._check(end)
    if not scope['ready']:return dict(ready=False,process_stop_confirmed=False)
    root=control.plain('/workspace/session/work')
    receipt_path=scope['static']/'work-archive.json';claim_path=scope['static']/'work-archive-claim.json'
    if action=='archive':
        if claim_path.exists() or receipt_path.exists():raise ContractError('D54 work archive cannot replay')
        # Whole ordinary work tree. Metadata/link protections are operational
        # refusal, not a new candidate error or a fabricated original zero.
        inventory,raw=stream.inventory(root,_limits(end-time.monotonic()),end)
        control.publish(claim_path,dict(schema=SCHEMA,scope=_archive_identity(value),inventory_sha256=hashlib.sha256(raw).hexdigest()))
        names=list(root.iterdir())
        # Every candidate filename is retained. No guest-visible basename is
        # reserved: choose an unoccupied private name only after writers stop.
        while True:
            stream._check(end);destination=root/('harbor-d54-history-'+uuid.uuid4().hex)
            try:destination.mkdir();break
            except FileExistsError:continue
        for path in names:stream._check(end);path.rename(destination/path.name)
        after,after_raw=stream.inventory(destination,_limits(end-time.monotonic()),end)
        if after!=inventory or after_raw!=raw:raise ContractError('D54 stopped work changed during same-volume archive')
        result=dict(schema=SCHEMA,scope_sha256=digest(_archive_identity(value)),root=str(destination),
            inventory=inventory,inventory_sha256=hashlib.sha256(raw).hexdigest(),bytes=sum(r['bytes'] for r in inventory['files'].values()),
            files=len(inventory['files']),entries=len(inventory['files'])+len(inventory['directories']),
            regular_log=scope['capture'],learner_process_stopped=True,original_work_filtered=False,resource_release_confirmed=False)
        raw_result=canonical_bytes(result)
        if len(raw_result)>METADATA+65536:raise ContractError('D54 archive receipt exceeds explicit metadata protection')
        # The native control writer's1MiB cap is retained for its old protocols;
        # this new exact archive carries its own4MiB metadata envelope.
        temporary=receipt_path.with_name('.archive-publication')
        with temporary.open('xb') as output:output.write(raw_result);output.flush();os.fsync(output.fileno())
        try:control.exclusive_rename(temporary,receipt_path)
        finally:temporary.unlink(missing_ok=True)
        stream._check(end);return result
    if action=='log':
        capture=scope['capture'];path=control.plain(scope['active']/'logs/learner.log')
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
        try:
            before=os.fstat(fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_uid!=os.geteuid()
                    or before.st_mode&0o777!=0o600 or before.st_size!=capture['bytes'] or before.st_size>LOG_BYTES
                    or before.st_dev!=capture['device'] or before.st_ino!=capture['inode']):
                raise ContractError('D54 original regular log inode/size/owner changed after stop')
            with os.fdopen(fd,'rb',closefd=False) as source:raw=source.read(LOG_BYTES+1)
            after=os.fstat(fd)
            fields=lambda row:(row.st_dev,row.st_ino,row.st_size,row.st_mtime_ns,row.st_ctime_ns,row.st_mode,row.st_nlink)
            if (len(raw)!=capture['bytes'] or hashlib.sha256(raw).hexdigest()!=capture['sha256']
                    or fields(before)!=fields(after) or fields(after)!=fields(path.lstat())):
                raise ContractError('D54 original regular log bytes changed during capture')
        finally:os.close(fd)
        stream._check(end)
        return dict(schema=SCHEMA,scope_sha256=digest(_archive_identity(value)),capture=capture,
            log_base64=base64.b64encode(raw).decode(),learner_process_stopped=True,resource_release_confirmed=False)
    raise ContractError('Unknown fixed D54 archive operation')


def program():
    from .d54_development_remote_payload import program as prelude
    source=Path(__file__).read_text();line='from . import d54_native_control as control,artifact_stream as stream,d54_development_worker as worker\n'
    if source.count(line)!=1:raise ContractError('D54 archive closure preimage changed')
    source=source.replace(line,'from caesrbench.harbor import d54_native_control as control\n').replace('from .','from caesrbench.harbor.')
    source=source.split('\n\ndef program():')[0]
    return (prelude()+'\nimport types\nstream=types.ModuleType("_d54_original_work_stream")\nexec('+repr(Path(stream.__file__).read_text())+',stream.__dict__)\n'
        'worker=types.ModuleType("_d54_regular_log_verifier")\nworker.__package__="caesrbench.harbor"\nexec('+repr(Path(worker.__file__).read_text())+',worker.__dict__)\n'+source+'''
import sys
raw=sys.stdin.buffer.read(4*1024**2+1)
if len(raw)>4*1024**2:raise ContractError('D54 archive control input exceeded')
sys.stdout.buffer.write(canonical_bytes(dispatch(sys.argv[1],json.loads(raw))))
''')
