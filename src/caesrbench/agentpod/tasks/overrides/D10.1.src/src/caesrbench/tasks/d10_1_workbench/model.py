"""Real-scale articulated workbench. All passive motion comes from physics.

Manufactured dimensions are reference based; authored fixtures, reduced rail
law, masses and latch dynamics are explicitly engineering approximations.
Robot/gripper dynamics are upstream Menagerie models, not factory calibration.
"""
from pathlib import Path
import xml.etree.ElementTree as ET
import numpy as np
import mujoco

_ASSET_DIR='artifacts/d10_1_workbench/robot_assets_ur10e'
# The public tree's assets; a copy of this package elsewhere uses /public.
ASSETS=next((root/_ASSET_DIR for root in Path(__file__).resolve().parents if (root/_ASSET_DIR).is_dir()),Path('/public')/_ASSET_DIR)
DT=0.001
ARM_JOINTS=('shoulder_pan_joint','shoulder_lift_joint','elbow_joint','wrist_1_joint','wrist_2_joint','wrist_3_joint')
HOME=np.array([-1.57,-1.57,1.57,-1.57,-1.57,0.0])

def element(parent,tag,**kw):
    return ET.SubElement(parent,tag,{k:str(v) if isinstance(v,str) else ' '.join(map(str,v)) if hasattr(v,'__iter__') else str(v) for k,v in kw.items()})

def box(parent,name,pos,size,rgba,mass=None,**kw):
    if mass is not None:kw['mass']=mass
    return element(parent,'geom',name=name,type='box',pos=pos,size=size,rgba=rgba,**kw)

def bar(parent,name,a,b,r=0.008,mass=0.03,rgba=(0.5,0.52,0.54,1)):
    return element(parent,'geom',name=name,type='capsule',fromto=(*a,*b),size=(r,),mass=mass,rgba=rgba)

def ring(parent,name,center,outer=0.0235,inner=0.01,height=0.014,mass=0.102):
    # Convex segment approximation leaves the bore open to physical contacts.
    for i in range(24):
        a=2*np.pi*i/24;c=np.asarray(center)+[(inner+outer)/2*np.cos(a),(inner+outer)/2*np.sin(a),0]
        box(parent,f'{name}_{i}',c,((outer-inner)/2,(outer+inner)/2*np.tan(np.pi/24),height/2),(0.62,0.64,0.67,1),mass/24,euler=(0,0,a))

def camera(parent,name,pos,target):
    z=np.asarray(pos)-target;z=z/np.linalg.norm(z)
    x=np.cross([0,0,1],z);x=x/np.linalg.norm(x);y=np.cross(z,x)
    element(parent,'camera',name=name,pos=pos,xyaxes=(*x,*y),fovy=50)

def _robot(root,world):
    robot=ET.parse(ASSETS/'universal_robots_ur10e/ur10e.xml').getroot()
    grip=ET.parse(ASSETS/'robotiq_2f85/2f85.xml').getroot()
    # Prefix all named gripper entities, default classes, and reference attributes.
    refs={'name','class','childclass','mesh','material','joint','joint1','joint2','body1','body2','tendon','site','target'}
    for e in grip.iter():
        for k,v in list(e.attrib.items()):
            if k in refs:e.set(k,'grip_'+v)
    for source,folder in ((robot,'universal_robots_ur10e'),(grip,'robotiq_2f85')):
        for m in source.findall('./asset/mesh'):
            original=m.get('file');m.set('file',str(ASSETS/folder/'assets'/original))
            if m.get('name') is None:m.set('name',('grip_' if source is grip else '')+Path(original).stem)
        for section in ('asset','default','actuator','tendon','equality','contact'):
            node=source.find(section)
            if node is not None:
                dst=root.find(section)
                if dst is None:dst=ET.SubElement(root,section)
                dst.extend(list(node))
    base=robot.find('./worldbody/body');base.set('pos','0.05 -0.85 0.7');world.append(base)
    wrist=base.find(".//body[@name='wrist_3_link']")
    adapter=element(wrist,'body',name='gripper_adapter',pos=(0,0.1,0),quat=(-1,1,0,0))
    element(adapter,'geom',name='adapter_disc',type='cylinder',size=(0.032,0.004),pos=(0,0,0.004),mass=0.09,rgba=(0.3,0.31,0.32,1))
    adapter.append(grip.find('./worldbody/body'))
    # Orbit the mount +90 degrees around the gripper's local +Z approach axis.
    # Aim at the nominal pinch region; this is a fixed mounting transform,
    # never target-state tracking. Keep both fingers visible from the side.
    wrist_pos=np.array([0.0,0.065,0.03])
    wrist_z=wrist_pos-np.array([0.0,0.0,0.1558]);wrist_z/=np.linalg.norm(wrist_z)
    wrist_x=np.cross([1.0,0.0,0.0],wrist_z);wrist_x/=np.linalg.norm(wrist_x)
    wrist_y=np.cross(wrist_z,wrist_x)
    element(adapter,'camera',name='wrist',pos=wrist_pos,xyaxes=(*wrist_x,*wrist_y),fovy=65)
    # Upstream mount and arm flange overlap at their actual rigid interface.
    c=root.find('contact')
    element(c,'exclude',body1='wrist_3_link',body2='grip_base_mount')
    element(c,'exclude',body1='wrist_3_link',body2='grip_base')
    return base

