from caesrbench.tasks.c3_common.artifact_identity import identity, validate as validate_identity
from caesrbench.tasks.c3_common.submission_limits import METADATA_BYTES
"""Stream action JSON without a file-byte quota; validate before simulation."""
import hashlib,json,shutil
from pathlib import Path
from caesrbench.tasks.c3_common.interface_spec import spec_from_dict
from caesrbench.tasks.c3_common.d9_shared import SharedSpec
from caesrbench.tasks.c3_common.current_scoring import final_action_limit

# Format checks require only the public interface, not a simulator installation.
# Keep the packaged simulator's assets/_contract.json fallback.
_contract_path = Path(__file__).with_name('contract.json')
if not _contract_path.is_file():
    _contract_path = Path(__file__).with_name('assets') / '_contract.json'
SPEC = SharedSpec(**vars(spec_from_dict(json.loads(_contract_path.read_text())['interface'])))
PROFILE = SPEC.profile
FINAL_MAX_TICKS = final_action_limit(SPEC.task_id)


def World(*args, **kwargs):
    from .interface import World as TaskWorld
    return TaskWorld(*args, **kwargs)

SCHEMA='c3-plan-v2'
MAX_ROWS=FINAL_MAX_TICKS

def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()

class Reader:
    def __init__(self,f):self.f=f;self.buf='';self.pos=0;self.eof=False;self.decoder=json.JSONDecoder(parse_constant=lambda x:(_ for _ in ()).throw(ValueError('Nonfinite number')))
    def more(self):
        if len(self.buf)-self.pos>65536:raise ValueError("JSON token exceeds bounded parser capacity")
        self.buf=self.buf[self.pos:];self.pos=0
        chunk=self.f.read(65536);self.buf+=chunk;self.eof=not chunk
    def peek(self):
        while True:
            while self.pos<len(self.buf) and self.buf[self.pos].isspace():self.pos+=1
            if self.pos<len(self.buf):return self.buf[self.pos]
            if self.eof:return ''
            self.more()
    def take(self,c):
        if self.peek()!=c:raise ValueError('Expected '+c)
        self.pos+=1
    def value(self):
        self.peek()
        while True:
            try:v,end=self.decoder.raw_decode(self.buf,self.pos)
            except json.JSONDecodeError:
                if self.eof:raise ValueError('Invalid JSON value')
                self.more();continue
            if end==len(self.buf) and not self.eof:self.more();continue
            if end<len(self.buf) and self.buf[end] not in ' \t\r\n,:]}':
                if not self.eof:self.more();continue
                raise ValueError('Invalid JSON token')
            self.pos=end;return v
    def rows(self):
        rows=[];self.take('[')
        if self.peek()==']':self.take(']');return rows
        while True:
            if len(rows)>=MAX_ROWS:raise ValueError(f'More than {MAX_ROWS} actions')
            self.take('[');row=[]
            for i in range(SPEC.action_size):
                if i:self.take(',')
                x=self.value()
                if type(x) not in (int,float):raise ValueError('Action positions must be JSON numbers')
                row.append(x)
            self.take(']');rows.append(SPEC.validate_action(SPEC.action_dict(row)))
            if self.peek()==']':self.take(']');return rows
            self.take(',')

def read_plan(path):
    result={}
    with path.open('r',encoding='utf-8') as f:
        r=Reader(f);r.take('{')
        while True:
            k=r.value()
            if not isinstance(k,str) or k not in ('control_dt_s','columns','actions','episode_id') or k in result:raise ValueError('Unknown/duplicate plan field')
            r.take(':');result[k]=r.rows() if k=='actions' else r.value()
            if r.peek()=='}':r.take('}');break
            r.take(',')
        if r.peek():raise ValueError('Trailing JSON data')
    if result.get('control_dt_s')!=SPEC.control_dt_s or result.get('columns')!=SPEC.action_columns:raise ValueError('Wrong period/columns')
    if not result.get('actions'):raise ValueError('At least one action required')
    return result['actions']

