"""Data-only Blender loader. Run in a fresh controlled renderer, never a builder."""
import argparse
from pathlib import Path
import sys
import tempfile


def load_scene(capture,texture_root=None):
    import bpy
    from mathutils import Matrix
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    pbr=capture.get('version')=='mesh-capture-v4-pbr-dev'
    textures={}
    for index,record in enumerate(capture.get('textures',[])):
        if capture.get('version') == 'mesh-capture-v6-image-dev':
            from .embedded_textures import decode
            decoded=decode(record)
        else:
            if texture_root is None:
                raise ValueError('Captured textures require their bounded asset directory')
            if __package__:
                from .texture_assets import read_texture
            else:
                from texture_assets import read_texture
            decoded=read_texture(texture_root,record)
        # Feed Blender only re-encoded RGB, not arbitrary ancillary PNG payloads.
        with tempfile.TemporaryDirectory(prefix='render-texture-') as folder:
            path=Path(folder)/'image.png'
            path.write_bytes(decoded.png())
            roles=set()
            for material in capture['materials']:
                if material.get('texture')==index:
                    roles.add('sRGB')
                if pbr and (material['orm_texture']==index or material['normal_texture']==index):
                    roles.add('Non-Color')
            # Independent datablocks prevent a shared base/data image from changing
            # the other role's color interpretation. Unused files are still checked.
            for role in sorted(roles or {'sRGB'}):
                image=bpy.data.images.load(str(path),check_existing=False)
                image.colorspace_settings.name=role
                image.pack()
                textures[index,role]=image
    materials = []
    for i, record in enumerate(capture['materials']):
        material = bpy.data.materials.new('material_%d'%i)
        material.use_nodes = True
        shader = material.node_tree.nodes.get('Principled BSDF')
        if record.get('procedural') is not None:
            if __package__:
                from .procedural_materials import install_shader
            else:
                from procedural_materials import install_shader
            install_shader(material, shader, record)
        shader.inputs['Base Color'].default_value = (*record['color'],1)
        shader.inputs['Roughness'].default_value = record['roughness']
        shader.inputs['Metallic'].default_value = record['metallic']
        def image_node(index,role):
            node=material.node_tree.nodes.new('ShaderNodeTexImage')
            node.image=textures[index,role]
            node.interpolation='Linear'
            node.extension='REPEAT'
            node.projection='FLAT'
            return node
        if record.get('texture') is not None:
            node=image_node(record['texture'],'sRGB')
            material.node_tree.links.new(node.outputs['Color'],shader.inputs['Base Color'])
        if pbr and record['orm_texture'] is not None:
            node=image_node(record['orm_texture'],'Non-Color')
            channels=material.node_tree.nodes.new('ShaderNodeSeparateColor')
            channels.mode='RGB'
            material.node_tree.links.new(node.outputs['Color'],channels.inputs['Color'])
            material.node_tree.links.new(channels.outputs['Green'],shader.inputs['Roughness'])
            material.node_tree.links.new(channels.outputs['Blue'],shader.inputs['Metallic'])
            # The packed AO red channel is retained but not multiplied into albedo.
            # Cycles computes geometric occlusion; this matches Blender's glTF
            # importer, which keeps AO as metadata outside the rendered shader.
        if pbr and record['normal_texture'] is not None:
            node=image_node(record['normal_texture'],'Non-Color')
            normal=material.node_tree.nodes.new('ShaderNodeNormalMap')
            normal.space='TANGENT'
            normal.uv_map='UVMap'
            normal.inputs['Strength'].default_value=record['normal_strength']
            material.node_tree.links.new(node.outputs['Color'],normal.inputs['Color'])
            material.node_tree.links.new(normal.outputs['Normal'],shader.inputs['Normal'])
        materials.append(material)
    person_links=capture.get('human',{}).get('mesh_person_ids',[])
    valid_links=(type(person_links) is list and len(person_links)==len(capture['meshes'])
                 and all(x is None or (type(x) is str and 1<=len(x)<=128) for x in person_links))
    person_ids=sorted({x for x in person_links if x is not None}) if valid_links else []
    person_indices={name:i+1 for i,name in enumerate(person_ids)} if len(person_ids)<=32767 else {}
    for i, record in enumerate(capture['meshes']):
        mesh = bpy.data.meshes.new('mesh_%d'%i)
        mesh.from_pydata(record['vertices'],[],record['triangles'])
        mesh.update()
        obj = bpy.data.objects.new(mesh.name,mesh)
        obj.pass_index=person_indices.get(person_links[i],0) if valid_links else 0
        bpy.context.collection.objects.link(obj)
        for material in materials:
            mesh.materials.append(material)
        for face,index in zip(mesh.polygons,record['materials']):
            face.material_index = index
            face.use_smooth = True
        mesh.normals_split_custom_set([normal for face in record['normals'] for normal in face])
        if 'rest_coordinates' in record:
            attribute = mesh.attributes.new('caesrbench_rest_coordinates', 'FLOAT_VECTOR', 'CORNER')
            attribute.data.foreach_set('vector', [v for face in record['rest_coordinates'] for corner in face for v in corner])
        if record.get('uvs') is not None:
            layer=mesh.uv_layers.new(name='UVMap')
            for polygon,uvs in zip(mesh.polygons,record['uvs']):
                for loop,uv in zip(polygon.loop_indices,uvs):
                    layer.data[loop].uv=uv
    for record in capture['lights']:
        light = bpy.data.lights.new('light',record['kind'])
        light.energy = record['power']
        light.color = record['color']
        if record['kind']=='AREA':
            light.shape='RECTANGLE'
            light.size=record['size']
            light.size_y=record['size_y']
        else:
            light.shadow_soft_size=record['size']
        obj = bpy.data.objects.new('light',light)
        bpy.context.collection.objects.link(obj)
        obj.matrix_world=Matrix(record['matrix'])
    scene=bpy.context.scene
    scene.world.use_nodes=True
    background=scene.world.node_tree.nodes.get('Background')
    background.inputs['Color'].default_value=(*capture['environment']['color'],1)
    background.inputs['Strength'].default_value=capture['environment']['strength']
    return scene


