"""Trusted host-side D4.3 projection switch; never executed by a candidate."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import uuid


def plain(path):
    path=Path(path)
    if any(p.is_symlink() for p in (path,*path.parents)):
        raise ValueError('Linked D4.3 host staging path')
    return path


def write(path,value):
    plain(path)
    temporary=path.with_name('.'+path.name+'.'+uuid.uuid4().hex)
    with temporary.open('x') as stream:json.dump(value,stream,sort_keys=True)
    temporary.chmod(0o444);temporary.replace(path)


def inventory(root,expected):
    root=plain(root)
    if not root.is_dir():raise ValueError('Missing D4.3 stage tree')
    actual={}
    for p in root.rglob('*'):
        if p.is_symlink():raise ValueError('Linked D4.3 input')
        if p.is_dir():continue
        if not p.is_file() or p.stat().st_nlink!=1 or p.stat().st_mode&0o222:
            raise ValueError('D4.3 inputs must be independent readonly regular files')
        h=hashlib.sha256()
        with p.open('rb') as stream:
            for chunk in iter(lambda:stream.read(1024**2),b''):h.update(chunk)
        actual[p.relative_to(root).as_posix()]=h.hexdigest()
    if actual!=expected:raise ValueError('D4.3 staged input inventory changed')
    return hashlib.sha256(json.dumps(actual,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def pending(base):
    base=plain(base);marker=plain(base/'harbor-stage-mounts.json')
    value=json.loads(marker.read_bytes())
    if value.get('schema')!='harbor-workspace-stage-v1' or value.get('state')!='ready' or not value.get('trees'):
        raise ValueError('D4.3 initial readonly projection must be ready before hidden staging')
    write(marker,dict(schema='harbor-workspace-stage-v1',state='pending',trees={}))
    return dict(state='pending',candidate_activity_forbidden=True)


def install(base,runtime,config):
    base=plain(base);runtime=plain(runtime)
    cases=config.get('cases',[])
    if (config.get('schema')!='harbor-d43-projection-v1' or len(cases)!=12 or len(set(cases))!=12
            or any(not isinstance(c,str) or not re.fullmatch('[A-Za-z0-9_-]+',c) for c in cases)
            or set(config.get('stage_files',{}))!=set(cases)):
        raise ValueError('Exact ordered twelve-case projection required')
    state=base/'d43-batch.json'
    if state.exists():raise ValueError('D4.3 batch staging cannot restart')
    visible=plain(base/'work/harbor-stage-inputs/stage')
    hidden=plain(base/'d43-case-inputs')
    incoming=plain(base/'work/harbor-d43-incoming')
    if incoming.exists():
        marker=json.loads(plain(base/'harbor-stage-mounts.json').read_bytes())
        if marker!=dict(schema='harbor-workspace-stage-v1',state='pending',trees={}):
            raise ValueError('D4.3 future staging must prohibit candidate readiness')
        if {p.name for p in incoming.iterdir()}!=set(cases[1:]):raise ValueError('D4.3 incoming case inventory changed')
        for case in cases[1:]:
            inventory(incoming/case/'stage',config['stage_files'][case])
            if (hidden/case).exists():raise ValueError('D4.3 hidden case already exists')
            if {p.name for p in (incoming/case).iterdir()}!={'stage'}:raise ValueError('Extra D4.3 incoming case data')
        hidden.mkdir(parents=True,exist_ok=True)
        for case in cases[1:]:(incoming/case).rename(hidden/case)
        incoming.rmdir()
    target=hidden/cases[0]/'stage';target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():raise ValueError('First D4.3 hidden stage already exists')
    inventory(visible,config['stage_files'][cases[0]])
    visible.rename(target)
    if {p.name for p in hidden.iterdir()}!=set(cases):raise ValueError('D4.3 hidden case inventory changed')
    for case in cases:inventory(hidden/case/'stage',config['stage_files'][case])
    alias=runtime/'submission'
    if alias.is_symlink():
        # The existing pinned C2 simulation bootstrap installs this exact alias.
        if os.readlink(alias)!='/stage/submission':
            raise ValueError('Unreviewed existing submission alias')
    else:
        if alias.exists():alias.rmdir()
        alias.symlink_to('/stage/submission',target_is_directory=True)
    write(base/'harbor-stage-mounts.json',dict(schema='harbor-workspace-stage-v1',state='pending',trees={}))
    write(state,dict(config,index=-1))
    return dict(staged_cases=cases,hidden_root_outside_work=True,submission_alias='/stage/submission')


def activate(base,case):
    base=plain(base);state_path=base/'d43-batch.json'
    state=json.loads(plain(state_path).read_bytes());index=state['index']+1
    if index>=len(state['cases']) or state['cases'][index]!=case:
        raise ValueError('D4.3 case order/retry rejected')
    current=plain(base/'work/harbor-stage-inputs/stage')
    if state['index']>=0:
        inventory(current,state['stage_files'][state['cases'][state['index']]])
        shutil.rmtree(current)
    elif current.exists():raise ValueError('Unexpected active initial D4.3 stage')
    # The old candidate may have left an invalid file, directory or symlink.
    # Remove only this declared output name without following a symlink.
    previous=base/'work/prediction.npz'
    if previous.is_symlink() or previous.is_file():previous.unlink()
    elif previous.exists():shutil.rmtree(previous)
    source=plain(base/'d43-case-inputs'/case/'stage')
    sha=inventory(source,state['stage_files'][case]);source.rename(current)
    write(base/'harbor-stage-mounts.json',dict(schema='harbor-workspace-stage-v1',state='ready',trees={'stage':sha}))
    state['index']=index;write(state_path,state)
    return dict(case_id=case,index=index,stage_inventory_sha256=sha,future_inputs_outside_work=True,
                readonly_stage_and_work_alias=True,submission_alias='/stage/submission')


def main():
    action=sys.argv[1]
    if action=='pending':value=pending(Path('/workspace/session'))
    elif action=='install':value=install(Path('/workspace/session'),Path('/runtime'),json.loads(sys.argv[2]))
    elif action=='activate':value=activate(Path('/workspace/session'),sys.argv[2])
    else:raise ValueError('Unknown D4.3 trusted operation')
    print(json.dumps(value,sort_keys=True))


if __name__=='__main__':main()
