"""Local, topology-independent surface descriptors and bounded crossing diagnostics.

Directional profiles integrate actual triangle area, not vertex counts or sampled
vertex correspondences. Connectivity assumes conforming triangulations after an
explicit coordinate weld and is optional. Crossings are finite strict nonadjacent
triangle intersections; coplanar contact, containment and continuous time are excluded.
"""
import hashlib
import numpy as np

DEFAULT_POLICY = {
    'bins': 9, 'padding_fraction': .025, 'chunk_faces': 32768,
    'directions': [[1.,0.,0.],[0.,1.,0.],[0.,0.,1.],[1.,1.,0.],[1.,0.,1.],[0.,1.,1.]],
    'area_epsilon_m2': 1e-14, 'connectivity': False, 'oriented': False,
    'weld_tolerance_m': 1e-8, 'max_connectivity_faces': 200000,
    'self_crossings': False, 'max_crossing_faces': 200000, 'max_crossing_pairs': 100000,
}
CANDIDATE_BANDS = {
    'profile_area_l1_fraction': {'tolerance': .005, 'scale': .05},
    'profile_normal_tensor_l1': {'tolerance': .005, 'scale': .05},
    'oriented_profile_l1': {'tolerance': .005, 'scale': .05},
    'component_area_l1_fraction': {'tolerance': .005, 'scale': .05},
}


def _policy(value):
    if value is not None and not isinstance(value,dict):raise ValueError('Structural policy must be an object')
    result={**DEFAULT_POLICY, **({} if value is None else value)}
    if set(result)!=set(DEFAULT_POLICY):raise ValueError('Unknown structural policy field')
    for name,low,high in [('bins',3,33),('chunk_faces',1,65536),('max_connectivity_faces',1,200000),
                          ('max_crossing_faces',1,200000),('max_crossing_pairs',1,1000000)]:
        if type(result[name]) is not int or not low<=result[name]<=high:raise ValueError('Structural budget '+name)
    for name in ['padding_fraction','area_epsilon_m2','weld_tolerance_m']:
        if type(result[name]) not in (float,int) or not np.isfinite(result[name]) or result[name]<=0:raise ValueError('Invalid structural tolerance')
    for name in ['connectivity','oriented','self_crossings']:
        if type(result[name]) is not bool:raise ValueError('Structural flag must be boolean')
    directions=np.asarray(result['directions'],float)
    if directions.ndim!=2 or directions.shape[1]!=3 or not 1<=len(directions)<=12 or not np.isfinite(directions).all() or np.any(np.linalg.norm(directions,axis=1)<1e-12):raise ValueError('Invalid profile directions')
    return result


def _triangles(mesh,chunk):
    vertices=np.asarray(mesh['vertices']);faces=np.asarray(mesh['triangles'])
    if vertices.ndim!=2 or vertices.shape[1]!=3 or not len(vertices) or not np.isfinite(vertices).all():raise ValueError('Invalid structural vertices')
    if faces.ndim!=2 or faces.shape[1]!=3 or not len(faces) or faces.dtype.kind not in 'iu' or faces.min()<0 or faces.max()>=len(vertices):raise ValueError('Invalid structural faces')
    for start in range(0,len(faces),chunk):yield vertices[faces[start:start+chunk]]


def _fraction_below(sorted_projection, offset):
    low,mid,high=(sorted_projection-offset).T
    fraction=np.zeros(len(low));fraction[high<=0]=1.
    first=(low<0)&(mid>=0)&(high>0)
    fraction[first]=low[first]**2/((mid[first]-low[first])*(high[first]-low[first]))
    last=(mid<0)&(high>0)
    fraction[last]=1.-high[last]**2/((high[last]-low[last])*(high[last]-mid[last]))
    return np.clip(fraction,0.,1.)