def build_xml(timestep=DT,configuration=None):
    configuration=configuration or {}
    if set(configuration)-{'drawer_workpiece','drawer_workpiece_fixed','drawer_ballast_kg'} or any(type(v) is not bool for k,v in configuration.items() if k!='drawer_ballast_kg'):
        raise ValueError('unknown or invalid known scene configuration')
    if configuration.get('drawer_workpiece') and configuration.get('drawer_workpiece_fixed'):
        raise ValueError('choose one drawer workpiece construction')
    if 'drawer_ballast_kg' in configuration:
        mass=configuration['drawer_ballast_kg']
        if isinstance(mass,bool) or not isinstance(mass,(float,int)) or not 1<=mass<=45 or configuration.get('drawer_workpiece') or configuration.get('drawer_workpiece_fixed'):raise ValueError('invalid declared ballast')
    root=ET.Element('mujoco',model='d101_workbench_p1')
    element(root,'compiler',angle='radian',autolimits='true')
    element(root,'option',timestep=timestep,integrator='implicitfast',cone='elliptic',impratio=10,iterations=80,gravity=(0,0,-9.81))
    visual=element(root,'visual');element(visual,'global',offwidth=1280,offheight=960)
    element(visual,'headlight',ambient=(0.3,0.3,0.3),diffuse=(0.65,0.65,0.65))
    default=element(root,'default');element(default,'geom',friction=(0.5,0.005,0.0001),solref=(0.006,1),solimp=(0.95,0.99,0.001))
    world=element(root,'worldbody')
    element(world,'light',pos=(0,-1,3),dir=(0,0.3,-1),diffuse=(0.8,0.8,0.8))
    element(world,'geom',name='floor',type='plane',size=(3,3,0.1),rgba=(0.28,0.3,0.32,1))
    camera(world,'overview',(1.65,-2.3,2.15),np.array([0,0,0.85]))
    camera(world,'inspection',(-1.4,-1.8,1.7),np.array([0.05,0,0.9]))
    box(world,'tabletop',(0,0,0.82),(0.75,0.375,0.02),(0.57,0.42,0.27,1))
    for x in (-0.69,0.69):
        for y in (-0.32,0.32):box(world,f'leg_{x}_{y}',(x,y,0.4),(0.03,0.03,0.4),(0.28,0.31,0.35,1))
    box(world,'robot_pedestal',(0.05,-0.85,0.35),(0.105,0.105,0.35),(0.3,0.33,0.36,1))
    _robot(root,world)
    # Original independent drawer enclosure; LISTA scale reference, not an OEM copy.
    blue=(0.14,0.25,0.36,1);steel=(0.48,0.51,0.54,1)
    for x in (-0.5,0.02):box(world,f'cabinet_side{x}',(x,0.04,0.43),(0.009,0.31,0.37),blue)
    box(world,'cabinet_back',(-0.24,0.343,0.43),(0.26,0.009,0.37),blue)
    box(world,'cabinet_bottom',(-0.24,0.04,0.07),(0.26,0.31,0.01),blue)
    for z in (0.15,0.3,0.45):box(world,f'fixed_drawer{z}',(-0.24,-0.276,z),(0.25,0.012,0.065),blue)
    for x in (-0.491,0.011):box(world,f'rail_fixed{x}',(x,0.03,0.63),(0.003,0.28,0.023),steel)
    d=element(world,'body',name='drawer',pos=(-0.24,0.03,0.6))
    element(d,'joint',name='drawer_slide',type='slide',axis=(0,-1,0),range=(0,0.6),damping=8,frictionloss=3)
    box(d,'drawer_floor',(0,0,0),(0.24,0.29,0.006),steel,1.8)
    for x in (-0.238,0.238):box(d,f'drawer_wall{x}',(x,0,0.062),(0.006,0.29,0.062),blue,0.32)
    box(d,'drawer_back',(0,0.284,0.062),(0.24,0.006,0.062),blue,0.3)
    box(d,'drawer_front',(0,-0.295,0.07),(0.25,0.012,0.085),blue,0.5)
    bar(d,'drawer_handle',(-0.09,-0.35,0.085),(0.09,-0.35,0.085),0.009,0.08)
    for x in (-0.09,0.09):bar(d,f'drawer_handle_standoff{x}',(x,-0.307,0.085),(x,-0.35,0.085),0.008,0.02)
    element(d,'site',name='drawer_grasp',pos=(0,-0.35,0.085),size=0.002,group=5)
    # Box held by visible four corner retainers, declared rigidly bolted for P1.
    cb=element(world,'body',name='toolbox',pos=(0.2,-0.1,0.846))
    yellow=(0.72,0.52,0.08,1);dark=(0.1,0.105,0.11,1)
    box(cb,'case_floor',(0,0,0.006),(0.241,0.127,0.006),dark)
    for x in (-0.235,0.235):box(cb,f'case_side{x}',(x,0,0.115),(0.006,0.127,0.109),dark)
    for y in (-0.121,0.121):box(cb,f'case_wall{y}',(0,y,0.115),(0.229,0.006,0.109),dark)
    for x in (-0.248,0.248):
        for y in (-0.115,0.115):box(cb,f'fixture_{x}_{y}',(x,y,0.018),(0.007,0.017,0.018),steel)
    lid=element(cb,'body',name='lid',pos=(0,0.121,0.232))
    element(lid,'joint',name='lid_hinge',axis=(-1,0,0),range=(0,1.85),solreflimit=(0.003,1),solimplimit=(0.99,0.999,0.001),damping=0.025,frictionloss=0.07)
    box(lid,'lid_shell',(0,-0.121,0.006),(0.241,0.127,0.006),dark,0.65)
    for x in (-0.14,0.14):box(lid,f'catch_lip{x}',(x,-0.255,0.005),(0.022,0.009,0.005),steel,0.01)
    bar(lid,'lid_lift_handle',(-0.06,-0.21,0.05),(0.06,-0.21,0.05),0.007,0.04)
    for x in (-0.06,0.06):bar(lid,f'lid_handle_support{x}',(x,-0.21,0.012),(x,-0.21,0.05),0.006,0.015)
    for x in (-0.13,0.13):box(lid,f'lid_organizer{x}',(x,-0.1,0.018),(0.075,0.08,0.006),yellow,0.035)
    for side,x in (('left',-0.14),('right',0.14)):
        b=element(cb,'body',name=f'latch_{side}',pos=(x,-0.144,0.195))
        element(b,'joint',name=f'latch_{side}_hinge',axis=(1,0,0),range=(-0.08,1.5),solreflimit=(0.003,1),solimplimit=(0.99,0.999,0.001),stiffness=0,springref=0,damping=0.012,frictionloss=0.008)
        box(b,f'latch_{side}_lever',(0,0,0.02),(0.018,0.004,0.028),steel,0.022)
        box(b,f'latch_{side}_hook',(0,0.008,0.049),(0.018,0.012,0.004),steel,0.012)
        bar(b,f'latch_{side}_grip',(-0.016,-0.012,0.025),(0.016,-0.012,0.025),0.004,0.008)
    # Removable tote; no equality/weld attaches it to gripper or box.
    tray=element(world,'body',name='tray',pos=(0.2,-0.1,1.015));element(tray,'freejoint',name='tray_free')
    box(tray,'tray_base',(0,0,0.004),(0.215,0.102,0.004),yellow,0.23,friction=(0.5,0.005,0.0001))
    for x in (-0.211,0.211):box(tray,f'tray_side{x}',(x,0,0.024),(0.004,0.102,0.02),yellow,0.025)
    for y in (-0.098,0.098):box(tray,f'tray_side{y}',(0,y,0.024),(0.207,0.004,0.02),yellow,0.025)
    for x in (-0.09,0.09):bar(tray,f'tray_upright{x}',(x,0,0.008),(x,0,0.052),0.006,0.015, yellow)
    box(tray,'tray_handle',(0,0,0.052),(0.09,0.011,0.008),yellow,0.04)
    # Internal supports physically carry the removable tray.
    for x in (-0.22,0.22):box(cb,f'tray_support{x}',(x,0,0.163),(0.01,0.105,0.006),dark)
    # A two-body pliers approximation: reference size 180 x 52 x 21 mm, mass .254 kg.
    tool=element(world,'body',name='pliers',pos=(-0.28,-0.035,0.625));element(tool,'freejoint',name='pliers_free')
    bar(tool,'pliers_steel_a',(-0.035,0,0),(0.035,0.006,0),0.009,0.075)
    bar(tool,'pliers_handle_a',(0.025,0.006,0),(0.145,0.023,0),0.009,0.052,(0.43,0.11,0.1,1))
    half=element(tool,'body',name='pliers_other');element(half,'joint',name='pliers_pivot',axis=(0,0,1),range=(-0.05,0.4),frictionloss=0.015,damping=0.01)
    bar(half,'pliers_steel_b',(-0.035,0,0),(0.035,-0.006,0),0.009,0.075)
    bar(half,'pliers_handle_b',(0.025,-0.006,0),(0.145,-0.023,0),0.009,0.052,(0.43,0.11,0.1,1))
    for i,(x,y) in enumerate(((-0.37,0.13),(-0.2,0.15))):
        b=element(world,'body',name=f'bearing_{i}',pos=(x,y,0.62));element(b,'freejoint',name=f'bearing_{i}_free');ring(b,f'bearing_geom{i}',(0,0,0),mass=0.102)
    for i,(x,y) in enumerate(((-0.12,-0.07),(-0.1,0.04))):
        b=element(world,'body',name=f'socket_{i}',pos=(x,y,0.63));element(b,'freejoint',name=f'socket_{i}_free');ring(b,f'socket_geom{i}',(0,0,0),0.012,0.007,0.026,0.045)
    b=element(world,'body',name='staging_block',pos=(-0.37,0.14,0.867));element(b,'freejoint',name='block_free')
    box(b,'block_geom',(0,0,0),(0.045,0.025,0.025),steel,0.7,friction=(0.5,0.005,0.0001))
    # Layout revision: shift cabinet and its contents left to clear the pedestal.
    for node in list(world):
        name=node.get('name','')
        if name.startswith(('cabinet_', 'fixed_drawer', 'rail_fixed', 'bearing_', 'socket_')) or name in ('drawer','pliers'):
            xyz=np.fromstring(node.get('pos','0 0 0'),sep=' ');xyz[0]-=0.16
            node.set('pos',' '.join(map(str,xyz)))
    for node in root.findall(".//geom"):
        if node.get('class') in ('grip_pad_box1','grip_pad_box2'):
            node.set('friction','0.7 0.005 0.0001')
            # Soft finite-area finger pads transmit a torsional moment.
            # condim=3 discards that component even when friction[1] is set.
            node.set('condim','4')
    # Explicit contact pairs prevent max-geom friction mixing from masking a
    # coefficient below the table's default. All other pairs retain MuJoCo's
    # documented priority/max rules; gripper pads have upstream priority 1.
    contact=root.find('contact')
    pairs=[('tabletop','block_geom',0.4),('tabletop','tray_base',0.45)]
    # Drawer-floor contacts of the loose tools and tray-support contacts.
    pairs+=[('drawer_floor',g,0.5) for g in ('pliers_steel_a','pliers_handle_a','pliers_steel_b','pliers_handle_b')]
    pairs+=[('drawer_floor',f'bearing_geom{i}_{k}',0.5) for i in range(2) for k in range(24)]
    pairs+=[('drawer_floor',f'socket_geom{i}_{k}',0.5) for i in range(2) for k in range(24)]
    pairs+=[(f'tray_support{x}','tray_base',0.5) for x in (-0.22,0.22)]
    for geom1,geom2,mu in pairs:
        element(contact,'pair',name=f'{geom1}__{geom2}',geom1=geom1,geom2=geom2,condim=3,
                friction=(mu,mu,0.005,0.0001,0.0001),solref=(0.006,1),solimp=(0.95,0.99,0.001))
    _actuation(root)
    if configuration.get('drawer_workpiece',False):
        # Publicly declared record construction, identical in old/new worlds.
        # A free cut-steel workpiece; its mass follows volume * typical density.
        body=element(world,'body',name='steel_workpiece',pos=(-0.25,0.2,0.635))
        element(body,'freejoint',name='steel_workpiece_free')
        box(body,'steel_workpiece_geom',(0,0,0),(0.07,0.055,0.025),(0.43,0.45,0.47,1),0.14*0.11*0.05*7870)
    if configuration.get('drawer_workpiece_fixed',False):
        # Public bolted load, rigidly attached to the drawer, with visible clamps.
        # Unlike the historical loose workpiece, it has no unobserved sliding DOF.
        body=element(d,'body',name='fixed_steel_workpiece',pos=(0.15,0.17,0.035))
        box(body,'fixed_steel_workpiece_geom',(0,0,0),(0.07,0.055,0.025),
            (0.43,0.45,0.47,1),0.14*0.11*0.05*7870)
        for x in (-0.075,0.075):
            box(body,f'workpiece_clamp_{x}',(x,0,-0.009),(0.005,0.065,0.018),
                (0.18,0.2,0.22,1),0.08)
    if 'drawer_ballast_kg' in configuration:
        mass=configuration['drawer_ballast_kg'];height=mass/(0.4*0.3*7870)
        load=element(d,'body',name='bolted_ballast',pos=(0,0.1,0.006+height/2))
        box(load,'bolted_ballast_geom',(0,0,0),(0.2,0.15,height/2),(0.43,0.45,0.47,1),mass)
        for x in (-0.21,0.21):box(load,f'ballast_clamp_{x}',(x,0,0),(0.01,0.12,height/2),(0.2,0.2,0.22,1),0.08)
    _workshop_visuals(root)
    return ET.tostring(root,encoding='unicode')

