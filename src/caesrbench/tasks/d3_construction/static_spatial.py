"""Bounded surface-ray and area-sampled footprint diagnostics for static scenes.

Queries measure triangle-surface intersections, never vertex density or presumed
watertight volume. Coplanar/grazing rays are excluded by the determinant tolerance;
finite probes do not prove volumetric clearance, room adjacency or connectivity.
"""
from __future__ import annotations
import math
import numpy as np

VERSION = 'd3-static-spatial-v1'
MAX_TRIANGLE_TESTS = 1_000_000_000
MAX_PROBES = 4096
EPSILON_M = 1e-8


class SpatialBudgetExceeded(ValueError):
    pass


def validate_spatial_policy(policy, regions=None):
    required={'version','case_id','layout','distribution','support','clearance','max_triangle_tests','evidence','limitations'}
    if not isinstance(policy,dict) or set(policy)!=required or policy['version']!=VERSION:
        raise ValueError('Static spatial policy schema')
    if not isinstance(policy['case_id'],str) or not policy['case_id'] or not isinstance(policy['evidence'],list) or not policy['evidence'] or not isinstance(policy['limitations'],list):
        raise ValueError('Static policy case/evidence binding required')
    if not all(isinstance(s,str) and s for s in policy['evidence']+policy['limitations']):
        raise ValueError('Static policy evidence/limitations strings')
    if type(policy['max_triangle_tests']) is not int or not 1<=policy['max_triangle_tests']<=MAX_TRIANGLE_TESTS:
        raise ValueError('Static triangle-test budget')
    ids=set();probes=0
    for kind in ('layout','distribution','support','clearance'):
        rows=policy[kind]
        if not isinstance(rows,list) or len(rows)>64:raise ValueError('Static check count')
        for row in rows:
            keys={'id','axis','uv','interval','regions'}
            if kind=='support':keys|={'support_regions','error_scale_m'}
            elif kind in ('layout','distribution'):keys|={'error_scale_m'}
            if kind=='distribution' and isinstance(row,dict) and 'surface_cells' in row:
                keys.add('surface_cells')
                cell=row['surface_cells']
                if not isinstance(cell,dict) or set(cell)!={'width_m','samples','seed','area_ratio_tolerance','area_ratio_scale','height_tolerance_m','height_scale_m','minimum_height_spread_ratio','measurable_height_std_m'}:raise ValueError('Surface cell schema')
                if type(cell['seed']) is not int or not 0<=cell['seed']<2**32:raise ValueError('Surface cell seed')
                if row.get('axis')!=2 or type(cell['samples']) is not int or not 1024<=cell['samples']<=131072:raise ValueError('Surface cell sampling')
                if len(cell['width_m'])!=2 or any(type(x) not in (int,float) or not math.isfinite(x) or x<=0 for x in cell['width_m']):raise ValueError('Surface cell width')
                for key in ['area_ratio_tolerance','area_ratio_scale','height_tolerance_m','height_scale_m','minimum_height_spread_ratio','measurable_height_std_m']:
                    if type(cell[key]) not in (int,float) or not math.isfinite(cell[key]) or cell[key] < 0 or ('scale' in key and cell[key]==0):raise ValueError('Surface cell band')
            if not isinstance(row,dict) or set(row)!=keys:raise ValueError('Static check schema')
            if not isinstance(row['id'],str) or not row['id'] or row['id'] in ids:raise ValueError('Duplicate static check identity')
            ids.add(row['id'])
            if type(row['axis']) is not int or row['axis'] not in (0,1,2) or (kind=='support' and row['axis']!=2):raise ValueError('Static axis')
            uv=np.asarray(row['uv'],dtype=float);interval=np.asarray(row['interval'],dtype=float)
            if uv.ndim!=2 or uv.shape[1]!=2 or not len(uv) or not np.isfinite(uv).all() or np.abs(uv).max()>1e6:raise ValueError('Static probe coordinates')
            if interval.shape!=(2,) or not np.isfinite(interval).all() or interval[0]>=interval[1] or np.abs(interval).max()>1e6:raise ValueError('Static probe interval')
            probes+=len(uv)*(2 if kind=='support' else 1)
            for key in ('regions','support_regions'):
                if key not in row:continue
                names=row[key]
                if not isinstance(names,list) or not names or not all(isinstance(x,str) and x for x in names) or len(set(names))!=len(names):raise ValueError('Static probe region names')
                if regions is not None and not set(names)<=set(regions):raise ValueError('Static probe unknown region')
            if 'error_scale_m' in row and (type(row['error_scale_m']) not in (int,float) or not math.isfinite(row['error_scale_m']) or row['error_scale_m']<=0):raise ValueError('Static metric scale')
    if probes>MAX_PROBES:raise ValueError('Static probe count bound')
    return policy


