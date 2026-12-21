"""Maintainer candidate loader. No inference runtime or policy weights required.

Mesh-floor model is still an experimental asset; primitive self contacts are
not yet qualified. This module is not the isolated public gateway.
"""
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import mujoco as mj
import numpy as np
from scipy.spatial.transform import Rotation

from .actuation import JointServo, MotorParameters


def load_candidate(model_path, motor_spec_path, dt=.001):
    if mj.__version__ != '3.3.2':
        raise RuntimeError('MuJoCo 3.3.2 is required')
    tree = ET.parse(model_path)
    root = tree.getroot()
    head = next(b for b in root.iter('body') if b.get('name') == 'neck_pitch_link')
    # Candidate head-surface mount; physical packaging/occlusion remains under review.
    pitch = np.deg2rad(10.)
    ET.SubElement(head, 'camera', name='head_rgb', pos='.098 0 .07',
                  xyaxes=f'0 -1 0 {np.sin(pitch)} 0 {np.cos(pitch)}',
                  fovy=str(np.rad2deg(2*np.arctan(.75))))
    model = mj.MjModel.from_xml_string(ET.tostring(root, encoding='unicode'))
    model.opt.timestep = dt
    model.opt.iterations = 50
    mask = (model.geom_type == mj.mjtGeom.mjGEOM_MESH) | (model.geom_type == mj.mjtGeom.mjGEOM_PLANE)
    model.geom_solref[mask] = [.003, 1.]
    model.geom_solimp[mask] = [.9, .95, .001, .5, 2.]
    spec = json.loads(Path(motor_spec_path).read_text())
    names = tuple(spec['action']['joint_order'])
    groups = []
    for name in names:
        matches = [g for g in spec['pd_gains'].values() if any(re.fullmatch(p, name) for p in g['joints'])]
        if len(matches) != 1:
            raise ValueError('Ambiguous motor configuration: ' + name)
        groups.append(matches[0])
    values = {key: np.array([g[key] for g in groups]) for key in ('kp', 'kd', 'effort_limit', 'peak_torque', 'velocity_limit')}
    servo = JointServo(model, names, MotorParameters(values['kp'], values['kd'], values['effort_limit'], values['peak_torque'], values['velocity_limit'], values['velocity_limit'].copy()))
    for adr, group in zip(servo.vadr, groups):
        model.dof_armature[adr] = group['armature']
        model.dof_frictionloss[adr] = group['friction']
        model.dof_damping[adr] = 0.
    default = np.array([spec['default_joint_pos'][n] for n in names])
    servo.validate(default)
    return model, servo, default


def mesh_vertices(model, data):
    """Actual render-mesh vertices in world coordinates, indexed by geom."""
    result = {}
    for g in np.flatnonzero(model.geom_type == mj.mjtGeom.mjGEOM_MESH):
        mid = model.geom_dataid[g]
        start = model.mesh_vertadr[mid]
        vertices = model.mesh_vert[start:start + model.mesh_vertnum[mid]]
        result[int(g)] = vertices @ data.geom_xmat[g].reshape(3, 3).T + data.geom_xpos[g]
    return result


def place(model, data, servo, default, posture):
    """Private fixture placement only; never an episode action."""
    if posture not in ('prone', 'supine', 'standing'):
        raise ValueError('Unknown fixture posture')
    mj.mj_resetData(model, data)
    angle = {'prone': np.pi / 2, 'supine': -np.pi / 2, 'standing': 0.}[posture]
    data.qpos[3:7] = np.roll(Rotation.from_euler('y', angle).as_quat(), 1)
    data.qpos[servo.qadr] = default
    mj.mj_forward(model, data)
    data.qpos[2] += .003 - min(v[:, 2].min() for v in mesh_vertices(model, data).values())
    mj.mj_forward(model, data)


def settle(model, data, servo, seconds=5.):
    """Dissipative pre-episode fixture settling, no pose projection."""
    for _ in range(round(seconds / model.opt.timestep)):
        data.qfrc_applied[:] = 0.
        data.qfrc_applied[servo.vadr] = -2. * data.qvel[servo.vadr]
        mj.mj_step(model, data)
        if np.any(data.warning.number):
            raise RuntimeError('Invalid settling fixture')
    data.qfrc_applied[:] = 0.
    mj.mj_forward(model, data)
    servo.initialize(np.clip(data.qpos[servo.qadr], servo.limits[:, 0], servo.limits[:, 1]))
