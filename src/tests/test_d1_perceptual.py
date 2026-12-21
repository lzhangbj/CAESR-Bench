import json
from pathlib import Path
import numpy as np
import pytest
from caesrbench.tasks.d1_common.perceptual import DEFAULT_WEIGHTS, WEIGHTS_SHA256, load_weights, preprocess, distance_arrays


def test_reference_mask_cannot_hide_predicted_misses():
    a=np.zeros((100,400,3),np.float32);b=np.ones_like(a);mask=np.zeros((100,400),bool);mask[20:80,100:300]=True
    aa,bb=preprocess(a,b,mask)
    assert aa.shape==bb.shape==(64,256,3)
    assert np.all(aa[0]==.5) and np.all(bb[0]==.5)
    assert np.mean(abs(aa-bb))>0
    with pytest.raises(ValueError):preprocess(a,b,np.zeros_like(mask))
    with pytest.raises(ValueError):preprocess(a,np.full_like(a,np.nan))


def test_offline_weights_reject_substitution(tmp_path):
    p=tmp_path/'weights.npz';p.write_bytes(b'not pinned weights')
    with pytest.raises(ValueError,match='hash mismatch'):load_weights(str(p))
    q=tmp_path/'link.npz';q.symlink_to(p)
    with pytest.raises(ValueError,match='Invalid pinned'):load_weights(str(q))


@pytest.mark.skipif(not DEFAULT_WEIGHTS.exists(),reason='Pinned optional LPIPS assets absent')
def test_offline_metric_official_golden_and_identity():
    weights=load_weights(str(DEFAULT_WEIGHTS.resolve()))
    rng=np.random.default_rng(41)
    a=rng.random((64,64,3),dtype=np.float32);b=np.clip(a*.5+.2,0,1)
    mask=np.ones((64,64),bool);mask[:16]=False
    a,b=preprocess(a,b,mask)
    # Official lpips0.1.4 AlexNet0.1 output from the independent export parity run.
    assert abs(distance_arrays(a,b,weights)-0.06432189047336578)<2e-6
    assert distance_arrays(a,a,weights)==0
    assert abs(distance_arrays(a,b,weights)-distance_arrays(b,a,weights))<1e-7


@pytest.mark.skipif(not DEFAULT_WEIGHTS.exists(),reason='Pinned optional LPIPS assets absent')
def test_judge_runtime_has_pinned_offline_weights():
    import hashlib
    from caesrbench.runtime.d1_stages import runtime_files
    files=runtime_files('D1.4','judge',accepted_body_sha256='a'*64,lpips_weights=DEFAULT_WEIGHTS)
    assert hashlib.sha256(files['lpips_alex_v01.npz']).hexdigest()==WEIGHTS_SHA256
    command=files['judge.py'].decode()
    assert "'--lpips-weights','/stage/runtime/lpips_alex_v01.npz'" in command
    assert "'--require-body-binding'" in command
