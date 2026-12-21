"""D7.3 v4: permanent checkpoints, current-state final hold, no task penalties."""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks

from caesrbench.tasks.c3_common.scoring_math import efficiency_fraction

from dataclasses import dataclass
import math
import mujoco
import numpy as np
from caesrbench.tasks.c3_common.subgoal_scoring import SubGoal
from .scene import TruckWorld, CONTROL_DT, BODY_NAMES
from .yard import BAY_BOUNDS, LANE_BOUNDS, TARGET_XY, TARGET_TOLERANCE, YAW_TOLERANCE

PROFILE = 'd73-bdouble-checkpoints-online-dev-v4'
SCORING_ID = 'd73-permanent-60-eff40-r800-20261101'
SUBGOALS = (
    SubGoal('rear_half_in_bay',10,description='At least 50% of the rear envelope projected area lies in the bay'),
    SubGoal('rear_in_bay',15,description='Rear full projected envelope inside the bay'),
    SubGoal('rear_aligned',15,description='Rear hitch at (10.4,0) within (0.30,0.20) m and yaw within 2 degrees; independent of bay containment'),
    SubGoal('trailers_in_lane',10,description='Both trailer full projected envelopes inside the lane; independent of bay containment'),
    SubGoal('settled',10,description='Current full docking, alignment, both trailers in lane and no rollover; all bodies still for one second'),
)

@dataclass(frozen=True)
class Contract:
    scoring_id: str = SCORING_ID
    subgoals: tuple = SUBGOALS
    reference_ticks: int = 800
    control_dt_s: float = CONTROL_DT
    window_samples: int = 11

    def metadata(self):
        return dict(id=self.scoring_id, formula='C + 40*G*min(1,800/max(N,1)); C=sum(points_j*h_j)',
                    reference_ticks=reference_ticks('D7.3'), completion_max=60, efficiency_max=40, success_bonus=0,
                    control_dt_s=CONTROL_DT, final_hold_seconds=1., final_hold_boundary_samples=11,
                    subgoals=[dict(name=s.name,weight=s.weight,points=s.weight,fraction=False,description=s.description) for s in SUBGOALS],
                    intermediate_hold_seconds=0, credit='Permanent once earned at a complete action boundary; no repeat rewards',
                    collision_penalty_max=0, collision_terminates_execution=False,
                    out_of_bounds_terminates_execution=False, rollover_terminates_execution=False,
                    success_terminates_execution=True, partial_max=50,
                    reference_status='Agreed efficiency scale, not an action limit or optimality claim')

def contract(): return Contract()

def footprint(world,name):
    b=world.bids[name]
    lo,hi,low_z,high_z={'tractor':(-1.6,4.25,-.5,3.05),'lead':(-8.8,1.,-.32,2.75),'rear':(-11.2,1.,-.07,2.75)}[name]
    local=np.array([[x,y,z] for x in (lo,hi) for y in (-1.25,1.25) for z in (low_z,high_z)])
    return (local @ world.data.xmat[b].reshape(3,3).T + world.data.xpos[b])[:,:2]

def inside(points,region):
    x0,x1,y0,y1=region
    return bool(np.all((points[:,0]>=x0)&(points[:,0]<=x1)&(points[:,1]>=y0)&(points[:,1]<=y1)))

def convex_hull(points):
    points=sorted(set(map(tuple,points)))
    if len(points)<3:return np.array(points,dtype=float).reshape(-1,2)
    def cross(o,a,b):return (a[0]-o[0])*(b[1]-o[1])-(a[1]-o[1])*(b[0]-o[0])
    result=[]
    for rows in (points,points[::-1]):
        chain=[]
        for p in rows:
            while len(chain)>=2 and cross(chain[-2],chain[-1],p)<=0:chain.pop()
            chain.append(p)
        result.extend(chain[:-1])
    return np.array(result,dtype=float)

def polygon_area(points):
    if len(points)<3:return 0.
    # Translate before shoelace: keep precision when exploring far from the yard.
    p=np.asarray(points)-points[0]
    return float(abs(np.dot(p[:,0],np.roll(p[:,1],-1))-np.dot(p[:,1],np.roll(p[:,0],-1)))/2)

