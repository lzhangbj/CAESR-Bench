"""Trusted support-role original scorer, suspended on one authenticated rollout.

The owner must separately observe this PID/start exit before another case. A
finished record deliberately does not claim its own process has already exited.
This worker never starts runsc/service/learner, and never runs on the controller.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import time
from . import d54_development_science as science
from .d54_native_pair import D54PreparedPair
from .d54_native_support import _tree,process_start
from .schema import ContractError,FileIdentity,canonical_bytes,digest

SCHEMA='harbor-d54-development-scoring-worker-v1'
REMOTE_SCHEMA='harbor-d54-remote-development-scoring-worker-v2'
LIMIT=2*1024**2


def _plain(path):
    path=Path(path)
    if not path.is_absolute() or path==Path('/') or path.resolve()!=path or any(p.is_symlink() for p in (path,*path.parents)):
        raise ContractError('D54 scorer requires canonical private role paths')
    return path


def _read(path):
    path=_plain(path)
    if path.stat().st_size>LIMIT:raise ContractError('D54 scorer protocol envelope exceeds explicit protection')
    def pairs(rows):
        result={}
        for key,value in rows:
            if key in result:raise ContractError('Duplicate D54 scorer protocol key')
            result[key]=value
        return result
    return json.loads(path.read_bytes(),object_pairs_hook=pairs)


def _publish(path,value):
    raw=canonical_bytes(value)
    if len(raw)>LIMIT:raise ContractError('D54 scorer protocol output exceeds explicit protection')
    path=_plain(path);temporary=path.with_name('.'+path.name+'.tmp')
    with temporary.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
    try:os.link(temporary,path)
    finally:temporary.unlink()


def validate_request(value):
    keys={'schema','lease_id','request_nonce','facade_request_sha256','projection','projection_sha256',
        'remaining_seconds','expires_at_unix','payload_sources_sha256'}
    remote=type(value) is dict and value.get('schema')==REMOTE_SCHEMA
    if remote:keys|={'facade_nonce','facade_claim_sha256','facade_worker_process','session_deadline_monotonic','remote_projection_witness_sha256'}
    if type(value) is not dict or set(value)!=keys or value['schema'] not in (SCHEMA,REMOTE_SCHEMA):
        raise ContractError('Exact D54 development scorer request required')
    for key in ('remaining_seconds','expires_at_unix'):
        if type(value[key]) not in (int,float) or not math.isfinite(value[key]) or value[key]<=0:
            raise ContractError('D54 scorer needs the same finite original session')
    if value['remaining_seconds']>3600 or type(value['lease_id']) is not str or not value['lease_id']:
        raise ContractError('D54 scorer cannot renew the original development session')
    projection=value['projection']
    if (type(projection) is not dict or projection.get('schema')!='harbor-d54-development-case-projection-v1'
            or digest(projection)!=value['projection_sha256'] or projection.get('request_nonce')!=value['request_nonce']
            or projection.get('facade_request_sha256')!=value['facade_request_sha256']
            or projection.get('is_accepted_artifact') is not False
            or type(value['request_nonce']) is not str or len(value['request_nonce'])!=32
            or any(c not in '0123456789abcdef' for c in value['request_nonce'])):
        raise ContractError('D54 scorer escaped its current public projection')
    if remote:
        process=value['facade_worker_process']
        if (type(process) is not dict or set(process)!={'pid','start'}
                or any(type(n) is not int or n<=0 for n in process.values())
                or type(value['session_deadline_monotonic']) not in (int,float)
                or not math.isfinite(value['session_deadline_monotonic']) or value['session_deadline_monotonic']<=0):
            raise ContractError('D54 scorer lacks its same support-process clock and facade identity')
        for key,size in (('facade_nonce',32),('facade_claim_sha256',64),('remote_projection_witness_sha256',64)):
            item=value[key]
            if type(item) is not str or len(item)!=size or any(c not in '0123456789abcdef' for c in item):
                raise ContractError('D54 remote scorer facade/witness identity malformed')
    return value


def remote_facade_alive(value):
    """Same support host PID namespace; not a controller clock comparison."""
    if value.get('schema')!=REMOTE_SCHEMA:return True
    directory=Path('/workspace/control')/('facade-'+value['facade_nonce'])
    if (directory/'closed.json').exists():return False
    claim=_read(directory/'claim.json')
    if (digest(claim)!=value['facade_claim_sha256'] or claim.get('worker_process')!=value['facade_worker_process']
            or claim.get('owner_scope',{}).get('lease_id')!=value['lease_id']
            or claim.get('context_sha256')!=value['projection']['context_sha256']):
        raise ContractError('D54 original scorer facade launch changed')
    process=value['facade_worker_process']
    try:
        stat=Path('/proc/'+str(process['pid'])+'/stat').read_text().rpartition(')')[2].split()
        return int(stat[19])==process['start'] and stat[0] not in ('Z','X')
    except FileNotFoundError:return False


def authenticate_resume(value,resume,*,prediction):
    if type(resume) is not dict or set(resume)!={'schema','request_sha256','pair','issued','receipts','execution'}:
        raise ContractError('Exact same-pair D54 scorer continuation required')
    if resume['schema']!='harbor-d54-development-scoring-resume-v1' or resume['request_sha256']!=digest(value):
        raise ContractError('D54 scorer continuation belongs to another suspended call')
    pair=object.__new__(D54PreparedPair);pair._json=canonical_bytes(resume['pair']).decode();pair._issued=canonical_bytes(resume['issued']).decode()
    data=pair.data
    remote=value['schema']==REMOTE_SCHEMA
    expected_pair='harbor-d54-remote-development-prepared-pair-v2' if remote else 'harbor-d54-development-prepared-pair-v1'
    if (data.get('schema')!=expected_pair or data.get('lease_id')!=value['lease_id']
            or data.get('projection')!=value['projection'] or data.get('facade_request_nonce')!=value['request_nonce']):
        raise ContractError('D54 scorer received a foreign execution pair')
    if remote and (data.get('facade_claim_sha256')!=value['facade_claim_sha256']
            or data.get('remote_projection_witness_sha256')!=value['remote_projection_witness_sha256']
            or data.get('facade_remote_deadline_monotonic')!=value['session_deadline_monotonic']
            or data.get('clock_domains_shared') is not False or data.get('learner_log_mode')!='owned_regular_file'):
        raise ContractError('D54 remote scorer pair changed facade or original logical session')
    result=pair.stopped(**resume['receipts']);record=resume['execution']
    if (type(record) is not dict or record.get('status')!=result['status'] or record.get('case')!=value['projection']['case_id']
            or record.get('cleanup') is not True or record.get('model_calls')!=0):
        raise ContractError('D54 original execution record differs from authenticated dual stop')
    if result['status']=='valid':
        sha=resume['receipts']['validation']['prediction_sha256'];path=_plain(prediction)
        if path.stat().st_size>1024**2 or path.stat().st_nlink!=1:raise ContractError('D54 original stopped prediction bound changed')
        FileIdentity(path.name,sha).verify(path.parent)
    elif Path(prediction).exists():raise ContractError('Failed D54 rollout cannot carry a normal prediction')
    return record


def run(value):
    value=validate_request(value)
    if os.getuid()!=1000 or os.getgid()!=1000:raise ContractError('D54 scorer must run inside the nonroot support role')
    root=_plain('/workspace/case');directory=_plain('/workspace/control/scorer-'+value['request_nonce'])
    if directory.exists():raise ContractError('D54 scorer worker scope is one-use')
    directory.mkdir();started=time.monotonic();end=min(started+value['remaining_seconds'],started+value['expires_at_unix']-time.time())
    if value['schema']==REMOTE_SCHEMA:end=min(end,value['session_deadline_monotonic'])
    process=dict(pid=os.getpid(),start=process_start(os.getpid()))
    if process['start'] is None:raise ContractError('D54 scorer process identity unavailable')
    common=dict(schema=SCHEMA,request_sha256=digest(value),worker_process=process,lease_id=value['lease_id'],
        request_nonce=value['request_nonce'],projection_sha256=value['projection_sha256'])
    cancelled=[False]
    previous={sig:signal.getsignal(sig) for sig in (signal.SIGTERM,signal.SIGINT)}
    def cancel(*_):cancelled[0]=True
    for sig in previous:signal.signal(sig,cancel)
    def check():
        if cancelled[0]:raise ContractError('D54 scorer cancelled; no feedback may resume')
        if not remote_facade_alive(value):raise ContractError('D54 original facade process ended; no scorer continuation')
        if time.monotonic()>=end:raise TimeoutError('Original D54 development session expired during scoring')
    try:
        check();files={r['path']:r['sha256'] for r in value['projection']['support_files']};_tree(root,files);check()
        numpy=science.verify_scientific_dependencies('/runtime/dependencies');check()
        with numpy.load(root/'private/scoring/reference.npz',allow_pickle=False) as archive:truth=dict(archive)
        with numpy.load(root/'private/scoring/atlas.npz',allow_pickle=False) as archive:atlas=dict(archive)
        config=json.loads((root/'private/scoring/config.json').read_bytes());check()
        with science.original_science(root/'code',files['code/'+science.METRIC],files['code/'+science.TAIL_METRIC]) as modules:
            def bridge():
                check();_publish(directory/'ready.json',dict(common,original_scorer_constructed=True,
                    original_reference_validated=True,service_started=False,learner_started=False,activity_clock_issued=False,
                    original_session_deadline_monotonic=end,fresh_verified_files=len(files)))
                while True:
                    check()
                    if (directory/'cancel.json').exists():raise ContractError('D54 original scorer owner cancelled')
                    path=directory/'resume.json'
                    if path.exists():
                        record=authenticate_resume(value,_read(path),prediction=directory/'work/prediction.npz');check();return record
                    time.sleep(min(.05,end-time.monotonic()))
            result=science.invoke_original_scoring(modules['pilot'],root='/inputs',model=root/'private/model/scene.xml',
                solution='/submission',case=value['projection']['case_id'],out=directory,truth=truth,atlas=atlas,config=config,bridge=bridge)
            check();_tree(root,files);check()
            _publish(directory/'finished.json',dict(common,result=result,finished_monotonic=time.monotonic(),
                process_exit_confirmed=False,resource_release_confirmed=False,qualification_passed=False))
        return result
    except BaseException as exc:
        _publish(directory/'failed.json',dict(common,error_type=type(exc).__name__,error=str(exc),
            process_exit_confirmed=False,resource_release_confirmed=False))
        raise
    finally:
        for sig,handler in previous.items():signal.signal(sig,handler)


def program():
    """Embed only the two fixed controller sources; use declared base helpers."""
    source=Path(__file__).read_text();line='from . import d54_development_science as science\n'
    if source.count(line)!=1:raise ContractError('D54 scorer worker source preimage changed')
    source=source.replace(line,'').replace('from .','from caesrbench.harbor.')
    sources=payload_sources();prefix='import types,sys\n'
    for name in ('d54_development_worker','d54_native_lifecycle','d54_native_pair','d54_development_science'):
        full='caesrbench.harbor.'+name
        prefix+=('if '+repr(full)+' in sys.modules:raise RuntimeError("D54 scorer payload namespace collision")\n'
            '_module=types.ModuleType('+repr(full)+');_module.__package__="caesrbench.harbor"\n'
            'sys.modules['+repr(full)+']=_module\nexec('+repr(sources[name])+',_module.__dict__)\n')
    return (prefix+'science=sys.modules["caesrbench.harbor.d54_development_science"]\n'+source+
        '\nimport sys\nvalue=_read(sys.argv[1])\n'
        'if digest(value)!=sys.argv[2] or value["payload_sources_sha256"]!='+repr(payload_identity())+':raise ContractError("D54 scorer request/source changed")\nrun(value)\n')


def payload_sources():
    return {name:Path(__file__).with_name(name+'.py').read_text() for name in
        ('d54_development_worker','d54_native_lifecycle','d54_native_pair','d54_development_science','d54_development_scoring_worker')}


def payload_identity():return digest({name:hashlib.sha256(raw.encode()).hexdigest() for name,raw in payload_sources().items()})
