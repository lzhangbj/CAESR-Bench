"""Fixed-foot G1 derivative; scoring and lifecycle live in separate private modules."""
from pathlib import Path
import hashlib
import json
import math
import shutil
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

ROOT = Path(__file__).resolve().parents[4]
SOURCE = Path(__file__).with_name('assets') if Path(__file__).with_name('assets').is_dir() else ROOT / 'data/c3/assets/g1'
MESHDIR = SOURCE/'assets' if (SOURCE/'assets').is_dir() else SOURCE
REVISION = 'f3b6013629c7b94f8ee93fd977b161fa8350f9bc'
VERSION = 'd75-g1-table-tennis-dev-v10'
NECK_HEIGHT = .40
HEAD_OFFSET_Z = -.11
ARM_TARGET_SLEW = 4.0
BALL = np.array([.43, .24, .84])
REFERENCE_IMPACT = np.array([.45, 0., 1.15])
REFERENCE_IMPACT_X = float(REFERENCE_IMPACT[0])
WALL_X = 1.45
WALL_THICKNESS = .12
HOLE_RADIUS = .13
HOLES = [(1, .65, 1.0), (2, 0., 1.32), (3, -.65, 1.10)]
ARM_SUFFIXES = ('shoulder_pitch', 'shoulder_roll', 'shoulder_yaw', 'elbow',
                'wrist_roll', 'wrist_pitch', 'wrist_yaw')
UPPER = [f'waist_{a}_joint' for a in ('yaw','roll','pitch')] + [
    f'{side}_{name}_joint' for side in ('left','right') for name in ARM_SUFFIXES]
UPPER += ['neck_yaw_joint', 'neck_pitch_joint']
CHANNELS = UPPER + ['gripper_opening']
# Raised right shoulder starts the paddle in front of the body; no runtime pose assistance.
HOME = np.array([0.,0.,0., .12,.28,0.,1.10,0.,0.,0., -1.0,-.28,0.,1.10,0.,0.,-1.15, 0.,0., .06])


def vec(values):
    return ' '.join(f'{float(x):.10g}' for x in values)


def verify_source():
    manifest = json.loads((SOURCE/'manifest.json').read_text())
    if manifest['revision'] != REVISION:
        raise ValueError('Unexpected G1 revision')
    for name, digest in manifest['files'].items():
        path = SOURCE/name if (SOURCE/name).is_file() else SOURCE/Path(name).name
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f'G1 asset mismatch: {name}')
    return manifest


def geom(parent, name, kind, pos, size, rgba, **kw):
    return ET.SubElement(parent,'geom',name=name,type=kind,pos=vec(pos),
                         size=vec(size),rgba=vec(rgba),**{k:str(v) for k,v in kw.items()})


def camera(parent, name, pos, target, fovy=45):
    pos=np.asarray(pos,float);z=pos-np.asarray(target,float);z/=np.linalg.norm(z)
    up=np.array([0.,0.,1.]) if abs(z[2])<.99 else np.array([0.,1.,0.])
    x=np.cross(up,z);x/=np.linalg.norm(x);y=np.cross(z,x)
    ET.SubElement(parent,'camera',name=name,pos=vec(pos),xyaxes=vec(np.r_[x,y]),fovy=str(fovy))


def aperture_angles(index):
    _,yc,zc=HOLES[index]
    ymin,ymax=[(.4,1.2),(-.4,.4),(-1.2,-.4)][index]
    angles=list(np.linspace(0,2*np.pi,33)[:-1])
    angles += [math.atan2(z-zc,y-yc)%(2*np.pi) for y in (ymin,ymax) for z in (.08,2.35)]
    return sorted(set(angles))