class AxisRayQueries:
    """Exact triangle hits in bounded batches; no occupancy inference from normals."""
    def __init__(self, states, max_triangle_tests=MAX_TRIANGLE_TESTS):
        self.states=states;self.limit=max_triangle_tests;self.tests=0;self.cache={}

    def profiles(self, label, regions, axis, uv, interval):
        key=(id(self.states[label]),tuple(sorted(regions)),axis,tuple(map(tuple,uv)),tuple(interval))
        if key in self.cache:return self.cache[key]
        points=np.asarray(uv,float);n=len(points);low=np.full(n,np.inf);high=np.full(n,-np.inf)
        projected=[i for i in range(3) if i!=axis]
        for region in regions:
            mesh=self.states[label][region];vertices=np.asarray(mesh['vertices'],float);faces=np.asarray(mesh['triangles'])
            for start in range(0,len(faces),32768):
                tri=vertices[faces[start:start+32768]]
                self.tests+=len(tri)*n
                if self.tests>self.limit:raise SpatialBudgetExceeded('Static triangle-test budget exhausted')
                flat=tri[:,:,projected];mins=flat.min(1);maxs=flat.max(1)
                # Only projected bounding-box candidates need barycentric arithmetic.
                for i,point in enumerate(points):
                    mask=((point>=mins-EPSILON_M)&(point<=maxs+EPSILON_M)).all(1)
                    t=tri[mask];f=flat[mask]
                    if not len(t):continue
                    a=f[:,0];b=f[:,1]-a;c=f[:,2]-a;p=point-a
                    det=b[:,0]*c[:,1]-b[:,1]*c[:,0]
                    valid=np.abs(det)>1e-12
                    u=np.divide(p[:,0]*c[:,1]-p[:,1]*c[:,0],det,out=np.full(len(det),np.inf),where=valid)
                    v=np.divide(b[:,0]*p[:,1]-b[:,1]*p[:,0],det,out=np.full(len(det),np.inf),where=valid)
                    inside=valid&(u>=-1e-10)&(v>=-1e-10)&(u+v<=1+1e-10)
                    ti=t[inside];u=u[inside];v=v[inside]
                    hit=ti[:,0,axis]+u*(ti[:,1,axis]-ti[:,0,axis])+v*(ti[:,2,axis]-ti[:,0,axis])
                    hit=hit[(hit>=interval[0]-EPSILON_M)&(hit<=interval[1]+EPSILON_M)]
                    if len(hit):low[i]=min(low[i],float(hit.min()));high[i]=max(high[i],float(hit.max()))
        result={'occupied':np.isfinite(low),'low':low,'high':high};self.cache[key]=result;return result


def _profile_row(kind, row, a, r):
    ap,rp=a['occupied'],r['occupied'];both=ap&rp;union=ap|rp
    if not rp.any():return {'id':row['id'],'complete':False,'reason':'reference_has_no_probe_coverage','quality':None}
    occupancy_iou=float(both.sum()/union.sum());qualities=np.zeros(len(ap))
    endpoint=[]
    if both.any():
        errors=np.abs(a['high'][both]-r['high'][both])
        if kind=='layout':errors=np.maximum(errors,np.abs(a['low'][both]-r['low'][both]))
        endpoint=errors.tolist();qualities[both]=np.maximum(0,1-errors/row['error_scale_m'])
    quality=float(qualities[union].mean())
    return {'id':row['id'],'complete':True,'quality':quality,'probe_count':len(ap),
        'reference_occupied':int(rp.sum()),'actual_occupied':int(ap.sum()),'occupancy_iou':occupancy_iou,
        'reference_occupied_indices':np.flatnonzero(rp).tolist(),
        'occupancy_fraction_error':abs(float(ap.mean()-rp.mean())),
        'hit_span_error_m' if kind=='layout' else 'top_height_error_m':endpoint,
        'missing_probes':int((rp&~ap).sum()),'extra_probes':int((ap&~rp).sum()),
        'error_scale_m':row['error_scale_m']}


