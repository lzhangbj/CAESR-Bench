# Reused from d7_2_handwheel/scene.py; isolated runtime copy, original asset provenance retained.
"""Native free-base G1 on flat ground. P2 control fixture, not yet a handwheel task.

Only accepted control ticks advance physics. No base/foot weld, pose correction,
gravity compensation body force or automatic recovery is implemented here.
"""
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from .assets import resolve

PHYSICS_DT = .002
CONTROL_DT = .05
SUBSTEPS = 25


def robot_xml(asset_root=None):
    root_path = resolve(asset_root)
    root = ET.parse(root_path / 'g1_with_hands.xml').getroot()
    root.find('compiler').set('meshdir', str(root_path / 'assets'))
    root.find('option').set('timestep', str(PHYSICS_DT))
    # Upstream specifies sensor noise. This task has deterministic noise-free instruments.
    for sensor in root.find('sensor'):
        sensor.attrib.pop('noise', None)
    world = root.find('worldbody')
    ET.SubElement(world, 'geom', name='ground', type='plane', size='5 5 .05', rgba='.35 .35 .35 1')
    ET.SubElement(world, 'camera', name='review_side', pos='2 -3 1.6', xyaxes='.832 .555 0 -.156 .234 .959')
    # Names are diagnostic/renderer bindings, not public contact object identities.
    for i, geom in enumerate(world.iter('geom')):
        if 'name' not in geom.attrib:
            geom.set('name', 'g1_geom_%03d' % i)
    return ET.tostring(root, encoding='unicode')


def make_model(asset_root=None):
    if mj.__version__ != '3.3.2':
        raise RuntimeError('D7.2 requires MuJoCo 3.3.2')
    model = mj.MjModel.from_xml_string(robot_xml(asset_root))
    # Upstream keyframe thumbs use +/-1.05 but joint limits are +/-1.0472.
    # Correct the initial fixture, not the limits or any state during execution.
    jids = model.actuator_trnid[:, 0]
    addresses = model.jnt_qposadr[jids]
    model.key_qpos[0, addresses] = np.clip(model.key_qpos[0, addresses],
                                         model.jnt_range[jids, 0], model.jnt_range[jids, 1])
    model.key_ctrl[0] = model.key_qpos[0, addresses]
    return model


class RobotWorld:
    def __init__(self, asset_root=None):
        self.model = make_model(asset_root)
        self.data = mj.MjData(self.model)
        self.joints = self.model.actuator_trnid[:, 0].copy()
        self.qadr = self.model.jnt_qposadr[self.joints].copy()
        self.vadr = self.model.jnt_dofadr[self.joints].copy()
        self.names = tuple(mj.mj_id2name(self.model, mj.mjtObj.mjOBJ_JOINT, int(j)) for j in self.joints)
        self.feet = np.array([mj.mj_name2id(self.model, mj.mjtObj.mjOBJ_SITE, s + '_foot') for s in ('left', 'right')])
        self.home = self.model.key_qpos[0, self.qadr].copy()
        self.limits = self.model.jnt_range[self.joints].copy()
        self.force_limits = self.model.jnt_actfrcrange[self.joints].copy()
        self.speed = np.array([2. if 'hand_' in name else 1.5 for name in self.names])
        self.reset()

    def reset(self):
        """Maintainer-only fixture reset, not an agent endpoint."""
        mj.mj_resetDataKeyframe(self.model, self.data, 0)
        mj.mj_forward(self.model, self.data)
        self.target = self.home.copy()
        self.ticks = 0

    def step(self, targets, *, diagnostic_force=None):
        targets = np.asarray(targets, dtype=float)
        if targets.shape != self.target.shape or not np.isfinite(targets).all():
            raise ValueError('Finite joint target vector required')
        if np.any(targets < self.limits[:, 0]) or np.any(targets > self.limits[:, 1]):
            raise ValueError('Joint target outside published range')
        force = np.zeros(6) if diagnostic_force is None else np.asarray(diagnostic_force, dtype=float)
        if force.shape != (6,) or not np.isfinite(force).all():
            raise ValueError('Diagnostic force must be a finite 6-vector')
        torso = mj.mj_name2id(self.model, mj.mjtObj.mjOBJ_BODY, 'torso_link')
        for _ in range(SUBSTEPS):
            # Coordinate the leg target ramp. Independent clipping distorts a
            # valid foot-preserving leg pose when knees need larger changes.
            delta = targets - self.target
            fraction = min(1., float(np.min(self.speed[:12] * PHYSICS_DT / np.maximum(np.abs(delta[:12]), 1e-12))))
            self.target[:12] += delta[:12] * fraction
            self.target[12:] += np.clip(delta[12:], -self.speed[12:] * PHYSICS_DT, self.speed[12:] * PHYSICS_DT)
            self.data.ctrl[:] = self.target
            self.data.xfrc_applied[torso] = force
            mj.mj_step(self.model, self.data)
            if not np.isfinite(self.data.qpos).all() or np.any(self.data.warning.number):
                self.data.xfrc_applied[:] = 0
                raise RuntimeError('Invalid numerical simulation')
        self.data.xfrc_applied[:] = 0
        self.ticks += 1
        mj.mj_forward(self.model, self.data)

    def diagnostics(self):
        d = self.data
        return dict(tick=self.ticks, time_s=float(d.time), base=d.qpos[:7].tolist(),
                    base_velocity=d.qvel[:6].tolist(), feet=d.site_xpos[self.feet].tolist(),
                    force=d.qfrc_actuator[self.vadr].tolist(), ncon=int(d.ncon))
