"""D8.1 review prototype: elastic cable, open guides and a physical bayonet.

MuJoCo owns all motion. The cable-to-plug weld is a permanent manufactured
connection present at construction, never a grasp. No contact-triggered locks.
"""
from dataclasses import dataclass, asdict
from pathlib import Path
import hashlib
import json
import math
import xml.etree.ElementTree as ET
import mujoco
import numpy as np

RUNTIME = '3.3.2'
VERSION = 'd81-parallel-gripper-v4'
ROOT = Path(__file__).resolve().parents[4]
ASSETS = Path(__file__).with_name('assets')
if not ASSETS.is_dir():
    ASSETS = ROOT / 'data/d8/assets/panda'


@dataclass(frozen=True)
class Spec:
    end_effector: str = 'parallel'
    instrumented: bool = False
    cable_segments: int = 48  # 32 remains an explicit, unqualified engineering candidate.
    compact_layout: bool = True
    timestep: float = .0005
    impratio: float = 10.
    socket_height: float = .100
    bore_halfwidth: float = .0138
    keyway_halfwidth: float = .0035
    cable_radius: float = .006
    cable_density: float = 1100.
    bend_pa: float = 2e6 * (4/6)**4
    twist_pa: float = 8e5 * (4/6)**4
    guide_clearance_height: float = .022
    guide_roof_halfwidth: float = .020
    plug_grip_halfwidth: float = .020
    collar_friction_nm: float = .008


def vec(v):
    return ' '.join(f'{float(x):.10g}' for x in v)


def box(parent, name, pos, size, color='.24 .32 .39 1', **kw):
    return ET.SubElement(parent, 'geom', name=name, type='box', pos=vec(pos),
                         size=vec(size), rgba=color, **kw)


def camera(parent, name, pos, target, fovy=42):
    z = np.asarray(pos, dtype=float) - target
    z /= np.linalg.norm(z)
    x = np.cross([0., 0., 1.], z)
    if np.linalg.norm(x) < 1e-8:
        x = np.array([1., 0., 0.])
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    ET.SubElement(parent, 'camera', name=name, pos=vec(pos), xyaxes=vec([*x, *y]), fovy=str(fovy))


def guide(world, name, pos, opening=1, angle=0., spec=Spec()):
    """Channel along local X; open local +/-Y; floor, wall and roof contact."""
    body = ET.SubElement(world, 'body', name=name, pos=vec(pos), euler=f'0 0 {angle}')
    c = '.17 .48 .56 1' if name == 'guide_A' else '.72 .39 .16 1'
    box(body, name+'_foot', (0, 0, .004), (.035, .027, .004), c)
    box(body, name+'_back', (0, -opening*.019, (.008+spec.guide_clearance_height+.006)/2),
        (.025, .005, (.008+spec.guide_clearance_height+.006)/2), c)
    # Clear height = roof bottom - foot top; scale is explicit in Spec.
    box(body, name+'_roof', (0, -.004*opening, .008+spec.guide_clearance_height+.003),
        (.025, spec.guide_roof_halfwidth, .003), c)
    return body


def socket(world, x=.29, y=.13, spec=Spec()):
    z=spec.socket_height
    bore=spec.bore_halfwidth
    keyway=spec.keyway_halfwidth
    body = ET.SubElement(world, 'body', name='socket', pos=vec((x,y,z)))
    box(body, 'socket_mount', (.047,0,(z-.029)/2-z), (.018,.046,(z-.029)/2), '.19 .25 .30 1')
    # Square bore with a keyed recess at +Z. No solid convex hull fills it.
    for sign in (-1,1):
        box(body, f'socket_side_{sign}', (.035,sign*(bore+.005),0), (.010,.005,bore+.005), '.45 .5 .54 1')
    box(body,'socket_bottom',(.035,0,-bore-.004),(.010,bore,.004),'.45 .5 .54 1')
    for sign in (-1,1):
        box(body,f'socket_top_{sign}',(.035,sign*(keyway+.005),bore+.004),(.010,.005,.004),'.45 .5 .54 1')
    box(body,'socket_back',(.046,0,0),(.004,.027,.024),'.37 .42 .45 1')
    # Retaining ears at front: ring lugs pass along +/-Y, rotate behind ears to +/-Z.
    for sign in (-1,1):
        box(body,f'bayonet_ear_{sign}',(.012,0,sign*.032),(.004,.012,.004),'.8 .58 .2 1')
    box(body,'socket_mount_cap',(.047,0,-.0265),(.018,.046,.0025),'.19 .25 .30 1',mass='0')
    # Offset cantilever brackets connect the ears to the fixed socket shell,
    # leaving the central ring-lug and finger access corridors open.
    for sign in (-1,1):
        for part,pos,size in [
            ('neck',(.012,-.010,sign*.038),(.004,.002,.002)),
            ('rail',(.029,-.010,sign*.042),(.021,.002,.002)),
            ('anchor',(.046,-.010,sign*.032),(.004,.002,.008)),
        ]:
            box(body,f'ear_support_{part}_{sign}',pos,size,'.45 .5 .54 1',mass='0')
    return body


