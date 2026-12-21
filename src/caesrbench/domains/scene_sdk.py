"""Public Blender scene registration/capture SDK (development version).

Contains no task generator or reference data. Capture executes in the UNTRUSTED
builder; its output MUST be independently validated before any trusted use.
"""
import json
import copy
import hashlib
from pathlib import Path
if __package__:
    from .scene_limits import PACKAGE_BYTES,CAPTURE_BYTES,VERTICES,TRIANGLES
else:
    from scene_limits import PACKAGE_BYTES,CAPTURE_BYTES,VERTICES,TRIANGLES

_cameras = {}


def save_submission(directory):
    """Save compressed scene.blend and scene.json from registered scene objects.

    Add summary.md and task sidecars, then run the public package command to
    seal hashes. This helper runs during development, never after acceptance.
    """
    import sys
    if __package__:
        from .blend_submission import save_submission as save
    else:
        from blend_submission import save_submission as save
    return save(directory, sys.modules[__name__])


def register_camera(image_id, camera_object, calibration=None):
    if not isinstance(image_id,str) or not image_id or image_id in _cameras:
        raise ValueError('Camera ID must be a unique nonempty string')
    if camera_object.type != 'CAMERA' or camera_object.data.type != 'PERSP':
        raise ValueError('Register a perspective Blender camera')
    if calibration is not None and (type(calibration) is not dict or
            set(calibration)!=set('fx fy cx cy skew distortion'.split())):
        raise ValueError('Calibration must contain fx, fy, cx, cy, skew and distortion [k1,k2,k3,p1,p2]')
    _cameras[image_id] = (camera_object,copy.deepcopy(calibration))


def register_person(person_id, mesh_objects):
    """Label all rendered meshes belonging to one agent-defined person."""
    import re
    if type(person_id) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',person_id):
        raise ValueError('Person ID must use 1..64 ASCII letters, digits, underscores or hyphens')
    objects=list(mesh_objects)
    if not objects:
        raise ValueError('Person needs at least one mesh')
    for obj in objects:
        if obj.type != 'MESH':
            raise ValueError('Register evaluated mesh objects for people')
        if obj.get('caesrbench_context',False):raise ValueError('Context cannot also be person geometry')
        old=obj.get('caesrbench_person_id')
        if old is not None and old != person_id:
            raise ValueError('Ambiguous person membership')
        obj['caesrbench_person_id']=person_id


def register_context(mesh_objects):
    """Explicitly mark non-person context in D1.4."""
    for obj in mesh_objects:
        if obj.type!='MESH' or obj.get('caesrbench_person_id') is not None:
            raise ValueError('Context must be an unassigned mesh')
        obj['caesrbench_context']=True


def camera_record(image_id, obj, width=512, height=512, calibration=None):
    import bpy
    bpy.context.view_layer.update()
    camera = obj.data
    if camera.type != 'PERSP':
        raise ValueError('Register a perspective camera')
    scene = bpy.context.scene
    matrix = obj.matrix_world.copy()
    if any(abs(scale-1)>1e-6 for scale in matrix.to_scale()):
        raise ValueError('Camera transform must have unit scale')
    for row in range(3):
        matrix[row][1] *= -1
        matrix[row][2] *= -1
    projection=obj.calc_matrix_camera(bpy.context.evaluated_depsgraph_get(),x=width,y=height,
                                     scale_x=scene.render.pixel_aspect_x,scale_y=scene.render.pixel_aspect_y)
    intrinsics=dict(fx=projection[0][0]*width/2,fy=projection[1][1]*height/2,
                    cx=(1-projection[0][2])*width/2,cy=(1+projection[1][2])*height/2,
                    skew=0,distortion=[0]*5)
    if calibration is not None:
        intrinsics=copy.deepcopy(calibration)
    return dict(id=image_id,**intrinsics,world_from_camera=[list(row) for row in matrix])


