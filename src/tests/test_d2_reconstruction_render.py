"""Public GPU previews, camera exposure selection and fail-closed rendering."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import numpy as np
from PIL import Image
import pytest

from caesrbench.domains import reconstruction_render as renderer
from caesrbench.domains.reconstruction_tool import main
from caesrbench.runtime.d2_reconstruction_stages import public_interface, runtime_files, allocation_disclosure


@pytest.mark.parametrize('settings', [{'device':'CPU'}, {'device':'OPTIX'}, {'samples':True},
    {'samples':0}, {'cpu_threads':33}, {'denoise':1}, {'view_transform':'AgX'}, {'seed':2}])
def test_invalid_gpu_policy_is_rejected(settings):
    with pytest.raises(ValueError):renderer.validate_settings(settings)


def test_no_blender_does_not_fall_back(monkeypatch):
    monkeypatch.delenv('CAESRBENCH_BLENDER',raising=False)
    monkeypatch.setattr(renderer.shutil,'which',lambda _:None)
    with pytest.raises(RuntimeError,match='no CPU fallback'):renderer.render_states([{}])


def test_derived_world_normal_roundoff_is_snapped_but_invalid_normals_rejected():
    from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import box
    from caesrbench.domains.mesh_scene import validate_capture
    scene=box([1,1,1],[.5]*3)
    scene['meshes'][0]['normals'][0][0]=[1+2e-16,0,0]
    state={'scene':scene}
    derived=renderer.scene_with_context(state)
    validate_capture(derived,[])
    assert scene['meshes'][0]['normals'][0][0][0]>1
    scene['meshes'][0]['normals'][0][0]=[1.00001,0,0]
    with pytest.raises(ValueError):validate_capture(renderer.scene_with_context(state),[])


def test_moving_camera_selection_requires_matching_exposure():
    from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import camera
    first=camera('moving',32,[1,-2,1]);second=deepcopy(first)
    second['world_from_camera'][0][3]+=1
    records=[{'time':0,'camera':first},{'time':1,'camera':second}]
    assert renderer.camera_at_time(records,'moving',0)==first
    assert renderer.camera_at_time(records,'moving',1)==second
    with pytest.raises(ValueError,match='lacks calibration'):
        renderer.camera_at_time(records,'moving',.5)
    assert renderer.camera_at_time([{'time':0,'camera':first},{'time':1,'camera':first}],'moving',.5)==first


@pytest.mark.parametrize('task',['D2.1','D2.2','D2.3','D2.4','D2.5'])
def test_all_task_interfaces_ship_same_renderer_and_allocate_gpu(task):
    public=public_interface(task);judge=runtime_files(task,'judge')
    for module in ['reconstruction_render','mesh_renderer']:
        path='caesrbench/domains/'+module+'.py'
        assert public['interface/'+path]==judge[path]
    assert b'no CPU fallback' in public['interface/STATUS.md']
    for role in ['development','judge']:
        allocation=allocation_disclosure(task,role)
        assert allocation['rendering']['device']=='CUDA'
        assert allocation['rendering']['gpu_count']==1


def test_preview_uses_gpu_with_public_settings_and_rectangular_dimensions(tmp_path,monkeypatch):
    from caesrbench.tasks.d2_reconstruction.synthetic import specification
    from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import camera
    generic,contract,exact,motion,_=specification('D2.1')
    contract.update(renderer=renderer.PROFILE,render_settings=renderer.validate_settings({'samples':16}))
    cam=camera('view',48,[1,-2,1]);cam.update(width=48,height=32)
    public=tmp_path/'public';public.mkdir()
    for filename,value in [('assets.json',generic),('scene_contract.json',contract),('cameras.json',{'view':cam})]:
        (public/filename).write_text(json.dumps(value))
    capture=tmp_path/'capture.json'
    capture.write_text(json.dumps(dict(version='d2-reconstruction-v1',assets=exact,animation=motion,context=None)))
    calls=[]
    def render(jobs,**kwargs):
        calls.append((jobs,kwargs));return [np.full((32,48,3),123,dtype=np.uint8)]
    monkeypatch.setattr(renderer,'render_states',render)
    out=tmp_path/'preview.png'
    main(['preview','--public',str(public),'--capture',str(capture),'--camera','view','--time','.25','--output',str(out)])
    assert Image.open(out).size==(48,32)
    jobs,kwargs=calls[0]
    assert kwargs['settings']==contract['render_settings']
    assert jobs[0]['context']==contract['context']
    assert (jobs[0]['width'],jobs[0]['height'])==(48,32)


def test_render_requires_cuda_receipt_even_if_subprocess_exits_zero(tmp_path,monkeypatch):
    from caesrbench.tasks.d2_reconstruction.synthetic import specification
    from caesrbench.domains.animated_scene import evaluate_animation
    from caesrbench.tasks.d2_1_single_object_motion.fixture_geometry import camera
    _,contract,assets,motion,_=specification('D2.1')
    job=dict(state=evaluate_animation(motion,assets,0),context=contract['context'],
             camera=camera('c',32,[1,-2,1]),width=32,height=32)
    monkeypatch.setattr(renderer.subprocess,'run',lambda *a,**k:subprocess.CompletedProcess(a,0))
    with pytest.raises(RuntimeError,match='CUDA render failed'):
        renderer.render_states([job],blender='/fake/blender')
