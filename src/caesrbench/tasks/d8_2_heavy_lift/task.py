from caesrbench.tasks.c3_common.scoring_math import efficiency_fraction
"""Historical milestones and recoverable feedback; unchanged v3 mechanics."""

from collections import deque

from copy import deepcopy

import math

import mujoco as mj

import numpy as np

from .scene import LiftWorld, SceneSpec, CONTROL_DT

from .balance import LiftBalance,own_state

from .contract import RULES as R,STAGES,PLACE_CHECKS,STABLE_CHECKS,SCORING_ID,metadata

STATE = mj.mjtState.mjSTATE_INTEGRATION

def capture(model,data):
    state=np.empty(mj.mj_stateSize(model,STATE));mj.mj_getState(model,data,state,STATE);return state

def restore_data(model,data,state):
    mj.mj_resetData(model,data);mj.mj_setState(model,data,state,STATE)
    # mj_forward updates derived data and solver fields. Restore integration data
    # once more so continuation uses the exact saved warm start, not its recomputation.
    mj.mj_forward(model,data);mj.mj_setState(model,data,state,STATE)

class Contract:
    window_samples=R.window_samples
    def metadata(self):return metadata()

class D82Task:
    def __init__(self,spec=None):
     self.spec=spec or SceneSpec(physics_dt=.001,shelf_top=1.,shelf_front=.4,platform_near_edge=.215,
                                solver_cone='elliptic',solver_impratio=10,instrumented=True)
     self.world=LiftWorld(self.spec);self.contract=Contract();self.reset()

    def reset(self):
        w=self.world;w.reset();self.balance=LiftBalance();self.actions=[];self.terminated=False
        self.feet0=w.data.site_xpos[w.feet].copy();self.violations=set();self.violation_first_s={}
        self.foot_times=np.zeros(2);self.lift_s=0.;self.handless_s=0.
        self.earned={k:False for k in STAGES};self.earned_at={k:None for k in STAGES}
        self.placed_count=0;self.stable_count=0
        self.load=w.model.geom('load_surface').id;self.body=w.model.body('load_box').id
        self.hand_geoms=[g for g in range(w.model.ngeom) if w.model.geom_contype[g] and any(x in w.model.body(int(w.model.geom_bodyid[g])).name for x in ('hand_','wrist_'))]
        self.samples=deque(maxlen=1);self.samples.append(self.sample())

    def contact_state(self):
     w=self.world;m,d=w.model,w.data;hands=set();world_load=set();shelf_force=0.;brace=0.
     for i,c in enumerate(d.contact):
      if c.dist>0:continue
      gs=[int(g) for g in c.geom];bs=[int(m.geom_bodyid[g]) for g in gs];f=np.zeros(6);mj.mj_contactForce(m,d,i,f)
      if self.load in gs:
       other=1 if gs[0]==self.load else 0;name=m.body(bs[other]).name
       if bs[other]==0:
        geom=m.geom(gs[other]).name;world_load.add(geom)
        if geom=='shelf_deck':
         force=c.frame.reshape(3,3).T@f[:3]
         shelf_force+=float(force[2] if gs[1]==self.load else -force[2])
       for side in ('left','right'):
        if name.startswith(side+'_') and ('hand_' in name or 'wrist_' in name):hands.add(side)
      elif 0 in bs:
       other=1 if bs[0]==0 else 0;world_geom=gs[1-other]
       if m.geom(world_geom).name!='ground' or 'ankle_roll' not in m.body(bs[other]).name:brace+=max(0.,f[0])
     return hands,world_load,shelf_force,brace

    def bounds(self):
     w=self.world;extent=abs(w.data.xmat[self.body].reshape(3,3))@w.model.geom_size[self.load]
     return w.data.xpos[self.body]-extent,w.data.xpos[self.body]+extent

    def monitor(self,w):
        dt=float(w.model.opt.timestep);hands,support,_,_=self.contact_state();lo,_=self.bounds()
        moved=np.linalg.norm(w.data.site_xpos[w.feet,:2]-self.feet0[:,:2],axis=1)>R.foot_distance_m
        raised=(w.data.site_xpos[w.feet,2]-self.feet0[:,2])>R.foot_distance_m
        self.foot_times=np.where(moved|raised,self.foot_times+dt,0.)
        for side,seconds in zip(('left','right'),self.foot_times):
            if seconds+1e-12>=R.foot_duration_s:self.violate(side+'_foot_out_of_bounds')
        if w.data.qpos[2]<R.fallen_height_m:self.violate('fallen');self.terminated='fallen'
        p=w.data.xpos[self.body];speed=np.linalg.norm(w.data.qvel[-6:-3])
        qualifies=(len(hands)==2 and not support and lo[2]>self.spec.platform_top+R.lift_clearance_m and
                   R.carry_x_min<p[0]<R.carry_x_max and abs(p[1])<R.carry_y_abs_max and speed<R.carry_speed_m_s)
        if qualifies and not self.violations:
            self.lift_s+=dt
            if self.lift_s+1e-12>=R.lift_seconds:self._earn('lifted')
        self.handless_s=self.handless_s+dt if not hands and not support and lo[2]>self.spec.platform_top+R.lift_clearance_m else 0.

    def violate(self, reason):
     self.violations.add(reason)
     self.violation_first_s.setdefault(reason,float(self.world.data.time))

    def sample(self):
        w=self.world;m,d=w.model,w.data;hands,support,force,_=self.contact_state();lo,hi=self.bounds()
        rot=d.xmat[self.body].reshape(3,3);q=d.qpos[3:7];up=1-2*(q[1]**2+q[2]**2)
        gap=min(mj.mj_geomDistance(m,d,self.load,g,.03,None) for g in self.hand_geoms)
        speed=float(np.linalg.norm(d.qvel[-6:-3]));spin=float(np.linalg.norm(d.qvel[-3:]))
        checks=dict(inside_target=bool(lo[0]>=R.target_x_min and hi[0]<=R.target_x_max and lo[1]>=-R.target_y_abs_max and hi[1]<=R.target_y_abs_max),
            box_height_ok=bool(abs(lo[2]-self.spec.shelf_top)<R.box_height_error_m),box_level=bool(rot[2,2]>=math.cos(R.box_tilt_rad)),
            shelf_support_ok=bool('shelf_deck' in support and force>=round(R.shelf_weight_fraction*self.spec.box_mass*9.81,12)),
            box_linear_speed_ok=speed<R.box_speed_m_s,box_angular_speed_ok=spin<R.box_spin_rad_s,
            hands_clear=bool(not hands and gap>=R.hand_gap_m),robot_upright=bool(up>=math.cos(R.pelvis_tilt_rad)),
            robot_linear_speed_ok=bool(np.linalg.norm(d.qvel[:3])<R.base_speed_m_s),robot_angular_speed_ok=bool(np.linalg.norm(d.qvel[3:6])<R.base_spin_rad_s))
        p=d.xpos[self.body]
        lift_checks=dict(both_hands_contact=len(hands)==2,clearance_met=bool(lo[2]>self.spec.platform_top+R.lift_clearance_m),
            no_fixture_contact=not support,inside_carry_region=bool(R.carry_x_min<p[0]<R.carry_x_max and abs(p[1])<R.carry_y_abs_max),carry_speed_ok=speed<R.carry_speed_m_s)
        return dict(tick=w.ticks,checks=checks,lift_checks=lift_checks,box_min=lo.tolist(),box_max=hi.tolist(),box_speed=speed,shelf_force_N=force)

    def terminal_diagnostics(self):return self.score()

    def step(self,*,height=.79,lean=(0,0),shift=(0,0),upper=None):
        if self.terminated:raise RuntimeError('Stopped branch: rewind or reset required')
        targets=self.balance.targets(own_state(self.world),height=height,lean=lean,shift=shift,upper=upper)
        self.world.step(targets,on_substep=self.monitor)
        sample=self.sample();self.samples.append(sample);self._update_milestones(sample);return sample

    @property
    def ticks(self):return self.world.ticks

    def score(self):
        eligible=not self.violations;success=bool(all(self.earned.values()) and eligible and self.stable_count>=R.window_samples)
        p=sum(self.earned.values())/3;eff=efficiency_fraction(success,self.ticks,R.reference_ticks)
        c=self.samples[-1]['checks'];lift=self.samples[-1]['lift_checks']
        reasons={'lifted':([] if self.earned['lifted'] else [k for k,v in lift.items() if not v]+(['lift_duration'] if self.lift_s+1e-12<R.lift_seconds else [])),
            'placed':([k for k in PLACE_CHECKS if not c[k]]+([] if self.earned['lifted'] else ['requires_lifted'])+(['placement_window'] if self.placed_count<R.window_samples else [])),
            'released_stable':([k for k in STABLE_CHECKS if not c[k]]+([] if self.earned['placed'] else ['requires_placed'])+(['stable_window'] if self.stable_count<R.window_samples else []))}
        if not eligible:
            for values in reasons.values():values.append('branch_ineligible')
        def window(n):return dict(consecutive_samples=n,required_samples=R.window_samples,held_seconds=max(0,n-1)*R.control_dt_s,remaining_hold_seconds=max(0,1-max(0,n-1)*R.control_dt_s))
        return dict(score=60*p+40*eff,completion_score=60*p,success_score=0.,efficiency_score=40*eff,progress=p,success=success,final_success=success,
            efficiency=eff,valid=True,control_ticks=self.ticks,scoring_id=SCORING_ID,reference_ticks=R.reference_ticks,exponent_k=1.,
            subgoals={k:dict(weight=1,credit=float(self.earned[k]),points=20*int(self.earned[k]),achieved_time_s=self.earned_at[k]) for k in STAGES},
            stage_credits=dict(self.earned),current_predicates=dict(c),lift_checks=dict(lift),qualified_lift_seconds=self.lift_s,
            placement_window=window(self.placed_count),stable_window=window(self.stable_count),current_all_conditions=bool(all(c.values())),
            reasons=reasons,success_eligible=eligible,violations=[dict(reason=k,first_time_s=self.violation_first_s[k]) for k in sorted(self.violations)],
            execution_stopped=bool(self.terminated),can_continue=not bool(self.terminated),termination_reason=self.terminated or None,
            recoverable_airborne_release=bool(self.handless_s>.15))

    def _earn(self,name):
        if not self.earned[name]:self.earned[name]=True;self.earned_at[name]=float(self.world.data.time)

    def _update_milestones(self,sample):
        eligible=not self.violations and self.earned['lifted']
        placed=eligible and all(sample['checks'][k] for k in PLACE_CHECKS)
        stable=placed and all(sample['checks'][k] for k in STABLE_CHECKS)
        self.placed_count=min(R.window_samples,self.placed_count+1) if placed else 0
        self.stable_count=min(R.window_samples,self.stable_count+1) if stable else 0
        if self.placed_count>=R.window_samples:self._earn('placed')
        if self.earned['placed'] and self.stable_count>=R.window_samples:self._earn('released_stable')

    def snapshot(self):
        return dict(physics=capture(self.world.model,self.world.data),target=self.world.target.copy(),ticks=self.ticks,
            balance_ref=capture(self.balance.model,self.balance.ref),balance={k:deepcopy(v) for k,v in vars(self.balance).items() if k not in ('model','ref')},
            task={k:deepcopy(getattr(self,k)) for k in ('feet0','violations','violation_first_s','foot_times','lift_s','handless_s','earned','earned_at','placed_count','stable_count','terminated','samples')})

    def restore(self,s):
        restore_data(self.world.model,self.world.data,s['physics']);self.world.target=s['target'].copy();self.world.ticks=s['ticks']
        restore_data(self.balance.model,self.balance.ref,s['balance_ref'])
        for k,v in s['balance'].items():setattr(self.balance,k,deepcopy(v))
        for k,v in s['task'].items():setattr(self,k,deepcopy(v))
