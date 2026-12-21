"""Experimental collidable discretized hoist. Not the admitted task runtime.

1D MuJoCo flex capsules provide segment collision; tensile, force-limited
actuators connect the vertices. Uniform rest-length payout is an approximation
(no drum material transport). This candidate needs its own numerical checks.
"""
import math
import xml.etree.ElementTree as ET
import mujoco
import numpy as np
from .scene import World as StraightWorld, Command, DT, CONTROL_DT, crane_targets, START_Y

DT=.0002
SEGMENTS=12

def make_xml(layout=True):
    from .scene import make_xml as straight_xml
    root=ET.fromstring(straight_xml(layout))
    from .hook_geometry import replace_hook
    replace_hook(root)
    root.find('option').set('jacobian','dense');root.find('option').set('timestep',str(DT))
    wb=root.find('worldbody');tendons=root.find('tendon');acts=root.find('actuator')
    for name,pos,target in [('operator_rgb',(.4,-1.2,2.5),(4,0,1.1)),('hook_rgb',(.4,-.55,.30),(0,0,.18))]:
        cam=wb.find(".//camera[@name='%s']"%name)
        direction=np.asarray(target)-np.asarray(pos);direction/=np.linalg.norm(direction)
        right=np.cross(direction,[0.,0.,1.]);right/=np.linalg.norm(right)
        up=np.cross(right,direction)
        cam.set('pos',' '.join(map(str,pos)));cam.set('xyaxes',' '.join(map(str,np.r_[right,up])))
    deform=ET.SubElement(root,'deformable')
    # Initial local geometry is reset to the exact endpoint interpolation below.
    for side,y in [('a',-.5),('b',.5)]:
        names=['boom'];vertices=[f'6 {y} 0'];sites=['tip_'+side]
        for i in range(1,SEGMENTS):
            name=f'cable_{side}_{i}';names.append(name);vertices.append('0 0 0');sites.append(name)
            body=ET.SubElement(wb,'body',name=name,pos=f'0 {START_Y+y} {5-i*.2}')
            ET.SubElement(body,'inertial',pos='0 0 0',mass='.15',diaginertia='.00001 .00001 .00001')
            for axis,direction in [('x','1 0 0'),('y','0 1 0'),('z','0 0 1')]:
                ET.SubElement(body,'joint',name=name+'_'+axis,type='slide',axis=direction,limited='false',damping='0',armature='0')
            ET.SubElement(body,'site',name=name,size='.005')
        names.append('carrier');vertices.append(f'0 {y} .05');sites.append('line_'+side)
        flex=ET.SubElement(deform,'flex',name='cable_'+side,dim='1',radius='.012',body=' '.join(names),vertex=' '.join(vertices),element=' '.join(f'{i} {i+1}' for i in range(SEGMENTS)),rgba='.08 .08 .09 1')
        ET.SubElement(flex,'contact',internal='false',selfcollide='none',friction='.35 .002 .0001',solref='.008 1')
        for i in range(SEGMENTS):
            name=f'edge_{side}_{i}';t=ET.SubElement(tendons,'spatial',name=name,width='.005')
            ET.SubElement(t,'site',site=sites[i]);ET.SubElement(t,'site',site=sites[i+1])
            k=80000*SEGMENTS;c=600
            ET.SubElement(acts,'general',name=name,tendon=name,biastype='affine',gainprm=str(k),biasprm=f'0 {-k} {-c}',forcerange='-3500 0',ctrllimited='false')
    return ET.tostring(root,encoding='unicode')

