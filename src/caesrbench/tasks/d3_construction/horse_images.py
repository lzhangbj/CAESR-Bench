"""Public image-input horse contract and deterministic surface-anchor binding.

No source mesh, vertex indices, material recipe or hidden motion lives here.
"""
import copy
import hashlib
import json

PROFILE='d3.5-horse-images-v1-candidate'
VERSION='d3-horse-images-v1'
POLICY='d3-horse-images-policy-v1'
CURVE_POLICY='d3-horse-images-policy-v2'
AREA_POLICY='d3-horse-images-policy-v3'


def is_image_horse(spec):
    return isinstance(spec,dict) and spec.get('profile')==PROFILE


def policy(spec=None):
    from .horse_contract import policy as horse_policy, LOCAL_POLICY_VERSION, AREA_POLICY_VERSION
    motion=horse_policy({'organic_keypoints':{'scoring_revision':LOCAL_POLICY_VERSION}})
    revision=CURVE_POLICY if spec is None else spec['image_horse'].get('scoring_revision',CURVE_POLICY)
    if revision not in {CURVE_POLICY, AREA_POLICY}:raise ValueError('Only the current image horse scoring revision is supported')
    if revision == AREA_POLICY:
        motion=horse_policy({'organic_keypoints':{'scoring_revision':AREA_POLICY_VERSION}})
    result=dict(version=revision,status='engineering_candidate',motion_policy=motion,
        weights=dict(shape=.20,appearance=.20,**{k:.6*v for k,v in motion['weights'].items()}),
        shape='Mean per-view 0.7*body + 0.2*hair + 0.1*eyes semantic-mask IoU (two-pixel boundary tolerance); no hidden surface target.',
        semantic_masks='Classify RGB max>128 and max-min>32 by largest channel. Precision and recall use opposite-mask dilation by two 4-connected iterations. IoU=F1/(2-F1). Both empty=1; only one empty=0.',
        appearance='Equal view mean of 0.5*credit(foreground RGB RMSE, .03, .15) + 0.5*credit(1-foreground SSIM, .05, .30).',
        background_rgb8=[97,97,97],background_threshold8=2,
        minimum_shape_iou=.70,minimum_view_iou=.50,mask_tolerance_pixels=2,minimum_component_quality=.50,minimum_total_score=70.,
        binding=dict(maximum_distance_fraction=.03,body_component_area_fraction=.90,
                     hair_component_area_fraction=.002,support_radius_fraction=.05,patch_radius_fraction=.15,maximum_patch_vertices=2048,
                     minimum_support_area_fraction=.0001,weld_tolerance_m=1e-6),
        required_gates=['surface_landmarks','skeletal_skinning','rig_dependency','sampled_self_intersections',
                        'local_deformation','localized_extension','reconstruction'],
        official_score=None,benchmark_eligible=False)
    if revision in {CURVE_POLICY, AREA_POLICY}:
        result['motion_policy']['collision']='Superseded by the top-level image policy collision definition; legacy crossed-area budget is inactive.'
        result['collision']=dict(version='d3-horse-crossing-curves-v1',components=['body'],
            maximum_length_fraction=1.45,max_faces=200000,max_pairs=1000000,
            definition='At every motion sample, union noncoplanar transverse triangle-intersection segments and divide their total length by character_length_m. Require <= 1.45; unresolved budgets never pass. Replaces the legacy crossed-triangle-area budget.',
            tolerances='Distance and coordinate weld: 1e-9 * character_length_m; collinear segment union: 1e-8 * character_length_m and direction quantization 1e-7; parallel normal threshold 1e-8.',
            exclusions=['Ordinary two-face edge adjacency','Coplanar and tangent contact','Solid containment','Between-sample crossings'],
            limitation='Curve length is not penetration depth or volume. Small transverse crossings are tolerated; this is not collision-free certification.')
    return result


