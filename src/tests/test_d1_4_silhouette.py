import numpy as np
import pytest
from caesrbench.tasks.d1_4_multi_human.silhouette import compare_people


def scene(ids):return dict(meshes=[{} for _ in ids],human=dict(mesh_person_ids=ids))
def test_fixed_people_perfect_and_swapped():
    capture=scene(['alice','bob']);index=np.array([[1,2],[0,0]])
    masks={'0':index==1,'1':index==2};matches=[dict(person_id='alice',reference_index=0),dict(person_id='bob',reference_index=1)]
    good=compare_people(capture,index,masks,matches)
    assert good['person_balanced_iou']==1
    swapped=np.array([[2,1],[0,0]])
    assert compare_people(capture,swapped,masks,matches)['person_balanced_iou']==0


def test_missing_extra_people_and_duplicate_mesh_links():
    capture=scene(['a','a','extra']);index=np.array([[1,0,2]])
    masks={'0':np.array([[1,0,0]]),'1':np.array([[0,1,0]])}
    result=compare_people(capture,index,masks,[dict(person_id='a',reference_index=0)])
    assert result['person_balanced_iou']==pytest.approx(1/3)
    assert result['reference_people'][1]['person_id'] is None
    assert len(result['unmatched_predicted_people'])==1


def test_invalid_mapping_unavailable_and_indices_rejected():
    capture=scene(['a'])
    assert compare_people(capture,[[1]],{'0':[[1]]},[])['status']=='unavailable'
    with pytest.raises(ValueError):compare_people(capture,[[2]],{'0':[[1]]},[dict(person_id='a',reference_index=0)])


def test_occluded_unmatched_person_never_earns_empty_agreement():
    result=compare_people(scene(["a","extra"]),[[1]],{"0":[[1]]},[dict(person_id="a",reference_index=0)])
    assert result["person_balanced_iou"]==.5
    assert result["unmatched_predicted_people"][0]["silhouette_iou"]==0
