"""TIAGo++ review candidate. Private maintainer runtime, not a released profile.

Supplier kinematics/inertias, bounded joint drives, physically colliding two arms.
The omni base uses a declared bounded planar traction approximation, enabled only
with wheel/ground support; no base pose writes or environment-aware assistance.
"""
from dataclasses import dataclass
from pathlib import Path
import math
import xml.etree.ElementTree as ET

import mujoco
import numpy as np

from . import scene as legacy

_STAGED = Path(__file__).with_name('assets')
SOURCE = _STAGED if (_STAGED / 'tiago_dual.xml').is_file() else Path(__file__).resolve().parents[4] / 'data/d8/assets/tiago'
DT = .05
PHYSICS_DT = .001
DOOR_WIDTH = 1.0
WALL2 = 1.35
GOAL_X = 2.70
PRELOAD = (6., 8.)
STIFFNESS = (3., 4.)
CLOSE_DAMPING = (45., 40.)
OPEN_DAMPING = (2., 3.)
ARM_KP = np.array([500, 1500, 700, 1000, 100, 100, 100.])
ARM_KD = np.array([25, 35, 22, 22, 5, 5, 5.])
ARM_LIMIT = np.array([43, 43, 26, 26, 3, 6.6, 6.6])
STOW = {'left': np.array([.2, -.9, 1.5, 1.8, 0., .7, 0.]),
        'right': np.array([.20958, -.90054, 1.50758, 1.79404, 0., .70029, 0.])}


TRAVEL = {'left': np.array([1., 1., 1., 2.3, -1.5, 1.2, 0.]),
          'right': np.array([1., 1., 1., 2.3, -1.5, 1.2, 0.])}


def vec(values):
    return ' '.join(map(str, values))


