"""Internal continuous-episode core; process isolation/gateway is a later layer.

No reset endpoint. Render callback returns only head RGB; scorer and physics are
maintainer-private. This class must never be handed to an untrusted agent.
"""
import copy
import numpy as np
import mujoco as mj
from scipy.spatial import ConvexHull

from .actuation import ActuationWorld
from .candidate import mesh_vertices
from .observations import ContactPatch, Proprioception
from .evaluation import StandingSample
from .evaluation import GetupCheckpoints


def candidate_patches(model, data, hand_surface="wrist_shell"):
    """Declared ideal tactile patches, not a claim of stock hardware sensors."""
    meshes = mesh_vertices(model, data)
    patches = []
    for side in ('left', 'right'):
        for segment, name in (('ankle_roll', 'sole'), ('wrist_yaw', hand_surface)):
            body = model.body(f'{side}_{segment}_link').id
            points = np.concatenate([v for g,v in meshes.items() if model.geom_bodyid[g] == body and (name != 'palm' or model.mesh(model.geom_dataid[g]).name == side+'_hand_palm_link')])
            local = (points-data.xpos[body]) @ data.xmat[body].reshape(3,3)
            lo,hi = local.min(0)-.001,local.max(0)+.001
            if name == 'sole': hi[2] = lo[2]+.005
            patches.append(ContactPatch(f'{side}_{name}',model.body(body).name,tuple(lo),tuple(hi)))
    return patches


class GetupSession:
    def __init__(self, model, data, servo, *, reference_height, max_ticks=None, render_rgb=None, pelvis_body="pelvis_link", torso_body="waist_yaw_link", hand_surface="wrist_shell"):
        if max_ticks is not None and (not isinstance(max_ticks,int) or max_ticks<1): raise ValueError('Positive tick budget required')
        self._world = ActuationWorld(model,data,servo)
        self._patches = candidate_patches(model,data,hand_surface)
        self._pelvis_body,self._torso_body=pelvis_body,torso_body
        self._reader = Proprioception(model,servo,self._patches)
        feet={model.body(side+'_ankle_roll_link').id for side in ('left','right')}
        self._clearance_vertices={}
        for g in np.flatnonzero(model.geom_type==mj.mjtGeom.mjGEOM_MESH):
            if model.geom_bodyid[g] in feet or model.geom_group[g]!=2:continue
            mid=model.geom_dataid[g];start=model.mesh_vertadr[mid]
            vertices=model.mesh_vert[start:start+model.mesh_vertnum[mid]].copy()
            # A linear height minimum is attained at a convex-hull vertex:
            # exact extrema of the rendered mesh, without transforming every vertex.
            self._clearance_vertices[int(g)]=vertices[ConvexHull(vertices).vertices]
        self._window = GetupCheckpoints(mass=float(model.body_mass.sum()),reference_height=reference_height,physics_dt=model.opt.timestep)
        self._max_ticks,self._render = max_ticks,render_rgb
        self._closed=False;self._rgb=None;self._rgb_time=None;self._result=None
        self._image_state=None
        self._origin=float(data.time)
        self._refresh_image()

    def _refresh_image(self):
        d=self._world.data
        if self._render is not None and (self._rgb_time is None or d.time-self._rgb_time>=.1-1e-9):
            # Preserve the actual sampled state, including derived camera/body
            # transforms. Later physics steps must not move this pending frame.
            self._image_state=copy.copy(d)
            self._rgb=None;self._rgb_time=float(d.time)

    def observe(self, *, include_rgb=True):
        if include_rgb and self._image_state is not None and self._rgb is None:
            rgb=np.asarray(self._render(self._image_state))
            if rgb.dtype!=np.uint8 or rgb.shape!=(480,640,3):raise ValueError('Expected head RGB 640x480 uint8')
            self._rgb=rgb.copy()
        obs=self._reader.read(self._world.data,self._world.ticks)
        obs['episode_time_s']=float(self._world.data.time-self._origin)
        obs['remaining_ticks']=None if self._max_ticks is None else max(0,self._max_ticks-self._world.ticks)
        obs['closed']=self._closed
        obs['rgb']=None if self._rgb_time is None else dict(pixels=self._rgb.copy() if include_rgb else None,simulation_time_s=self._rgb_time,age_s=float(self._world.data.time-self._rgb_time))
        return obs

    def _measure(self):
        m,d,s=self._world.model,self._world.data,self._world.servo
        ground=m.geom('ground').id
        feet=[m.body(side+'_ankle_roll_link').id for side in ('left','right')]
        foot_load=[0.,0.];nonsole_force=0.;floor_load=0.
        for i,c in enumerate(d.contact):
            # Every fixed environment contact is checked. Only floor/sole
            # support is permitted in the final standing window.
            fixed=[g for g in c.geom if m.geom_bodyid[g]==0]
            if not fixed:continue
            surface=int(fixed[0])
            other=c.geom2 if c.geom1==surface else c.geom1
            body=m.geom_bodyid[other]
            wrench=np.zeros(6);mj.mj_contactForce(m,d,i,wrench)
            force=c.frame.reshape(3,3).T@wrench[:3]
            if c.geom1==other:force=-force
            if surface==ground:floor_load+=max(0.,float(force[2]))
            patch=next((p for p in self._patches if p.body_name==m.body(body).name and p.name.endswith('_sole')),None)
            local=d.xmat[body].reshape(3,3).T@(c.pos-d.xpos[body])
            sole=surface==ground and patch is not None and np.all(local>=patch.lower) and np.all(local<=patch.upper)
            if sole:foot_load[feet.index(body)]+=max(0.,float(force[2]))
            else:nonsole_force+=float(np.linalg.norm(force))
        clearance=min(float((v@d.geom_xmat[g].reshape(3,3)[2]+d.geom_xpos[g,2]).min()) for g,v in self._clearance_vertices.items())
        pelvis=m.body(self._pelvis_body).id;torso=m.body(self._torso_body).id
        standing=StandingSample(float(d.xpos[pelvis,2]),float(d.xmat[pelvis,8]),float(d.xmat[torso,8]),tuple(foot_load),clearance,nonsole_force,float(np.linalg.norm(d.qvel[:3])),float(np.linalg.norm(d.qvel[3:6])),float(np.max(np.abs(d.qvel[s.vadr]))))
        from dataclasses import replace
        return replace(standing,floor_load=floor_load)

    def _sample(self):
        self._window.add(self._measure())

    def action(self, targets, *, include_rgb=True):
        if self._closed:raise RuntimeError('Episode is closed')
        targets=self._world.servo.validate(targets)
        before=copy.deepcopy(self._window)
        try:
            self._world.step(targets,sample=self._sample)
        except Exception:
            self._window=before
            self._world.failed=True
            self._closed=True
            raise
        self._window.commit()
        self._refresh_image()
        if self._max_ticks is not None and self._world.ticks>=self._max_ticks:self.finish()
        return self.observe(include_rgb=include_rgb)

    def finish(self):
        if self._result is None:
            self._closed=True
            self._result=self._window.terminal()
        # Private evaluator result; public gateway should only acknowledge closure.
        return copy.deepcopy(self._result)
