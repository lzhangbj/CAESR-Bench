"""Rigid latch/pin fixture for bounded-wrench mechanism probes (MuJoCo 3.3.2).

No object attachment, contact-triggered state transitions or pose changes during
stepping. The latch has a physical prismatic guide; all tools/pin/plate are free.
This module deliberately contains no agent interface or robot success claim.
"""
from dataclasses import asdict, dataclass
import xml.etree.ElementTree as ET
import mujoco
import numpy as np

VERSION='d71-mechanism-v1'
RUNTIME='3.3.2'
COLORS={'base':'.25 .29 .34 1','plate':'.35 .55 .68 1','latch':'.9 .55 .12 1',
        'pin':'.65 .68 .72 1','lever':'.22 .5 .28 1','support':'.75 .25 .22 1','pushrod':'.4 .3 .68 1'}

@dataclass(frozen=True)
class Spec:
    timestep: float=.001
    pin_radius: float=.006
    bore_halfwidth: float=.008
    gate_travel: float=.075
    gate_mass: float=.25
    gate_stiffness: float=20.
    friction: float=.45
    contact_time: float=.006


def vec(xs):return ' '.join(f'{float(x):.9g}' for x in xs)
def box(parent,name,pos,size,color='base',**kw):
    return ET.SubElement(parent,'geom',name=name,type='box',pos=vec(pos),size=vec(size),rgba=COLORS.get(color,color),**kw)

def ring(parent,name,x,z,h):
    # Four convex boxes make a genuine square bore; no filled convex-hull mesh.
    outer=.022;thick=(outer-h)/2
    for sign in (-1,1):
        box(parent,f'{name}_y{sign}',(x,sign*(h+thick),z),(.012,thick,outer))
        box(parent,f'{name}_z{sign}',(x,0,z+sign*(h+thick)),(.012,h,thick))

def camera(world,name,pos,target):
    z=np.array(pos)-target;z/=np.linalg.norm(z)
    x=np.cross([0.,0.,1.],z);x/=np.linalg.norm(x);y=np.cross(z,x)
    ET.SubElement(world,'camera',name=name,pos=vec(pos),xyaxes=vec([*x,*y]),fovy='45')