def _profile_frame(reference,policy):
    directions=np.array(policy['directions'],float,copy=True);directions/=np.linalg.norm(directions,axis=1)[:,None]
    low=np.full(len(directions),np.inf);high=-low
    for tri in _triangles(reference,policy['chunk_faces']):
        projected=tri.reshape(-1,3)@directions.T;low=np.minimum(low,projected.min(0));high=np.maximum(high,projected.max(0))
    extent=high-low;span=np.maximum(extent,max(float(extent.max())*.001,1e-6))
    center=(low+high)*.5;half=span*(.5+policy['padding_fraction'])
    edges=np.array([np.linspace(c-h,c+h,policy['bins']+1) for c,h in zip(center,half)])
    return directions,edges


def _profiles(mesh,directions,edges,policy):
    shape=(len(directions),policy['bins']+2)
    mass=np.zeros(shape);tensor=np.zeros((*shape,6));oriented=np.zeros((*shape,3));total=0.;degenerate=0
    for tri in _triangles(mesh,policy['chunk_faces']):
        cross=np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]);area=np.linalg.norm(cross,axis=1)*.5
        valid=area>policy['area_epsilon_m2'];degenerate+=int((~valid).sum());tri=tri[valid];area=area[valid];cross=cross[valid]
        total+=float(area.sum())
        normals=cross/(2*area[:,None]);x,y,z=normals.T
        normal_tensor=np.c_[x*x,y*y,z*z,np.sqrt(2)*x*y,np.sqrt(2)*x*z,np.sqrt(2)*y*z]
        for i,direction in enumerate(directions):
            projection=np.sort(tri@direction,axis=1);previous=np.zeros(len(tri))
            for j,edge in enumerate([*edges[i],np.inf]):
                fraction=_fraction_below(projection,edge) if np.isfinite(edge) else np.ones(len(tri))
                weight=area*np.maximum(0.,fraction-previous);previous=fraction
                mass[i,j]+=weight.sum();tensor[i,j]+=weight@normal_tensor
                if policy['oriented']:oriented[i,j]+=weight@normals
    if not np.isfinite(total) or total<=0:raise ValueError('Collapsed structural surface: zero measurable area')
    return {'area':total,'profile':mass,'normal_tensor':tensor,'oriented':oriented,'degenerate_faces':degenerate}


def connectivity(mesh,policy):
    """Optional coordinate-welded connectivity, not a physical attachment proof."""
    faces=np.asarray(mesh['triangles']);vertices=np.asarray(mesh['vertices'],float)
    if len(faces)>policy['max_connectivity_faces']:return {'status':'unresolved_face_budget'}
    used,inverse=np.unique(faces,return_inverse=True);vertices=vertices[used];faces=inverse.reshape(-1,3)
    _,weld=np.unique(np.round(vertices/policy['weld_tolerance_m']),axis=0,return_inverse=True)
    faces=weld[faces];n=int(weld.max())+1
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    edges=np.concatenate([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]])
    adjacency=coo_matrix((np.ones(len(edges)),(edges[:,0],edges[:,1])),shape=(n,n)).tocsr()
    count,labels=connected_components(adjacency,directed=False)
    original=np.asarray(mesh['vertices'])[np.asarray(mesh['triangles'])]
    area=np.linalg.norm(np.cross(original[:,1]-original[:,0],original[:,2]-original[:,0]),axis=1)*.5
    face_labels=labels[faces[:,0]];areas=np.bincount(face_labels,weights=area,minlength=count)
    _,edge_counts=np.unique(np.sort(edges,axis=1),axis=0,return_counts=True)
    # A coordinate-welded conforming closed surface has exactly two uses per edge.
    closed=bool(len(edge_counts) and np.all(edge_counts==2))
    signed_volumes=[]
    if closed:
        origin=vertices.mean(0);shifted=original-origin
        volume=np.einsum('ni,ni->n',shifted[:,0],np.cross(shifted[:,1],shifted[:,2]))/6
        signed_volumes=np.bincount(face_labels,weights=volume,minlength=count).tolist()
    return {'status':'measured_conforming_mesh_diagnostic','components':count,'component_areas_m2':sorted(areas.tolist(),reverse=True),
            'closed_edge_incidence':closed,'signed_component_volumes_m3':signed_volumes,
            'limitation':'Coordinate weld/conforming-edge diagnostic; touching shells may merge and T-junctions may look disconnected; no physical attachment guarantee'}


