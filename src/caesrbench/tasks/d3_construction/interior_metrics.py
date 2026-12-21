"""Bounded public-requirement checks; this evaluator never compares reference surfaces."""
import hashlib
import itertools
from pathlib import Path
import numpy as np
from .evaluation import load_capture, sample_surface
from .evaluation_schedule import digest, schedule_coverage
from .workshop_interior import policy, visual_rubric, validate_policy, SHELL
from caesrbench.tasks.d3_common.bvh import Surface


def credit(error, tolerance):
    return float(np.clip(1-max(0.,error-tolerance)/(2*tolerance),0,1))


def box_intersects(triangles, low, high):
    """Triangle/AABB separating axes, including faces spanning the entire box."""
    center=(low+high)/2; half=(high-low)/2
    for tri in triangles:
        t=tri-center
        if np.any(t.min(0)>half) or np.any(t.max(0)<-half): continue
        edges=np.roll(t,-1,axis=0)-t
        axes=[np.cross(edges[0],edges[1])]
        axes.extend(np.cross(edge,axis) for edge in edges for axis in np.eye(3))
        separated=False
        for axis in axes:
            radius=np.abs(axis)@half; projection=t@axis
            if projection.min()>radius+1e-10 or projection.max()<-radius-1e-10:
                separated=True;break
        if not separated:return True
    return False


def shell_grid(center,size):
    center=np.array(center);size=np.array(size);points=[]
    for axis in range(3):
        other=[i for i in range(3) if i!=axis]
        for sign in (-1,1):
            for a,b in itertools.product(np.linspace(-.4,.4,5),repeat=2):
                p=center.copy();p[axis]+=sign*size[axis]/2
                p[other]+=size[other]*[a,b];points.append(p)
    return np.array(points)


