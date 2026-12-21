import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch
import pytest
from caesrbench.domains.human_schema import default_record,SCHEMA_VERSION,MODEL_RELEASE,IMPLEMENTATION
from caesrbench.domains.human_capture import read_artifact,validate_human,SCHEMA
from caesrbench.domains.mesh_scene import validate_capture
from caesrbench.runtime.d1_stages import install_interface,runtime_files,judge_capture
from caesrbench.tasks.d1_4_multi_human.evaluation import body_diagnostics
from test_d1_static_common import capture


def human(tmp_path):
    artifact=dict(schema_version=SCHEMA_VERSION,model_release=MODEL_RELEASE,implementation=IMPLEMENTATION,bodies=[default_record('person')])
    p=tmp_path/'bodies.json';p.write_text(json.dumps(artifact))
    scene=capture();scene['version']='mesh-capture-v3-human-dev'
    scene['human']={**read_artifact(p),'mesh_person_ids':['person']}
    return scene


def test_human_extension_and_accepted_hash(tmp_path):
    scene=human(tmp_path)
    validate_capture(scene,['a','b'],shared_intrinsics=False)
    digest=scene['human']['bodies_sha256']
    validate_human(scene,expected_sha256=digest,require_binding=True)
    with pytest.raises(ValueError,match='accepted'):validate_human(scene,expected_sha256='0'*64,require_binding=True)
    scene['human']['bodies_json']+=' '
    with pytest.raises(ValueError,match='hash'):validate_human(scene)


def test_invalid_groups_preserve_union_and_fail_body(tmp_path):
    scene=human(tmp_path);scene['human']['mesh_person_ids']=['dangling']
    validate_capture(scene,['a','b'],shared_intrinsics=False)
    report=body_diagnostics(scene,{}, {}, {}, None)
    assert report['artifact_success']==0 and report['union_geometry_retained']
    scene['human']=None
    validate_capture(scene,['a','b'],shared_intrinsics=False)
    assert body_diagnostics(scene,{}, {}, {}, None)['artifact_success']==0


def test_missing_body_and_duplicate_keys(tmp_path):
    scene=human(tmp_path)
    scene['human']={**read_artifact(tmp_path/'missing.json'),'mesh_person_ids':['person']}
    assert body_diagnostics(scene,{}, {}, {}, None)['artifact_success']==0
    raw='{"bodies":[],"bodies":[]}'
    scene['human'].update(artifact_error=None,bodies_json=raw,bodies_sha256=hashlib.sha256(raw.encode()).hexdigest())
    with pytest.raises(ValueError,match='Duplicate'):validate_human(scene)


def test_public_imports_independent_of_repo(tmp_path):
    install_interface(tmp_path,'D1.4')
    code="import sys;sys.path.insert(0,sys.argv[1]);from caesrbench.domains import human_capture,human_schema,smplx_numpy,d1_build,d1_tool"
    r=subprocess.run([sys.executable,'-I','-c',code,str(tmp_path/'interface')],capture_output=True,text=True)
    assert r.returncode==0,r.stderr
    assert not (tmp_path/'interface/caesrbench/tasks/d1_4_multi_human/body.py').exists()


def test_judge_runtime_pins_controller_binding():
    f=runtime_files('D1.4','judge',accepted_body_sha256='a'*64)
    assert b'--require-body-binding' in f['judge.py'] and b'a'*64 in f['judge.py']
    assert b'/stage/models' in f['judge.py']
    assert 'caesrbench/tasks/d1_4_multi_human/body.py' in f
    assert 'judge.py' not in runtime_files('D1.4','build')


def test_missing_generic_models_fail_before_stage_setup(tmp_path):
    import asyncio
    with patch('caesrbench.runtime.d1_1_stages.prepare_stage',new=AsyncMock()) as setup:
        with pytest.raises(ValueError,match='models'):
            asyncio.run(judge_capture(tmp_path/'run','D1.4',tmp_path/'capture',tmp_path/'private',tmp_path/'public'))
        setup.assert_not_awaited()


def test_registry_dispatch_human():
    from caesrbench.tasks.registry import load_task
    assert load_task('D1.4').task_id=='D1.4'