def plug(world, pos, spec=Spec()):
    body = ET.SubElement(world,'body',name='plug',pos=vec(pos))
    ET.SubElement(body,'freejoint',name='plug_free')
    ET.SubElement(body,'geom',name='plug_core',type='cylinder',pos='.014 0 0',
                  size='.013 .024',quat='.7071067812 0 .7071067812 0',mass='.04',rgba='.16 .19 .23 1')
    # The functional key stays ahead of the collar, with 1 mm axial clearance.
    box(body,'plug_key',(.0295,0,.015),(.0075,.003,.003),'.85 .8 .58 1',mass='.002')
    box(body,'plug_rear',(-.017,0,0),(.008,spec.plug_grip_halfwidth,spec.plug_grip_halfwidth),'.13 .16 .19 1',mass='.012')
    ET.SubElement(body,'geom',name='plug_collar_bearing',type='cylinder',pos='.014 0 0',
                  size='.0168 .004',quat='.7071067812 0 .7071067812 0',mass='0',rgba='.12 .14 .16 1')
    # Fixed aggregate inertial properties include the shell, key and bearing.
    # Preserve the qualified baseline rather than recomputing mass from artwork.
    ET.SubElement(body,'inertial',mass='0.054000000000000006',
                  pos='0.0074444444444444445 0 0.0005555555555555556',
                  diaginertia='2.116933333333334e-05 2.07518654622837e-05 7.009467871049642e-06',
                  quat='0.5084234919507498 0.49143214468795915 0.49143214468795915 0.5084234919507498')
    collar = ET.SubElement(body,'body',name='collar',pos='.014 0 0')
    ET.SubElement(collar,'joint',name='collar_turn',type='hinge',axis='1 0 0',
                  limited='true',range='0 1.5707963268',damping='.001',
                  frictionloss=str(spec.collar_friction_nm),armature='.00001')
    # Convex segments form an annulus rather than a solid cylinder.
    for i in range(16):
        a=2*math.pi*i/16
        box(collar,f'collar_segment_{i}',(0,.021*math.cos(a),.021*math.sin(a)),
            (.007,.004,.0043),'.68 .71 .72 1',euler=f'{a} 0 0',mass='.0015')
    for sign in (-1,1):
        box(collar,f'collar_lug_{sign}',(.007,sign*.029,0),(.003,.007,.005),'.85 .58 .16 1',mass='.002')
    box(collar,'collar_mark',(-.0075,.023,0),(.0005,.003,.004),'.95 .7 .15 1',
        contype='0',conaffinity='0',mass='.00001')
    return body


