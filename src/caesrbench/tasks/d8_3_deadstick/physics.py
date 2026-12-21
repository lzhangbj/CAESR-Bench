"""Visual candidate uses natural terrain and unchanged v5 flight/scoring."""
import math
from . import evaluation,flight_rules,flight_dynamics,terrain_r3
class World(evaluation.World):
    def validate_substep(self,s,contact):
        if self.scene.terrain_enabled and terrain_r3.N_MIN-8<s["x"]<terrain_r3.N_MAX+8 and terrain_r3.E_MIN-8<s["y"]<terrain_r3.E_MAX+8:
            ex,ey,ez=abs(flight_dynamics.rotation(s['phi'],s['theta'],s['psi'])) @ [4.1,5.5,1.6]
            if s['h']-ez<=terrain_r3.MAX_HEIGHT:
                t=terrain_r3
                i0=max(0,math.floor((s['x']-ex-t.N_MIN)/t.STEP));i1=min(len(t.N)-1,math.ceil((s['x']+ex-t.N_MIN)/t.STEP))
                j0=max(0,math.floor((s['y']-ey-t.E_MIN)/t.STEP));j1=min(len(t.E)-1,math.ceil((s['y']+ey-t.E_MIN)/t.STEP))
                upper=float(t.Z[i0:i1+1,j0:j1+1].max())
                # Triangle interpolation cannot exceed its vertices: an exact
                # conservative reject avoids expensive clipping during flight.
                if upper>0 and s['h']-ez<=upper:
                    top=t.maximum_under_box(s['x'],s['y'],ex,ey)
                    if top>0 and s['h']-ez<=top:self.mark('terrain_airframe_contact')
        if self.first_contact is None:return
        m=flight_rules.metrics(s)
        self.rollout_maxima['heading_deg']=max(self.rollout_maxima['heading_deg'],abs(m['heading_deg']))
        self.rollout_maxima['centerline_m']=max(self.rollout_maxima['centerline_m'],abs(s['y']))
        if m['ground_speed_mps']>=self.scene.rollout_track_min_speed_mps:
            for k in ('track_deg','body_lateral_mps'):self.rollout_maxima[k]=max(self.rollout_maxima[k],abs(m[k]))
        reasons=flight_rules.violations(self.scene,s,landed=True,new_contact=contact and not self.was_contact)
        if reasons and self.first_rollout_violation is None:self.first_rollout_violation=dict(time_s=s['t'],reasons=reasons,metrics=m,north_m=s['x'],east_m=s['y'])
        for reason in reasons:self.mark(reason)
