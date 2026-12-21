"""Shared fixed-data validation/freezing/replay, parameterized by task adapter."""
from .artifact_identity import identity, validate as validate_identity
from .submission_limits import METADATA_BYTES, ACTION_BYTES
import hashlib
import json
from pathlib import Path
import numpy as np


class Submission:
    def __init__(self,interface):
        self.interface=interface;self.spec=interface.SPEC;self.profile=interface.PROFILE
        self.max_rows=interface.FINAL_MAX_TICKS
    def clean(self,rows):
        if not isinstance(rows,list) or not 1<=len(rows)<=self.max_rows:raise ValueError('Invalid action count')
        clean=[]
        for i,row in enumerate(rows):
            if not isinstance(row,list) or len(row)!=self.spec.action_size or any(type(x) not in (int,float) for x in row):
                raise ValueError('Expected finite numeric action row at index '+str(i))
            clean.append(self.spec.validate_action(self.spec.action_dict(row)))
        return clean
    def read(self,directory):
        directory=Path(directory)
        def read(name,limit):
            if not isinstance(name,str) or Path(name).name!=name or name.startswith('.') or '\\' in name:raise ValueError('Ordinary basename required')
            p=directory/name
            if p.is_symlink() or not p.is_file() or p.stat().st_size>limit:raise ValueError('Invalid submission file')
            return p.read_bytes()
        meta_raw=read('submission.json',METADATA_BYTES);meta=json.loads(meta_raw)
        if not isinstance(meta,dict) or meta.get('schema_version')!='c3-plan-v2' or meta.get('profile')!=self.profile:raise ValueError('Wrong schema/profile')
        name=meta.get('actions','actions.json')
        if name in ('submission.json','summary.md','freeze.json'):raise ValueError('Reserved action filename')
        raw=read(name,ACTION_BYTES);plan=json.loads(raw)
        if not isinstance(plan,dict) or type(plan.get('control_dt_s')) not in (int,float) or plan.get('control_dt_s')!=self.spec.control_dt_s or plan.get('columns')!=self.spec.action_columns:raise ValueError('Wrong action format/period/columns')
        rows=self.clean(plan.get('actions'));files={'submission.json':meta_raw,name:raw}
        if (directory/'summary.md').exists() or (directory/'summary.md').is_symlink():files['summary.md']=read('summary.md',METADATA_BYTES)
        return rows,files
    def validate(self,directory):return self.read(directory)[0]
    def freeze(self,directory,destination,*,context=None):
        rows,files=self.read(directory);dest=Path(destination);dest.mkdir(parents=True,exist_ok=False)
        for name,raw in files.items():(dest/name).write_bytes(raw)
        receipt=dict(schema_version='c3-plan-freeze-v2',profile=self.profile,rows=len(rows),files={n:hashlib.sha256(b).hexdigest() for n,b in files.items()})
        if self.read(dest)[0]!=rows:raise ValueError('Frozen data mismatch')
        receipt.update((identity(self.profile) if context is None else identity(self.profile,context=context)))
        (dest/'freeze.json').write_text(json.dumps(receipt,indent=2)+'\n');return receipt
    def replay(self,rows,*,renderer=None):
        rows=self.clean(rows);w=self.interface.World(renderer=renderer);h=hashlib.sha256();executed=0
        try:
            for row in rows:
                if w.terminated:break
                try:w.step(row)
                except Exception as exc:raise RuntimeError('Invalid simulator run; no task score') from exc
                executed+=1
                if hasattr(w,'data'):raw=np.asarray(w.data.qpos,dtype='<f8').tobytes()
                else:raw=json.dumps(w.physics.state(),sort_keys=True,allow_nan=False).encode()
                h.update(raw)
            out=w.public_result()|dict(executed_rows=executed,submitted_rows=len(rows),terminated=w.terminated,
                execution_stopped=True,can_continue=False,termination_reason=w.termination_reason or 'sequence_complete',trace_sha256=h.hexdigest())
            if hasattr(w,'data'):out['final_qpos_sha256']=hashlib.sha256(np.asarray(w.data.qpos,dtype='<f8').tobytes()).hexdigest()
            return out
        finally:w.close()
    def replay_directory(self,directory,twice=True,*,context=None):
        directory=Path(directory);rows,files=self.read(directory)
        manifest=json.loads((directory/'freeze.json').read_text())
        if manifest.get('profile')!=self.profile or manifest.get('rows')!=len(rows) or manifest.get('files')!={n:hashlib.sha256(b).hexdigest() for n,b in files.items()}:raise ValueError('Frozen integrity failure')
        (validate_identity(manifest,self.profile) if context is None else validate_identity(manifest,self.profile,context=context))
        result=self.replay(rows)
        if twice:result['replay_bit_identical']=self.replay(rows)['trace_sha256']==result['trace_sha256']
        return result
