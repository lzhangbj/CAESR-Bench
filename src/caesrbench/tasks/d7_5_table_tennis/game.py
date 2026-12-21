"""Ordered full-ball crossings; contact events are private diagnostics, never prerequisites."""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks

from caesrbench.tasks.c3_common.scoring_math import efficiency_fraction

from dataclasses import dataclass, field
import math
import numpy as np
from .scene import HOLES, HOLE_RADIUS, WALL_X, WALL_THICKNESS, aperture_angles

SCORING_ID = "d75-outcome-r600-20261101"
REFERENCE_TICKS = reference_ticks('D7.5')
SUBGOAL_WEIGHTS = {f"hole_{i}": 20. for i in (1, 2, 3)}
RADIUS = .02


def aperture_planes(index):
    _, yc, zc = HOLES[index]
    angles=aperture_angles(index)
    vertices=HOLE_RADIUS*np.array([(math.cos(a),math.sin(a)) for a in angles])
    edges=np.roll(vertices,-1,axis=0)-vertices
    normals=np.column_stack([edges[:,1],-edges[:,0]])
    normals/=np.linalg.norm(normals,axis=1)[:,None]
    return np.array([yc,zc]),normals,np.sum(normals*vertices,axis=1)


def clear_segment(a,b,index):
    """Exact planar segment sweep against convex polygon extruded through slab.

    Sphere cross-section shrinks at front/back, rather than treating a sphere as
    a cylinder. Maxima of linear + circular-cap terms are checked analytically.
    """
    center,normals,offset=aperture_planes(index)
    a,b=np.asarray(a),np.asarray(b);delta=b-a
    cuts=[0.,1.]
    if abs(delta[0])>1e-14:
        cuts += [(x-a[0])/delta[0] for x in [WALL_X-RADIUS,WALL_X,WALL_X+WALL_THICKNESS,WALL_X+WALL_THICKNESS+RADIUS] if 0<(x-a[0])/delta[0]<1]
    cuts=sorted(cuts)
    for lo,hi in zip(cuts,cuts[1:]):
        mid=a[0]+delta[0]*(lo+hi)/2
        if mid<WALL_X-RADIUS or mid>WALL_X+WALL_THICKNESS+RADIUS:continue
        face=WALL_X if mid<WALL_X else WALL_X+WALL_THICKNESS if mid>WALL_X+WALL_THICKNESS else None
        for n,h in zip(normals,offset):
            ts=[lo,hi];slope=float(n@delta[1:])
            if face is not None and abs(delta[0])>1e-14:
                # derivative slope - u*dx/sqrt(r²-u²) = 0
                ratio=slope/delta[0];u=RADIUS*ratio/math.sqrt(1+ratio*ratio)
                t=(face+u-a[0])/delta[0]
                if lo<t<hi:ts.append(t)
            for t in ts:
                p=a+delta*t
                dist=0. if face is None else abs(p[0]-face)
                cross=math.sqrt(max(0.,RADIUS*RADIUS-dist*dist))
                if n@(p[1:]-center)+cross>h+1e-7:return False
    return True


@dataclass
class Judge:
    hits: int = 0
    grasp_checkpoint: bool = False
    strike_checkpoint: bool = False
    generation: int = 0
    grasp_time: float = 0.
    separation_time: float = 0.
    grasped: bool = False
    released: bool = False
    paddle_pending: bool = False
    struck: bool = False
    credited: bool = False
    crossing: bool = False
    events: list = field(default_factory=list)

    def refresh(self,time):
        self.generation+=1
        for key in ('grasped','released','paddle_pending','struck','credited','crossing'):setattr(self,key,False)
        self.grasp_time=self.separation_time=0.
        self.events.append({'event':'refresh','time':time,'generation':self.generation})

    def update(self,a,b,*,dt,fingers,paddle,other_robot,off_cradle,time):
        if self.hits==3:return
        bilateral=all(fingers)
        self.grasp_time=self.grasp_time+dt if bilateral and off_cradle else 0.
        if not self.grasped and self.grasp_time>=.01-1e-9:
            self.grasp_checkpoint=True
            self.grasped=True;self.events.append({'event':'grasp_lift','time':time,'generation':self.generation})
        if any(fingers):
            self.separation_time=0.;self.released=False
        else:
            self.separation_time+=dt
            if self.grasped and self.separation_time>=.004-1e-9:self.released=True
        if any(fingers) or other_robot:
            self.struck=False;self.paddle_pending=False
        elif paddle and self.released:
            self.paddle_pending=True;self.struck=False
        elif self.paddle_pending:
            self.strike_checkpoint=True
            self.struck=True;self.paddle_pending=False
            self.events.append({'event':'paddle_release','time':time,'generation':self.generation})
        if self.credited:return
        if a[0]<=WALL_X-RADIUS and b[0]>WALL_X-RADIUS:self.crossing=True
        if self.crossing:
            if not clear_segment(a,b,self.hits) or b[0]<WALL_X-RADIUS:self.crossing=False
            elif b[0]>=WALL_X+WALL_THICKNESS+RADIUS:
                self.hits+=1;self.credited=True;self.crossing=False
                self.events.append({'event':'hit','time':time,'generation':self.generation,'target':self.hits})

    def subgoals(self):
        credits = {f'hole_{i}': self.hits >= i for i in (1, 2, 3)}
        return {name: {'weight': weight, 'credit': float(credits[name])}
                for name, weight in SUBGOAL_WEIGHTS.items()}

    @property
    def score(self):
        return sum(g['weight'] * g['credit'] for g in self.subgoals().values())

    def result(self, ticks):
        success = self.hits == 3
        efficiency = 40. * efficiency_fraction(success,ticks,REFERENCE_TICKS)
        return dict(score=self.score + efficiency, success=success,
                    completion_score=self.score, success_score=0., efficiency_score=efficiency,
                    progress=self.hits / 3, subgoals=self.subgoals(), scoring_id=SCORING_ID,
                    reference_ticks=REFERENCE_TICKS, exponent_k=1., control_ticks=ticks)

    def public(self):
        # Only the next required target is unconditional public task information.
        return {'current_target': self.hits + 1 if self.hits < 3 else None}