def _read(directory):
    directory=Path(directory)
    def file(name,limit=None):
        if not isinstance(name,str) or Path(name).name!=name or name.startswith('.') or '\\' in name:raise ValueError('Ordinary basename required')
        p=directory/name
        if p.is_symlink() or not p.is_file() or (limit is not None and p.stat().st_size>limit):raise ValueError('Regular file within metadata limit required')
        return p
    meta_path=file('submission.json',METADATA_BYTES);meta=json.loads(meta_path.read_text())
    if not isinstance(meta,dict) or meta.get('profile')!=PROFILE or meta.get('schema_version')!=SCHEMA:raise ValueError('Wrong profile/schema')
    name=meta.get('actions','actions.json')
    if name in ('submission.json','summary.md','freeze.json'):raise ValueError('Reserved filename')
    plan=file(name);rows=read_plan(plan);files={'submission.json':meta_path,name:plan}
    if (directory/'summary.md').exists() or (directory/'summary.md').is_symlink():files['summary.md']=file('summary.md',METADATA_BYTES)
    return rows,files

def validate(directory):return _read(directory)[0]
def freeze(directory,destination,*,context=None):
    rows,files=_read(directory);destination=Path(destination);destination.mkdir(parents=True,exist_ok=False)
    for name,path in files.items():shutil.copyfile(path,destination/name)
    # Revalidate the frozen bytes; source changes during copying cannot bypass checks.
    copied,_=_read(destination)
    if copied!=rows:raise ValueError('Submission changed during freeze')
    receipt=dict(schema_version='c3-plan-freeze-v2',profile=PROFILE,rows=len(rows),files={n:sha(destination/n) for n in files})
    receipt.update((identity(PROFILE) if context is None else identity(PROFILE,context=context)))
    (destination/'freeze.json').write_text(json.dumps(receipt,indent=2)+'\n');return receipt

def clean_rows(rows):
    if not isinstance(rows,list) or not 1<=len(rows)<=MAX_ROWS:raise ValueError('Invalid action sequence length')
    out=[]
    for row in rows:
        if not isinstance(row,list) or len(row)!=SPEC.action_size or any(type(x) not in (int,float) for x in row):raise ValueError('Expected 18 JSON numbers')
        out.append(SPEC.validate_action(SPEC.action_dict(row)))
    return out

def replay(rows, *, renderer=None):
    import mujoco
    import numpy as np

    clean = clean_rows(rows)  # Reject the entire sequence before constructing a world.
    world = World(renderer=renderer)
    digest = hashlib.sha256()
    sampled = hashlib.sha256()
    state_spec = mujoco.mjtState.mjSTATE_INTEGRATION
    state = np.zeros(mujoco.mj_stateSize(world.model, state_spec))
    executed = 0
    try:
        mujoco.mj_getState(world.model,world.task.world.d,state,state_spec)
        initial_hash=hashlib.sha256(np.asarray(state,dtype='<f8').tobytes()).hexdigest()
        for row in clean:
            if world.terminated:
                break
            world.step(row)
            executed += 1
            mujoco.mj_getState(world.model, world.task.world.d, state, state_spec)
            digest.update(np.asarray(state, dtype='<f8').tobytes())
            if executed%2==0:
                d=world.task.world.d
                sampled.update(np.asarray(np.r_[d.time,d.qpos,d.qvel,d.ctrl],dtype='<f8').tobytes())
        return world.public_result() | dict(
            executed_rows=executed, submitted_rows=len(clean), terminated=world.terminated,
            termination_reason=world.termination_reason, trace_sha256=digest.hexdigest(),
            initial_state_sha256=initial_hash,sampled_trace_sha256=sampled.hexdigest(),sample_period_s=.02,
            final_state_sha256=hashlib.sha256(np.asarray(state,dtype='<f8').tobytes()).hexdigest(),
            final_qpos_sha256=hashlib.sha256(np.asarray(world.data.qpos,dtype='<f8').tobytes()).hexdigest())
    finally:
        world.close()

def replay_directory(directory,twice=True,*,context=None):
    directory=Path(directory);rows,files=_read(directory)
    receipt=json.loads((directory/'freeze.json').read_text())
    if receipt.get('files')!={n:sha(p) for n,p in files.items()} or receipt.get('rows')!=len(rows) or receipt.get('profile')!=PROFILE:raise ValueError('Frozen integrity failure')
    (validate_identity(receipt,PROFILE) if context is None else validate_identity(receipt,PROFILE,context=context))
    first=replay(rows)
    if twice:first['replay_bit_identical']=replay(rows)['trace_sha256']==first['trace_sha256']
    return first
