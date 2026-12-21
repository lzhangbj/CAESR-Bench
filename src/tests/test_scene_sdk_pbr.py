"""Real Blender tests for the deliberately bounded SDK PBR capture graph."""
import json
from pathlib import Path
import pytest
from test_d1_blend_loader import blender_binary, run_blender, ROOT


@pytest.fixture(scope='module')
def captures(tmp_path_factory):
    binary = blender_binary()
    if not binary:
        pytest.skip('Blender executable unavailable')
    directory = tmp_path_factory.mktemp('sdk-pbr')
    expression = r'''import bpy,sys,json
from pathlib import Path
sys.path.insert(0,SOURCE)
from caesrbench.domains import scene_sdk
from caesrbench.perception.evidence import RGBImage
root=Path(DESTINATION)
texture=root/'source.png';texture.write_bytes(RGBImage(2,2,b'\x80\x90\xff'*4).png())
results={}
for kind in ('v2','pbr','orm_only','normal_only','active_uv','renamed_uv','mixed','wrong_space','wrong_uv','missing_uv','wrong_color_space','wrong_channel','separate_hsv','extra_node','extra_link','muted_map','muted_separator','mapped_vector','linked_strength','normal_nonuniform','normal_reflection','normal_uniform','human'):
 bpy.ops.wm.read_factory_settings(use_empty=True);scene_sdk._cameras.clear()
 scene=bpy.context.scene;scene.world=bpy.data.worlds.new('World');scene.world.use_nodes=True
 bpy.ops.mesh.primitive_plane_add();obj=bpy.context.object
 material=bpy.data.materials.new('PBR');material.use_nodes=True;obj.data.materials.append(material)
 nodes=material.node_tree.nodes;links=material.node_tree.links;shader=nodes.get('Principled BSDF')
 def tex(space):
  node=nodes.new('ShaderNodeTexImage');node.image=bpy.data.images.load(str(texture),check_existing=False)
  node.image.colorspace_settings.name=space;return node
 base=tex('sRGB');links.new(base.outputs['Color'],shader.inputs['Base Color'])
 if kind!='v2':
  if kind!='normal_only':
   orm=tex('Non-Color');separate=nodes.new('ShaderNodeSeparateColor');separate.mode='RGB'
   links.new(orm.outputs['Color'],separate.inputs['Color'])
   links.new(separate.outputs['Green'],shader.inputs['Roughness']);links.new(separate.outputs['Blue'],shader.inputs['Metallic'])
  if kind!='orm_only':
   image=tex('Non-Color');normal=nodes.new('ShaderNodeNormalMap');normal.space='TANGENT';normal.uv_map='UVMap'
   links.new(image.outputs['Color'],normal.inputs['Color']);links.new(normal.outputs['Normal'],shader.inputs['Normal'])
 if kind=='active_uv':normal.uv_map=''
 if kind=='renamed_uv':obj.data.uv_layers[0].name='SourceUV';normal.uv_map='SourceUV'
 if kind=='mixed':
  bpy.ops.mesh.primitive_plane_add(location=(2,0,0));plain=bpy.data.materials.new('Plain');plain.use_nodes=True;bpy.context.object.data.materials.append(plain)
 if kind=='wrong_space':normal.space='OBJECT'
 if kind=='wrong_uv':normal.uv_map='OtherUV'
 if kind=='missing_uv':obj.data.uv_layers.remove(obj.data.uv_layers[0])
 if kind=='wrong_color_space':image.image.colorspace_settings.name='sRGB'
 if kind=='wrong_channel':links.new(separate.outputs['Red'],shader.inputs['Roughness'])
 if kind=='separate_hsv':separate.mode='HSV'
 if kind=='muted_map':normal.mute=True
 if kind=='muted_separator':separate.mute=True
 if kind=='extra_node':nodes.new('ShaderNodeValue')
 if kind=='extra_link':links.new(separate.outputs['Red'],shader.inputs['Alpha'])
 if kind=='mapped_vector':
  mapping=nodes.new('ShaderNodeTexCoord');links.new(mapping.outputs['UV'],image.inputs['Vector'])
 if kind=='linked_strength':links.new(separate.outputs['Red'],normal.inputs['Strength'])
 if kind=='normal_nonuniform':obj.scale=(1,2,1)
 if kind=='normal_reflection':obj.scale=(-1,1,1)
 if kind=='normal_uniform':obj.scale=(2,2,2);obj.rotation_euler=(.3,.2,.7)
 try:
  record=scene_sdk.capture_scene(root/(kind+'.json'),human_artifact={} if kind=='human' else None)
  results[kind]=dict(accepted=True,record=record)
 except ValueError as exc:results[kind]=dict(accepted=False,error=str(exc))
(root/'results.json').write_text(json.dumps(results))
'''.replace('SOURCE', repr(str(ROOT/'src'))).replace('DESTINATION', repr(str(directory)))
    result=run_blender(binary,expression)
    assert result.returncode == 0,result.stdout+result.stderr
    return json.loads((directory/'results.json').read_text())


@pytest.mark.parametrize('kind', ['v2','pbr','orm_only','normal_only','active_uv','renamed_uv','mixed','normal_uniform'])
def test_supported_capture(captures,kind):
    result=captures[kind]
    assert result['accepted'],result
    record=result['record']
    assert record['version']==('mesh-capture-v2-dev' if kind=='v2' else 'mesh-capture-v4-pbr-dev')
    assert len(record['textures'])==1  # Role color spaces do not change PNG bytes.
    for material in record['materials']:
        assert set(material)==set('color roughness metallic texture'.split()) | (set() if kind=='v2' else set('orm_texture normal_texture normal_strength'.split()))
        if material.get('orm_texture') is not None:
            assert material['roughness']==material['metallic']==1
    if kind=='mixed':
        plain=next(m for m in record['materials'] if m['texture'] is None)
        assert plain['normal_texture'] is plain['orm_texture'] is None
        assert plain['normal_strength']==1
    assert all(mesh['uvs'] is not None for mesh in record['meshes'])


@pytest.mark.parametrize('kind', ['wrong_space','wrong_uv','missing_uv','wrong_color_space','wrong_channel','separate_hsv','extra_node','extra_link','muted_map','muted_separator','mapped_vector','linked_strength','normal_nonuniform','normal_reflection','human'])
def test_unsupported_capture_rejected(captures,kind):
    assert not captures[kind]['accepted'],captures[kind]
