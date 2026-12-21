"""Data boundary and camera convention tests for the real Hi4D adapter."""
import io
import json
from pathlib import Path
import tarfile

import numpy as np
import pytest
from PIL import Image

from caesrbench.tasks.d1_4_multi_human.data import (
    camera_record, extract_instant, load_obj, numeric_npz, prepare_case, _project, generic_body_profile,
)
from caesrbench.tasks.d1_4_multi_human.check_case import check_case


def test_camera_projection_preserves_pixel_centers_and_distortion():
    k = np.array([[800., 3., 470.], [0., 900., 640.], [0., 0., 1.]])
    e = np.column_stack([np.eye(3), [0., 0., 4.]])
    cam = camera_record(k, e, [.1, .2, .003, .004, .5], (940, 1280), (752, 1024))
    assert cam['distortion'] == [.1, .2, .5, .003, .004]
    assert np.allclose(np.asarray(cam['world_from_camera'])[:3, 3], [0, 0, -4])
    uv, z = _project(np.array([[0., 0., 0.]]), cam)
    assert np.allclose(uv, [[(470.5)*.8-.5, (640.5)*.8-.5]])
    assert z[0] == 4
    e[0, 0] = -1
    with pytest.raises(ValueError):
        camera_record(k, e, np.zeros(5), (940, 1280), (752, 1024))


def test_npz_refuses_pickle(tmp_path):
    path = tmp_path/'bad.npz'
    np.savez(path, executable=np.array([{'x': 1}], dtype=object))
    with pytest.raises(ValueError):
        numeric_npz(path)


@pytest.mark.parametrize('kind', ['traversal', 'symlink', 'duplicate'])
def test_archive_rejects_unsafe_members(tmp_path, kind):
    archive = tmp_path/'data.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        name = 'pair21/hug21/../../meta.npz' if kind == 'traversal' else 'pair21/hug21/meta.npz'
        member = tarfile.TarInfo(name)
        if kind == 'symlink':
            member.type = tarfile.SYMTYPE; member.linkname = '/tmp/elsewhere'
            tar.addfile(member)
        else:
            member.size = 1
            tar.addfile(member, io.BytesIO(b'a'))
            if kind == 'duplicate':
                tar.addfile(member, io.BytesIO(b'b'))
    with pytest.raises(ValueError):
        extract_instant(archive, tmp_path/'output')


def _fixture(root):
    def npz(name, **data):
        path = root/name; path.parent.mkdir(parents=True, exist_ok=True); np.savez(path, **data)
    npz('meta.npz', num_persons=2, start=1, end=2)
    k = np.array([[30., 0., 31.5], [0., 30., 39.5], [0., 0., 1.]])
    e = np.column_stack([np.eye(3), [0., 0., 4.]])
    ids = [4, 16, 28, 40, 52, 64, 76, 88]
    npz('cameras/rgb_cameras.npz', ids=ids, intrinsics=np.tile(k, (8, 1, 1)),
        extrinsics=np.tile(e, (8, 1, 1)), dist_coeffs=np.zeros((8, 5)))
    verts = np.zeros((2, 6890, 3)); verts[:, 1, 1] = 1.7
    npz('smpl/000001.npz', verts=verts, joints_3d=np.zeros((2, 24, 3)))
    npz('seg/mesh_seg_mask/mesh-f00001.npz', faces_mask=[0, 1], source='snarf')
    (root/'frames').mkdir()
    (root/'frames/mesh-f00001.obj').write_text('v -1 0 0\nv 0 0 0\nv -1 1 0\nv 1 0 0\nv 1 1 0\nf 1 2 3\nf 2 4 5\n')
    for camera in ids:
        path = root/f'images/{camera}/000001.jpg'; path.parent.mkdir(parents=True)
        Image.new('RGB', (64, 80), 'white').save(path)
        for person in ('0', '1', 'all'):
            path = root/f'seg/img_seg_mask/{camera}/{person}/000001.png'; path.parent.mkdir(parents=True)
            Image.new('L', (64, 80), 255).save(path)