def _actuation(root):
    """Arm and gripper actuators and arm joints, written out in full (gain, bias, force and control
    ranges; joint damping and armature)."""
    servo={'shoulder_pan':('5000','0 -5000 -500','-330 330','-6.2831 6.2831'),
           'shoulder_lift':('5000','0 -5000 -500','-330 330','-6.2831 6.2831'),
           'elbow':('5000','0 -5000 -500','-150 150','-3.1415 3.1415'),
           'wrist_1':('5000','0 -5000 -500','-56 56','-6.2831 6.2831'),
           'wrist_2':('5000','0 -5000 -500','-56 56','-6.2831 6.2831'),
           'wrist_3':('5000','0 -5000 -500','-56 56','-6.2831 6.2831'),
           'grip_fingers_actuator':('0.3137255 0 0','0 -100 -10',
                                    '-5 5','0 255')}
    for act in root.find('actuator'):
        name=act.get('name')
        if name in servo:
            gain,bias,force,ctrl=servo[name]
            act.set('gainprm',gain);act.set('biasprm',bias);act.set('forcerange',force);act.set('ctrlrange',ctrl)
    for joint,damping,armature in (('shoulder_pan_joint','10','0.1'),('shoulder_lift_joint','10','0.1'),
                                   ('elbow_joint','5','0.1'),('wrist_1_joint','2','0.1'),
                                   ('wrist_2_joint','2','0.1'),('wrist_3_joint','2','0.1')):
        node=root.find(f".//joint[@name='{joint}']");node.set('damping',damping);node.set('armature',armature)

