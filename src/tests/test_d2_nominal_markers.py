import copy
import hashlib
import json

import numpy as np
import pytest

from caesrbench.tasks.d2_reconstruction import supported_markers as m


def save(root, name, value):
    path = root/name
    path.write_text(json.dumps(value, allow_nan=False))
    return dict(path=name, sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def reapprove(reference, root):
    reference['observation_receipt'] = save(root, 'observation.json', dict(
        version='d2-nominal-marker-observation-receipt-v1', approved=True, scope=m.NOMINAL_SCOPE,
        case_sha256='c'*64, support_sha256=m.nominal_support_digest(reference),
        physical_measurement_accuracy_qualified=False, authority='synthetic-test'))


def fixture(root):
    frames = np.arange(10, 16)
    values = np.zeros((6, 2, 3)); values[:, :, 0] = np.arange(6)[:, None]*.01
    np.savez(root/'arrays.npz', source_frames=frames, positions=values, labels=np.array(['A', 'B']))
    arrays = dict(path='arrays.npz', sha256=hashlib.sha256((root/'arrays.npz').read_bytes()).hexdigest())
    public = save(root, 'public.json', [{'time': 0.}, {'time': 1.5}])
    source = save(root, 'source.json', dict(array_sha256=arrays['sha256'], scope=m.NOMINAL_SCOPE,
                                          native_archive_sha256='a'*64, native_member_sha256='b'*64))
    reference = dict(version=m.NOMINAL_REFERENCE_VERSION, scope=m.NOMINAL_SCOPE, case_sha256='c'*64,
        coordinate_frame='synthetic-world', units={'position': 'metres', 'time': 'nominal-seconds'},
        time_axis=dict(basis='nominal-source-frame-index', origin_source_frame=10, frames_per_second=2., source_frames=frames.tolist()),
        processing_disclosure=dict(coordinates='released-processed-marker-centers', filtering='unknown', gap_filling='unknown',
                                   physical_error_bound='not-asserted', acquisition_clock_accuracy='not-asserted'),
        source_arrays=arrays, source_provenance=source, public_observations=public, public_source_frames=[10, 13],
        markers={label:dict(target_id=target, source_label=label, positions_key='positions', labels_key='labels', column=j)
                 for j, (label,target) in enumerate([('A','object'),('B','hand')])},
        records=[dict(id=f'{label}_{frame}', marker_id=label, target_id=target, source_frame=int(frame), time=i/2,
                      position_world_m=values[i,j].tolist(), split='public' if frame in [10,13] else 'heldout')
                 for i,frame in enumerate(frames) for j,(label,target) in enumerate([('A','object'),('B','hand')])])
    reapprove(reference, root)
    return reference


def validate(reference, root):
    return m.validate_nominal_marker_reference(reference, evidence_root=root, case_sha256='c'*64, reference_sha256=m.digest(reference))


def score(reference, root, predictions, *, qualified_attachments=False, weights=None):
    policy = dict(version=m.NOMINAL_POLICY_VERSION, scope=m.NOMINAL_SCOPE, reference_sha256=m.digest(reference),
                  target_weights=weights or {'object':.5,'hand':.5}, evaluation_split='heldout', position_scale_m=.01,
                  velocity_scale_m_s=.2, metric_deadband_m=0., deadband_semantics='metric-choice-not-physical-uncertainty',
                  temporal='adjacent-selected-frame-secants-per-marker', missing_prediction='zero', missing_attachment='unavailable')
    attachments = dict(version=m.NOMINAL_ATTACHMENT_VERSION, reference_sha256=m.digest(reference),
                       markers={key:dict(status='unavailable',reason='Unknown physical attachment') for key in reference['markers']})
    if qualified_attachments:
        evidence=save(root,'synthetic_attachment_evidence.json',{'synthetic_fixture_only':True})
        for key, marker in reference['markers'].items():
            receipt=save(root,f'attachment_{key}.json',dict(approved=True, marker_id=key,target_id=marker['target_id'],
                reference_sha256=m.digest(reference),adapter_id='synthetic-known-center',observable='physical-marker-center',
                coordinate_frame='synthetic-world',geometry_and_offset_evidence=evidence))
            attachments['markers'][key]=dict(status='qualified',adapter_id='synthetic-known-center',receipt=receipt)
    return m.score_nominal_markers(reference, policy, predictions, attachments,evidence_root=root,case_sha256='c'*64,
        reference_sha256=m.digest(reference),policy_sha256=m.digest(policy),attachments_sha256=m.digest(attachments))


def test_unknown_processing_is_allowed_without_physical_accuracy_claim(tmp_path):
    result=validate(fixture(tmp_path),tmp_path)
    assert result['observation_reference_qualified'] is True
    assert result['physical_measurement_accuracy_qualified'] is False
    assert result['prediction_attachment_qualified'] is False
    assert result['public_frames']==2 and result['heldout_frames']==4


@pytest.mark.parametrize('fault',['coordinate','time','units','label','target','frame','duplicate','split','public_split','processing'])
def test_nominal_source_frame_identity_and_scope_are_enforced(tmp_path,fault):
    ref=fixture(tmp_path)
    if fault=='coordinate':ref['records'][0]['position_world_m'][0]+=.001
    if fault=='time':ref['records'][0]['time']+=.01
    if fault=='units':ref['units']['position']='millimetres'
    if fault=='label':ref['markers']['A']['source_label']='Not-A'
    if fault=='target':ref['records'][0]['target_id']='hand'
    if fault=='frame':ref['records'][0]['source_frame']=9
    if fault=='duplicate':ref['records'][1]=copy.deepcopy(ref['records'][0])
    if fault=='split':ref['records'][0]['split']='heldout'
    if fault=='public_split':ref['public_source_frames']=[10]
    if fault=='processing':ref['processing_disclosure']['physical_error_bound']='zero'
    reapprove(ref,tmp_path)
    with pytest.raises(ValueError):validate(ref,tmp_path)


def test_source_array_tampering_is_rejected(tmp_path):
    ref=fixture(tmp_path)
    (tmp_path/'arrays.npz').write_bytes(b'changed')
    with pytest.raises(ValueError,match='hash'):validate(ref,tmp_path)


def test_observation_qualification_does_not_invent_attachment(tmp_path):
    ref=fixture(tmp_path)
    result=score(ref,tmp_path,{row['id']:row['position_world_m'] for row in ref['records']})
    assert result['observation_reference_qualified'] is True
    assert result['prediction_attachment_qualified'] is False
    assert result['motion']['score'] is result['temporal']['score'] is None
    assert result['missing_attachment_markers']==['A','B']


def test_missing_predictions_zero_after_attachment_is_qualified(tmp_path):
    ref=fixture(tmp_path);result=score(ref,tmp_path,{},qualified_attachments=True)
    assert result['motion']['score']==result['temporal']['score']==0.
    assert result['motion']['missing_predictions']==8
    assert result['selected_temporal_pairs']==6


def test_nominal_agreement_uses_metric_deadband_not_physical_uncertainty(tmp_path):
    ref=fixture(tmp_path)
    predictions={row['id']:row['position_world_m'] for row in ref['records']}
    result=score(ref,tmp_path,predictions,qualified_attachments=True)
    assert result['motion']['score']==result['temporal']['score']==1.
    assert result['physical_measurement_accuracy_qualified'] is False
    assert all('uncertainty_m_s' not in row for row in result['temporal_pairs'])
    assert all(row['metric_deadband_m_s']==0 for row in result['temporal_pairs'])


def test_nominal_reference_is_not_accepted_by_strict_physical_consumer(tmp_path):
    with pytest.raises(ValueError,match='schema'):
        m.validate_marker_reference(fixture(tmp_path),evidence_root=tmp_path,case_sha256='c'*64)


def test_nominal_policy_cannot_silently_drop_a_target(tmp_path):
    with pytest.raises(ValueError,match='complete declared target'):
        score(fixture(tmp_path),tmp_path,{},weights={'object':1.})
