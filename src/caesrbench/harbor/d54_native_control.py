"""Fixed trusted D54 role-control protocol; never exposed as a candidate tool.

This stdlib module is sent to the chosen outer container. It may start only the
pinned role daemon, publish its one start/stop message, and read bounded receipts.
No caller-supplied command, environment, executable or output path is accepted.
"""
import hashlib
import ctypes
import json
import os
from pathlib import Path
import stat
import subprocess
import time

LIMIT=1024*1024


def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def sha(value):return hashlib.sha256(canonical(value)).hexdigest()


def plain(path):
    path=Path(path)
    if not path.is_absolute() or path.resolve()!=path or any(p.is_symlink() for p in (path,*path.parents)):
        raise ValueError('D54 control path is not canonical')
    return path


def read(path):
    path=plain(path);info=path.lstat()
    # Earlier pinned daemon writers publish through an exclusive hardlink.
    # Wait a bounded interval for their temporary alias to disappear; never
    # accept a linked receipt. New controller messages use renameat2 below.
    for _ in range(10):
        if info.st_nlink==1:break
        time.sleep(.01);path=plain(path);info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>LIMIT:
        raise ValueError('D54 control receipt is not a bounded independent file')
    def unique(rows):
        result={}
        for k,v in rows:
            if k in result:raise ValueError('Duplicate D54 control field')
            result[k]=v
        return result
    return json.loads(path.read_bytes(),object_pairs_hook=unique,parse_constant=lambda x:(_ for _ in ()).throw(ValueError(x)))


def exclusive_rename(source,destination):
    # Linux outer containers: publish one inode with nlink==1 atomically, and
    # never overwrite a previously consumed scope. No link-count-two window.
    libc=ctypes.CDLL(None,use_errno=True);function=getattr(libc,'renameat2',None)
    if function is None:raise RuntimeError('D54 requires atomic exclusive Linux renameat2')
    function.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    function.restype=ctypes.c_int
    if function(-100,os.fsencode(source),-100,os.fsencode(destination),1)!=0:
        value=ctypes.get_errno();raise OSError(value,os.strerror(value),str(destination))


def publish(path,value):
    path=plain(path);raw=canonical(value)
    if len(raw)>LIMIT:raise ValueError('D54 trusted control message protection exceeded')
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+'.publish-'+str(os.getpid()))
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
        exclusive_rename(temporary,path)
    finally:temporary.unlink(missing_ok=True)


def process_start(pid):
    try:return int(Path('/proc/'+str(pid)+'/stat').read_text().rpartition(')')[2].split()[19])
    except (OSError,ValueError,IndexError):return None


def paths(role,nonce):
    if role not in ('learner','support') or type(nonce) is not str or len(nonce)!=32 or any(c not in '0123456789abcdef' for c in nonce):
        raise ValueError('Exact D54 role and worker nonce required')
    base=Path('/control' if role=='learner' else '/workspace/control')
    return plain(base/('static-'+nonce)),plain(base/nonce)


def command(role):
    base=Path('/runtime/rootfs' if role=='learner' else '/runtime/python')
    libraries=':'.join(str(base/p) for p in ('opt/lib','lib/x86_64-linux-gnu','usr/lib/x86_64-linux-gnu'))
    env=dict(PYTHONHOME=str(base/'opt/python'),LD_LIBRARY_PATH=libraries,
        PYTHONPATH='/runtime/controller'+(':/runtime/dependencies' if role=='support' else ''),
        PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',
        PATH=str(base/'opt/python/bin')+':/usr/bin:/bin',HOME='/control' if role=='learner' else '/workspace/control',LANG='C.UTF-8')
    argv=[str(base/'lib64/ld-linux-x86-64.so.2'),'--library-path',libraries,str(base/'opt/python/bin/python'),'-B',
        '-m','caesrbench.harbor.d54_native_daemon']
    return argv,env