def test_sdk_rejects_ambiguous_context_and_person_ids():
    from caesrbench.domains.scene_sdk import register_person,register_context
    class Mesh(dict):
        type='MESH'
    obj=Mesh();register_person('person_a',[obj])
    with pytest.raises(ValueError):register_person('person_b',[obj])
    with pytest.raises(ValueError):register_context([obj])
    with pytest.raises(ValueError):register_person('bad id',[Mesh()])
    context=Mesh();register_context([context])
    with pytest.raises(ValueError):register_person('person',[context])


def test_unassigned_mesh_is_not_silently_context(tmp_path):
    scene=human(tmp_path);scene['human']['mesh_person_ids']=['']
    assert body_diagnostics(scene,{}, {}, {}, None)['artifact_success']==0


def test_per_person_geometry_uses_frozen_body_assignment(tmp_path):
    import numpy as np
    from caesrbench.tasks.d1_common.geometry import sample
    scene=human(tmp_path);mesh=scene['meshes'][0]
    vertices=np.asarray(mesh['vertices']);triangles=np.asarray(mesh['triangles'])
    points=sample(vertices,triangles,512)
    ref=dict(vertices=vertices,triangles=triangles,points=points,labels=np.zeros(512,int),
             face_person_ids=np.zeros(4,int),smpl_joints=np.zeros((1,24,3)))
    generated=[dict(person_id='person',vertices=vertices,joints=np.zeros((55,3)))]
    identity=dict(rotation=np.eye(3),translation=np.zeros(3),scale=1.)
    with patch('caesrbench.domains.smplx_numpy._load_model',return_value={}),patch('caesrbench.tasks.d1_4_multi_human.evaluation.regenerate_bodies',return_value=generated):
        report=body_diagnostics(scene,ref,{'distance_bands':[.01],'normalization_scale':1.8},identity,tmp_path)
    assert report['artifact_success']==1
    assert report['per_person_surface'][0]['bands'][0]['soft_f']>.999
    assert report['exposed_skin_agreement'] is None


def test_invalid_binding_never_enters_runtime_script():
    with pytest.raises(ValueError,match='hash'):
        runtime_files('D1.4','judge',accepted_body_sha256='bad"code')


def test_body_numeric_overflow_retains_valid_union(tmp_path):
    import numpy as np
    scene=human(tmp_path)
    generated=[dict(person_id='person',vertices=np.ones((3,3)),joints=np.ones((55,3))*1e30)]
    alignment=dict(rotation=np.eye(3),translation=np.zeros(3),scale=1e300)
    with patch('caesrbench.domains.smplx_numpy._load_model',return_value={}),patch('caesrbench.tasks.d1_4_multi_human.evaluation.regenerate_bodies',return_value=generated):
        report=body_diagnostics(scene,{'smpl_joints':np.zeros((1,24,3))},{'normalization_scale':1.8},alignment,tmp_path)
    assert report['artifact_success']==0 and report['union_geometry_retained']


def test_public_validate_returns_failure_exit_for_bad_body(tmp_path,monkeypatch,capsys):
    from caesrbench.domains import d1_tool
    scene=human(tmp_path);scene['human']['bodies_json']='{}';scene['human']['bodies_sha256']=hashlib.sha256(b'{}').hexdigest()
    public=tmp_path/'public';public.mkdir()
    (public/'task_profile.json').write_text(json.dumps(dict(task_id='D1.4',shared_intrinsics=False,image_sizes={'a':[320,180],'b':[320,180]})))
    (public/'observations.json').write_text(json.dumps([{'id':'a'},{'id':'b'}]))
    monkeypatch.setattr(sys,'argv',['d1_tool','validate','--public',str(public),'--submission',str(tmp_path),'--scratch',str(tmp_path)])
    monkeypatch.setattr(d1_tool,'inspect_package',lambda *args: {})
    def build(args,work,seconds):
        (work/'capture.json').write_text(json.dumps(scene));return .01
    monkeypatch.setattr(d1_tool,'run_process',build)
    with pytest.raises(SystemExit) as error:d1_tool.main()
    assert error.value.code==2
    assert json.loads(capsys.readouterr().out)['valid'] is False
