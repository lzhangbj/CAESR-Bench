"""Current robot exterior measurements, independent of hidden interior topology.

Orthographic first/last hits define finite observable envelopes. All cameras,
frames, grids, bands and overflow handling are fixed by the public policy.
"""
import hashlib
from pathlib import Path
import numpy as np

PROFILE = 'd3.3-observable-exterior-v1-candidate'
VERSION = 'd3-robot-observable-exterior-v2'
RESOLUTION = 96
MAX_PROJECTED_TESTS = 20_000_000


def is_exterior(contract):
    return contract is not None and contract.get('task_id')=='D3.3' and contract.get('profile')==PROFILE


def policy():
    from .scoring_policy import candidate_policy
    from .contract import ROBOT_EXTERIOR_LIMITS, ROBOT_EXTERIOR_ASSETS
    result=candidate_policy('D3.3')
    result.update(version=VERSION,status='observable_exterior_engineering_candidate',
        geometry=dict(method='three orthographic axes, first and last opaque triangle hits; credit of the larger endpoint error per common ray, averaged over union support and axes; absent/extra support gets zero',tolerance_m=.002,scale_m=.01),
        structural_quality=dict(method='equal mean of silhouette IoU loss and worst nine-bin projected occupancy-profile L1; equal three-axis mean',tolerance=.005,scale=.05,bins=9),
        control_response='baseline-relative centroid/covariance of exterior hit points weighted by projected pixel area; actual and reference each use their own region bounds for response moments, so a moving reference grid cannot manufacture actual motion; published response bands and strongest-region dependency gate apply',
        exterior=dict(resolution=RESOLUTION,axes=[0,1,2],reference_frame='per-region reference bounds padded by max(2.5 percent per axis, 3 mm)',
            overflow='multiply geometry and structure by credit of greatest submitted bound excess beyond unpadded reference bounds; 2 mm tolerance / 10 mm scale',
            maximum_projected_triangle_tests_per_axis=MAX_PROJECTED_TESTS,
            excluded='Fully occluded internal surfaces; face multiplicity, winding, tessellation and custom shading normals do not affect geometric hits',
            limitations=['Finite orthographic rays can miss subpixel features and recesses invisible along all three axes','The reference defines a fixed grid; no alignment or per-submission camera fitting','Appearance still compares all 36 matched renders; no claim of continuous-domain validity']),
        geometry_samples_per_direction=None,
        native_limits=ROBOT_EXTERIOR_LIMITS.copy(),asset_limits=ROBOT_EXTERIOR_ASSETS.copy(),
        capture_limit_note='Vertex/triangle caps apply both to evaluated native geometry and to the sum of compacted region exports. Shared vertices count separately in separate regions. The 47-state uncompressed geometry bound is 2,256,000,000 bytes before headers and images, within the separate 4 GiB capture cap.')
    # Do not publish inherited all-surface or legacy 77-state descriptions as
    # though they describe this opt-in evaluator. This changes documentation,
    # not numerical bands, aggregation, gates or the schedule.
    result['metric_definitions']={
        'required_region_geometry_gate':'Every required region at every scheduled state must have exterior depth/support quality >=0.5; missing or duplicate measurements are unresolved.',
        'control_response':result['control_response'],
        'response_gate':'The most responsive reference region must retain at least 10 percent of its exterior centroid/covariance response.',
        'local_structure':result['structural_quality']['method'],
        'appearance':result['appearance']}
    result['local_structure']=result['structural_quality'].copy()
    result['query_requirements']=dict(robot_views=3,numerical_states=47,full_states=12,
        geometry_only_probes=35,rendered_images=36,
        direct_controls='One isolated farther published endpoint per body/root control; sorted ties alternate signs. Exact vectors and full/probe groups are in evaluation_schedule.json.')
    return result


def mesh_digest(mesh):
    h=hashlib.sha256()
    for key in ('vertices','triangles'):
        x=np.ascontiguousarray(mesh[key]);h.update(str((x.shape,x.dtype.str)).encode());h.update(memoryview(x).cast('B'))
    return h.digest()


def frame(mesh):
    # Ignore unused vertices; they are not surfaces or evidence of dimensions.
    v=mesh['vertices'][np.unique(mesh['triangles'])]
    low=v.min(0);high=v.max(0);pad=np.maximum((high-low)*.025,.003)
    return low-pad,high+pad,low,high