def build_xml(spec=Spec()):
    r=ET.Element('mujoco',model=VERSION)
    ET.SubElement(r,'compiler',angle='radian',autolimits='true')
    ET.SubElement(r,'option',timestep=str(spec.timestep),integrator='implicitfast',solver='Newton',
                  iterations='100',tolerance='1e-10',cone='elliptic',gravity='0 0 -9.81')
    default=ET.SubElement(r,'default')
    ET.SubElement(default,'geom',friction=f'{spec.friction} .003 .0001',condim='4',
                  solref=f'{spec.contact_time} 1',solimp='.95 .99 .001',density='700')
    ET.SubElement(default,'joint',damping='0')
    w=ET.SubElement(r,'worldbody')
    box(w,'workbench',(0,0,-.025),(.65,.5,.025),'.7 .68 .63 1')
    for x in (-.055,.055):
        ring(w,f'ear_{x}',x,.12,spec.bore_halfwidth)
        box(w,f'ear_leg_{x}',(x,0,.049),(.012,.022,.049))
    box(w,'plate_seat',(0,0,.0235),(.04,.078,.0235))
    box(w,'pin_rest',(.33,.22,.0045),(.06,.025,.0045))
    box(w,'rod_rest',(-.23,-.20,.0045),(.03,.02,.0045))
    # Sliding gate guide is a real machine constraint; decorative columns outside workspace.
    for y in (-.12,.14):
        box(w,f'guide_column_{y}',(.175,y,.135),(.012,.012,.135))
    box(w,'guide_bridge',(.146,.01,.28),(.041,.142,.01))
    gate=ET.SubElement(w,'body',name='latch',pos='.117 0 .13')
    ET.SubElement(gate,'joint',name='latch_slide',type='slide',axis='0 0 1',range=f'0 {spec.gate_travel}',
                  stiffness=str(spec.gate_stiffness),springref='0',damping='1',armature='.005')
    ET.SubElement(gate,'inertial',pos='0 0 0',mass=str(spec.gate_mass),diaginertia='.0004 .0002 .0004')
    box(gate,'blocking_face',(0,0,0),(.006,.035,.04),'latch')
    box(gate,'lift_tab',(0,-.053,-.024),(.02,.018,.006),'latch')
    # Lever fulcrum, axis X. Cylinder top is at .090 m.
    ET.SubElement(w,'geom',name='fulcrum',type='cylinder',pos='.117 -.17 .083',
                  size='.007 .022',quat='.7071067812 0 .7071067812 0',rgba=COLORS['base'])
    box(w,'fulcrum_stand',(.117,-.17,.038),(.022,.015,.038))
    plate=ET.SubElement(w,'body',name='plate',pos='0 0 .055')
    ET.SubElement(plate,'freejoint',name='plate_free')
    box(plate,'plate_deck',(0,0,0),(.035,.075,.008),'plate',mass='.25')
    ring(plate,'plate_eye',0,.065,spec.bore_halfwidth)
    box(plate,'plate_neck',(0,0,.026),(.012,.022,.018),'plate')
    pin=ET.SubElement(w,'body',name='pin',pos='0 0 .12')
    ET.SubElement(pin,'freejoint',name='pin_free')
    ET.SubElement(pin,'geom',name='pin_shaft',type='cylinder',size=f'{spec.pin_radius} .09',
                  quat='.7071067812 0 .7071067812 0',mass='.10',rgba=COLORS['pin'])
    box(pin,'pin_head',(.096,0,0),(.006,.014,.014),'pin',mass='.025')
    lever=ET.SubElement(w,'body',name='lever',pos='.117 -.17 .095')
    ET.SubElement(lever,'freejoint',name='lever_free')
    box(lever,'lever_bar',(0,0,0),(.012,.125,.005),'lever',mass='.12')
    box(lever,'lever_grip',(0,-.09,0),(.016,.04,.012),'lever',mass='.04')
    support=ET.SubElement(w,'body',name='support',pos='.25 .063 .07')
    ET.SubElement(support,'freejoint',name='support_free')
    box(support,'support_block',(0,0,0),(.018,.045,.07),'support',mass='.22')
    rod=ET.SubElement(w,'body',name='pushrod',pos='-.24 0 .12')
    ET.SubElement(rod,'freejoint',name='pushrod_free')
    ET.SubElement(rod,'geom',name='pushrod_shaft',type='cylinder',size='.004 .10',
                  quat='.7071067812 0 .7071067812 0',mass='.07',rgba=COLORS['pushrod'])
    box(rod,'pushrod_grip',(-.07,0,0),(.03,.012,.012),'pushrod',mass='.03')
    camera(w,'review',(.72,-.95,.65),np.array([.02,-.025,.1]))
    camera(w,'side',(.55,-.65,.33),np.array([.075,-.04,.12]))
    return ET.tostring(r,encoding='unicode')

class World:
    def __init__(self,spec=Spec()):
        if mujoco.__version__!=RUNTIME:raise RuntimeError(f'Expected MuJoCo {RUNTIME}, got {mujoco.__version__}')
        self.spec=spec;self.xml=build_xml(spec);self.model=mujoco.MjModel.from_xml_string(self.xml)
        self.data=mujoco.MjData(self.model);mujoco.mj_forward(self.model,self.data)
        self.ids={name:self.model.body(name).id for name in ('latch','plate','pin','lever','support','pushrod')}
    def pos(self,name):return self.data.xpos[self.ids[name]].copy()
    def gate(self):return float(self.data.joint('latch_slide').qpos[0])
    def contact_pairs(self):
        out=[]
        for c in self.data.contact[:self.data.ncon]:
            out.append((self.model.geom(c.geom1).name,self.model.geom(c.geom2).name,float(c.dist)))
        return out
