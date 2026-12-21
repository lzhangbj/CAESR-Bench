"""Rigid dual-Panda flat-key/rectangular-guide workstation. No grasp welds."""
from pathlib import Path
import copy, json, math, os, xml.etree.ElementTree as ET
import numpy as np
import mujoco
from scipy.spatial.transform import Rotation

def robot_directory():
    """Public Panda assets: $CAESRBENCH_D112_ROBOT, else the nearest ancestor holding
    data/d11_2_insertion/panda, else /public/data/d11_2_insertion/panda."""
    if os.environ.get('CAESRBENCH_D112_ROBOT'):return Path(os.environ['CAESRBENCH_D112_ROBOT'])
    for parent in Path(__file__).resolve().parents:
        if (parent/'data/d11_2_insertion/panda/panda.xml').is_file():return parent/'data/d11_2_insertion/panda'
    return Path('/public/data/d11_2_insertion/panda')
ROBOT=robot_directory()
DT=1/1200; SUBSTEPS=40
BASES=[[-0.55,0.2,0.78],[0.55,0.2,0.78]]
SLEEVE_POS=np.array([-0.025,-0.1,0.83]); PEG_POS=np.array([0.115,-0.1,0.83])

def vec(x):return ' '.join(f'{v:.12g}' for v in np.asarray(x).ravel())

def quat(r):return vec(Rotation.from_matrix(r).as_quat()[[3,0,1,2]])

