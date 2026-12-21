"""Trusted JSBSim world. No state-writing action or flight-control assistance."""
from __future__ import annotations
from dataclasses import dataclass, asdict
from pathlib import Path
import math
import os
os.environ.setdefault('JSBSIM_DEBUG', '0')
import jsbsim
import numpy as np

FT = .3048
LBF = 4.4482216152605
DT = 1 / 480
SUBSTEPS = 24
CONTROL_DT = DT * SUBSTEPS
CHANNELS = ('aileron', 'elevator', 'rudder', 'flaps', 'left_brake', 'right_brake')
PROPS = ('fcs/aileron-cmd-norm','fcs/elevator-cmd-norm','fcs/rudder-cmd-norm',
         'fcs/flap-cmd-norm','fcs/left-brake-cmd-norm','fcs/right-brake-cmd-norm')
TRIM = np.array([.038538774, -.142383792, -.001580052, 0., 0., 0.])
# Task actuator approximation: normalized travel per second, no flight-state feedback.
RATES = np.array([2., 2., 2., 1., 3., 3.])

@dataclass(frozen=True)
class Scene:
    case: str = 'd83-deadstick-simple-v1'
    north_m: float = -900.
    east_m: float = 100.
    altitude_m: float = 120.
    airspeed_mps: float = 34.
    heading_deg: float = -8.
    gamma_deg: float = -6.20185929
    alpha_deg: float = 5.34357586
    roll_deg: float = -.0130668658
    wind_east_mps: float = 4.
    runway_length_m: float = 900.
    runway_width_m: float = 40.
    touchdown_start_m: float = 80.
    touchdown_end_m: float = 300.
    max_sink_mps: float = 2.0
    max_yaw_deg: float = 10.
    max_lateral_mps: float = 2.
    max_touchdown_east_m: float = 8.
    max_gear_load_weight: float = 3.
    enforce_model_scope: bool = False


def wrap(x):
    return (x + math.pi) % (2 * math.pi) - math.pi


def rotation(phi, theta, psi):
    """Body forward/right/down to local north/east/down."""
    cr,sr,cp,sp,cy,sy = math.cos(phi),math.sin(phi),math.cos(theta),math.sin(theta),math.cos(psi),math.sin(psi)
    return np.array([[cp*cy, sr*sp*cy-cr*sy, cr*sp*cy+sr*sy],
                     [cp*sy, sr*sp*sy+cr*cy, cr*sp*sy-sr*cy],
                     [-sp, sr*cp, cr*cp]])

