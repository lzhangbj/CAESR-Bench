"""One-use case ownership and stopped-case retirement on D54 development roles.

No resource release or new case admission is implied. Control records/logs stay
owned for later evidence collection; only the completed case inputs and scratch
are removed. A partial failure preserves the claim and closes further reuse.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import time
from . import d54_native_control as control


def paths(role):
    if role not in ('learner','support'):raise ValueError('Exact D54 role required')
    root=control.plain('/control' if role=='learner' else '/workspace/control')
    return root,root/'development-current-case.json'


def targets(role):
    return ([Path('/workspace/session/work')] if role=='learner' else [Path('/stage/inputs/case'),Path('/workspace/case')],Path('/rpc/support.sock'))


def exited(identity):
    if type(identity) is not dict or set(identity)!={'pid','start'} or any(type(identity[k]) is not int for k in identity):
        raise ValueError('Exact D54 process identity required')
    try:
        row=Path('/proc/'+str(identity['pid'])+'/stat').read_text().rpartition(')')[2].split()
        return int(row[19])!=identity['start'] or row[0] in ('Z','X')
    except FileNotFoundError:return True


def scope(value):
    if (type(value) is not dict or set(value)!={'schema','request_nonce','projection_sha256','pair_sha256','worker_nonce'}
            or value['schema']!='harbor-d54-development-current-case-v1'):
        raise ValueError('Exact current D54 role case scope required')
    for key,n in (('request_nonce',32),('worker_nonce',32),('projection_sha256',64),('pair_sha256',64)):
        if type(value[key]) is not str or len(value[key])!=n or any(c not in '0123456789abcdef' for c in value[key]):
            raise ValueError('D54 current role scope identity malformed')
    return value


def remove(path,end,*,contents=False):
    if time.monotonic()>=end:raise TimeoutError('Original D54 session expired during stopped-case retirement')
    # This fixed root was checked canonical. Child symlinks are unlinked without
    # following them, including candidate-created scratch links.
    info=path.lstat()
    if stat.S_ISDIR(info.st_mode):
        for child in path.iterdir():remove(child,end)
        if not contents:path.rmdir()
    elif contents:raise ValueError('D54 scratch root must remain a directory')
    else:path.unlink()


def dispatch(action,role,payload):
    root,current=paths(role)
    if action=='bind':
        value=scope(payload);nonce=value['request_nonce']
        if (root/('retirement-'+nonce+'.json')).exists() or (root/('retired-'+nonce+'.json')).exists():
            raise ValueError('D54 retired role scope cannot replay')
        control.publish(current,value)
        return dict(bound=True,scope_sha256=control.sha(value),activity_started=False)
    if type(payload) is not dict or set(payload)!={'scope','started_sha256','finished_sha256','seconds','expires_at_unix','scorer_owner_sha256'}:
        raise ValueError('Exact D54 stopped-case retirement envelope required')
    value=scope(payload['scope']);nonce=value['request_nonce']
    seconds=payload['seconds']
    if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0<seconds<=120:
        raise ValueError('D54 retirement consumes remaining session within bounded120s control')
    expiry=payload['expires_at_unix']
    if type(expiry) not in (int,float) or not math.isfinite(expiry) or not time.time()<expiry<=time.time()+3600:
        raise ValueError('Original D54 session must still be open for retirement')
    end=min(time.monotonic()+seconds,time.monotonic()+expiry-time.time())
    if control.read(current)!=value:raise ValueError('D54 retirement belongs to another current case')
    static,_=control.paths(role,value['worker_nonce']);launch=control.read(root/('launch-'+value['worker_nonce']+'.json'))
    started=control.read(static/'activity-started.json');finished=control.read(static/'finished.json')
    if (control.sha(started)!=payload['started_sha256'] or control.sha(finished)!=payload['finished_sha256']
            or finished.get('cleanup_confirmed') is not True or started.get('worker_process')!=launch.get('worker_process')
            or finished.get('worker_process')!=launch.get('worker_process')):
        raise ValueError('D54 role retirement lacks the same authenticated stopped worker')
    if not exited(launch['worker_process']):return dict(ready=False,worker_process_stopped=False)
    if role=='support':
        owner=root/('scorer-owner-'+nonce);owner_result=control.read(owner/'finished.json')
        child=control.read(owner/'child.json');owned=owner_result.get('child_processes',{})
        if (control.sha(owner_result)!=payload['scorer_owner_sha256'] or owner_result.get('cleanup_confirmed') is not True
                or owner_result.get('reason')!='completed' or owner_result.get('surviving_processes')!={}
                or owned.get(str(child['pid']))!=child['start']):
            raise ValueError('D54 support retirement lacks its same completed scorer child')
        if not exited(owner_result['owner_process']) or not exited(dict(pid=child['pid'],start=child['start'])):
            return dict(ready=False,worker_process_stopped=True,scorer_stopped=False)
    if action=='check':return dict(ready=True,worker_process_stopped=True,resource_release_confirmed=False)
    if action!='retire':raise ValueError('Unknown fixed D54 case retirement operation')
    # Claim before any mutation. Failure never allows the path to be reused.
    control.publish(root/('retirement-'+nonce+'.json'),dict(scope=value,started_unix=time.time()))
    roots,socket=targets(role)
    for target in roots:
        control.plain(target);remove(target,end,contents=role=='learner')
    if role=='support':
        control.plain(socket)
        if socket.exists():
            if not stat.S_ISSOCK(socket.lstat().st_mode):raise ValueError('D54 original RPC endpoint changed type')
            socket.unlink()
    if time.monotonic()>=end:raise TimeoutError('D54 case retirement finished after its bound')
    receipt=dict(schema='harbor-d54-retired-case-v1',scope_sha256=control.sha(value),role=role,
        worker_process_stopped=True,case_inputs_removed=role=='support',scratch_removed=role=='learner',
        control_evidence_retained=True,resource_release_confirmed=False,finished_unix=time.time())
    control.publish(root/('retired-'+nonce+'.json'),receipt);current.unlink()
    return receipt


def program():
    source=Path(__file__).read_text();line='from . import d54_native_control as control\n'
    if source.count(line)!=1:raise ValueError('D54 retirement source import preimage changed')
    return ('import types\ncontrol=types.ModuleType("_d54_retire_control")\nexec('+repr(Path(control.__file__).read_text())+',control.__dict__)\n'
        +source.replace(line,'')+'''\nimport sys
raw=sys.stdin.buffer.read(control.LIMIT+1)
if len(raw)>control.LIMIT:raise ValueError('D54 retirement metadata bound exceeded')
print(json.dumps(dispatch(sys.argv[1],sys.argv[2],json.loads(raw))))
''')
