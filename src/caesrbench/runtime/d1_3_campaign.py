"""Freeze and check a D1.3 campaign; launch requires an explicit --execute."""
import argparse
import asyncio
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

from .d1_3_official import MODELS, require_qualification, write_json
from .d1_profiles import profile_id
from .d1_stages import validate_installed_interface


def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024**2),b''):h.update(chunk)
    return h.hexdigest()


def source_inventory(root):
    return {p.relative_to(root).as_posix():digest(p) for p in sorted(Path(root).rglob('*'))
            if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc'}


def prepare(case,output,*,models=None,repeats=1):
    case,output=Path(case).resolve(),Path(output).resolve()
    qualified=require_qualification(case)
    validate_installed_interface(case/'public','D1.3')
    models=list(MODELS) if models is None else list(models)
    if not models or len(set(models))!=len(models) or any(m not in MODELS for m in models):
        raise ValueError('Unique supported models required')
    if type(repeats) is not int or not 1<=repeats<=10:raise ValueError('Invalid repeats')
    output.mkdir(parents=True,exist_ok=False);output.chmod(0o700)
    package=Path(__file__).resolve().parents[1]
    shutil.copytree(package,output/'src/caesrbench',ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    shutil.copytree(case,output/'case')
    from caesrbench.tasks.d1_common.perceptual import DEFAULT_WEIGHTS,load_weights
    load_weights(str(DEFAULT_WEIGHTS.resolve()))
    weight_path=output/DEFAULT_WEIGHTS
    weight_path.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(DEFAULT_WEIGHTS,weight_path)
    manifest=dict(version='d1.3-direct-blend-campaign-v1',task_id='D1.3',
        profile=profile_id('D1.3'),created_at=datetime.now(timezone.utc).isoformat(),
        official_run=False,launch_authorized=False,models={m:MODELS[m] for m in models},
        repeats=repeats,effort='high',development_seconds=6000,build_seconds=300,judge_seconds=2400,
        setup_seconds=2100,queue_seconds=86400,parallel_sessions=2,
        qualification=qualified,qualification_sha256=digest(output/'case/private/launch_qualification.json'),
        judge_dependencies={str(DEFAULT_WEIGHTS):digest(weight_path)},
        controller_files=source_inventory(output/'src'),
        retry_policy='No automatic retries. Preserve infrastructure failures unscored for diagnosis. Never retry to improve a score; accepted artifacts remain immutable.',
        failure_policy='Established invalid/missing submissions receive zero; provider, infrastructure, incomplete measurement, and cleanup failures are unscored.',
        result_policy='Report every registered run; no best-of selection. One scene supports descriptive comparisons only.',
        credential_policy='Controller-only existing credentials; never copied into snapshot, archive, public data or pods.')
    write_json(output/'campaign.json',manifest)
    (output/'campaign.sha256').write_text(digest(output/'campaign.json')+'\n')
    return manifest


def check(root):
    root=Path(root).resolve();manifest=json.loads((root/'campaign.json').read_text())
    if digest(root/'campaign.json')!=(root/'campaign.sha256').read_text().strip():
        raise ValueError('Campaign manifest changed')
    if manifest['version']!='d1.3-direct-blend-campaign-v1':raise ValueError('Wrong campaign version')
    if source_inventory(root/'src')!=manifest['controller_files']:raise ValueError('Frozen controller changed')
    for name,expected in manifest['judge_dependencies'].items():
        path=Path(name)
        if path.is_absolute() or '..' in path.parts or digest(root/path)!=expected:
            raise ValueError('Frozen judge dependency changed')
    # Checks run from the frozen controller; reject accidental use of mutable worktree code.
    if not Path(__file__).resolve().is_relative_to(root/'src'):
        raise ValueError('Use this campaign frozen src as PYTHONPATH')
    q=require_qualification(root/'case',manifest['qualification'])
    if digest(root/'case/private/launch_qualification.json')!=manifest['qualification_sha256']:
        raise ValueError('Qualification receipt changed')
    validate_installed_interface(root/'case/public','D1.3')
    if (manifest['models']!={m:MODELS[m] for m in manifest['models']}
            or manifest['effort']!='high' or manifest['development_seconds']!=6000
            or manifest['build_seconds']!=300 or manifest['judge_seconds']!=2400
            or type(manifest['repeats']) is not int or not 1<=manifest['repeats']<=10):
        raise ValueError('Campaign settings differ from supported policy')
    return dict(ready=True,official_run=False,models=len(manifest['models']),
                repeats=manifest['repeats'],qualification=q)


async def launch(root,api_key_file):
    root=Path(root).resolve();check(root)
    config=json.loads((root/'campaign.json').read_text())
    # Exclusive creation prevents accidental duplicate campaign launches.
    with (root/'launch.json').open('x') as f:
        json.dump(dict(authorized_by_explicit_execute=True,started_at=datetime.now(timezone.utc).isoformat()),f)
    (root/'logs').mkdir(exist_ok=True)
    semaphore=asyncio.Semaphore(config['parallel_sessions'])
    async def one(model,repeat):
        async with semaphore:
            check(root)
            output=root/'runs'/model/f'repeat-{repeat:02d}'
            argv=[sys.executable,'-B','-m','caesrbench.runtime.d1_3_official','--execute',
                  '--case',str(root/'case'),'--output',str(output),'--model',model,
                  '--effort',config['effort'],'--api-key-file',str(Path(api_key_file).resolve()),
                  '--queue-seconds',str(config['queue_seconds']),'--setup-seconds',str(config['setup_seconds'])]
            if config['models'][model]=='fireworks':argv+=['--stream-provider']
            env=dict(os.environ,PYTHONPATH=str(root/'src'),PYTHONDONTWRITEBYTECODE='1',PYTHONUNBUFFERED='1')
            log=root/'logs'/f'{model}-{repeat:02d}.log'
            with log.open('xb') as f:
                child=await asyncio.create_subprocess_exec(*argv,cwd=root,env=env,stdout=f,stderr=asyncio.subprocess.STDOUT)
                code=await child.wait()
            row=dict(model=model,repeat=repeat,exit_code=code,output=str(output),log=str(log))
            with (root/'completed.jsonl').open('a') as f:f.write(json.dumps(row)+'\n')
            return row
    rows=await asyncio.gather(*(one(m,r) for m in config['models'] for r in range(1,config['repeats']+1)))
    write_json(root/'completion.json',dict(runs=rows,all_completed=all(r['exit_code']==0 for r in rows)))
    return 0 if all(r['exit_code']==0 for r in rows) else 2


def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('prepare');p.add_argument('--case',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--models',nargs='+',choices=tuple(MODELS));p.add_argument('--repeats',type=int,default=1)
    p=sub.add_parser('check');p.add_argument('--root',type=Path,required=True)
    p=sub.add_parser('launch');p.add_argument('--root',type=Path,required=True);p.add_argument('--execute',action='store_true')
    p.add_argument('--api-key-file',type=Path,default=Path('api_key.yaml'))
    args=parser.parse_args()
    if args.command=='prepare':
        result=prepare(args.case,args.output,models=args.models,repeats=args.repeats)
        print(json.dumps(dict(prepared=True,official_run=False,models=list(result['models']),repeats=result['repeats'])))
    elif args.command=='check':print(json.dumps(check(args.root)))
    else:
        if not args.execute:parser.error('Explicit --execute required to launch official evaluations')
        return asyncio.run(launch(args.root,args.api_key_file))
    return 0

if __name__=='__main__':raise SystemExit(main())