def build():
    r=ET.Element('mujoco',model='d112-flat-key-guide-model-v2')
    ET.SubElement(r,'compiler',angle='radian',autolimits='true')
    ET.SubElement(r,'option',timestep=str(DT),integrator='implicitfast',solver='Newton',iterations='60',
                  tolerance='1e-9',cone='elliptic',gravity='0 0 -9.81',jacobian='sparse')
    defaults=ET.SubElement(r,'default');ET.SubElement(defaults,'geom',solref='0.004 1',solimp='0.99 0.999 0.0001',margin='0',gap='0',condim='3')
    asset=ET.SubElement(r,'asset');world=ET.SubElement(r,'worldbody');actuator=ET.SubElement(r,'actuator');contact=ET.SubElement(r,'contact');equality=ET.SubElement(r,'equality')
    ET.SubElement(world,'geom',name='table',type='box',pos='0 0 0.735',size='0.7 0.45 0.015',friction='0.45 0.001 1e-05',rgba='0.53 0.55 0.54 1')
    for arm,base in enumerate(BASES):
        src=ET.parse(ROBOT/'panda.xml').getroot();prefix=f'a{arm}_'
        for n in src.iter():
            if n.tag=='mesh' and n.get('file') and not n.get('name'):n.set('name',Path(n.get('file')).stem)
            for k in ('name','class','childclass','mesh','material','joint','joint1','joint2','tendon','body1','body2','site'):
                if k in n.attrib:n.set(k,prefix+n.get(k))
            if n.tag=='mesh':n.set('file',str(ROBOT/'assets'/n.get('file')))
        body=src.find('worldbody/body');body.set('pos',vec(base));body.set('quat','1 0 0 0' if arm==0 else '0 0 0 1')
        ET.SubElement(src.find(f".//body[@name='{prefix}hand']"),'site',name=prefix+'grasp',pos='0 0 0.1034',size='0.002')
        for side in ('left','right'):
            finger=src.find(f".//body[@name='{prefix}{side}_finger']")
            for n in list(finger):
                if n.tag=='geom' and 'pad_collision' in n.get('class',''):finger.remove(n)
            ET.SubElement(finger,'geom',name=prefix+side+'_pad',type='box',size='0.015 0.0055 0.02',pos='0 0.0055 0.0445',
                rgba='0.025 0.035 0.04 1',group='2',mass='0.004',friction='1 0.006 0.0001',condim='4',priority='3')
        # Explicit motors with finite effort; gravity compensation is inside the cap.
        for j in range(1,8):
            limit=87 if j<=4 else 12
            ET.SubElement(actuator,'motor',name=prefix+f'drive{j}',joint=prefix+f'joint{j}',gear='1',ctrlrange=f'{-limit} {limit}')
        for j in (1,2):ET.SubElement(actuator,'motor',name=prefix+f'finger_drive{j}',joint=prefix+f'finger_joint{j}',gear='1',ctrlrange='-30 30')
        # Mechanical coupling of the two sliders, as in the source Panda hand.
        # This constrains the hand mechanism only, never either grasped object.
        ET.SubElement(equality,'joint',joint1=prefix+'finger_joint1',joint2=prefix+'finger_joint2',solref='0.004 1',solimp='0.99 0.999 0.0001')
        for tag,dst in [('default',defaults),('asset',asset)]:
            for n in src.find(tag):dst.append(copy.deepcopy(n))
        world.append(body)
        # Disable intra-arm mesh contacts only; table, parts and other arm remain live.
        names=[n.get('name') for n in body.iter('body')]
        for i,a in enumerate(names):
            for b in names[i+1:]:ET.SubElement(contact,'exclude',body1=a,body2=b)
    # Supports are fixed fixtures with the same dimensions in rendering.
    supports=[]
    def box(name,pos,half,color=(0.06,0.09,0.11,1),rotation=None):
        kw=dict(name=name,type='box',pos=vec(pos),size=vec(half),rgba=vec(color),friction='0.5 0.001 1e-05')
        if rotation is not None:kw['quat']=quat(rotation)
        ET.SubElement(world,'geom',**kw);supports.append(kw)
    sx,sy,sz=SLEEVE_POS
    box('sleeve_nest_base',[sx-0.035,sy,0.755],[0.047,0.04,0.005])
    box('sleeve_nest_support',[sx-0.035,sy,0.7825],[0.025,0.012,0.0225])
    px,py,pz=PEG_POS
    box('peg_nest_base',[px+0.064,py,0.755],[0.075,0.034,0.005])
    box('peg_rear_support',[px+0.1025,py,0.789],[0.016,0.009,0.029])
    box('peg_front_post',[px+0.025,py,0.793],[0.009,0.012,0.033])
    meshes={};visual=[]
    faces=np.array([[0,2,1],[0,3,2],[4,5,6],[4,6,7],[0,1,5],[0,5,4],[1,2,6],[1,6,5],[2,3,7],[2,7,6],[3,0,4],[3,4,7]])
    def meshgeom(body,name,v,material,density,friction):
        meshes[name]=dict(vertices=np.asarray(v).tolist(),faces=faces.tolist(),material=material,body=body.get('name'))
        ET.SubElement(asset,'mesh',name=name,vertex=vec(v),face=' '.join(map(str,faces.ravel())))
        ET.SubElement(body,'geom',name=name,type='mesh',mesh=name,density=str(density),friction=vec([friction,0.001,1e-05]),
            priority='2',rgba=vec((0.04,0.18,0.27,1) if material=='aluminum' else (0.34,0.39,0.43,1)))
    sleeve=ET.SubElement(world,'body',name='sleeve',pos=vec(SLEEVE_POS));ET.SubElement(sleeve,'freejoint',name='sleeve_free')
    # Four convex wall pieces make an exact open rectangular guide.
    corners=np.array([[1,1],[-1,1],[-1,-1],[1,-1]])
    def ringpoints(x,half,indices,inner=False):
        yz=corners[indices]*np.asarray(half)
        if inner:yz[:,0]=yz[:,0]/math.cos(math.radians(2.5))-x*math.tan(math.radians(2.5))
        return np.c_[np.full(len(indices),x),yz]
    def cell(x0,x1,inner0,inner1,outer0,outer1):return np.r_[inner0[:1],outer0[:1],outer0[1:],inner0[1:],inner1[:1],outer1[:1],outer1[1:],inner1[1:]]
    for i in range(4):
        a=np.array([i,(i+1)%4]);outer=(0.025,0.025);liner=(0.021,0.012)
        slot=(0.0144,0.0044)
        v=cell(-0.07,0,ringpoints(-0.07,liner,a),ringpoints(0,liner,a),ringpoints(-0.07,outer,a),ringpoints(0,outer,a))
        meshgeom(sleeve,f'housing_{i}',v,'aluminum',2700,0.4)
        for k,(x0,x1,r0,r1) in enumerate([(-0.07,-0.008,slot,slot),(-0.008,0,slot,(0.018,0.008))]):
            v=cell(x0,x1,ringpoints(x0,r0,a,inner=True),ringpoints(x1,r1,a,inner=True),ringpoints(x0,liner,a),ringpoints(x1,liner,a))
            meshgeom(sleeve,f'bushing_{k}_{i}',v,'steel',7800,0.3)
    for y in (-0.02,0.02):
        for z in (-0.019,0.019):
            ET.SubElement(sleeve,'geom',name=f'fastener_{y}_{z}',type='cylinder',pos=vec([0.0006,y,z]),
                size='0.0028 0.0006',quat=vec([np.sqrt(0.5),0,np.sqrt(0.5),0]),density='7800',rgba='0.06 0.07 0.08 1')
    peg=ET.SubElement(world,'body',name='peg',pos=vec(PEG_POS));ET.SubElement(peg,'freejoint',name='peg_free')
    ET.SubElement(peg,'geom',name='peg_shaft',type='box',pos='0.04325 0 0',size='0.04175 0.014 0.004',density='7800',friction=vec([0.3,0.001,1e-05]),priority='2')
    tip=[]
    for x,half in [(0,(0.0125,0.0025)),(0.0015,(0.014,0.004))]:
        tip.extend([[x,y,z] for y,z in corners*np.asarray(half)])
    ET.SubElement(asset,'mesh',name='peg_tip_mesh',vertex=vec(tip))
    ET.SubElement(peg,'geom',name='peg_tip',type='mesh',mesh='peg_tip_mesh',density='7800',friction=vec([0.3,0.001,1e-05]),priority='2')
    ET.SubElement(peg,'geom',name='peg_handle',type='box',pos='0.1025 0 0',size='0.0175 0.015 0.012',density='2700',friction='1 0.001 1e-05',priority='1')
    # Stiff regularization is confined to the two steel mating surfaces.
    # Pad, nest and table contacts keep their separate compliant settings.
    for key in ('peg_shaft','peg_tip'):
        for segment in range(2):
            for wall in range(4):
                ET.SubElement(contact,'pair',geom1=key,geom2=f'bushing_{segment}_{wall}',
                    condim='3',solref='-320000 -1150',solimp='0.99 0.999 0.0001',
                    friction=vec([0.3,0.3,0.001,1e-05,1e-05]))
    xml=ET.tostring(r,encoding='unicode');m=mujoco.MjModel.from_xml_string(xml)
    return m,xml,dict(bases=BASES,supports=supports,meshes=meshes,design='flat_key_rectangular_guide_v2',
        workpiece_dimensions_m=dict(guide_body=[0.07,0.05,0.05],key_working_section=[0.085,0.028,0.008]),
        notes='Four convex walls per segment preserve an exact open rectangular guide; no grasp constraints.')

