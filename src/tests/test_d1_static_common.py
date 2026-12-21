from d1_blend_fixtures import write_scene_package
import copy,json,tempfile
from pathlib import Path
import numpy as np
import pytest
from caesrbench.domains.mesh_scene import validate_capture
from caesrbench.tasks.d1_common.geometry import Surface
from caesrbench.runtime.d1_stages import public_interface,install_interface,runtime_files
from caesrbench.runtime.d1_submission import seal_package,inspect_package


def capture():
    vertices=[[0.,0,0],[2.,0,0],[0.,1,0],[.2,.3,1.4]]
    faces=[[0,2,1],[0,1,3],[1,2,3],[2,0,3]];normals=[]
    for t in faces:
        a,b,c=np.asarray(vertices)[t];n=np.cross(b-a,c-a);n/=np.linalg.norm(n);normals.append([n.tolist()]*3)
    camera=dict(id='a',fx=300.,fy=300.,cx=160.,cy=90.,skew=0.,distortion=[0.]*5,world_from_camera=np.eye(4).tolist())
    return dict(version='mesh-capture-v2-dev',meshes=[dict(vertices=vertices,triangles=faces,materials=[0]*4,normals=normals,uvs=None)],materials=[dict(color=[.5]*3,roughness=.5,metallic=0.,texture=None)],textures=[],lights=[],environment=dict(color=[.5]*3,strength=1.),cameras=[camera,dict(camera,id='b',fx=310.)])


def test_task_camera_override_preserves_d1_1_default():
    s=capture()
    with pytest.raises(ValueError,match='share intrinsics'):validate_capture(s,['a','b'])
    validate_capture(s,['a','b'],shared_intrinsics=False,image_sizes={'a':[320,180],'b':[320,180]})
    s['cameras'][1]['world_from_camera'][0][0]=-1
    with pytest.raises(ValueError,match='Reflected'):validate_capture(s,['a','b'],shared_intrinsics=False)


def test_exact_triangle_distance_not_vertex_distance():
    surface=Surface([[0.,0,0],[4.,0,0],[0.,4,0]],[[0,1,2]])
    assert np.allclose(surface.distance([[1.,1,0],[1.,1,2],[5.,0,0]]),[0,2,1])


def test_public_interface_has_no_scorer_or_source_adapter():
    for task in ('D1.2','D1.3','D1.5'):
        files=public_interface(task)
        assert not any('geometry_alignment' in n or 'evaluation.py' in n or 'data.py' in n or 'reference' in n for n in files)
        assert any(n.endswith('d1_build.py') for n in files)
        assert b'/stage/private' not in b''.join(files.values())
        assert 'judge.py' not in runtime_files(task,'build')
        assert 'judge.py' in runtime_files(task,'judge')


def test_source_hash_and_task_profile_are_enforced(tmp_path):
    write_scene_package(tmp_path)
    (tmp_path/'summary.md').write_text('fixture')
    seal_package(tmp_path,'D1.2');inspect_package(tmp_path,'D1.2')
    with pytest.raises(ValueError):inspect_package(tmp_path,'D1.3')
    (tmp_path/'scene.blend').write_bytes(b'changed scene')
    with pytest.raises(ValueError):inspect_package(tmp_path,'D1.2')


def test_geometry_camera_independence_and_wrong_shape(tmp_path):
    from caesrbench.tasks.d1_common.geometry import sample
    from caesrbench.tasks.d1_common.evaluation import evaluate
    (tmp_path/'public').mkdir();(tmp_path/'private').mkdir()
    s=capture();vertices=np.asarray(s['meshes'][0]['vertices']);faces=np.asarray(s['meshes'][0]['triangles'])
    points=sample(vertices,faces,2000)
    np.savez(tmp_path/'private/reference.npz',points=points,vertices=vertices,triangles=faces)
    (tmp_path/'private/reference.json').write_text(json.dumps(dict(task_id='D1.2',reference_kind='mesh',distance_bands=[.01,.03,.1],normalization_scale=3.,cameras=dict(inputs=s['cameras'],hidden=[]))))
    (tmp_path/'public/observations.json').write_text(json.dumps([dict(id=x['id']) for x in s['cameras']]))
    (tmp_path/'public/task_profile.json').write_text(json.dumps(dict(task_id='D1.2',shared_intrinsics=False,image_sizes={k:[320,180] for k in ['a','b']})))
    good=evaluate(s,tmp_path,sample_count=256)
    assert good['geometry_diagnostic']>.98
    shifted=copy.deepcopy(s)
    for c in shifted['cameras']:c['world_from_camera'][0][3]+=100
    same=evaluate(shifted,tmp_path,sample_count=256)
    assert same['geometry_diagnostic']==good['geometry_diagnostic']
    wrong=copy.deepcopy(s);wrong['meshes'][0]['vertices'][3][2]*=.2
    bad=evaluate(wrong,tmp_path,sample_count=256)
    assert bad['geometry_diagnostic']<good['geometry_diagnostic']-.1
    assert good['primary_score'] is None and good['official_run'] is False


