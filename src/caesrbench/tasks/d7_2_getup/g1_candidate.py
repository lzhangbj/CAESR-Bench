"""Unitree G1 with articulated hands, selected by the user after visual review.

Uses pinned Menagerie geometry and native finite-force position actuators.
No old standing assistance or coordinated-leg target filter is imported.
"""
from types import SimpleNamespace
import xml.etree.ElementTree as ET
import mujoco as mj
import numpy as np
from .assets import resolve
from .actuation import JointServo


class NativeServo(JointServo):
    def __init__(self, model):
        self.jids=model.actuator_trnid[:,0].copy()
        self.names=tuple(model.joint(int(j)).name for j in self.jids)
        self.qadr=model.jnt_qposadr[self.jids].copy();self.vadr=model.jnt_dofadr[self.jids].copy()
        self.limits=model.jnt_range[self.jids].copy()
        if not np.all(model.jnt_actfrclimited[self.jids]):raise ValueError('Finite joint effort limits required')
        effort=np.minimum(-model.jnt_actfrcrange[self.jids,0],model.jnt_actfrcrange[self.jids,1])
        if np.any(effort<=0):raise ValueError('Invalid effort limit')
        # Published task target slew, not a hardware joint-speed claim.
        slew=np.array([2. if 'hand_' in n else 1.5 for n in self.names])
        self.parameters=SimpleNamespace(kp=model.actuator_gainprm[:,0].copy(),kd=-model.actuator_biasprm[:,2].copy(),effort=effort,slew=slew)
        self.target=None;self.last_torque=np.zeros(model.nu);self.saturated=np.zeros(model.nu,dtype=bool)

    def apply(self,data,requested,dt):
        self.target+=np.clip(requested-self.target,-self.parameters.slew*dt,self.parameters.slew*dt)
        data.qfrc_applied[:]=0.;data.xfrc_applied[:]=0.;data.ctrl[:]=self.target

    def refresh(self,data):
        self.last_torque=data.qfrc_actuator[self.vadr].copy()
        self.saturated=np.abs(data.actuator_force)>self.parameters.effort+1e-9


def load_g1(asset_root=None,dt=.001):
    if mj.__version__!='3.3.2':raise RuntimeError('MuJoCo 3.3.2 required')
    source=resolve(asset_root);root=ET.parse(source/'g1_with_hands.xml').getroot()
    root.find('compiler').set('meshdir',str(source/'assets' if (source/'assets').is_dir() else source))
    option=root.find('option');option.set('timestep',str(dt));option.set('iterations','50')
    world=root.find('worldbody')
    ET.SubElement(world,'geom',name='ground',type='plane',size='0 0 .05',contype='2',conaffinity='4',friction='.6 .005 .0001',solref='.003 1',solimp='.9 .95 .001 .5 2')
    for i,g in enumerate(world.iter('geom')):
        if g.get('name')=='ground':continue
        g.set('name',g.get('name',f'g1_geom_{i:03d}'))
        if g.get('class')=='visual':
            g.set('contype','4');g.set('conaffinity','2');g.set('condim','3');g.set('friction','.6 .005 .0001');g.set('solref','.003 1');g.set('solimp','.9 .95 .001 .5 2')
        else:
            g.set('contype','1');g.set('conaffinity','1')
            g.set('solref','.003 1');g.set('solimp','.9 .95 .001 .5 2')
    # Static room boxes match the visual backdrop; contact with walls cannot
    # count as unsupported standing. Append after original geom naming.
    from .room_layout import ROOM_BOXES
    for name,position,dimensions,_ in ROOM_BOXES:
        ET.SubElement(world,'geom',name=name,type='box',
            pos=' '.join(map(str,position)),size=' '.join(str(v/2) for v in dimensions),
            group='4',contype='2',conaffinity='4',friction='.6 .005 .0001',
            solref='.003 1',solimp='.9 .95 .001 .5 2')
    torso=next(b for b in world.iter('body') if b.get('name')=='torso_link')
    pitch=np.deg2rad(10.)
    ET.SubElement(torso,'camera',name='head_rgb',pos='.06 0 .39',xyaxes=f'0 -1 0 {np.sin(pitch)} 0 {np.cos(pitch)}',fovy=str(np.rad2deg(2*np.arctan(.75))))
    # Explicit ideal sensor model, named consistently across candidates.
    for sensor in root.find('sensor'):
        sensor.attrib.pop('noise',None)
        if sensor.get('name')=='imu-pelvis-angular-velocity':sensor.set('name','imu_ang_vel')
        if sensor.get('name')=='imu-pelvis-linear-acceleration':sensor.set('name','imu_lin_acc')
    model=mj.MjModel.from_xml_string(ET.tostring(root,encoding='unicode'))
    servo=NativeServo(model)
    default=np.clip(model.key_qpos[0,servo.qadr],servo.limits[:,0],servo.limits[:,1])
    model.key_qpos[0,servo.qadr]=default;model.key_ctrl[0]=default
    return model,servo,default


def settle_g1(model,data,servo,seconds=5.):
    """Passive pre-episode settling: disable native actuators, retain joint friction."""
    flag=int(model.opt.disableflags)
    model.opt.disableflags=flag|int(mj.mjtDisableBit.mjDSBL_ACTUATION)
    try:
        for _ in range(round(seconds/model.opt.timestep)):
            data.qfrc_applied[:]=0.;data.qfrc_applied[servo.vadr]=-2*data.qvel[servo.vadr]
            mj.mj_step(model,data)
            if np.any(data.warning.number):raise RuntimeError('Invalid G1 settling fixture')
    finally:model.opt.disableflags=flag
    data.qfrc_applied[:]=0.
    servo.initialize(np.clip(data.qpos[servo.qadr],servo.limits[:,0],servo.limits[:,1]));data.ctrl[:]=servo.target
    mj.mj_forward(model,data);servo.refresh(data)