def surface_cell_profile(meshes, row):
    """Area-uniform surface samples in disclosed footprint cells plus overflow.

    Sampling uses triangle area, never vertex counts. Mean height is surface-area
    weighted. Cell overflow is retained, so moving foliage outside the plan cannot
    disappear from the comparison. This is not volume occupancy or exact leaf matching.
    """
    cell=row['surface_cells'];count=cell['samples'];rng=np.random.default_rng(cell['seed'])
    areas=[];parts=[]
    for name in row['regions']:
        mesh=meshes[name];v=np.asarray(mesh['vertices']);f=np.asarray(mesh['triangles']);a=np.empty(len(f))
        for start in range(0,len(f),65536):
            t=v[f[start:start+65536]];a[start:start+len(t)]=np.linalg.norm(np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]),axis=1)/2
        parts.append((mesh,a));areas.append(a)
    area=np.concatenate(areas);total=float(area.sum())
    if not np.isfinite(total) or total<=0:raise ValueError('Degenerate distribution surface')
    ids=rng.choice(len(area),count,p=area/total);points=np.empty((count,3));offset=0
    u=np.sqrt(rng.random(count));v=rng.random(count)
    for mesh,a in parts:
        mask=(ids>=offset)&(ids<offset+len(a));tri=mesh['vertices'][mesh['triangles'][ids[mask]-offset]]
        points[mask]=(1-u[mask,None])*tri[:,0]+(u[mask]*(1-v[mask]))[:,None]*tri[:,1]+(u[mask]*v[mask])[:,None]*tri[:,2];offset+=len(a)
    centers=np.asarray(row['uv']);half=np.asarray(cell['width_m'])/2
    bins=np.full(count,len(centers),int)
    for i,center in enumerate(centers):
        inside=((points[:,:2]>=center-half)&(points[:,:2]<center+half)).all(1)&(points[:,2]>=row['interval'][0])&(points[:,2]<=row['interval'][1])
        if np.any(inside&(bins!=len(centers))):raise ValueError('Overlapping surface cells')
        bins[inside]=i
    counts=np.bincount(bins,minlength=len(centers)+1);mass=counts/count*total
    heights=np.divide(np.bincount(bins,weights=points[:,2],minlength=len(centers)+1),counts,out=np.zeros(len(counts)),where=counts>0)
    second=np.divide(np.bincount(bins,weights=points[:,2]**2,minlength=len(centers)+1),counts,out=np.zeros(len(counts)),where=counts>0)
    spread=np.sqrt(np.maximum(0,second-heights**2))
    return dict(area_m2=mass,mean_height_m=heights,height_std_m=spread,occupied=counts>0,total_area_m2=total,samples=count)


def surface_cell_row(row,a,r):
    c=row['surface_cells'];union=a['occupied']|r['occupied'];both=a['occupied']&r['occupied'];q=np.zeros(len(union))
    ratio=np.abs(a['area_m2'][both]/r['area_m2'][both]-1)
    height=np.abs(a['mean_height_m'][both]-r['mean_height_m'][both])
    witnesses=r['occupied']&(r['height_std_m']>=c['measurable_height_std_m'])
    structure=bool(np.all(a['occupied'][witnesses]&(a['height_std_m'][witnesses]>=c['minimum_height_spread_ratio']*r['height_std_m'][witnesses]))) if witnesses.any() else None
    q[both]=.5*np.exp(-np.maximum(0,ratio-c['area_ratio_tolerance'])/c['area_ratio_scale'])+.5*np.exp(-np.maximum(0,height-c['height_tolerance_m'])/c['height_scale_m'])
    return dict(id=row['id'],complete=bool(r['occupied'].any()),quality=float(q[union].mean()) if union.any() else None,
        height_structure_passed=structure,height_structure_witness_cells=np.flatnonzero(witnesses).tolist(),
        method='area_uniform_footprint_cells_with_overflow',cell_count=len(row['uv']),samples=c['samples'],
        reference_area_m2=r['area_m2'].tolist(),actual_area_m2=a['area_m2'].tolist(),
        reference_mean_height_m=r['mean_height_m'].tolist(),actual_mean_height_m=a['mean_height_m'].tolist(),
        reference_height_std_m=r['height_std_m'].tolist(),actual_height_std_m=a['height_std_m'].tolist(),
        cell_quality=q.tolist(),cell_policy=c,
        definition='Equal occupied-cell mean of half area-ratio credit and half area-weighted mean-height credit; missing/extra cells receive zero; final cell is overflow.')