def local_structure(actual,reference,*,policy=None):
    policy=_policy(policy);directions,edges=_profile_frame(reference,policy)
    a=_profiles(actual,directions,edges,policy);r=_profiles(reference,directions,edges,policy)
    errors={'profile_area_l1_fraction':float(np.abs(a['profile']-r['profile']).sum(1).max()/r['area']),
            'profile_normal_tensor_l1':float(np.linalg.norm(a['normal_tensor']-r['normal_tensor'],axis=2).sum(1).max()/r['area'])}
    if policy['oriented']:errors['oriented_profile_l1']=float(np.linalg.norm(a['oriented']-r['oriented'],axis=2).sum(1).max()/r['area'])
    result={'version':'d3-local-structure-v1','errors':errors,'area_ratio':a['area']/r['area'],
            'actual_degenerate_faces':a['degenerate_faces'],'reference_degenerate_faces':r['degenerate_faces'],
            'profile_edges_m':edges.tolist(),'directions':directions.tolist(),'policy':policy,'benchmark_eligible':False,
            'limitations':['Directional surface profiles do not uniquely determine shape; retain nearest-surface and appearance metrics',
                          'Local area/normal changes detect observable stretching/folds, not material-point strain or rig correctness',
                          'Unoriented normals intentionally do not penalize global winding reversal unless oriented policy is enabled']}
    if policy['connectivity'] or policy['oriented']:
        ac=connectivity(actual,policy);rc=connectivity(reference,policy);result['connectivity']={'actual':ac,'reference':rc}
        if ac['status'].startswith('measured') and rc['status'].startswith('measured'):
            aa=ac['component_areas_m2'];ra=rc['component_areas_m2'];n=max(len(aa),len(ra))
            errors['component_area_l1_fraction']=float(np.abs(np.pad(aa,(0,n-len(aa)))-np.pad(ra,(0,n-len(ra)))).sum()/r['area'])
            if policy['oriented']:
                result['outward_winding']={'reference_closed':rc['closed_edge_incidence'],'actual_closed':ac['closed_edge_incidence'],
                    'reference_negative_components':sum(v<0 for v in rc['signed_component_volumes_m3']),
                    'actual_negative_components':sum(v<0 for v in ac['signed_component_volumes_m3']),
                    'status':'measured_closed_components' if ac['closed_edge_incidence'] and rc['closed_edge_incidence'] else 'unresolved_open_or_nonconforming_surface'}
    if policy['self_crossings']:result['self_crossings']={'actual':self_crossings(actual,policy=policy),'reference':self_crossings(reference,policy=policy)}
    return result


