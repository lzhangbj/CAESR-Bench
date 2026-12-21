"""Reject malformed and aggregate-expanding native numeric captures preallocation."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import numpy as np
from caesrbench.domains.construction_artifact import digest
from caesrbench.tasks.d3_construction.evaluation import load_capture


def npy_header(shape,dtype='<f8'):
    stream=io.BytesIO()
    np.lib.format.write_array_header_1_0(stream,{'descr':dtype,'fortran_order':False,'shape':shape})
    return stream.getvalue()


class CaptureBoundsTests(unittest.TestCase):
    def make_capture(self,root,queries=1):
        entries=[]
        for i in range(queries):
            folder=root/f'q{i}';folder.mkdir()
            np.savez_compressed(folder/'body.npz',vertices=np.array([[0,0,0],[1,0,0],[0,1,0]],float),triangles=np.array([[0,1,2]],np.int32))
            entries.append({'query':{'id':f'q{i}','time':float(i),'controls':{}},'regions':{'body':{'file':'body.npz','vertices':3,'triangles':1}},'renders':[]})
        record={'version':'d3-native-samples-v2','task_id':'D3.4','package':{'version':'d3-native-artifact-v2','task_id':'D3.4'},'benchmark_eligible':False,'queries':entries}
        self.write(root,record);return record

    def write(self,root,record):
        record['files']={p.relative_to(root).as_posix():digest(p) for p in root.rglob('*') if p.is_file() and p.name!='capture.json'}
        (root/'capture.json').write_text(json.dumps(record))

    def replace_archive(self,root,vertex_payload):
        path=root/'q0/body.npz'
        tri=io.BytesIO();np.save(tri,np.array([[0,1,2]],np.int32),allow_pickle=False)
        with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('vertices.npy',vertex_payload);archive.writestr('triangles.npy',tri.getvalue())

    def test_valid_and_task_revision_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);record=self.make_capture(root)
            self.assertEqual(len(load_capture(root)[1]['q0']['body']['vertices']),3)
            for key,value in [('version','legacy'),('task_id','D3.5.2')]:
                altered={**record,key:value};self.write(root,altered)
                with self.assertRaises(ValueError):load_capture(root)
            record['package']['task_id']='D3.3';self.write(root,record)
            with self.assertRaisesRegex(ValueError,'task mismatch'):load_capture(root)

    def test_huge_shape_rejected_before_numpy_load(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);record=self.make_capture(root)
            self.replace_archive(root,npy_header((10**12,3)));self.write(root,record)
            with patch('numpy.load',side_effect=AssertionError('must not allocate')):
                with self.assertRaisesRegex(ValueError,'header shape'):load_capture(root)

    def test_truncated_payload_and_object_dtype_rejected_before_load(self):
        for payload in (npy_header((3,3))+b'\0',npy_header((3,3),'|O')):
            with tempfile.TemporaryDirectory() as folder:
                root=Path(folder);record=self.make_capture(root)
                self.replace_archive(root,payload);self.write(root,record)
                with patch('numpy.load',side_effect=AssertionError('must not allocate')):
                    with self.assertRaises(ValueError):load_capture(root)

    def test_aggregate_inflation_across_queries(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);self.make_capture(root,queries=2)
            with zipfile.ZipFile(root/'q0/body.npz') as archive: one=sum(i.file_size for i in archive.infolist())
            with self.assertRaisesRegex(ValueError,'Aggregate inflated'):load_capture(root,max_numeric_bytes=one+1)

    def test_metadata_counts_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);record=self.make_capture(root,queries=2)
            with self.assertRaisesRegex(ValueError,'query limit'):load_capture(root,max_queries=1)
            record['queries'][0]['regions']={};self.write(root,record)
            with self.assertRaisesRegex(ValueError,'region limit'):load_capture(root)

    def test_coordinate_magnitude_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);record=self.make_capture(root)
            # abs(int64.min) overflows to a negative integer; bounds must not
            # accidentally accept it before geometric arithmetic converts it.
            for value in (1e300,np.iinfo(np.int64).min):
                np.savez_compressed(root/'q0/body.npz',vertices=np.array([[value,0,0],[0,1,0],[0,0,1]]),triangles=np.array([[0,1,2]]))
                self.write(root,record)
                with self.assertRaisesRegex(ValueError,'Coordinate magnitude'):load_capture(root)

    def test_render_receipt_shape_and_duplicate_cameras(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);record=self.make_capture(root)
            path=root/'q0/front.png';Image.new('RGB',(8,8)).save(path)
            render=dict(camera='front',file='front.png',sha256=digest(path))
            record['queries'][0]['renders']=[render];record['render_policy']={'resolution':[8,8]}
            self.write(root,record);load_capture(root)
            with self.assertRaisesRegex(ValueError,'pixel limit'):load_capture(root,max_image_pixels=63)
            record['render_policy']['resolution']=[16,16];self.write(root,record)
            with self.assertRaisesRegex(ValueError,'resolution mismatch'):load_capture(root)
            record['render_policy']['resolution']=[8,8];record['queries'][0]['renders'].append(render);self.write(root,record)
            with self.assertRaisesRegex(ValueError,'Duplicate rendered'):load_capture(root)


if __name__=='__main__':unittest.main()