def overlap_fraction(points,region):
    p=convex_hull(points);den=polygon_area(p)
    if den<=1e-12:return 0.
    for axis,bound,sign in ((0,region[0],1),(0,region[1],-1),(1,region[2],1),(1,region[3],-1)):
        if not len(p):return 0.
        clipped=[]
        for a,b in zip(p,np.roll(p,-1,axis=0)):
            ia=sign*(a[axis]-bound)>=0;ib=sign*(b[axis]-bound)>=0
            if ia:clipped.append(a)
            if ia!=ib:clipped.append(a+(b-a)*(bound-a[axis])/(b[axis]-a[axis]))
        p=np.array(clipped,dtype=float).reshape(-1,2)
    return min(1.,max(0.,polygon_area(p)/den))

class D73Task:
    def __init__(self,spec=None):
        self.world=TruckWorld(spec);self.contract=contract();self.reset()

    def reset(self):
        self.world.reset();self.actions=[];self.committed_tick=0
        self.credits={s.name:False for s in SUBGOALS};self.earned_ticks={s.name:None for s in SUBGOALS}
        self.hold_start=None;self.failed=False;self.closed=False;self.samples=[self.sample()]

    @property
    def ticks(self):return self.committed_tick
    @property
    def terminated(self):return self.failed or self.closed

    def sample(self):
        w=self.world;rear=w.pose('rear');points=footprint(w,'rear')
        rest=True;velocities={}
        for n in BODY_NAMES:
            v=np.zeros(6)
            mujoco.mj_objectVelocity(w.model,w.data,mujoco.mjtObj.mjOBJ_BODY,w.bids[n],v,0)
            velocities[n]=v.tolist();rest &= np.linalg.norm(v[3:])<=.03 and np.linalg.norm(v[:3])<=.01
        roll=any(w.data.xmat[w.bids[n]].reshape(3,3)[2,2]<math.cos(math.radians(60)) for n in BODY_NAMES)
        predicates=dict(rear_half_in_bay=overlap_fraction(points,BAY_BOUNDS)>=.5,
            rear_in_bay=inside(points,BAY_BOUNDS),
            rear_aligned=bool(abs(rear[0]-TARGET_XY[0])<=TARGET_TOLERANCE[0] and abs(rear[1]-TARGET_XY[1])<=TARGET_TOLERANCE[1] and abs(rear[2])<=YAW_TOLERANCE),
            trailers_in_lane=all(inside(footprint(w,n),LANE_BOUNDS) for n in ('lead','rear')))
        predicates['settled']=bool(predicates['rear_in_bay'] and predicates['rear_aligned'] and predicates['trailers_in_lane'] and rest and not roll)
        return dict(tick=w.tick,**predicates,poses={n:w.pose(n).tolist() for n in BODY_NAMES},velocities=velocities,rollover=bool(roll))

    def _commit(self,sample):
        tick=sample['tick']
        if tick!=self.committed_tick+1:raise RuntimeError('Nonconsecutive action commit')
        for s in SUBGOALS[:-1]:
            if sample[s.name] and not self.credits[s.name]:
                self.credits[s.name]=True;self.earned_ticks[s.name]=tick
        if sample['settled']:
            if self.hold_start is None:self.hold_start=tick
            if tick-self.hold_start>=10 and not self.credits['settled']:
                self.credits['settled']=True;self.earned_ticks['settled']=tick
        else:self.hold_start=None
        self.committed_tick=tick;self.samples.append(sample)

    def step(self,action):
        if self.failed or self.closed or self.credits['settled']:raise RuntimeError('Episode cannot advance')
        try:
            row=[float(x) for x in action];self.world.step(row);sample=self.sample()
            self._commit(sample);self.actions.append(row)
        except Exception:
            self.failed=True
            raise

    def score(self):
        completion=sum(s.weight for s in SUBGOALS if self.credits[s.name])
        success=bool(self.credits['settled'] and not self.failed)
        efficiency=efficiency_fraction(success,self.ticks,reference_ticks('D7.3'))
        return dict(score=completion+40*efficiency if not self.failed else None,
            completion_score=completion if not self.failed else None,success_score=0,
            efficiency_score=40*efficiency if not self.failed else None,success=success,
            progress=completion/60,efficiency=efficiency,control_ticks=self.ticks,
            subgoals={s.name:dict(weight=s.weight,credit=float(self.credits[s.name]),earned_tick=self.earned_ticks[s.name]) for s in SUBGOALS},
            scoring_id=SCORING_ID,reference_ticks=reference_ticks('D7.3'),valid=not self.failed)