def spatial_diagnostics(actual, reference, policy):
    """Return three normalized candidate qualities, never an official score.

    A profile check's quality is mean(max(0,1-error/scale)) over the union of
    occupied probe columns, assigning zero to missing/extra columns. Distribution
    uses top heights; layout uses the larger bottom/top endpoint error. Support
    compares signed bottom-minus-support-top gaps at reference-covered columns.
    Clearance penalizes new surface crossings on reference-clear finite segments.
    """
    validate_spatial_policy(policy,reference)
    if set(actual)!=set(reference):raise ValueError('Static spatial region inventory')
    query=AxisRayQueries({'actual':actual,'reference':reference},policy['max_triangle_tests'])
    outputs={kind:[] for kind in ('layout','distribution','support','clearance')}
    try:
        for kind in outputs:
            for row in policy[kind]:
                if kind=='distribution' and 'surface_cells' in row:
                    outputs[kind].append(surface_cell_row(row,surface_cell_profile(actual,row),surface_cell_profile(reference,row)))
                    continue
                args=(row['regions'],row['axis'],row['uv'],row['interval'])
                a=query.profiles('actual',*args);r=query.profiles('reference',*args)
                if kind in ('layout','distribution'):result=_profile_row(kind,row,a,r)
                elif kind=='support':
                    args=(row['support_regions'],row['axis'],row['uv'],row['interval'])
                    sa=query.profiles('actual',*args);sr=query.profiles('reference',*args)
                    valid=r['occupied']&sr['occupied'];both=valid&a['occupied']&sa['occupied']
                    errors=np.abs((a['low'][both]-sa['high'][both])-(r['low'][both]-sr['high'][both]))
                    quality=np.maximum(0,1-errors/row['error_scale_m']).sum()/valid.sum() if valid.any() else None
                    result={'id':row['id'],'complete':bool(valid.any()),'quality':None if quality is None else float(quality),
                        'reference_support_columns':int(valid.sum()),'missing_support_columns':int((valid&~both).sum()),
                        'reference_supported_indices':np.flatnonzero(valid).tolist(),
                        'unsupported_reference_columns':int((~valid).sum()),
                        'reason':None if valid.any() else 'reference_has_no_supported_columns',
                        'gap_error_m':errors.tolist(),'actual_signed_gap_m':(a['low'][both]-sa['high'][both]).tolist(),
                        'reference_signed_gap_m':(r['low'][both]-sr['high'][both]).tolist(),'error_scale_m':row['error_scale_m']}
                else:
                    clear=~r['occupied'];new=clear&a['occupied']
                    result={'id':row['id'],'complete':bool(clear.any()),'quality':float(1-new.sum()/clear.sum()) if clear.any() else None,
                        'reference_clear_segments':int(clear.sum()),'newly_blocked_segments':int(new.sum()),
                        'reference_clear_indices':np.flatnonzero(clear).tolist(),
                        'reason':None if clear.any() else 'reference_has_no_clear_segments',
                        'definition':'Triangle-surface crossings only; not watertight volume occupancy or swept-body reachability.'}
                outputs[kind].append(result)
    except SpatialBudgetExceeded as exc:
        return {'version':VERSION,'complete':False,'reason':str(exc),'triangle_tests':query.tests,
                'categories':{},'raw_checks':outputs,'benchmark_eligible':False}
    categories={}
    for category,kinds in [('layout',('layout',)),('distribution',('distribution',)),('support_clearance',('support','clearance'))]:
        rows=[row for kind in kinds for row in outputs[kind]]
        complete=bool(rows) and all(row['complete'] for row in rows)
        categories[category]={'complete':complete,'quality':float(np.mean([r['quality'] for r in rows])) if complete else None,'rows':rows}
    return {'version':VERSION,'complete':all(c['complete'] for c in categories.values()),'case_id':policy['case_id'],
            'categories':categories,'triangle_tests':query.tests,'evidence':policy['evidence'],
            'limitations':policy['limitations'],'benchmark_eligible':False}
