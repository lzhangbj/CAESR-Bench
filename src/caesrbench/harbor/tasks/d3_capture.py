"""Trusted D3 capture entry and declared-only pairing, within the capture deadline.

No scheduler, clock, pose search or renderer fallback. The selected original
worker runs inside the shared isolated Blender stage; the judge never sees blend.
"""
import ast
import hashlib
import json
from pathlib import Path
import shutil
import sys


def check_native_receipt(receipt, accepted_files, task):
    expected = {r['path']: r['sha256'] for r in accepted_files}
    if (len(expected) != len(accepted_files) or set(expected) != {'scene.blend', 'mapping.json', 'summary.md'}
            or receipt.get('version') != 'd3-native-artifact-v2' or receipt.get('task_id') != task
            or {k: v['sha256'] for k, v in receipt['files'].items()} != expected):
        raise ValueError('Native capture package differs from trusted accepted files')
    return receipt


def declared_helpers(path, expected_sha):
    """Load only three pinned pure functions, excluding the hosted launcher imports."""
    path = Path(path)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError('Pinned component pairing source changed')
    from caesrbench.tasks.c1_scoring import digest
    from caesrbench.tasks.d3_construction.reference_appearance_policy import AppearanceError
    from caesrbench.tasks.d3_construction.reference_capture_io import load_manifest, load_arrays
    from caesrbench.tasks.d3_construction.reference_package import sha, write
    from caesrbench.domains.construction_component_capture import ALIGNMENT_VIEWS
    names = {'checked_capture', 'declared_fits', 'merge_captures'}
    nodes = [node for node in ast.parse(raw).body if isinstance(node, ast.FunctionDef) and node.name in names]
    if {node.name for node in nodes} != names:
        raise ValueError('Missing selected original pairing function')
    namespace = dict(Path=Path, shutil=shutil, digest=digest, AppearanceError=AppearanceError,
        load_manifest=load_manifest, load_arrays=load_arrays, sha=sha, write=write, ALIGNMENT_VIEWS=ALIGNMENT_VIEWS)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), 'exec'), namespace)
    return {name: namespace[name] for name in names}


def pair_declared(config, raw_capture, geometry, output, native):
    """Pair accepted geometry and declared appearance; original numeric rules intact."""
    from caesrbench.tasks.c1_scoring import digest
    from caesrbench.tasks.d3_construction.reference_package import sha, write
    spec = config['job']['contract']
    policy = spec['category_scoring']['reference_appearance_policy']
    if (config['job']['purpose'] != 'declared' or policy['alignment']['rotation_optimization'] is not False
            or policy['alignment']['dense_refinement']['enabled_categories'] != []):
        raise ValueError('Only fixed declared orientation without fit/refinement is enabled')
    geometry_record = json.loads((Path(geometry) / 'capture.json').read_text())
    if (geometry_record['package'] != native or geometry_record['task_id'] != spec['task_id']
            or geometry_record['contract_sha256'] != hashlib.sha256(json.dumps(spec, sort_keys=True, allow_nan=False).encode()).hexdigest()):
        raise ValueError('Geometry capture contract/accepted identity mismatch')
    helper = declared_helpers(config['pairing_source'], config['pairing_source_sha256'])
    job = dict(config['job'], accepted_receipt=native)
    captures = helper['checked_capture'](raw_capture, policy, native, job)
    fits = helper['declared_fits'](policy, captures)
    appearance = Path(output) / 'appearance'
    helper['merge_captures'](policy, {key: (raw_capture, captures) for key in fits}, appearance)
    write(appearance / 'alignment_manifest.json', dict(coarse=fits, dense={}, policy_sha256=digest(policy)))
    binding = dict(policy_sha256=digest(policy), reference_manifest_sha256=config['reference_manifest_sha256'],
        accepted_artifact_sha256=native['files']['scene.blend']['sha256'],
        mapping_sha256=native['files']['mapping.json']['sha256'],
        capture_manifest_sha256=sha(appearance / 'capture_manifest.json'),
        alignment_manifest_sha256=sha(appearance / 'alignment_manifest.json'),
        render_schedule_sha256=digest(dict(geometry=config['job']['evaluation_schedule'], appearance=policy)),
        source_identity=config['source_identity'])
    write(Path(output) / 'binding.json', binding)
    return binding


