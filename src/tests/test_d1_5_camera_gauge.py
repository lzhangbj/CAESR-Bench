"""D1.5 camera gauge must preserve errors and use neither geometry nor hidden views."""
import copy
import json
import numpy as np
import pytest
from scipy.spatial.transform import Rotation
from caesrbench.tasks.d1_5_street.registration import align_input_cameras
from caesrbench.tasks.d1_common.camera_metrics import measure_cameras


def rig():
    rows=[]
    for i in range(16):
        pose=np.eye(4);pose[:3,3]=[i*.2,.1*(i%3),.05*(i%4)]
        pose[:3,:3]=Rotation.from_rotvec([.01*i,.02*i,-.01*i]).as_matrix()
        rows.append(dict(id=f'i{i:02}',world_from_camera=pose.tolist(),width=64,height=64,
                         fx=50.,fy=50.,cx=32.,cy=32.,skew=0.,distortion=[0.]*5))
    return rows


def test_bad_camera_excluded_from_fit_but_not_measurement():
    refs=rig();estimates=copy.deepcopy(refs)
    estimates[0]['world_from_camera'][0][3]+=100
    estimates[0]['fx']*=1.2
    fitted=align_input_cameras(estimates[::-1],refs)
    assert fitted['scale']==pytest.approx(1)
    assert np.allclose(fitted['translation'],0,atol=1e-10)
    assert fitted['excluded_camera_ids']==['i00']
    errors=measure_cameras(estimates,refs,fitted,10.)
    assert len(errors)==16
    assert errors[0]['center_error']==pytest.approx(100)
    assert errors[0]['focal_relative_error']==pytest.approx(.1)
    assert errors[0]['alignment_basis']=='input_camera_poses'
    assert errors[0]['independent_of_registration'] is False


def test_intrinsics_do_not_change_gauge():
    refs=rig();estimates=copy.deepcopy(refs)
    for c in estimates:c['fx']*=1.4;c['fy']*=1.4
    fitted=align_input_cameras(estimates,refs)
    assert np.allclose(fitted['rotation'],np.eye(3),atol=1e-10)
    assert fitted['scale']==pytest.approx(1)
    assert all(row['focal_relative_error']==pytest.approx(.4)
               for row in measure_cameras(estimates,refs,fitted,10.))


@pytest.mark.parametrize('bad',['duplicate','missing','collapsed','reflection','nonfinite'])
def test_invalid_camera_rigs_have_explicit_errors(bad):
    refs=rig();estimates=copy.deepcopy(refs)
    if bad=='duplicate':estimates[0]['id']=estimates[1]['id']
    elif bad=='missing':estimates.pop()
    elif bad=='collapsed':
        for c in estimates:
            for axis in range(3):c['world_from_camera'][axis][3]=0
    elif bad=='reflection':estimates[0]['world_from_camera'][0][0]=-1
    else:estimates[0]['world_from_camera'][0][3]=float('nan')
    with pytest.raises(ValueError):align_input_cameras(estimates,refs)


def test_judge_gauge_does_not_use_geometry_or_hidden_cameras(tmp_path,monkeypatch):
    from caesrbench.tasks.d1_5_street import native_judge
    refs=rig();meta=dict(cameras=dict(inputs=refs,hidden=[dict(refs[0],id='h00')]),normalization_scale=10.)
    monkeypatch.setattr(native_judge,'load_reference',lambda case:(meta,{}))
    case=tmp_path/'case';(case/'public').mkdir(parents=True)
    (case/'public/task_profile.json').write_text(json.dumps(dict(image_sizes={c['id']:[64,64] for c in refs})))
    inspection=tmp_path/'inspection';inspection.mkdir()
    (inspection/'receipt.json').write_text(json.dumps(dict(cameras=[{k:v for k,v in c.items() if k not in ('width','height')} for c in refs],scene_sha256='a'*64)))
    np.savez_compressed(inspection/'geometry.npz',points=np.random.default_rng(1).normal(size=(30,3)))
    native_judge.align(case,inspection,tmp_path/'a')
    first=json.loads((tmp_path/'a/alignment.json').read_text())
    meta['cameras']['hidden'][0]=copy.deepcopy(meta['cameras']['hidden'][0])
    meta['cameras']['hidden'][0]['world_from_camera'][0][3]+=900
    np.savez_compressed(inspection/'geometry.npz',points=np.random.default_rng(2).normal(size=(30,3))*100)
    native_judge.align(case,inspection,tmp_path/'b')
    second=json.loads((tmp_path/'b/alignment.json').read_text())
    assert first['alignment']==second['alignment']
    assert first['camera_diagnostics']==second['camera_diagnostics']
    assert first['alignment']['uses_hidden_cameras'] is False
    query=json.loads((tmp_path/'b/query/job.json').read_text())
    assert len(query['cameras'])==17
    assert all(c['render_rgb']==c['id'].startswith('h') for c in query['cameras'])


def test_inspection_stage_ships_render_sampler_without_private_registration():
    from caesrbench.runtime.d1_5_evaluation import phase_runtime
    files=phase_runtime('inspect')
    assert 'caesrbench/domains/native_geometry.py' in files
    assert 'caesrbench/tasks/d1_5_street/registration.py' not in files
    assert 'caesrbench/tasks/d1_common/camera_metrics.py' not in files


def test_broken_reference_rig_is_not_invalid_submission(tmp_path,monkeypatch):
    from caesrbench.tasks.d1_5_street import native_judge
    estimates=rig();refs=copy.deepcopy(estimates)
    for c in refs:
        for axis in range(3):c['world_from_camera'][axis][3]=0
    meta=dict(cameras=dict(inputs=refs,hidden=[]),normalization_scale=10.)
    monkeypatch.setattr(native_judge,'load_reference',lambda case:(meta,{}))
    inspection=tmp_path/'inspection';inspection.mkdir()
    cameras=[{k:v for k,v in c.items() if k not in ('width','height')} for c in estimates]
    (inspection/'receipt.json').write_text(json.dumps(dict(cameras=cameras,scene_sha256='a'*64)))
    np.savez_compressed(inspection/'geometry.npz',points=np.ones((3,3)))
    with pytest.raises(ValueError,match='reference') as error:
        native_judge.align(tmp_path,inspection,tmp_path/'out')
    assert not isinstance(error.value,native_judge.InvalidSubmission)
