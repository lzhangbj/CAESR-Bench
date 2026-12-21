"""Host-side corresponding visual-surface metric; no dynamics solves.

Wheel spin is quotiented out because the frozen wheels are axisymmetric.
The frozen atlas, not a new random sample per submission, defines correspondence.
"""
import json,math
from pathlib import Path
import numpy as np
import mujoco

GROUPS = ('robot_body', 'robot_feet', 'cart_chassis', 'cart_wheels')
CONFIG = dict(version='d54-surface-v1', seed=54022, points_per_geom=128,
              scale_m=.01, scale_grid_m=[.005, .01, .02],
              group_weights={g:.25 for g in GROUPS}, exclude_t0=True,
              wheel_spin='excluded_axisymmetric_geometry',
              mapping='100 * mean_group(exp(-group_rms_m / scale_m))')

from .validation import validate

def sample_geom(m,g,rng,n):
    typ=int(m.geom_type[g]);size=m.geom_size[g]
    if typ==int(mujoco.mjtGeom.mjGEOM_MESH):
        mid=m.geom_dataid[g];va=m.mesh_vertadr[mid];fa=m.mesh_faceadr[mid]
        vertices=m.mesh_vert[va:va+m.mesh_vertnum[mid]]
        tri=vertices[m.mesh_face[fa:fa+m.mesh_facenum[mid]]]
        areas=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)/2
        area=float(areas.sum());t=tri[rng.choice(len(tri),n,p=areas/area)]
        uv=rng.random((n,2));s=np.sqrt(uv[:,0]);p=(1-s[:,None])*t[:,0]+(s*(1-uv[:,1]))[:,None]*t[:,1]+(s*uv[:,1])[:,None]*t[:,2]
    elif typ==int(mujoco.mjtGeom.mjGEOM_BOX):
        face_area=np.array([size[1]*size[2],size[0]*size[2],size[0]*size[1]])
        axes=rng.choice(3,n,p=face_area/face_area.sum());p=rng.uniform(-1,1,(n,3))*size
        p[np.arange(n),axes]=rng.choice([-1,1],n)*size[axes];area=float(8*face_area.sum())
    elif typ==int(mujoco.mjtGeom.mjGEOM_ELLIPSOID):
        # Uniform sphere directions mapped to ellipsoid, with area Jacobian weights.
        v=rng.normal(size=(n,3));v/=np.linalg.norm(v,axis=1)[:,None];p=v*size
        jac=np.prod(size)*np.linalg.norm(v/size,axis=1)
        return p,4*np.pi*jac/n
    else: raise ValueError(f'unsupported visual geometry {typ}')
    return p,np.full(n,area/n)

def make_atlas(m,config=CONFIG):
    rng=np.random.default_rng(config['seed']);points=[];weights=[];gids=[];groups=[];parts=[]
    cart=m.body('cart').id
    for g in range(m.ngeom):
        b=int(m.geom_bodyid[g]);name=m.body(b).name
        if b==0: continue
        mesh=m.geom_dataid[g] if m.geom_type[g]==mujoco.mjtGeom.mjGEOM_MESH else -1
        foot=mesh>=0 and m.mesh(mesh).name=='foot'
        if b<cart and m.geom_group[g]!=2 and m.geom(g).name!='tow_arm': continue
        group='robot_feet' if foot else ('robot_body' if b<cart else ('cart_chassis' if b==cart else 'cart_wheels'))
        p,w=sample_geom(m,g,rng,config['points_per_geom'])
        points.extend(p);weights.extend(w);gids.extend([g]*len(p));groups.extend([group]*len(p))
        # Each physical link/foot is balanced within its group; its surfaces area-weighted.
        parts.extend([name+('_foot' if foot else '')]*len(p))
    weights=np.array(weights);parts=np.array(parts);groups=np.array(groups)
    for group in GROUPS:
        ps=np.unique(parts[groups==group])
        for part in ps:
            mask=(groups==group)&(parts==part);weights[mask]/=weights[mask].sum()*len(ps)
    return dict(local_points=np.array(points),weights=weights,geom_ids=np.array(gids),groups=groups,parts=parts)

