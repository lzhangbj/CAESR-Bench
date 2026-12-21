"""Public deterministic CPU triangle renderer for development profiles.

No case generator, private schedule or evaluation data belongs here.
"""
import numpy as np


def render(world,camera,resolution,context=None):
    if camera.get('skew',0)!=0 or any(camera.get('distortion',[0]*5)):
        raise ValueError('Geometry pass requires zero skew/distortion')
    m=np.asarray(camera['world_from_camera'],dtype=float)
    yy,xx=np.mgrid[:resolution,:resolution]
    rays=np.stack([(xx+.5-camera['cx'])/camera['fx'],(yy+.5-camera['cy'])/camera['fy'],np.ones_like(xx)],axis=-1).reshape(-1,3)
    depth=np.full(len(rays),np.inf);rgb=np.full((len(rays),3),32,dtype=np.uint8);ids=np.full(len(rays),-1,dtype=np.int32)
    records=[(i,t['meshes'],t.get('materials')) for i,(_,t) in enumerate(sorted(world['targets'].items()))]
    if context:records.append((-1,context['meshes'],context['materials']))
    for index,meshes,materials in records:
        for mesh in meshes:
            verts=(np.asarray(mesh['vertices'])-m[:3,3])@m[:3,:3]
            for ti,tri in enumerate(mesh['triangles']):
                points=verts[tri];a,b,c=points;e1=b-a;e2=c-a
                if np.all(points[:,2]<=.01):continue
                if np.all(points[:,2]>.01):
                    x=camera['fx']*points[:,0]/points[:,2]+camera['cx']
                    y=camera['fy']*points[:,1]/points[:,2]+camera['cy']
                    x0=int(max(0,min(resolution,np.floor(x.min())-2)));x1=int(max(0,min(resolution,np.ceil(x.max())+2)))
                    y0=int(max(0,min(resolution,np.floor(y.min())-2)));y1=int(max(0,min(resolution,np.ceil(y.max())+2)))
                    if x0>=x1 or y0>=y1:continue
                    row,col=np.mgrid[y0:y1,x0:x1];selected=(row*resolution+col).ravel()
                else:selected=np.arange(len(rays))
                candidate_rays=rays[selected];h=np.cross(candidate_rays,e2);det=h@e1
                valid=np.abs(det)>1e-12;inv=np.zeros_like(det);inv[valid]=1/det[valid]
                s=-a;u=(h@s)*inv;q=np.cross(s,e1);v=(candidate_rays@q)*inv;z=float(e2@q)*inv
                hit=valid&(u>=-1e-9)&(v>=-1e-9)&(u+v<=1+1e-9)&(z>.01)&(z<depth[selected])
                if not np.any(hit):continue
                pixels=selected[hit];color=materials[mesh['materials'][ti]]['color'] if materials else [.5,.5,.5]
                normal=np.cross(e1,e2);normal/=np.linalg.norm(normal)
                shade=.45+.55*abs(float(normal@np.array([.2,-.5,-.842614977])))
                rgb[pixels]=np.clip(np.asarray(color)*255*shade,0,255).astype(np.uint8)
                depth[pixels]=z[hit];ids[pixels]=index
    return rgb.reshape(resolution,resolution,3),depth.reshape(resolution,resolution),ids.reshape(resolution,resolution)


def render_unbounded(world, camera, resolution, context=None):
    """Render RGB uint8, camera-Z depth and target-ID buffers using the same meshes."""
    if camera.get('skew',0)!=0 or any(camera.get('distortion',[0]*5)):
        raise ValueError('CPU fixture renderer requires zero skew/distortion')
    m=np.asarray(camera['world_from_camera'],dtype=float)
    yy,xx=np.mgrid[:resolution,:resolution]
    rays=np.stack([(xx+.5-camera['cx'])/camera['fx'],
                   (yy+.5-camera['cy'])/camera['fy'],np.ones_like(xx)],axis=-1).reshape(-1,3)
    depth=np.full(len(rays),np.inf)
    rgb=np.full((len(rays),3),32,dtype=np.uint8)
    ids=np.full(len(rays),-1,dtype=np.int32)
    records=[]
    for index, (target_id,target) in enumerate(sorted(world['targets'].items())):
        records.append((index,target['meshes'],target.get('materials')))
    if context:
        records.append((-1,context['meshes'],context['materials']))
    for index,meshes,materials in records:
        for mesh in meshes:
            verts=(np.asarray(mesh['vertices'])-m[:3,3])@m[:3,:3]
            for ti,tri in enumerate(mesh['triangles']):
                a,b,c=verts[tri];e1=b-a;e2=c-a
                h=np.cross(rays,e2);det=h@e1
                valid=np.abs(det)>1e-12
                inv=np.zeros_like(det);inv[valid]=1/det[valid]
                s=-a;u=(h@s)*inv;q=np.cross(s,e1);v=(rays@q)*inv
                z=float(e2@q)*inv
                hit=valid&(u>=-1e-9)&(v>=-1e-9)&(u+v<=1+1e-9)&(z>.01)&(z<depth)
                if not np.any(hit):continue
                color=materials[mesh['materials'][ti]]['color'] if materials else [.5,.5,.5]
                normal=np.cross(e1,e2);normal/=np.linalg.norm(normal)
                shade=.45+.55*abs(float(normal@np.array([.2,-.5,-.842614977])))
                rgb[hit]=np.clip(np.asarray(color)*255*shade,0,255).astype(np.uint8)
                depth[hit]=z[hit];ids[hit]=index
    return rgb.reshape(resolution,resolution,3),depth.reshape(resolution,resolution),ids.reshape(resolution,resolution)


def render_blender(world,camera,output,width=512,height=512,context=None,render_settings=None):
    """Render evaluated data inside Blender; shares loader with static judging.

    Geometry playback is common to both renderers. Appearance is a separately
    selected profile: the CPU fixture shader is not claimed Cycles-equivalent.
    """
    from copy import deepcopy
    from pathlib import Path
    import bpy
    from .mesh_renderer import load_scene, _render_pinhole, render_camera
    scene=deepcopy(world['scene'])
    if context:
        offset=len(scene['materials']);scene['materials'].extend(deepcopy(context['materials']))
        if context.get('lights'):
            scene['lights']=deepcopy(context['lights'])
            scene['environment']=deepcopy(context['environment'])
        for mesh in deepcopy(context['meshes']):
            mesh['materials']=[i+offset for i in mesh['materials']]
            scene['meshes'].append(mesh)
    load_scene(scene)
    output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    if camera['skew']==0 and not any(camera['distortion']):
        _render_pinhole(bpy.context.scene,camera,output,width=width,height=height,**(render_settings or {}))
    else:
        if (width,height)!=(512,512):
            raise ValueError('Distorted Blender renderer currently requires 512x512')
        render_camera(bpy.context.scene,camera,output)
