"""Versioned, fixed local surface support for D2.4 semantic wrist centers.

A patch may surround an internal wrist center. Its only degrees of freedom at
playback are the actual rendered vertices; no joint origin or animated offset.
"""
from copy import deepcopy
import numpy as np

VERSION = 'd24-surface-wrist-v1'
POLICY = dict(version=VERSION, max_vertices=4, patch_radius_fraction=.06,
              support_radius_fraction=.08, min_component_area_fraction=.005,
              min_support_area_fraction=.0005)


def revise_contract(contract):
    if contract['task_id'] != 'D2.4':
        raise ValueError('Surface wrists require D2.4')
    result = deepcopy(contract)
    result['reconstruction']['landmark_policy'] = deepcopy(POLICY)
    result['representation_revision'] = VERSION
    return result


def mesh_data(asset, mesh_index):
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    meshes = asset['scene']['meshes']
    if type(mesh_index) is not int or not 0 <= mesh_index < len(meshes):
        raise ValueError('Surface anchor mesh index')
    all_vertices = np.asarray([v for m in meshes for v in m['vertices']], dtype=float)
    length = float(np.linalg.norm(np.ptp(all_vertices, axis=0)))
    if not np.isfinite(length) or length <= 1e-9:
        raise ValueError('Degenerate anatomical asset')
    mesh = meshes[mesh_index]
    v, f = np.asarray(mesh['vertices'], dtype=float), np.asarray(mesh['triangles'], dtype=int)
    areas = np.linalg.norm(np.cross(v[f[:,1]]-v[f[:,0]], v[f[:,2]]-v[f[:,0]]),axis=1)/2
    valid = areas > 1e-12 * length**2
    edges = np.concatenate([f[valid][:,[0,1]],f[valid][:,[1,2]],f[valid][:,[2,0]]])
    graph = coo_matrix((np.ones(len(edges)),(edges[:,0],edges[:,1])),shape=(len(v),len(v)))
    _, labels = connected_components(graph,directed=False)
    totals = np.bincount(labels[f[:,0]],weights=np.where(valid,areas,0),minlength=len(v))
    return v,f,areas,valid,labels,totals,length


def validate_anchor(anchor, asset, policy=POLICY):
    from .animation_capture import number
    if policy != POLICY:
        raise ValueError('Unsupported surface wrist policy')
    if type(anchor) is not dict or set(anchor) != {'mesh','vertices','weights'}:
        raise ValueError('Surface wrists require fixed mesh/vertices/weights; rebind legacy joints')
    ids, weights = anchor['vertices'], anchor['weights']
    if (type(ids) is not list or not 3 <= len(ids) <= policy['max_vertices']
            or any(type(i) is not int for i in ids) or len(set(ids)) != len(ids)
            or type(weights) is not list or len(weights) != len(ids)
            or any(not 0 < number(w) <= 1 for w in weights) or abs(sum(weights)-1) > 1e-6):
        raise ValueError('Surface wrist indices or convex weights')
    v,f,areas,valid,labels,totals,length = mesh_data(asset,anchor['mesh'])
    if min(ids)<0 or max(ids)>=len(v):
        raise ValueError('Surface wrist vertex index')
    labels_selected = labels[ids]
    if len(set(labels_selected.tolist())) != 1 or totals[labels_selected[0]] < policy['min_component_area_fraction']*length**2:
        raise ValueError('Surface wrist requires a substantial connected component')
    points = v[ids]; center=np.asarray(weights)@points
    if np.linalg.matrix_rank(points-points[0],tol=1e-9*length)<2:
        raise ValueError('Degenerate surface wrist patch')
    if np.max(np.linalg.norm(points-center,axis=1)) > policy['patch_radius_fraction']*length:
        raise ValueError('Surface wrist patch is not local')
    # Only whole triangles inside the local ball contribute; a long thin bridge
    # to the body cannot borrow distant body surface as marker support.
    near=np.linalg.norm(v-center,axis=1)<=policy['support_radius_fraction']*length
    supported=valid & (labels[f[:,0]]==labels_selected[0]) & np.all(near[f],axis=1)
    support=float(areas[supported].sum())
    if support < policy['min_support_area_fraction']*length**2:
        raise ValueError('Insufficient local surface wrist support')
    return dict(length_m=length,component_area_m2=float(totals[labels_selected[0]]),
                support_area_m2=support,patch_radius_m=float(np.max(np.linalg.norm(points-center,axis=1))))


def bind_center(asset, mesh_index, center):
    """Bind a caller-specified rest wrist center to nearby connected surface.

This helper consumes only submitted geometry and a public/template rest center.
It never reads task labels. Custom topology needs an authored anatomical center.
"""
    from scipy.spatial import Delaunay, QhullError
    v,f,areas,valid,labels,totals,length=mesh_data(asset,mesh_index)
    center=np.asarray(center,dtype=float)
    if center.shape!=(3,) or not np.isfinite(center).all():
        raise ValueError('Invalid rest wrist center')
    distance=np.linalg.norm(v-center,axis=1)
    eligible=(totals[labels]>=POLICY['min_component_area_fraction']*length**2)
    ids=np.flatnonzero(eligible & (distance<=POLICY['patch_radius_fraction']*length))
    ids=ids[np.argsort(distance[ids],kind='stable')[:512]]
    if len(ids)<4:
        raise ValueError('Wrist center lacks local surface support; rebind custom geometry')
    # Never let a tetrahedron span disconnected surfaces.
    for label in sorted(set(labels[ids].tolist())):
        group=ids[labels[ids]==label]
        if len(group)<4:continue
        try:
            tetra=Delaunay(v[group]);si=int(tetra.find_simplex(center))
            if si<0:continue
            transform=tetra.transform[si];b=transform[:3]@(center-transform[3]);weights=np.r_[b,1-b.sum()]
            selected=group[tetra.simplices[si]]
            keep=weights>1e-10;weights=weights[keep];selected=selected[keep]
            if len(selected)<3:continue
            weights/=weights.sum()
            anchor=dict(mesh=mesh_index,vertices=selected.tolist(),weights=weights.tolist())
            validate_anchor(anchor,asset)
            return anchor
        except QhullError:
            continue
    raise ValueError('Wrist center is outside supported local surface; author a valid surface patch')


def default_bindings(contract, assets):
    from .animated_scene import _deform
    result={}
    for target in contract['targets']:
        asset=assets[target['asset_id']];rig=asset.get('rig')
        if not rig:raise ValueError('Custom unrigged geometry requires authored wrist surface bindings')
        channels={j['name']:([1,0,0,0] if j['kind']=='rotation' else 0.)
                  for j in rig['joints'] if j['kind']!='fixed'}
        _,joints=_deform(asset,channels)
        result[target['target_id']]={}
        for name,joint in [('left_wrist','joint_020'),('right_wrist','joint_021')]:
            if joint not in joints:raise ValueError('Custom rig requires authored wrist surface bindings')
            result[target['target_id']][name]=bind_center(asset,0,joints[joint])
    return result
