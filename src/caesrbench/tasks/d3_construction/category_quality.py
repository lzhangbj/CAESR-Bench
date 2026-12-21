"""Reference-free dress Q leaves on the fixed neutral material surface."""
import itertools
import numpy as np
from caesrbench.domains.construction_surface import triangle_areas, surface_mean_square, area_deformation
from caesrbench.domains.construction_topology import boundary_loops
from caesrbench.tasks.c1_scoring import policy
from .dress import angle, validity_policy
from .dress_metrics import rotate, polyline_distance


def credit(error, scale):
    return float(2**(-(float(error)/scale)**2))


def boundary_binding(curve, count=256):
    """Equal arclength points with a geometric, rather than vertex-index, origin."""
    order=np.arange(len(curve))
    start=np.lexsort(np.asarray(curve).T[::-1])[0]
    order=np.roll(order,-start);p=curve[order]
    length=np.linalg.norm(np.roll(p,-1,axis=0)-p,axis=1)
    cumulative=np.r_[0,np.cumsum(length)]
    if cumulative[-1]<=1e-12: raise ValueError('Degenerate neck boundary')
    positions=(np.arange(count)+.5)*cumulative[-1]/count
    index=np.searchsorted(cumulative,positions,side='right')-1
    fraction=(positions-cumulative[index])/length[index]
    return order[index],order[(index+1)%len(order)],fraction


def bound_points(curve,binding):
    a,b,t=binding
    return curve[a]*(1-t[:,None])+curve[b]*t[:,None]


def rigid_residual(actual, rest, faces):
    """Proper area-integrated rigid fit; translation/rotation earn no cloth response."""
    area=triangle_areas(rest,faces);weight=area/area.sum()
    rc=np.einsum('f,fij->j',weight,rest[faces])/3
    ac=np.einsum('f,fij->j',weight,actual[faces])/3
    r=(rest-rc)[faces];a=(actual-ac)[faces]
    covariance=np.einsum('f,fij,fik->jk',weight,r,a)/12
    covariance+=np.einsum('f,fj,fk->jk',weight,r.sum(1),a.sum(1))/12
    u,_,vt=np.linalg.svd(covariance)
    correction=np.eye(3);correction[-1,-1]=np.linalg.det(u@vt)
    rotation=u@correction@vt
    return (actual-ac)@rotation.T-(rest-rc)


def dress_behavior(states,spec,*,topology_valid=True):
    p=policy('D3.4')['behavior_measurement'];veto=validity_policy()
    names=('deformation','attachment','continuity','settling','scenario_response')
    if not topology_valid:
        return dict(version=p['version'],qualities=dict.fromkeys(names,0.),responsive=False,
                    reason='invalid garment topology',scenarios=[])
    meshes={k:v['dress'] for k,v in states.items()}
    expected={f's{s}_t{i:02d}' for s in range(3) for i in range(51)}
    if set(meshes)!=expected: raise ValueError('Complete 153-state behavior support required')
    base=meshes['s0_t00'];f=np.asarray(base['triangles']);v0=np.asarray(base['vertices'])
    _,neck=boundary_loops(base)
    if any(np.shape(m['vertices'])!=v0.shape or not np.array_equal(m['triangles'],f) for m in meshes.values()):
        raise ValueError('Fixed material topology required for behavior')
    target=np.asarray(spec['dress']['support_polyline_m'])
    target_binding=boundary_binding(target)
    rows=[];residuals=[]
    for s in range(3):
        rest=np.asarray(meshes[f's{s}_t00']['vertices']);areas=triangle_areas(rest,f)
        binding=boundary_binding(rest[neck]);seq=[];shape=[];attachment=[];nonrigid=[];res=[]
        for i in range(51):
            v=np.asarray(meshes[f's{s}_t{i:02d}']['vertices']);seq.append(v)
            strain,collapse=area_deformation(v,rest,f)
            area_change=float(np.sum(abs(triangle_areas(v,f)-areas))/areas.sum())
            shape.append(credit(strain,p['deformation_strain_scale'])*credit(area_change,p['area_change_scale'])*credit(collapse,p['collapse_scale']))
            support=rotate(target,angle(i/10,s));collar=v[neck]
            distance=np.r_[polyline_distance(bound_points(collar,binding),support),
                           polyline_distance(bound_points(support,target_binding),collar)]
            attachment.append(float(np.sqrt(np.mean(distance**2))))
            r=rigid_residual(v,rest,f);res.append(r)
            nonrigid.append(float(np.sqrt(surface_mean_square(r,rest,f))))
        residuals.append(np.asarray(res));seq=np.asarray(seq)
        velocity=np.diff(seq,axis=0)/.1;acceleration=np.diff(velocity,axis=0)/.1
        acc=float(np.sqrt(np.mean([surface_mean_square(a,rest,f) for a in acceleration])))
        settle=float(np.sqrt(np.mean([surface_mean_square(v,rest,f) for v in velocity[-5:]])))
        response=min(1.,max(nonrigid)/veto['minimum_nonrigid_rms_m'])
        if response<1e-10: response=0.
        qualities=dict(deformation=float(np.mean(shape))*response,
            attachment=float(np.mean([credit(e,p['attachment_scale_m']) for e in attachment]))*response,
            continuity=credit(acc,p['acceleration_scale_m_s2'])*response,
            settling=credit(settle,p['settling_scale_m_s'])*response)
        rows.append(dict(scenario=s,qualities=qualities,response_factor=response,
            nonrigid_rms_max_m=max(nonrigid),acceleration_rms_m_s2=acc,
            settling_rms_m_s=settle,attachment_rms_mean_m=float(np.mean(attachment))))
    differences=[max(np.sqrt(surface_mean_square(a-b,v0,f)) for a,b in zip(residuals[i],residuals[j]))
                 for i,j in itertools.combinations(range(3),2)]
    # All supplied scenarios must produce distinguishable nonrigid behavior.
    difference=float(min(differences))
    amplitude=min(1.,difference/veto['minimum_scenario_difference_m'])
    amplitude*=credit(max(0.,max(differences)-p['scenario_amplitude_cap_m']),p['scenario_amplitude_cap_m'])
    quality={name:float(np.mean([r['qualities'][name] for r in rows])) for name in names[:-1]}
    quality['scenario_response']=amplitude*min(quality['continuity'],quality['settling'])
    return dict(version=p['version'],qualities=quality,scenarios=rows,
        pairwise_nonrigid_differences_m=[float(d) for d in differences],
        responsive=bool(all(r['response_factor']>=1.-1e-9 for r in rows) and amplitude>=.5),
        measurement_support='153 fixed states; exact rest-surface quadratic integrals; 256 neck samples')
