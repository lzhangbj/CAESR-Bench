"""First review scene: free-base G1, low platform, offset-COM box and shelf.

This is maintainer development code, not the final public task interface.
No attachment, base fixing, task-specific grasp or external stabilizing force.
"""
from dataclasses import asdict, dataclass
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from .robot import RobotWorld, robot_xml, PHYSICS_DT, CONTROL_DT


@dataclass(frozen=True)
class SceneSpec:
    instrumented: bool = False
    physics_dt: float = .002
    box_mass: float = 4.0
    box_half_size: tuple = (.09, .15, .09)
    box_position: tuple = (.29, 0., .741)
    box_com: tuple = (0., .025, 0.)
    platform_top: float = .65
    platform_near_edge: float = .165
    shelf_top: float = 1.08
    shelf_front: float = .43
    lip_height: float = .025
    solver_cone: str = 'pyramidal'
    solver_impratio: float = 1.


def camera(world, name, position, target, fovy=48):
    position, target = np.array(position), np.array(target)
    z = position-target; z /= np.linalg.norm(z)
    x = np.cross([0., 0., 1.], z); x /= np.linalg.norm(x)
    y = np.cross(z, x)
    ET.SubElement(world, 'camera', name=name, pos=' '.join(map(str, position)),
                  xyaxes=' '.join(map(str, np.r_[x, y])), fovy=str(fovy))


def make_xml(spec=SceneSpec(), asset_root=None):
    root = ET.fromstring(robot_xml(asset_root))
    root.set('model', 'd82-heavy-lift-review-v2')
    if spec.physics_dt not in (.002,.001,.0005):
        raise ValueError('Unsupported integration step')
    root.find('option').set('timestep',str(spec.physics_dt))
    root.find('option').set('cone',spec.solver_cone)
    root.find('option').set('impratio',str(spec.solver_impratio))
    world = root.find('worldbody')
    world.remove(world.find("camera[@name='review_side']"))
    world.find("geom[@name='ground']").set('rgba', '.14 .19 .21 1')
    def box(name, pos, size, rgba):
        return ET.SubElement(world, 'geom', name=name, type='box',
                             pos=' '.join(map(str,pos)), size=' '.join(map(str,size)),
                             rgba=rgba, friction='.6 .005 .0001')
    # A single fixed rack carries both shelves. No separate legs in knee space.
    platform_back = spec.shelf_front + .33
    platform_center = (spec.platform_near_edge + platform_back) / 2
    platform_half = (platform_back - spec.platform_near_edge) / 2
    box('platform', (platform_center,0,spec.platform_top-.02), (platform_half,.215,.02), '.25 .34 .38 1')
    box('platform_rear_crossmember', (spec.shelf_front+.30,0,spec.platform_top-.065),
        (.025,.415,.025), '.23 .31 .34 1')
    sx = spec.shelf_front+.18
    box('shelf_deck', (sx,0,spec.shelf_top-.02), (.18,.36,.02), '.29 .43 .45 1')
    box('shelf_front_lip', (spec.shelf_front+.008,0,spec.shelf_top+spec.lip_height/2),
        (.008,.36,spec.lip_height/2), '.94 .52 .16 1')
    for y in (-.39,.39):
        box('shelf_post_'+('left' if y>0 else 'right'),(sx+.12,y,.58),(.025,.025,.58),'.23 .31 .34 1')
        box('shelf_anchor_'+('left' if y>0 else 'right'),(sx+.12,y,.008),(.055,.055,.008),'.13 .18 .2 1')
    box('shelf_back', (sx+.19,0,spec.shelf_top+.11),(.01,.41,.11),'.21 .32 .35 1')
    body=ET.SubElement(world,'body',name='load_box',pos=' '.join(map(str,spec.box_position)))
    ET.SubElement(body,'freejoint',name='load_free')
    # A rigid mass distribution offset in y. Its inertia about COM is explicitly
    # declared, positive and satisfies triangle inequalities; no hidden forces.
    h=np.array(spec.box_half_size)
    inertia=spec.box_mass/3*np.array([h[1]**2+h[2]**2,h[0]**2+h[2]**2,h[0]**2+h[1]**2])
    ET.SubElement(body,'inertial',pos=' '.join(map(str,spec.box_com)),mass=str(spec.box_mass),
                  diaginertia=' '.join(map(str,inertia)))
    ET.SubElement(body,'geom',name='load_surface',type='box',size=' '.join(map(str,h)),
                  rgba='.87 .48 .17 1',friction='.8 .005 .0001',condim='4')
    camera(world,'review', (-1.2,-2.1,1.55),(.28,0,.76),42)
    camera(world,'review_side',(0.,-3.2,1.25),(.25,0,.76))
    torso=world.find(".//body[@name='torso_link']")
    for side,y in [('left',.032),('right',-.032)]:
        ET.SubElement(torso,'camera',name='head_'+side,pos=f'.065 {y} .39',
                      xyaxes='0 -1 0 .342 0 .94',fovy='65')
    if spec.instrumented:
        from .sensors import augment_xml
        augment_xml(root)
    for k in root.find('keyframe'):
        k.set('qpos',k.get('qpos')+' '+' '.join(map(str,spec.box_position))+' 1 0 0 0')
    return ET.tostring(root,encoding='unicode')