def test_public_sdk_imports_without_repository(tmp_path):
    import subprocess,sys
    public=tmp_path/'public';install_interface(public,'D1.3')
    code="import sys;sys.path.insert(0,sys.argv[1]);from caesrbench.domains import d1_tool,d1_build;from caesrbench.runtime.d1_submission import inspect_package"
    r=subprocess.run([sys.executable,'-I','-c',code,str(public/'interface')],cwd=tmp_path,capture_output=True,text=True)
    assert r.returncode==0,r.stderr


def test_static_public_stream_profile_and_no_reference(tmp_path):
    from caesrbench.runtime.public_stream import inventory
    (tmp_path/'TASK.md').write_text('images only');(tmp_path/'task_profile.json').write_text('{}')
    assert 'task_profile.json' in inventory(tmp_path,'D1.5')
    (tmp_path/'reference.json').write_text('{}')
    with pytest.raises(ValueError,match='allowlist'):inventory(tmp_path,'D1.5')


def test_stage_reuses_isolation_and_always_cleans(tmp_path):
    import asyncio
    from unittest.mock import AsyncMock,patch
    from caesrbench.runtime.d1_stages import build_submission
    submission=tmp_path/'submission';submission.mkdir();write_scene_package(submission);(submission/'summary.md').write_text('fixture');seal_package(submission,'D1.3')
    backend=AsyncMock();backend.clean=True;backend.close.return_value=True;backend.collect_development_records.return_value={}
    backend.collect_directory.side_effect=RuntimeError('broken transfer')
    with patch('caesrbench.runtime.d1_1_stages.prepare_stage',new=AsyncMock(return_value=(backend,{}))) as setup, patch('caesrbench.runtime.d1_1_stages.run_active',new=AsyncMock(return_value=({'exit_code':0,'cleanup_confirmed':True},None))),patch('caesrbench.runtime.d1_1_stages.final_resources',new=AsyncMock(return_value={})):
        with pytest.raises(RuntimeError,match='broken transfer'):asyncio.run(build_submission(tmp_path/'run','D1.3',submission,tmp_path/'public'))
        backend.close.assert_awaited_once()
        call=setup.call_args
        assert call.kwargs['inputs']=={'submission':submission}
        assert call.kwargs['public_task_id']=='D1.3'
        assert 'judge.py' not in call.kwargs['runtime_override']


def test_private_reference_paths_allow_stage_root_alias_not_escape(tmp_path):
    from caesrbench.tasks.d1_common.evaluation import safe_path
    case=tmp_path/'case';case.mkdir();private=tmp_path/'stage_private';private.mkdir();(private/'frame.png').write_bytes(b'pixels')
    (case/'private').symlink_to(private,target_is_directory=True)
    assert safe_path(case,'private/frame.png').read_bytes()==b'pixels'
    with pytest.raises(ValueError):safe_path(case,'private/../../secret')
    (private/'escape').symlink_to(tmp_path)
    with pytest.raises(ValueError):safe_path(case,'private/escape/secret')


def test_image_metrics_use_reference_mask_and_fixed_ssim():
    from caesrbench.tasks.d1_common.image_metrics import compare
    ref=np.ones((24,32,3))*.7;mask=np.ones((24,32),bool)
    perfect=compare(ref,ref,mask);missing=compare(ref,np.zeros_like(ref),mask)
    assert perfect['ssim']==1 and perfect['exact_rgb_match']
    assert missing['rgb_mae']>.69 and missing['ssim']<.01
    with pytest.raises(ValueError):compare(ref,ref,np.zeros_like(mask))


def test_invalid_capture_cannot_be_reported_as_evaluated(tmp_path):
    import asyncio
    from unittest.mock import AsyncMock, patch
    from caesrbench.runtime.d1_stages import judge_capture
    # This exercises the historical data-only judge, not D1.3's native phases.
    (tmp_path/'public').mkdir()
    (tmp_path/'public/task_profile.json').write_text(json.dumps({'task_id':'D1.3','shared_intrinsics':False,'image_sizes':{}}))
    backend=AsyncMock(); backend.clean=True; backend.close.return_value=True
    backend.collect_development_records.return_value={}
    async def collect(destination, **kwargs):
        destination.mkdir(parents=True)
        (destination/'report.json').write_text(json.dumps({'status':'invalid_submission','official_run':False}))
        return {}
    backend.collect_directory.side_effect=collect
    with patch('caesrbench.runtime.d1_1_stages.prepare_stage',new=AsyncMock(return_value=(backend,{}))), patch('caesrbench.runtime.d1_1_stages.run_active',new=AsyncMock(return_value=({'exit_code':0,'cleanup_confirmed':True},None))), patch('caesrbench.runtime.d1_1_stages.final_resources',new=AsyncMock(return_value={})):
        report=asyncio.run(judge_capture(tmp_path/'run','D1.3',tmp_path/'capture',tmp_path/'private',tmp_path/'public'))
    assert report['status']=='submission_failed'
    assert report['reason']=='invalid_capture'
    assert report['cleanup_confirmed'] is True
