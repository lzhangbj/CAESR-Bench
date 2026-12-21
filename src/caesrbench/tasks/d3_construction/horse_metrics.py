"""Motion-conditioned horse scores. No hidden pose or hidden skin-weight target."""
import hashlib
import json
from pathlib import Path
import numpy as np
from .horse_contract import policy, queries, is_horse
from .scoring import credit


def landmarks(state,motion):
    return {name:np.asarray(mark['weights'])@state[mark['component']]['vertices'][mark['indices']]
            for name,mark in motion['landmarks'].items()}


def deformation(mesh,rest,*,area_weighted=False):
    v=mesh['vertices'];r=rest['vertices'];f=rest['triangles']
    if v.shape!=r.shape or not np.array_equal(mesh['triangles'],f):raise ValueError('Horse topology changed')
    if area_weighted:
        from caesrbench.domains.construction_surface import area_deformation
        return area_deformation(v,r,f)
    edges=np.unique(np.sort(np.concatenate([f[:,[0,1]],f[:,[1,2]],f[:,[2,0]]]),axis=1),axis=0)
    rlen=np.linalg.norm(r[edges[:,1]]-r[edges[:,0]],axis=1)
    alen=np.linalg.norm(v[edges[:,1]]-v[edges[:,0]],axis=1)
    valid=rlen>1e-10
    if not valid.any():raise ValueError('Degenerate rest edges')
    strain=float(np.mean(np.abs(alen[valid]/rlen[valid]-1)))
    area=lambda x:np.linalg.norm(np.cross(x[f[:,1]]-x[f[:,0]],x[f[:,2]]-x[f[:,0]]),axis=1)/2
    ra=area(r);aa=area(v)
    if ra.sum()<=1e-12:raise ValueError('Degenerate rest surface')
    # Rest-area-weighted fraction with less than 20% of original triangle area.
    collapse=float(ra[aa<.2*ra].sum()/ra.sum())
    return strain,collapse


def local_extension(mesh, rest, length, stretch_allowance=3.):
    """Worst edge extension beyond a relative allowance, normalized by L.

    Subtracting an allowance avoids ratios dominated by tiny rest edges. Taking
    the maximum prevents a small defective patch being diluted by healthy area.
    This compares only the supplied neutral asset with submitted geometry.
    """
    v = np.asarray(mesh['vertices']); r = np.asarray(rest['vertices']); f = rest['triangles']
    if v.shape != r.shape or not np.array_equal(mesh['triangles'], f):
        raise ValueError('Horse topology changed')
    if not np.isfinite(v).all() or not np.isfinite(r).all() or not np.isfinite(length) or length <= 0:
        raise ValueError('Invalid local extension geometry or length')
    if not np.isfinite(stretch_allowance) or stretch_allowance < 1:
        raise ValueError('Invalid stretch allowance')
    edges = np.unique(np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1), axis=0)
    if not len(edges):
        raise ValueError('Empty local extension surface')
    neutral = np.linalg.norm(r[edges[:, 1]] - r[edges[:, 0]], axis=1)
    posed = np.linalg.norm(v[edges[:, 1]] - v[edges[:, 0]], axis=1)
    excess = np.maximum(posed - stretch_allowance * neutral, 0.) / length
    index = int(np.argmax(excess))
    return dict(maximum_normalized=float(excess[index]), edge=edges[index].tolist(),
                rest_length_m=float(neutral[index]), posed_length_m=float(posed[index]))


