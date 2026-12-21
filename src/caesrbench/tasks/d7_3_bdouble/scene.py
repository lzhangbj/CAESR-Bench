"""Low-speed rigid B-double, native wheel/contact dynamics (MuJoCo 3.3.2).

x forward, y left, z up. The root floats; both fifth wheels are yaw hinges.
Flat-ground approximation: relative pitch/roll at the couplings is constrained.
No chassis force, lateral guide, velocity overwrite or pose correction is used.
"""
from dataclasses import dataclass, asdict
import math
import xml.etree.ElementTree as ET

import mujoco
import numpy as np
from .yard import PAINT, LANE_BOUNDS

CONTROL_DT = .1
PHYSICS_DT = .002
STEER_RATIO = 18.
STEER_LIMIT = .52
ARTICULATION_LIMIT = 1.05
WHEEL_RADIUS = .5
BODY_NAMES = ('tractor', 'lead', 'rear')


@dataclass(frozen=True)
class SceneSpec:
    start_x: float = 26.
    start_y: float = -1.3
    start_yaw: float = .75
    lead_angle: float = -1.02
    rear_angle: float = .45
    yard: bool = True


def _v(values):
    return ' '.join(str(float(x)) for x in values)


def box(parent, name, pos, size, **kw):
    return ET.SubElement(parent, 'geom', name=name, type='box', pos=_v(pos), size=_v(size), **kw)


def camera(parent, name, pos, target, fovy):
    pos, target = np.array(pos), np.array(target)
    z = pos - target
    z /= np.linalg.norm(z)
    x = np.cross([0., 0., 1.], z)
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    ET.SubElement(parent, 'camera', name=name, pos=_v(pos), xyaxes=_v([*x, *y]), fovy=str(fovy))


