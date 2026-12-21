"""Generic model hashing must also work in the Python 3.10 agent runtime."""
import hashlib
import numpy as np
import pytest
from caesrbench.domains import smplx_numpy


def test_model_hashing_without_python311_file_digest(tmp_path,monkeypatch):
    path=tmp_path/'model.npz'
    np.savez(path,v_template=np.zeros((1,3)),posedirs=np.zeros((1,3,486)),
             J_regressor=np.zeros((55,1)),kintree_table=np.zeros((2,55),int),
             weights=np.zeros((1,55)),shapedirs=np.zeros((1,3,400)))
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.setattr(smplx_numpy,'MODEL_HASHES',{'male':digest})
    monkeypatch.delattr(hashlib,'file_digest',raising=False)
    model=smplx_numpy._load_model(path,'male')
    assert model['shapedirs'].shape==(1,3,20)
    path.write_bytes(path.read_bytes()+b'altered')
    with pytest.raises(ValueError,match='Generic model hash mismatch'):
        smplx_numpy._load_model(path,'male')
