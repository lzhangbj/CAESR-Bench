"""Private P3 robot fixture: pinned assets, physical adapters, joint-only actuation.

No tool welds or Cartesian body forces. Candidate limits are simulation design
values, not manufacturer specifications. This is not the public task interface.
"""
from pathlib import Path
import hashlib
import json
import xml.etree.ElementTree as ET
import mujoco
import numpy as np
from .scene import build_xml, RUNTIME, vec, camera

_STAGED_ASSETS = Path(__file__).with_name('assets')
ASSETS = _STAGED_ASSETS if (_STAGED_ASSETS/'manifest.json').is_file() else Path(__file__).resolve().parents[4]/'data/c3/d71/robot_assets'
ARM_HOME = np.array([-1., -.5, 0., -2., 0., 1.7, -.7853])
HAND_HOME = np.array([0., .15, .15, .15] * 3 + [.5, .2, .15, .15])


def verify_assets(path):
    manifest = json.loads((path / 'manifest.json').read_text())
    for name, digest in manifest['files'].items():
        if hashlib.sha256((path / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f'Robot asset hash mismatch: {name}')
    return manifest


def prefixed(path, prefix):
    root = ET.parse(path).getroot()
    meshdir = path.parent / root.find('compiler').get('meshdir', '.')
    for mesh in root.findall('./asset/mesh'):
        mesh.set('name', mesh.get('name', Path(mesh.get('file')).stem))
        mesh.set('file', str((meshdir / mesh.get('file')).resolve()))
    refs = {'name', 'class', 'childclass', 'mesh', 'material', 'joint', 'body1', 'body2'}
    for element in root.iter():
        for key in refs & element.attrib.keys():
            element.set(key, prefix + element.get(key))
    return root


def robot_xml(assets=ASSETS, fixture_xml=None, right_base=(.45,-.05,0), hand_kp=3., hand_kv=.08, left_base=(-.45,-.05,0), arm_scale=1., hand_scale=1.):
    assets = Path(assets)
    verify_assets(assets)
    root = ET.fromstring(build_xml() if fixture_xml is None else fixture_xml)
    root.set('model', 'd71-dual-panda-allegro-p3-v1' if arm_scale==hand_scale==1 else 'd71-compact-custom-v1')
    # P2 probes held the pushrod in the air. Real robot starts with it on its rest.
    if fixture_xml is None:
        root.find("./worldbody/body[@name='pushrod']").set('pos', '-.16 -.20 .021')
    for section in ('asset', 'actuator', 'contact', 'sensor'):
        if root.find(section) is None:
            ET.SubElement(root, section)
    for side, base, quat in [('left', left_base, [1, 0, 0, 0]),
                             ('right', right_base, [0, 0, 0, 1])]:
        arm = prefixed(assets / 'franka_emika_panda/panda_nohand.xml', side + '_arm_')
        hand = prefixed(assets / f'wonik_allegro/{side}_hand.xml', side + '_hand_')
        if arm_scale!=1 or hand_scale!=1:
            from .compact import scale_robot_asset
            scale_robot_asset(arm,arm_scale);scale_robot_asset(hand,hand_scale)
        for source in (arm, hand):
            for section in ('default', 'asset', 'actuator', 'contact'):
                parent = source.find(section)
                if parent is not None:
                    root.find(section).extend(list(parent))
        arm_body = arm.find('./worldbody/body')
        arm_body.set('pos', vec(base)); arm_body.set('quat', vec(quat))
        attachment = arm_body.find(f".//body[@name='{side}_arm_attachment']")
        # Palm extends 95 mm backwards from its finger bases. Adapter joins its rear.
        ET.SubElement(attachment, 'geom', name=side+'_adapter', type='cylinder',
                      pos=vec((0,0,.0175*hand_scale)), size=vec((.028*hand_scale,.0175*hand_scale)), mass=str(.12*hand_scale**3), rgba='.3 .3 .3 1')
        palm = hand.find('./worldbody/body')
        palm.set('pos', vec((0,0,.13*hand_scale))); palm.set('quat', '1 0 0 0')
        ET.SubElement(palm,'site',name=side+'_wrist_load',pos=vec((0,0,-.095*hand_scale)),size=str(.001*hand_scale),rgba='0 0 0 0')
        for kind in ('force','torque'):
            ET.SubElement(root.find('sensor'),kind,name=side+'_wrist_'+kind,site=side+'_wrist_load')
        camera(palm,side+'_wrist',np.array([.12,.10,-.10])*hand_scale,np.array([.05,0,.07])*hand_scale)
        palm.find('camera').set('fovy','65')
        attachment.append(palm)
        root.find('worldbody').append(arm_body)
        for a in root.find('actuator'):
            if a.get('name', '').startswith(side+'_hand_'):
                a.set('kp',str(hand_kp*hand_scale**4));a.set('kv',str(hand_kv*hand_scale**4))
                a.set('forcelimited', 'true'); a.set('forcerange', vec((-.5*hand_scale**4,.5*hand_scale**4)))
    # Stable, explicit geom names for contacts, snapshots and renderer identities.
    for i, geom in enumerate(root.findall('.//worldbody//geom')):
        if 'name' not in geom.attrib:
            geom.set('name', f'robot_geom_{i}')
    return ET.tostring(root, encoding='unicode')


class RobotWorld:
    def __init__(self, assets=ASSETS, fixture_xml=None, right_base=(.45,-.05,0), hand_kp=3., hand_kv=.08, left_base=(-.45,-.05,0), arm_scale=1., hand_scale=1.):
        if mujoco.__version__ != RUNTIME:
            raise RuntimeError(f'Expected MuJoCo {RUNTIME}, got {mujoco.__version__}')
        self.xml = robot_xml(assets, fixture_xml=fixture_xml, right_base=right_base,hand_kp=hand_kp,hand_kv=hand_kv,left_base=left_base,arm_scale=arm_scale,hand_scale=hand_scale)
        self.model = mujoco.MjModel.from_xml_string(self.xml)
        self.data = mujoco.MjData(self.model)
        m, d = self.model, self.data
        self.qadr = m.jnt_qposadr[m.actuator_trnid[:, 0]]
        self.dadr = m.jnt_dofadr[m.actuator_trnid[:, 0]]
        self.slew = np.array([1. if '_hand_' in m.actuator(i).name else .5 for i in range(m.nu)])
        self.groups = {side: {kind: np.array([i for i in range(m.nu) if m.actuator(i).name.startswith(side+'_'+kind+'_')])
                             for kind in ('arm', 'hand')} for side in ('left', 'right')}
        for side in self.groups:
            for kind, q in [('arm', ARM_HOME), ('hand', HAND_HOME)]:
                ids = self.groups[side][kind]
                d.qpos[self.qadr[ids]] = q; d.ctrl[ids] = q
        mujoco.mj_forward(m, d)

    def step(self, target):
        target = np.asarray(target, dtype=float)
        if target.shape != (self.model.nu,) or not np.isfinite(target).all():
            raise ValueError('Expected finite joint target for every actuator')
        target = np.clip(target, *self.model.actuator_ctrlrange.T)
        limit = self.slew * self.model.opt.timestep
        self.data.ctrl[:] += np.clip(target - self.data.ctrl, -limit, limit)
        mujoco.mj_step(self.model, self.data)