def test_case_images_only_and_same_instant(tmp_path):
    source, output = tmp_path/'source', tmp_path/'case'
    _fixture(source)
    ref = prepare_case(source, output, frame=1, max_edge=64, per_person=12)
    assert ref['scientific_admission'] is False
    assert ref['instance_source'] == 'snarf'
    assert len(ref['cameras']['inputs']) == 6 and len(ref['cameras']['hidden']) == 2
    assert {c['source_frame'] for rows in ref['cameras'].values() for c in rows} == {1}
    public = output/'public'
    assert not list(public.rglob('*.npz'))
    assert len(list(public.rglob('*.png'))) == 6
    profile = json.loads((public/'task_profile.json').read_text())
    assert set(map(tuple, profile['image_sizes'].values())) == {(51, 64)}
    assert profile['smplx'] == generic_body_profile()
    assert profile['smplx']['model_directory'] == '/stage/models'
    for path in public.rglob('*.json'):
        text = path.read_text()
        assert 'source_camera' not in text and 'world_from_camera' not in text and 'smpl_joints' not in text
    arrays = numeric_npz(output/'private/reference.npz')
    assert np.array_equal(np.unique(arrays['labels'], return_counts=True)[1], [12, 12])
    assert arrays['smpl_joints'].shape == (2, 24, 3)
    assert check_case(output)['structural_validation'] == 'passed'
    with pytest.raises(ValueError, match='empty'):
        prepare_case(source, output, frame=1)


@pytest.mark.parametrize('defect', ['model_hash', 'extra_file', 'metadata', 'frame', 'source_id', 'camera_size', 'missing_mask', 'wrong_mask'])
def test_case_checker_rejects_reference_leaks_and_contract_drift(tmp_path, defect):
    source, output = tmp_path/'source', tmp_path/'case'
    _fixture(source)
    prepare_case(source, output, frame=1, max_edge=64, per_person=12)
    if defect == 'extra_file':
        (output/'public/reference.npz').write_bytes(b'private')
    elif defect == 'metadata':
        from PIL.PngImagePlugin import PngInfo
        path = output/'public/observations/image_00.png'
        with Image.open(path) as image:
            pixels = image.copy()
        info = PngInfo(); info.add_text('source', 'hidden_source')
        pixels.save(path, pnginfo=info)
        from caesrbench.tasks.d1_4_multi_human.data import _sha
        path_json = output/'public/observations.json'
        rows = json.loads(path_json.read_text()); rows[0]['sha256'] = _sha(path)
        path_json.write_text(json.dumps(rows))
    else:
        path = output/('public/task_profile.json' if defect == 'model_hash' else 'private/reference.json')
        value = json.loads(path.read_text())
        if defect == 'model_hash': value['smplx']['model_hashes']['neutral'] = '0'*64
        elif defect == 'frame': value['cameras']['hidden'][0]['source_frame'] = 2
        elif defect == 'source_id':
            path = output/'public/observations.json'; value = json.loads(path.read_text())
            value[0]['source_frame'] = 1
        elif defect == 'camera_size': value['cameras']['inputs'][0]['width'] += 1
        elif defect == 'missing_mask': del value['cameras']['hidden'][0]['mask']
        elif defect == 'wrong_mask': value['cameras']['hidden'][0]['mask'] = 'private/masks/image_00_all.png'
        path.write_text(json.dumps(value))
    with pytest.raises(ValueError):
        check_case(output)


def test_private_bundle_preserves_hidden_foreground_masks(tmp_path):
    from caesrbench.runtime.d1_smoke import private_bundle
    source, output = tmp_path/'source', tmp_path/'case'
    _fixture(source)
    prepare_case(source, output, frame=1, max_edge=64, per_person=12)
    bundle = private_bundle(output, tmp_path/'judge_stage/private')
    reference = json.loads((bundle/'reference.json').read_text())
    for camera in reference['cameras']['hidden']:
        assert camera['mask'] == f"private/masks/{camera['id']}_all.png"
        from caesrbench.tasks.d1_common.evaluation import safe_path
        mask = safe_path(bundle.parent, camera['mask'])
        assert mask.is_file()
        assert mask.read_bytes() == (output/camera['mask']).read_bytes()


def test_obj_does_not_follow_external_materials(tmp_path):
    path = tmp_path/'scan.obj'
    path.write_text('mtllib ../../secrets\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1/1 2/2 3/3\n')
    vertices, triangles = load_obj(path)
    assert vertices.shape == (3, 3)
    assert triangles.tolist() == [[0, 1, 2]]