def build_xml(spec=SceneSpec()):
    root = ET.Element('mujoco', model='D7.3 B-double low speed v0')
    ET.SubElement(root, 'compiler', angle='radian', autolimits='true')
    option = ET.SubElement(root, 'option', timestep=str(PHYSICS_DT), integrator='implicitfast',
                  cone='elliptic', solver='Newton', iterations='80', tolerance='1e-9')
    # Connected vehicle bodies still collide; only their actual coupling is a joint.
    ET.SubElement(option, 'flag', filterparent='disable')
    default = ET.SubElement(root, 'default')
    ET.SubElement(default, 'geom', friction='0.9 0.005 0.0005', condim='6', solref='0.012 1',
                  solimp='0.95 0.99 0.001', density='500')
    ET.SubElement(default, 'joint', damping='0', armature='0.1')
    world = ET.SubElement(root, 'worldbody')
    ET.SubElement(world, 'geom', name='ground', type='plane', size='70 40 .1', rgba='.4 .4 .4 1')
    if spec.yard:
        box(world, 'dock_back', (-2., 0, 2.5), (.25, 16., 2.5), rgba='.5 .5 .48 1')
        for name, (x, y), (sx, sy) in PAINT:
            box(world, name, (x, y, .004), (sx/2, sy/2, .004),
                rgba='.9 .85 .6 1', contype='0', conaffinity='0')
        for i, y in enumerate((-2.8, 2.8)):
            box(world, f'dock_pillar_{i}', (10.5, y, 2.2), (.35, .35, 2.2), rgba='.65 .63 .59 1')
        for i, y in enumerate(LANE_BOUNDS[2:]):
            box(world, f'lane_mark_{i}', ((LANE_BOUNDS[0]+LANE_BOUNDS[1])/2, y, .004), ((LANE_BOUNDS[1]-LANE_BOUNDS[0])/2, .04, .004),
                rgba='.85 .78 .35 1', contype='0', conaffinity='0')
    tractor = ET.SubElement(world, 'body', name='tractor', pos=f'{spec.start_x} {spec.start_y} .52')
    ET.SubElement(tractor, 'freejoint', name='root')
    ET.SubElement(tractor, 'inertial', pos='1.4 0 .7', mass='7000', diaginertia='6000 18000 19000')
    box(tractor, 'tractor_chassis', (1.25, 0, .45), (2.85, .45, .18), rgba='.12 .14 .16 1')
    box(tractor, 'cab_collision', (3.10, 0, 1.8), (1.15, 1.25, 1.25), rgba='.12 .32 .45 1')
    lead = ET.SubElement(tractor, 'body', name='lead', pos='.3 0 .78')
    ET.SubElement(lead, 'joint', name='lead_articulation', type='hinge', axis='0 0 1',
                  range=f'{-ARTICULATION_LIMIT} {ARTICULATION_LIMIT}', damping='100',
                  solreflimit='0.012 1')
    ET.SubElement(lead, 'inertial', pos='-3.8 0 .8', mass='7000', diaginertia='8000 60000 62000')
    box(lead, 'lead_deck', (-2.75, 0, .05), (3.75, 1.25, .12), rgba='.18 .20 .22 1')
    # Dropped rear coupling platform sits below the rear trailer's overhang.
    box(lead, 'lead_coupling_platform', (-7.65, 0, -.20), (1.15, .75, .12), rgba='.18 .20 .22 1')
    box(lead, 'lead_box', (-2.75, 0, 1.5), (3.75, 1.25, 1.25), rgba='.72 .72 .69 1')
    rear = ET.SubElement(lead, 'body', name='rear', pos='-8.8 0 0')
    ET.SubElement(rear, 'joint', name='rear_articulation', type='hinge', axis='0 0 1',
                  range=f'{-ARTICULATION_LIMIT} {ARTICULATION_LIMIT}', damping='100',
                  solreflimit='0.012 1')
    ET.SubElement(rear, 'inertial', pos='-4.7 0 .8', mass='10000', diaginertia='11000 125000 128000')
    box(rear, 'rear_deck', (-5.1, 0, .05), (6.1, 1.25, .12), rgba='.18 .20 .22 1')
    box(rear, 'rear_box', (-5.1, 0, 1.5), (6.1, 1.25, 1.25), rgba='.72 .72 .69 1')
    wheels = []
    steering = []
    for b, prefix, axles, z in ((tractor, 'tractor', (-.65, .65, 3.7), 0),
                                (lead, 'lead', (-6.6, -7.8), -.78),
                                (rear, 'rear', (-8.5, -9.7, -10.9), -.78)):
        for a, x in enumerate(axles):
            for side, y in (('l', 1.04), ('r', -1.04)):
                name = f'{prefix}_a{a}_{side}'
                carrier = ET.SubElement(b, 'body', name=name+'_carrier', pos=f'{x} {y} {z}')
                if prefix == 'tractor' and a == 2:
                    ET.SubElement(carrier, 'inertial', pos='0 0 0', mass='25', diaginertia='3 3 3')
                    ET.SubElement(carrier, 'joint', name=name+'_steer', type='hinge', axis='0 0 1',
                                  range='-.65 .65', damping='400')
                    steering.append(name+'_steer')
                wheel = ET.SubElement(carrier, 'body', name=name+'_wheel')
                ET.SubElement(wheel, 'joint', name=name+'_spin', type='hinge', axis='0 1 0', damping='8')
                ET.SubElement(wheel, 'geom', name=name+'_tire', type='cylinder', size='.5 .16',
                              quat='.7071067811865476 .7071067811865476 0 0', mass='90',
                              rgba='.055 .055 .06 1')
                wheels.append((name+'_spin', prefix == 'tractor' and a < 2))
    camera(tractor, 'front', (4.30, 0, 2.5), (12, 0, 1.4), 58)
    camera(tractor, 'mirror_left', (4., 1.65, 2.25), (-12, 4., .9), 68)
    camera(tractor, 'mirror_right', (4., -1.65, 2.25), (-12, -4., .9), 68)
    camera(world, 'review', (46, -24, 19), (24, 0, 1.7), 48)
    camera(world, 'review_close', (34, -7, 5.8), (27, 0, 1.7), 48)
    actuator = ET.SubElement(root, 'actuator')
    for name in steering:
        ET.SubElement(actuator, 'position', name=name, joint=name, kp='90000', kv='10000',
                      forcelimited='true', forcerange='-14000 14000')
    for name, driven in wheels:
        if driven:
            ET.SubElement(actuator, 'motor', name=name, joint=name, gear='1',
                          ctrllimited='true', ctrlrange='-2400 2400')
    return ET.tostring(root, encoding='unicode')


