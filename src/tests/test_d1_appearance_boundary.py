"""Appearance must retain union geometry when optional body data is malformed."""
import json
import sys
import types
from unittest.mock import patch
import numpy as np
import pytest
from PIL import Image
from caesrbench.tasks.d1_common.evaluation import appearance
from caesrbench.tasks.d1_4_multi_human.silhouette import compare_people


@pytest.mark.parametrize('human',[None,[], 'invalid', {'mesh_person_ids':[None]}])
def test_invalid_body_or_context_labels_cannot_hide_extra_silhouette(tmp_path,human,monkeypatch):
    private=tmp_path/'private';private.mkdir()
    Image.fromarray(np.zeros((2,2,3),np.uint8)).save(private/'image.png')
    Image.fromarray(np.array([[255,0],[0,0]],np.uint8)).save(private/'mask.png')
    camera=dict(id='h',fx=10,fy=10,cx=1,cy=1,skew=0,distortion=[0]*5,world_from_camera=np.eye(4).tolist(),width=2,height=2,image='private/image.png',silhouette_mask='private/mask.png',person_silhouette_masks={'0':'private/mask.png'})
    captured=[]
    def load(capture,root):
        assert type(capture.get('human',{})) is dict
        captured.append(capture)
        return types.SimpleNamespace(cycles=types.SimpleNamespace())
    def render(scene,record,target,**kwargs):
        Image.fromarray(np.zeros((2,2,3),np.uint8)).save(target)
        # Every predicted pixel has geometry; only one reference pixel is human.
        np.savez(kwargs['auxiliary_output'],silhouette=np.ones((2,2),bool),depth=np.ones((2,2)),instance_index=np.zeros((2,2),np.int32))
    capture=dict(meshes=[{'vertices':[[1,2,3]]}],human=human)
    # Restore only bpy; restoring the entire module table leaves stale package
    # attributes for modules imported here and breaks later renderer mocks.
    monkeypatch.setitem(sys.modules,'bpy',types.SimpleNamespace())
    with patch('caesrbench.tasks.d1_common.evaluation.load_reference',return_value=({'task_id':'D1.4','cameras':{'hidden':[camera]}},{})),patch('caesrbench.domains.mesh_renderer.load_scene',side_effect=load),patch('caesrbench.domains.mesh_renderer.render_camera',side_effect=render):
        result=appearance(capture,tmp_path,dict(rotation=np.eye(3),translation=[0,0,0],scale=1),tmp_path/'out')
    row=result['views'][0]
    assert row['silhouette']['silhouette_iou']==.25
    assert row['silhouette']['prediction_policy']=='all_submitted_geometry_including_context'
    assert row['person_silhouette']['status']=='unavailable'
    assert captured[0]['meshes'] is capture['meshes']
    assert capture['human'] is human


@pytest.mark.parametrize('human',[None,[], 'invalid'])
def test_malformed_envelope_is_unavailable_person_dimension(human):
    assert compare_people(dict(meshes=[{}],human=human),[[0]],{'0':[[1]]},[])['status']=='unavailable'
