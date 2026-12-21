"""Finite-actuator crane and physical, side-opening lifting hook.

Local handoff prototype only. Two straight tension-only lines approximate a
bifilar hoist; line/obstacle collision is NOT implemented. Do not use this model
as evidence of routing around overhead structure. All beam/hook loads transfer
through MuJoCo contact, never a switched weld or pose update.
"""
from dataclasses import dataclass
import math
import numpy as np
import mujoco

DT = .001
CONTROL_DT = .04
BASE_X = -4.0
BASE_Z = .8
BOOM = 6.0
START_Y = -.2


def crane_targets(x, y):
    """Maintainer-only kinematics for mechanism experiments."""
    radius = math.hypot(x - BASE_X, y)
    if not 1.5 < radius < 5.9:
        raise ValueError('Tip outside prototype workspace')
    return math.atan2(y, x - BASE_X), math.acos(radius / BOOM)


def tip_height(x, y):
    return BASE_Z + math.sqrt(BOOM**2 - (x - BASE_X)**2 - y*y)


def box(name, pos, size, color, **kwargs):
    extra=' '.join(f'{k}="{v}"' for k,v in kwargs.items())
    return f'<geom name="{name}" type="box" pos="{pos}" size="{size}" rgba="{color}" {extra}/>'


def make_xml(layout=False):
    steel='.18 .24 .29 1';amber='.95 .56 .12 1';beam='.20 .48 .62 1'
    phi,theta=crane_targets(0,START_Y)
    hook_z=1.98
    s=['<mujoco model="d84_handoff_development">',
       '<compiler angle="radian" autolimits="true"/>',
       f'<option timestep="{DT}" integrator="implicitfast" solver="Newton" iterations="60" gravity="0 0 -9.81"/>',
       '<default><geom friction=".65 .005 .0002" solref=".008 1" solimp=".95 .99 .001" condim="3"/>',
       '<joint damping="1" armature=".1"/></default>',
       '<worldbody><light pos="0 -4 8" dir="0 0 -1"/>',
       '<geom name="ground" type="plane" size="10 10 .1" rgba=".16 .19 .21 1"/>',
       '<camera name="review" pos="9 -11 8" xyaxes=".774 .633 0 -.274 .335 .901" fovy="46"/>',
       '<camera name="detail" pos="2.7 -3 2.7" xyaxes=".743 .669 0 -.234 .260 .937" fovy="42"/>',
       '<camera name="crane_rgb" pos="-3.5 -1 3.5" xyaxes=".275 -.961 0 .45 .129 .884" fovy="65"/>']
    # Ordinary flat support benches: each supports a beam end, without attachment.
    for station,y,top in [('initial',START_Y,.55),('middle',-2.2,.9),('final',1.7,1.05)]:
        for side,x in [('left',-1.55),('right',1.55)]:
            s.append(box(f'{station}_{side}_leg',f'{x} {y} {top/2}',f'.12 .20 {top/2}',steel))
            s.append(box(f'{station}_{side}_pad',f'{x} {y} {top-.05}', '.38 .65 .05',
                         '.32 .48 .37 1' if station=='final' else '.42 .44 .43 1'))
    # Installation bay: a low hanging baffle leaves beam clearance underneath,
    # but blocks retreat on the -X side of its lifting pin. End identities stay
    # visible, so rotating the whole beam 180 degrees changes the installation.
    if layout:
        for x in [-2.65,2.65]:
            s.append(box(f'bay_post_{x}',f'{x} 2.65 1.8','.12 .12 1.8',steel))
        s.append(box('bay_header','0 2.65 3.5','2.77 .12 .10',steel))
        s.append(box('baffle_arm','-.45 1.9 3.5','.10 .85 .10',steel))
        s.append(box('baffle','-.45 1.8 2.55','.10 .70 .90','.42 .37 .30 1'))
    for side,x,col in [('a',-1.55,'.77 .25 .16 1'),('b',1.55,'.12 .43 .64 1')]:
        s.append(box('target_'+side,f'{x} 1.7 1.051','.35 .50 .001',col,mass='0',contype='0',conaffinity='0'))
    s += [box('crane_base','-4 0 .25','.70 .70 .25',steel),
          '<body name="slew" pos="-4 0 .8">',
          '<joint name="slew" axis="0 0 1" range="-.95 .95" damping="500" armature="100"/>',
          box('slew_housing','0 0 .1','.36 .36 .3',amber,mass='400'),
          '<camera name="operator_rgb" pos=".4 -.45 2.5" xyaxes="0 -1 0 .35 0 .937" fovy="65"/>',
          '<body name="boom"><joint name="luff" axis="0 -1 0" range=".2 1.25" damping="500" armature="100"/>',
          box('boom_main','3 0 0','3 .12 .12',amber,mass='250'),
          box('boom_head','6 0 0','.12 .58 .08',amber,mass='0',contype='0',conaffinity='0'),
          '<site name="tip_a" pos="6 -.5 0" size=".025"/><site name="tip_b" pos="6 .5 0" size=".025"/>',
          '</body></body>',
          f'<body name="carrier" pos="0 {START_Y} {hook_z+.55}"><freejoint name="carrier_free"/>',
          box('carrier_block','0 0 0','.24 .58 .08',steel,mass='30'),
          '<site name="line_a" pos="0 -.5 .05" size=".02"/><site name="line_b" pos="0 .5 .05" size=".02"/>',
          '<body name="hook" pos="0 0 -.55"><joint name="hook_yaw" axis="0 0 1" range="-3.3 3.3" damping="8"/>',
          box('hook_stem','-.18 0 .48','.055 .09 .10',amber,mass='3'),
          box('hook_back','-.20 0 .20','.05 .09 .20',amber,mass='5'),
          box('hook_saddle','0 0 0','.25 .09 .05',amber,mass='6'),
          box('hook_top','0 0 .40','.25 .09 .05',amber,mass='4'),
          '<camera name="hook_rgb" pos=".16 -.24 .42" xyaxes="1 0 0 0 .55 .835" fovy="85"/>',
          '<body name="gate" pos=".22 0 .20"><joint name="gate" type="slide" axis="0 1 0" range="0 .44" damping="25"/>',
          box('hook_gate','0 0 0','.035 .09 .16',amber,mass='2'),
          '</body></body></body>',
          f'<body name="beam" pos="0 {START_Y} 1.45"><freejoint name="beam_free"/>',
          box('beam_web','0 0 0','2 .09 .13',beam,mass='130'),
          box('beam_top','0 0 .115','2 .18 .025',beam,mass='10'),
          box('beam_bottom','0 0 -.115','2 .18 .025',beam,mass='10')]
    for side,x,col in [('a',-1.88,'.77 .25 .16 1'),('b',1.88,'.12 .43 .64 1')]:
        s.append(box('end_'+side,f'{x} 0 .145','.10 .18 .005',col,mass='0',contype='0',conaffinity='0'))
    # Pin at +.64 m; the pin lies in the open interior of the hook at reset.
    for y in [-.14,.14]:
        s.append(box('lug_'+str(y),f'0 {y} .38','.08 .03 .25',steel,mass='3'))
    s += ['<geom name="lift_pin" type="capsule" fromto="0 -.18 .64 0 .18 .64" size=".055" mass="4" rgba=".65 .69 .70 1"/>',
          '</body></worldbody>',
          '<tendon><spatial name="line_a" width=".012"><site site="tip_a"/><site site="line_a"/></spatial>',
          '<spatial name="line_b" width=".012"><site site="tip_b"/><site site="line_b"/></spatial></tendon>',
          '<actuator>',
          '<position name="slew" joint="slew" kp="250000" kv="18000" forcerange="-30000 30000" ctrlrange="-.95 .95"/>',
          '<position name="luff" joint="luff" kp="350000" kv="22000" forcerange="-40000 40000" ctrlrange=".2 1.25"/>',
          '<position name="yaw" joint="hook_yaw" kp="600" kv="55" forcerange="-180 180" ctrlrange="-3.3 3.3"/>',
          '<position name="gate" joint="gate" kp="12000" kv="180" forcerange="-500 500" ctrlrange="0 .44"/>',
          '</actuator></mujoco>']
    return '\n'.join(s)