def add_cable(root, points, spec, connect_plug=False):
    world=root.find('worldbody')
    extension=root.find('extension')
    if extension is None:
        extension=ET.SubElement(root,'extension')
    ET.SubElement(extension,'plugin',plugin='mujoco.elasticity.cable')
    comp=ET.SubElement(world,'composite',type='cable',prefix='wire_',initial='none',
                      vertex=vec(np.asarray(points).ravel()))
    plugin=ET.SubElement(comp,'plugin',plugin='mujoco.elasticity.cable')
    for key,value in [('bend',spec.bend_pa),('twist',spec.twist_pa),('flat','true')]:
        ET.SubElement(plugin,'config',key=key,value=str(value))
    ET.SubElement(comp,'joint',kind='main',damping='.0001')
    ET.SubElement(comp,'geom',type='capsule',size=str(spec.cable_radius),
                  density=str(spec.cable_density),rgba='.92 .48 .10 1',condim='3',
                  friction='.45 .002 .0001',solref='.002 1',solimp='.95 .99 .001')
    # Capsules overlap along a continuous thick rod. MuJoCo already excludes
    # immediate neighbors; exclude second neighbors only when their straight-rest
    # endpoint gap is smaller than the diameter. Distant self-contact remains on.
    lengths=np.linalg.norm(np.diff(np.asarray(points),axis=0),axis=1)
    names=['wire_B_first']+[f'wire_B_{i}' for i in range(1,len(lengths)-1)]+['wire_B_last']
    for i in range(len(lengths)-2):
        if lengths[i+1] < 2*spec.cable_radius:
            ET.SubElement(root.find('contact'),'exclude',body1=names[i],body2=names[i+2])
    if connect_plug:
        equality=ET.SubElement(root,'equality')
        ET.SubElement(equality,'weld',name='manufactured_cable_plug_joint',body1='wire_B_last',body2='plug',
                      solref='.004 1',solimp='.95 .99 .001')
        # The manufactured junction overlaps the plug strain-relief material.
        # Exclude only this permanent joined pair, not cable/hand/guide contacts.
        ET.SubElement(root.find('contact'),'exclude',body1='wire_B_last',body2='plug')


def base(spec=Spec()):
    r=ET.Element('mujoco',model=VERSION)
    ET.SubElement(r,'compiler',angle='radian',autolimits='true')
    ET.SubElement(r,'option',timestep=str(spec.timestep),integrator='implicitfast',solver='Newton',
                  impratio=str(spec.impratio),iterations='80',tolerance='1e-10',cone='elliptic',gravity='0 0 -9.81')
    default=ET.SubElement(r,'default')
    ET.SubElement(default,'geom',friction='.5 .003 .0001',condim='4',solref='.002 1',
                  solimp='.95 .99 .001',density='800')
    ET.SubElement(default,'joint',damping='.001')
    w=ET.SubElement(r,'worldbody')
    box(w,'workbench',(0,0,-.025),(.68,.47,.025),'.19 .24 .28 1')
    # Flush visual inlay: workbench owns the identical contact surface.
    box(w,'task_board',(0,0,-.004),(.35,.24,.004),'.68 .72 .71 1',contype='0',conaffinity='0')
    camera(w,'review',(.85,-1.08,1.05),np.array([0.,0.,.08]),45)
    camera(w,'detail',(.48,-.68,.62),np.array([0.,0.,.03]),42)
    camera(w,'top',(0,-.001,.95),np.array([0.,0.,0.]),44)
    camera(w,'connector',(.12,-.20,.22),np.array([.295,.13,.035]),38)
    for section in ('asset','actuator','contact','sensor'):
        ET.SubElement(r,section)
    return r


def build_xml(mode='full', spec=Spec(), robots=False):
    r=base(spec);w=r.find('worldbody')
    if mode=='guide':
        guide(w,'guide_A',(0,0,0),opening=1,spec=spec)
        points=np.column_stack([np.linspace(-.18,.18,41),np.full(41,.045),np.full(41,.015)])
        add_cable(r,points,spec)
    elif mode=='connector':
        socket(w,spec=spec)
        plug(w,(.215,.13,spec.socket_height),spec)
    else:
        guide(w,'guide_A',(-.12,.015 if spec.compact_layout else .075,0),opening=1,angle=.45,spec=spec)
        guide(w,'guide_B',(.075,-.05 if spec.compact_layout else -.025,0),opening=-1,angle=-.4,spec=spec)
        socket(w,y=.06 if spec.compact_layout else .13,spec=spec)
        if spec.cable_segments not in (32, 48):
            raise ValueError('Use 48 default segments or the explicit unqualified 32-segment candidate')
        t=np.linspace(0,1,spec.cable_segments+1)
        # Keep total manufactured centreline length across discretizations.
        original=np.linspace(0,1,49)
        length=float(np.linalg.norm(np.diff(np.c_[.49*original,.073*np.sin(4*np.pi*original)],axis=0),axis=1).sum())
        lo,hi=.05,.10
        for _ in range(50):
            amplitude=(lo+hi)/2
            candidate=float(np.linalg.norm(np.diff(np.c_[.49*t,amplitude*np.sin(4*np.pi*t)],axis=0),axis=1).sum())
            if candidate<length:lo=amplitude
            else:hi=amplitude
        points=np.column_stack([-.29+.49*t,-.13+(.073 if spec.cable_segments==48 else (lo+hi)/2)*np.sin(4*np.pi*t),np.full(len(t),.045)])
        plug(w,(points[-1,0]+.025,points[-1,1],points[-1,2]),spec)
        # Capsule end-cap volume depends on segment count; preserve total mass.
        from dataclasses import replace
        radius=spec.cable_radius
        mass_scale=(length+48*4*radius/3)/(length+spec.cable_segments*4*radius/3)
        add_cable(r,points,replace(spec,cable_density=spec.cable_density*mass_scale),True)
        box(w,'source_clamp',(-.296,-.13,.0225),(.006,.012,.0225),'.2 .27 .31 1')
    if robots:
        add_robots(r, spec.end_effector)
        if spec.instrumented:add_instruments(r)
    return ET.tostring(r,encoding='unicode')


