"""Public-evidence dress judging. Private reference trajectories are never read."""
import json
from pathlib import Path
import numpy as np
from PIL import Image,ImageDraw
from scipy.ndimage import distance_transform_edt
from .dress import VALIDITY_REVISION as REVISION,SCENARIOS,STORY_TIMES,angle,validity_policy as policy,validate_queries
from .contract import validate_contract
from .evaluation import load_capture
from .evaluation_schedule import validate_schedule,schedule_coverage
from .sketch_geometry import project,mesh_mask,polygon_mask,sketch_quality
from .horse_crossings import measure as crossing_curves


from caesrbench.domains.construction_topology import boundary_loops


def line_mask(xy):
    im=Image.new('1',(512,512));points=[tuple(p) for p in xy];ImageDraw.Draw(im).line(points+[points[0]],fill=1,width=1)
    return np.array(im,dtype=bool)


def drawing_measure(mesh,hem,camera,d):
    q=sketch_quality(mesh_mask(mesh,camera),polygon_mask(d['polygons']))
    a=line_mask(project(mesh['vertices'][hem],camera));b=line_mask(d['hem'])
    err=float((distance_transform_edt(~a)[b].mean()+distance_transform_edt(~b)[a].mean())/2) if a.any() and b.any() else 724.
    hemq=float(np.exp(-max(0,err-3)/12))
    return dict(silhouette=q,hem_error_pixels=err,quality=.75*q['quality']+.25*hemq)


def area(mesh):
    t=mesh['vertices'][mesh['triangles']]
    return np.linalg.norm(np.cross(t[:,1]-t[:,0],t[:,2]-t[:,0]),axis=1)/2


def polyline_distance(points,curve):
    a=curve;b=np.roll(curve,-1,axis=0);edge=b-a
    t=np.clip(np.einsum('pqi,qi->pq',points[:,None]-a,edge)/np.maximum(np.einsum('qi,qi->q',edge,edge),1e-15),0,1)
    return np.linalg.norm(points[:,None]-(a+t[:,:,None]*edge),axis=2).min(1)


def rotate(v,theta):
    c,s=np.cos(theta),np.sin(theta);return np.asarray(v)@np.array([[c,s,0],[-s,c,0],[0,0,1]])


def static_print(actual_dir,queries):
    printing=json.loads((Path(actual_dir)/'rig.json').read_text()).get('dress_print',{})
    printing['static_across_samples']=bool(printing.get('signature')) and all(json.loads((Path(actual_dir)/q['id']/'dress_print.json').read_text())['signature']==printing['signature'] for q in queries)
    printing['passed']=printing.get('passed') is True and printing['static_across_samples']
    return printing


def validate_policy(spec,task_policy,samples=1024):
    validate_contract(spec)
    if samples!=1024 or set(task_policy)!={'evaluation_schedule'}:raise ValueError('No private dress metric override')
    schedule=validate_schedule(task_policy['evaluation_schedule'],spec);validate_queries(schedule['queries'])
    from .dress import PROFILE
    if spec['profile']==PROFILE:
        from .dress_reconstruction_policy import evaluation_schedule
        if schedule!=evaluation_schedule(spec):raise ValueError('Current dress requires its exact v2 capture schedule')
    expected=[dict(id=f's{s}_t{i:02d}',time=i/10,controls={'scenario':s}) for s in range(3) for i in range(51)]
    if schedule['queries']!=expected:raise ValueError('Dress requires all 153 disclosed states')
    expected_drawings={(f's{s}_t{round(t*10):02d}','oblique','storyboard') for s in range(3) for t in STORY_TIMES}|{('s0_t00',c,'shape') for c in ('front','side','top')}
    if {(d['query'],d['camera'],d['kind']) for d in spec['dress']['drawings']}!=expected_drawings:raise ValueError('Dress drawing coverage')
    return schedule


