"""Four isolated native phases sharing ONE cumulative judge active-time budget.

Inspect/render pods receive native artifacts but no reference answers.
Align/score pods receive numeric data and references but no native artifacts.
"""
import asyncio
import json
import shutil
from pathlib import Path
from . import d1_1_stages as shared
from .d1_profiles import stage_allocation
from .kubernetes_backend import KubernetesSandbox, InvalidArtifact


def phase_runtime(phase, *, lpips_weights=None):
    from .d1_stages import runtime_files
    files = runtime_files('D1.3', 'judge', lpips_weights=lpips_weights if phase=='score' else None)
    if phase in ('inspect', 'render'):
        files = {name: data for name, data in files.items()
                 if not name.startswith(('caesrbench/tasks/d1_common/', 'caesrbench/tasks/d1_3_rigid_objects/'))
                 and not name.endswith('/geometry_alignment.py') and name != 'judge.py'}
    if phase in ('align','score'):
        package=Path(__file__).resolve().parents[1]
        files['caesrbench/tasks/d1_3_rigid_objects/precision_sampling.py']=(package/'tasks/d1_3_rigid_objects/precision_sampling.py').read_bytes()
    prefix = "import sys,json,pathlib,os\nsys.dont_write_bytecode=True\nsys.path.insert(0,'/stage/runtime')\nfor key in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS'):os.environ[key]='16'\n"
    if phase in ('inspect', 'render'):
        if phase == 'inspect':
            prefix += "profile=json.loads(pathlib.Path('/public/task_profile.json').read_text())\npathlib.Path('/work/job.json').write_text(json.dumps(dict(mode='inspect',image_sizes=profile['image_sizes'])))\n"
            job = '/work/job.json'
        else:
            job = '/stage/submission/job.json'
        expression = ("import sys,runpy;sys.dont_write_bytecode=True;sys.path.insert(0,'/stage/runtime');"
                      "sys.argv=['native_worker','--capture','/stage/capture/capture.json','--job',"+repr(job)+
                      ",'--output','/work/results'];runpy.run_module('caesrbench.domains.d13_native_worker',run_name='__main__')")
        prefix += "os.execv('/opt/blender/blender',['blender','--background','--factory-startup','--disable-autoexec','-t','16','--python-exit-code','2','--python-expr',"+repr(expression)+"])\n"
    elif phase in ('align', 'score'):
        prefix += "root=pathlib.Path('/work/case');root.mkdir();(root/'public').symlink_to('/public');(root/'private').symlink_to('/stage/private')\n"
        prefix += "from caesrbench.tasks.d1_3_rigid_objects.native_judge import main\nsys.argv=['native_judge',"+repr(phase)+",'--case','/work/case','--input','/stage/capture','--output','/work/results']\n"
        if phase == 'score':
            prefix += "sys.argv+=['--plan','/stage/submission']\n"
            if lpips_weights is not None:
                prefix += "sys.argv+=['--lpips-weights','/stage/runtime/lpips_alex_v01.npz']\n"
        prefix += 'main()\n'
        expression = prefix
        prefix = "import os\nos.execv('/opt/blender/blender',['blender','--background','--factory-startup','--disable-autoexec','-t','16','--python-exit-code','2','--python-expr',"+repr(expression)+"])\n"
    else:
        raise ValueError('Unknown native phase')
    files['native_phase.py'] = prefix.encode()
    return files


def reference_subset(private, phase, destination):
    """Controller copies an explicit phase allowlist; no native decoding here."""
    private,destination=Path(private),Path(destination)
    meta=json.loads((private/'reference.json').read_text())
    names={'reference.json'}
    if phase=='align':
        names.update(('reference.npz','support_audit/fit_support.npz'))
        cameras=meta['cameras']['inputs']
        keys=('geometry_auxiliary',)
    elif phase=='score':
        cameras=meta['cameras']['hidden']
        keys=('image','mask','source_mask','geometry_auxiliary')
        if (private/'category_scoring.json').exists():
            from caesrbench.tasks.c1_scoring import validate
            validate(json.loads((private/'category_scoring.json').read_text()), 'D1.3')
            names.add('category_scoring.json')
        if (private/'launch_qualification.json').is_file():
            names.add('launch_qualification.json')
            qualification=json.loads((private/'launch_qualification.json').read_text())
            for row in qualification.get('checks',{}).values():
                if row.get('receipt'):names.add(str(Path(row['receipt']).relative_to('private')))
    else:raise ValueError('Unknown reference phase')
    for camera in cameras:
        for key in keys:
            if camera.get(key):names.add(str(Path(camera[key]).relative_to('private')))
    destination.mkdir(parents=True,exist_ok=False)
    for name in sorted(names):
        relative=Path(name);source=private/relative
        if (relative.is_absolute() or '..' in relative.parts or source.is_symlink()
                or not source.resolve().is_relative_to(private.resolve())):
            raise ValueError('Private phase path escaped reference bundle')
        target=destination/relative;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source,target)
    return destination


