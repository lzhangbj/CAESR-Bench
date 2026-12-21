"""Blender 4.5.3 rendering only, of unmodified native libuipc vertex states."""
from pathlib import Path
import argparse,sys,json,os
import bpy,numpy as np
from mathutils import Vector

def main():
    job=json.loads(Path(sys.argv[sys.argv.index('--')+1]).read_text()); pub=Path(job['public'])
    assert bpy.app.version==(4,5,3)
    d=dict(np.load(job['states']));restfile=dict(np.load(pub/'cloth_rest.npz'));sceneinfo=json.loads((pub/'scene.json').read_text())
    d['faces']=restfile['faces'];d['pinned_ids']=sceneinfo['attachment_nodes']
    pos=d['positions'];rest=restfile['positions'];dest=Path(job['output']);dest.mkdir(parents=True,exist_ok=True)
    bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
    sc=bpy.context.scene;sc.render.engine='CYCLES';sc.cycles.samples=job["samples"];sc.cycles.use_denoising=True;sc.cycles.denoising_use_gpu=True;sc.render.use_persistent_data=True;sc.render.threads_mode='FIXED';sc.render.threads=4
    prefs=bpy.context.preferences.addons['cycles'].preferences;prefs.compute_device_type='CUDA';prefs.get_devices()
    for dev in prefs.devices: dev.use=dev.type=='CUDA'
    enabled=[dict(name=dev.name,id=dev.id,type=dev.type) for dev in prefs.devices if dev.use and dev.type=='CUDA']
    device_receipt=dict(blender=bpy.app.version_string,compute_device_type=prefs.compute_device_type,
        enabled_cuda_device_count=len(enabled),enabled_cuda_devices=enabled,
        cuda_visible_devices=os.environ.get('CUDA_VISIBLE_DEVICES'),expected_gpu=job.get('expected_gpu'))
    (dest/'renderer_devices.json').write_text(json.dumps(device_receipt,indent=2)+'\n')
    if job.get('expected_gpu') is not None:
        assert len(enabled)==1, 'Leased preview must expose exactly one CUDA device'
        assert device_receipt['cuda_visible_devices']==job['expected_gpu']['uuid'], 'Preview GPU mask changed'
    sc.cycles.device='GPU';sc.render.resolution_x=job["width"];sc.render.resolution_y=job["width"]*3//4;sc.render.resolution_percentage=100
    sc.view_settings.view_transform='AgX';sc.world.use_nodes=True;sc.world.node_tree.nodes['Background'].inputs['Color'].default_value=(.65,.72,.8,1);sc.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.2
    def mat(n,c,r=.5,m=0):
        o=bpy.data.materials.new(n);o.use_nodes=True;bs=o.node_tree.nodes['Principled BSDF'];bs.inputs['Base Color'].default_value=(*c,1);bs.inputs['Roughness'].default_value=r;bs.inputs['Metallic'].default_value=m;return o
    def aim(o,p):o.rotation_euler=(Vector(p)-o.location).to_track_quat('-Z','Y').to_euler()
    clothmat=mat('teal textile',(.018,.20,.15),.73)
    ns=clothmat.node_tree.nodes;ls=clothmat.node_tree.links;bs=ns['Principled BSDF'];bs.inputs['Sheen Weight'].default_value=.3
    tex=ns.new('ShaderNodeTexCoord'); wave=ns.new('ShaderNodeTexWave');wave.wave_type='BANDS';wave.bands_direction='X';wave.inputs['Scale'].default_value=240;ls.new(tex.outputs['UV'],wave.inputs['Vector'])
    bump=ns.new('ShaderNodeBump');bump.inputs['Strength'].default_value=.12;bump.inputs['Distance'].default_value=.00015;ls.new(wave.outputs['Color'],bump.inputs['Height']);ls.new(bump.outputs['Normal'],bs.inputs['Normal'])
    mesh=bpy.data.meshes.new('native cloth surface');mesh.from_pydata(pos[0],[],d['faces']);mesh.update();ob=bpy.data.objects.new('cloth',mesh);sc.collection.objects.link(ob);mesh.materials.append(clothmat)
    uv=mesh.uv_layers.new(name='material coordinates')
    for p in mesh.polygons:
        p.use_smooth=True
        for li,vi in zip(p.loop_indices,p.vertices): uv.data[li].uv=((rest[vi,0]+.6)/1.2,(rest[vi,2]-.4)/1.2)
    # No subdivision, geometry smoothing, cloth solver, or animated free-vertex offsets.
    metal=mat('silver control markers',(.5,.55,.6),.23,.8); markers=[]
    for i in range(2):
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24,ring_count=12,radius=.015,location=pos[0,d['pinned_ids'][i]])
        o=bpy.context.object;o.name=f'attachment marker {i} (visual only)';o.data.materials.append(metal)
        for p in o.data.polygons:p.use_smooth=True
        markers.append(o)
    bpy.ops.mesh.primitive_plane_add(size=200,location=(0,0,-1));bpy.context.object.data.materials.append(mat('studio floor',(.22,.24,.26),.35))
    for n,loc,power,size in [('key',(-2,-3,4),550,2.5),('fill',(3,-1,2),220,2),('rim',(.5,2,3),650,2)]:
        light=bpy.data.lights.new(n,'AREA');light.energy=power;light.shape='DISK';light.size=size;o=bpy.data.objects.new(n,light);sc.collection.objects.link(o);o.location=loc;aim(o,(0,0,1))
    viewpoints={'oblique_1':((2.15,-4.9,2.25),(0,0,.95)), 'side':((4.,-2.9,2.2),(0,0,.95)), 'rear':((-2.1,4.9,2.25),(0,0,.95))}
    camera=bpy.data.cameras.new('camera');camera.lens=55;o=bpy.data.objects.new('camera',camera);sc.collection.objects.link(o);sc.camera=o
    for v in job['views']:
        o.location=viewpoints[v][0];aim(o,viewpoints[v][1]);bpy.context.view_layer.update();folder=dest/v;folder.mkdir(parents=True,exist_ok=True)
        (folder/'camera.json').write_text(json.dumps(dict(camera_to_world=[list(row) for row in o.matrix_world],lens_mm=55,sensor_width_mm=36,resolution=[sc.render.resolution_x,sc.render.resolution_y],blender=bpy.app.version_string),indent=2)+'\n')
        for i in job['indices']:
            if (folder/f'{i:04}.png').exists():continue
            mesh.vertices.foreach_set('co',pos[i].ravel());mesh.update()
            for k,m in enumerate(markers):m.location=pos[i,d['pinned_ids'][k]]
            sc.render.image_settings.file_format='PNG';sc.render.image_settings.color_mode='RGB';sc.render.filepath=str(folder/f'{i:04}.png');bpy.ops.render.render(write_still=True)
            print('FRAME',v,i,flush=True)

if __name__=='__main__':main()
