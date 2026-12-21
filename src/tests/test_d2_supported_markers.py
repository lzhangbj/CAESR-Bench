import copy
import json

import numpy as np
import pytest

from caesrbench.tasks.d2_reconstruction import supported_markers as m


def fixture(tmp_path):
    reference = dict(version=m.VERSION, case_sha256='a'*64, coordinate_frame='synthetic-world',
                     units={'position': 'metres', 'time': 'seconds'}, time_basis='nominal-recorded-frame-times',
                     interval=[0., 1.], markers={'A': dict(target_id='object', part_id='base',
                     position_part_m=[1., 0., 0.], observable='physical-marker-center', mapping='qualified-rigid-part-offset')},
                     records=[dict(id=f'f{i}', marker_id='A', target_id='object', time=float(i),
                     position_world_m=[1.+i, 0., 0.], uncertainty_m=.001, quality='qualified-measurement') for i in range(2)],
                     temporal_pairs=[dict(id='pair', start='f0', end='f1')])
    evidence = tmp_path/'synthetic-evidence.txt'
    evidence.write_text('Synthetic test evidence; never an ARCTIC qualification.')
    evidence_row = {'path': evidence.name, 'sha256': __import__('hashlib').sha256(evidence.read_bytes()).hexdigest()}
    receipt = dict(approved=True, case_sha256=reference['case_sha256'], support_sha256=m.support_digest(reference),
                   reviewer='synthetic-unit-test', uncertainty_semantics='combined-position-bound-at-nominal-time',
                   evidence={k: evidence_row for k in ['measurement_quality', 'position_uncertainty', 'timing_uncertainty', 'marker_mapping']})
    write_receipt(reference, receipt, tmp_path)
    return reference, receipt


def write_receipt(reference, receipt, root):
    receipt['support_sha256'] = m.support_digest(reference)
    file = root/'receipt.json'
    file.write_text(json.dumps(receipt))
    reference['qualification_receipt'] = dict(path=file.name, sha256=__import__('hashlib').sha256(file.read_bytes()).hexdigest())


def score(reference, tmp_path, transforms=None, weights=None):
    policy = dict(version=m.POLICY_VERSION, reference_sha256=m.digest(reference),
                  target_weights=weights or {'object': 1.}, position_scale_m=.01, velocity_scale_m_s=.2,
                  kernel='half-credit-squared-excess', missing_prediction='zero', missing_reference='unavailable')
    if transforms is None:
        transforms = {('object', 'base', float(i)): np.eye(4) for i in range(2)}
        transforms[('object', 'base', 1.)][0, 3] = 1.
    return m.score_supported_markers(reference, policy, transforms, evidence_root=tmp_path,
                                    case_sha256='a'*64, reference_sha256=m.digest(reference), policy_sha256=m.digest(policy))


def test_exact_rigid_marker_transform_and_metric_scope(tmp_path):
    ref, _ = fixture(tmp_path)
    out = score(ref, tmp_path)
    assert out['motion']['score'] == out['temporal']['score'] == 1.
    assert out['overall_score'] is None and out['admission_changed'] is False


def test_missing_and_invalid_predictions_cannot_drop_obligations(tmp_path):
    ref, _ = fixture(tmp_path)
    transforms = {('object', 'base', 0.): np.eye(4), ('object', 'base', 1.): np.eye(4)*2}
    out = score(ref, tmp_path, transforms)
    assert out['motion']['score'] == .5
    assert out['motion']['missing_predictions'] == 1
    assert out['temporal']['score'] == 0.
    assert score(ref, tmp_path, {})['motion']['score'] == 0.


def test_missing_reference_target_does_not_renormalize(tmp_path):
    ref, _ = fixture(tmp_path)
    out = score(ref, tmp_path, weights={'object': .5, 'left_hand': .5})
    assert out['motion']['score'] is None
    assert out['motion']['reference_weight_coverage'] == .5
    assert out['motion']['missing_reference_targets'] == ['left_hand']