def capture_scene(output, *, image_sizes=None, human_artifact=None):
    """Capture evaluated meshes in world coordinates; fail on unsupported features."""
    import bpy
    scene = bpy.context.scene
    bpy.context.view_layer.update()
    materials = []
    material_ids = {}
    textures=[]
    texture_ids={}
    normal_uv_maps={}
    output=Path(output)
    defaults_material=bpy.data.materials.new('_capture_defaults')
    defaults_material.use_nodes=True
    default_shader=defaults_material.node_tree.nodes.get('Principled BSDF')

    def texture_index(node, colorspace='sRGB'):
        if node.type!='TEX_IMAGE' or node.projection!='FLAT' or node.extension!='REPEAT' or node.interpolation!='Linear':
            raise ValueError('Use a flat RGB PNG image texture with Linear interpolation and Repeat extension')
        if node.inputs['Vector'].is_linked:
            raise ValueError('Use the active render UV map directly; bake mapping nodes before submission')
        image=node.image
        if image is None or image.source!='FILE' or image.file_format!='PNG' or image.colorspace_settings.name!=colorspace or image.is_dirty:
            raise ValueError('Texture must be a saved RGB PNG in '+colorspace+' color space')
        if image.packed_file is not None:
            if image.packed_file.size>PACKAGE_BYTES:
                raise ValueError('Texture exceeds package budget')
            data=bytes(image.packed_file.data)
            if len(data)>PACKAGE_BYTES:
                raise ValueError('Texture exceeds package budget')
        else:
            with open(bpy.path.abspath(image.filepath),'rb') as stream:
                data=stream.read(PACKAGE_BYTES+1)
        if __package__:
            from .texture_assets import decode_texture,validate_metadata
        else:
            from texture_assets import decode_texture,validate_metadata
        decoded=decode_texture(data)
        data=decoded.png()  # Strip arbitrary metadata; emit canonical RGB PNG.
        digest=hashlib.sha256(data).hexdigest()
        if digest in texture_ids:
            return texture_ids[digest]
        record=dict(file='texture_'+digest+'.png',sha256=digest,width=decoded.width,height=decoded.height,bytes=len(data))
        validate_metadata(textures+[record])
        (output.parent/record['file']).write_bytes(data)
        texture_ids[digest]=len(textures)
        textures.append(record)
        return len(textures)-1

    def material_index(mat):
        if mat is None:
            raise ValueError('Every surface must have an explicit supported material')
        if mat.name in material_ids:
            return material_ids[mat.name]
        if not mat.use_nodes:
            raise ValueError('Use a Principled BSDF material')
        nodes = list(mat.node_tree.nodes)
        outputs = [node for node in nodes if node.type == 'OUTPUT_MATERIAL' and node.is_active_output]
        if len(outputs)!=1 or not outputs[0].inputs['Surface'].is_linked:
            raise ValueError('Material needs one active surface output')
        bsdf = outputs[0].inputs['Surface'].links[0].from_node
        if bsdf.type!='BSDF_PRINCIPLED':
            raise ValueError('Use a supported Principled BSDF material')
        allowed_nodes={outputs[0],bsdf}
        allowed_links=[]

        def connection(socket, source_type, source_socket):
            if len(socket.links)!=1:
                raise ValueError('Supported material inputs need exactly one link')
            link=socket.links[0]
            if link.from_node.type!=source_type or link.from_socket.name!=source_socket:
                raise ValueError('Unsupported material connection to '+socket.name)
            allowed_nodes.add(link.from_node)
            allowed_links.append(link)
            return link.from_node

        connection(outputs[0].inputs['Surface'],'BSDF_PRINCIPLED','BSDF')
        texture=orm_texture=normal_texture=None
        normal_strength=1.
        base=bsdf.inputs['Base Color']
        if base.is_linked:
            texture=texture_index(connection(base,'TEX_IMAGE','Color'))
        roughness,metallic=bsdf.inputs['Roughness'],bsdf.inputs['Metallic']
        if roughness.is_linked or metallic.is_linked:
            separate=connection(roughness,'SEPARATE_COLOR','Green')
            if connection(metallic,'SEPARATE_COLOR','Blue')!=separate or separate.mode!='RGB':
                raise ValueError('ORM must use one RGB separator: green roughness, blue metallic')
            image=connection(separate.inputs['Color'],'TEX_IMAGE','Color')
            orm_texture=texture_index(image,'Non-Color')
        if bsdf.inputs['Normal'].is_linked:
            normal=connection(bsdf.inputs['Normal'],'NORMAL_MAP','Normal')
            if normal.space!='TANGENT' or normal.inputs['Strength'].is_linked:
                raise ValueError('Normal maps require tangent space and constant strength')
            normal_strength=float(normal.inputs['Strength'].default_value)
            if not 0<=normal_strength<=10:
                raise ValueError('Normal strength must be finite and between zero and ten')
            image=connection(normal.inputs['Color'],'TEX_IMAGE','Color')
            normal_texture=texture_index(image,'Non-Color')
            normal_uv_maps[len(materials)]=normal.uv_map
        if any(node.mute for node in nodes):
            raise ValueError('Muted material nodes are unsupported')
        if set(nodes)!=allowed_nodes or set(mat.node_tree.links)!=set(allowed_links):
            raise ValueError('Only the bounded base-color, ORM and tangent-normal material graph is supported')
        if human_artifact is not None and (orm_texture is not None or normal_texture is not None):
            raise ValueError('Human capture does not support ORM or normal maps')
        if outputs[0].inputs['Volume'].is_linked or outputs[0].inputs['Displacement'].is_linked:
            raise ValueError('Volume/displacement shaders are unsupported')
        # Compare EVERY other input to pinned Blender defaults; do not silently
        # drop coat/tint/normal/emission/etc. merely because a short list missed it.
        for socket_index,socket in enumerate(bsdf.inputs):
            if socket.name in ('Base Color','Roughness','Metallic') or (socket.name=='Normal' and normal_texture is not None):
                continue
            if socket.is_linked:
                raise ValueError('Unsupported linked material input: '+socket.name)
            if not hasattr(socket,'default_value'):
                continue
            value=socket.default_value
            expected=default_shader.inputs[socket_index].default_value
            if hasattr(value,'__iter__'):
                matches=all(abs(a-b)<1e-6 for a,b in zip(value,expected))
            elif isinstance(value,(float,int)):
                matches=abs(value-expected)<1e-6
            else:
                matches=value==expected
            if not matches:
                raise ValueError('Unsupported nondefault material input: '+socket.name)
        if abs(bsdf.inputs['Base Color'].default_value[3]-1)>1e-6:
            raise ValueError('Base color must be opaque')
        result = dict(color=list(bsdf.inputs['Base Color'].default_value[:3]),
                      roughness=1. if orm_texture is not None else roughness.default_value,
                      metallic=1. if orm_texture is not None else metallic.default_value,texture=texture)
        if orm_texture is not None or normal_texture is not None:
            result.update(orm_texture=orm_texture,normal_texture=normal_texture,normal_strength=normal_strength)
        material_ids[mat.name] = len(materials)
        materials.append(result)
        return len(materials)-1

    meshes = []
    mesh_person_ids = []
    lights = []
    total_vertices = total_triangles = 0
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for instance in depsgraph.object_instances:
        obj = instance.object
        if obj.hide_render:
            continue
        if obj.type == 'MESH':
            mesh = obj.to_mesh(preserve_all_data_layers=True,depsgraph=depsgraph)
            try:
                mesh.calc_loop_triangles()
                total_vertices += len(mesh.vertices)
                total_triangles += len(mesh.loop_triangles)
                vertices = [list(instance.matrix_world @ v.co) for v in mesh.vertices]
                slot_ids = [material_index(slot.material) for slot in obj.material_slots]
                if not slot_ids and mesh.loop_triangles:
                    raise ValueError('Mesh has no material')
                triangles = [list(t.vertices) for t in mesh.loop_triangles]
                indices = [slot_ids[t.material_index] for t in mesh.loop_triangles]
                # Per-corner normals preserve smooth shading under baked scaling.
                normal_matrix = instance.matrix_world.to_3x3().inverted().transposed()
                normals = [[list((normal_matrix @ mesh.corner_normals[k].vector).normalized())
                            for k in t.loops] for t in mesh.loop_triangles]
                textured=any(any(materials[index].get(key) is not None for key in ('texture','orm_texture','normal_texture')) for index in indices)
                layer=next((layer for layer in mesh.uv_layers if layer.active_render),None)
                if textured and layer is None:
                    raise ValueError('Textured meshes require an active render UV map')
                for index in set(indices)&normal_uv_maps.keys():
                    if normal_uv_maps[index] not in ('',layer.name):
                        raise ValueError('Tangent normal map must use the active render UV map')
                    # Capture bakes positions/normals into world space. Only a
                    # proper similarity preserves the tangent frame this way.
                    basis=instance.matrix_world.to_3x3()
                    gram=basis.transposed() @ basis
                    scale2=sum(gram[i][i] for i in range(3))/3
                    if basis.determinant()<=0 or scale2<=0 or any(
                            abs(gram[i][j]-(scale2 if i==j else 0))>1e-6*scale2
                            for i in range(3) for j in range(3)):
                        raise ValueError('Bake reflected, sheared or nonuniform transforms before tangent normal capture')
                uvs=[[list(layer.data[k].uv) for k in t.loops] for t in mesh.loop_triangles] if layer else None
                mesh_person_ids.append(obj.get('caesrbench_person_id',None if obj.get('caesrbench_context',False) else ''))
                meshes.append(dict(vertices=vertices,triangles=triangles,materials=indices,normals=normals,uvs=uvs))
            finally:
                obj.to_mesh_clear()
        elif obj.type == 'LIGHT':
            light = obj.data
            if light.type not in ('POINT','AREA') or light.use_nodes:
                raise ValueError('Only nonscripted point/area lights are supported')
            if light.type=='AREA' and light.shape not in ('SQUARE','RECTANGLE'):
                raise ValueError('Only rectangular area lights are supported')
            lights.append(dict(kind=light.type,matrix=[list(row) for row in instance.matrix_world],
                               color=list(light.color),power=light.energy,size=light.size if light.type=='AREA' else light.shadow_soft_size,
                               size_y=(light.size_y if light.shape=='RECTANGLE' else light.size) if light.type=='AREA' else 0))
        elif obj.type not in ('CAMERA','EMPTY'):
            raise ValueError('Convert visible '+obj.type+' objects to meshes before submission')
    world = scene.world
    if not world or not world.use_nodes:
        raise ValueError('World needs a constant Background shader')
    nodes = list(world.node_tree.nodes)
    background = next((n for n in nodes if n.type=='BACKGROUND'),None)
    if len(nodes)!=2 or background is None or any(i.is_linked for i in background.inputs):
        raise ValueError('Only constant environment lighting is supported')
    links=list(world.node_tree.links)
    if (len(links)!=1 or links[0].from_node!=background or
            links[0].to_node.type!='OUTPUT_WORLD' or not links[0].to_node.is_active_output or
            links[0].to_socket.name!='Surface'):
        raise ValueError('Connect the constant Background to the active World Surface output')
    capture = dict(version='mesh-capture-v2-dev',meshes=meshes,materials=materials,lights=lights,textures=textures,
                   environment=dict(color=list(background.inputs['Color'].default_value[:3]),
                                    strength=background.inputs['Strength'].default_value),
                   cameras=[camera_record(key,obj,*(image_sizes or {}).get(key,(512,512)),calibration=calibration)
                            for key,(obj,calibration) in sorted(_cameras.items())])
    if any('orm_texture' in material for material in materials):
        capture['version']='mesh-capture-v4-pbr-dev'
        for material in materials:
            material.setdefault('orm_texture',None)
            material.setdefault('normal_texture',None)
            material.setdefault('normal_strength',1.)
    if human_artifact is not None:
        capture['version']='mesh-capture-v3-human-dev'
        capture['human']={**human_artifact,'mesh_person_ids':mesh_person_ids}
    encoded = json.dumps(capture,allow_nan=False,separators=(',',':')).encode()
    if len(encoded)+sum(t['bytes'] for t in textures)>CAPTURE_BYTES:
        raise ValueError('Capture bundle exceeds 512 MiB')
    output.write_bytes(encoded)
    return capture
