"""Current-state slot occupancy and mechanical connector checkpoints (v5)."""
from dataclasses import dataclass
import numpy as np
from .checkpoint_geometry import cable_points, box_corners_in_socket, projected_overlap_area

@dataclass(frozen=True)
class EvaluationSpec:
    channel_tolerance_m: float = .00025
    channel_min_inside_length_m: float = .012
    plug_axial_tolerance_m: float = .004
    plug_transverse_tolerance_m: float = .006
    plug_angle_tolerance_rad: float = np.deg2rad(7.5)
    collar_min_rad: float = np.deg2rad(80)
    collar_max_rad: float = np.deg2rad(100)


def channel_entry(points, radius, y_bounds, z_bounds, spec=EvaluationSpec()):
    """Longest contiguous centreline portion inside the radius-eroded slot box.

    One diameter (12 mm) excludes a point brush, without requiring end-to-end
    traversal, a particular material segment, direction, or inter-guide order.
    """
    lo=np.array([-.025,y_bounds[0]+radius-spec.channel_tolerance_m,z_bounds[0]+radius-spec.channel_tolerance_m])
    hi=np.array([.025,y_bounds[1]-radius+spec.channel_tolerance_m,z_bounds[1]-radius+spec.channel_tolerance_m])
    longest=run=0.
    for a,b in zip(points[:-1],points[1:]):
        delta=np.asarray(b)-a;enter,leave=0.,1.
        for axis in range(3):
            if abs(delta[axis])<1e-12:
                if not lo[axis]<=a[axis]<=hi[axis]:enter,leave=1.,0.;break
            else:
                t0,t1=sorted(((lo[axis]-a[axis])/delta[axis],(hi[axis]-a[axis])/delta[axis]))
                enter=max(enter,t0);leave=min(leave,t1)
        if leave<=enter:run=0.;continue
        if enter>1e-10:run=0.
        run+=(leave-enter)*float(np.linalg.norm(delta));longest=max(longest,run)
        if leave<1-1e-10:run=0.
    passed=bool(longest+1e-10>=spec.channel_min_inside_length_m)
    return dict(passed=passed,inside_length_m=longest,reason=None if passed else 'insufficient_cable_inside_slot')


def measure(model,data,spec=EvaluationSpec()):
    points,radius=cable_points(model,data);guides={}
    for key,opening in [('A',1),('B',-1)]:
        name='guide_'+key;b=data.body(name);roof=model.geom(name+'_roof');floor=model.geom(name+'_foot');back=model.geom(name+'_back')
        ys=sorted([back.pos[1]+opening*back.size[1],roof.pos[1]+opening*roof.size[1]])
        zs=[floor.pos[2]+floor.size[2],roof.pos[2]-roof.size[2]]
        guides[key]=channel_entry((points-b.xpos)@b.xmat.reshape(3,3),radius,ys,zs,spec)
    socket=data.body('socket');plug=data.body('plug');R=socket.xmat.reshape(3,3);relative=(plug.xpos-socket.xpos)@R
    rotation=R.T@plug.xmat.reshape(3,3);angle=float(np.arccos(np.clip((np.trace(rotation)-1)/2,-1,1)))
    pose_conditions=[abs(relative[0])<=spec.plug_axial_tolerance_m,np.linalg.norm(relative[1:])<=spec.plug_transverse_tolerance_m,angle<=spec.plug_angle_tolerance_rad]
    inserted=bool(all(pose_conditions));collar=float(data.joint('collar_turn').qpos[0]);engagement=[]
    for sign in [-1,1]:
        lug=box_corners_in_socket(model,data,'collar_lug_'+str(sign));ear=box_corners_in_socket(model,data,'bayonet_ear_'+str(sign))
        area=projected_overlap_area(lug[:,1:],ear.min(axis=0)[1:],ear.max(axis=0)[1:])
        engagement.append(bool(lug[:,0].min()>=ear[:,0].max()-.0005 and area>=1e-6))
    ring_angle=spec.collar_min_rad<=collar<=spec.collar_max_rad
    locked=bool(inserted and ring_angle and all(engagement))
    goals=dict(guide_A=guides['A']['passed'],guide_B=guides['B']['passed'],plug_inserted=inserted,locked=locked)
    reasons={f'guide_{k}':[] if g['passed'] else [g['reason']] for k,g in guides.items()}
    reasons['plug_inserted']=[name for name,passed in zip(['axial_fit','transverse_fit','orientation_fit'],pose_conditions) if not passed]
    reasons['locked']=([] if inserted else ['plug_not_seated'])+([] if ring_angle else ['collar_angle'])+([] if all(engagement) else ['lug_retention'])
    return dict(time_s=float(data.time),goals=goals,reasons=reasons,guides=guides,success=all(goals.values()))
