"""Optional topology/rigs, embedded textures, anatomical bindings and version isolation."""
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from caesrbench.domains import embedded_textures as tex
from caesrbench.domains.animation_capture import asset_digest
from caesrbench.domains.animated_scene import evaluate_animation
from caesrbench.domains.reconstruction_capture import validate_reconstruction
from caesrbench.domains.reconstruction_flexible import revise_contract, anchor_point
from caesrbench.domains.reconstruction_sdk import Reconstruction
from caesrbench.tasks.d2_reconstruction.synthetic import specification
from caesrbench.runtime.d2_reconstruction_stages import public_interface, runtime_files


def fixture(tmp_path):
    templates, contract, assets, motion, _ = specification('D2.1')
    contract['task_id'] = 'D2.4'
    contract = revise_contract(contract)
    anchors = {}
    for target in contract['targets']:
        asset = assets[target['asset_id']]
        asset['rig'] = None
        asset['scene'] = tex.promote(asset['scene'])
        for mesh in asset['scene']['meshes']:
            mesh['uvs'] = [[[0,0],[1,0],[0,1]] for _ in mesh['triangles']]
        path = tmp_path / (target['target_id']+'.png')
        Image.new('RGB',(2,2),(240,30,10)).save(path)
        index = tex.add_texture(asset['scene'],path)
        asset['scene']['materials'][0]['texture'] = index
        # Extra clothing mesh changes topology independently of the optional prior.
        asset['scene']['meshes'].append(deepcopy(asset['scene']['meshes'][0]))
        anchors[target['target_id']] = {name:dict(mesh=1,triangle=0,barycentric=[.2,.3,.5])
                                        for name in ('left_wrist','right_wrist')}
    scene = Reconstruction(contract['interval'],assets,landmark_bindings=anchors)
    for target in contract['targets']:
        scene.animation.register_articulated_motion(target['target_id'],target['asset_id'],
            contract['interval'],[[0,0,0],[1,0,0]],[[1,0,0,0]]*2,{})
    return templates, contract, scene.to_capture()


def test_replacement_topology_rig_texture_and_surface_anchor(tmp_path):
    templates, contract, submission = fixture(tmp_path)
    validate_reconstruction(submission, contract, templates)
    binding = submission['animation']['bindings'][0]
    asset = submission['assets'][binding['asset_id']]
    anchor = submission['landmark_bindings'][binding['target_id']]['left_wrist']
    start,end=contract['interval']; middle=(start+end)/2
    assert np.allclose(anchor_point(anchor,binding,asset,middle)-anchor_point(anchor,binding,asset,start),[.5,0,0])
    state = evaluate_animation(submission['animation'],submission['assets'],middle)
    assert state['scene']['version']==tex.VERSION
    assert state['scene']['textures'][0]['sha256']==asset['scene']['textures'][0]['sha256']
    assert state['scene']['meshes'][0]['uvs']==asset['scene']['meshes'][0]['uvs']
    assert submission['version']=='d2-reconstruction-v2'


@pytest.mark.parametrize('change',['hash','base64','dimensions','too_big','missing_wrist','bad_triangle','negative_weight','joint_missing','budget'])
def test_invalid_new_payloads_fail_closed(tmp_path,change):
    templates,contract,s=fixture(tmp_path)
    aid=next(iter(s['assets']));tid=contract['targets'][0]['target_id'];record=s['assets'][aid]['scene']['textures'][0]
    if change=='hash':record['sha256']='0'*64
    if change=='base64':record['png_base64']='!'*len(record['png_base64'])
    if change=='dimensions':record['width']=3
    if change=='too_big':record['width']=4097
    if change=='missing_wrist':del s['landmark_bindings'][tid]['left_wrist']
    if change=='bad_triangle':s['landmark_bindings'][tid]['left_wrist']['triangle']=999999
    if change=='negative_weight':s['landmark_bindings'][tid]['left_wrist']['barycentric']=[-1,1,1]
    if change=='joint_missing':s['landmark_bindings'][tid]['left_wrist']={'joint':'not_in_rig'}
    if change=='budget':contract['reconstruction']['max_total_vertices']=1
    s['assets'][aid]['sha256']=asset_digest(s['assets'][aid])
    for b in s['animation']['bindings']:
        if b['asset_id']==aid:b['asset_sha256']=s['assets'][aid]['sha256']
    with pytest.raises(ValueError):validate_reconstruction(s,contract,templates)


def test_legacy_contract_does_not_accept_new_schema(tmp_path):
    templates,contract,s=fixture(tmp_path)
    contract['reconstruction'].pop('submission_version')
    with pytest.raises(ValueError):validate_reconstruction(s,contract,templates)


def test_public_and_judge_ship_texture_decoder_and_flexible_validator():
    public=public_interface('D2.4');judge=runtime_files('D2.4','judge')
    for path in ['domains/embedded_textures.py','domains/reconstruction_flexible.py','perception/png.py','perception/evidence.py']:
        assert public['interface/caesrbench/'+path]==judge['caesrbench/'+path]


def test_prompt_states_optional_templates_textures_and_quality(tmp_path):
    from caesrbench.tasks.d2_reconstruction.prompt import prompt_text
    _,c,_=fixture(tmp_path);text=prompt_text(c)
    assert 'optional references' in text and 'Image textures and UV mapping' in text
    assert 'highest-quality reconstruction' in text and 'explain that judgment' in text
    assert 'arbitrary shaders are unsupported' not in text


def test_custom_named_joint_preserves_motion_and_temporal_scores():
    from test_d2_supported_motion import image_fixture, image, policy_digest
    from caesrbench.tasks.d2_reconstruction.supported_motion import _image_scores
    capture,assets,manifest,policy=image_fixture()
    expected=image(capture,assets,manifest,policy)
    for view in manifest['views']:
        view['landmarks'][0]['mapping']={'joint':'joint_020'}
    # The submitted rig keeps its own name ('wrist'), not the reference SMPL name.
    anchors={'person':{'left_wrist':{'joint':'wrist'},'right_wrist':{'joint':'wrist'}}}
    actual=_image_scores(capture,assets,manifest,policy,policy_digest(policy),'c'*64,landmark_bindings=anchors)
    for component in ['motion','temporal']:
        assert actual[component]==expected[component]


def test_runtime_discloses_current_scene_version():
    from caesrbench.runtime.d2_reconstruction_stages import allocation_disclosure
    for stage in ('development', 'judge'):
        assert allocation_disclosure('D2.4', stage)['capture_format'] == 'd2-reconstruction-v2'
    assert b'legacy v1' not in public_interface('D2.4')['interface/STATUS.md']
