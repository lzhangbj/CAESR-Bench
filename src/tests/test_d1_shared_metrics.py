"""Cross-task score policy, missing evidence, invariance and depth transport controls."""
import copy
import math
import zipfile
import io

import numpy as np
import pytest

from caesrbench.tasks.d1_common.metrics import (GEOMETRY_FRACTIONS, VERSION,
    appearance_score, measure_appearance, aggregate_appearance, geometry_bands)
from caesrbench.tasks.d1_3_rigid_objects.depth import read_depth, score_depth
from caesrbench.tasks.d1_4_multi_human.body import evaluate_bodies


def test_shared_bands_and_reference_scale_invariance():
    from caesrbench.tasks.d1_1_primitive_scene.evaluation import surface_scores
    from caesrbench.tasks.d1_5_street.scoring import GEOMETRY_BANDS
    assert GEOMETRY_FRACTIONS == GEOMETRY_BANDS == (.0025,.005,.01)
    expected = np.mean(np.exp(-.005/np.asarray(GEOMETRY_FRACTIONS)))
    for scale in (.001,1.,1000.):
        np.testing.assert_allclose(geometry_bands(scale)/scale,GEOMETRY_FRACTIONS)
        assert surface_scores([.005*scale],[.005*scale],scale)['multiscale_soft_f_score'] == pytest.approx(expected)
    for scale in (0,-1,float('nan'),float('inf')):
        with pytest.raises(ValueError): geometry_bands(scale)


def test_common_appearance_each_factor_contributes_and_masks_are_reference_only():
    assert appearance_score(1.,0.,0.) == 1
    assert appearance_score(-.1,0.,0.) == 0
    perfect = (1.,0.,0.)
    for bad in ((.5,0.,0.),(1.,.25,0.),(1.,0.,.25)):
        assert 0 < appearance_score(*bad) < appearance_score(*perfect)
    ref = np.random.default_rng(219).random((64,64,3))
    mask = np.zeros((64,64),bool);mask[12:52,12:52]=True
    changed=ref.copy();changed[~mask]=0
    identity=measure_appearance(ref,changed,mask)
    assert identity['score'] == pytest.approx(1.)
    changed[mask]=0
    missing=measure_appearance(ref,changed,mask)
    assert missing['score'] < 1 and missing['reference_pixels'] == mask.sum()
    assert missing['lpips']['value'] > 0 and missing['rgb_mae'] > 0
    assert measure_appearance(ref,ref)['score'] == pytest.approx(1.)
    assert measure_appearance(ref,changed)['score'] < 1 # Whole-scene task includes background.


def test_appearance_aggregation_requires_all_metrics_not_legacy_rgb():
    row=dict(profile=VERSION,ssim=.8,lpips=dict(value=.2),rgb_mae=.1)
    assert aggregate_appearance([row,row])['score'] == appearance_score(.8,.2,.1)
    with pytest.raises(ValueError): aggregate_appearance([dict(rgb_mae=0.)])
    with pytest.raises(ValueError): aggregate_appearance([row],[0])
    for key,value in [('ssim',float('nan')),('ssim',1.1),('rgb_mae',-1)]:
        bad=copy.deepcopy(row);bad[key]=value
        with pytest.raises(ValueError): aggregate_appearance([bad,row])


def test_d11_table_appearance_has_fixed_weight_and_background_is_excluded():
    from caesrbench.tasks.d1_1_primitive_scene.evaluation import visual_scores,reconstruction_score
    rgb=np.full((48,48,3),.5);labels=np.zeros((48,48),int)
    labels[8:24,8:40]=2;labels[24:40,8:40]=1
    support=labels>0;z=support.astype(float)
    def run(pred):
        view=visual_scores(rgb,pred,z,z,labels,support,np.ones_like(z)*2,1)
        return reconstruction_score({'objects':{'multiscale_soft_f_score':1.}},[view])
    exact,parts=run(rgb);assert exact==100
    pred=rgb.copy();pred[labels==0]=0
    assert run(pred)[0]==100
    pred[labels==1]=0
    score,parts=run(pred)
    assert score<100 and parts['appearance_regions']['objects']['score']==1
    assert parts['appearance']==pytest.approx(.75+.25*parts['appearance_regions']['table']['score'])


def test_d13_depth_fixed_support_missing_hits_relative_scale_and_bounds(tmp_path):
    ref=np.full((4,4),2.);valid=np.ones((4,4),bool);valid[0]=False
    supported=np.ones((8,8),bool);supported[:,0:2]=False
    pred=ref.copy();pred[0]=1000;pred[:,0]=1000 # excluded by references
    assert score_depth(ref,valid,supported,pred,scale=1)['score']==1
    pred[1,1]=0
    assert score_depth(ref,valid,supported,pred,scale=1)['score']==pytest.approx(8/9)
    assert score_depth(ref*10,valid,supported,pred,scale=10)['score']==pytest.approx(8/9)
    path=tmp_path/'depth.npz'
    np.savez_compressed(path,depth=pred.astype(np.float32),silhouette=pred>0,instance_index=np.zeros((4,4),np.int32))
    np.testing.assert_array_equal(read_depth(path,4,4),pred)
    with pytest.raises(ValueError): read_depth(path,400,4)
    with zipfile.ZipFile(path,'a') as archive: archive.writestr('extra.npy',b'bad')
    with pytest.raises(ValueError): read_depth(path,4,4)