def numerical_checks(state, *, support_revision=False):
    p=policy();rows=[];surfaces={};bounds={};presence=[];geometry=[];support=[]
    for item in p['objects']:
        name=item['id'];mesh=state.get(name)
        if mesh is None:
            presence.append(False);geometry.append(0.);rows.append(dict(id=name,present=False));continue
        tri=np.asarray(mesh['vertices'])[mesh['triangles']]
        areas=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)/2
        valid=areas>1e-10; tri=tri[valid];areas=areas[valid]
        if not len(tri):
            presence.append(False);geometry.append(0.);rows.append(dict(id=name,present=False));continue
        cleaned=dict(vertices=tri.reshape(-1,3),triangles=np.arange(len(tri)*3).reshape(-1,3))
        surface=Surface(cleaned,check_solid=False);surfaces[name]=surface
        low=tri.min((0,1));high=tri.max((0,1));bounds[name]=(low,high)
        size=high-low;nom=np.array(item['dimensions_m']);center=(high+low)/2
        area=float(areas.sum());box_area=2*(nom[0]*nom[1]+nom[1]*nom[2]+nom[0]*nom[2])
        # Referenced triangles, not loose vertices or semantic names, establish presence.
        present=bool(np.all(size>=nom*.5) and area>=box_area*.1
                     and np.max(abs(center-item['center_m']))<=max(.5,3*item['position_tolerance_m']))
        presence.append(present)
        dim=float(np.mean([credit(e,t) for e,t in zip(abs(size-nom),item['dimension_tolerance_m'])]))
        placement=credit(float(abs(center-item['center_m']).max()),item['position_tolerance_m'])
        shape=None
        if name in {s[0] for s in SHELL} - {'door','window'}:
            distance=surface.distances(shell_grid(item['center_m'],nom))
            shape=float(np.mean(distance<=p['surface_tolerance_m']))
        quality=float(np.mean([dim,placement]+([] if shape is None else [shape])))
        geometry.append(quality)
        row=dict(id=name,present=present,bounds_m=[low.tolist(),high.tolist()],surface_area_m2=area,
                 dimension_quality=dim,placement_quality=placement,shell_surface_coverage=shape,quality=quality,
                 dimension_band_passed=bool(np.all(abs(size-nom)<=3*np.array(item['dimension_tolerance_m'])+1e-6)),
                 placement_band_passed=bool(np.max(abs(center-item['center_m']))<=3*item['position_tolerance_m']+1e-6))
        rows.append(row)
    # New candidates use the same geometric footprint check as public preflight.
    if support_revision:
        from caesrbench.domains.construction_support import measure_support
        support=measure_support(state,p['objects'],tolerance_m=p['support_tolerance_m'])
    for item in ([] if support_revision else p['objects']):
        name=item['id']
        target='floor' if item['support_z_m']==0 else 'workbench' if item['support_z_m'] is not None else None
        axis=2;side=0
        if name=='saw':target='north_wall_right';axis=1;side=1
        if name=='ceiling_fixture':target='ceiling';side=1
        if target is None:continue
        if name not in surfaces or target not in surfaces:
            support.append(dict(id=name,quality=0.,contact_fraction=0.));continue
        tri=surfaces[name].tri;points=tri.reshape(-1,3)
        edge=bounds[name][side][axis]
        points=points[abs(points[:,axis]-edge)<=.003]
        points=np.unique(np.round(points,5),axis=0)
        if len(points)>128:points=points[np.linspace(0,len(points)-1,128,dtype=int)]
        distances=surfaces[target].distances(points)
        fraction=float(np.mean(distances<=p['support_tolerance_m'])) if len(points) else 0.
        declared_error=0. if item['support_z_m'] is None else abs(float(edge)-item['support_z_m'])
        q=min(fraction,credit(declared_error,p['support_tolerance_m']))
        support.append(dict(id=name,target=target,contact_fraction=fraction,quality=q))
    clearance=p['clearance'];low,high=np.array(clearance['bounds_m']);t=clearance['tolerance_m']
    blocked=[name for name,surface in surfaces.items() if box_intersects(surface.tri,low+t,high-t)]
    collisions=[]
    # Broad phase is exact AABB; narrow phase samples actual surface triangles.
    # Points further than tolerance inside the other surface count as penetration.
    for a,b in itertools.combinations(surfaces,2):
        lo=np.maximum(bounds[a][0],bounds[b][0]);hi=np.minimum(bounds[a][1],bounds[b][1])
        tol=p['collision']['penetration_tolerance_m']
        if np.any(hi-lo<=tol):continue
        fractions=[]
        for source,target in ((a,b),(b,a)):
            mesh=dict(vertices=surfaces[source].tri.reshape(-1,3),triangles=np.arange(len(surfaces[source].tri)*3).reshape(-1,3))
            pts=sample_surface(mesh,p['collision']['samples_per_object'],734)
            candidates=pts[np.all((pts>lo)&(pts<hi),axis=1)]
            deep=surfaces[target].distances(candidates)>tol if len(candidates) else []
            count=sum(surfaces[target].inside(point) for point in candidates[deep]) if len(candidates) else 0
            fractions.append(count/len(pts))
        fraction=max(fractions)
        if fraction>p['collision']['maximum_fraction']:collisions.append(dict(objects=[a,b],fraction=fraction))
    support_quality=float(np.mean([r['quality'] for r in support]))
    physical=float(np.mean([support_quality,float(not blocked),float(not collisions)]))
    shell_ids={s[0] for s in SHELL}-{'door','window'}
    structural=all(r.get('present') and r.get('shell_surface_coverage',0)>=.9 for r in rows if r['id'] in shell_ids)
    layout=all(r.get('present') and r['dimension_band_passed'] and r['placement_band_passed'] for r in rows)
    gates=dict(required_content=all(presence),shell_surfaces=structural,dimensions_placement=layout,
               supported=all(r['quality']>=.5 for r in support),clearance=not blocked,intersections=not collisions)
    return dict(rows=rows,support=support,clearance_obstructions=blocked,penetrations=collisions,gates=gates,
                qualities=dict(geometry_layout=float(np.mean(geometry)),completeness=float(np.mean(presence)),physical_coherence=physical))


def review_binding(capture_dir, spec):
    return dict(capture_sha256=hashlib.sha256((Path(capture_dir)/'capture.json').read_bytes()).hexdigest(),
                contract_sha256=digest(spec),policy_sha256=digest(policy(spec)),rubric_sha256=digest(visual_rubric(spec)))


