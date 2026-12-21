"""Leaf D5 task operations, with explicit installed paths and native scorers.

Never creates a sandbox/Pod or accepts a submission. Invoke only inside a shared
backend's qualified namespace and deadline. Judge receives captured outputs,
never imports the submission. Missing trusted inputs propagate as infra errors.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess


def read(path):
    return json.loads(Path(path).read_text())


def _zero(task, reason):
    from caesrbench.tasks.d5_common.current import zero
    return zero(task, reason)


def _d55_context(root, reference):
    # Same context construction as frozen score_pilot.scoring_context, with the
    # release's canonical geometry path instead of its checkout-global ROOT.
    import numpy as np
    from scripts.d5_5_gpu_plugin.geometry import inertia, mesh, samples
    from caesrbench.tasks.d5_5_coupling.protocol import Clock
    from caesrbench.tasks.c2_common.evaluation_support import reference_checked
    geometry = root/'assets/scoring/D5.5-geometry'
    centers, surfaces = [], []
    for part in read(geometry/'geometry.json')['components'][7:]:
        lines = (geometry/(part['name']+'.obj')).read_text().splitlines()
        vertices = np.array([[float(x) for x in line.split()[1:]] for line in lines if line.startswith('v ')], dtype='float32').astype('float64')
        faces = np.array([[int(x)-1 for x in line.split()[1:]] for line in lines if line.startswith('f ')])
        _, center, _ = inertia(vertices, faces, part['density'])
        centers.append(center)
        coarse, triangles, _ = mesh(part['shape'], part['size'])
        surfaces.append(samples(coarse, triangles, .03)-center)
    clock = object.__new__(Clock)
    clock.volume = 46786*.8*.03**3
    clock.body_centers = np.array(centers)
    for i in range(201):
        name = f'{i:04d}.npz'
        reference_checked('D5.5', name, reference/'states'/name, lambda path: clock.public_state(path, i/20))
    return clock, surfaces


def valid_d52_stats(stats):
    return (isinstance(stats, list) and len(stats) == 4800 and
            all(isinstance(row, dict) and row.get('completed') is True and row.get('converged') is True for row in stats))


def score_case(task, case, root, capture, *, candidate_failed=False):
    """Original numerical functions; no model, simulation, or legacy launcher."""
    root, capture = Path(root), Path(capture)
    candidate = root/'tasks'/task
    refs = read(candidate/'references.json')
    if case not in read(candidate/'cases.json')['cases'] or case not in refs:
        raise ValueError('Case outside trusted corpus')
    ref = refs[case]
    version = 'c2-observable-v1:'+task
    if task == 'D5.1':
        from caesrbench.tasks.d5_0_v3.point_score import PointScorer
        public = candidate/'package/public'
        config = read(public/'evaluation.json')
        scorer = PointScorer(read(public/'scene.json'), public, config)
        reference = root/ref['directory']
        try:
            prediction = [] if candidate_failed else read(capture/'response_states.json')
        except (ValueError, OSError):
            prediction = []
        result = scorer.score_case(read(reference/'reference_states.json'), prediction,
            read(reference/'output_times_s.json'), read(reference/'control.json'),
            config['scored_body_ids_by_test'][case])
        result['score'] = result['score_percent']
        result['score_units'] = 'percent'
    elif task == 'D5.2':
        from scripts.d5_2.metric import load_trajectory, validate_reference, score
        truth = validate_reference(load_trajectory(root/ref['trajectory']))
        try:
            if candidate_failed:
                raise ValueError('Candidate execution failed')
            folder = capture/ref['shape_id']
            result = score(load_trajectory(folder/'trajectory.npz', truth), truth, version)
            if not valid_d52_stats(read(folder/'frame_stats.json')):
                result = _zero(task, 'Solver convergence/4800-frame validity failed')
        except (ValueError, KeyError, OSError, TypeError) as exc:
            result = _zero(task, exc)
    elif task == 'D5.3':
        from caesrbench.tasks.d5_3_chain.output_io import load_observables
        from caesrbench.tasks.d5_3_chain.scoring import score_trajectory, MetricConfig
        reference = root/ref['directory']
        truth = load_observables(reference/'reference.npz')
        try:
            prediction = {} if candidate_failed else load_observables(capture/'prediction.npz')
        except (ValueError, OSError):
            prediction = {}
        result = score_trajectory(prediction, truth, read(reference/'controls.json')['knots'], metric=MetricConfig(version=version))
    elif task == 'D5.4':
        import numpy as np
        from caesrbench.tasks.d5_4_towing.scoring import SurfaceScorer
        from caesrbench.tasks.d5_4_towing.pilot import load_prediction
        with np.load(root/'assets/scoring/D5.4-atlas/atlas.npz', allow_pickle=False) as data:
            atlas = dict(data)
        scorer = SurfaceScorer(root/'assets/scoring/D5.4-model/scene.xml', atlas, read(candidate/'scoring_config.json'))
        with np.load(root/ref['trajectory'], allow_pickle=False) as data:
            truth = {k: data[k] for k in ('time_s', 'qpos', 'qvel')}
        scorer.points(truth)  # Trusted data checked even for failed candidates.
        try:
            if candidate_failed:
                raise ValueError('Candidate execution failed')
            prediction = load_prediction(capture/'prediction.npz')
        except (ValueError, OSError) as exc:
            result = _zero(task, exc)
        else:
            result = scorer.score(prediction, truth)
    elif task == 'D5.5':
        from caesrbench.tasks.c2_common.evaluation_support import reference_checked
        from caesrbench.tasks.d5_5_coupling.unified_metric import score_stream
        reference = root/ref['directory']
        clock, surfaces = _d55_context(root, reference)
        expected = [f'{i:04d}.npz' for i in range(201)]
        try:
            if candidate_failed or sorted(p.name for p in (capture/'states').glob('*.npz')) != expected:
                raise ValueError('Missing or extra frames / candidate execution failed')
            clock.public_state(capture/'states/0000.npz', 0.)
            def pairs():
                for i, name in enumerate(expected[1:], 1):
                    truth = reference_checked(task, name, reference/'states'/name, lambda path: clock.public_state(path, i/20))
                    yield clock.public_state(capture/'states'/name, i/20), truth
            result = score_stream(pairs(), surfaces)
        except (ValueError, KeyError, OSError, FloatingPointError) as exc:
            result = _zero(task, exc)
    else:
        raise ValueError('Not a D5 task')
    if result.get('valid') is False and task in ('D5.4', 'D5.5'):
        result = dict(result, **_zero(task, result.get('reason')))
    if candidate_failed:
        # Preserve numerical diagnostics, but a trusted process failure is zero.
        result = dict(result, **_zero(task, 'Candidate execution failed'))
    return dict(result, case=case, metric_version=version)


def compile_d55(public, submission, output):
    """Only the native compile leaf; resource lifetime belongs to the backend."""
    public, submission, output = map(Path, (public, submission, output))
    output.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copytree(public/'sdk', output/'sdk')
        if (submission/'sdk').is_dir():
            shutil.copytree(submission/'sdk', output/'sdk', dirs_exist_ok=True)
    except OSError:
        return 125  # Same native infrastructure-owned staging failure.
    if shutil.which('g++') is None:
        return 127
    try:
        return subprocess.run(['g++', '-std=c++11', '-O3', '-DNDEBUG', '-march=native', '-fopenmp', '-DUSE_DOUBLE', '-fPIC', '-shared', '-I'+str(public/'sdk'), '-I'+str(public/'include'), str(submission/'contact.cpp'), '-o', str(output/'contact.so')], check=False, timeout=600).returncode
    except subprocess.TimeoutExpired:
        return 124  # Candidate compiler exhausted its subprocess allowance.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    judge = commands.add_parser('judge')
    for key in ('task', 'case', 'package', 'capture', 'output'):
        judge.add_argument('--'+key, required=True)
    judge.add_argument('--candidate-failed', action='store_true', help='Trusted backend process outcome, never candidate report data')
    judge.add_argument('--outcome', help='Controller-projected authenticated predecessor status')
    command = commands.add_parser('command')
    for key in ('submission', 'initial', 'controls', 'output'):
        command.add_argument('--'+key, required=True)
    compile_parser = commands.add_parser('compile')
    for key in ('public', 'submission', 'output'):
        compile_parser.add_argument('--'+key, required=True)
    args = parser.parse_args()
    if args.action == 'judge':
        failed = args.candidate_failed
        if args.outcome:
            status = json.loads(Path(args.outcome).read_text())['status']
            if status not in ('completed', 'candidate_failed'):
                raise ValueError('Unscorable predecessor status')
            failed |= status == 'candidate_failed'
        result = score_case(args.task, args.case, args.package, args.capture, candidate_failed=failed)
        Path(args.output).write_text(json.dumps(result, allow_nan=False)+'\n')
    elif args.action == 'compile':
        raise SystemExit(compile_d55(args.public, args.submission, args.output))
    else:
        from caesrbench.tasks.c2_common.submission import check
        receipt = check(Path(args.submission), kind='command', require_summary=True)
        argv = receipt['command'] + ['--initial', args.initial, '--controls', args.controls, '--output', args.output]
        # Shared D5.3 namespace supplies the native /work cwd and immutable
        # /work/submission alias; do not reinterpret a submitted relative argv.
        os.execvpe(argv[0], argv, os.environ)


if __name__ == '__main__':
    main()