def measure(states,spec,*,ablation=None,crossing_gate=None,diagnostics=None):
    """Pure numeric core. Missing witness data stays unresolved."""
    m=spec['organic_keypoints'];p=policy(spec);L=m['character_length_m'];T=spec['timeline']['interval'][1]
    schedule=queries(spec)
    if set(states)!={q['id'] for q in schedule}:raise ValueError('Horse scoring schedule mismatch')
    timed=schedule[1:];times=np.array([q['time'] for q in timed]);dt=np.diff(times)
    marks=[landmarks(states[q['id']],m) for q in timed]
    C=lambda e,k:credit(float(e),*p['bands'][k])
    pose=[];pose_errors=[];detail=dict(components={},contacts=[])
    for target in m['targets']:
        i=int(np.argmin(np.abs(times-target['time'])))
        if abs(times[i]-target['time'])>1e-9:raise ValueError('Missing target sample')
        errors=[float(np.linalg.norm(marks[i][name]-xyz)) for name,xyz in target['positions'].items()]
        pose_errors.extend(errors)
        pose.extend(C(e/L,'keypoints') for e in errors)
    shape=[];temporal=[];penetration=[];rig=[]
    for region in spec['components']:
        rest=states['rest'][region]
        vertices=[];strains=[];collapses=[];extension=None
        for q in timed:
            mesh=states[q['id']][region]
            strain,collapse=deformation(mesh,rest,area_weighted='surface_measurement' in p)
            if 'localized_extension' in p:
                row=local_extension(mesh,rest,L,p['localized_extension']['stretch_allowance'])
                if extension is None or row['maximum_normalized']>extension['maximum_normalized']:
                    extension=dict(query=q['id'],time=q['time'],**row)
            strains.append(strain);collapses.append(collapse)
            shape.append(.5*(C(strain,'strain')+C(collapse,'collapse')))
            vertices.append(mesh['vertices'])
            penetration.append(C(max(0,m['ground_z']-float(mesh['vertices'][:,2].min()))/L,'penetration'))
        x=np.stack(vertices)
        v=np.diff(x,axis=0)/dt[:,None,None]
        a=2*np.diff(v,axis=0)/(dt[1:]+dt[:-1])[:,None,None]
        # Dimensionless bound, not a match to invisible source accelerations.
        if 'surface_measurement' in p:
            from caesrbench.domains.construction_surface import surface_mean_square
            ms=lambda u:surface_mean_square(u,rest['vertices'],rest['triangles'])
            accel=float(np.sqrt(np.mean([ms(u) for u in a])))*T*T/L
            seam=float(np.sqrt(ms(x[-1]-x[0]-m['cycle_displacement'])))/L
            velocity=float(np.sqrt(ms(v[-1]-v[0])))*T/L
        else:
            accel=float(np.sqrt(np.mean(np.sum(a*a,axis=2))))*T*T/L
            seam=float(np.sqrt(np.mean(np.sum((x[-1]-x[0]-m['cycle_displacement'])**2,axis=1))))/L
            velocity=float(np.sqrt(np.mean(np.sum((v[-1]-v[0])**2,axis=1))))*T/L
        detail['components'][region]=dict(mean_strain=float(np.mean(strains)),max_strain=max(strains),
            mean_collapsed_area=float(np.mean(collapses)),max_collapsed_area=max(collapses),
            acceleration_normalized=accel,loop_position_normalized=seam,loop_velocity_normalized=velocity)
        if extension is not None:
            detail['components'][region]['localized_extension']=extension
        temporal.append((C(accel,'acceleration')+C(seam,'loop_position')+C(velocity,'loop_velocity'))/3)
        if ablation is not None:
            responses=[ablation[q['id']][region]/L for q in timed]
            if not np.isfinite(responses).all() or min(responses)<0:raise ValueError('Invalid ablation witness')
            rig.append(min(1.,max(responses)/p['minimum_rig_response']))
    contact=[]
    for c in m['contacts']:
        ids=np.flatnonzero((times>=c['interval'][0]-1e-10)&(times<=c['interval'][1]+1e-10))
        if len(ids)<2:raise ValueError('Insufficient contact samples')
        points=np.array([marks[i][c['landmark']] for i in ids])
        height=np.abs(points[:,2]-m['ground_z'])/L
        speeds=np.diff(points,axis=0)/np.diff(times[ids])[:,None]
        slip=np.linalg.norm(speeds[:,:2]-np.asarray(c['ground_velocity'])[:2],axis=1)*T/L
        detail['contacts'].append(dict(landmark=c['landmark'],interval=c['interval'],
            min_height_m=float(points[:,2].min()-m['ground_z']),max_height_m=float(points[:,2].max()-m['ground_z']),
            mean_slip_m_s=float(np.mean(slip))*L/T,max_slip_m_s=float(np.max(slip))*L/T))
        contact.append(.5*(np.mean([C(x,'contact_height') for x in height])+np.mean([C(x,'sliding') for x in slip])))
    quality=dict(keypoints=float(np.mean(pose)),deformation=float(np.mean(shape)),temporal=float(np.mean(temporal)),
                 contact=float(.5*(np.mean(contact)+np.mean(penetration))),rig=float(np.mean(rig)) if rig else None)
    gates=dict(asset_integrity=True,skeletal_skinning=True,
               rig_dependency=all(x>=1 for x in rig) if rig else None,sampled_self_intersections=crossing_gate,
               local_deformation=all(r['max_collapsed_area']<=p['maximum_collapsed_area_fraction'] for r in detail['components'].values()))
    if 'localized_extension' in p:
        gates['localized_extension']=all(r['localized_extension']['maximum_normalized']<=p['localized_extension']['maximum_normalized']
                                         for r in detail['components'].values())
    if diagnostics is not None:
        detail['keypoint_error_m']=dict(mean=float(np.mean(pose_errors)),maximum=max(pose_errors))
        diagnostics.update(detail)
    return quality,gates


def _combined(state):
    vv=[];ff=[];offset=0
    for name in sorted(state):
        mesh=state[name];vv.append(mesh['vertices']);ff.append(mesh['triangles']+offset);offset+=len(mesh['vertices'])
    return dict(vertices=np.concatenate(vv),triangles=np.concatenate(ff))




def aggregate(qualities,gates,spec=None):
    """One policy path for native evaluations and retained-capture calibration."""
    p=policy(spec)
    if set(qualities)!=set(p['weights']) or set(gates)!=set(p['required_gates']):
        raise ValueError('Horse metric/gate inventory mismatch')
    complete=all(v is not None for v in qualities.values()) and all(v is not None for v in gates.values())
    score=100*sum(p['weights'][k]*v for k,v in qualities.items()) if complete else None
    return dict(version=p['version'],status='complete_candidate_measurement' if complete else 'incomplete',
        candidate_score=score,components={k:dict(weight=p['weights'][k],quality=v) for k,v in qualities.items()},
        gates=gates,candidate_success=bool(complete and all(gates.values()) and
            score>=p['minimum_total_score'] and min(qualities.values())>=p['minimum_component_quality']),
        official_score=None,benchmark_eligible=False)




def validate_reference(reference_dir, spec):
    from .horse_images import is_image_horse
    from .horse_image_metrics import validate_reference
    if not is_image_horse(spec):
        raise ValueError('Current D3.5 requires the image-input horse profile')
    return validate_reference(reference_dir, spec)


def evaluate(actual_dir, reference_dir, spec):
    from .horse_images import is_image_horse
    from .horse_image_metrics import evaluate
    if not is_image_horse(spec):
        raise ValueError('Current D3.5 requires the image-input horse profile')
    return evaluate(actual_dir, reference_dir, spec)