def compile_model(timestep=DT,configuration=None):
    return mujoco.MjModel.from_xml_string(build_xml(timestep,configuration))

def passive_forces(model,data):
    # Smooth, declared closing detent potential, confined to final 12 mm of travel.
    j=model.joint('drawer_slide');q=data.qpos[j.qposadr[0]]
    if 0<q<0.012:data.qfrc_applied[j.dofadr[0]]-=8*np.sin(np.pi*q/0.012)

    # Reduced conservative over-centre potential: stable at 0 and 1.35 rad.
    # Local curvature is the stiffness scale k (N m/rad). This is an authored
    # latch approximation, NOT a measured STANLEY force curve.
    for side,k in (('left',0.12),('right',0.14)):
        joint=model.joint(f'latch_{side}_hinge');angle=data.qpos[joint.qposadr[0]]
        data.qfrc_applied[joint.dofadr[0]]-=k*1.35/(2*np.pi)*np.sin(2*np.pi*angle/1.35)


def _workshop_visuals(root):
    """Lightweight authored industrial appearance; no dynamics or contact changes.

    LISTA/STANLEY/KNIPEX structural references; no third-party mesh dependency.
    Decorations have zero mass and no collision masks, and stay on their body.
    """
    asset=root.find('asset')
    if asset is None:asset=element(root,'asset')
    element(asset,'texture',name='workshop_wood',type='2d',file=str(ASSETS/'workshop_visuals/wood.png'))
    element(asset,'material',name='workshop_wood',texture='workshop_wood',
            texrepeat=(1,1),texuniform='true',specular=0.16,shininess=0.12)
    for name,color,spec,shine in [('paint',(0.1,0.19,0.27,1),0.42,0.32),
            ('steel',(0.42,0.46,0.5,1),0.85,0.65),('polymer',(0.055,0.06,0.065,1),0.18,0.18),
            ('tray',(0.53,0.35,0.055,1),0.3,0.24),('rubber',(0.2,0.035,0.025,1),0.07,0.06),('wall',(0.42,0.44,0.46,1),0.05,0.05)]:
        element(asset,'material',name='workshop_'+name,rgba=color,specular=spec,shininess=shine)
    for g in root.findall('.//geom'):
        name=g.get('name','');mat=None
        if name=='tabletop':mat='wood'
        elif name.startswith(('cabinet_','fixed_drawer','drawer_wall','drawer_front','drawer_back')):mat='paint'
        elif name.startswith(('case_','lid_shell')):mat='polymer'
        elif name.startswith(('tray_','lid_organizer')):mat='tray'
        elif name.startswith('pliers_handle'):mat='rubber'
        elif name.startswith(('drawer_handle','rail_','bearing_geom','socket_geom','pliers_steel','bolted_ballast_geom','drawer_floor')):mat='steel'
        if mat:g.set('material','workshop_'+mat);g.attrib.pop('rgba',None)
    # Pin the visualization scale so added scenery cannot move the near plane.
    # MuJoCo near distance is map.znear * statistic.extent: 0.000125 * 8 = 1 mm.
    stat=root.find('statistic')
    if stat is None:stat=element(root,'statistic')
    stat.set('extent','8')
    visual=root.find('visual')
    mapping=visual.find('map')
    if mapping is None:mapping=element(visual,'map')
    mapping.set('znear','0.000125')
    element(visual,'quality',shadowsize=1024,offsamples=2)
    head=visual.find('headlight');head.set('ambient','0.3 0.3 0.3');head.set('diffuse','0.38 0.38 0.38')
    world=root.find('worldbody');light=world.find('light');light.set('diffuse','0.8 0.77 0.71');light.set('specular','0.8 0.78 0.74')
    element(world,'light',name='workshop_fill',pos=(-2,-1,2.4),dir=(1,0.3,-1),
            diffuse=(0.32,0.35,0.4),specular=(0.45,0.48,0.52),castshadow='false')
    def decor(parent,name,pos,size,material='steel',kind='box',**extra):
        return element(parent,'geom',name='visual_'+name,type=kind,pos=pos,size=size,
            material='workshop_'+material,mass=0,contype=0,conaffinity=0,group=2,**extra)
    # Sheet-metal seam trims and consistent drawer pulls, rather than solid slabs.
    for z in (0.15,0.3,0.45):
        decor(world,'pull_'+str(z),(-0.24,-0.296,z+0.025),(0.19,0.009,0.009))
        decor(world,'label_'+str(z),(-0.39,-0.287,z-0.018),(0.025,0.001,0.01),'polymer')
    for x in (-0.69,0.69):
        for y in (-0.32,0.32):decor(world,'foot_'+str((x,y)),(x,y,0.022),(0.045,0.045,0.018),'polymer')
    tray=root.find(".//body[@name='tray']")
    for x in (-0.2,0.2):
        decor(tray,'tray_rim_'+str(x),(x,0,0.044),(0.009,0.102,0.003),'tray')
    case=root.find(".//body[@name='toolbox']")
    for x in (-0.19,-0.1,0,0.1,0.19):
        decor(case,'case_rib_'+str(x),(x,-0.128,0.095),(0.003,0.003,0.075),'polymer')
    for name in ('pliers','pliers_other'):
        b=root.find(".//body[@name='"+name+"']")
        decor(b,name+'_pivot',(0,0,0.009),(0.011,0.002),'steel','cylinder')
        # Flattened jaw overlays follow each articulated half independently.
        sign=1 if name=='pliers' else -1
        decor(b,name+'_jaw',(-0.025,sign*0.004,0),(0.022,0.006,0.008))
    # Muted room envelope outside the robot workspace, no extra colliders.
    decor(world,'rear_wall',(0,2.8,1.5),(3,0.025,1.5),'wall')

    # Rounded manufacturing edges: tiny convex visual hulls, original colliders retained.
    import itertools
    for parent in list(root.iter()):
        for g in list(parent.findall('geom')):
            name=g.get('name','')
            if g.get('type')!='box' or not name.startswith(('tabletop','cabinet_','drawer_front','case_','tray_','lid_shell','visual_pliers')):continue
            sizes=np.fromstring(g.get('size'),sep=' ');bevel=min(0.002,float(sizes.min())*0.25)
            verts=[]
            for signs in itertools.product((-1,1),repeat=3):
                for axis in range(3):
                    point=sizes-bevel;point[axis]=sizes[axis];verts.extend(point*np.array(signs))
            mesh='visual_bevel_'+name
            element(asset,'mesh',name=mesh,vertex=verts)
            attrs={k:v for k,v in g.attrib.items() if k in ('pos','quat','euler','material')}
            element(parent,'geom',name=mesh,type='mesh',mesh=mesh,mass=0,contype=0,conaffinity=0,**attrs)
            g.set('rgba','1 1 1 0')

    # One smooth hollow visual shell replaces each segmented ring's appearance.
    # The 24 original contact segments retain their mass, inertia and contacts.
    # Only two shared meshes (bearing/socket), 768 triangles each, are needed.
    for prefix,outer,inner,height in [('bearing',0.0235,0.01,0.014),('socket',0.012,0.007,0.026)]:
        bevel=min(0.00065,(outer-inner)*0.12);lo=-height/2;hi=height/2
        profile=[(inner+bevel,lo),(outer-bevel,lo),(outer,lo+bevel),
                 (outer,hi-bevel),(outer-bevel,hi),(inner+bevel,hi),
                 (inner,hi-bevel),(inner,lo+bevel)]
        segments=48;verts=[];faces=[]
        for radius,z in profile:
            for i in range(segments):
                a=2*np.pi*i/segments;verts.extend((radius*np.cos(a),radius*np.sin(a),z))
        for j in range(len(profile)):
            for i in range(segments):
                a=j*segments+i;b=j*segments+(i+1)%segments
                c=((j+1)%len(profile))*segments+(i+1)%segments;d=((j+1)%len(profile))*segments+i
                faces.extend((a,b,c,a,c,d))
        mesh='visual_smooth_'+prefix
        element(asset,'mesh',name=mesh,vertex=verts,face=faces,smoothnormal='true')
        for i in range(2):
            body=root.find(".//body[@name='"+prefix+'_'+str(i)+"']")
            for g in body.findall('geom'):g.set('rgba','1 1 1 0')
            element(body,'geom',name=mesh+'_'+str(i),type='mesh',mesh=mesh,
                    material='workshop_steel',mass=0,contype=0,conaffinity=0,group=2)