def validate(value,spec):
    from .horse_contract import validate_motion, _vector
    from .contract import identifier
    if type(value) is not dict or set(value)-{'scoring_revision'}!={'version','motion','anchors','views'} or value['version']!=VERSION:
        raise ValueError('Image horse fields/version')
    policy(spec)
    if spec['components']!=['body','hair','eyes'] or spec['controls'] or spec['canonical_rig'] is not None:
        raise ValueError('Image horse component/control inventory')
    if spec['supplied_assets']:raise ValueError('Image horse cannot supply geometry/assets')
    anchors=value['anchors']
    if type(anchors) is not dict or not 4<=len(anchors)<=128:raise ValueError('Image horse anchors')
    for name,a in anchors.items():
        identifier(name)
        if set(a)!={'component','rest_position'} or a['component'] not in spec['components']:
            raise ValueError('Semantic anchor fields')
        _vector(a['rest_position'])
    m=value['motion']
    if type(m) is not dict or set(m)!={'character_length_m','ground_z','cycle_displacement','targets','contacts','sample_count','collision'}:
        raise ValueError('Image horse motion fields; source indices/identities prohibited')
    fake={name:dict(component=a['component'],indices=[0],weights=[1.]) for name,a in anchors.items()}
    validate_motion(motion_spec(spec,fake)['organic_keypoints'],spec['components'],spec['timeline']['interval'])
    views=value['views']
    if (type(views) is not list or len(views)!=8 or len(set(views))!=8
        or views+[v+'_parts' for v in views]!=[c['id'] for c in spec['cameras']]):raise ValueError('Eight calibrated image horse views required')
    from caesrbench.domains.construction_camera import validate_camera
    for camera in spec['cameras']:validate_camera(camera,spec['render']['resolution'])
    for i in range(8):
        if {**spec['cameras'][i], 'id':views[i]+'_parts'}!=spec['cameras'][i+8]:raise ValueError('Semantic camera must match RGB camera')
    return value


def motion_spec(spec,bindings,states=None):
    """Reuse unchanged v3 motion formulas with submitted-surface bindings only."""
    from .horse_contract import VERSION as MOTION, PROFILE as OLD_PROFILE, LOCAL_POLICY_VERSION, AREA_POLICY_VERSION
    s=copy.deepcopy(spec);data=s.pop('image_horse');s['profile']=OLD_PROFILE
    revision=AREA_POLICY_VERSION if data.get('scoring_revision')==AREA_POLICY else LOCAL_POLICY_VERSION
    s['organic_keypoints']=dict(data['motion'],version=MOTION,scoring_revision=revision,
        landmarks=bindings,meshes={k:dict(vertex_count=len(states[k]['vertices']) if states is not None else 3,
                                        identity_sha256='0'*64) for k in spec['components']})
    return s


def closest_triangle(point,vertices,faces):
    """Exact nearest point on bounded nondegenerate triangles; return barycentrics."""
    import numpy as np
    tri=vertices[faces];a=tri[:,0];u=tri[:,1]-a;v=tri[:,2]-a;w=np.asarray(point)-a
    uu=np.einsum('ij,ij->i',u,u);uv=np.einsum('ij,ij->i',u,v);vv=np.einsum('ij,ij->i',v,v)
    wu=np.einsum('ij,ij->i',w,u);wv=np.einsum('ij,ij->i',w,v);det=uu*vv-uv*uv
    valid=det>1e-24;den=np.where(valid,det,1.)
    b=(wu*vv-wv*uv)/den;c=(wv*uu-wu*uv)/den
    weights=np.stack([1-b-c,b,c],axis=1);projected=np.einsum('ni,nij->nj',weights,tri)
    dist=np.sum((projected-point)**2,axis=1);dist[~valid|np.any(weights<0,axis=1)]=np.inf
    for i,j in ((0,1),(1,2),(2,0)):
        edge=tri[:,j]-tri[:,i];length=np.sum(edge*edge,axis=1)
        t=np.clip(np.sum((point-tri[:,i])*edge,axis=1)/np.maximum(length,1e-30),0,1)
        p=tri[:,i]+t[:,None]*edge;d=np.sum((p-point)**2,axis=1);better=valid&(d<dist)
        dist[better]=d[better];weights[better]=0;weights[better,i]=1-t[better];weights[better,j]=t[better]
    index=int(np.argmin(dist))
    if not np.isfinite(dist[index]):raise ValueError('No nondegenerate anchor surface')
    return index,weights[index],float(np.sqrt(dist[index]))