def build_xml(source=SOURCE):
    root = ET.parse(Path(source) / 'tiago_dual.xml').getroot()
    root.set('model', 'd85_tiago_review')
    root.find('compiler').set('meshdir', str((Path(source) / 'assets').resolve()))
    root.find('option').attrib.update(timestep=str(PHYSICS_DT), integrator='implicitfast', cone='elliptic')
    world = root.find('worldbody')
    base = world.find('body')
    base.set('pos', '-1.3 -0.10 0')
    materials = {e.get('name'): e.get('rgba') for e in root.findall('asset/material')}
    for body in list(base.iter('body')):
        for i, geom in enumerate(list(body.findall('geom'))):
            name = body.get('name') + '_visual_' + str(i)
            geom.set('name', name)
            geom.set('rgba', materials.get(geom.get('material'), '.65 .65 .65 1'))
            geom.set('contype', '0')
            geom.set('conaffinity', '0')
            # Source meshes are convex collision pieces at each body; preserve
            # separate fingers. Wheel roller traction is modeled at base level.
            if geom.get('group') == '3':
                geom.set('name', body.get('name') + '_support')
                geom.set('contype', '2')
                geom.set('conaffinity', '1')
                geom.set('friction', '.015 .001 .0001')
                geom.set('condim', '3')
                geom.set('rgba', '0 0 0 0')
                continue
            collision = ET.fromstring(ET.tostring(geom))
            collision.set('name', body.get('name') + '_collision_' + str(i))
            collision.set('rgba', '0 0 0 0')
            collision.set('group', '3')
            collision.set('contype', '2')
            collision.set('conaffinity', '3')
            collision.set('friction', '1.2 .005 .0001')
            collision.set('solref', '.005 1')
            collision.set('solimp', '.99 .999 .001')
            collision.set('condim', '3')
            if 'finger_link' in body.get('name'):
                # PAL's URDF uses distal pad boxes, avoiding the visual hull's
                # false collision across the interleaved finger roots.
                collision.attrib.pop('mesh', None)
                collision.set('type', 'box')
                collision.set('size', '.005 .025 .055')
                collision.set('pos', ('-.005' if '_left_finger' in body.get('name') else '.005') + ' 0 -.165')
                collision.set('quat', '1 0 0 0')
            if 'wheel_' not in body.get('name'):

                body.append(collision)
    for exclusion in list(root.find('contact')):
        if 'finger' in exclusion.get('body1', ''):
            root.find('contact').remove(exclusion)
    for joint in base.iter('joint'):
        if joint.get('type') != 'free':
            joint.set('damping', '1' if 'arm_' in joint.get('name', '') else joint.get('damping', '1'))
    ET.SubElement(base, 'site', name='base_drive', pos='0 0 .1', size='.005')
    ET.SubElement(base, 'site', name='imu', size='.005')
    for side, sign in [('left', -1), ('right', 1)]:
        wrist = base.find(f'.//body[@name="arm_{side}_7_link"]')
        # Unified TCP: +z points out between the finger tips, y is jaw axis.
        quat = '0 1 0 0' if sign == -1 else '1 0 0 0'
        ET.SubElement(wrist, 'site', name=side + '_tcp', pos=f'0 0 {sign * .23}', quat=quat, size='.006')
        ET.SubElement(wrist, 'site', name=side + '_wrist', size='.004')
        ET.SubElement(wrist, 'camera', name=side + '_wrist', pos=f'.05 0 {sign * .10}',
                      xyaxes='1 0 0 0 -1 0' if sign == 1 else '1 0 0 0 1 0', fovy='75')
    head = base.find('.//body[@name="head_2_link"]')
    ET.SubElement(head, 'camera', name='head', pos='.10 .08 0', xyaxes='0 0 1 .25 .968 0', fovy='75')
    env = ET.fromstring(legacy.mjcf(legacy.SceneSpec.review_candidate())).find('worldbody')
    for element in env:
        if element.tag == 'body' and element.get('name') == 'base':
            continue
        world.append(element)
    # Door widths and vestibule depth follow the real platform, without scaling it.
    for name in ['wall1_left', 'wall1_right', 'wall2_left', 'wall2_right']:
        g = world.find(f'geom[@name="{name}"]')
        x = 0 if name.startswith('wall1') else WALL2
        y = 1.25 if name.endswith('left') else -1.25
        g.set('pos', vec((x, y, 1.2))); g.set('size', '.05 .75 1.2')
    for i in [1, 2]:
        lintel = world.find(f'geom[@name="wall{i}_lintel"]')
        lintel.set('pos', vec((0 if i == 1 else WALL2, 0, 2.25)))
        lintel.set('size', '.05 .5 .15')
        door = world.find(f'body[@name="door{i}"]')
        door.set('pos', vec((-.075 if i == 1 else WALL2 + .075, .5 if i == 1 else -.5, 0)))
        panel = door.find('geom')
        panel.set('size', '.02 .495 1.025')
        panel.set('pos', vec((0, -.5 if i == 1 else .5, 1.035)))
        door.find('inertial').set('pos', vec((0, -.5 if i == 1 else .5, 1.025)))
        door.find('inertial').set('diaginertia', '15.172 12.258 2.917')
        j = door.find('joint')
        j.set('stiffness', str(STIFFNESS[i - 1]))
        j.set('springref', str(-PRELOAD[i - 1] / STIFFNESS[i - 1]))
        j.set('damping', str(CLOSE_DAMPING[i - 1]))
        edge = door.find('site')
        edge.set('pos', vec((0, -1 if i == 1 else 1, 1)))
    world.find('body[@name="door1"]/body').set('pos', '-.08 -.91 1')
    bar = world.find('body[@name="door2"]/body')
    bar.set('pos', '-.07 .5 1')
    for n, sign in [('vest_left', 1), ('vest_right', -1)]:
        g = world.find(f'geom[@name="{n}"]')
        g.set('pos', vec((WALL2 / 2, sign * .75, 1.2)))
        g.set('size', vec((WALL2 / 2, .05, 1.2)))
    world.find('geom[@name="goal_mark"]').set('pos', f'{GOAL_X + .5} 0 .002')
    world.find('geom[@name="ground"]').set('friction', '.001 0 0')
    acts = ET.SubElement(root, 'actuator')
    for j in base.iter('joint'):
        name = j.get('name')
        if j.get('type') == 'free':
            continue
        limit = j.get('actuatorfrcrange', '-5.197 5.197')
        if 'finger_joint' in name:
            limit = '-16 16'
        if name.startswith('wheel_'):
            limit = '-4 4'
        if name.startswith('arm_') or 'finger_joint' in name:
            kd = ARM_KD[int(name.split('_')[2]) - 1] if name.startswith('arm_') else 8.
            # MuJoCo differentiates affine actuator velocity bias for the implicit
            # integrator. Explicit Python -Kd*qvel was unstable on tiny wrists.
            ET.SubElement(acts, 'general', name=name, joint=name, gainprm='1',
                          biastype='affine', biasprm=f'0 0 {-kd}',
                          ctrllimited='false', forcerange=limit)
        else:
            ET.SubElement(acts, 'motor', name=name, joint=name, ctrlrange=limit, forcerange=limit)
    for name, gear, limit in [('drive_x', '1 0 0 0 0 0', 250),
                              ('drive_y', '0 1 0 0 0 0', 250),
                              ('drive_yaw', '0 0 0 0 0 1', 120)]:
        ET.SubElement(acts, 'general', name=name, site='base_drive', gear=gear,
                      ctrlrange=f'-{limit} {limit}', forcerange=f'-{limit} {limit}')
    sensors = ET.SubElement(root, 'sensor')
    ET.SubElement(sensors, 'gyro', name='base_gyro', site='imu')
    for side in ['left', 'right']:
        for typ in ['force', 'torque']:
            ET.SubElement(sensors, typ, name=f'{side}_{typ}', site=f'{side}_wrist')
    return ET.tostring(root, encoding='unicode')