class LiftWorld(RobotWorld):
    def __init__(self, spec=SceneSpec(), asset_root=None):
        if mj.__version__ != '3.3.2':
            raise RuntimeError('MuJoCo 3.3.2 required')
        self.spec=spec
        self.xml=make_xml(spec,asset_root)
        self.model=mj.MjModel.from_xml_string(self.xml)
        self.data=mj.MjData(self.model)
        self.joints=self.model.actuator_trnid[:,0].copy()
        self.qadr=self.model.jnt_qposadr[self.joints].copy()
        self.vadr=self.model.jnt_dofadr[self.joints].copy()
        self.names=tuple(self.model.joint(int(j)).name for j in self.joints)
        self.feet=np.array([self.model.site(s+'_foot').id for s in ('left','right')])
        self.limits=self.model.jnt_range[self.joints].copy()
        self.force_limits=self.model.jnt_actfrcrange[self.joints].copy()
        self.home=np.clip(self.model.key_qpos[0,self.qadr],self.limits[:,0],self.limits[:,1])
        self.model.key_qpos[0,self.qadr]=self.home
        self.model.key_ctrl[0]=self.home
        self.speed=np.array([2. if 'hand_' in n else 1.5 for n in self.names])
        self.reset()

    def step(self, targets, *, on_substep=None):
        # on_substep is trusted scorer instrumentation, never exposed to agents.
        targets=np.asarray(targets,dtype=float)
        if targets.shape!=self.target.shape or not np.isfinite(targets).all():
            raise ValueError('Finite joint target vector required')
        if np.any(targets<self.limits[:,0]) or np.any(targets>self.limits[:,1]):
            raise ValueError('Joint target outside published range')
        dt=float(self.model.opt.timestep)
        for _ in range(round(CONTROL_DT/dt)):
            delta=targets-self.target
            fraction=min(1.,float(np.min(self.speed[:12]*dt/np.maximum(np.abs(delta[:12]),1e-12))))
            self.target[:12]+=delta[:12]*fraction
            self.target[12:]+=np.clip(delta[12:],-self.speed[12:]*dt,self.speed[12:]*dt)
            self.data.ctrl[:]=self.target
            self.data.xfrc_applied[:]=0
            self.data.qfrc_applied[:]=0
            mj.mj_step(self.model,self.data)
            if not np.isfinite(self.data.qpos).all() or np.any(self.data.warning.number):
                raise RuntimeError('Invalid numerical simulation')
            if on_substep is not None:on_substep(self)
        self.ticks+=1
        mj.mj_forward(self.model,self.data)

    def metadata(self):
        return dict(scene=asdict(self.spec),mujoco=mj.__version__,physics_dt=self.spec.physics_dt,
                    robot_mass=float(self.model.body_mass.sum()-self.spec.box_mass),
                    actuators=self.model.nu,stage='physical_scene',
                    success_evidence='Scene metadata does not establish task success; see the scored replay report')
