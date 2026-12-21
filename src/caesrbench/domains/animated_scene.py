"""Trusted, deterministic continuous playback of validated animation data.

Call validate_capture/parse_capture at the trust boundary first. Local joint rest
matrices map neutral joint frames into their parent's neutral frame. Motion is
postmultiplied in that local frame; LBS uses inverse neutral world transforms.
"""
from bisect import bisect_right
from copy import deepcopy
import math
import numpy as np
from .animation_capture import number


class InvalidAnimationError(ValueError):
    """Submitted channels cannot produce valid renderable numeric geometry."""


def slerp(a,b,u):
    a=np.asarray(a,dtype=float); b=np.asarray(b,dtype=float)
    dot=float(np.dot(a,b))
    if dot<0:
        b=-b; dot=-dot
    dot=min(1., max(-1.,dot))
    if dot>0.9995:
        q=a+u*(b-a)
        return (q/np.linalg.norm(q)).tolist()
    theta=math.acos(dot)
    return ((math.sin((1-u)*theta)*a+math.sin(u*theta)*b)/math.sin(theta)).tolist()


def rotation(q):
    w,x,y,z=q
    return np.array([[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],
                     [2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],
                     [2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]])


def transform(translation,quaternion):
    m=np.eye(4); m[:3,:3]=rotation(quaternion); m[:3,3]=translation
    return m


def interpolate(binding,t):
    ts=binding['times']; i=min(len(ts)-2,max(0,bisect_right(ts,t)-1))
    u=(t-ts[i])/(ts[i+1]-ts[i])
    p=[(1-u)*a+u*b for a,b in zip(binding['translations'][i],binding['translations'][i+1])]
    q=slerp(binding['quaternions'][i],binding['quaternions'][i+1],u)
    joints={}
    for name, values in binding['joints'].items():
        a,b=values[i:i+2]
        joints[name]=slerp(a,b,u) if isinstance(a,list) else (1-u)*a+u*b
    return p,q,joints


def _deform(asset,joints):
    vertices=np.asarray([v for m in asset['scene']['meshes'] for v in m['vertices']],dtype=float)
    rig=asset.get('rig')
    if rig is None:
        return vertices,{}
    for name,basis in rig.get('pose_correctives',{}).items():
        feature=(rotation(joints[name])-np.eye(3)).reshape(9)
        vertices=vertices+np.asarray(basis,dtype=float)@feature
    rest=[]; posed=[]; positions={}
    for joint in rig['joints']:
        parent=joint['parent']; neutral=np.asarray(joint['rest'],dtype=float)
        local=np.eye(4); kind=joint['kind']
        value=joints.get(joint['name'])
        if kind=='rotation':
            local[:3,:3]=rotation(value)
        elif kind=='revolute':
            local[:3,:3]=rotation([math.cos(value/2),*[a*math.sin(value/2) for a in joint['axis']]])
        elif kind=='prismatic':
            local[:3,3]=np.asarray(joint['axis'])*value
        rest.append((rest[parent] if parent>=0 else np.eye(4))@neutral)
        posed.append((posed[parent] if parent>=0 else np.eye(4))@neutral@local)
        positions[joint['name']]=posed[-1][:3,3]
    homogeneous=np.column_stack([vertices,np.ones(len(vertices))]); result=np.zeros_like(vertices)
    weights=np.asarray(rig['weights'],dtype=float)
    for i,(r,p) in enumerate(zip(rest,posed)):
        result+=weights[:,i,None]*(homogeneous@(p@np.linalg.inv(r)).T)[:,:3]
    return result,positions