def configure_cuda_devices(gpu_count=1):
    """Require the allocated inventory, then enable every allocated CUDA device."""
    import bpy
    if type(gpu_count) is not int or gpu_count not in (1, 2):
        raise ValueError('Expected one or two allocated CUDA devices')
    preferences=bpy.context.preferences.addons['cycles'].preferences
    preferences.compute_device_type='CUDA'
    preferences.get_devices()
    gpus=[item for item in preferences.devices if item.type=='CUDA']
    if len(gpus)!=gpu_count:
        raise ValueError(f'CUDA renderer requires exactly {gpu_count} visible CUDA devices')
    for item in preferences.devices:
        item.use=item.type=='CUDA'


def _render_pinhole(scene,record,output, *, device='CPU', persistent=False,width=512,height=512,linear=False,samples=4096,auxiliary_output=None,denoise=False,view_transform='Standard',gpu_count=1,cpu_threads=4):
    import bpy
    from mathutils import Matrix
    if device not in ('CPU','CUDA'):
        raise ValueError('Renderer device must be CPU or CUDA; no implicit fallback')
    if device=='CUDA':
        configure_cuda_devices(gpu_count)
    if type(cpu_threads) is not int or not 1<=cpu_threads<=32:
        raise ValueError('Invalid renderer CPU thread count')
    camera=bpy.data.cameras.new('render_camera')
    camera.dof.use_dof=False
    camera.sensor_fit='HORIZONTAL'
    camera.sensor_width=36
    camera.lens=record['fx']*36/width
    camera.shift_x=.5-record['cx']/width
    aspect=record['fx']/record['fy']
    camera.shift_y=(record['cy']-height/2)*aspect/width
    camera.clip_start=record.get('clip_start',.01)
    camera.clip_end=record.get('clip_end',100000)
    obj=bpy.data.objects.new('render_camera',camera)
    bpy.context.collection.objects.link(obj)
    matrix=Matrix(record['world_from_camera'])
    for row in range(3):
        matrix[row][1]*=-1
        matrix[row][2]*=-1
    obj.matrix_world=matrix
    scene.camera=obj
    scene.render.engine='CYCLES'
    scene.cycles.device='CPU' if device=='CPU' else 'GPU'
    scene.render.use_persistent_data=persistent
    scene.cycles.samples=samples
    scene.cycles.use_adaptive_sampling=False
    scene.cycles.seed=0
    scene.cycles.use_denoising=False
    if denoise:
        scene.cycles.use_denoising=True
    scene.render.threads_mode='FIXED'
    scene.render.threads=cpu_threads
    scene.render.resolution_x=width
    scene.render.resolution_y=height
    scene.render.pixel_aspect_x=1 if aspect>=1 else 1/aspect
    scene.render.pixel_aspect_y=aspect if aspect>=1 else 1
    scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='OPEN_EXR' if linear else 'PNG'
    scene.render.image_settings.color_mode='RGB'
    scene.render.image_settings.color_depth='32' if linear else '8'
    scene.render.use_stamp=False
    scene.view_settings.view_transform=view_transform
    scene.view_settings.look='None'
    scene.view_settings.exposure=0
    scene.view_settings.gamma=1
    scene.render.filepath=str(output)
    projection=obj.calc_matrix_camera(bpy.context.evaluated_depsgraph_get(),x=width,y=height,
                                     scale_x=scene.render.pixel_aspect_x,scale_y=scene.render.pixel_aspect_y)
    actual=(projection[0][0]*width/2,projection[1][1]*height/2,
            (1-projection[0][2])*width/2,(1+projection[1][2])*height/2)
    if any(abs(a-record[key])>1e-4*max(1,abs(record[key]))
           for a,key in zip(actual,('fx','fy','cx','cy'))):
        raise ValueError('Camera exceeds Blender pinhole representation limits')
    # Cycles Z is an unfiltered camera axial-depth pass. Keep film/background and RGB
    # unchanged; derive geometric support from Z rather than rendered color.
    if auxiliary_output is None:
        if bpy.ops.render.render(write_still=True)!={'FINISHED'}:
            raise RuntimeError('Renderer did not finish')
        return
    import numpy as np
    with tempfile.TemporaryDirectory(prefix='geometry-pass-',dir=Path(output).parent) as folder:
        previous_nodes=scene.use_nodes
        scene.use_nodes=True
        tree=scene.node_tree
        layer=scene.view_layers[0]
        previous_z=layer.use_pass_z
        previous_index=layer.use_pass_object_index
        layer.use_pass_z=True
        layer.use_pass_object_index=True
        layers=tree.nodes.new('CompositorNodeRLayers')
        layers.layer=layer.name
        sink=tree.nodes.new('CompositorNodeOutputFile')
        sink.base_path=folder
        sink.format.file_format='OPEN_EXR'
        sink.format.color_mode='RGB'
        sink.format.color_depth='32'
        sink.file_slots[0].path='depth_'
        tree.links.new(layers.outputs['Depth'],sink.inputs[0])
        sink.file_slots.new('instance_')
        tree.links.new(layers.outputs['IndexOB'],sink.inputs[1])
        try:
            if bpy.ops.render.render(write_still=True)!={'FINISHED'}:
                raise RuntimeError('Renderer did not finish')
            paths=list(Path(folder).glob('depth_*.exr'))
            if len(paths)!=1:
                raise RuntimeError('Missing trusted depth pass')
            loaded=bpy.data.images.load(str(paths[0]),check_existing=False)
            try:
                pixels=np.empty(width*height*4,dtype=np.float32)
                loaded.pixels.foreach_get(pixels)
                distance=pixels.reshape(height,width,4)[::-1,:,0]
                support=np.isfinite(distance)&(distance>0)&(distance<camera.clip_end)
                depth=np.where(support,distance,0).astype(np.float32)
                instance_paths=list(Path(folder).glob('instance_*.exr'))
                if len(instance_paths)!=1:
                    raise RuntimeError('Missing trusted instance pass')
                instance_image=bpy.data.images.load(str(instance_paths[0]),check_existing=False)
                try:
                    instance_pixels=np.empty(width*height*4,dtype=np.float32)
                    instance_image.pixels.foreach_get(instance_pixels)
                    instance=np.rint(instance_pixels.reshape(height,width,4)[::-1,:,0]).astype(np.int32)
                    instance[~support]=0
                finally:
                    bpy.data.images.remove(instance_image)
                np.savez_compressed(auxiliary_output,silhouette=support,depth=depth,instance_index=instance)
            finally:
                bpy.data.images.remove(loaded)
        finally:
            tree.nodes.remove(sink)
            tree.nodes.remove(layers)
            layer.use_pass_z=previous_z
            layer.use_pass_object_index=previous_index
            scene.use_nodes=previous_nodes


