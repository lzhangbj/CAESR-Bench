"""Private terminal-window evaluation; no prescribed solution sequence."""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks

from collections import deque
import math
import mujoco
import numpy as np

WINDOW_TICKS=51
REFERENCE_TICKS=reference_ticks('D8.4')

def predicates(w):
    m,d=w.m,w.d;bid=m.body('beam').id;weight=m.body_mass[bid]*9.81
    loads={'left':0.,'right':0.,'other':0.};other_contact=0.
    for i,c in enumerate(d.contact):
        gids=list(map(int,c.geom));beam_side=[j for j,g in enumerate(gids) if g>=0 and m.geom_bodyid[g]==bid]
        if not beam_side:continue
        side=beam_side[0];other=gids[1-side];name=m.geom(other).name if other>=0 else 'flex'
        f=np.zeros(6);mujoco.mj_contactForce(m,d,i,f)
        force=c.frame.reshape(3,3).T@f[:3]*(1 if side==1 else -1)
        # Only the upward top-face normal of the declared pad is legal support.
        normal=c.frame.reshape(3,3)[0]*(1 if side==1 else -1)
        key=({'final_left_pad':'left','final_right_pad':'right','final_left_leg':'left','final_right_leg':'right'}.get(name,'other') if normal[2]>.99 and abs(c.pos[2]-1.05)<.01 else 'other')
        loads[key]+=float(force[2])
        if key=='other':other_contact+=float(np.linalg.norm(f[:3]))
    rotation=d.body('beam').xmat.reshape(3,3);pos=d.body('beam').xpos
    vel=d.joint('beam_free').qvel
    quiet=np.linalg.norm(vel[:3])<.02 and np.linalg.norm(vel[3:])<.03
    aligned=rotation[0,0]>math.cos(.10) and rotation[2,2]>math.cos(.03)
    goals=[];reasons={}
    for name,x in [('left',-1.55),('right',1.55)]:
        point=pos+rotation@np.array([x,0.,-.14])
        in_pad=abs(point[0]-x)<=.30 and abs(point[1]-1.7)<=.50 and abs(point[2]-1.05)<=.01
        goals.append(bool(in_pad and aligned and quiet and loads[name]>.30*weight))
        reasons['end_a' if name=='left' else 'end_b']=[code for code,ok in (
            ('bearing_position',in_pad),('beam_alignment',aligned),('beam_quiet',quiet),
            ('end_support_load',loads[name]>.30*weight)) if not ok]
    independent=all(goals) and loads['left']+loads['right']>.95*weight and other_contact<5.
    hook=d.body('hook').xpos
    geometry_clear=detached(w)
    zone_clear=hook[1]<=.95 and hook[2]>=2.1
    clear=independent and zone_clear and geometry_clear
    reasons['independent_support']=[code for code,ok in (
        ('requires_both_ends',all(goals)),('combined_support_load',loads['left']+loads['right']>.95*weight),
        ('other_contact_load',other_contact<5.)) if not ok]
    reasons['clear_hook']=[code for code,ok in (
        ('requires_independent_support',independent),('mechanical_detachment',geometry_clear),
        ('hook_clear_zone',zone_clear)) if not ok]
    return goals+[bool(independent),bool(clear)],{'support_vertical_N':loads,'other_contact_N':other_contact,'quiet':bool(quiet),'aligned':bool(aligned),'reasons':reasons}

def detached(w):
    """Conservative mechanical-clearance test, derived from published geometry.

    Pin's world AABB must be disjoint from the AABB containing all hook/keeper
    collision geometry. This cannot award clearance to an unloaded enclosed pin.
    No tunable displacement threshold is added; touching bounds are not clear.
    """
    m,d=w.m,w.d
    hook=m.body('hook').id
    bodies={hook}
    for b in range(hook+1,m.nbody):
        if int(m.body_parentid[b]) in bodies:bodies.add(b)
    boxes=[];pin=None
    for g in range(m.ngeom):
        name=m.geom(g).name
        if int(m.geom_bodyid[g]) not in bodies and name!='lift_pin':continue
        if not (m.geom_contype[g] or m.geom_conaffinity[g]):continue
        rot=d.geom_xmat[g].reshape(3,3)
        centre=d.geom_xpos[g]+rot@m.geom_aabb[g,:3]
        extent=abs(rot)@m.geom_aabb[g,3:]
        box=(centre-extent,centre+extent)
        if name=='lift_pin':pin=box
        else:boxes.append(box)
    if pin is None or not boxes:raise RuntimeError('Missing declared hook/pin geometry')
    lo=np.min([b[0] for b in boxes],axis=0);hi=np.max([b[1] for b in boxes],axis=0)
    return bool(np.any(pin[1]<lo) or np.any(pin[0]>hi))

class Judge:
    def __init__(self):self.history=deque(maxlen=WINDOW_TICKS)
    def update(self,w):
        p,self.diagnostics=predicates(w);self.history.append(p)
    def result(self,ticks):
        p=np.all(self.history,axis=0).tolist() if len(self.history)==WINDOW_TICKS else [False]*4
        from caesrbench.tasks.c3_common.scoring_math import checkpoint_score as score
        credits=dict(zip(('end_a','end_b','independent_support','clear_hook'),p))
        out=score(credits,{k:15 for k in credits},ticks,REFERENCE_TICKS,all(p),'d84-beam-r1000-20261101')
        current=getattr(self,'diagnostics',{}).get('reasons',{})
        out['reasons']={k:([] if credits[k] else (current.get(k) or ['stable_window'])) for k in credits}
        return out