def evaluate_animation(capture,assets,t,*,contract=None):
    number(t)
    if not capture['interval'][0]<=t<=capture['interval'][1]:
        raise ValueError('Query outside observed interval')
    scene={'version':'mesh-capture-v1-dev','meshes':[],'materials':[], 'lights':[],
           'environment':{'color':[1.,1.,1.],'strength':1.},'cameras':[]}
    targets={}
    PROCEDURAL_VERSION = 'mesh-capture-v5-procedural-dev'
    procedural = any(a['scene']['version'] == PROCEDURAL_VERSION for a in assets.values())
    image_textured = any(a['scene']['version'] == 'mesh-capture-v6-image-dev' for a in assets.values())
    if image_textured:
        if procedural:
            raise ValueError('Mixed procedural and image material scenes are unsupported')
        from .embedded_textures import promote as promote_images
        scene = promote_images(scene)
    if procedural:
        from .procedural_materials import promote
        scene['version'] = PROCEDURAL_VERSION
    required = ({a['target_id']:a['required_intervals'] for a in contract['targets']}
                if contract and contract.get('design_version')=='d2.5-traffic-scene-v2' else None)
    for b in capture['bindings']:
        if required is not None and not any(a<=t<=z for a,z in required[b['target_id']]):
            continue
        if not any(a<=t<=z for a,z in b.get('active_intervals',[[b['times'][0],b['times'][-1]]])):
            continue
        asset=assets[b['asset_id']]; p,q,joints=interpolate(b,t)
        if procedural and asset['scene']['version'] != PROCEDURAL_VERSION:
            asset = {**asset, 'scene': promote(asset['scene'])}
        if image_textured:
            local_scene = promote_images(asset['scene'])
            texture_offset = len(scene['textures'])
            scene['textures'].extend(local_scene['textures'])
            for material in local_scene['materials']:
                if material['texture'] is not None:
                    material['texture'] += texture_offset
            asset = {**asset, 'scene': local_scene}
        local,joint_positions=_deform(asset,joints)
        r=rotation(q); vertices=local@r.T+np.asarray(p)
        if not np.isfinite(vertices).all():
            raise InvalidAnimationError('Nonfinite evaluated geometry')
        meshes=[]; offset=0; material_offset=len(scene['materials'])
        scene['materials'].extend(deepcopy(asset['scene']['materials']))
        for original in asset['scene']['meshes']:
            mesh=deepcopy(original); n=len(mesh['vertices']); v=vertices[offset:offset+n]; offset+=n
            mesh['vertices']=v.tolist(); mesh['materials']=[i+material_offset for i in mesh['materials']]
            with np.errstate(over='ignore',invalid='ignore'):
                triangles=np.asarray(mesh['triangles'],dtype=int)
                crosses=np.cross(v[triangles[:,1]]-v[triangles[:,0]],v[triangles[:,2]]-v[triangles[:,0]])
                areas=np.sum(crosses*crosses,axis=1)
            if not np.isfinite(areas).all() or np.any(areas<=1e-24):
                raise InvalidAnimationError('Animation produces nonrepresentable or degenerate geometry')
            if asset.get('rig'):
                # Recompute geometric normals after skinning, including nonrigid blends.
                normals=[]
                for a,b_,c in mesh['triangles']:
                    normal=np.cross(v[b_]-v[a],v[c]-v[a]); length=np.linalg.norm(normal)
                    if not np.isfinite(length) or length<=1e-12:
                        raise InvalidAnimationError('Articulation produced degenerate geometry')
                    normals.append([(normal/length).tolist()]*3)
                mesh['normals']=normals
            else:
                mesh['normals']=(np.asarray(mesh['normals'])@r.T).tolist()
            scene['meshes'].append(mesh)
            target_mesh=deepcopy(mesh)
            target_mesh['materials']=original['materials'][:]
            meshes.append(target_mesh)
        targets[b['target_id']]={'translation':p,'quaternion':q,'joints':joints,
            'joint_positions':{name:(value@r.T+np.asarray(p)).tolist() for name,value in joint_positions.items()},
            'vertices':vertices.tolist(),'meshes':meshes,'materials':deepcopy(asset['scene']['materials'])}
    return {'scene':scene,'targets':targets}
