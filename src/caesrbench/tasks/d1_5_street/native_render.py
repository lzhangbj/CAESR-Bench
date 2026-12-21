"""Trusted native-forest renderer. Source Blender files never enter agent/judge pods."""
import hashlib
import json
from pathlib import Path
import sys
import time


def main():
    job=json.loads(Path(sys.argv[sys.argv.index('--')+1]).read_text())
    sys.path[:0]=[str(Path(__file__).resolve().parents[3]),job['packages']]
    import bpy
    import numpy as np
    from PIL import Image
    from mathutils import Matrix
    from caesrbench.tasks.d1_5_street.data import sha256,write_json
    root=Path(job['output']); private=root/'private'; spec=json.loads((private/'snapshot_manifest.json').read_text())
    # Every worker verifies the entire immutable asset set before rendering.
    for row in spec['assets']:
        if sha256(Path(job['source']).parent/row['file'])!=row['sha256']:raise ValueError('Frozen source asset changed')
    fingerprint=sha256(private/'snapshot_manifest.json')
    bpy.ops.wm.open_mainfile(filepath=job['source'])
    scene=bpy.data.scenes['main_scene'];bpy.context.window.scene=scene;scene.frame_set(1)
    anchor=scene.camera
    scene.cycles.dicing_camera=anchor
    scene.cycles.use_camera_cull=False
    scene.cycles.use_distance_cull=False
    scene.render.use_motion_blur=False
    camera=anchor.copy();camera.data=anchor.data.copy();scene.collection.objects.link(camera);scene.camera=camera
    # Preserve original scene, all render layers, lighting, shaders, compositor,
    # color management, geometry-node densities and asset detail.
    scene.render.engine='CYCLES';scene.cycles.device='CPU'
    if job.get('device') == 'CUDA':
        prefs=bpy.context.preferences.addons['cycles'].preferences
        prefs.compute_device_type='CUDA';prefs.get_devices()
        for d in prefs.devices:d.use=d.type=='CUDA'
        if not any(d.use for d in prefs.devices):raise RuntimeError('No CUDA render device')
        scene.cycles.device='GPU'
    scene.cycles.samples=job['samples'];scene.cycles.seed=0;scene.cycles.use_animated_seed=False
    scene.render.resolution_x=job['width'];scene.render.resolution_y=job['height'];scene.render.resolution_percentage=100
    scene.render.threads_mode='FIXED';scene.render.threads=job['threads']
    scene.render.image_settings.file_format='PNG';scene.render.image_settings.color_mode='RGB';scene.render.image_settings.color_depth='8'
    scene.render.use_stamp=False
    layer=scene.view_layers['main_scene'];layer.use_pass_z=True;layer.use_pass_normal=True
    layer.use_pass_position=True;layer.use_pass_material_index=True;layer.pass_alpha_threshold=.5
    material_groups={}
    for material in bpy.data.materials:
        name=material.name.lower()
        index=4 if any(k in name for k in ('water','river','fog')) else (1 if name=='main_terrain' else (2 if any(k in name for k in ('pine','fir','bark','trunk','tree','twig','dead_branch')) else 3))
        material.pass_index=index;material_groups[material.name]=index
    tree=scene.node_tree;rl=tree.nodes.new('CompositorNodeRLayers');rl.scene=scene;rl.layer=layer.name
    sink=tree.nodes.new('CompositorNodeOutputFile');sink.format.file_format='OPEN_EXR';sink.format.color_mode='RGB';sink.format.color_depth='32'
    sink.file_slots.clear()
    for name,socket in [('depth','Depth'),('position','Position'),('normal','Normal'),('material','IndexMA')]:
        sink.file_slots.new(name+'_');tree.links.new(rl.outputs[socket],sink.inputs[-1])
    receipts=[]
    for c in job['cameras']:
        start=time.monotonic();matrix=Matrix(c['world_from_camera'])
        for i in range(3):matrix[i][1]*=-1;matrix[i][2]*=-1
        camera.matrix_world=matrix
        image_path=root/(f'public/observations/{c["id"]}.png' if c['id'].startswith('i') else f'private/hidden/{c["id"]}.png')
        passes=private/'raw_passes'/c['id'];passes.mkdir(parents=True,exist_ok=True);sink.base_path=str(passes)
        scene.render.filepath=str(image_path)
        if bpy.ops.render.render(write_still=True)!={'FINISHED'}:raise RuntimeError('Native render failed')
        def read(name):
            files=list(passes.glob(name+'_*.exr'))
            if len(files)!=1:raise ValueError('Missing native reference pass '+name)
            im=bpy.data.images.load(str(files[0]),check_existing=False)
            try:
                values=np.empty(job['height']*job['width']*4,dtype=np.float32);im.pixels.foreach_get(values)
                return values.reshape(job['height'],job['width'],4)[::-1,:,:3].copy()
            finally:bpy.data.images.remove(im)
        raw=read('depth')[:,:,0];positions=read('position');normals=read('normal');labels=np.rint(read('material')[:,:,0]).astype(np.int16)
        silhouette=np.isfinite(raw)&(raw>0)&(raw<camera.data.clip_end)
        depth=np.where(silhouette,raw,0).astype(np.float32)
        pose=np.asarray(c['world_from_camera']);local=(positions-pose[:3,3])@pose[:3,:3]
        yy,xx=np.indices(depth.shape);safe=np.maximum(local[:,:,2],1e-8)
        px=c['fx']*local[:,:,0]/safe+c['cx'];py=c['fy']*local[:,:,1]/safe+c['cy']
        # Position/normal passes can blend across subpixel surfaces. Reject
        # inconsistent center-ray samples and reflective water, not scene detail.
        valid=silhouette&(local[:,:,2]>0)&np.isfinite(positions).all(2)&(np.linalg.norm(normals,axis=2)>.9)
        valid&=(np.abs(px-(xx+.5))<1)&(np.abs(py-(yy+.5))<1)
        valid&=np.abs(local[:,:,2]-depth)<(.01+.001*depth)
        valid&=np.isin(labels,[1,2,3])
        np.savez_compressed(private/'auxiliary'/(c['id']+'.npz'),depth=depth,silhouette=silhouette,
            position=positions,normal=normals,labels=labels-1,surface_valid=valid)
        with Image.open(image_path) as im:rgb=np.asarray(im.convert('RGB')).copy()
        Image.fromarray(rgb).save(image_path)
        # Preserve raw EXRs privately for reference audits.
        receipts.append(dict(id=c['id'],frame=1,simulation_time=0,scene_sha256=fingerprint,
            seconds=time.monotonic()-start,material_groups=material_groups,surface_fraction=float(valid.mean()),
            preserved=dict(geometry_nodes=True,terrain=True,materials=True,lighting=True,fog=True,compositor=True),
            dicing_camera='Camera1',camera_culling=False,blender=bpy.app.version_string,device=job.get('device','CPU'),
            view_transform=scene.view_settings.view_transform,look=scene.view_settings.look,exposure=scene.view_settings.exposure,
            dof=camera.data.dof.use_dof,denoising=scene.cycles.use_denoising,view_layer_samples={v.name:v.samples for v in scene.view_layers}))
        print('NATIVE_RENDERED',c['id'],receipts[-1]['seconds'],flush=True)
    if sha256(private/'snapshot_manifest.json')!=fingerprint:raise ValueError('Snapshot receipt changed')
    for row in spec['assets']:
        if sha256(Path(job['source']).parent/row['file'])!=row['sha256']:raise ValueError('Source changed during rendering')
    write_json(job['receipt'],receipts)


if __name__=='__main__':main()
