"""D8.3 next-version event scoring; 0.1 s quality interval remains a candidate."""
from caesrbench.tasks.c3_common.current_scoring import reference_ticks

import math
import numpy as np
from .flight_dynamics import DT,SUBSTEPS,RATES,PROPS,rotation,wrap
from . import flight_rules
from caesrbench.tasks.c3_common.scoring_math import checkpoint_score as score

TERMINAL={'terrain_airframe_contact','nonwheel_geometry_contact','structure_contact','gear_overload'}
QUALITY={'touchdown_sink','touchdown_yaw','touchdown_lateral_speed','contact_body_lateral_speed',
         'subsequent_contact_sink','subsequent_contact_yaw','subsequent_contact_lateral_speed','gear_overload'}
LOCATION={'touchdown_zone','touchdown_lateral_position'}
QUALITY_CONFIRMATION_SECONDS=.1  # Candidate: full reference validation is deferred.
STOP_SECONDS=2.

def validate_state(s,weight_n):
    if not math.isfinite(weight_n) or weight_n<=0 or not all(np.isfinite(np.asarray(v,dtype=float)).all() for v in s.values()):
        raise RuntimeError('non-finite simulator state or invalid initial weight')
    load=sum(s['wheel_loads_n'])/weight_n
    if not math.isfinite(load) or not all(math.isfinite(v) for v in flight_rules.metrics(s).values()):
        raise RuntimeError('non-finite derived scoring input')
    return load

