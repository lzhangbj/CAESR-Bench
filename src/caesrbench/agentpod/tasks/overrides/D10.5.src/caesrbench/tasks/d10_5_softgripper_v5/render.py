"""Render actual MuJoCo geometry transforms in Blender 4.5.3 LTS.

No pressure labels, state overlays or deformation animation is added.
"""
import argparse,json,math,sys,time,hashlib,fcntl
from pathlib import Path
import bpy
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parent))
from hardware import hardware,PALM_SIZE
from mathutils import Matrix,Vector


def main():
    p=argparse.ArgumentParser();p.add_argument('--jobs',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--device',choices=['CPU','CUDA','OPTIX'],default='CUDA')
    p.add_argument('--samples',type=int,default=8);p.add_argument('--width',type=int,default=640)
    p.add_argument('--serve',action='store_true');p.add_argument('--audit-geometry',action='store_true');p.add_argument('--no-render',action='store_true')
    p.add_argument('--gripper-only',action='store_true');p.add_argument('--stride',type=int,default=5);p.add_argument('--limit',type=int);p.add_argument('--camera',choices=['wrist','oblique'],default='oblique')
    a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);assert bpy.app.version==(4,5,3)
    jobs=json.loads(a.jobs.read_text());a.output.mkdir(parents=True,exist_ok=True)
    # Multiple offline workers may claim the same future job. Keep completed
    # frames immutable and let the second claimant reuse a matching receipt.
    signature=hashlib.sha256(json.dumps(dict(input=hashlib.sha256(a.jobs.read_bytes()).hexdigest(),renderer=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),device=a.device,samples=a.samples,width=a.width,camera=a.camera,stride=a.stride,limit=a.limit,audit_geometry=a.audit_geometry,gripper_only=a.gripper_only,no_render=a.no_render),sort_keys=True).encode()).hexdigest()
    if not a.serve:
        output_lock=(a.output/'.render.lock').open('a+')
        fcntl.flock(output_lock,fcntl.LOCK_EX)
        receipt_path=a.output/'receipt.json'
        if receipt_path.exists():
            previous=json.loads(receipt_path.read_text())
            count=len(jobs['frames'][::a.stride][:a.limit] if a.limit else jobs['frames'][::a.stride])
            if previous.get('render_signature')==signature and len(previous['times_s'])==count and (a.no_render or all((a.output/f'{i:05d}.png').is_file() for i in range(count))) and (not a.audit_geometry or (a.output/'geometry-audit.json').is_file()):
                print('D105_COMPLETED_RENDER_REUSED',flush=True);return

    bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
    scene=bpy.context.scene;scene.render.engine='CYCLES';scene.cycles.device='CPU';scene.cycles.samples=a.samples;scene.cycles.use_denoising=True;scene.cycles.denoiser='OPENIMAGEDENOISE';scene.cycles.denoising_use_gpu=a.device!='CPU';scene.render.use_persistent_data=True
    device_names=['CPU']
    if a.device!='CPU':
        prefs=bpy.context.preferences.addons['cycles'].preferences;prefs.compute_device_type=a.device;prefs.refresh_devices()
        selected=[d for d in prefs.devices if d.type==a.device]
        if len(selected)!=1:raise RuntimeError('GPU mode requires exactly one leased GPU visible via CUDA_VISIBLE_DEVICES')
        for d in prefs.devices:d.use=d in selected
        scene.cycles.device='GPU';device_names=[d.name for d in selected]
    scene.render.resolution_x=a.width;scene.render.resolution_y=a.width*3//4;scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='PNG';scene.render.image_settings.color_mode='RGB';scene.render.image_settings.compression=15
    scene.render.threads_mode='FIXED';scene.render.threads=4;scene.eevee.taa_render_samples=24
    scene.world.color=(0.12,0.12,0.12);scene.view_settings.view_transform='AgX'
    mats={}
    def material(color):
        key=tuple(color)
        if key not in mats:
            m=bpy.data.materials.new('surface');m.diffuse_color=key;m.use_nodes=True
            b=m.node_tree.nodes.get('Principled BSDF');b.inputs['Base Color'].default_value=key;b.inputs['Roughness'].default_value=0.38
            if key[0]<0.15:b.inputs['Metallic'].default_value=0.65
            if key[0]>0.55 and key[2]>0.4:
                b.inputs['Roughness'].default_value=0.62
                b.inputs['Subsurface Weight'].default_value=0.06
                noise=m.node_tree.nodes.new('ShaderNodeTexNoise');noise.inputs['Scale'].default_value=1800
                bump=m.node_tree.nodes.new('ShaderNodeBump');bump.inputs['Strength'].default_value=0.13;bump.inputs['Distance'].default_value=8e-05
                m.node_tree.links.new(noise.outputs['Fac'],bump.inputs['Height']);m.node_tree.links.new(bump.outputs['Normal'],b.inputs['Normal'])
            mats[key]=m
        return mats[key]
    objects=[]
    for g in jobs['geoms']:
        size=g['size'];typ=g['type'];parts=[]
        if g['name']=='palm':size=PALM_SIZE
        root=bpy.data.objects.new(g['name'],None);bpy.context.collection.objects.link(root)
        if typ==0:
            bpy.ops.mesh.primitive_cube_add(size=2,location=(0,0,-0.012));o=bpy.context.object;o.scale=(20,20,0.012);parts.append(o)
        elif typ==6:
            bpy.ops.mesh.primitive_cube_add(size=2);o=bpy.context.object;o.scale=size;parts.append(o)
        elif typ in (3,5):
            bpy.ops.mesh.primitive_cylinder_add(vertices=24,radius=size[0],depth=2*size[1]);parts.append(bpy.context.object)
            if typ==3:
                for z in [-size[1],size[1]]:
                    bpy.ops.mesh.primitive_uv_sphere_add(segments=24,ring_count=12,radius=size[0],location=(0,0,z));parts.append(bpy.context.object)
        elif typ==4:
            bpy.ops.mesh.primitive_uv_sphere_add(segments=32,ring_count=16,radius=1);o=bpy.context.object;o.scale=size;parts.append(o)
        elif typ==2:
            bpy.ops.mesh.primitive_uv_sphere_add(segments=24,ring_count=12,radius=size[0]);parts.append(bpy.context.object)
        else:raise ValueError(f'Unsupported geom type {typ}')
        for o in parts:
            o.parent=root;o.data.materials.append(material((0.035,0.042,0.047,1) if g['name']=='palm' else ((0.32,0.33,0.34,1) if g['name']=='floor' else ((0.22,0.31,0.33,1) if g['name'].startswith('object') else g['rgba']))))
            if g['name']=='palm':
                bevel=o.modifiers.new('machined_edge','BEVEL');bevel.width=0.0015;bevel.segments=4
            if typ in (2,3,4,5):
                for face in o.data.polygons:face.use_smooth=True
        if a.gripper_only and g['name'].startswith('object'):
            for o in parts:o.hide_render=True
        objects.append(root)
        if g['name'].startswith('pad_'):
            for o in parts:o.hide_render=True
    bpy.context.view_layer.update()
    # Render the UNION of the actual collision capsules, never a narrower skin.
    # A bounded voxel tessellation joins intersecting capsules into one surface.
    skins=[]
    for finger in range(3):
        ids=[i for i,g in enumerate(jobs['geoms']) if g['name'].startswith(f'pad_{finger}_')]
        if not ids:continue
        coords=[];faces=[];groups=[]
        for gid in ids:
            start=len(coords)
            for part in objects[gid].children:
                offset=len(coords)
                coords.extend([list(part.matrix_local@v.co) for v in part.data.vertices])
                faces.extend([tuple(offset+i for i in f.vertices) for f in part.data.polygons])
            groups.append((gid,start,len(coords)))
        mesh=bpy.data.meshes.new('collision_capsule_union');mesh.from_pydata(coords,[],faces)
        skin=bpy.data.objects.new(f'silicone_{finger}',mesh);bpy.context.collection.objects.link(skin)
        skin.data.materials.append(material((0.65,0.67,0.62,1)))
        remesh=skin.modifiers.new('bounded_surface_union','REMESH');remesh.mode='VOXEL';remesh.voxel_size=0.0003
        remesh.use_smooth_shade=True
        skins.append((skin,np.array(coords),groups,ids))
    geometry_audit=[]
    def audit_surface(skin,ids,frame):
        evaluated=skin.evaluated_get(bpy.context.evaluated_depsgraph_get());mesh=evaluated.to_mesh()
        vertices=np.array([v.co[:] for v in mesh.vertices]);centers=np.array([p.center[:] for p in mesh.polygons])
        points=np.concatenate((vertices,centers));distance=np.full(len(points),np.inf)
        for gid in ids:
            center=np.array(frame['position'][gid]);axis=np.array(frame['rotation'][gid])[:,2]
            relative=points-center;along=np.clip(relative@axis,-jobs['geoms'][gid]['size'][1],jobs['geoms'][gid]['size'][1])
            distance=np.minimum(distance,np.linalg.norm(relative-along[:,None]*axis,axis=1)-jobs['geoms'][gid]['size'][0])
        # Reverse direction: sample the exposed analytical collision envelope and
        # measure its distance to the actual rendered triangular surface.
        from mathutils.bvhtree import BVHTree
        tree=BVHTree.FromPolygons([Vector(v) for v in vertices],[tuple(p.vertices) for p in mesh.polygons])
        probes=[]
        for gid in ids:
            radius,half=jobs['geoms'][gid]['size'][:2];rot=np.array(frame['rotation'][gid]);center=np.array(frame['position'][gid])
            for z in np.linspace(-half,half,9):
                for theta in np.linspace(0,2*np.pi,24,endpoint=False):probes.append(center+rot@np.array([radius*np.cos(theta),radius*np.sin(theta),z]))
            for sign in (-1,1):
                for phi in np.linspace(0,np.pi/2,7):
                    for theta in np.linspace(0,2*np.pi,24,endpoint=False):probes.append(center+rot@np.array([radius*np.cos(phi)*np.cos(theta),radius*np.cos(phi)*np.sin(theta),sign*(half+radius*np.sin(phi))]))
        probes=np.array(probes);sdf=np.full(len(probes),np.inf)
        for gid in ids:
            center=np.array(frame['position'][gid]);axis=np.array(frame['rotation'][gid])[:,2];relative=probes-center
            along=np.clip(relative@axis,-jobs['geoms'][gid]['size'][1],jobs['geoms'][gid]['size'][1])
            sdf=np.minimum(sdf,np.linalg.norm(relative-along[:,None]*axis,axis=1)-jobs['geoms'][gid]['size'][0])
        exposed=probes[sdf>=-1e-08];reverse=max(tree.find_nearest(Vector(v))[3] for v in exposed)
        result=dict(time=frame['time'],finger=skin.name,vertices=len(vertices),max_surface_to_collision_m=float(np.abs(distance).max()),max_collision_to_surface_m=float(reverse),exposed_samples=len(exposed))
        evaluated.to_mesh_clear();return result
    def box(name,pos,scale,color):
        bpy.ops.mesh.primitive_cube_add(size=2,location=pos);o=bpy.context.object;o.name=name;o.scale=scale
        bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
        bevel=o.modifiers.new('manufactured_edges','BEVEL');bevel.width=0.002;bevel.segments=3
        o.data.materials.append(material(color));return o
    # Compact manufactured tooling; no decorative hoses, remote valves or tray.
    palm=next(o for o in objects if o.name=='palm')
    def cylinder(name,radius,depth,pos,color,vertices=64):
        bpy.ops.mesh.primitive_cylinder_add(vertices=vertices,radius=radius,depth=depth,location=pos)
        o=bpy.context.object;o.name=name;o.parent=palm;o.data.materials.append(material(color))
        bevel=o.modifiers.new('machined_edge','BEVEL');bevel.width=0.0006;bevel.segments=3
        for face in o.data.polygons:face.use_smooth=True
        return o
    for part in hardware():
        if part['type']=='cylinder':
            o=cylinder(part['name'],part['size'][0],2*part['size'][1],part['pos'],part['color'],part['vertices'])
        else:
            o=box(part['name'],part['pos'],part['size'],part['color']);o.parent=palm
        o.rotation_euler.z=part['yaw']

    for pos,power in [((0.25,-0.35,0.55),8),((-0.3,0.15,0.4),5)]:
        bpy.ops.object.light_add(type='AREA',location=pos);o=bpy.context.object;o.data.energy=power;o.data.size=0.55
        o.rotation_euler=(Vector((0,0,0.08))-o.location).to_track_quat('-Z','Y').to_euler()
    location=(0.25,-0.34,0.24) if a.camera=='oblique' else (0,-0.45,0.14)
    bpy.ops.object.camera_add(location=location);c=bpy.context.object;c.data.lens=44 if a.camera=='oblique' else 24;c.data.clip_start=0.005;c.data.clip_end=10
    c.rotation_euler=(Vector((0,0,0.12))-c.location).to_track_quat('-Z','Y').to_euler();scene.camera=c
    def emit(payload,output):
        a.output=Path(output);a.output.mkdir(parents=True,exist_ok=True)
        render_start=time.perf_counter();times=[]
        frames=payload['frames'][::a.stride]
        if a.limit:frames=frames[:a.limit]
        for index,f in enumerate(frames):
            for o,pos,rot in zip(objects,f['position'],f['rotation']):
                o.location=pos;o.rotation_mode='QUATERNION';o.rotation_quaternion=Matrix(rot).to_quaternion()
            for skin,template,groups,ids in skins:
                coords=template.copy()
                for gid,start,end in groups:coords[start:end]=template[start:end]@np.array(f['rotation'][gid]).T+np.array(f['position'][gid])
                skin.data.vertices.foreach_set('co',coords.ravel());skin.data.update()
            bpy.context.view_layer.update()
            if a.audit_geometry:
                for skin,_,_,ids in skins:geometry_audit.append(audit_surface(skin,ids,f))
            if a.camera=='wrist':
                palm=next(o for o in objects if o.name=='palm')
                c.location=palm.location+Vector((0.075,-0.06,-0.008))
                c.rotation_euler=(palm.location+Vector((0,0,-0.09))-c.location).to_track_quat('-Z','Y').to_euler()
            if not a.no_render:
                scene.render.filepath=str(a.output/f'{index:05d}.png');bpy.ops.render.render(write_still=True)
            times.append(f['time'])
        if a.audit_geometry:(a.output/'geometry-audit.json').write_text(json.dumps(geometry_audit,indent=2))
        (a.output/'receipt.json').write_text(json.dumps(dict(blender=bpy.app.version_string,version='d10.5-softgripper-v5',camera=a.camera,
            calibration=({'mount_translation_m':[0.075,-0.06,-0.008],'mount_look_at_m':[0,0,-0.09]} if a.camera=='wrist' else {'matrix_world':[list(row) for row in c.matrix_world]}),lens_mm=c.data.lens,sensor_width_mm=c.data.sensor_width,
            render_signature=signature,device=a.device,device_names=device_names,denoiser=scene.cycles.denoiser,gpu_denoising=scene.cycles.denoising_use_gpu,surface_policy='collision_capsule_union',voxel_size_m=0.0003,resolution=[scene.render.resolution_x,scene.render.resolution_y],samples=a.samples,times_s=times,view_type=('rigid_palm_mount' if a.camera=='wrist' else 'fixed'),wall_seconds=time.perf_counter()-render_start),indent=2))
    if a.serve:
        print('D105_READY',flush=True)
        for line in sys.stdin:
            request=json.loads(line);emit(request['job'],request['output']);print('D105_DONE',flush=True)
    else:emit(jobs,a.output)
if __name__=='__main__':main()