class World:
    def __init__(self, scene=Scene()):
        if jsbsim.__version__ != '1.2.3':
            raise RuntimeError('D8.3 requires JSBSim 1.2.3')
        self.scene = scene
        assets=Path(__file__).parent/'assets'
        self.f = f = jsbsim.FGFDMExec(str(assets))
        f.set_debug_level(0)
        # FCS components cache dt at model load; v1 retains its historical initialization.
        if scene.enforce_model_scope:f.set_dt(DT)
        f.set_aircraft_path(str(assets/'aircraft'));f.set_engine_path(str(assets/'engine'))
        if not f.load_model('d83_c172p'): raise RuntimeError('D8.3 model unavailable')
        f.disable_output();f.set_dt(DT)
        # Local coordinates use the tangent-plane scale at latitude 36 degrees.
        lat=36+math.degrees(scene.north_m/6357442.)
        lon=-115+math.degrees(scene.east_m/(6385540.*math.cos(math.radians(36))))
        settings={'ic/vw-mag-fps':abs(scene.wind_east_mps)/FT,'ic/vw-dir-deg':90 if scene.wind_east_mps>=0 else 270,'ic/h-sl-ft':scene.altitude_m/FT,'ic/vt-fps':scene.airspeed_mps/FT,
                  'ic/gamma-deg':scene.gamma_deg,'ic/alpha-deg':scene.alpha_deg,
                  'ic/phi-deg':scene.roll_deg,'ic/psi-true-deg':scene.heading_deg,
                  'ic/lat-geod-deg':lat,'ic/long-gc-deg':lon,'ic/terrain-elevation-ft':0,
                  'atmosphere/wind-east-fps':scene.wind_east_mps/FT,
                  'fcs/mixture-cmd-norm':0,'fcs/throttle-cmd-norm':0,'propulsion/magneto_cmd':0,
                  'fcs/steer-cmd-norm':-TRIM[2]}
        settings.pop('ic/vt-fps');settings.pop('ic/gamma-deg');settings.pop('ic/alpha-deg')
        settings['ic/theta-deg']=scene.alpha_deg+scene.gamma_deg
        rot=rotation(math.radians(scene.roll_deg),math.radians(scene.alpha_deg+scene.gamma_deg),math.radians(scene.heading_deg))
        vel=rot @ np.array([scene.airspeed_mps*math.cos(math.radians(scene.alpha_deg)),0,scene.airspeed_mps*math.sin(math.radians(scene.alpha_deg))])+np.array([0,scene.wind_east_mps,0])
        settings.update(dict(zip(('ic/vn-fps','ic/ve-fps','ic/vd-fps'),vel/FT)))
        settings.update(dict(zip(PROPS,TRIM)))
        for k,v in settings.items():f[k]=v
        if not f.run_ic():raise RuntimeError('initialization failed')
        self.actuator=TRIM.copy();self.tick=0
        self.first_contact=None;self.invalid=[];self.contacts=[];self.was_contact=False
        self.max_gear_load=0.;self.max_prop_thrust=0.;self.max_alpha=0.;self.max_airborne_alpha=0.
        self.history=[]
        self.gears=[f.get_ground_reactions().get_gear_unit(i) for i in range(7)]
        self.cg=np.array([f['inertia/cg-x-in'],f['inertia/cg-y-in'],f['inertia/cg-z-in']])
        self.weight_n=f['inertia/weight-lbs']*LBF
        self.initial=self.state()
        self.previous=self.initial

    def state(self):
        f=self.f
        s={k:float(f[p])*scale for k,p,scale in [
            ('t','simulation/sim-time-sec',1),('h','position/h-sl-ft',FT),
            ('vn','velocities/v-north-fps',FT),('ve','velocities/v-east-fps',FT),
            ('vd','velocities/v-down-fps',FT),('v','velocities/vtrue-fps',FT),
            ('phi','attitude/phi-rad',1),('theta','attitude/theta-rad',1),('psi','attitude/psi-rad',1),
            ('p','velocities/p-rad_sec',1),('q','velocities/q-rad_sec',1),('r','velocities/r-rad_sec',1),
            ('alpha','aero/alpha-rad',1),('beta','aero/beta-rad',1),('flap_deg','fcs/flap-pos-deg',1),
            ('thrust_n','propulsion/engine/thrust-lbs',LBF)]}
        s['x']=math.radians(f['position/lat-geod-deg']-36)*6357442.
        s['y']=math.radians(f['position/long-gc-deg']+115)*6385540.*math.cos(math.radians(36))
        s['psi']=wrap(s['psi'])
        s['wheel_loads_n']=[max(0.,-g.get_body_z_force()*LBF) for g in self.gears[:3]]
        s['structure_force_n']=[abs(g.get_body_z_force())*LBF for g in self.gears[3:]]
        s['wow']=[bool(f['gear/unit'+('' if i==0 else f'[{i}]')+'/WOW']) for i in range(3)]
        s['gear_compression_m']=[f['gear/unit'+('' if i==0 else f'[{i}]')+'/compression-ft']*FT for i in range(3)]
        s['actuator']=self.actuator.tolist()
        return s

    def observe(self):
        """Declared numeric instruments only. RGB is supplied by the render adapter."""
        s=self.state()
        return {'time':s['t'],'tick':self.tick,'airspeed_mps':s['v'],
                'barometric_altitude_m':s['h'],
                'gnss':{'north_m':s['x'],'east_m':s['y'],
                        'ground_velocity_ned_mps':[s['vn'],s['ve'],s['vd']]},
                'attitude_rpy_rad':[s['phi'],s['theta'],s['psi']],
                'body_rates_radps':[s['p'],s['q'],s['r']],
                'surface_positions_rad':[self.f[p] for p in ('fcs/left-aileron-pos-rad','fcs/elevator-pos-rad','fcs/rudder-pos-rad')],
                'flap_position_deg':s['flap_deg'],'wheel_loads_n':s['wheel_loads_n'],
                'wheel_contact':s['wow']}

    def mark(self, reason):
        if reason not in self.invalid:self.invalid.append(reason)

    def validate_substep(self, state, contact):
        """Version-specific validity checks; historical worlds have no extension."""
        pass

    def step(self, action):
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
            if not all(math.isfinite(s[k]) for k in ('h','v','x','y','phi','theta')):
                raise RuntimeError('non-finite simulator state')
            load=sum(s['wheel_loads_n'])/self.weight_n
            self.max_gear_load=max(self.max_gear_load,load)
            self.max_prop_thrust=max(self.max_prop_thrust,s['thrust_n'])
            self.max_alpha=max(self.max_alpha,abs(s['alpha']))
            if not self.first_contact:self.max_airborne_alpha=max(self.max_airborne_alpha,abs(s['alpha']))
            if self.scene.enforce_model_scope:
                if not any(s['wow']) and s['v']>10:
                    if abs(s['alpha'])>.28:self.mark('outside_alpha_scope')
                    if abs(s['beta'])>math.radians(25):self.mark('outside_beta_scope')
                if s['h']<7:
                    # Conservative vertices of the rendered non-wheel boxes, body forward/right/down.
                    rot=rotation(s['phi'],s['theta'],s['psi'])
                    for centre,size in [((-.12,0,-.42),(1.9,1.15,.13)),((1.10,0,-.25),(1.35,1.02,.65)),
                        ((-2.1,0,-.05),(2.4,.52,.57)),((-.02,0,.59),(1.49,10.912,.11)),
                        ((-3.46,0,.18),(1.10,3.,.09)),((-3.50,0,.78),(1.05,.08,1.2))]:
                        # Centres above are Blender forward/left/up; box extrema safely cover rounded meshes.
                        lowest=s['h']-(rot[2] @ np.array([centre[0],-centre[1],-centre[2]]) + np.abs(rot[2]) @ (np.array(size)/2))
                        if lowest<0:self.mark('nonwheel_geometry_contact');break
            contact=any(s['wow']) or max(s['structure_force_n'])>1.
            if contact and not self.was_contact:
                self.contacts.append({'t':s['t'],'x':s['x'],'y':s['y'],'sink':s['vd']})
            if contact and self.first_contact is None:
                self.first_contact={k:s[k] for k in ('t','x','y','h','vd','ve','v','phi','theta','psi')}
                self.first_contact['vd']=max(s['vd'],self.previous['vd'])
                c=self.scene
                if not c.touchdown_start_m<=s['x']<=c.touchdown_end_m:self.mark('touchdown_zone')
                if abs(s['y'])>c.max_touchdown_east_m:self.mark('touchdown_lateral_position')
                if self.first_contact['vd']>c.max_sink_mps:self.mark('touchdown_sink')
                if abs(math.degrees(s['psi']))>c.max_yaw_deg:self.mark('touchdown_yaw')
                if abs(s['ve'])>c.max_lateral_mps:self.mark('touchdown_lateral_speed')
            if contact and not self.was_contact and len(self.contacts)>1:
                if max(s['vd'],self.previous['vd'])>self.scene.max_sink_mps:self.mark('subsequent_contact_sink')
                if abs(math.degrees(s['psi']))>self.scene.max_yaw_deg:self.mark('subsequent_contact_yaw')
                if abs(s['ve'])>self.scene.max_lateral_mps:self.mark('subsequent_contact_lateral_speed')
            if max(s['structure_force_n'])>1:self.mark('structure_contact')
            if load>self.scene.max_gear_load_weight:self.mark('gear_overload')
            if self.first_contact and (not 0<=s['x']<=self.scene.runway_length_m or abs(s['y'])>self.scene.runway_width_m/2):
                self.mark('runway_excursion')
            self.validate_substep(s,contact)
            self.was_contact=contact
            self.previous=s
        self.tick+=1
        self.history.append(s)
        return s

    def result(self):
        s=self.state();window=self.history[-41:]
        supported=bool(self.first_contact and not self.invalid and len(window)==41 and all(any(a['wow']) and abs(a['phi'])<.15 for a in window))
        controlled=supported and all(4<=a['x']<=self.scene.runway_length_m-4 and abs(a['y'])+5.46<=self.scene.runway_width_m/2 and abs(a['psi'])<math.radians(10) and abs(a['ve'])<1 for a in window)
        stopped=controlled and all(math.sqrt(a['vn']**2+a['ve']**2)<.3 and max(abs(a[k]) for k in ('p','q','r'))<.03 for a in window)
        p=(supported+controlled+stopped)/3
        # Development reference fixed at 1200 ticks; not an admitted scoring freeze.
        efficiency=min(1.,(1200/max(self.tick,1))**.7)
        return {'case':self.scene.case,'success':bool(stopped),'score':60*p+20*stopped+20*stopped*efficiency,
                'subgoals':[bool(supported),bool(controlled),bool(stopped)],'ticks':self.tick,'time':s['t'],
                'first_contact':self.first_contact,'invalid':self.invalid,'contact_episodes':self.contacts,
                'max_gear_load_weight':self.max_gear_load,'max_prop_thrust_n':self.max_prop_thrust,
                'max_airborne_alpha_deg':math.degrees(self.max_airborne_alpha),'max_alpha_deg':math.degrees(self.max_alpha),'final':s,'scene':{k:v for k,v in asdict(self.scene).items() if k!='enforce_model_scope' or v}}
