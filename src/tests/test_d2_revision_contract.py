"""Shared instructions, surface-bound wrists and public-only preview pairing."""
from copy import deepcopy
import json
from pathlib import Path
import numpy as np
import pytest
from PIL import Image

from caesrbench.domains.reconstruction_surface_anchors import POLICY, validate_anchor, revise_contract
from caesrbench.domains.reconstruction_flexible import validate_landmarks, anchor_point
from caesrbench.runtime.scene_instructions import QUALITY_GUIDANCE


def surface_asset():
    n=41
    vertices=[[x,y,0.] for y in np.linspace(-1,1,n) for x in np.linspace(-1,1,n)]
    faces=[]
    for j in range(n-1):
        for i in range(n-1):
            a=j*n+i;faces.extend([[a,a+1,a+n],[a+1,a+n+1,a+n]])
    asset={'scene':{'meshes':[dict(vertices=vertices,triangles=faces)]},'rig':None}
    anchor=dict(mesh=0,vertices=[20*n+20,20*n+21,21*n+20],weights=[.4,.3,.3])
    return asset,anchor


def test_surface_anchor_moves_only_with_rendered_vertices():
    asset,anchor=surface_asset();validate_anchor(anchor,asset)
    rig={'joints':[dict(name='root',parent=-1,rest=np.eye(4).tolist(),kind='fixed'),
                   dict(name='fake',parent=0,rest=np.eye(4).tolist(),kind='prismatic',axis=[1,0,0])],
         'weights':[[1.,0.]]*len(asset['scene']['meshes'][0]['vertices'])}
    asset['rig']=rig
    binding=dict(times=[0.,1.],translations=[[0,0,0]]*2,quaternions=[[1,0,0,0]]*2,joints={'fake':[0.,.25]})
    assert np.allclose(anchor_point(anchor,binding,asset,0),anchor_point(anchor,binding,asset,1))
    assert np.isclose(np.linalg.norm(anchor_point({'joint':'fake'},binding,asset,1)-anchor_point({'joint':'fake'},binding,asset,0)),.25)
    binding['translations'][1]=[.5,0,0]
    assert np.allclose(anchor_point(anchor,binding,asset,1)-anchor_point(anchor,binding,asset,0),[.5,0,0])
    asset['rig']['weights']=[[0.,1.]]*len(rig['weights'])
    assert np.allclose(anchor_point(anchor,binding,asset,1)-anchor_point(anchor,binding,asset,0),[.75,0,0])


@pytest.mark.parametrize('bad',['joint','island','degenerate','far','negative','index','weak_bridge'])
def test_bad_surface_support_rejected(bad):
    asset,anchor=surface_asset()
    if bad=='joint':anchor={'joint':'fake'}
    elif bad in ('island','weak_bridge'):
        mesh=asset['scene']['meshes'][0];start=len(mesh['vertices'])
        mesh['vertices'] += [[3,0,0],[3.001,0,0],[3,.001,0]]
        mesh['triangles'].append([start,start+1,start+2])
        if bad=='weak_bridge':mesh['triangles'].append([0,start,start+1])
        anchor['vertices']=[start,start+1,start+2]
    elif bad=='degenerate':anchor['vertices']=[840,841,842]
    elif bad=='far':anchor['vertices']=[0,1,1680]
    elif bad=='negative':anchor['weights']=[-.1,.5,.6]
    elif bad=='index':anchor['vertices'][0]=99999
    with pytest.raises(ValueError):validate_anchor(anchor,asset)


def test_policy_is_versioned_without_changing_legacy():
    asset,anchor=surface_asset()
    asset['rig']={'joints':[{'name':'fake'}]}
    old={'task_id':'D2.4','targets':[{'target_id':'person','asset_id':'body'}],'reconstruction':{}}
    new=revise_contract(old);assert 'landmark_policy' not in old['reconstruction']
    joints={'person':{n:{'joint':'fake'} for n in ['left_wrist','right_wrist']}}
    validate_landmarks(joints,old,{'body':asset})
    with pytest.raises(ValueError,match='rebind'):validate_landmarks(joints,new,{'body':asset})
    validate_landmarks({'person':{n:anchor for n in joints['person']}},new,{'body':asset})