def render_camera(scene,record,output, *, device='CPU', persistent=False,width=512,height=512,samples=4096,auxiliary_output=None,gpu_count=1,cpu_threads=4):
    """Render the public projection, including skew/distortion, never ignoring it.

    Pinhole cameras use Blender directly. Skew/distortion uses a square render
    with twice the maximum output dimension and inverse-maps output pixel centers, interpolating
    scene-linear RGB. This fixed resampling policy is public and identical in
    previews and grading. Severe/folded or uncertifiable projections fail closed.
    Optional auxiliary_output writes an NPZ containing center-ray silhouette
    and axial-Z depth (zero background); geometry uses nearest resampling.
    """
    if record['skew']==0 and record['distortion']==[0]*5:
        return _render_pinhole(scene,record,output,device=device,persistent=persistent,width=width,height=height,samples=samples,auxiliary_output=auxiliary_output,gpu_count=gpu_count,cpu_threads=cpu_threads)
    import bpy
    import numpy as np
    if __package__:
        from .camera_projection import inverse_grid
    else:
        from camera_projection import inverse_grid
    x,y=inverse_grid(record,width=width,height=height)
    # Two source pixels of margin keep every bilinear footprint inside the image.
    size=2*max(width,height)
    fx=(size-4)/float(x.max()-x.min())
    fy=(size-4)/float(y.max()-y.min())
    cx=2-fx*float(x.min())
    cy=2-fy*float(y.min())
    source=dict(record,fx=fx,fy=fy,cx=cx,cy=cy,skew=0,distortion=[0]*5)
    with tempfile.TemporaryDirectory(prefix='projection-',dir=Path(output).parent) as folder:
        path=Path(folder)/'source.exr'
        source_aux=Path(folder)/'source_passes.npz' if auxiliary_output is not None else None
        _render_pinhole(scene,source,path,device=device,persistent=persistent,width=size,height=size,linear=True,samples=samples,auxiliary_output=source_aux,gpu_count=gpu_count,cpu_threads=cpu_threads)
        loaded=bpy.data.images.load(str(path),check_existing=False)
        target=None
        try:
            pixels=np.empty(size*size*4,dtype=np.float32)
            loaded.pixels.foreach_get(pixels)
            pixels=pixels.reshape(size,size,4)[::-1]
            u=fx*x+cx-.5
            v=fy*y+cy-.5
            ix,iy=np.floor(u).astype(int),np.floor(v).astype(int)
            if auxiliary_output is not None:
                # Nearest center-ray support/depth avoids blending foreground
                # depth with background zeros at silhouette discontinuities.
                nx,ny=np.floor(u+.5).astype(int),np.floor(v+.5).astype(int)
                with np.load(source_aux,allow_pickle=False) as passes:
                    np.savez_compressed(auxiliary_output,
                        silhouette=passes['silhouette'][ny,nx],depth=passes['depth'][ny,nx],
                        instance_index=passes['instance_index'][ny,nx])
            ax,ay=(u-ix)[...,None],(v-iy)[...,None]
            warped=((1-ay)*((1-ax)*pixels[iy,ix]+ax*pixels[iy,ix+1])+
                    ay*((1-ax)*pixels[iy+1,ix]+ax*pixels[iy+1,ix+1]))
            if not np.all(np.isfinite(warped)):
                raise ValueError('Nonfinite warped render')
            target=bpy.data.images.new('projection_result',width=width,height=height,alpha=False,float_buffer=True)
            target.pixels.foreach_set(np.asarray(warped[::-1],dtype=np.float32).ravel())
            scene.render.image_settings.file_format='PNG'
            scene.render.image_settings.color_depth='8'
            target.save_render(str(output),scene=scene)
        finally:
            bpy.data.images.remove(loaded)
            if target is not None:
                bpy.data.images.remove(target)


def main():
    from mesh_scene import parse_capture,parse_camera,MAX_BYTES
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture',required=True)
    cameras=parser.add_mutually_exclusive_group(required=True)
    cameras.add_argument('--camera')
    cameras.add_argument('--camera-json')
    parser.add_argument('--output',required=True)
    parser.add_argument('--camera-ids',nargs='+',required=True)
    parser.add_argument('--device',choices=('CPU','CUDA'),default='CPU')
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    with open(args.capture,'rb') as stream:
        capture=parse_capture(stream.read(MAX_BYTES+1),args.camera_ids)
    if args.camera_json:
        with open(args.camera_json,'rb') as stream:
            record=parse_camera(stream.read(MAX_BYTES+1))
    else:
        record=next(c for c in capture['cameras'] if c['id']==args.camera)
    render_camera(load_scene(capture,Path(args.capture).parent),record,Path(args.output),device=args.device)


if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    main()
