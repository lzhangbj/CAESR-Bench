"""FR3 and tabletop rigid-object modeling candidate. SI units throughout."""
from pathlib import Path
import copy
import xml.etree.ElementTree as ET
import numpy as np
import mujoco

# Robot assets: data/d11_5_rigid_object of the enclosing public tree, else /public's.
ASSETS=next((p/'data/d11_5_rigid_object' for p in Path(__file__).resolve().parents
             if (p/'data/d11_5_rigid_object/franka_fr3').is_dir()),Path('/public/data/d11_5_rigid_object'))
DT=0.001
CONTROL_DT=0.05
HOME=np.array([0.0,-0.35,0.0,-2.1,0.0,1.75,0.785398])
TABLE_Z=0.75
BOX_POS=np.array([0.43,-0.07,TABLE_Z+0.0175])
CAMERAS={'top':(960,720),'oblique':(960,720)}
VERSION='d11.5-rigid-object-model-v1'

def vec(x):return ' '.join(f'{v:.12g}' for v in x)

def axes(p,t):
    z=np.array(p)-np.array(t);z/=np.linalg.norm(z)
    x=np.cross([0,0,1],z);x/=np.linalg.norm(x)
    return vec(np.r_[x,np.cross(z,x)])

def scene_xml():
    r=ET.parse(ASSETS/'franka_fr3/fr3.xml').getroot();r.set('model',VERSION)
    r.find('compiler').set('meshdir',str(ASSETS/'franka_fr3/assets'))
    r.find('option').attrib.update(timestep=str(DT),gravity='0 0 -9.81',integrator='implicitfast',cone='elliptic',iterations='50')
    r.remove(r.find('keyframe'))
    base=r.find(".//body[@name='base']");base.set('pos','-0.12 0.18 0.785')
    # Reuse only the licensed parallel-hand component from the packaged Panda.
    pr=ET.parse(ASSETS/'hand/panda.xml').getroot()
    for m in pr.find('asset').findall('mesh'):
        if m.get('file','').startswith(('hand','finger')):
            c=copy.deepcopy(m);c.set('file',str(ASSETS/'hand/assets'/m.get('file')));r.find('asset').append(c)
    ET.SubElement(r.find('asset'),'material',name='off_white',rgba='0.9 0.9 0.88 1')
    pd=pr.find("./default/default[@class='panda']")
    for name in ('finger','fingertip_pad_collision_1','fingertip_pad_collision_2','fingertip_pad_collision_3','fingertip_pad_collision_4','fingertip_pad_collision_5'):
        node=pd.find(f".//default[@class='{name}']");r.find('default').append(copy.deepcopy(node))
    hand=copy.deepcopy(pr.find(".//body[@name='hand']"));r.find(".//body[@name='fr3_link7']").append(hand)
    ET.SubElement(hand,'site',name='grasp_reference',pos='0 0 0.1034',size='0.001',rgba='0 0 0 0')
    for g in hand.findall('.//geom'):
        if 'collision' in g.get('class',''):
            g.set('friction','1.1 0.003 0.0001');g.set('solref','0.004 1');g.set('group','3')
    r.append(copy.deepcopy(pr.find('tendon')));r.append(copy.deepcopy(pr.find('equality')))
    for a in r.find('actuator'):
        a.set('kp','900' if int(a.get('joint')[-1])<=4 else '450')
        a.set('kv','70' if int(a.get('joint')[-1])<=4 else '30')
    ET.SubElement(r.find('actuator'),'position',name='gripper',tendon='split',kp='2200',kv='25',ctrlrange='0 0.04',forcerange='-70 70')
    w=r.find('worldbody')
    def geom(parent,name,typ,pos,size,color,contact=False,**extra):
        return ET.SubElement(parent,'geom',name=name,type=typ,pos=vec(pos),size=vec(size),rgba=vec(color),
            contype='1' if contact else '0',conaffinity='1' if contact else '0',**extra)
    geom(w,'floor','plane',[0,0,0],[5,5,0.02],[0.28,0.32,0.34,1],True)
    geom(w,'table_top','box',[0.35,0,0.72],[0.6,0.4,0.03],[0.16,0.18,0.19,1],True,friction='0.3 0.001 0.0001')
    # Flush panel; visual only, collision remains the continuous table plane.
    geom(w,'work_surface','box',[0.45,-0.03,0.75015],[0.35,0.25,0.00015],[0.32,0.36,0.37,1])
    geom(w,'robot_mount','box',[-0.12,0.18,0.7675],[0.105,0.105,0.0175],[0.075,0.085,0.095,1],True)
    for k,(x,y) in enumerate([(-0.2,-0.35),(-0.2,0.35),(0.9,-0.35),(0.9,0.35)]):
        geom(w,f'leg_{k}','box',[x,y,0.36],[0.025,0.025,0.34],[0.52,0.55,0.57,1])
        geom(w,f'foot_{k}','cylinder',[x,y,0.015],[0.037,0.015],[0.045,0.055,0.06,1])
    for i,y in enumerate([-0.35,0.35]):geom(w,f'beam_x_{i}','box',[0.35,y,0.66],[0.55,0.025,0.035],[0.52,0.55,0.57,1])
    for i,x in enumerate([-0.2,0.9]):geom(w,f'beam_y_{i}','box',[x,0,0.66],[0.025,0.35,0.035],[0.52,0.55,0.57,1])
    geom(w,'control_cabinet','box',[-0.02,0.12,0.27],[0.15,0.18,0.22],[0.1,0.12,0.14,1])
    geom(w,'rear_wall','box',[0.3,1.5,1.3],[3,0.03,1.3],[0.66,0.69,0.7,1])
    geom(w,'side_wall','box',[-1.4,0,1.3],[0.03,1.5,1.3],[0.6,0.64,0.66,1])
    body=ET.SubElement(w,'body',name='specimen',pos=vec(BOX_POS))
    ET.SubElement(body,'freejoint',name='specimen_free')
    # Six solid aluminium panels of the box shell; two equal solid steel cylinders inside it make
    # up the rest of the body's mass.
    L,W,H,th=0.12,0.06,0.035,0.002
    parts=[]
    for s,c in [((L,W,th),(0,0,(H-th)/2)),((L,W,th),(0,0,-(H-th)/2)),
                ((th,W,H-2*th),((L-th)/2,0,0)),((th,W,H-2*th),(-(L-th)/2,0,0)),
                ((L-2*th,th,H-2*th),(0,(W-th)/2,0)),((L-2*th,th,H-2*th),(0,-(W-th)/2,0))]:
        s=np.array(s);c=np.array(c);m=2700.0*np.prod(s)
        parts.append((m,np.diag(m/12*(np.sum(s*s)-s*s))+m*(c@c*np.eye(3)-np.outer(c,c))))
    m=(0.6166848-sum(m for m,_ in parts))/2;rc=np.sqrt(m/(7850*np.pi*0.027))
    for c in (np.array([-0.035,0,0]),np.array([0.035,0,0])):
        parts.append((m,np.diag([m*(3*rc**2+0.027**2)/12]*2+[m*rc**2/2])+m*(c@c*np.eye(3)-np.outer(c,c))))
    ET.SubElement(body,'inertial',pos='0 0 0',mass=repr(float(sum(m for m,_ in parts))),
                  diaginertia=' '.join(repr(float(v)) for v in np.diag(sum(I for _,I in parts))))
    geom(body,'specimen_shell','box',[0,0,0],[0.06,0.03,0.0175],[0.075,0.2,0.27,1],True,friction='0.3 0.001 0.0001',condim='4',solref='0.004 1')
    geom(body,'specimen_lid','box',[0,0,0.0177],[0.0588,0.0288,0.0002],[0.1,0.25,0.32,1])
    geom(body,'specimen_base_rim','box',[0,0,-0.0158],[0.0601,0.0301,0.0012],[0.5,0.54,0.55,1])
    for i,(x,y) in enumerate([(-0.05,-0.021),(-0.05,0.021),(0.05,-0.021),(0.05,0.021)]):
        geom(body,f'specimen_screw_{i}','cylinder',[x,y,0.0182],[0.0022,0.0003],[0.22,0.25,0.26,1])
    pos=[0.45,-0.0301,1.77];ET.SubElement(w,'camera',name='top',pos=vec(pos),xyaxes=axes(pos,[0.45,-0.03,0.75]),fovy='39')
    pos=[0.98,-0.91,1.28];ET.SubElement(w,'camera',name='oblique',pos=vec(pos),xyaxes=axes(pos,[0.42,-0.03,0.78]),fovy='42')
    pos=[1.7,-2.1,1.95];ET.SubElement(w,'camera',name='overview',pos=vec(pos),xyaxes=axes(pos,[0.28,0,0.91]),fovy='49')
    pos=[0.66,-0.38,1.02];ET.SubElement(w,'camera',name='detail',pos=vec(pos),xyaxes=axes(pos,BOX_POS),fovy='31')
    # The shared render bridge reads geom_rgba, so resolve named materials into
    # each visual geom explicitly (rather than losing the robot's dark joints).
    palette={x.get('name'):x.get('rgba') for x in r.find('asset').findall('material')}
    palette['black']='0.028 0.034 0.04 1'
    for g in r.findall('.//geom'):
        if g.get('material') in palette:g.set('rgba',palette[g.get('material')])
    return ET.tostring(r,encoding='unicode')