def _wall(root, world):
    """Extruded convex wedges: visible and collision aperture are identical."""
    asset=root.find('asset')
    for idx,yc,zc in HOLES:
        ymin,ymax={1:(.4,1.2),2:(-.4,.4),3:(-1.2,-.4)}[idx]
        zmin,zmax=.08,2.35
        angles=aperture_angles(idx-1)
        def rays(a):
            u,v=math.cos(a),math.sin(a)
            ty=((ymax-yc)/u if u>1e-9 else (ymin-yc)/u if u< -1e-9 else float('inf'))
            tz=((zmax-zc)/v if v>1e-9 else (zmin-zc)/v if v< -1e-9 else float('inf'))
            t=min(ty,tz)
            return (yc+HOLE_RADIUS*u,zc+HOLE_RADIUS*v),(yc+t*u,zc+t*v)
        for k,a in enumerate(angles):
            b=angles[(k+1)%len(angles)]
            inner_a,outer_a=rays(a);inner_b,outer_b=rays(b)
            polygon=[inner_a,inner_b,outer_b,outer_a]
            verts=[[x,y,z] for x in (WALL_X,WALL_X+WALL_THICKNESS) for y,z in polygon]
            faces=[0,2,1,0,3,2,4,5,6,4,6,7,0,1,5,0,5,4,1,2,6,1,6,5,2,3,7,2,7,6,3,0,4,3,4,7]
            name=f'wall_{idx}_{k:02d}'
            ET.SubElement(asset,'mesh',name=name,vertex=vec(np.ravel(verts)),face=' '.join(map(str,faces)))
            ET.SubElement(world,'geom',name=name,type='mesh',mesh=name,rgba='.16 .22 .28 1')
        # A separate shallow box is a visible collector, not an invisible scoring plane.
        geom(world,f'collector_{idx}_back','box',(WALL_X+.47,yc,zc),(.025,.16,.17),(.07,.11,.15,1))
        geom(world,f'collector_{idx}_bottom','box',(WALL_X+.30,yc,zc-.17),(.19,.16,.015),(.07,.11,.15,1))
        for side in (-1,1):
            geom(world,f'collector_{idx}_side_{side}','box',(WALL_X+.30,yc+side*.16,zc),(.19,.015,.17),(.07,.11,.15,1))


