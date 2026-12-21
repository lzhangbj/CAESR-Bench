"""Fixed support-only scorer control; not an agent tool or allocation gate.

Only a source-pinned owner program and current public projection may launch.
No executable/path/environment is selected by a facade or candidate. The
controller must authenticate both scorer and role-writer stops before feedback.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import time
from . import d54_native_control as control,d54_development_scoring_owner as owner

LIMIT=2*1024**2


def paths(nonce):
    if type(nonce) is not str or len(nonce)!=32 or any(c not in '0123456789abcdef' for c in nonce):
        raise ValueError('Exact D54 scorer nonce required')
    root=control.plain('/workspace/control')
    return root/('scorer-launch-'+nonce),root/('scorer-owner-'+nonce),root/('scorer-'+nonce)


def alive(identity):
    if type(identity) is not dict or set(identity)!={'pid','start'} or type(identity['pid']) is not int or type(identity['start']) is not int:
        raise ValueError('Exact D54 owned process identity required')
    try:
        row=Path('/proc/'+str(identity['pid'])+'/stat').read_text().rpartition(')')[2].split()
        return int(row[19])==identity['start'] and row[0] not in ('Z','X')
    except FileNotFoundError:return False


def _request(launch,nonce):
    value=control.read(launch/'request.json')
    if value.get('request_nonce')!=nonce:raise ValueError('D54 scorer request nonce changed')
    return value


def _history_receipt(path):
    # Whole original work may carry4MiB metadata. This exact new receipt does
    # not widen the1MiB native control protocol or the2MiB scorer messages.
    path=control.plain(path);fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        before=os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_size>4*1024**2+65536:
            raise ValueError('D54 whole-history receipt exceeds its declared metadata protection')
        with os.fdopen(fd,'rb',closefd=False) as source:raw=source.read(4*1024**2+65537)
        after=os.fstat(fd)
        fields=lambda r:(r.st_dev,r.st_ino,r.st_size,r.st_mtime_ns,r.st_ctime_ns,r.st_mode,r.st_nlink)
        if len(raw)!=before.st_size or fields(before)!=fields(after) or fields(after)!=fields(path.lstat()):
            raise ValueError('D54 published history changed while loading its receipt')
    finally:os.close(fd)
    def unique(rows):
        result={}
        for name,value in rows:
            if name in result:raise ValueError('Repeated D54 history identity field')
            result[name]=value
        return result
    return json.loads(raw,object_pairs_hook=unique,parse_constant=lambda x:(_ for _ in ()).throw(ValueError(x)))


def dispatch(action,nonce,payload):
    launch,owned,scorer=paths(nonce)
    if action=='launch':
        if type(payload) is not dict or set(payload)!={'request','owner_source'}:
            raise ValueError('Exact D54 scorer launch required')
        value=payload['request'];source=payload['owner_source']
        if (type(source) is not str or hashlib.sha256(source.encode()).hexdigest()!=OWNER_SHA
                or type(value) is not dict or value.get('request_nonce')!=nonce
                or value.get('schema') not in ('harbor-d54-development-scoring-worker-v1','harbor-d54-remote-development-scoring-worker-v2')
                or value.get('payload_sources_sha256')!=PAYLOAD_SHA
                or type(value.get('remaining_seconds')) not in (int,float)
                or not 0<value['remaining_seconds']<=3600
                or type(value.get('expires_at_unix')) not in (int,float)
                or not time.time()<value['expires_at_unix']<=time.time()+3600):
            raise ValueError('D54 scorer source/request/original clock differs')
        if value['schema']=='harbor-d54-remote-development-scoring-worker-v2':
            # Same support host clock and process birth. The fixed owner/worker
            # recheck the complete exact request and this identity before science.
            facade=value.get('facade_nonce');process=value.get('facade_worker_process')
            if type(facade) is not str or len(facade)!=32 or any(c not in '0123456789abcdef' for c in facade):
                raise ValueError('D54 remote scorer facade nonce differs')
            directory=control.plain('/workspace/control/facade-'+facade)
            claim=control.read(directory/'claim.json')
            if (control.sha(claim)!=value.get('facade_claim_sha256') or claim.get('worker_process')!=process
                    or claim.get('owner_scope',{}).get('lease_id')!=value['lease_id'] or not alive(process)
                    or (directory/'closed.json').exists() or type(value.get('session_deadline_monotonic')) not in (int,float)
                    or not time.monotonic()<value['session_deadline_monotonic']<=time.monotonic()+3600):
                raise ValueError('D54 remote scorer facade is closed or foreign')
        if launch.exists() or owned.exists() or scorer.exists():raise ValueError('D54 scorer launch cannot replay')
        launch.mkdir();control.publish(launch/'request.json',value)
        program=launch/'owner.py'
        with program.open('x') as stream:stream.write(source)
        if hashlib.sha256(program.read_bytes()).hexdigest()!=OWNER_SHA:raise ValueError('D54 owner source changed')
        argv,env=control.command('support');argv=argv[:argv.index('-m')]+[str(program),str(launch/'request.json'),control.sha(value)]
        with (launch/'owner.log').open('xb') as log:
            child=subprocess.Popen(argv,env=env,cwd=launch,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                close_fds=True,start_new_session=True)
        identity=dict(pid=child.pid,start=control.process_start(child.pid))
        if identity['start'] is None:raise RuntimeError('D54 scorer owner identity unknown; independent cleanup required')
        receipt=dict(schema='harbor-d54-scoring-owner-launch-v1',request_sha256=control.sha(value),owner_process=identity,
            owner_source_sha256=OWNER_SHA,payload_sources_sha256=PAYLOAD_SHA)
        control.publish(launch/'launched.json',receipt);return receipt
    value=_request(launch,nonce);receipt=control.read(launch/'launched.json')
    if receipt.get('request_sha256')!=control.sha(value):raise ValueError('D54 scorer launch identity changed')
    if action=='observe':
        if payload is not None:raise ValueError('D54 scorer observation accepts no extra authority')
        result=dict(launch=receipt,owner_running=alive(receipt['owner_process']),observed_unix=time.time())
        for root,names,prefix in ((owned,('child','finished'),'owner_'),(scorer,('ready','finished','failed'),'scorer_')):
            for name in names:
                path=root/(name+'.json')
                if path.exists():result[prefix+name]=control.read(path)
        child=result.get('owner_child')
        if child is not None:result['scorer_running']=alive(dict(pid=child['pid'],start=child['start']))
        return result
    if action=='cancel':
        if payload!={'request_sha256':control.sha(value)}:raise ValueError('D54 scorer cancellation differs')
        # The owner may still be starting; do not fabricate its one-use directory.
        control.publish(launch/'cancel.json',payload)
        if owned.exists() and not (owned/'cancel.json').exists():control.publish(owned/'cancel.json',payload)
        return dict(cancel_requested=True,process_stop_confirmed=False)
    if action=='resume_local':
        # Exact remote facade history, never an agent-selected input path. The
        # request SHA was frozen before activity by the owned scorer launch.
        if (value.get('schema')!='harbor-d54-remote-development-scoring-worker-v2'
                or type(payload) is not dict or set(payload)!={'resume','facade_request'}):
            raise ValueError('Exact remote D54 local history continuation required')
        request=payload['facade_request'];resume=payload['resume']
        if (type(request) is not dict or set(request)!={'kind','nonce','context_sha256','tool_sequence','run_sequence',
                    'case_id','path','development_deadline','rollout_limit_seconds'}
                or control.sha(request)!=value['facade_request_sha256'] or request['kind']!='run_development'
                or request['nonce']!=nonce
                or request['case_id']!=value['projection']['case_id'] or type(request['run_sequence']) is not int
                or request['run_sequence']<=0 or request['path']!='/workspace/development/work/run_'+format(request['run_sequence'],'03d')
                or request['development_deadline']!=value['session_deadline_monotonic']
                or time.monotonic()>=value['session_deadline_monotonic']):
            raise ValueError('D54 local scorer history belongs to another original run')
        published=_history_receipt(Path(request['path'])/'history-published.json')
        if (published.get('facade_request_sha256')!=control.sha(request)
                or published.get('pair_sha256')!=control.sha(resume.get('pair'))
                or published.get('process_writers_stopped') is not True):
            raise ValueError('D54 local scorer history lacks the same authenticated stopped pair')
        prediction=None
        if resume.get('execution',{}).get('status')=='valid':
            path=control.plain(Path(request['path'])/'work/prediction.npz');fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
            try:
                before=os.fstat(fd)
                if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_size>1024**2:
                    raise ValueError('D54 local stopped prediction is not an original bounded regular file')
                with os.fdopen(fd,'rb',closefd=False) as source:raw=source.read(1024**2+1)
                after=os.fstat(fd)
                fields=lambda r:(r.st_dev,r.st_ino,r.st_size,r.st_mtime_ns,r.st_ctime_ns,r.st_mode,r.st_nlink)
                bound=published.get('inventory',{}).get('files',{}).get('prediction.npz',{})
                if (fields(before)!=fields(after) or fields(after)!=fields(path.lstat()) or len(raw)!=before.st_size
                        or hashlib.sha256(raw).hexdigest()!=bound.get('sha256') or len(raw)!=bound.get('bytes')):
                    raise ValueError('D54 local prediction changed after whole-history publication')
            finally:os.close(fd)
            prediction=base64.b64encode(raw).decode()
        payload=dict(resume=resume,prediction_base64=prediction)
        action='resume'
    if action=='resume':
        if type(payload) is not dict or set(payload)!={'resume','prediction_base64'}:
            raise ValueError('Exact D54 scorer resume envelope required')
        resume=payload['resume']
        if (type(resume) is not dict or resume.get('request_sha256')!=control.sha(value)
                or resume.get('schema')!='harbor-d54-development-scoring-resume-v1'
                or time.time()>=value['expires_at_unix'] or (launch/'cancel.json').exists()
                or not alive(receipt['owner_process'])):
            raise ValueError('D54 scorer cannot resume a cancelled/expired/foreign request')
        ready=control.read(scorer/'ready.json');child=control.read(owned/'child.json')
        if (ready.get('request_sha256')!=control.sha(value)
                or ready.get('worker_process')!={'pid':child['pid'],'start':child['start']}
                or not alive(ready['worker_process'])):raise ValueError('D54 suspended scorer process changed')
        prediction=payload['prediction_base64'];work=control.plain(scorer/'work')
        if prediction is not None:
            if type(prediction) is not str or len(prediction)>((1024**2+2)//3)*4:raise ValueError('D54 sealed prediction exceeds original1MiB')
            raw=base64.b64decode(prediction,validate=True)
            validation=resume.get('receipts',{}).get('validation',{})
            if len(raw)>1024**2 or hashlib.sha256(raw).hexdigest()!=validation.get('prediction_sha256'):
                raise ValueError('D54 stopped prediction differs from original validation')
            work.mkdir(exist_ok=True)
            with (work/'prediction.npz').open('xb') as stream:stream.write(raw)
        elif (work/'prediction.npz').exists():raise ValueError('D54 failed result cannot reuse a prediction')
        control.publish(scorer/'resume.json',resume)
        return dict(published=True,feedback_authorized=False)
    raise ValueError('Unknown fixed D54 scorer control operation')


def program():
    source=Path(__file__).read_text();line='from . import d54_native_control as control,d54_development_scoring_owner as owner\n'
    if source.count(line)!=1:raise ValueError('D54 scorer control import preimage changed')
    source=source.replace(line,'').split('\nOWNER_SHA=hashlib.sha256(owner.program().encode()).hexdigest()')[0]
    return ('import types\ncontrol=types.ModuleType("_d54_scorer_control_base")\nexec('+repr(Path(control.__file__).read_text())+',control.__dict__)\n'
        +'OWNER_SHA='+repr(hashlib.sha256(owner.program().encode()).hexdigest())+'\nPAYLOAD_SHA='+repr(owner.worker.payload_identity())+'\n'+source+'''
import sys
raw=sys.stdin.buffer.read(LIMIT+1)
if len(raw)>LIMIT:raise ValueError('D54 scorer control envelope exceeds protection')
print(json.dumps(dispatch(sys.argv[1],sys.argv[2],json.loads(raw))))
''')


OWNER_SHA=hashlib.sha256(owner.program().encode()).hexdigest()
PAYLOAD_SHA=owner.worker.payload_identity()
