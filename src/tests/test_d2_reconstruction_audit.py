"""Independent boundary and public tool regressions found during implementation."""
from copy import deepcopy

import pytest
from PIL import Image

from caesrbench.domains.animation_capture import asset_digest
from caesrbench.domains.reconstruction_capture import validate_reconstruction
from caesrbench.domains.reconstruction_sdk import Reconstruction, initial_context
from caesrbench.domains.reconstruction_tool import main
from caesrbench.tasks.d2_reconstruction.synthetic import prepare_case, specification


def _fixture():
    templates,contract,assets,capture,_=specification('D2.1')
    submission=dict(version='d2-reconstruction-v1',assets=assets,animation=capture,context=None)
    return templates,contract,submission


def _rehash(submission):
    for asset in submission['assets'].values():asset['sha256']=asset_digest(asset)
    for binding in submission['animation']['bindings']:
        binding['asset_sha256']=submission['assets'][binding['asset_id']]['sha256']


def test_total_geometry_limit_applies_before_individual_mesh_validation():
    templates,contract,submission=_fixture()
    contract['reconstruction']['max_total_vertices']=1
    with pytest.raises(ValueError,match='total geometry budget'):
        validate_reconstruction(submission,contract,templates)


def test_malformed_coordinate_and_external_texture_are_rejected():
    templates,contract,submission=_fixture()
    broken=deepcopy(submission)
    broken['assets']['a0']['scene']['meshes'][0]['vertices'][0][0]=float('nan')
    with pytest.raises(ValueError):
        _rehash(broken)
        validate_reconstruction(broken,contract,templates)
    broken=deepcopy(submission)
    broken['assets']['a0']['scene']['materials'][0]['texture_path']='/private/reference.png'
    _rehash(broken)
    with pytest.raises(ValueError):validate_reconstruction(broken,contract,templates)


def test_public_preview_uses_case_dimensions(tmp_path):
    root=prepare_case(tmp_path/'case',resolution=32, renderer='cpu-triangle-fixture-v1')
    public=root/'public';submission=tmp_path/'submission'
    main(['template','--public',str(public),'--output',str(submission/'build_reconstruction.py')])
    capture=tmp_path/'capture.json'
    main(['build','--public',str(public),'--submission',str(submission),'--output',str(capture)])
    output=tmp_path/'preview.png'
    main(['preview','--public',str(public),'--capture',str(capture),'--camera','c0_000','--time','0','--output',str(output)])
    assert Image.open(output).size==(32,32)


def test_traffic_public_template_constructs_required_context():
    templates,contract,_,_,_=specification('D2.1')
    contract['task_id']='D2.5';contract['motion_policy']={}
    contract['context']=None
    contract['reconstruction'].update(context_mode='reconstruct',context_bounds={'min':[-5,-4,-1],'max':[5,4,2]})
    contract['road_plane_reference']=[0,0,0]
    result=Reconstruction(contract['interval'],templates,initial_context(contract,templates))
    for target in contract['targets']:
        result.animation.register_rigid_motion(target['target_id'],target['asset_id'],contract['interval'],[[0,0,0]]*2,[[1,0,0,0]]*2)
    sub=result.to_capture()
    validate_reconstruction(sub,contract,templates)
    assert sub['context']['meshes'][0]['vertices']==[[-5,-4,0],[5,-4,0],[5,4,0],[-5,4,0]]


def test_rigid_parts_cannot_move_vertices_100m_from_canonical_root():
    templates,contract,_,_,_=specification('D2.1')
    contract['task_id']='D2.3';contract['motion_policy']={}
    contract['targets']=contract['targets'][:1]
    templates={'a0':templates['a0']}
    contract['reconstruction']['assets']={'a0':contract['reconstruction']['assets']['a0']}
    rule=contract['reconstruction']['assets']['a0']
    rule.update(mode='rigid_parts',center_tolerance_m=.3,max_joint_displacement_m=.3)
    a=templates['a0'];mesh=deepcopy(a['scene']['meshes'][0])
    for v in mesh['vertices']:v[2]+=.3
    a['scene']['meshes'].append(mesh)
    identity=[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]
    rest=deepcopy(identity);rest[2][3]=.2
    a['rig']={'backend':'linear-blend-skinning-v1','joints':[
        {'name':'base','parent':-1,'rest':identity,'kind':'fixed','axis':[0,0,1],'limits':None},
        {'name':'lid','parent':0,'rest':rest,'kind':'revolute','axis':[0,1,0],'limits':[0,1.5]}],
        'weights':[[1,0]]*8+[[0,1]]*8}
    a['sha256']=asset_digest(a)
    r=Reconstruction(contract['interval'],templates)
    r.animation.register_articulated_motion('t0','a0',contract['interval'],[[0,0,0]]*2,[[1,0,0,0]]*2,{'lid':[0,0]})
    sub=r.to_capture()
    validate_reconstruction(sub,contract,templates)
    shifted=deepcopy(sub)
    for mesh in shifted['assets']['a0']['scene']['meshes']:
        for v in mesh['vertices']:v[0]+=100
    _rehash(shifted)
    with pytest.raises(ValueError,match='canonical center'):
        validate_reconstruction(shifted,contract,templates)
    mixed=deepcopy(sub)
    mixed['assets']['a0']['rig']['weights'][0]=[.5,.5]
    _rehash(mixed)
    with pytest.raises(ValueError,match='one-hot'):
        validate_reconstruction(mixed,contract,templates)
    cross=deepcopy(sub)
    cross['assets']['a0']['rig']['weights'][0]=[0,1]
    _rehash(cross)
    with pytest.raises(ValueError,match='span different joints'):
        validate_reconstruction(cross,contract,templates)