class World(StraightWorld):
    def __init__(self,layout=True):
        self.xml=make_xml(layout);self.m=mujoco.MjModel.from_xml_string(self.xml);self.d=mujoco.MjData(self.m);self.reset()
    def reset(self):
        # Base reset assumes four controls; retain that contract explicitly here.
        self.m.actuator_biasprm[4:,0]=0
        self.m.actuator_biasprm[4:,2]=-600
        mujoco.mj_resetData(self.m,self.d);phi,theta=crane_targets(0,START_Y)
        self.d.joint('slew').qpos[0]=phi;self.d.joint('luff').qpos[0]=theta
        self.d.joint('carrier_free').qpos[3:]=[math.cos(phi/2),0,0,math.sin(phi/2)]
        self.d.joint('hook_yaw').qpos[0]=-phi
        self.targets=np.array([phi,theta,-phi,0.]);self.d.ctrl[:4]=self.targets
        mujoco.mj_forward(self.m,self.d)
        self.length=float(np.mean(self.d.ten_length[:2]))-.013
        for side in ['a','b']:
            start=self.d.site('tip_'+side).xpos.copy();end=self.d.site('line_'+side).xpos.copy()
            for i in range(1,SEGMENTS):
                name=f'cable_{side}_{i}';pos=start+(end-start)*i/SEGMENTS-self.m.body(name).pos
                for j,axis in enumerate('xyz'):self.d.joint(name+'_'+axis).qpos[0]=pos[j]
        self.d.ctrl[4:]=self.length/SEGMENTS
        mujoco.mj_forward(self.m,self.d)
        self.command=Command(phi,theta,self.length,-phi);self.tensions=-self.d.actuator_force[[4,4+SEGMENTS]].copy();self.ticks=0;self.max_penetration=0.
    def step(self,cmd):
        vals=np.array([cmd.slew,cmd.luff,cmd.length,cmd.yaw,cmd.gate]);lo=[-.95,.2,.5,-3.3,0];hi=[.95,1.25,6.,3.3,.44]
        if not np.isfinite(vals).all() or np.any(vals<lo) or np.any(vals>hi):raise ValueError('Invalid command')
        rates=np.array([.10,.08,.5,.30]);desired=np.array([cmd.slew,cmd.luff,cmd.yaw,cmd.gate])
        for _ in range(round(CONTROL_DT/DT)):
            self.targets+=np.clip(desired-self.targets,-rates*DT,rates*DT)
            delta=float(np.clip(cmd.length-self.length,-.28*DT,.28*DT));self.length+=delta
            self.d.ctrl[:4]=self.targets;self.d.ctrl[4:]=self.length/SEGMENTS
            # Dashpot acts on extension rate, including uniform rest-length payout.
            taut=self.d.ten_length[2:]>self.length/SEGMENTS
            c=600*taut
            self.m.actuator_biasprm[4:,2]=-c
            self.m.actuator_biasprm[4:,0]=c*delta/(DT*SEGMENTS)
            mujoco.mj_step(self.m,self.d)
            if not np.isfinite(self.d.qpos).all() or any(w.number for w in self.d.warning):raise RuntimeError('Invalid flex rollout')
            if self.d.ncon:self.max_penetration=max(self.max_penetration,max(0.,-float(min(self.d.contact.dist))))
        self.tensions=-self.d.actuator_force[[4,4+SEGMENTS]].copy();self.command=cmd;self.ticks+=1
    def private_state(self):
        # Flex contacts have geom=-1; do not misidentify those as the last geom.
        d=self.d;loads={k:0. for k in ['initial','middle','final','hook']}
        for i,c in enumerate(d.contact):
            if any(g<0 for g in c.geom):continue
            names=[self.m.geom(int(g)).name for g in c.geom]
            if not any(n.startswith(('beam_','lug_','lift_pin')) for n in names):continue
            f=np.zeros(6);mujoco.mj_contactForce(self.m,d,i,f)
            for key in loads:
                if any(n.startswith(key+'_') for n in names):loads[key]+=float(abs(f[0]))
        return {'t':float(d.time),'beam':d.body('beam').xpos.tolist(),'hook':d.body('hook').xpos.tolist(),'tensions':self.tensions.tolist(),'gate':float(d.joint('gate').qpos[0]),'yaw':float(d.joint('hook_yaw').qpos[0]),'contact_normal_N':loads}
