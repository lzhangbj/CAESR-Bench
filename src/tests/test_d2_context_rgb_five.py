"""Explicit five-cell scope preserves class weights, provenance and prior reviews."""
import hashlib
import numpy as np
from PIL import Image
import pytest
from caesrbench.tasks.d2_reconstruction import supported_context_rgb as rgb
@pytest.mark.parametrize('missing,expected',[(None,1.),('1507658567795291:19',2/3),('1507658570795270:20',5/6)])
def test_five_scores_frozen_class_weight_and_missing_geometry(tmp_path,monkeypatch,missing,expected):
    truth=np.full((4,4,3),100,np.uint8);support=np.ones((4,4),bool)
    def file(name,array):
        path=tmp_path/name;Image.fromarray(array).save(path)
        return dict(path=name,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    image=file('rgb.png',truth);mask=file('support.png',support.astype(np.uint8)*255)
    cells=[dict(id=key,camera_id=key,native_class=int(key.split(':')[1]),scan_timestamp_micros=int(key.split(':')[0]),image=image,support=mask) for key in rgb.FIVE_INVENTORY]
    views=[dict(camera_id=key,camera={'id':key,'height':4,'width':4},time=i) for i,key in enumerate(rgb.FIVE_INVENTORY)]
    monkeypatch.setattr(rgb,'validate_context_rgb_reference',lambda *a,**k:dict(complete=True,views=views))
    monkeypatch.setattr(rgb,'evaluate_animation',lambda *a:{})
    monkeypatch.setattr(rgb,'rendering_policy',lambda *a:dict(device='CUDA'))
    monkeypatch.setattr(rgb,'static_context_ownership',lambda s,a,c,camera:support if camera['id']!=missing else np.zeros_like(support))
    result=rgb.evaluate_context_rgb({}, {},{},dict(version=rgb.FIVE_VERSION,cells=cells),evidence_root=tmp_path,case_sha256='0'*64,scoring={},renderer=lambda jobs,**k:[truth for job in jobs])
    assert result['score']==pytest.approx(expected)
    assert result['method']=='equal-three-native-classes; equal-selected-groups-within-class; fixed-five-cells'