def visual_checks(receipt, capture_dir, spec):
    if receipt is None:return dict(complete=False,reasons=['visual_review_required'],qualities={},construction_passed=False)
    if not isinstance(receipt,dict) or receipt.get('version')!='d3-interior-visual-review-v1' or receipt.get('binding')!=review_binding(capture_dir,spec):
        raise ValueError('Visual review version/binding mismatch')
    passes=receipt.get('passes',[]);reasons=[];qualities={};construction=True
    if len(passes)!=2:raise ValueError('Exactly two visual review passes required')
    if len({r.get('reviewer') for r in passes})!=2:raise ValueError('Distinct recorded review pass IDs required')
    expected={o['id'] for o in policy()['objects']};views={c['id'] for c in spec['cameras']}
    for row in passes:
        if not row.get('backend_version') or not row.get('reviewer'):raise ValueError('Visual backend/reviewer identity required')
        if set(row.get('views',[]))!=views:reasons.append('review_views_incomplete')
        checklist=row.get('construction',{})
        if set(checklist)!=expected:reasons.append('construction_checklist_incomplete')
        for result in checklist.values():
            if result.get('status') not in ('measured','unresolved') or not result.get('evidence'):raise ValueError('Construction review evidence required')
            if result['status']=='unresolved':reasons.append('construction_unresolved')
            if type(result.get('passed')) is not bool:raise ValueError('Construction review must declare passed')
            construction &= result['passed']
        if set(row.get('criteria',{}))!={'material_fidelity','visual_quality'}:raise ValueError('Visual criterion inventory')
    if set(passes[0].get('construction',{}))==expected and set(passes[1].get('construction',{}))==expected:
        if any(passes[0]['construction'][name]['passed']!=passes[1]['construction'][name]['passed'] for name in expected):
            reasons.append('construction_disagreement')
    for criterion in ('material_fidelity','visual_quality'):
        values=[]
        for row in passes:
            result=row['criteria'][criterion];q=result.get('quality')
            if result.get('status')=='unresolved':reasons.append(criterion+'_unresolved');continue
            if result.get('status')!='measured' or type(q) not in (int,float) or not np.isfinite(q) or not 0<=q<=1 or not result.get('evidence') or not result.get('rationale'):
                raise ValueError('Invalid visual criterion judgment')
            values.append(q)
        if len(values)==2:
            if abs(values[0]-values[1])>.25:reasons.append(criterion+'_disagreement')
            qualities[criterion]=float(np.mean(values))
    return dict(complete=not reasons,reasons=sorted(set(reasons)),qualities=qualities,construction_passed=bool(construction))


from caesrbench.tasks.c1_scoring_adapters import category_d3


@category_d3
def evaluate_interior(actual_dir, spec, task_policy, *, visual_review=None):
    validate_policy(spec,task_policy)
    record,states=load_capture(actual_dir)
    coverage=schedule_coverage(record,task_policy['evaluation_schedule'],spec)
    if not coverage['complete']:raise ValueError('Interior schedule coverage: '+str(coverage['reasons']))
    if record.get('blender')!='4.5.3 LTS' or record.get('render_policy')!=spec['render']:raise ValueError('Interior runtime/render policy mismatch')
    if set(states['rest'])!=set(spec['components']):raise ValueError('Interior semantic component inventory')
    numeric=(numerical_checks(states['rest'],support_revision=True) if spec.get('category_scoring') else numerical_checks(states['rest']))
    visual=visual_checks(visual_review,actual_dir,spec)
    qualities={**numeric['qualities'],**visual['qualities']};p=policy(spec)
    complete=visual['complete'];score=100*sum(p['weights'][k]*qualities[k] for k in p['weights']) if complete else None
    gates={**numeric['gates'],'visual_construction':visual['construction_passed']}
    success=bool(complete and all(gates.values()) and min(qualities.values())>=p['minimum_component_quality'] and score>=p['minimum_total_score'])
    return dict(status='evaluated' if complete else 'incomplete_visual_review',task_id='D3.2',revision=p['revision'],
        numerical=numeric,visual=visual,scoring_coverage=coverage,
        candidate_scoring=dict(candidate_score=score,candidate_success=success,complete=complete,
            qualities=qualities,weights=p['weights'],gates=gates,scoring_policy_sha256=digest(p),
            evaluation_schedule_sha256=digest(task_policy['evaluation_schedule'])),
        official_score=None,benchmark_eligible=False)


def validate_reference(reference_dir,spec,task_policy):
    validate_policy(spec,task_policy)
    result=evaluate_interior(reference_dir,spec,task_policy)
    if not all(result['numerical']['gates'].values()):raise ValueError('Interior reference violates public geometry requirements')
    return dict(status='interior_reference_geometry_validated',visual_admission='separate review required',benchmark_eligible=False)
