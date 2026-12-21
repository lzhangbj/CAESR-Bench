"""One trusted D6 judge process. No submission import, scheduler or extra clock.

Launch only in the shared isolated judge role with verified static inputs and a
verified execution handoff. Exceptions are infrastructure failures, never zero.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import sys


@contextmanager
def native_module(path, *, d64_base=None):
    """Preserve the originals' same-directory imports without cross-task reuse."""
    names = ('common', 'metrics')
    saved = {name: sys.modules.pop(name, None) for name in names}
    saved_path = list(sys.path)
    env_names = ('D64_PACKAGE_ROOT', 'D64_RUN_ROOT')
    saved_env = {name: os.environ.get(name) for name in env_names}
    try:
        if d64_base is not None:
            os.environ.update({name: str(d64_base) for name in env_names})
        sys.path.insert(0, str(path.parent))
        spec = importlib.util.spec_from_file_location('_harbor_d6_native_judge', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.path[:] = saved_path
        for name, previous in saved.items():
            sys.modules.pop(name, None)
            if previous is not None: sys.modules[name] = previous
        for name, previous in saved_env.items():
            if previous is None: os.environ.pop(name, None)
            else: os.environ[name] = previous


def score_case(*, task, case, source_root, upstream, execution_status, work, public_root=None):
    from caesrbench.harbor.schema import ContractError
    from caesrbench.harbor.tasks.d6 import DEFINITIONS
    from caesrbench.harbor.tasks.d6_artifact import case_paths
    from caesrbench.tasks.d6_common.errors import InvalidPrediction, reference_json, reference_npz
    from caesrbench.tasks.d6_common.metrics import load_version, invalid, region_weights, structure_weights
    root, upstream, work = Path(source_root), Path(upstream), Path(work)
    if task not in DEFINITIONS or execution_status not in (None, 'completed', 'candidate_failed'):
        raise ContractError('Unsupported D6 judge identity/status')
    control, truth = (root/path for path in case_paths(task, case))
    definition = DEFINITIONS[task]
    public = Path(public_root) if public_root is not None else root/definition.public_root
    if task == 'D6.5': control = public/'cases'/case/'inputs.json'
    metric = load_version(public, task)
    if metric != 'c2-observable-v1:'+task:
        raise ContractError('Original frozen metric policy is required')
    base = root/'tasks'/task
    work.mkdir(parents=True, exist_ok=False)
    with native_module(root/definition.scorer, d64_base=base if task == 'D6.4' else None) as module:
        def failed(reason):
            if task == 'D6.1':
                cfg = reference_json(control)
                row = invalid(task, 1024+256*len({e['object_id'] for e in cfg['events']}))
            elif task == 'D6.2':
                weights, _ = region_weights(reference_npz(truth)['xy'])
                row = invalid(task, len(weights), weights=weights)
            elif task == 'D6.3':
                row = invalid(task, 2, weights=[.5, .5])
            elif task == 'D6.4':
                weights = structure_weights(reference_npz(base/'mechanics.npz'))
                row = invalid(task, len(weights), weights=weights)
            else:
                data = reference_json(control)
                weights = module.weights(data['mesh']['rest'], data['mesh']['triangles'])
                row = invalid(task, len(weights), weights=weights)
            return dict(row, valid=False, failure_category='candidate', reason=reason)
        if execution_status == 'candidate_failed':
            row = failed('Execution failed within its admitted resource allowance')
        else:
            try:
                if task == 'D6.1':
                    expected = dict(module.SETTINGS, metric_version=metric, metric_policy='metric_config.json')
                    if reference_json(public/'evaluation.json') != expected:
                        raise ContractError('D6.1 frozen metric settings changed')
                    row = module.score_case(control.parent, upstream/'response.zip', work, public)
                elif task == 'D6.2':
                    row = module.score_prediction(upstream/'prediction', truth, metric_version=metric)
                elif task == 'D6.3':
                    reference = reference_json(truth)
                    try: prediction = json.loads((upstream/'prediction.json').read_text())
                    except (ValueError, OSError) as exc: raise InvalidPrediction('Cannot read prediction JSON') from exc
                    row = module.score(reference, prediction, metric_version=metric)
                elif task == 'D6.4':
                    full = module.evaluate(upstream/'prediction.npz', truth, metric_version=metric)
                    row = dict(full['full'], native_evaluation=full)
                else:
                    row = module.score(control, upstream/'result/trajectory.npz', truth, metric_version=metric)
            except InvalidPrediction as exc:
                row = failed(str(exc))
        if row.get('case_id', case) != case:
            raise ContractError('Original scorer returned a different case')
        row = dict(row, task_id=task, case=case, metric_version=metric)
        # Preserve every original diagnostic; nonfinite native data fails closed.
        json.dumps(row, allow_nan=False)
        return row


def main():
    parser = argparse.ArgumentParser()
    for name in ('task', 'case', 'source-root', 'upstream', 'output'):
        parser.add_argument('--'+name, required=True)
    parser.add_argument('--public-root')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--execution-context', help='Shared ConfigFile projection of authenticated execution status')
    mode.add_argument('--execution-status', choices=('completed', 'candidate_failed'))
    mode.add_argument('--score-collected-output', action='store_true',
        help='Inspect capture only; the shared lifecycle decoder applies execution failure zero')
    args = parser.parse_args()
    status = args.execution_status
    if args.execution_context:
        context = json.loads(Path(args.execution_context).read_text())
        if (context.get('task_id'), context.get('case_id')) != (args.task, args.case) or context.get('execution_status') not in ('completed', 'candidate_failed'):
            raise ValueError('Trusted execution context identity/status mismatch')
        status = context['execution_status']
    output = Path(args.output)
    if output.exists(): raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    row = score_case(task=args.task, case=args.case, source_root=args.source_root,
                     upstream=args.upstream, execution_status=status, public_root=args.public_root,
                     work=output.parent/'diagnostics')
    output.write_text(json.dumps(row, allow_nan=False, indent=2)+'\n')


if __name__ == '__main__':
    main()
