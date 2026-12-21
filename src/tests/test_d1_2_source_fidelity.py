"""Independent source textures and native views are required for PBR admission."""
import copy
import hashlib
import json
import struct
from pathlib import Path
import numpy as np
import pytest
from caesrbench.domains.texture_assets import TextureImage
from caesrbench.tasks.d1_2_complex_object import readiness as r
from caesrbench.tasks.d1_2_complex_object.qualification_admission import source_pbr_fidelity


def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value))


@pytest.fixture
def bound(tmp_path,monkeypatch):
    case=tmp_path/'case';root=tmp_path/'fidelity'
    (root/'sources').mkdir(parents=True);(root/'native').mkdir()
    (root/'sources/native_parity.py').write_bytes(b'native fixture')
    (root/'sources/mesh_renderer.py').write_bytes(b'renderer fixture')
    renderer=r.digest(root/'sources/mesh_renderer.py')
    monkeypatch.setattr(r,'runtime_manifest',lambda:dict(judge={'caesrbench/domains/mesh_renderer.py':renderer}))
    pixels=[b'\x80\x40\x20',b'\xff\x80\x00',b'\x80\x80\xff']
    images=[TextureImage(1,1,pixel).png() for pixel in pixels]
    blobs=b'';views=[];records=[]
    (case/'private').mkdir(parents=True)
    for image in images:
        views.append(dict(buffer=0,byteOffset=len(blobs),byteLength=len(image)));blobs+=image
        digest=hashlib.sha256(image).hexdigest();name=f'texture_{digest}.png'
        (case/'private'/name).write_bytes(image)
        records.append(dict(file=name,sha256=digest,width=1,height=1,bytes=len(image)))
    gltf=dict(materials=[dict(name='mat',normalTexture={'index':2},occlusionTexture={'index':1},
        pbrMetallicRoughness=dict(baseColorTexture={'index':0},metallicRoughnessTexture={'index':1}))],
        textures=[dict(source=i) for i in range(3)],images=[dict(bufferView=i) for i in range(3)],bufferViews=views)
    encoded=json.dumps(gltf).encode();encoded+=b' '*((-len(encoded))%4);blobs+=b'\0'*((-len(blobs))%4)
    source=tmp_path/'source.glb'
    source.write_bytes(struct.pack('<III',0x46546c67,2,28+len(encoded)+len(blobs))+
        struct.pack('<II',len(encoded),0x4e4f534a)+encoded+struct.pack('<II',len(blobs),0x004e4942)+blobs)
    source_sha=r.digest(source)
    write(case/'private/provenance.json',dict(source_sha256=source_sha,
        conversion=dict(source_material_names=['mat'],excluded_geometry=['stool'])))
    write(case/'private/oracle_capture.json',dict(materials=[dict(color=[1]*3,roughness=1,metallic=1,
        normal_strength=1,texture=0,orm_texture=1,normal_texture=2)],textures=records))
    write(case/'private/reference.json',dict(cameras=dict(inputs=[dict(id='i00',image='private/image.png',auxiliary='private/pass.npz')],hidden=[])))
    (case/'private/image.png').write_bytes(images[0]);np.savez(case/'private/pass.npz',silhouette=np.ones((1,1),bool))
    (root/'native/i00.png').write_bytes(images[0])
    write(root/'native/native_parity.json',dict(source_sha256=source_sha,blender_version='4.5.3 LTS',
        samples=128,render_device='CPU',normalized_bounds_max_error=1e-8,removed_meshes=['stool'],
        renders=[dict(id='i00',file='i00.png',sha256=r.digest(root/'native/i00.png'))]))
    evidence=dict(root=str(root),source_path=str(source),source_sha256=source_sha,renderer_sha256=renderer,
        native_driver_sha256=r.digest(root/'sources/native_parity.py'),
        artifacts={p.relative_to(root).as_posix():r.digest(p) for p in root.rglob('*') if p.is_file()})
    return case,root,evidence


def test_exact_source_channels_and_native_image_pass(bound):
    case,_,evidence=bound
    assert source_pbr_fidelity(case,evidence)


@pytest.mark.parametrize('field',['texture','orm_texture','normal_texture','normal_strength'])
def test_material_change_rejected(bound,field):
    case,_,evidence=bound
    path=case/'private/oracle_capture.json';capture=json.loads(path.read_text())
    capture['materials'][0][field]=.5 if field=='normal_strength' else (capture['materials'][0][field]+1)%3
    write(path,capture)
    assert not source_pbr_fidelity(case,evidence)


@pytest.mark.parametrize('target',['source','renderer','native_image','removed_part','missing_view'])
def test_false_source_or_native_evidence_rejected(bound,target):
    case,root,evidence=bound
    if target=='source':Path(evidence['source_path']).write_bytes(b'changed')
    elif target=='renderer':(root/'sources/mesh_renderer.py').write_bytes(b'changed')
    elif target=='native_image':
        image=root/'native/i00.png';image.write_bytes(TextureImage(1,1,b'\xff\xff\xff').png())
        path=root/'native/native_parity.json';record=json.loads(path.read_text())
        record['renders'][0]['sha256']=r.digest(image);write(path,record)
        evidence['artifacts']['native/i00.png']=r.digest(image)
        evidence['artifacts']['native/native_parity.json']=r.digest(path)
    else:
        path=root/'native/native_parity.json';record=json.loads(path.read_text())
        record['removed_meshes' if target=='removed_part' else 'renders']=[]
        write(path,record);evidence['artifacts']['native/native_parity.json']=r.digest(path)
    assert not source_pbr_fidelity(case,evidence)