def self_crossings(mesh,*,policy=None):
    """Bounded finite strict crossings; shared geometric vertices are excluded."""
    policy=_policy(policy);faces=np.asarray(mesh['triangles'])
    limit=policy['max_crossing_pairs']
    if len(faces)>policy['max_crossing_faces']:return {'status':'unresolved_face_budget','passed':False,'tested_pairs':0}
    tri=np.asarray(mesh['vertices'])[faces]
    from caesrbench.tasks.d3_common.self_intersection import crossings
    area=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)*.5
    valid=area>policy['area_epsilon_m2'];tri=tri[valid];area=area[valid]
    if not len(tri):return {'status':'unresolved_collapsed_surface','passed':False,'tested_pairs':0}
    _,weld=np.unique(np.round(tri.reshape(-1,3)/policy['weld_tolerance_m']),axis=0,return_inverse=True);faces=weld.reshape(-1,3)
    low=tri.min(1);high=tri.max(1);center=(low+high)*.5;nodes=[]
    def build(ids):
        index=len(nodes);lo=low[ids].min(0);hi=high[ids].max(0);nodes.append([lo,hi,ids,None])
        if len(ids)>16:
            axis=int(np.argmax(hi-lo));order=ids[np.argsort(center[ids,axis],kind='stable')];cut=len(order)//2
            nodes[index][2]=None;nodes[index][3]=(build(order[:cut]),build(order[cut:]))
        return index
    build(np.arange(len(tri)));stack=[(0,0)];tested=0;hit=set();examples=[];status='measured_finite_nonadjacent_crossings'
    while stack:
        i,j=stack.pop();a,b=nodes[i],nodes[j]
        if np.any(a[0]>b[1]) or np.any(b[0]>a[1]):continue
        if a[2] is not None and b[2] is not None:
            aa,bb=np.meshgrid(a[2],b[2],indexing='ij');aa=aa.ravel();bb=bb.ravel();ok=aa<bb if i==j else aa!=bb;aa=aa[ok];bb=bb[ok]
            overlap=np.all(low[aa]<=high[bb],axis=1)&np.all(low[bb]<=high[aa],axis=1)
            adjacent=np.any(faces[aa,:,None]==faces[bb,None,:],axis=(1,2));aa=aa[overlap&~adjacent];bb=bb[overlap&~adjacent]
            if tested+len(aa)>limit:status='unresolved_pair_budget';break
            tested+=len(aa)
            if len(aa):
                crossed=crossings(tri[aa],tri[bb],epsilon=1e-8);hit.update(aa[crossed]);hit.update(bb[crossed]);examples.extend([[int(x),int(y)] for x,y in zip(aa[crossed],bb[crossed])][:max(0,8-len(examples))])
        elif i==j:
            left,right=a[3];stack.extend([(left,left),(left,right),(right,right)])
        elif a[2] is None:stack.extend((child,j) for child in a[3])
        else:stack.extend((i,child) for child in b[3])
    return {'status':status,'passed':status.startswith('measured') and not hit,'tested_pairs':tested,
            'crossed_surface_area_fraction':float(area[list(hit)].sum()/area.sum()) if hit else 0.,'examples':examples,
            'exclusions':['Shared geometric vertices','Coplanar contact and grazing triangle boundaries','Solid containment','Between-query crossings; no continuous-time proof']}


def structural_diagnostics(actual,reference,*,policy=None):
    if not actual or set(actual)!=set(reference):raise ValueError('Structural query inventory mismatch')
    rows=[];cache={}
    def fingerprint(mesh):
        h=hashlib.sha256()
        for name in ('vertices','triangles'):
            array=np.ascontiguousarray(mesh[name])
            h.update(str((name,array.dtype.str,array.shape)).encode())
            h.update(memoryview(array).cast('B'))
        return h.digest()
    for query in reference:
        if set(actual[query])!=set(reference[query]) or not reference[query]:raise ValueError('Structural region inventory mismatch')
        for region in sorted(reference[query]):
            a=actual[query][region];r=reference[query][region]
            # Unchanged sheets/links recur in direct-control schedules. Cache only
            # exact arrays within this call's single policy, never a pose label,
            # approximate transform or reference region identity.
            key=(fingerprint(a),fingerprint(r))
            if key not in cache:cache[key]=local_structure(a,r,policy=policy)
            rows.append({'query':query,'region':region,**cache[key]})
    names=set.intersection(*(set(row['errors']) for row in rows))
    return {'version':'d3-structural-diagnostics-v1','benchmark_eligible':False,'rows':rows,
            'mean_errors':{name:float(np.mean([row['errors'][name] for row in rows])) for name in sorted(names)},
            'max_errors':{name:max(row['errors'][name] for row in rows) for name in sorted(names)},
            'candidate_bands':CANDIDATE_BANDS,'qualification':'Controlled fixtures only; no pilot or qualification claim'}