def dispatch(action,role,nonce,payload):
    static,active=paths(role,nonce);base=static.parent
    if action=='prepare':
        if (type(payload) is not dict or payload.get('role')!=role or payload.get('directory')!=str(static)
                or payload.get('request',{}).get('request_id')!=nonce
                or payload['request'].get('control_directory')!=str(active)):
            raise ValueError('D54 fixed daemon launch request differs')
        request=base/('prepare-'+nonce+'.json');launch=base/('launch-'+nonce+'.json')
        if static.exists() or active.exists() or launch.exists():raise ValueError('D54 role scope already exists')
        publish(request,payload);argv,env=command(role)
        argv+=['--request',str(request),'--sha256',sha(payload)]
        log=base/('daemon-'+nonce+'.log')
        with log.open('xb') as stream:
            child=subprocess.Popen(argv,env=env,cwd=base,stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
        identity=dict(pid=child.pid,start=process_start(child.pid))
        if identity['start'] is None:raise RuntimeError('D54 launched worker identity unavailable; parent cleanup required')
        record=dict(schema='harbor-d54-owned-static-process-v1',role=role,prepare_sha256=sha(payload),worker_process=identity)
        publish(launch,record);return record
    if action=='observe':
        if payload is not None:raise ValueError('D54 observation accepts no extra authority')
        result={}
        for name in ('static-ready','activity-started','finished','failed'):
            path=static/(name+'.json')
            if path.exists():result[name]=read(path)
        for name in ('ready','finished'):
            path=active/(name+'.json')
            if path.exists():result['activity-'+name]=read(path)
        return result
    if action=='start':
        if type(payload) is not dict or payload.get('request',{}).get('request_id')!=nonce:
            raise ValueError('D54 activity message belongs to another scope')
        if not (static/'static-ready.json').exists():raise ValueError('D54 static worker is not ready')
        publish(static/'start.json',payload);return dict(published=True)
    if action=='capture':
        if role!='learner' or type(payload) is not dict or set(payload)!={'prediction_sha256'}:
            raise ValueError('Only a sealed D54 learner prediction may be captured')
        finished=read(static/'finished.json');result=finished.get('result',{});validation=result.get('original_validation',{})
        expected=payload['prediction_sha256']
        if (finished.get('cleanup_confirmed') is not True or result.get('status')!='output_pending'
                or validation.get('status')!='valid' or validation.get('prediction_sha256')!=expected
                or result.get('validation_within_activity') is not True):
            raise ValueError('D54 capture lacks the same stopped worker validation')
        root=plain('/workspace/session/work');source=plain(root/'prediction.npz');info=source.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>LIMIT:
            raise ValueError('D54 capture output is not the original bounded regular file')
        if hashlib.sha256(source.read_bytes()).hexdigest()!=expected:raise ValueError('D54 sealed prediction was replaced')
        # Writers are stopped. Remove only their owned scratch intermediates,
        # without following any symlink, before making a same-volume capture.
        def remove(path):
            info=path.lstat()
            if stat.S_ISDIR(info.st_mode):
                for child in path.iterdir():remove(child)
                path.rmdir()
            else:path.unlink()
        for path in root.iterdir():
            if path.name!='prediction.npz':remove(path)
        destination=root/'harbor-d54-capture';destination.mkdir();source.rename(destination/'prediction.npz')
        if hashlib.sha256((destination/'prediction.npz').read_bytes()).hexdigest()!=expected:
            raise ValueError('D54 prediction changed during stopped capture')
        return dict(root=str(destination),prediction_sha256=expected,original_writer_cleanup_confirmed=True)
    if action=='stop':
        if type(payload) is not dict or set(payload)!={'reason'} or payload['reason'] not in ('learner_finished','activity_deadline','controller_cancel'):
            raise ValueError('D54 stop reason differs')
        started=read(static/'activity-started.json');request=started['effective_request']
        if request['request_id']!=nonce:raise ValueError('D54 active scope differs')
        message=dict(schema=request['schema'],request_id=nonce,request_sha256=sha(request),reason=payload['reason'])
        if role=='support':target=active/'stop.json'
        elif payload['reason']=='activity_deadline':
            target=active/'deadline.json';message.update(expires_at_unix=request['expires_at_unix'],reason='original_activity_deadline')
        elif payload['reason']=='controller_cancel':
            target=active/'cancel.json';message.pop('reason');message['cancel']=True
        else:raise ValueError('Learner completion is observed, never commanded')
        publish(target,message);return dict(published=True,observed_unix=time.time())
    raise ValueError('Unknown fixed D54 control operation')


def program():
    return Path(__file__).read_text()+'''\nimport sys
raw=sys.stdin.buffer.read(LIMIT+1)
if len(raw)>LIMIT:raise ValueError('D54 control envelope exceeds protection')
print(json.dumps(dispatch(sys.argv[1],sys.argv[2],sys.argv[3],json.loads(raw))))
'''
