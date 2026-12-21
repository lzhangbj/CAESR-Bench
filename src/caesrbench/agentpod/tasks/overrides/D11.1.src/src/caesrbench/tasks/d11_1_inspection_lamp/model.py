"""New rack/lamp scene; Panda component reused under its Apache-2.0 license."""
import os
from pathlib import Path
import xml.etree.ElementTree as ET

import mujoco
import numpy as np

PHYSICS_DT = 0.00025
CONTROL_DT = 0.02
VERSION = 'd11.1-gripper-interaction-v7'
HOME = np.array([0.0, -0.35, 0.0, -2.15, 0.0, 1.8, round(np.pi / 4.0, 10)])
LAMP_POSITION = np.array([0.5, 0.0, 0.265])
IMAGE_SIZE = (960, 720)
CAMERAS = dict.fromkeys(('overview', 'wrist'), IMAGE_SIZE)
SUPPORTS = ((0.27, 0.022), (0.75, 0.02))  # x and inner radius; matched to the end caps
SUPPORT_HEIGHT = 0.245
STRIPE_COLORS = ((0.9,0.035,0.02,1), (0.02,0.48,0.07,1), (0.02,0.16,0.9,1), (0.95,0.61,0.015,1))
SHAFT_RADIUS = 0.016
# Exterior shell pieces: name, centre x, length, outer radius.
SHELL = (('rear_cap', -0.23, 0.02, 0.018),
         ('battery', -0.13, 0.18, SHAFT_RADIUS),
         ('shaft_center', 0.0, 0.08, SHAFT_RADIUS),
         ('light_bar', 0.14, 0.2, SHAFT_RADIUS),
         ('nose', 0.25, 0.02, 0.016))


def robot_directory():
    """Public Panda data: $CAESRBENCH_D111_ROBOT, else data/d11_1_inspection_lamp/panda
    beside an enclosing directory of this file, else the /public copy."""
    if os.environ.get('CAESRBENCH_D111_ROBOT'):return Path(os.environ['CAESRBENCH_D111_ROBOT'])
    for parent in Path(__file__).resolve().parents:
        if (parent/'data/d11_1_inspection_lamp/panda/panda.xml').is_file():
            return parent/'data/d11_1_inspection_lamp/panda'
    return Path('/public/data/d11_1_inspection_lamp/panda')


ROBOT = robot_directory()


def vec(v):
    return ' '.join(f'{float(x):.14g}' for x in v)


def axes(pos, target):
    z = np.array(pos,dtype=float)-target
    z /= np.linalg.norm(z)
    x = np.cross([0,0,1],z); x /= np.linalg.norm(x)
    return vec(np.r_[x,np.cross(z,x)])


def mesh(root, name, vertices, faces):
    ET.SubElement(root.find('asset'), 'mesh', name=name,
                  vertex=vec(np.asarray(vertices).ravel()),
                  face=' '.join(str(int(i)) for i in np.asarray(faces).ravel()))


def arc_mesh(root, name, inner, outer, angles, half_width=0.016):
    """Annular sector about x; an open upper mouth lets the rod fall into the cup.

    Use the complete mesh for appearance, individual convex sectors for contact.
    A single convex hull of a U would incorrectly fill its opening.
    """
    vertices=[]
    for a in angles:
        for x,r in ((-half_width,inner),(half_width,inner),
                    (-half_width,outer),(half_width,outer)):
            vertices.append((x,r*np.sin(a),-r*np.cos(a)))
    faces=[]
    for i in range(len(angles)-1):
        a=4*i;b=a+4
        for q in ((a,a+1,b+1,b),(a+2,b+2,b+3,a+3),
                  (a,a+2,a+3,a+1) if i==0 else (),
                  (b,b+1,b+3,b+2) if i==len(angles)-2 else (),
                  (a,b,b+2,a+2),(a+1,a+3,b+3,b+1)):
            if q:faces.extend(((q[0],q[1],q[2]),(q[0],q[2],q[3])))
    mesh(root,name,vertices,faces)