def evaluate(actual_dir,reference_dir,spec,task_policy,*,samples=1024):
    schedule=validate_policy(spec,task_policy,samples);record,states=load_capture(actual_dir)
    coverage=schedule_coverage(record,schedule,spec)
    if not coverage['complete'] or record['blender'] not in ('4.5.3','4.5.3 LTS') or record['render_policy']!=spec['render']:raise ValueError('Dress capture coverage/runtime')
    if any(set(x)!= {'dress'} for x in states.values()):raise ValueError('Dress component inventory')
    meshes={k:v['dress'] for k,v in states.items()};base=meshes['s0_t00'];f=base['triangles'];v0=base['vertices'];p=policy()
    try:hem,neck=boundary_loops(base);topology=True
    except ValueError as e:
        return dict(version=REVISION,task_id='D3.4',topology_error=str(e),candidate_scoring=dict(version=REVISION,candidate_score=0.,candidate_success=False,coverage_complete=True,failed_gates=['topology'],gates={'topology':False},official_score=None,benchmark_eligible=False))
    if any(m['vertices'].shape!=v0.shape or not np.array_equal(m['triangles'],f) for m in meshes.values()):raise ValueError('Indexed material topology must remain fixed across scenarios/time')
    rest_area=area(base);weights=np.bincount(f.ravel(),weights=np.repeat(rest_area/3,3),minlength=len(v0));weights/=weights.sum()
    sizes=np.ptp(v0,axis=0);r=spec['dress']['rest'];dimension_error=np.abs(sizes-r['size_m'])
    dimensions=bool(np.all(dimension_error<=r['size_tolerance_m']) and abs(rest_area.sum()/r['area_m2']-1)<=r['area_relative_tolerance'])
    cameras={c['id']:c for c in spec['cameras']};drawings=[]
    for d in spec['dress']['drawings']:
        q=drawing_measure(meshes[d['query']],hem,cameras[d['camera']],d);drawings.append(dict(id=d['id'],query=d['query'],kind=d['kind'],**q,passed=q['quality']>=p['minimum_drawing_quality']))
    groups=[[d['quality'] for d in drawings if d['kind']=='storyboard' and d['query'].startswith(f's{s}_')] for s in range(3)]+[[d['quality'] for d in drawings if d['kind']=='shape']]
    drawing_quality=float(np.mean([np.mean(x) for x in groups]))
    rows=[];motions=[];normalized=[];crossing_cache={};support=np.asarray(spec['dress']['support_polyline_m'])
    from .mesh_identity import _mesh_fingerprint
    for s in range(3):
        neutral=meshes[f's{s}_t00'];rest=neutral['vertices'];rest_tri=rest[f];lengths=np.linalg.norm(np.roll(rest_tri,-1,axis=1)-rest_tri,axis=2);a0=area(neutral)
        seq=[];support_errors=[];nonrigid=[];unrotated=[]
        for i in range(51):
            name=f's{s}_t{i:02d}';m=meshes[name];v=m['vertices'];seq.append(v);tri=v[f]
            strain=np.linalg.norm(np.roll(tri,-1,axis=1)-tri,axis=2)/np.maximum(lengths,1e-12)-1
            rms=float(np.sqrt(np.sum(np.mean(strain**2,axis=1)*a0)/a0.sum()));maximum=float(abs(strain).max());area_change=float(abs(area(m).sum()/a0.sum()-1))
            key=_mesh_fingerprint(m)
            if key not in crossing_cache:crossing_cache[key]=crossing_curves(m,1.2,max_pairs=p['maximum_crossing_pairs'])
            cross=crossing_cache[key]
            theta=angle(i/10,s);target=rotate(support,theta);collar=v[neck]
            dist=np.r_[polyline_distance(collar,target),polyline_distance(target,collar)];error=float(np.sqrt(np.mean(dist**2)));support_errors.append(error)
            derotated=rotate(v,-theta);unrotated.append(derotated);nonrigid.append(float(np.sqrt(np.sum(weights*np.sum((derotated-rest)**2,axis=1)))))
            ok=maximum<=p['maximum_edge_strain'] and area_change<=p['maximum_area_change'] and cross['status'].startswith('measured') and cross['curve_length_m']<=p['maximum_crossing_curve_m'] and float(dist.max())<=p['attachment_tolerance_m'] and np.min(area(m))>1e-12
            rows.append(dict(query=name,strain_rms=rms,strain_max=maximum,area_change=area_change,attachment_rms_m=error,attachment_max_m=float(dist.max()),crossing=cross,quality=float(np.exp(-rms/p['edge_rms_scale'])),passed=bool(ok)))
        seq=np.array(seq);normalized.append(np.array(unrotated));velocity=np.diff(seq,axis=0)/.1;acc=np.diff(velocity,axis=0)/.1
        settle=float(np.sqrt(np.mean(np.sum(np.sum(velocity[-5:]**2,axis=2)*weights,axis=1))))
        maxspeed=float(np.linalg.norm(velocity,axis=2).max());maxacc=float(np.linalg.norm(acc,axis=2).max())
        quality=.5*float(np.mean(np.exp(-np.array(support_errors)/p['attachment_credit_scale_m'])))+.5*float(np.exp(-settle/p['settling_credit_scale_m_s']))
        passed=maxspeed<=p['maximum_vertex_speed_m_s'] and maxacc<=p['maximum_vertex_acceleration_m_s2'] and settle<=p['maximum_settling_rms_speed_m_s'] and max(nonrigid)>=p['minimum_nonrigid_rms_m']
        motions.append(dict(scenario=s,quality=quality,maxspeed_m_s=maxspeed,maxacc_m_s2=maxacc,settling_rms_speed_m_s=settle,nonrigid_rms_max_m=max(nonrigid),passed=bool(passed)))
    difference=float(np.sqrt(np.sum(weights*np.sum((normalized[2]-normalized[0])**2,axis=2),axis=1)).max())
    neutral_error=max(float(np.max(np.linalg.norm(meshes[f's{s}_t00']['vertices']-v0,axis=1))) for s in range(3))
    printing=static_print(actual_dir,schedule['queries'])
    qualities=dict(drawings=drawing_quality,printing=float(printing.get('quality',0)),deformation=float(np.mean([r['quality'] for r in rows])),motion=float(np.mean([r['quality'] for r in motions])))
    gates=dict(topology=topology,rest_dimensions=dimensions,sketch_fidelity=all(d['passed'] for d in drawings),print_content=printing.get('passed') is True,physical_integrity=all(r['passed'] for r in rows),motion=all(r['passed'] for r in motions),scenario_response=difference>=p['minimum_scenario_difference_m'] and neutral_error<=.001)
    score=100*sum(p['weights'][k]*v for k,v in qualities.items())
    scoring=dict(version=REVISION,status='complete_candidate_measurement',candidate_score=score,candidate_success=bool(all(gates.values()) and score>=p['minimum_total_score'] and min(qualities.values())>=p['minimum_component_quality']),components={k:dict(weight=p['weights'][k],quality=v) for k,v in qualities.items()},gates=gates,failed_gates=[k for k,v in gates.items() if not v],unresolved_gates=[],missing_components=[],coverage_complete=True,official_score=None,benchmark_eligible=False)
    return dict(version=REVISION,task_id='D3.4',drawings=drawings,printing=printing,physical=rows,motion=motions,rest_size_errors_m=dimension_error.tolist(),scenario_difference_m=difference,neutral_error_m=neutral_error,scoring_coverage=coverage,candidate_scoring=scoring,limitations=p['limitations'])