def build_xml(meshdir=MESHDIR):
    verify_source()
    root=ET.parse(SOURCE/'g1_with_hands.xml').getroot()
    root.set('model',VERSION)
    root.find('compiler').set('meshdir',str(Path(meshdir).resolve()))
    root.find('option').attrib.update(timestep='.0001',iterations='80',gravity='0 0 -9.81')
    for tag in ('keyframe','sensor'):
        e=root.find(tag)
        if e is not None:root.remove(e)
    world=root.find('worldbody')
    pelvis=world.find("body[@name='pelvis']")
    pelvis.remove(pelvis.find('freejoint'))
    # Straight lower-body joint coordinates are zero; deleting joints preserves them.
    pelvis.set('pos','0 0 0.88')
    for body in list(pelvis.iter('body')):
        for j in list(body.findall('joint')):
            if j.get('name') not in UPPER:body.remove(j)
    for side in ('left','right'):
        wrist=next(b for b in world.iter('body') if b.get('name')==f'{side}_wrist_yaw_link')
        for b in list(wrist.findall('body')):wrist.remove(b)
        for g in list(wrist.findall('geom')):
            if '_hand_' in g.get('mesh',''):wrist.remove(g)
        # Source wrist inertial included its palm assembly; replace with declared housing.
        inertia=wrist.find('inertial');inertia.attrib.clear()
        inertia.attrib.update(pos='.018 0 0',mass='.18',diaginertia='.00006 .00008 .00008')
        mount=ET.SubElement(wrist,'body',name=side+'_tool_mount',pos='.025 0 0')
        geom(mount,side+'_flange','cylinder',(0,0,0),(.022,.015),(.25,.28,.32,1),quat='.70710678 0 .70710678 0',mass='.04')
        if side=='left':
            base=ET.SubElement(mount,'body',name='gripper_base',pos='.035 0 0')
            geom(base,'gripper_housing','box',(0,0,0),(.023,.044,.024),(.13,.55,.53,1),mass='.14')
            ET.SubElement(base,'site',name='grip_center',pos='.075 0 0',size='.003')
            camera(base,'left_wrist_rgb',(-.015,0,.07),(.075,0,0),65)
            for sign,label in ((1,'a'),(-1,'b')):
                finger=ET.SubElement(base,'body',name=f'finger_{label}',pos=vec((.058,sign*.006,0)))
                ET.SubElement(finger,'joint',name=f'finger_{label}_slide',type='slide',axis=vec((0,sign,0)),range='0 .03',damping='.15',armature='.001',frictionloss='.01',actuatorfrcrange='-6 6')
                geom(finger,f'finger_{label}_pad','box',(0,0,0),(.035,.006,.012),(.07,.09,.11,1),mass='.025',friction='.7 .005 .0001')
        else:
            geom(mount,'paddle_handle','capsule',(.065,0,0),(.012,.05),(.52,.32,.15,1),quat='.70710678 0 .70710678 0',mass='.04')
            # Flat elliptical prism: both striking faces are planar; 64 boundary segments.
            vertices=[[.1105*np.cos(t),y,.0975*np.sin(t)]
                      for y in (-.006,.006) for t in np.arange(64)*2*np.pi/64]
            ET.SubElement(root.find('asset'),'mesh',name='flat_paddle',vertex=vec(np.ravel(vertices)))
            ET.SubElement(mount,'geom',name='paddle_blade',type='mesh',mesh='flat_paddle',
                          pos='.18 0 0',rgba='.82 .13 .20 1',mass='.2028',friction='.6 .005 .0001')
            ET.SubElement(mount,'site',name='paddle_center',pos='.18 0 0',size='.003')
    # Task-specific neck: partition a declared 0.55 kg head from the source
    # torso spatial inertia, preserving mass; a compact mount retains clearance for rotation.
    torso=next(b for b in world.iter('body') if b.get('name')=='torso_link')
    neck=ET.SubElement(torso,'body',name='neck_yaw_link',pos=vec((0,0,NECK_HEIGHT)))
    ET.SubElement(neck,'joint',name='neck_yaw_joint',axis='0 0 1',range='-1.570796327 1.570796327',actuatorfrcrange='-3 3',damping='.1',armature='.002')
    ET.SubElement(neck,'inertial',pos='0 0 -.083',mass='.08',diaginertia='.00004 .00004 .00004')
    geom(neck,'neck_mount','ellipsoid',(0,0,-.083),(.055,.065,.020),(.46,.49,.52,1),mass='0')
    head=ET.SubElement(neck,'body',name='moving_head')
    ET.SubElement(head,'joint',name='neck_pitch_joint',axis='0 1 0',range='-.698131701 1.047197551',actuatorfrcrange='-3 3',damping='.1',armature='.002')
    for g in list(torso.findall('geom')):
        if g.get('mesh')=='head_link':
            torso.remove(g);g.set('pos',vec(np.fromstring(g.get('pos'),sep=' ')-[0,0,.30]+[0,0,HEAD_OFFSET_Z]));head.append(g)
    # Replace the original fixed-head pedestal in both visual and collision meshes.
    head_asset=next(x for x in root.findall('./asset/mesh') if x.get('name')=='head_link' or x.get('file')=='head_link.STL')
    head_asset.set('name','head_link')
    derived=Path(__file__).with_name('derived')/'compact_head.obj'
    head_asset.set('file',str(derived.resolve() if derived.exists() else (MESHDIR/'compact_head.obj').resolve()))
    head_com=np.array([.01,0,.37]);head_I=np.diag([.0013,.0013,.001])
    ET.SubElement(head,'inertial',pos=vec(head_com-[0,0,.30]+[0,0,HEAD_OFFSET_Z]),mass='.55',diaginertia=vec(np.diag(head_I)))
    inertia=torso.find('inertial');mass=float(inertia.get('mass'));com=np.fromstring(inertia.get('pos'),sep=' ')
    rot=np.empty(9);mj.mju_quat2Mat(rot,np.fromstring(inertia.get('quat'),sep=' '));rot=rot.reshape(3,3)
    def shift(v):return np.dot(v,v)*np.eye(3)-np.outer(v,v)
    remaining=mass-.55-.08;new_com=(mass*com-.55*head_com-.08*np.array([0,0,.30]))/remaining
    tensor=rot@np.diag(np.fromstring(inertia.get('diaginertia'),sep=' '))@rot.T+mass*shift(com)-head_I-.55*shift(head_com)-np.eye(3)*.00004-.08*shift(np.array([0,0,.30]))-remaining*shift(new_com)
    if np.linalg.eigvalsh(tensor).min()<=0:raise ValueError('Invalid residual torso inertia')
    inertia.attrib.clear();inertia.attrib.update(pos=vec(new_com),mass=str(remaining),fullinertia=vec([tensor[0,0],tensor[1,1],tensor[2,2],tensor[0,1],tensor[0,2],tensor[1,2]]))
    active={j.get('name') for j in world.iter('joint')}
    actuator=root.find('actuator')
    for a in list(actuator):
        if a.get('joint') not in UPPER:actuator.remove(a)
    # Fixed ordering is part of the local prototype's command contract.
    for name in UPPER[-2:]:
        ET.SubElement(actuator,'position',name=name,joint=name,ctrlrange=next(j.get('range') for j in world.iter('joint') if j.get('name')==name))
    ordered={a.get('joint'):a for a in actuator}
    actuator[:]=[ordered[name] for name in UPPER]
    for a in actuator:
        a.attrib.update(kp='120',kv='8')
        if 'wrist_' in a.get('joint'):a.attrib.update(kp='35',kv='2')
        if 'neck_' in a.get('joint'):a.attrib.update(kp='12',kv='1.2')
    tendon=ET.SubElement(root,'tendon')
    fixed=ET.SubElement(tendon,'fixed',name='gripper_width')
    for label in ('a','b'):ET.SubElement(fixed,'joint',joint=f'finger_{label}_slide',coef='1')
    equality=ET.SubElement(root,'equality')
    ET.SubElement(equality,'joint',joint1='finger_a_slide',joint2='finger_b_slide',polycoef='0 1 0 0 0',solref='.003 1')
    ET.SubElement(actuator,'position',name='gripper_opening',tendon='gripper_width',kp='250',kv='2',ctrlrange='0 .06',forcerange='-6 6')
    # Remove unused hand meshes; keep source assets unchanged.
    used={g.get('mesh') for g in world.iter('geom') if g.get('mesh')}
    for mesh in list(root.find('asset').findall('mesh')):
        name=mesh.get('name') or Path(mesh.get('file')).stem
        if name not in used:root.find('asset').remove(mesh)
    for i,g in enumerate(world.iter('geom')):
        if not g.get('name'):g.set('name',f'g1_geom_{i:03d}')
        if g.get('class')=='collision' or g.get('class')=='foot':
            g.set('solref','.003 1');g.set('solimp','.9 .95 .001 .5 2')
    # Ground, bolted base and deliberately compact pickup pedestal.
    geom(world,'ground','plane',(0,0,0),(6,4,.1),(.80,.82,.82,1))
    geom(world,'anchor_base','box',(.03,0,.04),(.22,.23,.04),(.12,.17,.20,1))
    for y in (-.10,.10):
        geom(world,f'foot_clamp_{y}','box',(.04,y,.092),(.11,.035,.012),(.15,.51,.48,1))
    geom(world,'cradle_column','cylinder',(BALL[0],BALL[1],.397),(.035,.397),(.18,.25,.30,1))
    geom(world,'cradle_top','cylinder',(BALL[0],BALL[1],.807),(.025,.013),(.20,.61,.57,1))
    ball=ET.SubElement(world,'body',name='ball',pos=vec(BALL))
    ET.SubElement(ball,'freejoint',name='ball_free')
    ET.SubElement(ball,'inertial',pos='0 0 0',mass='.0027',diaginertia=vec([2/3*.0027*.02**2]*3))
    geom(ball,'ball_geom','sphere',(0,0,0),(.02,),(.98,.67,.10,1),friction='.4 .002 .0001',solref='.0005 .3',priority='1',solimp='.95 .99 .001 .5 2')
    torso=next(b for b in world.iter('body') if b.get('name')=='torso_link')
    camera(head,'head_rgb',(.060,0,.09+HEAD_OFFSET_Z),(1.,0,-.12+HEAD_OFFSET_Z),85)
    camera(world,'review',(2.,-2.6,1.9),(.25,0,.83),45)
    camera(world,'overview',(-2.3,-3.8,3.1),(1.35,0,1.0),48)
    camera(world,'tools',(.95,-.95,1.45),(.25,0,1.0),40)
    contact=ET.SubElement(root,'contact')
    for finger in ('a','b'):
        ET.SubElement(contact,'pair',geom1='ball_geom',geom2=f'finger_{finger}_pad',solref='.003 1',solimp='.95 .99 .001 .5 2',friction='.8 .8 .005 .0001 .0001')
    _wall(root,world)
    marker=ET.SubElement(world,'body',name='target_indicator',mocap='true',pos=vec((WALL_X-.005,.65,1.0)))
    ET.SubElement(marker,'inertial',pos='0 0 0',mass='.001',diaginertia='.00001 .00001 .00001')
    for i in range(48):
        a=2*np.pi*i/48
        geom(marker,f'target_light_{i}','sphere',(0,.106*np.cos(a),.106*np.sin(a)),(.005,),(.15,.9,.4,1),contype='0',conaffinity='0',mass='0')
    return ET.tostring(root,encoding='unicode')