class SurfaceScorer:
    def __init__(self,model_path,atlas,config=CONFIG):
        if config['version'] not in ('d54-surface-v1','c2-observable-v1:D5.4'):raise ValueError('Unknown D5.4 metric')
        scale=config['scale_m'];groups=config['group_weights'];weights=np.asarray(atlas['weights'])
        if not np.isfinite(scale) or scale<=0 or set(groups)!=set(GROUPS):raise ValueError('Invalid surface metric configuration')
        group_weights=np.array([groups[g] for g in GROUPS],dtype=float)
        if not np.isfinite(group_weights).all() or np.any(group_weights<=0) or not math.isclose(float(group_weights.sum()),1,rel_tol=1e-10,abs_tol=1e-12):
            raise ValueError('Invalid surface group weights')
        if weights.ndim!=1 or not np.isfinite(weights).all() or np.any(weights<=0):raise ValueError('Invalid surface atlas weights')
        if set(atlas['groups'])!=set(GROUPS) or any(not math.isclose(float(weights[atlas['groups']==g].sum()),1,rel_tol=1e-10,abs_tol=1e-12) for g in GROUPS):
            raise ValueError('Invalid surface atlas group normalization')
        effective=weights*np.array([groups[g] for g in atlas['groups']])
        if not math.isclose(float(effective.sum()),1,rel_tol=1e-10,abs_tol=1e-12):raise ValueError('Invalid combined surface unit weights')
        self.model=mujoco.MjModel.from_xml_path(str(Path(model_path).resolve()))
        self.data=mujoco.MjData(self.model);self.atlas=atlas;self.config=config
        self.axles=[self.model.jnt_qposadr[self.model.joint(f'axle_{i}').id] for i in range(4)]
    def points(self,output):
        a=validate(output);m,d=self.model,self.data;atlas=self.atlas;out=[]
        for q in a['qpos']:
            d.qpos[:]=q;d.qpos[self.axles]=0
            mujoco.mj_kinematics(m,d)
            g=atlas['geom_ids'];out.append(d.geom_xpos[g]+np.einsum('nij,nj->ni',d.geom_xmat[g].reshape(-1,3,3),atlas['local_points']))
        return np.array(out)
    def compare_points(self,pred,truth,scale=None):
        scale=self.config['scale_m'] if scale is None else scale
        e=np.linalg.norm(pred[1:]-truth[1:],axis=-1);result={}
        for group in GROUPS:
            mask=self.atlas['groups']==group;w=self.atlas['weights'][mask]
            result[group]=dict(rms_m=float(np.sqrt(np.mean(e[:,mask]**2@w))),max_m=float(e[:,mask].max()))
        score=100*sum(self.config['group_weights'][g]*np.exp(-result[g]['rms_m']/scale) for g in GROUPS)
        report=dict(valid=True,score=float(score),groups=result)
        if self.config['version']=='c2-observable-v1:D5.4':
            from caesrbench.tasks.c2_common.metric import summarize
            weights=np.array([self.atlas['weights'][i]*self.config['group_weights'][g] for i,g in enumerate(self.atlas['groups'])])
            errors=np.sqrt(np.mean(e**2,axis=0))
            report.update(summarize(errors,scale,weights=weights))
            report.update(metric_version=self.config['version'],legacy_score=float(score),raw_error_units='m',temporal_operator='future_RMS_per_surface_point')
        return report
    def score(self,output,truth):
        target=self.points(truth) # Invalid host truth is a host error, never a learner failure.
        if not np.isfinite(target).all():raise ValueError('Nonfinite reference surface points')
        try:
            with np.errstate(over='raise',invalid='raise',divide='raise'):
                pred=self.points(output)
                if not np.isfinite(pred).all():raise ValueError('Nonfinite candidate surface points')
                return self.compare_points(pred,target)
        except (ValueError,TypeError,KeyError,FloatingPointError) as e:
            result=dict(valid=False,score=0.,reason=str(e))
            if self.config['version']=='c2-observable-v1:D5.4':result.update(metric_version=self.config['version'],whole_mean=0.,**{f'score_tail_{f}':0. for f in (10,25,50,100)})
            return result
