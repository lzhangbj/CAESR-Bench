"""Public own-output tools. No private assets or quality scores."""
import argparse
import json
import os
import signal
import subprocess
import tempfile
from pathlib import Path
from caesrbench.tasks.d3_construction.contract import read_json,validate_contract
from caesrbench.domains.construction_artifact import inspect_package
from caesrbench.domains.construction_jobs import preview_job,schedule_job


def native_validate(public, submission, *, binary=None, full=False, timeout=120.):
    """Public preflight inside the development sandbox; bounded process group."""
    if not 0<timeout<=1800:raise ValueError('Preflight timeout must be in (0, 1800] seconds')
    if binary is None:
        binary=Path('/opt/blender/blender')
        if not binary.is_file():
            from caesrbench.tasks.d1_common.oracle_scene import blender_executable
            binary=blender_executable()
    worker=Path(__file__).with_name('construction_preflight.py')
    args=[str(binary),'--background','--factory-startup','--disable-autoexec','--python-exit-code','1',
          '--python',str(worker),'--','--public',str(Path(public).resolve()),'--submission',str(Path(submission).resolve())]
    if full:args.append('--full')
    with tempfile.TemporaryDirectory(prefix='d3-preflight-report-') as temp, tempfile.TemporaryFile(mode='w+b') as log:
        report_path=Path(temp)/'report.json'
        args.extend(['--report',str(report_path)])
        process=subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
        try:process.wait(timeout=timeout)
        except BaseException:
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            process.wait()
            raise
        size=log.tell();log.seek(max(0,size-4*1024**2));text=log.read().decode('utf-8','replace')
        if not report_path.is_file() or report_path.stat().st_size>4*1024**2:
            raise RuntimeError('Native preflight did not return a complete report: '+text[-6000:])
        report=read_json(report_path)
    if report.get('status')=='infrastructure_error':raise RuntimeError(report['reason'])
    if process.returncode or report.get('status')!='native_scene_valid':
        raise ValueError('Public native preflight failed: '+report.get('reason',text[-6000:]))
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='command',required=True)
    for name in ('inspect','validate','preview-job','schedule-job'):
        q=sub.add_parser(name);q.add_argument('--public',required=True)
        if name=='validate':
            q.add_argument('--submission',required=True);q.add_argument('--full',action='store_true')
            q.add_argument('--timeout',type=float,default=120.)
        if name=='preview-job':
            q.add_argument('--time',type=float,default=0.);q.add_argument('--controls',default='{}')
            q.add_argument('--state',choices=('motion','rest'),default='motion')
        if name in ('preview-job','schedule-job'):q.add_argument('--output',required=True)
        if name=='schedule-job':q.add_argument('--query',action='append',help='Select public query IDs; repeat to select several')
    a=p.parse_args()
    try:
        spec=validate_contract(read_json(Path(a.public)/'scene_contract.json'))
        if a.command=='inspect':result=spec
        elif a.command=='validate':
            result=inspect_package(a.submission,spec)[0]
            result['native_audit']=native_validate(a.public,a.submission,full=a.full,timeout=a.timeout)
            current=inspect_package(a.submission,spec)[0]
            if current!=result['native_audit']['package'] or current['files']!=result['files']:
                raise ValueError('Package changed during native validation')
        else:
            result=(preview_job(spec,time=a.time,controls=json.loads(a.controls),state=a.state)
                    if a.command=='preview-job' else schedule_job(spec))
            if a.command=='schedule-job' and a.query:
                wanted=set(a.query);known={q['id'] for q in result['queries']}
                if wanted-known:raise ValueError('Unknown public query IDs: '+', '.join(sorted(wanted-known)))
                result['queries']=[q for q in result['queries'] if q['id'] in wanted]
            with Path(a.output).open('x') as out:out.write(json.dumps(result,indent=2,allow_nan=False)+'\n')
    except subprocess.TimeoutExpired:
        print(json.dumps(dict(status='incomplete',reason='Native preflight timed out; process group stopped',quality_scored=False)))
        raise SystemExit(2)
    except RuntimeError as error:
        print(json.dumps(dict(status='infrastructure_error',reason=str(error),quality_scored=False)))
        raise SystemExit(3)
    except (ValueError,OSError,KeyError,TypeError) as error:
        print(json.dumps(dict(status='invalid',reason=str(error),quality_scored=False)))
        raise SystemExit(1)
    print(json.dumps(result,indent=2,allow_nan=False))


if __name__=='__main__':main()