def ray_envelope(mesh,axis,low,high):
    """Exact barycentric depths at fixed pixel centers; bounded NumPy batches."""
    axes=[i for i in range(3) if i!=axis];n=RESOLUTION
    scale=n/(high[axes]-low[axes]);lo=low[axes]
    near=np.full(n*n,np.inf);far=np.full(n*n,-np.inf);tests=0
    vertices=np.asarray(mesh['vertices'],float);faces=mesh['triangles']
    for start in range(0,len(faces),2048):
        tri=vertices[faces[start:start+2048]];uv=(tri[:,:,axes]-lo)*scale-.5
        a=uv[:,0];b=uv[:,1]-a;c=uv[:,2]-a;det=b[:,0]*c[:,1]-b[:,1]*c[:,0]
        mins=np.maximum(0,np.ceil(uv.min(1)-1e-8)).astype(np.int64)
        maxs=np.minimum(n-1,np.floor(uv.max(1)+1e-8)).astype(np.int64)
        size=np.maximum(0,maxs-mins+1);counts=size.prod(1);counts[abs(det)<1e-12]=0
        count=int(counts.sum());tests+=count
        if tests>MAX_PROJECTED_TESTS:raise ValueError('Exterior projected-triangle work limit exceeded')
        if not count:continue
        # Split large projected triangles to keep temporary allocations bounded.
        cumulative=np.cumsum(counts);begins=cumulative-counts
        for first in range(0,count,262144):
            serial=np.arange(first,min(first+262144,count));ids=np.searchsorted(cumulative,serial,side='right')
            offsets=serial-begins[ids]
            xx=mins[ids,0]+offsets%size[ids,0];yy=mins[ids,1]+offsets//size[ids,0]
            p=np.column_stack([xx,yy])-a[ids]
            u=(p[:,0]*c[ids,1]-p[:,1]*c[ids,0])/det[ids]
            v=(b[ids,0]*p[:,1]-b[ids,1]*p[:,0])/det[ids]
            inside=(u>=-1e-8)&(v>=-1e-8)&(u+v<=1+1e-8)
            ids=ids[inside];pixel=yy[inside]*n+xx[inside];u=u[inside];v=v[inside]
            depth=tri[ids,0,axis]+u*(tri[ids,1,axis]-tri[ids,0,axis])+v*(tri[ids,2,axis]-tri[ids,0,axis])
            np.minimum.at(near,pixel,depth);np.maximum.at(far,pixel,depth)
    return dict(low=near.reshape(n,n),high=far.reshape(n,n),tests=tests)


def profiles(mesh,reference_frame):
    low,high,_,_=reference_frame
    return [ray_envelope(mesh,axis,low,high) for axis in range(3)]


def moments(rows,reference_frame):
    low,high,_,_=reference_frame;total=0.;first=np.zeros(3);second=np.zeros((3,3))
    for axis,row in enumerate(rows):
        uv=[i for i in range(3) if i!=axis];n=RESOLUTION
        a,b=np.meshgrid(*[low[i]+(np.arange(n)+.5)*(high[i]-low[i])/n for i in uv])
        mask=np.isfinite(row['low']);weight=float(np.prod((high-low)[uv]/n))
        for name in ('low','high'):
            points=np.zeros((int(mask.sum()),3));points[:,uv[0]]=a[mask];points[:,uv[1]]=b[mask];points[:,axis]=row[name][mask]
            total+=len(points)*weight;first+=points.sum(0)*weight;second+=points.T@points*weight
    if total<=0: return dict(area=0.,centroid=np.zeros(3),covariance=np.zeros((3,3)))
    center=first/total
    return dict(area=total,centroid=center,covariance=second/total-np.outer(center,center))


def response_moments(mesh):
    """Measure actual motion independently of reference pose/grid changes."""
    own_frame=frame(mesh)
    return moments(profiles(mesh,own_frame),own_frame)