@dataclass
class Command:
    slew: float
    luff: float
    length: float
    yaw: float = 0.
    gate: float = 0.


class World:
    """Development-only stepping; no private state is a public observation API."""
    def __init__(self, layout=False):
        self.xml=make_xml(layout)
        self.m=mujoco.MjModel.from_xml_string(self.xml)
        self.d=mujoco.MjData(self.m)
        self.reset()

    def reset(self):
        mujoco.mj_resetData(self.m,self.d)
        phi,theta=crane_targets(0,START_Y)
        self.d.joint('slew').qpos[0]=phi
        self.d.joint('luff').qpos[0]=theta
        self.d.joint('carrier_free').qpos[3:]=[math.cos(phi/2),0,0,math.sin(phi/2)]
        self.d.joint('hook_yaw').qpos[0]=-phi
        self.d.ctrl[:]=[phi,theta,-phi,0]
        mujoco.mj_forward(self.m,self.d)
        # Initial preload is below static tension so the initial load settles.
        self.length=float(np.mean(self.d.ten_length))-.008
        self.command=Command(phi,theta,self.length,-phi)
        self.targets=np.array([phi,theta,-phi,0.])
        self.tensions=np.zeros(2)
        self.ticks=0
        self.max_penetration=0.

    def step(self, cmd):
        vals=np.array([cmd.slew,cmd.luff,cmd.length,cmd.yaw,cmd.gate])
        if not np.isfinite(vals).all():raise ValueError('Nonfinite command')
        lo=np.array([-.95,.2,.5,-3.3,0]);hi=np.array([.95,1.25,6.,3.3,.44])
        if np.any(vals<lo) or np.any(vals>hi):raise ValueError('Out of range')
        rates=np.array([.10,.08,.5,.30])
        desired=np.array([cmd.slew,cmd.luff,cmd.yaw,cmd.gate])
        for _ in range(round(CONTROL_DT/DT)):
            self.targets+=np.clip(desired-self.targets,-rates*DT,rates*DT)
            length_delta=float(np.clip(cmd.length-self.length,-.28*DT,.28*DT))
            self.length+=length_delta
            self.d.ctrl[:]=self.targets
            self.d.qfrc_applied[:]=0
            # Finite winch force with unilateral elasticity. No compression,
            # no attachment state switching, and no forces on the beam itself.
            for i in range(2):
                stretch=self.d.ten_length[i]-self.length
                velocity=self.d.ten_velocity[i]-length_delta/DT
                tension=float(np.clip(80000*stretch+2200*velocity,0,3500)) if stretch>0 else 0.
                self.tensions[i]=tension
                self.d.qfrc_applied[:]-=self.d.ten_J[i,:]*tension
            mujoco.mj_step(self.m,self.d)
            if not np.isfinite(self.d.qpos).all() or any(w.number for w in self.d.warning):
                raise RuntimeError('Invalid physical rollout')
            if self.d.ncon:self.max_penetration=max(self.max_penetration,max(0.,-float(min(self.d.contact.dist))))
        self.command=cmd;self.ticks+=1

    def private_state(self):
        m,d=self.m,self.d
        result={'t':float(d.time),'beam':d.body('beam').xpos.tolist(),
                'hook':d.body('hook').xpos.tolist(),'tensions':self.tensions.tolist(),
                'gate':float(d.joint('gate').qpos[0]),'yaw':float(d.joint('hook_yaw').qpos[0])}
        loads={k:0. for k in ['initial','middle','final','hook']}
        for i in range(d.ncon):
            c=d.contact[i];names=[m.geom(int(g)).name for g in c.geom]
            if not any(n.startswith(('beam_','lug_','lift_pin')) for n in names):continue
            f=np.zeros(6);mujoco.mj_contactForce(m,d,i,f)
            for key in loads:
                if any(n.startswith(key+'_') for n in names):loads[key]+=float(abs(f[0]))
        result['contact_normal_N']=loads
        return result
