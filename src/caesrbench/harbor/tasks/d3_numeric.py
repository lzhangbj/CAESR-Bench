"""Trusted numeric-only D3 entrypoint; launch under the selected bound runtime.

The shared controller supplies the original stage policy and verified captures.
This module never opens a submitted blend, allocates resources, or owns a clock.
CUDA worker transformation remains a runtime dependency. Declared pairing is
produced by the task capture wrapper and authenticated through shared data plans.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


def trusted_native(record, config):
    if 'accepted_files' not in config:  # historical typed-helper fixture compatibility
        if record['package'] != config['accepted_receipt']:
            raise ValueError('Captured package differs from accepted submission')
        return record['package']
    import runpy
    check = runpy.run_path(str(Path(__file__).with_name('d3_capture.py')))['check_native_receipt']
    return check(record['package'], config['accepted_files'], config['contract']['task_id'])


def paired_binding(config, *, capture, geometry):
    from caesrbench.tasks.c1_scoring import digest
    from caesrbench.tasks.d3_construction.evaluation import load_capture
    from caesrbench.tasks.d3_construction.reference_package import sha
    record, _ = load_capture(geometry)
    native = trusted_native(record, config)
    if record['contract_sha256'] != config['contract_sha256']:
        raise ValueError('Geometry/public contract mismatch')
    policy = config['contract']['category_scoring']['reference_appearance_policy']
    expected = dict(policy_sha256=digest(policy), reference_manifest_sha256=config['reference_manifest_sha256'],
        accepted_artifact_sha256=native['files']['scene.blend']['sha256'], mapping_sha256=native['files']['mapping.json']['sha256'],
        capture_manifest_sha256=sha(Path(capture) / 'capture_manifest.json'),
        alignment_manifest_sha256=sha(Path(capture) / 'alignment_manifest.json'),
        render_schedule_sha256=digest(dict(geometry=config['task_metrics']['evaluation_schedule'], appearance=policy)),
        source_identity=config['source_identity'])
    supplied = json.loads(Path(config['pairing_binding']).read_text())
    if supplied != expected:
        raise ValueError('Paired appearance binding differs from trusted geometry/static identities')
    return expected


def evaluate(config, *, capture: Path, reference: Path, geometry: Path | None = None):
    spec = config['contract']
    if 'component_capture' in config:
        if spec['task_id']!='D3.2' or geometry is None or 'separate_capture' in config:
            raise ValueError('Explicit D3.2 paired context required')
        from caesrbench.harbor.d3_component_capture_job import verify_pairing, _exact
        proof=config['component_capture']
        _exact(proof['job']['contract'],spec)
        _exact(proof['job']['evaluation_schedule'],config['task_metrics']['evaluation_schedule'])
        verify_pairing(proof,capture=capture,geometry=geometry,binding_path=config['pairing_binding'],
            accepted_files=config['accepted_files'])
    if 'separate_capture' in config:
        if spec['task_id'] != 'D3.4': raise ValueError('Separate numeric context is native D3.4 only')
        from caesrbench.harbor.d3_capture_job import verify_capture_sidecar, _exact
        proof = config['separate_capture']
        _exact(proof['job']['contract'],spec)
        _exact(proof['job']['evaluation_schedule'],config['task_metrics']['evaluation_schedule'])
        verify_capture_sidecar(capture,proof['sidecar_path'],sidecar_sha256=proof['sidecar_sha256'],
            context_path=proof['context_path'],context_sha256=proof['context_sha256'],
            job=proof['job'],accepted_files=config['accepted_files'])
    if spec['task_id'] in ('D3.1', 'D3.2'):
        if geometry is None:
            raise ValueError('Fixed-component judge requires verified geometry and appearance captures')
        from caesrbench.tasks.d3_construction.reference_appearance_judge import judge
        try:
            binding = paired_binding(config, capture=capture, geometry=geometry) if 'pairing_binding' in config else config['appearance_binding']
            return judge(geometry_capture=geometry, spec=spec,
                geometry_policy=config['task_metrics'], reference_root=reference,
                capture_root=capture, binding=binding,
                expected_binding=binding, require_qualified=not config['experimental'])
        except (ValueError, KeyError, TypeError, OSError) as exc:
            # Original component stage reports failure as incomplete, never zero.
            return dict(evaluation_status='incomplete', score=None, experimental_score=None,
                        coverage_complete=False, error_type=type(exc).__name__, reason=str(exc))
    from caesrbench.tasks.d3_construction.evaluation import load_capture
    from caesrbench.tasks.d3_construction.judging import evaluate_diagnostics, validate_reference
    record, _ = load_capture(reference)
    if record['contract_sha256'] != config['contract_sha256']:
        raise ValueError('Reference/public contract mismatch')
    if config['canonical_rig_required'] and not record.get('canonical_rig_audit', {}).get('passed'):
        raise ValueError('Invalid canonical reference rig')
    # Trusted reference errors must escape, never become candidate zeroes.
    validate_reference(reference, spec, config['task_metrics'], config['samples'])
    try:
        # New public submission caps must not enlarge D3.4's native parser cap.
        # This task-owned guard runs before the frozen scorer's package-coupled check.
        parser_limits = {'max_bytes': 256 * 1024**2} if spec['task_id'] == 'D3.4' else {}
        actual, _ = load_capture(capture, **parser_limits)
        trusted_native(actual, config)
        return evaluate_diagnostics(capture, reference, samples=config['samples'],
            task_policy=config['task_metrics'], contract=spec, visual_review=config.get('visual_review'))
    except (ValueError, KeyError, TypeError, OSError) as exc:
        # Preserve the original source exception report; no numeric reward here.
        return dict(status='invalid_submission', reason=str(exc), candidate_score=0.,
                    candidate_success=False, official_score=None, benchmark_eligible=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--capture', type=Path, required=True)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--geometry', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    # A fresh isolated interpreter avoids mixing the fixed component with main src.
    sys.path.insert(0, str(args.runtime))
    result = evaluate(json.loads(args.config.read_text()), capture=args.capture,
                      reference=args.reference, geometry=args.geometry)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write('\n')


if __name__ == '__main__':
    main()