def stripe_mesh(root, name, angle):
    """One painted axial stripe over the stepped shell; visual only, no collision."""
    vertices=[]
    # Four axial traces, 90 degrees apart. Surface transitions remain connected.
    for part,x,length,radius in SHELL:
        for px in (x-length/2+0.0002,x+length/2-0.0002):
            for a in (angle-0.055,angle+0.055):
                r=radius
                vertices.append((px,(r+0.00015)*np.sin(a),(r+0.00015)*np.cos(a)))
    faces=[]
    for i in range(len(vertices)//2-1):
        a=2*i;faces.extend(((a,a+1,a+3),(a,a+3,a+2)))
    mesh(root,name,vertices,faces)


def scene_xml(robot_dir=None):
    robot_dir = Path(robot_dir or ROBOT).resolve()
    root = ET.parse(robot_dir/'panda.xml').getroot()
    root.set('model',VERSION)
    root.find('compiler').set('meshdir',str(robot_dir/'assets'))
    root.find('option').attrib.update(timestep=str(PHYSICS_DT), integrator='implicitfast',
        gravity='0 0 -9.81', cone='elliptic', iterations='80', tolerance='1e-10')
    key = root.find('keyframe')
    if key is not None:root.remove(key)
    vis = ET.SubElement(root,'visual')
    ET.SubElement(vis,'global',offwidth=str(IMAGE_SIZE[0]),offheight=str(IMAGE_SIZE[1]))
    # Arm collisions remain enabled. Gripper pad geometry is explicit and fixed.
    hand = root.find(".//body[@name='hand']")
    ET.SubElement(hand,'site',name='wrist_ft',pos='0 0 0',size='0.002',rgba='0 0 0 0')
    ET.SubElement(hand,'site',name='grasp_reference',pos='0 0 0.1034',size='0.002',rgba='0 0 0 0')
    ET.SubElement(hand,'camera',name='wrist',pos='0.09 -0.12 0.005',
                  xyaxes=axes([0.09,-0.12,0.005],np.array([0,0,0.19])),fovy='72')
    sensors = ET.SubElement(root,'sensor')
    ET.SubElement(sensors,'force',name='wrist_force',site='wrist_ft')
    ET.SubElement(sensors,'torque',name='wrist_torque',site='wrist_ft')
    for side in ('left','right'):
        finger = root.find(f".//body[@name='{side}_finger']")
        # Original slim finger geometry and replaceable flat pads. Closing
        # stiffness is tuned below within the same finite actuator force limit.
        for g in finger.findall('geom'):
            if g.get('class','').startswith('fingertip_pad_collision'):
                g.attrib.update(friction='1.4 0.02 0.0001',condim='4',
                                solref='0.004 1',solimp='0.95 0.99 0.001')
        ET.SubElement(finger,'site',name=f'{side}_touch_site',type='box',
            pos='0 0.0025 0.0445',size='0.009 0.004 0.01',rgba='0 0 0 0')
        ET.SubElement(sensors,'touch',name=f'{side}_touch',site=f'{side}_touch_site')
    root.find(".//actuator/general[@name='actuator8']").attrib.update(
        gainprm='5000',biasprm='0 -5000 -50',ctrlrange='0 0.04',forcerange='-80 80')
    world=root.find('worldbody')
    def geom(parent,name,typ,**kwargs):
        return ET.SubElement(parent,'geom',name=name,type=typ,**{k:str(v) for k,v in kwargs.items()})
    geom(world,'floor','plane',size='2 2 0.02',rgba='0.1 0.16 0.21 1')
    geom(world,'tray','box',pos='0.5 0 0.125',size='0.31 0.21 0.015',rgba='0.025 0.19 0.23 1')
    geom(world,'tray_insert','box',pos='0.5 0 0.141',size='0.295 0.195 0.001',
         contype='0',conaffinity='0',rgba='0.3 0.39 0.4 1')
    for i,(x,y) in enumerate(((0.235,-0.165),(0.765,-0.165),(0.235,0.165),(0.765,0.165))):
        geom(world,f'tray_leg_{i}','box',pos=vec([x,y,0.059]),size='0.018 0.018 0.051',rgba='0.025 0.07 0.105 1')
        geom(world,f'tray_foot_{i}','cylinder',pos=vec([x,y,0.005]),size='0.022 0.005',rgba='0.025 0.03 0.035 1')
    # Independent fixed cradles locate the rod.
    angles=np.linspace(-np.pi/2,np.pi/2,25)
    for i,(x,r) in enumerate(SUPPORTS):
        geom(world,f'rack_foot_{i}','box',pos=vec([x,0,0.149]),size='0.033 0.065 0.008',rgba='0.025 0.14 0.24 1')
        for k,y in enumerate((-0.047,0.047)):
            geom(world,f'base_screw_{i}_{k}','cylinder',pos=vec([x,y,0.158]),size='0.004 0.001',
                 contype='0',conaffinity='0',rgba='0.1 0.12 0.14 1')
        geom(world,f'rack_post_{i}','box',pos=vec([x,0,0.183]),size='0.012 0.018 0.034',rgba='0.035 0.25 0.42 1')
        arc_mesh(root,f'cup_visual_{i}',r,r+0.01,angles)
        geom(world,f'cup_visual_{i}','mesh',mesh=f'cup_visual_{i}',pos=vec([x,0,SUPPORT_HEIGHT]),
             contype='0',conaffinity='0',rgba='0.055 0.075 0.085 1')
        for j in range(len(angles)-1):
            name=f'saddle_{i}_{j}'
            arc_mesh(root,name,r,r+0.01,angles[j:j+2])
            geom(world,name,'mesh',mesh=name,pos=vec([x,0,SUPPORT_HEIGHT]),group='3',
                 friction='0.35 0.005 0.0001',solref='0.008 1',rgba='0.055 0.075 0.085 1')
        # Outer cheeks locate the ends axially without closing the upward opening.
        geom(world,f'end_stop_{i}','box',pos=vec([x+(-0.02 if i==0 else 0.02),0,0.225]),
             size='0.003 0.027 0.02',rgba='0.035 0.25 0.42 1')
    # Metric references.
    for i in range(11):
        geom(world,f'tray_tick_{i}','box',pos=vec([0.25+i*0.05,-0.19,0.141]),
            size='0.0015 0.009 0.0003',contype='0',conaffinity='0',rgba='0.85 0.85 0.75 1')
    ET.SubElement(world,'light',pos='0.3 -1 1.7',dir='0 0.5 -1',diffuse='0.8 0.8 0.8')
    pos=[1.04,-0.83,0.76]
    ET.SubElement(world,'camera',name='overview',pos=vec(pos),
                  xyaxes=axes(pos,np.array([0.38,0,0.3])),fovy='43')
    lamp=ET.SubElement(world,'body',name='tool',pos=vec(LAMP_POSITION))
    ET.SubElement(lamp,'freejoint',name='tool_free')
    ET.SubElement(lamp,'inertial',pos='0.04 0 0',mass='0.6',
                  diaginertia='5.161e-05 0.009 0.009',quat='1 0 0 0')
    colors={'rear_cap':'0.95 0.22 0.035 1','shaft':'0.62 0.69 0.73 1','nose':'0.025 0.12 0.2 1'}
    # One continuous cylindrical collision/visual surface. There is no special
    # centre grip, flat, sleeve, or hidden box collider helping the grasp.
    exterior=(SHELL[0],('shaft',0.01,0.46,SHAFT_RADIUS),SHELL[-1])
    for name,x,length,radius in exterior:
        kw = dict(pos=vec([x,0,0]),mass='0',friction='1.4 0.006 0.0001',
                  solref='0.004 1',solimp='0.95 0.99 0.001',rgba=colors[name])
        geom(lamp,name,'cylinder',size=vec([radius,length/2]),quat=vec([np.sqrt(0.5),0,np.sqrt(0.5),0]),**kw)
    # Distinct rear orange cap/front navy nose, plus exactly four axial paint lines.
    for i,color in enumerate(STRIPE_COLORS):
        name=f'axial_stripe_{i}';stripe_mesh(root,name,i*np.pi/2)
        geom(lamp,name,'mesh',mesh=name,mass='0',contype='0',conaffinity='0',rgba=vec(color))
    # Preserve the licensed robot's actual material colors: the generic bridge
    # reads geom_rgba, whereas Menagerie assigns many colors by material id.
    materials={m.get('name'):m.get('rgba') for m in root.findall('./asset/material')}
    # Menagerie's original "black" is 0.25 linear: tune the render albedo to
    # dark anodized/overmolded parts, retaining the original licensed geometry.
    materials.update(black='0.018 0.022 0.028 1',white='0.65 0.68 0.71 1',
                     off_white='0.54 0.6 0.64 1')
    for g in root.iter('geom'):
        if g.get('material') in materials and g.get('rgba') is None:
            g.set('rgba',materials[g.get('material')])
    return ET.tostring(root,encoding='unicode')


def compile_model(robot_dir=None):
    if mujoco.__version__ != '3.3.2':raise RuntimeError('D11.1 prototype pins MuJoCo 3.3.2')
    return mujoco.MjModel.from_xml_string(scene_xml(robot_dir))