def test_body_fit_missing_extra_pose_and_frozen_scene_alignment():
    ref=np.random.default_rng(251).normal(size=(2,24,3));ref[1]+=10
    identity=dict(rotation=np.eye(3),translation=np.zeros(3),scale=1.)
    people=[dict(person_id=str(i),joints=j.copy()) for i,j in enumerate(ref)]
    def evaluate(rows,alignment=identity,scale=2.):
        return evaluate_bodies(rows,ref,alignment,normalization_scale=scale)['aggregate_body_score']
    assert evaluate(people)==1
    assert evaluate(people[:1])==pytest.approx(2/3)
    assert evaluate([])==0
    assert evaluate(people+[dict(person_id='extra',joints=ref[0])])==pytest.approx(4/5)
    shifted=copy.deepcopy(people)
    for row in shifted:row['joints'] += [0,.1,0]
    assert evaluate(shifted)==pytest.approx(math.exp(-1)) # .1m = 5% of frozen 2m height
    transform=dict(rotation=np.array([[0,-1,0],[1,0,0],[0,0,1]]),translation=np.array([3.,2.,1.]),scale=4.)
    local=[dict(person_id=str(i),joints=(j-transform['translation'])@transform['rotation']/4) for i,j in enumerate(ref)]
    assert evaluate(local,transform)==pytest.approx(1)
    local[0]['joints'] += .1
    assert evaluate(local,transform)<1 # No per-person alignment removes this error.


def test_d13_missing_depth_cannot_receive_primary_credit():
    from caesrbench.tasks.d1_3_rigid_objects.scoring import summarize,components
    meta=dict(cameras=dict(hidden=[dict(id='h')]),objects=[dict(object_id=1)],group_weights={'1':1.})
    report=dict(geometry=dict(mean_fscore=1.),appearance=dict(views=[dict(id='h',metrics=dict(ssim=1.),lpips=dict(value=0.))],regions=[dict(object_id=1,status='available',lpips=dict(value=0.),all_view_rgb_mae=0.)]))
    assert summarize(report,meta)['score'] is None
    report['appearance']['views'][0]['depth']=dict(score=0.)
    assert summarize(report,meta)['score']==75
    assert components(0,1,0,0,1)['score']==50


def test_d15_free_space_is_diagnostic_but_bad_geometry_still_loses_precision():
    from caesrbench.tasks.d1_5_street.scoring import geometry,backproject
    camera=dict(fx=10.,fy=10.,cx=2.,cy=2.,world_from_camera=np.eye(4).tolist())
    z=np.full((4,4),2.)
    ref=dict(depth=z,position=backproject(z,camera),surface_valid=np.ones((4,4),bool),labels=np.zeros((4,4),int))
    exact=geometry([camera],[ref],[dict(depth=z)],4,maximum=100)
    bad=geometry([camera],[ref],[dict(depth=z/2)],4,maximum=100)
    assert exact['score']==1
    assert bad['free_space_score']<1 and bad['score']<exact['score']
    assert bad['score']==pytest.approx(np.mean([r['f'] for r in bad['bands']]))


def test_staged_d11_judge_imports_without_host_source(tmp_path):
    import os
    from pathlib import Path
    import subprocess
    import sys
    from caesrbench.runtime.d1_1_stages import runtime_files
    files=runtime_files('judge')
    for name,data in files.items():
        if name.endswith('.py'):
            path=tmp_path/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    env=dict(os.environ,PYTHONPATH=str(tmp_path))
    run=subprocess.run([sys.executable,str(tmp_path/'evaluation.py'),'--help'],cwd=tmp_path,env=env,capture_output=True,text=True)
    assert run.returncode==0,run.stderr
    assert '--lpips-weights' in run.stdout


def test_native_phase_depth_helper_is_private_and_staged():
    from caesrbench.runtime.d1_3_evaluation import phase_runtime
    from caesrbench.runtime.d1_stages import public_interface
    assert 'caesrbench/tasks/d1_3_rigid_objects/depth.py' in phase_runtime('score')
    assert 'caesrbench/tasks/d1_3_rigid_objects/full_scene.py' in phase_runtime('score')
    assert not any('/tasks/d1_common/' in p or p.endswith('/depth.py') for p in phase_runtime('render'))
    assert not any(p.endswith('/depth.py') or p.endswith('/metrics.py') for p in public_interface('D1.3'))


def test_d13_actual_surface_distances_use_soft_not_hard_credit(monkeypatch):
    from caesrbench.tasks.d1_3_rigid_objects import full_geometry,precision_sampling
    vertices=np.array([[-1.,-1.,0.],[1.,-1.,0.],[0.,1.,0.]])
    faces=np.array([[0,1,2]])
    points=np.array([[0.,0.,0.],[.1,0.,0.],[-.1,0.,0.]])
    camera=dict(fx=100.,fy=100.,cx=2.,cy=2.,width=4,height=4,world_from_camera=np.eye(4).tolist())
    class Region:
        def __init__(self,*args):self.views=[(camera,np.ones((4,4)),np.ones((4,4),bool))]
        def classify(self,points):return np.ones(len(points),bool)
    monkeypatch.setattr(full_geometry,'InputRegion',Region)
    monkeypatch.setattr(precision_sampling,'sample_bounded',lambda *args,**kwargs:points+[0,0,.005])
    reference=dict(vertices=vertices,triangles=faces,points=points,labels=np.zeros(3,int))
    metadata=dict(normalization_scale=1.,distance_bands=[.01,.02,.05],objects=[dict(object_id=0,label='wall',stratum='structure')],group_weights={'0':1.})
    result=full_geometry.score(vertices+[0,0,.005],faces,reference,metadata,'.',dict(scale=1.,rotation=np.eye(3),translation=np.zeros(3)))
    expected=float(np.mean(np.exp(-.005/np.asarray(GEOMETRY_FRACTIONS))))
    assert result['mean_fscore']==pytest.approx(expected)
    assert result['metric']=='mean_soft_surface_f_score'
    assert result['distance_bands_m']==list(GEOMETRY_FRACTIONS)