class TiagoWorld:
    def __init__(self, source=SOURCE, physics_dt=PHYSICS_DT):
        self.xml = build_xml(source)
        self.model = mujoco.MjModel.from_xml_string(self.xml)
        self.model.opt.timestep = physics_dt
        self.substeps = round(DT / physics_dt)
        self.data = mujoco.MjData(self.model)
        self.ik_data = mujoco.MjData(self.model)
        self.arms = {}
        for side in ['left', 'right']:
            js = [self.model.joint(f'arm_{side}_{i}_joint') for i in range(1, 8)]
            self.arms[side] = {'q': np.array([j.qposadr[0] for j in js]),
                               'v': np.array([j.dofadr[0] for j in js]),
                               'a': np.array([self.model.actuator(j.name).id for j in js]),
                               'range': np.array([j.range for j in js]),
                               'tcp': self.model.site(side + '_tcp').id}
        self.fingers = {side: [self.model.joint(f'gripper_{side}_{n}_finger_joint')
                              for n in ['left', 'right']] for side in ['left', 'right']}
        self.doors = {name: self.model.joint(name) for name in ['door1', 'door2']}
        self.base = self.model.body('base_link').id
        self.support_geoms = [g for g in range(self.model.ngeom) if self.model.geom(g).name.endswith('_support')]
        robot_bodies = {self.base}
        for b in range(self.model.nbody):
            if self.model.body_parentid[b] in robot_bodies:
                robot_bodies.add(b)
        self.robot_geoms = {g for g in range(self.model.ngeom) if self.model.geom_bodyid[g] in robot_bodies}
        self.observe_substep = None
        self.reset()

    def reset(self):
        mujoco.mj_resetData(self.model, self.data)
        self.target = {s: STOW[s].copy() for s in self.arms}
        for side, arm in self.arms.items():
            self.data.qpos[arm['q']] = self.target[side]
            for j in self.fingers[side]:
                self.data.qpos[j.qposadr[0]] = .045
        self.data.qpos[self.model.joint('torso_lift_joint').qposadr[0]] = .15
        self.torso_target = .15
        self.head_target = np.zeros(2)
        self.grip_target = {'left': .09, 'right': .09}
        self.base_target = np.zeros(3)
        self.base_hold = None
        self.latched = {'door1': True, 'door2': True}
        self.tick = 0
        self.actions = []
        mujoco.mj_forward(self.model, self.data)
        self.apply_latches()

    def pose(self):
        r = self.data.xmat[self.base].reshape(3, 3)
        return np.array([*self.data.xpos[self.base][:2], math.atan2(r[1, 0], r[0, 0])])

    def door_angle(self, name):
        return float(self.data.qpos[self.doors[name].qposadr[0]])

    def tcp(self, side):
        i = self.arms[side]['tcp']
        return self.data.site_xpos[i].copy(), self.data.site_xmat[i].reshape(3, 3).copy()

    def apply_latches(self):
        a1, a2 = [self.door_angle(n) for n in ['door1', 'door2']]
        lever = self.data.qpos[self.model.joint('handle1').qposadr[0]]
        bar = self.data.qpos[self.model.joint('bar2').qposadr[0]]
        self.latched['door1'] = (self.latched['door1'] or a1 < math.radians(.5)) and lever <= math.radians(25)
        self.latched['door2'] = (self.latched['door2'] or a2 < math.radians(.5)) and not (bar > .015 and a1 < math.radians(1))
        for i, name in enumerate(['door1', 'door2']):
            j = self.doors[name]
            self.model.jnt_range[j.id] = (0, math.radians(.5) if self.latched[name] else math.radians(110))
            self.model.dof_damping[j.dofadr[0]] = CLOSE_DAMPING[i] if self.data.qvel[j.dofadr[0]] < 0 else OPEN_DAMPING[i]

    def step(self, velocity=(0, 0, 0), left=None, right=None, grip=None, torso=None, head=None):
        v = np.asarray(velocity, dtype=float)
        if v.shape != (3,) or not np.isfinite(v).all() or np.any(np.abs(v) > [0.6, .6, 1.5]):
            raise ValueError('base velocity outside bounds')
        self.base_target += np.clip(v - self.base_target, -np.array([.8, .8, 3]) * DT, np.array([.8, .8, 3]) * DT)
        for side, supplied in [('left', left), ('right', right)]:
            if supplied is not None:
                q = np.asarray(supplied)
                if q.shape != (7,) or not np.isfinite(q).all():
                    raise ValueError('arm targets require seven finite values')
                limits = self.arms[side]['range']
                q = np.clip(q, limits[:, 0], limits[:, 1])
                self.target[side] += np.clip(q - self.target[side], -.08, .08)
        if grip:
            for side, opening in grip.items():
                self.grip_target[side] += float(np.clip(np.clip(opening, 0, .09) - self.grip_target[side], -.005, .005))
        if torso is not None:
            self.torso_target += float(np.clip(np.clip(torso, 0, .35) - self.torso_target, -.005, .005))
        if head is not None:
            self.head_target += np.clip(np.asarray(head) - self.head_target, -.05, .05)
        # Integrate only an actuator reference, bounded relative to the measured
        # own-base pose; never set the physical pose or read the doors to steer.
        for _ in range(self.substeps):
            pose = self.pose()
            r = self.data.xmat[self.base].reshape(3, 3)
            desired_world = r[:2, :2] @ self.base_target[:2]
            if self.base_hold is None:
                self.base_hold = pose.copy()
            self.base_hold[:2] += desired_world * self.model.opt.timestep
            self.base_hold[2] += self.base_target[2] * self.model.opt.timestep
            delta = self.base_hold - pose
            delta[2] = math.atan2(math.sin(delta[2]), math.cos(delta[2]))
            delta = np.clip(delta, [-.06, -.06, -.10], [.06, .06, .10])
            self.base_hold = pose + delta
            force_world = 2000 * delta[:2] + 600 * (desired_world - self.data.qvel[:2])
            local = r[:2, :2].T @ force_world
            norm = np.linalg.norm(local)
            if norm > 250:
                local *= 250 / norm
            ground = self.model.geom('ground').id
            grounded = any((c.geom1 == ground and c.geom2 in self.support_geoms) or (c.geom2 == ground and c.geom1 in self.support_geoms) for c in self.data.contact)
            for i, name in enumerate(['drive_x', 'drive_y']):
                self.data.ctrl[self.model.actuator(name).id] = local[i] if grounded else 0
            self.data.ctrl[self.model.actuator('drive_yaw').id] = float(np.clip(800 * delta[2] + 90 * (self.base_target[2] - self.data.qvel[5]), -120, 120)) if grounded else 0
            for side, arm in self.arms.items():
                torque = ARM_KP * (self.target[side] - self.data.qpos[arm['q']]) + self.data.qfrc_bias[arm['v']]
                self.data.ctrl[arm['a']] = torque  # total P+D+feedforward is clipped by actuator forcerange
                for j in self.fingers[side]:
                    effort = 1500 * (self.grip_target[side] / 2 - self.data.qpos[j.qposadr[0]])
                    self.data.ctrl[self.model.actuator(j.name).id] = effort
            for name, target, kp, kd, limit in [('torso_lift_joint', self.torso_target, 50000, 400, 500),
                                               ('head_1_joint', self.head_target[0], 20, 2, 5.197),
                                               ('head_2_joint', self.head_target[1], 20, 2, 5.197)]:
                j = self.model.joint(name); q, d = j.qposadr[0], j.dofadr[0]
                self.data.ctrl[self.model.actuator(name).id] = np.clip(kp * (target - self.data.qpos[q]) - kd * self.data.qvel[d] + self.data.qfrc_bias[d], -limit, limit)
            # Decorative wheel rotations are still finite-effort actuated. Their
            # low lateral friction represents the omni rollers, not a locked base.
            for j in [self.model.joint(n) for n in ['wheel_front_left_joint', 'wheel_front_right_joint', 'wheel_rear_left_joint', 'wheel_rear_right_joint']]:
                rate = (self.base_target[0] + (-1 if 'left' in j.name else 1) * .223175 * self.base_target[2]) / .0762
                self.data.ctrl[self.model.actuator(j.name).id] = np.clip(.3 * (rate - self.data.qvel[j.dofadr[0]]), -4, 4)
            self.apply_latches()
            mujoco.mj_step(self.model, self.data)
            if self.observe_substep is not None:
                self.observe_substep(self)
        self.tick += 1
        self.actions.append({'velocity': v.tolist(), 'left': None if left is None else list(left),
                             'right': None if right is None else list(right), 'grip': grip,
                             'torso': torso, 'head': None if head is None else list(head)})
        return self.tick

    def ik(self, side, position, rotation=None, seed=None, iterations=70, point_offset=None, axis_target=None):
        arm = self.arms[side]
        d = self.ik_data
        d.qpos[:] = self.data.qpos
        q = np.asarray(seed if seed is not None else self.target[side]).copy()
        limits = arm['range']
        jp, jr = np.zeros((3, self.model.nv)), np.zeros((3, self.model.nv))
        for _ in range(iterations):
            d.qpos[arm['q']] = q
            mujoco.mj_kinematics(self.model, d)
            mujoco.mj_comPos(self.model, d)
            point = d.site_xpos[arm['tcp']].copy()
            if point_offset is not None:
                point += d.site_xmat[arm['tcp']].reshape(3, 3) @ point_offset
            error = np.asarray(position) - point
            mujoco.mj_jac(self.model, d, jp, jr, point, self.model.site_bodyid[arm['tcp']])
            jac = jp[:, arm['v']]
            if rotation is not None:
                current = d.site_xmat[arm['tcp']].reshape(3, 3)
                angular = sum(np.cross(current[:, i], rotation[:, i]) for i in range(3)) / 2
                error = np.r_[error, .4 * angular]
                jac = np.vstack([jac, .4 * jr[:, arm['v']]])
            elif axis_target is not None:
                current_axis = d.site_xmat[arm['tcp']].reshape(3, 3)[:, 0]
                angular = np.cross(current_axis, axis_target)
                error = np.r_[error, .4 * angular]
                projection = np.eye(3) - np.outer(current_axis, current_axis)
                jac = np.vstack([jac, .4 * projection @ jr[:, arm['v']]])
            dq = jac.T @ np.linalg.solve(jac @ jac.T + .0002 * np.eye(len(error)), error)
            q = np.clip(q + np.clip(dq, -.15, .15), limits[:, 0] + .002, limits[:, 1] - .002)
            if np.linalg.norm(error) < .001:
                break
        return q, float(np.linalg.norm(np.asarray(position) - point))