def test_all_current_prompts_and_guides_share_workflow():
    from caesrbench.tasks.d2_reconstruction.prompt import with_quality_objective
    from caesrbench.runtime.d1_instructions import task_prompt
    from caesrbench.runtime.d2_reconstruction_stages import public_interface
    from caesrbench.runtime.scene_instructions import with_quality_guidance
    for i in range(1,6):
        text=with_quality_objective(f'# D2.{i} example\n\nTask-specific instructions.')
        assert text.count(QUALITY_GUIDANCE)==1
        assert with_quality_objective(text)==text
        assert QUALITY_GUIDANCE in task_prompt(f'D1.{i}')
        files=public_interface(f'D2.{i}')
        assert files['interface/README.md']==files['interface/STATUS.md']
        assert b'preview-batch' in files['interface/README.md']
    assert with_quality_guidance(with_quality_guidance('D3')) .count(QUALITY_GUIDANCE)==1


def preview_public(tmp_path):
    from caesrbench.tasks.d2_reconstruction.synthetic import specification
    assets,contract,_,_,_=specification('D2.1')
    contract['interval']=[0,1]
    camera=dict(id='camera',fx=10,fy=10,cx=8,cy=8,skew=0,distortion=[0]*5,world_from_camera=np.eye(4).tolist(),width=16,height=16)
    obs=[];cameras=[]
    for i,t in enumerate([.01,.2]):
        name=f'image_{i}.png';Image.new('RGB',(16,16),(255,0,0)).save(tmp_path/name)
        obs.append(dict(camera_id='camera',time=t,path=name))
        c=deepcopy(camera);c['world_from_camera'][0][3]=t;cameras.append(dict(time=t,camera=c))
    for name,data in [('observations.json',obs),('cameras.json',cameras),('scene_contract.json',contract)]:
        (tmp_path/name).write_text(json.dumps(data))
    return obs


def test_preview_observation_pairing_uses_actual_exposure(tmp_path):
    from caesrbench.domains.reconstruction_preview import resolve_requests
    obs=preview_public(tmp_path)
    rows=resolve_requests(tmp_path,[{'observation':o['path']} for o in reversed(obs)])
    assert [r['time'] for r in rows]==[.2,.01]
    assert [r['camera']['world_from_camera'][0][3] for r in rows]==[.2,.01]
    for req in [[{'observation':'hidden.png'}],[{'camera':'camera','time':.5}],[{'camera':'camera','time':float('nan')}]]:
        with pytest.raises(ValueError):resolve_requests(tmp_path,req)


def test_batch_partial_failure_and_public_only_comparison(tmp_path,monkeypatch):
    from caesrbench.domains import reconstruction_preview as preview
    obs=preview_public(tmp_path)
    monkeypatch.setattr(preview,'prepare',lambda *a: ({},{'task_id':'D2.1'},{}))
    def render(c,contract,assets,record,timeout):
        if record['time']==.2:raise RuntimeError('controlled render failure')
        return np.zeros((16,16,3),dtype=np.uint8)
    monkeypatch.setattr(preview,'render_one',render)
    result=preview.batch_preview(tmp_path,'unused',[{'observation':o['path']} for o in obs],tmp_path/'out',compare=True,overlay=True)
    assert [r['status'] for r in result['rows']]==['completed','failed']
    assert not result['complete']
    assert (tmp_path/'out/000-overlay.png').exists()
    assert (tmp_path/'out/montage.jpg').exists()
    assert result['hidden_reference_access'] is False


def test_batch_timeout_cancel_and_limits_are_reported(tmp_path,monkeypatch):
    import subprocess
    from caesrbench.domains import reconstruction_preview as preview
    obs=preview_public(tmp_path);requests=[{'observation':o['path']} for o in obs]
    monkeypatch.setattr(preview,'prepare',lambda *a: ({},{'task_id':'D2.1'},{}))
    def timeout(*args):raise subprocess.TimeoutExpired('trusted blender',.01)
    monkeypatch.setattr(preview,'render_one',timeout)
    report=preview.batch_preview(tmp_path,'unused',requests,tmp_path/'timeout')
    assert all(r['status']=='failed' for r in report['rows']) and not report['complete']
    def cancel(*args):raise KeyboardInterrupt()
    monkeypatch.setattr(preview,'render_one',cancel)
    with pytest.raises(KeyboardInterrupt):preview.batch_preview(tmp_path,'unused',requests,tmp_path/'cancel')
    report=json.loads((tmp_path/'cancel/report.json').read_text())
    assert not report['complete'] and report['rows'][0]['status']=='cancelled'
    with pytest.raises(ValueError):preview.resolve_requests(tmp_path,requests*17)
    with pytest.raises(ValueError):preview.batch_preview(tmp_path,'unused',requests,tmp_path/'large',timeout=1201)