class World:
    def __init__(self,xml=None):
        if mj.__version__!='3.3.2':raise RuntimeError('MuJoCo 3.3.2 required')
        self.xml=xml or build_xml()
        self.model=mj.MjModel.from_xml_string(self.xml)
        self.data=mj.MjData(self.model)
        self.qadr=np.array([self.model.jnt_qposadr[self.model.joint(n).id] for n in UPPER])
        self.dadr=np.array([self.model.jnt_dofadr[self.model.joint(n).id] for n in UPPER])
        self.data.qpos[self.qadr]=HOME[:-1]
        for label in ('a','b'):self.data.joint(f'finger_{label}_slide').qpos[:]=HOME[-1]/2
        self.target=HOME.copy();self.data.ctrl[:]=HOME
        self.slew=np.array([1.]*3+[ARM_TARGET_SLEW]*14+[1.5,1.5]+[.10])
        mj.mj_forward(self.model,self.data)

    def step(self,targets,steps=20):
        target=np.asarray(targets,float)
        if target.shape!=(len(CHANNELS),) or not np.isfinite(target).all():raise ValueError('Expected 20 finite control targets')
        lo,hi=self.model.actuator_ctrlrange.T
        if np.any(target<lo) or np.any(target>hi):raise ValueError('Target outside published range')
        if not isinstance(steps,int) or steps<1:raise ValueError('Positive integer substep count required')
        for _ in range(steps):
            limit=self.slew*self.model.opt.timestep
            self.target+=np.clip(target-self.target,-limit,limit)
            self.data.ctrl[:]=self.target
            self._substep()


    def _substep(self):
        mj.mj_step(self.model,self.data)