def add_instruments(root):
    """Massless RGB calibration and own-hand load sensors; no dynamics changes."""
    world=root.find('worldbody');sensors=root.find('sensor')
    for side,offset in [('left',-.032),('right',.032)]:
        camera(world,'table_'+side,(offset,-.60,.68),np.array([offset+.02,.03,.035]),55)
        palm=root.find(".//body[@name='"+side+"_hand_palm']")
        camera(palm,'wrist_'+side,(.020,0,.0151),np.array([0.,0.,.065]),75)
        ET.SubElement(palm,'site',name=side+'_wrist_load',pos='0 0 0',size='.002',group='4')
        for kind in ['force','torque']:
            ET.SubElement(sensors,kind,name=side+'_wrist_'+kind,site=side+'_wrist_load')


def prefixed_asset(path,prefix):
    root=ET.parse(path).getroot()
    meshdir=path.parent/root.find('compiler').get('meshdir','.')
    for mesh in root.findall('./asset/mesh'):
        mesh.set('name',mesh.get('name',Path(mesh.get('file')).stem))
        mesh.set('file',str((meshdir/mesh.get('file')).resolve()))
    for el in root.iter():
        for key in {'name','class','childclass','mesh','material','joint','body1','body2'} & el.attrib.keys():
            el.set(key,prefix+el.get(key))
    return root


def add_parallel_gripper(root, attachment, side):
    """Custom benchmark parallel jaws, not a calibrated commercial gripper.

    Two independently bounded prismatic joints. Gap = q_left + q_right;
    1..80 mm opening, finite 10 N per jaw, no grasp state machine.
    """
    palm=ET.SubElement(attachment,'body',name=side+'_hand_palm',pos='0 0 .06')
    box(palm,side+'_hand_housing',(0,0,0),(.025,.047,.015),'.20 .25 .30 1',mass='.25')
    ET.SubElement(palm,'site',name=side+'_grasp_center',pos='0 0 .065',size='.002',group='4')
    for sign,label in [(1,'positive'),(-1,'negative')]:
        name=side+'_hand_'+label
        finger=ET.SubElement(palm,'body',name=name,pos=vec((0,sign*.001,0)))
        ET.SubElement(finger,'joint',name=name,type='slide',axis=vec((0,sign,0)),
                      range='.0005 .04',damping='1',armature='.001')
        box(finger,name+'_pad',(0,0,.045),(.004,.001,.025),'.60 .66 .69 1',
            mass='.03',friction='.8 .003 .0001',condim='4')
        box(finger,name+'_root',(0,0,.0175),(.004,.001,.0025),'.60 .66 .69 1',mass='0')
        # Aggregate slide/finger inertia remains the qualified v3 value. Extra
        # contact geometry completes the mechanical link; it does not add mass.
        ET.SubElement(finger,'inertial',mass='.03',pos='0 0 .045',
                      diaginertia='6.260000000000001e-6 6.4100000000000005e-6 1.7e-7')
        ET.SubElement(root.find('actuator'),'position',name=name,joint=name,kp='2000',kv='10',
                      ctrlrange='.0005 .04',forcelimited='true',forcerange='-10 10')
    # The opposing pads are separated by the mechanical jaw stops. Avoid the
    # degenerate coplanar thin-box self-contact seen with zero jaw clearance.
    ET.SubElement(root.find('contact'),'exclude',body1=side+'_hand_positive',body2=side+'_hand_negative')