def surface_bindings(rest,spec):
    """Bind anchors to significant connected surface, never user-selected markers."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    p=policy()['binding'];L=spec['image_horse']['motion']['character_length_m'];data={}
    for region,mesh in rest.items():
        v=np.asarray(mesh['vertices']);f=np.asarray(mesh['triangles'])
        _,w=np.unique(np.round(v/p['weld_tolerance_m']),axis=0,return_inverse=True)
        wf=w[f];edges=np.concatenate([wf[:,[0,1]],wf[:,[1,2]],wf[:,[2,0]]])
        n=int(w.max())+1;g=coo_matrix((np.ones(len(edges)),(edges[:,0],edges[:,1])),shape=(n,n))
        _,labels=connected_components(g,directed=False);labels=labels[wf[:,0]]
        areas=np.linalg.norm(np.cross(v[f[:,1]]-v[f[:,0]],v[f[:,2]]-v[f[:,0]]),axis=1)/2
        totals=np.bincount(labels,weights=areas)
        if totals.sum()<=1e-12:raise ValueError('Degenerate landmark surface')
        fractions=totals/totals.sum()
        eligible=labels==int(np.argmax(totals)) if region=='body' else fractions[labels]>=p['hair_component_area_fraction']
        data[region]=(eligible,areas,float(fractions.max()))
    bindings={};rows={};passed=True
    for name,anchor in spec['image_horse']['anchors'].items():
        region=anchor['component'];v=rest[region]['vertices'];f=rest[region]['triangles'];eligible,areas,largest=data[region]
        ids=np.flatnonzero(eligible & (areas>1e-14))
        if not len(ids):raise ValueError('No substantial connected anchor surface')
        index,weights,distance=closest_triangle(np.asarray(anchor['rest_position']),v,f[ids]);face=int(ids[index])
        indices=f[face]
        # Historical anchors can be interior centroids of a surface patch.
        # Use local surface vertices, never arbitrary submitted marker objects.
        from scipy.spatial import Delaunay, QhullError
        candidates=np.unique(f[ids].ravel());distances=np.linalg.norm(v[candidates]-anchor['rest_position'],axis=1)
        candidates=candidates[np.argsort(distances,kind='stable')[:p['maximum_patch_vertices']]]
        candidates=candidates[np.linalg.norm(v[candidates]-anchor['rest_position'],axis=1)<=p['patch_radius_fraction']*L]
        if distance>1e-7 and len(candidates)>=4:
            try:
                tetra=Delaunay(v[candidates]);simplex=int(tetra.find_simplex(anchor['rest_position']))
                if simplex>=0:
                    transform=tetra.transform[simplex];b=transform[:3]@(np.asarray(anchor['rest_position'])-transform[3])
                    proposed=np.r_[b,1-b.sum()]
                    if proposed.min()>=-1e-9:
                        indices=candidates[tetra.simplices[simplex]];weights=np.maximum(proposed,0);weights/=weights.sum()
                        distance=float(np.linalg.norm(weights@v[indices]-anchor['rest_position']))
            except QhullError:pass
        center=weights@v[indices]
        near=np.min(np.linalg.norm(v[:,None,:]-v[indices][None,:,:],axis=2),axis=1)<=p['support_radius_fraction']*L
        supported=eligible & np.any(near[f],axis=1)
        support=float(areas[supported].sum())
        ok=(distance<=p['maximum_distance_fraction']*L and support>=p['minimum_support_area_fraction']*L*L
            and (region!='body' or largest>=p['body_component_area_fraction']))
        bindings[name]=dict(component=region,indices=indices.tolist(),weights=weights.tolist())
        rows[name]=dict(distance_m=distance,support_area_m2=support,largest_component_fraction=largest,passed=bool(ok))
        passed &= bool(ok)
    return bindings,dict(passed=passed,rows=rows)