class World(flight_rules.World):
    def __init__(self,scene):
        self.events=[];self._event_state=None
        self.position_credit=False;self.quality_credit=False;self.quality_failed=False
        self.quality_start=None;self.stable_since=None;self.stopped=False;self.stop_reason=None
        super().__init__(scene)
    def mark(self,reason):
        if reason not in self.invalid and self._event_state is not None:
            s=self._event_state
            self.events.append(dict(reason=reason,time_s=s['t'],values={k:s[k] for k in
                ('x','y','h','vd','vn','ve','phi','theta','psi','p','q','r','wheel_loads_n','structure_force_n')}))
        super().mark(reason)
        if reason in TERMINAL and self.stop_reason is None:self.stop_reason=reason
    def monitor(self,s,contact,load):
        c=self.scene;prior_stop=self.stop_reason;self._event_state=s
        if not math.isfinite(load):raise RuntimeError("non-finite derived scoring input")
        if max(s['structure_force_n'])>1:self.mark('structure_contact')
        if load>c.max_gear_load_weight:self.mark('gear_overload')
        # Terrain and airframe collision have priority over new landing credit.
        if self.first_contact is None:self.validate_substep(s,contact)
        accident=bool(set(self.invalid)&(TERMINAL-{'gear_overload'}))
        first=contact and self.first_contact is None and not accident and prior_stop is None
        new=contact and not self.was_contact
        if first:
            self.first_contact={k:s[k] for k in ('t','x','y','h','vd','ve','v','phi','theta','psi')}
            self.first_contact['vd']=max(s['vd'],self.previous['vd'])
            if not c.touchdown_start_m<=s['x']<=c.touchdown_end_m:self.mark('touchdown_zone')
            if abs(s['y'])>c.max_touchdown_east_m:self.mark('touchdown_lateral_position')
            self.position_credit=not bool(set(self.invalid)&LOCATION)
            self.quality_start=s['t']
        if new and self.first_contact is not None:
            self.contacts.append({'t':s['t'],'x':s['x'],'y':s['y'],'sink':s['vd']})
            prefix='touchdown_' if first else 'subsequent_contact_'
            if max(s['vd'],self.previous['vd'])>c.max_sink_mps:self.mark(prefix+'sink')
            if abs(math.degrees(s['psi']))>c.max_yaw_deg:self.mark(prefix+'yaw')
            if abs(s['ve'])>c.max_lateral_mps:self.mark(prefix+'lateral_speed')
            if abs(flight_rules.metrics(s)['body_lateral_mps'])>c.touchdown_body_lateral_mps:self.mark('contact_body_lateral_speed')
        # First-wheel contact establishes rollout; check it in the same substep.
        if self.first_contact is not None:self.validate_substep(s,contact)
        if set(self.invalid)&QUALITY:self.quality_failed=True
        if self.quality_start is not None and not self.quality_failed and not self.stop_reason:
            if s['t']-self.quality_start+1e-12>=QUALITY_CONFIRMATION_SECONDS:self.quality_credit=True
        rollout_bad=any(x.startswith('rollout_') or x=='runway_excursion' or x in TERMINAL for x in self.invalid)
        quiet=(self.first_contact is not None and not rollout_bad and s['wow'][1] and s['wow'][2]
            and s['wheel_loads_n'][1]>0 and s['wheel_loads_n'][2]>0 and abs(s['phi'])<.15
            and math.hypot(s['vn'],s['ve'])<.3 and max(abs(s[k]) for k in ('p','q','r'))<.03)
        if quiet:
            if self.stable_since is None:self.stable_since=s['t']
            self.stopped=s['t']-self.stable_since+1e-12>=STOP_SECONDS
        else:self.stable_since=None;self.stopped=False
    def result(self):
        credits=dict(touchdown_position=self.position_credit,touchdown_quality=self.quality_credit,stopped=self.stopped)
        out=score(credits,{k:20 for k in credits},self.tick,reference_ticks('D8.3'),all(credits.values()) and not self.invalid,'d83-events-r1000-20261101')
        out.update(violations=list(self.invalid),termination_reason=self.stop_reason,
                   first_contact=self.first_contact,final=self.state(),events=list(self.events),
                   quality_interval_candidate_s=QUALITY_CONFIRMATION_SECONDS)
        return out

    def step(self, action):
        if self.stop_reason is not None:raise RuntimeError('Stopped branch')
        a=np.asarray(action,dtype=float)
        if a.shape!=(6,) or not np.isfinite(a).all() or np.any(a[:3]<-1) or np.any(a>1) or np.any(a[3:]<0):
            raise ValueError('six finite normalized actuator commands required')
        f=self.f
        for _ in range(SUBSTEPS):
            self.actuator += np.clip(a-self.actuator,-RATES*DT,RATES*DT)
            for prop,v in zip(PROPS,self.actuator):f[prop]=float(v)
            # Pedal-positive in this model turns the nose left in flight.
            f['fcs/steer-cmd-norm']=-float(self.actuator[2])
            if not f.run():raise RuntimeError('JSBSim stopped unexpectedly')
            s=self.state()
            load=validate_state(s,self.weight_n)
            self._event_state=s
            self.max_gear_load=max(self.max_gear_load,load)
            self.max_prop_thrust=max(self.max_prop_thrust,s['thrust_n'])
            self.max_alpha=max(self.max_alpha,abs(s['alpha']))
            if not self.first_contact:self.max_airborne_alpha=max(self.max_airborne_alpha,abs(s['alpha']))
            if self.scene.enforce_model_scope:
                if s['h']<7:
                    # Conservative vertices of the rendered non-wheel boxes, body forward/right/down.
                    rot=rotation(s['phi'],s['theta'],s['psi'])
                    for centre,size in [((-.12,0,-.42),(1.9,1.15,.13)),((1.10,0,-.25),(1.35,1.02,.65)),
                        ((-2.1,0,-.05),(2.4,.52,.57)),((-.02,0,.59),(1.49,10.912,.11)),
                        ((-3.46,0,.18),(1.10,3.,.09)),((-3.50,0,.78),(1.05,.08,1.2))]:
                        # Centres above are Blender forward/left/up; box extrema safely cover rounded meshes.
                        lowest=s['h']-(rot[2] @ np.array([centre[0],-centre[1],-centre[2]]) + np.abs(rot[2]) @ (np.array(size)/2))
                        if lowest<0:self.mark('nonwheel_geometry_contact');break
            contact=any(s['wow'])
            self.monitor(s,contact,load)
            self.was_contact=contact
            self.previous=s
        self.tick+=1
        self.history.append(s)
        return s

