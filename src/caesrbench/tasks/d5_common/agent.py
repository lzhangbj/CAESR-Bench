"""Unified D5 agent launcher. Short diagnostics preserve each task's native tools."""
import argparse,os,subprocess,sys
from pathlib import Path
from .current import ROOT,selected,require_session
from caesrbench.tasks.c2_common.provider import resolve_launch_settings


def command(task,candidate,output,diagnostic_seconds=None,readiness=None,provider=None,model=None,effort=None):
    settings=resolve_launch_settings(diagnostic_seconds,provider,model,effort)
    provider,model,effort=(settings[k] for k in ('provider','model','effort'))
    extra=['--diagnostic-seconds',str(diagnostic_seconds)] if diagnostic_seconds is not None else []
    extra+=['--provider',provider,'--model',model,'--effort',effort]
    base=[sys.executable,'-B']
    if task=='D5.1':
        if readiness is None:raise ValueError('D5.1 requires fresh full-corpus --readiness, including diagnostics')
        return base+['-m','caesrbench.tasks.c2_visual.cli','pilot','--candidate',str(candidate),'--output',str(output),'--readiness',str(readiness),*extra]
    common=['--candidate',str(candidate),*extra]
    if task=='D5.2':return base+[str(ROOT/'scripts/d5_2/campaign.py'),'--output',str(output),*common]
    if task=='D5.3':return base+[str(ROOT/'scripts/d5_3_release/agent.py'),'--out',str(output),*common]
    if task=='D5.4':return base+[str(ROOT/'scripts/d5_4_challenge/pilot.py'),'1',str(min(os.sched_getaffinity(0))),'--out',str(output),*common]
    if task=='D5.5':return base+[str(ROOT/'scripts/d5_5_gpu_plugin/pilot_time_only.py'),'--allow-live','--out',str(output),*common]
    raise ValueError('Unknown task')


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('task',choices=[f'D5.{i}' for i in range(1,6)])
    p.add_argument('--candidate',type=Path);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--diagnostic-seconds',type=int);p.add_argument('--readiness',type=Path)
    p.add_argument('--provider');p.add_argument('--model');p.add_argument('--effort')
    a=p.parse_args();settings=resolve_launch_settings(a.diagnostic_seconds,a.provider,a.model,a.effort)
    a.provider,a.model,a.effort=(settings[k] for k in ('provider','model','effort'))
    candidate=(a.candidate or selected(a.task)).resolve()
    require_session(a.task,candidate,a.diagnostic_seconds)
    argv=command(a.task,candidate,a.out.resolve(),a.diagnostic_seconds,a.readiness,a.provider,a.model,a.effort)
    if a.out.exists():raise FileExistsError('New run output required')
    raise SystemExit(subprocess.call(argv,cwd=ROOT))

if __name__=='__main__':main()