@pytest.mark.parametrize('fault', ['unapproved', 'missing_quality_evidence', 'changed_evidence', 'changed_support',
                                  'unknown_quality', 'unknown_uncertainty', 'fitted_skin_mapping', 'duplicate',
                                  'reversed_pair', 'wrong_target'])
def test_fail_closed_qualification(tmp_path, fault):
    ref, receipt = fixture(tmp_path)
    if fault == 'unapproved': receipt['approved'] = False
    if fault == 'missing_quality_evidence': del receipt['evidence']['measurement_quality']
    if fault == 'changed_evidence': (tmp_path/'synthetic-evidence.txt').write_text('Changed')
    if fault == 'unknown_quality': ref['records'][0]['quality'] = 'finite-only'
    if fault == 'unknown_uncertainty': ref['records'][0]['uncertainty_m'] = None
    if fault == 'fitted_skin_mapping': ref['markers']['A']['mapping'] = 'smplx-vertex-as-mano'
    if fault == 'duplicate': ref['records'].append(copy.deepcopy(ref['records'][0]))
    if fault == 'reversed_pair': ref['temporal_pairs'][0].update(start='f1', end='f0')
    if fault == 'wrong_target': ref['records'][0]['target_id'] = 'hand'
    write_receipt(ref, receipt, tmp_path)
    if fault == 'changed_support': ref['records'][0]['position_world_m'][0] += 1.
    with pytest.raises(ValueError): score(ref, tmp_path)


def test_temporal_uncertainty_propagates_endpoint_bounds(tmp_path):
    ref, receipt = fixture(tmp_path)
    ref['records'][0]['uncertainty_m'] = .003
    ref['records'][1]['uncertainty_m'] = .007
    write_receipt(ref, receipt, tmp_path)
    assert score(ref, tmp_path)['temporal_pairs'][0]['uncertainty_m_s'] == pytest.approx(.01)


def test_reference_and_policy_hashes_are_required(tmp_path):
    ref, _ = fixture(tmp_path)
    with pytest.raises(ValueError, match='checksum'):
        m.score_supported_markers(ref, {}, {}, evidence_root=tmp_path, case_sha256='a'*64,
                                  reference_sha256='b'*64, policy_sha256=m.digest({}))


def test_diagnostic_frozen_shifted_and_missing_controls():
    observed = np.array([[[0., 0., 0.]], [[.1, 0., 0.]], [[.2, 0., 0.]]])
    run = lambda p: m.diagnose_marker_arrays(observed, p, [0., .5, 1.], ['object'], {'object': 1.})
    perfect = run(observed)
    frozen = run(np.broadcast_to(observed[:1], observed.shape))
    shifted = run(observed + [.1, 0., 0.])
    missing = run(np.full_like(observed, np.nan))
    assert perfect['motion']['score'] == perfect['temporal']['score'] == 1.
    assert frozen['motion']['score'] < .34 and frozen['temporal']['score'] == pytest.approx(.5)
    assert shifted['motion']['score'] < 1e-20 and shifted['temporal']['score'] == pytest.approx(1.)
    assert missing['motion']['score'] == missing['temporal']['score'] == 0.
    assert missing['motion']['required_records'] == 3
    assert missing['temporal']['required_records'] == 2
    assert perfect['engineering_only'] and not perfect['qualified']


@pytest.mark.parametrize('times', [[0., 0.], [1., 0.], [0., float('nan')]])
def test_diagnostic_invalid_time_rejected(times):
    with pytest.raises(ValueError):
        m.diagnose_marker_arrays(np.zeros((2, 1, 3)), np.zeros((2, 1, 3)), times, ['object'], {'object': 1.})


def test_rotation_uses_explicit_marker_center_not_part_origin(tmp_path):
    ref, receipt = fixture(tmp_path)
    for row in ref['records']: row['position_world_m'] = [0., 1., 0.]
    write_receipt(ref, receipt, tmp_path)
    transform = np.array([[0., -1., 0., 0.], [1., 0., 0., 0.], [0., 0., 1., 0.], [0., 0., 0., 1.]])
    transforms = {('object', 'base', float(i)): transform for i in range(2)}
    assert score(ref, tmp_path, transforms)['motion']['score'] == 1.