def add_robots(root, end_effector):
    if end_effector not in ('parallel', 'allegro'):raise ValueError(end_effector)
    manifest=json.loads((ASSETS/'manifest.json').read_text())
    for name,digest in manifest['files'].items():
        if hashlib.sha256((ASSETS/name).read_bytes()).hexdigest()!=digest:
            raise ValueError('Robot asset hash mismatch: '+name)
    for side,pos,quat in [('left',(-.46,-.10,0),(1,0,0,0)),('right',(.46,.29,0),(0,0,0,1))]:
        arm=prefixed_asset(ASSETS/'franka_emika_panda/panda_nohand.xml',side+'_arm_')
        hand=prefixed_asset(ASSETS/f'wonik_allegro/{side}_hand.xml',side+'_hand_') if end_effector=='allegro' else None
        for source in ([arm,hand] if hand is not None else [arm]):
            for section in ('default','asset','actuator','contact'):
                parent=source.find(section)
                if parent is not None:root.find(section).extend(list(parent))
        body=arm.find('./worldbody/body');body.set('pos',vec(pos));body.set('quat',vec(quat))
        attachment=body.find(f".//body[@name='{side}_arm_attachment']")
        ET.SubElement(attachment,'geom',name=side+'_adapter',type='cylinder',pos='0 0 .0175',
                      size='.028 .0175',mass='.12',rgba='.3 .3 .3 1')
        if end_effector=='parallel':
            ET.SubElement(attachment,'geom',name=side+'_adapter_bridge',type='cylinder',
                          pos='0 0 .04',size='.028 .005',mass='0',rgba='.3 .3 .3 1')
            ET.SubElement(attachment,'inertial',mass='.12',pos='0 0 .0175',
                          diaginertia='3.577e-5 3.577e-5 4.7040000000000004e-5')
        if hand is not None:
            palm=hand.find('./worldbody/body');palm.set('pos','0 0 .13');attachment.append(palm)
        else:add_parallel_gripper(root,attachment,side)
        root.find('worldbody').append(body)
        for a in root.find('actuator'):
            if hand is not None and a.get('name','').startswith(side+'_hand_'):
                a.set('kp','3');a.set('kv','.08');a.set('forcelimited','true');a.set('forcerange','-.5 .5')
    for i,g in enumerate(root.findall('./worldbody/geom')+root.findall('.//body/geom')):
        if 'name' not in g.attrib:g.set('name',f'robot_geom_{i}')


class World:
    def __init__(self, mode='full', spec=Spec(), robots=False):
        if mujoco.__version__!=RUNTIME:raise RuntimeError(f'Expected {RUNTIME}, got {mujoco.__version__}')
        self.spec=spec;self.xml=build_xml(mode,spec,robots)
        self.m=mujoco.MjModel.from_xml_string(self.xml);self.d=mujoco.MjData(self.m)
        self.qadr=self.m.jnt_qposadr[self.m.actuator_trnid[:,0]] if self.m.nu else np.array([],dtype=int)
        self.dadr=self.m.jnt_dofadr[self.m.actuator_trnid[:,0]] if self.m.nu else np.array([],dtype=int)
        if robots:
            for side in ('left','right'):
                for kind,home in [('arm',[-1.,-.5,0.,-2.,0.,1.7,-.7853]),('hand',[.04,.04] if spec.end_effector=='parallel' else [0.,.15,.15,.15]*3+[.5,.2,.15,.15])]:
                    ids=[i for i in range(self.m.nu) if self.m.actuator(i).name.startswith(side+'_'+kind+'_')]
                    if kind=='arm' and mode=='full' and spec.compact_layout:
                        # Offline IK-defined, collision-free ready poses; no pre-grasp.
                        home=([-0.7165999305,-0.8055061998,1.0683869323,-3.0180738548,0.8446040047,2.4499285824,-0.2682487486]
                              if side=='left' else [-0.5049526717,-1.0989551546,1.5499214463,-2.4053057866,1.0201404465,1.9508462760,0.5710155428])
                    self.d.qpos[self.qadr[ids]]=home;self.d.ctrl[ids]=home
        mujoco.mj_forward(self.m,self.d)

    def step(self):
        mujoco.mj_step(self.m,self.d)

    def metadata(self):
        return dict(version=VERSION,mujoco=mujoco.__version__,spec=asdict(self.spec),
                    nq=self.m.nq,nv=self.m.nv,nu=self.m.nu,bodies=self.m.nbody,
                    scope='Private review prototype; no agent-success or complete-task claim')