def compile_model():return mujoco.MjModel.from_xml_string(scene_xml())

# Initial state of every episode: the arm after 0.5 s of settling at HOME with the
# gripper open, the box resting on the table.
INITIAL=dict(
    qpos=[3.731320943614946e-08,-0.3284350021912753,0.00025104123685571096,-2.1252004236051163,
          -0.001392452801109785,1.7456247939282332,0.7853923485767625,0.03999997797996938,
          0.04000002202178853,0.43,-0.07,0.7674214514747937,1.0,0.0,0.0,0.0],
    qvel=[1.2313185565055757e-06,-2.0684804867303767e-05,0.00022367641004633404,-0.0009352849666207342,
          -0.0010862371101078975,-0.0008078533422608529,-2.538182102149762e-06,-5.529449237509386e-09,
          5.517598020775367e-09,0.0,0.0,-2.6309933192492857e-08,0.0,0.0,0.0],
    ctrl=[0.0,-0.35,0.0,-2.1,0.0,1.75,0.785398,0.04],
    qacc_warmstart=[2.8635408846698226e-05,6.588450087616913e-05,-0.000747596878607433,0.002064005524732263,
                    0.0047181520788245794,0.003079802831059445,3.221922522440064e-06,0.00012389502228322738,
                    -0.00012389490918647919,0.0,0.0,5.862272249573192e-07,0.0,0.0,0.0])

class World:
    def __init__(self):
        self.model=compile_model();self.data=mujoco.MjData(self.model)
        for k,v in INITIAL.items():getattr(self.data,k)[:]=v
        self.data.time=0;mujoco.mj_forward(self.model,self.data)
    def step(self,target,opening):
        self.data.ctrl[:]=np.r_[target,opening/2]
        for _ in range(round(CONTROL_DT/DT)):mujoco.mj_step(self.model,self.data)
        mujoco.mj_forward(self.model,self.data)
        if not np.isfinite(self.data.qpos).all():raise RuntimeError('Nonfinite physics')