class TruckWorld:
    def __init__(self, spec=None):
        if mujoco.__version__ != '3.3.2':
            raise RuntimeError('D7.3 requires MuJoCo 3.3.2')
        self.spec = spec or SceneSpec()
        self.model = mujoco.MjModel.from_xml_string(build_xml(self.spec))
        self.data = mujoco.MjData(self.model)
        self.bids = {n: self.model.body(n).id for n in BODY_NAMES}
        self.spin_dofs = [self.model.jnt_dofadr[j] for j in range(self.model.njnt)
                          if self.model.joint(j).name.endswith('_spin')]
        self.reset()

    def reset(self):
        mujoco.mj_resetData(self.model, self.data)
        s = self.spec
        self.data.qpos[3:7] = [math.cos(s.start_yaw/2), 0, 0, math.sin(s.start_yaw/2)]
        self.data.joint('lead_articulation').qpos[0] = s.lead_angle
        self.data.joint('rear_articulation').qpos[0] = s.rear_angle
        self.model.dof_frictionloss[self.spin_dofs] = 0
        self.tick = 0
        self.gear = 0
        self.steering_target = 0.
        self.drive = 0.
        mujoco.mj_forward(self.model, self.data)

    def speed(self):
        bid = self.bids['tractor']
        v = np.zeros(6)
        mujoco.mj_objectVelocity(self.model, self.data, mujoco.mjtObj.mjOBJ_BODY, bid, v, 1)
        return float(v[3])

    def pose(self, name):
        b = self.bids[name]
        r = self.data.xmat[b].reshape(3, 3)
        return np.array([*self.data.xpos[b, :2], math.atan2(r[1,0], r[0,0])])

    def step(self, action):
        """Internal row: road-wheel target rad, throttle, brake, gear {-1,0,1}."""
        steer, throttle, brake, gear = action
        if type(gear) not in (int, float) or gear not in (-1, 0, 1):
            raise ValueError('gear must be -1, 0 or 1')
        if not all(math.isfinite(x) for x in action) or not (-STEER_LIMIT <= steer <= STEER_LIMIT
                and 0 <= throttle <= 1 and 0 <= brake <= 1):
            raise ValueError('invalid truck action')
        if abs(self.speed()) < .15 or gear == self.gear or gear == 0:
            self.gear = int(gear)
        for _ in range(round(CONTROL_DT / PHYSICS_DT)):
            self.steering_target += float(np.clip(steer-self.steering_target, -.4*PHYSICS_DT, .4*PHYSICS_DT))
            # Ackermann geometry relative to the centre of the tractor tandem.
            delta = self.steering_target
            for i, y in enumerate((1.04, -1.04)):
                self.data.ctrl[i] = math.atan2(3.7*math.tan(delta), 3.7-y*math.tan(delta))
            demand = 2400*self.gear*throttle*(1-brake)*max(0., 1-abs(self.speed())/3.)
            self.drive += (demand-self.drive)*PHYSICS_DT/.3
            self.data.ctrl[2:] = self.drive
            self.model.dof_frictionloss[self.spin_dofs] = 1600*brake
            mujoco.mj_step(self.model, self.data)
        mujoco.mj_forward(self.model, self.data)
        if not np.isfinite(self.data.qpos).all() or self.data.warning.number.any():
            raise FloatingPointError('MuJoCo warning or non-finite state')
        self.tick += 1

    def telemetry(self):
        return {'tick': self.tick, 'speed': self.speed(), 'poses': {n: self.pose(n).tolist() for n in BODY_NAMES},
                'angles': [float(self.data.joint(n+'_articulation').qpos[0]) for n in ('lead','rear')],
                'spec': asdict(self.spec)}
