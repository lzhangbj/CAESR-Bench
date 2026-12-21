"""Task-only D1 worker entry; runs inside an already supervised isolated stage.

No Pods, clocks, acceptance, private staging, or process supervision live here.
The controller mounts only the stage allowlist and supplies trusted D1.4 body hash.
Blender stages are invoked by the controller's pinned 4.5.3 runtime.
"""
import argparse
import json
import os
from pathlib import Path
import runpy
import sys


def original_call(task, stage, *, body_sha256=None):
    """Original module + argv; paths refer to the declared guest mount layout."""
    if task not in ('D1.1', 'D1.2', 'D1.3', 'D1.4', 'D1.5'):
        raise ValueError('Unknown D1 task')
    capture = '/stage/capture/capture.json'
    output = '/work/results'
    if stage == 'build':
        if task == 'D1.1':
            return '/public/interface/blender_build.py', ['--submission', '/stage/submission',
                '--capture', '/work/results/capture.json', '--ready-marker', '/work/builder-ready.json',
                '--start-marker', '/work/build-start']
        return 'caesrbench.domains.d1_build', ['--submission', '/stage/submission',
            '--public', '/public', '--output', '/work/results/capture.json']
    if task in ('D1.3', 'D1.5'):
        phase = stage.removeprefix('judge_')
        if phase in ('inspect', 'render'):
            module = 'd13_native_worker' if task == 'D1.3' else 'native_worker'
            return 'caesrbench.domains.'+module, ['--capture', capture,
                '--job', '/work/inspect-job.json' if phase == 'inspect' else '/stage/query/job.json',
                '--output', output]
        if phase in ('align', 'score'):
            module = 'd1_3_rigid_objects' if task == 'D1.3' else 'd1_5_street'
            args = [phase, '--case', '/work/case', '--input', '/stage/capture', '--output', output]
            if phase == 'score':
                args += ['--plan', '/stage/plan', '--lpips-weights', '/stage/runtime/lpips_alex_v01.npz']
            return 'caesrbench.tasks.'+module+'.native_judge', args
        raise ValueError('Unknown native judge phase')
    if stage != 'judge_score':
        raise ValueError('Unknown D1 stage')
    if task == 'D1.1':
        return 'caesrbench.tasks.d1_1_primitive_scene.evaluation', [
            '--case', '/stage/private', '--capture', capture, '--output', output,
            '--device', 'CUDA', '--lpips-weights', '/stage/runtime/lpips_alex_v01.npz']
    args = ['--case', '/work/case', '--capture', capture, '--output', output,
            '--device', 'CUDA', '--lpips-weights', '/stage/runtime/lpips_alex_v01.npz']
    if task == 'D1.4':
        if not isinstance(body_sha256, str) or len(body_sha256) != 64 or any(c not in '0123456789abcdef' for c in body_sha256):
            raise ValueError('Trusted accepted body hash required')
        args += ['--model-dir', '/stage/models', '--require-body-binding', '--accepted-body-sha256', body_sha256]
    return 'caesrbench.tasks.d1_common.judge', args


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--task', required=True)
    parser.add_argument('--stage', required=True)
    parser.add_argument('--accepted-body-sha256')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else None)
    module, argv = original_call(args.task, args.stage, body_sha256=args.accepted_body_sha256)
    if not (args.task == 'D1.5' and args.stage in ('judge_align', 'judge_score')):
        import bpy
        if tuple(bpy.app.version) != (4, 5, 3):
            raise RuntimeError('D1 requires Blender 4.5.3 LTS')
    sys.dont_write_bytecode = True
    sys.path[:0] = ['/stage/runtime', '/public/interface']
    if args.task in ('D1.3', 'D1.5') and args.stage.startswith('judge_'):
        # Preserve original native numeric thread settings.
        for key in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS'):
            os.environ[key] = '16'
    # Trusted runtime and public SDK modules share one curated tree supplied by static_mounts.
    if args.stage == 'build' and args.task == 'D1.1':
        # Called only inside backend.execute, after the shared active deadline starts.
        # The trusted capture caller owns its output directory; the accepted
        # scene is data and cannot prepare a fresh stage's filesystem.
        Path('/work/results').mkdir(parents=True, exist_ok=True)
        Path('/work/build-start').write_text('active\n')
    if args.stage == 'judge_inspect':
        profile = json.loads(Path('/public/task_profile.json').read_text())
        Path('/work/inspect-job.json').write_text(json.dumps(dict(mode='inspect', image_sizes=profile['image_sizes'])))
    if args.stage in ('judge_align', 'judge_score') and args.task != 'D1.1':
        root = Path('/work/case'); root.mkdir()
        (root/'public').symlink_to('/public')
        (root/'private').symlink_to('/stage/private')
    sys.argv = [module, '--', *argv] if module.endswith('.py') else [module, *argv]
    if module.endswith('.py'):
        runpy.run_path(module, run_name='__main__')
    else:
        try:
            runpy.run_module(module, run_name='__main__')
        except SystemExit as exc:
            # Original native numeric workers use exit 3 for a bounded, typed
            # invalid-candidate report. Preserve it for the controller result
            # gate, rather than misclassifying every exit 3 as infrastructure.
            path = Path('/work/results/report.json')
            if (exc.code != 3 or args.task not in ('D1.3', 'D1.5')
                    or args.stage not in ('judge_align', 'judge_score')
                    or not path.is_file() or path.stat().st_size > 1024**2):
                raise
            report = json.loads(path.read_bytes())
            if (report.get('task_id') != args.task or report.get('status') != 'invalid_submission'
                    or not isinstance(report.get('error'), str)):
                raise
            # Original report bytes stay unchanged; this sidecar documents the
            # explicit task outcome translation for the shared recording API.
            Path('/work/results/d1-outcome.json').write_text(json.dumps(
                dict(task_id=args.task, stage_id=args.stage, original_exit_code=3, status='invalid_submission')))


if __name__ == '__main__':
    main()
