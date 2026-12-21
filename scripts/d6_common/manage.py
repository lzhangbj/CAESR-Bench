"""Dispatch an explicitly selected admitted D6 release. No implicit model calls."""
import argparse,asyncio,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
from caesrbench.tasks.d6_common.evaluation import file_hash

def select(path,task,metric=False):
    from caesrbench.tasks.c2_common.release import load
    registry=load(path)[1];rows=registry.get('metric_candidates',registry['tasks']) if metric else registry['tasks']
    if isinstance(rows,list):rows={r.get('task_id',r.get('task')):r for r in rows}
    if task not in rows:raise ValueError('Task is not selected in this explicit release')
    return registry,rows[task]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['check','metric-check','run','evaluate','report']);p.add_argument('task',choices=[f'D6.{i}' for i in range(1,6)])
    p.add_argument('--release',type=Path,default=ROOT/'doc/release/task_spec/D6_CURRENT.json')
    p.add_argument('--candidate',type=Path);p.add_argument('--runtime',type=Path);p.add_argument('--controller',type=Path)
    p.add_argument('--diagnostic-seconds',type=int);p.add_argument('--provider');p.add_argument('--model');p.add_argument('--effort')
    p.add_argument('--native-report',type=Path);p.add_argument('--out','--output',dest='out',type=Path);p.add_argument('--submission',type=Path);p.add_argument('--cases',nargs='+');p.add_argument('--allow-live',action='store_true')
    a=p.parse_args()
    if a.diagnostic_seconds is not None and (a.action!='run' or not 1<=a.diagnostic_seconds<=900):p.error('Diagnostic is an explicit run duration between 1 and 900 seconds')
    registry,row=select(a.release,a.task,a.action in ('metric-check','report'))
    if a.candidate:
        row=dict(row,package=str(a.candidate.resolve()),controller=str((a.controller or ROOT).resolve()),admission=str(a.candidate.resolve()/'MAINTENANCE_READY.json'))
        row.pop('admission_sha256',None)
    base=Path(row['package']);source=Path(row['controller'])
    if a.runtime:row=dict(row,runtime=str(a.runtime.resolve()))
    if row.get('admission_sha256') and file_hash(row['admission'])!=row['admission_sha256']:raise ValueError('Admission receipt changed')
    if source.resolve()!=ROOT.resolve():
        import os,subprocess
        argv=sys.argv[1:]
        subprocess.run([sys.executable,str(source/'scripts/d6_common/manage.py'),*argv],env=dict(os.environ,PYTHONPATH=str(source/'src'),PYTHONDONTWRITEBYTECODE='1'),cwd=source,check=True);return
    from caesrbench.tasks.d6_common.admission import verify
    receipt=verify(base,source,receipt_name=row.get('receipt_name','MAINTENANCE_READY.json'),diagnostic=a.action!='run' or a.diagnostic_seconds is not None)
    if a.action in ('check','metric-check'):
        print(json.dumps(dict(task=a.task,passed=True,model_calls=0,package=str(base),controller=str(source),qualification=receipt.get('qualification'),scope=receipt.get('scope'))));return
    if a.out is None:p.error('--out is required')
    if a.action=='report':
        if a.native_report is None:p.error('--native-report required')
        from caesrbench.tasks.d6_common.reports import write_report
        write_report(a.task,a.native_report,row,registry.get('release','explicit-release'),a.out);return
    if a.action=='evaluate':
        if a.submission is None:p.error('--submission required')
        from caesrbench.tasks.d6_common.independent import evaluate
        evaluate(a.task,base,a.submission,a.out,runtime=row.get('runtime'),cases=a.cases)
        native=a.out/('scores.json' if a.task=='D6.5' else 'report.json' if a.task=='D6.1' else 'result.json')
        from caesrbench.tasks.d6_common.reports import write_report
        public=base/('package/public' if a.task=='D6.1' else 'release-r2/public' if a.task=='D6.5' else 'public')
        write_report(a.task,native,dict(row,public=str(public)),registry.get('release','explicit-release'),a.out/'c2_report.json');return
    if not a.allow_live:p.error('Model runs require explicit --allow-live')
    from caesrbench.tasks.c2_common.provider import resolve_launch_settings
    settings=resolve_launch_settings(a.diagnostic_seconds,provider=a.provider,model=a.model,effort=a.effort)
    from caesrbench.tasks.d6_common.launch import launch
    asyncio.run(launch(a.task,base,a.out,runtime=row.get('runtime'),readiness=row.get('readiness',row.get('admission')),provider_settings=settings,diagnostic_seconds=a.diagnostic_seconds,allow_live=True))
if __name__=='__main__':main()