def prepare_capture_job(config, *, trusted_context=None, component_context=None):
    """Prepare only package identity; never run Blender/capture here."""
    from caesrbench.domains.construction_artifact import inspect_package
    original = config['job']
    if component_context is not None:
        if trusted_context is not None or original.get('submission_mode') is not None:
            raise ValueError('Component context cannot mix native policy mode')
        from caesrbench.harbor.d3_component_capture_job import inspect_component_package
        kind='appearance' if original.get('reference_appearance_capture') else 'geometry'
        output=str(Path(config['output'])/'raw') if kind=='appearance' else config['output']
        native,_=inspect_component_package(config['submission'],original,output,
            stage_kind=kind,trusted_context=component_context)
        job=dict(original,accepted_receipt=native)
    elif original.get('submission_mode') is not None:
        from caesrbench.harbor.d3_capture_job import MODE, load_context, inspect_capture_package
        if original['submission_mode'] != MODE or trusted_context is None:
            raise ValueError('Separate capture requires explicit trusted launch context')
        _, data, _, _ = load_context(*trusted_context)
        job = (dict(original, accepted_receipt=json.loads(data['native_receipt']))
               if 'native_receipt' in data else dict(original))
        native, _, _ = inspect_capture_package(config['submission'],job,config['output'],
            context_path=trusted_context[0],context_sha256=trusted_context[1])
        job = dict(job, accepted_receipt=native)
    else:
        if trusted_context is not None:
            raise ValueError('Separate context cannot change a legacy capture job')
        native, _ = inspect_package(config['submission'], original['contract'])
        job = dict(original, accepted_receipt=native)
    check_native_receipt(native, config['accepted_files'], original['contract']['task_id'])
    return job, native


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--separate-context', type=Path)
    parser.add_argument('--separate-context-sha256')
    parser.add_argument('--component-context', type=Path)
    parser.add_argument('--component-context-sha256')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else None)
    sys.path.insert(0, args.runtime)
    config = json.loads(args.config.read_text())
    if (args.separate_context is None) != (args.separate_context_sha256 is None):
        raise ValueError('Both trusted capture context path and SHA are required')
    trusted_context = ((str(args.separate_context),args.separate_context_sha256)
                       if args.separate_context is not None else None)
    if (args.component_context is None)!=(args.component_context_sha256 is None):
        raise ValueError('Both component context path and SHA required')
    component_context=((str(args.component_context),args.component_context_sha256) if args.component_context else None)
    job, native = prepare_capture_job(config,trusted_context=trusted_context,component_context=component_context)
    output = Path(config['output'])
    if job.get('reference_appearance_capture'):
        from caesrbench.domains.construction_reference_worker import capture
        output.mkdir(parents=True, exist_ok=False)
        raw_capture = output / 'raw'
        if component_context is None:
            capture(config['submission'], job, raw_capture)
        else:
            capture(config['submission'],job,raw_capture,trusted_context=component_context)
        pair_declared(config, raw_capture, config['geometry'], output, native)
        if component_context is not None:
            from caesrbench.harbor.d3_component_capture_job import finish_pairing
            finish_pairing(component_context,job,native,output=str(output))
        # Own intermediate copy only. Shared controller retains/authenticates paired outputs.
        shutil.rmtree(raw_capture)
    else:
        from caesrbench.domains.construction_worker import main as original_capture
        # Original main reads a job file. It is task scratch under the shared output parent.
        output.parent.mkdir(parents=True, exist_ok=True)
        job_path = output.parent / (output.name + '-native-job.json')
        with job_path.open('x') as stream:
            json.dump(job, stream, allow_nan=False)
        sys.argv = ['construction_worker', '--', '--package', config['submission'],
                    '--job', str(job_path), '--output', str(output)]
        if component_context is not None:
            original_capture(trusted_context=component_context)
        elif trusted_context is None:
            original_capture()
        else:
            original_capture(trusted_context=trusted_context)


if __name__ == '__main__':
    main()