def export(directory):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    assets=directory/'assets';assets.mkdir(exist_ok=True)
    xml=build_xml(assets)
    parsed=ET.fromstring(xml)
    for mesh in parsed.findall('./asset/mesh'):
        if mesh.get('file'):
            source=MESHDIR/mesh.get('file')
            shutil.copy2(source,assets/source.name)
            mesh.set('file',source.name)
    shutil.copy2(SOURCE/'LICENSE',assets/'LICENSE-G1')
    parsed.find('compiler').set('meshdir','assets')
    xml=ET.tostring(parsed,encoding='unicode')
    (directory/'scene.xml').write_text(xml)
    manifest={'version':VERSION,'scope':'dev-v10 compact physical neck and material/visual upgrade; see version validation',
              'source_revision':REVISION,'source_manifest_sha256':hashlib.sha256((SOURCE/'manifest.json').read_bytes()).hexdigest(),
              'license':'BSD-3-Clause; LICENSE-G1 retained','channels':CHANNELS,
              'changes':['fixed base and legs','removed articulated hands','declared replacement wrist housing inertias',
                         'one-width parallel gripper','fixed finite-mass paddle','bounded task servo gains','dimensioned cradle and 3 wall apertures'],
              'files':{str(p.relative_to(directory)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(directory.rglob('*')) if p.is_file() and p.name!='manifest.json'}}
    (directory/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    return xml
