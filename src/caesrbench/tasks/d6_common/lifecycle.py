"""Native development outcome and owned-process cleanup, separate from scores."""
import json
import os
from pathlib import Path
import signal
import psutil
from .evaluation import file_hash,inventory
from .errors import InfrastructureError


def cleanup_process_group(process, children=()):
    """Terminate only this runner's owned group/recorded descendants; verify exit."""
    owned=list(children)
    try:owned+=psutil.Process(process.pid).children(recursive=True)
    except psutil.NoSuchProcess:pass
    for child in reversed(owned):
        try:child.kill()
        except psutil.NoSuchProcess:pass
    try:os.killpg(process.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    process.wait(timeout=5)
    _,alive=psutil.wait_procs(list({p.pid:p for p in owned}.values()),timeout=2)
    alive=[p for p in alive if p.is_running() and p.status()!=psutil.STATUS_ZOMBIE]
    if alive:raise InfrastructureError('Owned sandbox process cleanup unconfirmed')
    return True


def run_tracked(records, function, *args, **kwargs):
    try:
        result=function(*args,**kwargs)
    except BaseException as exc:
        records.append(dict(cleanup_confirmed=None,error_type=type(exc).__name__,scope='tool raised before returning cleanup evidence'))
        raise
    records.append(dict(cleanup_confirmed=result.get('cleanup_confirmed'),exit_code=result.get('exit_code'),scope='owned isolated process group'))
    if result.get('cleanup_confirmed') is False:
        raise InfrastructureError('Tool cleanup failed; cannot continue development')
    return result


def terminal_fields(status, directory, *, cleanup_confirmed=None, cleanup_records=None):
    """Acceptance requires a submitted terminal state and exactly matching frozen bytes."""
    directory=Path(directory)
    development=status if status in ('submitted','deadline_no_submission','no_submission','infrastructure_error') else 'infrastructure_error'
    accepted=development=='submitted'
    cleanup_evidence=None
    if cleanup_records is not None:
        cleanup_confirmed=(all(r['cleanup_confirmed'] is True for r in cleanup_records) if all(r['cleanup_confirmed'] is not None for r in cleanup_records) else None)
        cleanup_evidence=dict(scope='all started isolated tool operations' if cleanup_records else 'no_owned_processes',operations=cleanup_records)
    result=dict(development_status=development,submission_accepted=accepted,
                evaluation_status='not_requested',
                failure_category='deadline' if development=='deadline_no_submission' else 'infrastructure' if development=='infrastructure_error' else 'candidate' if development=='no_submission' else None,
                cleanup_confirmed=cleanup_confirmed)
    if cleanup_evidence is not None:result['cleanup_evidence']=cleanup_evidence
    if accepted:
        manifest=directory/'submission_manifest.json';submission=directory/'submission'
        try:
            expected=json.loads(manifest.read_text())
            if inventory(submission)!=expected:raise InfrastructureError('Accepted submission manifest does not match frozen bytes')
            result['accepted_submission']=dict(path=str(submission.resolve()),manifest_path=str(manifest.resolve()),manifest_sha256=file_hash(manifest),file_count=len(expected))
        except (ValueError,OSError,InfrastructureError) as exc:
            result.update(status='infrastructure_error',development_status='infrastructure_error',submission_accepted=False,failure_category='infrastructure',error='Accepted artifact verification failed: '+str(exc))
    return result
