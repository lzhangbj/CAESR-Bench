"""Unfrozen development candidate: continuous landing/rollout validity.

All limits are benchmark rules, not aircraft certification limits. Dynamics and
instruments are unchanged. Historical World instances never use these checks.
"""
from dataclasses import dataclass
import math
from . import flight_dynamics

@dataclass(frozen=True)
class Scene(flight_dynamics.Scene):
    case: str = 'd83-deadstick-rollout-study-v4'
    north_m: float = 100.
    east_m: float = 600.
    altitude_m: float = 310.
    heading_deg: float = 180.
    enforce_model_scope: bool = True
    terrain_enabled: bool = False
    max_yaw_deg: float = 5.
    touchdown_body_lateral_mps: float = 2.
    rollout_heading_deg: float = 10.
    rollout_track_deg: float = 5.
    rollout_body_lateral_mps: float = 2.
    rollout_track_min_speed_mps: float = 5.
    rollout_centerline_m: float = 8.


def metrics(s):
    speed = math.hypot(s['vn'], s['ve'])
    return dict(ground_speed_mps=speed,
                heading_deg=math.degrees(flight_dynamics.wrap(s['psi'])),
                track_deg=math.degrees(math.atan2(s['ve'], s['vn'])),
                body_lateral_mps=-s['vn']*math.sin(s['psi'])+s['ve']*math.cos(s['psi']))


def violations(scene, s, *, landed, new_contact):
    """Pure check called at 480 Hz, including bounces after first contact.

    A conservative body box (half extents 4.1, 5.5, 1.6 m) protects the complete
    airframe throughout rollout; pitch, roll and yaw are included. This is a
    declared validity envelope, not a tire-force model.
"""
    if not landed:
        return []
    m=metrics(s);out=[]
    if new_contact and abs(m['body_lateral_mps'])>scene.touchdown_body_lateral_mps:
        out.append('contact_body_lateral_speed')
    if abs(m['heading_deg'])>scene.rollout_heading_deg:
        out.append('rollout_heading')
    if m['ground_speed_mps']>=scene.rollout_track_min_speed_mps:
        if abs(m['track_deg'])>scene.rollout_track_deg:
            out.append('rollout_ground_track')
        if abs(m['body_lateral_mps'])>scene.rollout_body_lateral_mps:
            out.append('rollout_body_lateral_speed')
    if abs(s['y'])>scene.rollout_centerline_m:
        out.append('rollout_centerline')
    rot=flight_dynamics.rotation(s['phi'],s['theta'],s['psi'])
    ex,ey=(abs(rot) @ [4.1,5.5,1.6])[:2]
    if not ex<=s['x']<=scene.runway_length_m-ex or abs(s['y'])+ey>scene.runway_width_m/2:
        out.append('rollout_airframe_excursion')
    return out


class World(flight_dynamics.World):
    def __init__(self, scene=Scene()):
        self.rollout_maxima={k:0. for k in ('heading_deg','track_deg','body_lateral_mps','centerline_m')}
        self.first_rollout_violation=None
        super().__init__(scene)

    def validate_substep(self, s, contact):
        if self.scene.terrain_enabled:
            from .terrain_v4 import HILLS,maximum_under_box
            rot=flight_dynamics.rotation(s['phi'],s['theta'],s['psi'])
            ex,ey,ez=abs(rot) @ [4.1,5.5,1.6]
            for hill in HILLS:
                top=maximum_under_box(s['x'],s['y'],ex,ey,hill)
                if top>0 and s['h']-ez<=top:
                    self.mark('terrain_airframe_contact')
        if self.first_contact is None:
            return
        m=metrics(s)
        self.rollout_maxima['heading_deg']=max(self.rollout_maxima['heading_deg'],abs(m['heading_deg']))
        self.rollout_maxima['centerline_m']=max(self.rollout_maxima['centerline_m'],abs(s['y']))
        if m['ground_speed_mps']>=self.scene.rollout_track_min_speed_mps:
            for k in ('track_deg','body_lateral_mps'):
                self.rollout_maxima[k]=max(self.rollout_maxima[k],abs(m[k]))
        reasons=violations(self.scene,s,landed=True,new_contact=contact and not self.was_contact)
        if reasons and self.first_rollout_violation is None:
            self.first_rollout_violation={'time_s':s['t'],'reasons':reasons,'metrics':m,'north_m':s['x'],'east_m':s['y']}
        for reason in reasons:
            self.mark(reason)

    def result(self):
        r=super().result()
        r.update(rollout_maxima=self.rollout_maxima.copy(),first_rollout_violation=self.first_rollout_violation)
        return r