def compare_profiles(actual,reference,mesh,reference_frame):
    from .scoring import credit
    _,_,lo,hi=reference_frame
    v=mesh['vertices'][np.unique(mesh['triangles'])]
    overflow=max(0.,float(np.max(lo-v.min(0))),float(np.max(v.max(0)-hi)))
    penalty=credit(overflow,.002,.01);rows=[]
    for axis,(a,r) in enumerate(zip(actual,reference)):
        am=np.isfinite(a['low']);rm=np.isfinite(r['low']);both=am&rm;union=am|rm
        if not rm.any():raise ValueError('Reference region has no exterior ray support')
        iou=float(both.sum()/union.sum());qualities=np.zeros(am.shape);errors=[]
        if both.any():
            e=np.maximum(abs(a['low'][both]-r['low'][both]),abs(a['high'][both]-r['high'][both]))
            qualities[both]=np.exp(-np.maximum(0,e-.002)/.01);errors=e.tolist()
        profile_error=0.
        for direction in (0,1):
            ap=am.sum(direction);rp=rm.sum(direction)
            aa=np.array([x.sum() for x in np.array_split(ap,9)]);rr=np.array([x.sum() for x in np.array_split(rp,9)])
            profile_error=max(profile_error,float(abs(aa-rr).sum()/rm.sum()))
        rows.append(dict(axis=axis,geometry_quality=float(qualities[union].mean()),
            structural_quality=.5*credit(1-iou,.005,.05)+.5*credit(profile_error,.005,.05),
            silhouette_iou=iou,occupancy_profile_l1=profile_error,
            mean_endpoint_error_m=float(np.mean(errors)) if errors else None,
            reference_rays=int(rm.sum()),actual_rays=int(am.sum()),union_rays=int(union.sum())))
    return dict(geometry_quality=float(np.mean([r['geometry_quality'] for r in rows]))*penalty,
        structural_quality=float(np.mean([r['structural_quality'] for r in rows]))*penalty,
        bound_excess_m=overflow,bound_credit=penalty,axes=rows)


def response_rows(actual,reference,queries,baseline='baseline'):
    rows=[]
    for query in queries:
        name=query['id'];regions={}
        for region in reference[name]:
            a=actual[name][region];r=reference[name][region];ab=actual[baseline][region];rb=reference[baseline][region]
            da=a['centroid']-ab['centroid'];dr=r['centroid']-rb['centroid']
            ca=a['covariance']-ab['covariance'];cr=r['covariance']-rb['covariance']
            regions[region]=dict(centroid_error_m=float(np.linalg.norm(a['centroid']-r['centroid'])),
                surface_area_ratio=a['area']/r['area'],shape_covariance_error_m2=float(np.linalg.norm(a['covariance']-r['covariance'])),
                control_response_centroid_error_m=float(np.linalg.norm(da-dr)),control_response_covariance_error_m2=float(np.linalg.norm(ca-cr)),
                reference_centroid_response_m=float(np.linalg.norm(dr)),reference_covariance_response_m2=float(np.linalg.norm(cr)),
                actual_centroid_response_m=float(np.linalg.norm(da)),actual_covariance_response_m2=float(np.linalg.norm(ca)))
        rows.append(dict(query=name,regions=regions))
    return dict(version=VERSION+'-response',rows=rows,benchmark_eligible=False)


def validate_reference_geometry(record,states,contract):
    import json
    expected=hashlib.sha256(json.dumps(contract,sort_keys=True,allow_nan=False).encode()).hexdigest()
    if record['contract_sha256']!=expected:raise ValueError('Exterior reference contract mismatch')
    if record['blender'].split()[0]!=contract['render']['blender']:raise ValueError('Exterior reference Blender mismatch')
    seen=set()
    for state in states.values():
        for mesh in state.values():
            key=mesh_digest(mesh)
            if key in seen:continue
            rows=profiles(mesh,frame(mesh))
            if any(not np.isfinite(row['low']).any() for row in rows):
                raise ValueError('Reference region has no exterior ray support')
            seen.add(key)


from caesrbench.tasks.c1_scoring_adapters import category_d3