async def judge_native(root, capture, private, public, *, seconds=None, factory=KubernetesSandbox,
                       setup_seconds=1200, lpips_weights=None, **unused):
    root, capture, private, public = map(Path, (root, capture, private, public))
    if lpips_weights is None:
        from caesrbench.tasks.d1_common.perceptual import DEFAULT_WEIGHTS
        lpips_weights = DEFAULT_WEIGHTS
    from caesrbench.tasks.d1_common.perceptual import load_weights
    load_weights(str(Path(lpips_weights).resolve()))
    root.mkdir(parents=True, exist_ok=False)
    contract=root/'public-contract';contract.mkdir()
    for name in ('task_profile.json','budget.json'):
        shutil.copyfile(public/name,contract/name)
    # Freeze all four phase runtimes before executing any submission data.
    runtimes={phase:phase_runtime(phase,lpips_weights=lpips_weights) for phase in ('inspect','align','render','score')}
    budget = stage_allocation('D1.3', 'judge', active_seconds=seconds).active_seconds
    spent = 0.
    report = dict(task_id='D1.3', role='judge', status='infrastructure_failed', official_run=False,
                  phases=[], active_budget_seconds=budget, cleanup_confirmed=True)
    try:
        for phase in ('inspect', 'align', 'render', 'score'):
            remaining = budget-spent
            if remaining <= 0:
                report.update(status='submission_failed', reason='active_time_limit')
                break
            # Opaque transfers only; never open a .blend or compute scores here.
            if phase == 'inspect':
                inputs = {'capture': capture}
            elif phase == 'align':
                inputs = {'capture': root/'inspect/results', 'private': reference_subset(private,'align',root/'align-reference')}
            elif phase == 'render':
                inputs = {'capture': capture, 'submission': root/'align/results/query'}
            else:
                inputs = {'capture': root/'render/results', 'submission': root/'align/results', 'private': reference_subset(private,'score',root/'score-reference')}
            allocation = stage_allocation('D1.3', 'judge', active_seconds=remaining)
            backend, setup = await shared.prepare_stage(root/phase, 'judge', contract,
                inputs=inputs, active_seconds=remaining, factory=factory, setup_seconds=setup_seconds,
                allocation_override=allocation, runtime_override=runtimes[phase],
                public_task_id='D1.3', require_interface_parity=False)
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
                        # These phases execute trusted numeric code. Preserve its
                        # bounded diagnostic before closing the sandbox.
                        row['artifact'] = await asyncio.wait_for(backend.collect_directory(
                            root/phase/'results', source='results', compressed=True), 2400)
                        diagnostic_path = root/phase/'results/report.json'
                        if (diagnostic_path.is_symlink() or not diagnostic_path.is_file()
                                or diagnostic_path.stat().st_size > 1024**2):
                            raise RuntimeError('Missing bounded trusted numeric failure diagnostic')
                        from caesrbench.domains.mesh_scene import parse_json
                        diagnostic = parse_json(diagnostic_path.read_bytes())
                        if (type(diagnostic) is not dict or diagnostic.get('task_id') != 'D1.3'
                                or diagnostic.get('status') != 'invalid_submission'
                                or type(diagnostic.get('error')) is not str):
                            raise RuntimeError('Missing valid trusted numeric failure diagnostic')
                        row['diagnostic'] = diagnostic
                        report.update(status='submission_failed', reason='invalid_native_submission',
                                      summary=0, error=diagnostic['error'],
                                      invalid_submission_report=diagnostic)
                    else:
                        report.update(shared.stage_failure(result, setup, row['resources'], untrusted_builder=phase in ('inspect', 'render')))
                    break
                row['artifact'] = await asyncio.wait_for(backend.collect_directory(root/phase/'results', source='results', compressed=True), 2400)
            except InvalidArtifact:
                report.update(status='submission_failed', reason='invalid_native_artifact')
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
