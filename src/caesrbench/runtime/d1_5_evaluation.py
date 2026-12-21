"""Four isolated native phases sharing ONE cumulative judge active-time budget.

Inspect/render pods receive native artifacts but no reference answers.
Align/score pods receive numeric data and references but no native artifacts.
"""
import asyncio
import json
from pathlib import Path
from . import d1_1_stages as shared
from .d1_profiles import stage_allocation
from .kubernetes_backend import KubernetesSandbox, InvalidArtifact


def phase_runtime(phase, *, lpips_weights=None):
    from .d1_stages import runtime_files
    files = runtime_files('D1.5', 'judge', lpips_weights=lpips_weights if phase=='score' else None)
    if phase in ('inspect', 'render'):
        files = {name: data for name, data in files.items()
                 if not name.startswith(('caesrbench/tasks/d1_common/', 'caesrbench/tasks/d1_5_street/'))
                 and not name.endswith('/geometry_alignment.py') and name != 'judge.py'}
    prefix = "import sys,json,pathlib,os\nsys.dont_write_bytecode=True\nsys.path.insert(0,'/stage/runtime')\nfor key in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS'):os.environ[key]='16'\n"
    if phase in ('inspect', 'render'):
        if phase == 'inspect':
            prefix += "profile=json.loads(pathlib.Path('/public/task_profile.json').read_text())\npathlib.Path('/work/job.json').write_text(json.dumps(dict(mode='inspect',image_sizes=profile['image_sizes'])))\n"
            job = '/work/job.json'
        else:
            job = '/stage/submission/job.json'
        expression = ("import sys,runpy;sys.dont_write_bytecode=True;sys.path.insert(0,'/stage/runtime');"
                      "sys.argv=['native_worker','--capture','/stage/capture/capture.json','--job',"+repr(job)+
                      ",'--output','/work/results'];runpy.run_module('caesrbench.domains.native_worker',run_name='__main__')")
        prefix += "os.execv('/opt/blender/blender',['blender','--background','--factory-startup','--disable-autoexec','-t','16','--python-exit-code','2','--python-expr',"+repr(expression)+"])\n"
    elif phase in ('align', 'score'):
        prefix += "root=pathlib.Path('/work/case');root.mkdir();(root/'public').symlink_to('/public');(root/'private').symlink_to('/stage/private')\n"
        prefix += "from caesrbench.tasks.d1_5_street.native_judge import main\nsys.argv=['native_judge',"+repr(phase)+",'--case','/work/case','--input','/stage/capture','--output','/work/results']\n"
        if phase == 'score':
            prefix += "sys.argv+=['--plan','/stage/submission']\n"
            if lpips_weights is not None:
                prefix += "sys.argv+=['--lpips-weights','/stage/runtime/lpips_alex_v01.npz']\n"
        prefix += 'main()\n'
    else:
        raise ValueError('Unknown native phase')
    files['native_phase.py'] = prefix.encode()
    return files


async def judge_native(root, capture, private, public, *, seconds=None, factory=KubernetesSandbox,
                       setup_seconds=1200, lpips_weights=None, **unused):
    root, capture, private, public = map(Path, (root, capture, private, public))
    if lpips_weights is None:
        from caesrbench.tasks.d1_common.perceptual import DEFAULT_WEIGHTS
        lpips_weights = DEFAULT_WEIGHTS
    from caesrbench.tasks.d1_common.perceptual import load_weights
    load_weights(str(Path(lpips_weights).resolve()))
    root.mkdir(parents=True, exist_ok=False)
    budget = stage_allocation('D1.5', 'judge', active_seconds=seconds).active_seconds
    spent = 0.
    report = dict(task_id='D1.5', role='judge', status='infrastructure_failed', official_run=False,
                  phases=[], active_budget_seconds=budget, cleanup_confirmed=True)
    try:
        for phase in ('inspect', 'align', 'render', 'score'):
            remaining = budget-spent
            if remaining <= 0:
                report.update(status='submission_failed', reason='active_time_limit')
                break
            print(json.dumps(dict(task='D1.5', phase=phase, event='phase_setup', remaining_seconds=remaining)), flush=True)
            # Opaque transfers only; never open a .blend or compute scores here.
            if phase == 'inspect':
                inputs = {'capture': capture}
            elif phase == 'align':
                inputs = {'capture': root/'inspect/results', 'private': private}
            elif phase == 'render':
                inputs = {'capture': capture, 'submission': root/'align/results/query'}
            else:
                inputs = {'capture': root/'render/results', 'submission': root/'align/results', 'private': private}
            allocation = stage_allocation('D1.5', 'judge', active_seconds=remaining)
            backend, setup = await shared.prepare_stage(root/phase, 'judge', public,
                inputs=inputs, active_seconds=remaining, factory=factory, setup_seconds=setup_seconds,
                allocation_override=allocation, runtime_override=phase_runtime(phase, lpips_weights=lpips_weights),
                public_task_id='D1.5', require_interface_parity=False)
            row = dict(phase=phase, setup=setup, mounted_slots=list(inputs), remaining_seconds=remaining)
            timer = None
            try:
                result, timer = await shared.run_active(backend, ['python3', '/stage/runtime/native_phase.py'], remaining)
                row['execution'] = result
                row['resources'] = await shared.final_resources(backend)
                if result.get('cleanup_confirmed') is not True:
                    raise RuntimeError('Unconfirmed native worker cleanup')
                if result.get('exit_code') != 0:
                    if phase in ('align', 'score') and result.get('exit_code') == 3:
                        report.update(status='submission_failed', reason='invalid_native_submission', summary=0)
                    else:
                        # These are benchmark-owned workers. Unexpected loader,
                        # renderer or scorer failures must not become agent zeros.
                        report.update(shared.stage_failure(result, setup, row['resources']))
                    break
                row['artifact'] = await asyncio.wait_for(backend.collect_directory(root/phase/'results', source='results', compressed=True), 600)
            except InvalidArtifact:
                report.update(status='infrastructure_failed', reason='invalid_benchmark_native_artifact')
                break
            finally:
                closed = await backend.close()
                report['cleanup_confirmed'] &= closed
                if timer:
                    timer.cleaned()
                    row['timing'] = timer.report()
                    spent += row['timing']['active_seconds']
                row['cleanup_confirmed'] = closed
                report['phases'].append(row)
                report['active_seconds'] = spent
                (root/'report.json').write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')
                print(json.dumps(dict(task='D1.5', phase=phase, event='phase_finished',
                                      active_seconds=spent, cleanup_confirmed=closed)), flush=True)
            if not report['cleanup_confirmed']:
                raise RuntimeError('Native phase pod did not close')
            if spent > budget:
                report.update(status='submission_failed', reason='active_time_limit')
                break
        else:
            report['scores'] = json.loads((root/'score/results/report.json').read_text())
            report['status'] = 'evaluated'
            (root/'results').mkdir()
            (root/'results/report.json').write_text(json.dumps(report['scores'], indent=2, allow_nan=False)+'\n')
    finally:
        report['active_seconds'] = spent
        (root/'report.json').write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')
    return report
