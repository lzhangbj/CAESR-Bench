"""Image-supported engineering results remain separate from official admission."""
import json

import pytest

from caesrbench.runtime import d2_reconstruction_pilot as pilot
from caesrbench.tasks.d2_reconstruction.supported_policy import IMAGE_VERSION


def record():
    return dict(status='evaluated',development_cleanup_confirmed=True,
        expected_metric_version=IMAGE_VERSION,build=dict(cleanup_confirmed=True),
        judge=dict(cleanup_confirmed=True,scores=dict(metric_version=IMAGE_VERSION,
            overall_score=56.,qualified=False,official_run_qualified=False)))


def test_finalizer_accepts_declared_image_metric_only_as_engineering():
    r=record();pilot.finalize(r)
    assert r['overall_score']==56.
    assert r['official_run'] is False and r['benchmark_eligible'] is False


def test_finalizer_does_not_accept_an_arbitrary_supported_metric_swap():
    r=record();r['judge']['scores']['metric_version']='d2-supported-observations-v2'
    with pytest.raises(ValueError,match='Unexpected reconstruction judge metric'):pilot.finalize(r)
    r=record();r.pop('expected_metric_version')
    with pytest.raises(ValueError,match='Unexpected reconstruction judge metric'):pilot.finalize(r)


def test_finite_image_score_does_not_bypass_official_admission():
    r=record()
    with pytest.raises(ValueError,match='lacks release admission'):pilot.finalize(r,admitted_mode='official')


def test_image_policy_operational_prompt_does_not_inherit_3d_scales(tmp_path):
    from caesrbench.tasks.d2_reconstruction.synthetic import prepare_case
    case=prepare_case(tmp_path/'case',resolution=16,renderer='cpu-triangle-fixture-v1')
    scales=dict(landmark_px=5.,landmark_velocity_px_s=20.,rgb=.1)
    (case/'public/scoring_policy.json').write_text(json.dumps(dict(version=IMAGE_VERSION,scales=scales)))
    output=tmp_path/'operational'
    pilot.operational_public(case,output,'D2.4',600)
    text=(output/'TASK.md').read_text().split('Effective scoring scales (including inherited defaults):')[1]
    disclosed=json.loads(text.split('```json\n')[1].split('```')[0])
    assert disclosed==scales