@category_d3
def evaluate(actual_dir,reference_dir,contract,task_policy):
    import json
    from .contract import validate_contract
    from .evaluation import load_capture,appearance_metrics
    from .evaluation_schedule import schedule_coverage,grouped_quality
    from .scoring_policy import candidate_policy
    from .scoring import score_diagnostics
    from .scoring_coverage import coverage
    if not is_exterior(contract):raise ValueError('Exterior scoring requires its explicit public profile')
    validate_contract(contract)
    if not isinstance(task_policy,dict) or set(task_policy)-{'evaluation_schedule','baseline'}:
        raise ValueError('Exterior policy must use the public schedule without private metric overrides')
    if task_policy.get('baseline','baseline')!='baseline':raise ValueError('Exterior baseline is fixed')
    ar,a=load_capture(actual_dir);rr,r=load_capture(reference_dir)
    expected=hashlib.sha256(json.dumps(contract,sort_keys=True,allow_nan=False).encode()).hexdigest()
    if rr['contract_sha256']!=expected:raise ValueError('Exterior reference bound to another contract')
    for key in ('task_id','contract_sha256','blender','render_policy','evaluation_schedule_sha256'):
        if ar.get(key)!=rr.get(key):raise ValueError('Exterior capture/reference mismatch: '+key)
    schedule=task_policy['evaluation_schedule']
    for record in (ar,rr):
        measured=schedule_coverage(record,schedule,contract)
        if not measured['complete']:raise ValueError('Exterior schedule coverage: '+str(measured['reasons']))
    queries=[q['query'] for q in rr['queries']];numeric=[];geometry=[];structure=[];appearance=[]
    am={};rm={};cache={};moment_cache={};querymap={q['query']['id']:q for q in ar['queries']}
    foreground=candidate_policy('D3.3')['appearance_foreground']
    for entry in rr['queries']:
        query=entry['query'];name=query['id'];am[name]={};rm[name]={}
        if querymap[name]['query']!=query:raise ValueError('Exterior query mismatch')
        if set(a[name])!=set(contract['components']) or set(r[name])!=set(contract['components']):raise ValueError('Exterior region inventory')
        for region in contract['components']:
            aa=a[name][region];bb=r[name][region];key=(mesh_digest(aa),mesh_digest(bb))
            if key not in cache:
                f=frame(bb);ap=profiles(aa,f);rp=profiles(bb,f)
                if key[1] not in moment_cache:moment_cache[key[1]]=moments(rp,f)
                if key[0] not in moment_cache:
                    own_frame=frame(aa)
                    moment_cache[key[0]]=(moments(ap,f) if np.array_equal(own_frame,f)
                                          else response_moments(aa))
                cache[key]=(compare_profiles(ap,rp,aa,f),moment_cache[key[0]],moment_cache[key[1]])
            measured,am[name][region],rm[name][region]=cache[key]
            numeric.append(dict(query=name,region=region,**measured))
            geometry.append(dict(query=name,region=region,soft_fscore=measured['geometry_quality']))
            structure.append(dict(query=name,region=region,quality=measured['structural_quality']))
        submitted={v['camera']:v for v in querymap[name]['renders']}
        if set(submitted)!={v['camera'] for v in entry['renders']}:raise ValueError('Exterior image inventory')
        for render in entry['renders']:
            camera=render['camera']
            appearance.append(dict(query=name,camera=camera,**appearance_metrics(
                Path(actual_dir)/name/(camera+'.png'),Path(reference_dir)/name/(camera+'.png'),foreground_policy=foreground)))
    extra=response_rows(am,rm,queries)
    defaults={k:v['default'] for k,v in contract['controls'].items()};covered=set()
    for query,row in zip(queries,extra['rows']):
        changed=[k for k in defaults if query['controls'][k]!=defaults[k]]
        if len(changed)==1 and any(v['reference_centroid_response_m']>1e-8 or
                v['reference_covariance_response_m2']>1e-12 for v in row['regions'].values()):
            covered.add(changed[0])
    complete=covered==set(defaults)
    result=dict(version=VERSION,task_id='D3.3',status='engineering_diagnostics',benchmark_eligible=False,official_score=None,
        geometry=geometry,appearance=appearance,exterior=numeric,task_diagnostics=extra,
        local_structure=dict(version=VERSION,rows=structure,quality=grouped_quality(structure,'quality',schedule['metric_groups']['local_structure'])),
        scoring_coverage=coverage(rr,contract,task_policy,samples=1024),
        query_coverage=dict(complete=complete,covered_controls=sorted(covered),missing_controls=sorted(set(defaults)-covered)),policy=policy())
    result['candidate_scoring']=score_diagnostics(result,queries,contract,coverage_complete=complete and result['scoring_coverage']['complete'],task_policy=task_policy)
    result['candidate_scoring'].update(version=VERSION,policy_status=policy()['status'])
    return result
