"""Deterministic reduced 6-DoF launch with a shared, public linear wave field.

SI, z up; x forward, y port. State: xyz(COM), roll/pitch/yaw, body uvw,
body pqr, shaft, rudder. Hydrostatic panel forces, added inertia, body drag
and propeller-wash rudder forces are integrated, never animated poses.
This is a synthetic small-amplitude model, not CFD or a validated real boat.
"""
import math
import numpy as np

VERSION = 'd11.4-waves-v2-offshore-start-v1'
H = 0.005
CONTROL_DT = 0.05
GRAVITY = 9.81
RHO = 1000.0
MASS = 5.0
COM_HEIGHT = 0.025
INITIAL_POSITION = (-0.8, -5.0, COM_HEIGHT)
# Start in open water facing the central house, not along the shoreline.
# This defines only the reset heading; no controller tracks this world target.
INITIAL_HEADING_TARGET_XY = (0.1, 5.0)
INITIAL_YAW = math.atan2(INITIAL_HEADING_TARGET_XY[1]-INITIAL_POSITION[1],
                         INITIAL_HEADING_TARGET_XY[0]-INITIAL_POSITION[0])
DRAFT = 0.075
INERTIA = np.array([0.045, 0.22, 0.5])
EFFECTIVE_MASS = np.array([6.0, 8.0, 7.0])
# amplitude [m], wavelength [m], direction [rad], initial phase [rad].
WAVES = np.array([[0.017, 2.4, 0.7, 0.2], [0.009, 1.35, 1.5, 1.4], [0.005, 0.75, -0.4, 2.7]])
K = 2*np.pi/WAVES[:, 1]
OMEGA = np.sqrt(GRAVITY*K*np.tanh(K*2.0))
DIRECTION = np.stack([np.cos(WAVES[:, 2]), np.sin(WAVES[:, 2])], axis=1)
PANELS = np.array([[x, y, -DRAFT-COM_HEIGHT] for x in (-0.28,-0.1,0.1,0.28) for y in (-0.1,0.1)])
AREAS = np.full(8, MASS/(RHO*DRAFT*8))


def wave_height(xy, t):
    xy = np.asarray(xy)
    phase = (xy @ DIRECTION.T)*K - t*OMEGA + WAVES[:,3]
    return np.sin(phase) @ WAVES[:,0]


def wave_velocity(xy, t):
    phase = (np.asarray(xy) @ DIRECTION.T)*K - t*OMEGA + WAVES[:,3]
    horizontal = (np.sin(phase)*WAVES[:,0]*OMEGA) @ DIRECTION
    vertical = -np.sum(np.cos(phase)*WAVES[:,0]*OMEGA)
    return np.array([*horizontal, vertical])


def rotation(angles):
    p, q, r = angles
    cp,sp,cq,sq,cr,sr = math.cos(p),math.sin(p),math.cos(q),math.sin(q),math.cos(r),math.sin(r)
    return np.array([[cr*cq,cr*sq*sp-sr*cp,cr*sq*cp+sr*sp],
                     [sr*cq,sr*sq*sp+cr*cp,sr*sq*cp-cr*sp],[-sq,cq*sp,cq*cp]])


def rhs(t, s, action):
    R = rotation(s[3:6]); vel=s[6:9]; angular=s[9:12]
    world_panels = PANELS @ R.T + s[:3]
    immersion = np.clip(wave_height(world_panels[:,:2], t)-world_panels[:,2], 0.0, 0.21)
    buoyancy = R.T[:,2][None,:]*(RHO*GRAVITY*AREAS*immersion)[:,None]
    force = buoyancy.sum(axis=0) - R.T[:,2]*MASS*GRAVITY
    moment = np.cross(PANELS,buoyancy).sum(axis=0)
    relative = vel - R.T @ wave_velocity(s[:2], t)
    u,v,w = relative; p,q,r = angular
    shaft,rudder = s[12:14]
    thrust=0.0001*shaft*abs(shaft)
    wash=0.45*(math.sqrt(max(u,0)**2+2*max(thrust,0)/(RHO*math.pi*0.045**2))-max(u,0))
    flow=np.array([u+wash, v-0.3*r])
    normal=np.array([-math.sin(rudder),math.cos(rudder)])
    speed=float(np.linalg.norm(flow))
    force_rudder=-4*speed*np.clip(flow@normal,-0.6*speed,0.6*speed)*normal-0.12*speed*flow
    force += np.array([thrust+force_rudder[0]-2*u-3*u*abs(u),
                       force_rudder[1]-4*v-6*v*abs(v),-11*w-8*w*abs(w)])
    moment += np.array([-0.24*p-0.04*p*abs(p),-0.85*q-0.12*q*abs(q),
                        -0.3*force_rudder[1]-0.5*r-0.12*r*abs(r)])
    linear=(force-np.cross(angular,EFFECTIVE_MASS*vel))/EFFECTIVE_MASS
    spin=(moment-np.cross(angular,INERTIA*angular)-np.cross(vel,EFFECTIVE_MASS*vel))/INERTIA
    roll,pitch,_=s[3:6]
    sr,cr=math.sin(roll),math.cos(roll)
    cq=math.cos(pitch)
    if abs(cq)<0.1: raise ValueError('Outside small-angle model envelope')
    euler=np.array([p+math.tan(pitch)*(q*sr+r*cr),q*cr-r*sr,(q*sr+r*cr)/cq])
    actuator=np.array([(action[0]-shaft)/0.15,np.clip((action[1]-rudder)/0.1,-math.pi/3,math.pi/3)])
    return np.r_[R@vel,euler,linear,spin,actuator]


class Boat:
    def __init__(self):
        self.reset()

    def reset(self):
        self.time=0.0; self.state=np.zeros(14)
        self.state[:3]=INITIAL_POSITION
        self.state[5]=INITIAL_YAW
        self.tick=0

    def step(self, action, duration=CONTROL_DT):
        a=np.asarray(action,dtype=float)
        if a.shape!=(2,) or not np.isfinite(a).all(): raise ValueError('Finite shaft/rudder pair required')
        if not math.isfinite(duration) or duration<=0 or duration>1: raise ValueError('Invalid duration')
        a=np.clip(a,[0,-math.radians(25)],[200,math.radians(25)])
        n=round(duration/H)
        if n<1 or abs(n*H-duration)>1e-08:raise ValueError('Duration must be a multiple of the fixed 5 ms tick')
        for _ in range(n):
            t=self.time;s=self.state
            a1=rhs(t,s,a);a2=rhs(t+H/2,s+H*a1/2,a)
            a3=rhs(t+H/2,s+H*a2/2,a);a4=rhs(t+H,s+H*a3,a)
            self.state=s+H*(a1+2*a2+2*a3+a4)/6
            self.tick+=1;self.time=self.tick*H
            if not np.isfinite(self.state).all():raise FloatingPointError('Non-finite state')
        return self.telemetry()

    def telemetry(self):
        # Input-driven lag states only. No pose/velocity/IMU, boundary timing,
        # water elevation, body attitude or force readout.
        return {'time_s':self.time,'shaft_rad_s':float(self.state[12]),'rudder_rad':float(self.state[13])}


def demo_action(t):
    if t<2:return [65.0,0.0]
    if t<5:return [90.0,0.28]
    if t<8:return [95.0,-0.3]
    if t<10:return [80.0,0.0]
    return [0.0,0.0]
