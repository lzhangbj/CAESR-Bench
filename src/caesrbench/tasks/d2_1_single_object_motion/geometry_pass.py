"""Exact CPU triangle passes with conservative projected-bound acceleration.

This preserves the public ray renderer's intersection, tie, normal and shading
rules. Bounds only remove rays that cannot hit a front-facing-depth triangle;
near-plane-crossing geometry falls back to the original full-frame ray set.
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
