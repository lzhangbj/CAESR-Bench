"""Distributed spatial elastic rods coupled to gas and 3-D rigid contacts.

Prototype is an inextensible rod approximation, NOT chamber-wall FEM. Geometry
and dynamics are authored here, not imported from a commercial gripper. Pressure
moment is power-conjugate to cavity volume: V=V0+B*sum(theta), torque=p_gauge*B.
Each finger retains N bend, lateral and twist coordinates. Chamber-wall bulging is not simulated.
The gas side (supply, valves, chambers) is stepped in rollout.cpp (see native.py).
"""
import math
import numpy as np
import mujoco
from .pneumatics import ATM, RT

VERSION = 'd10.5-softgripper-v5'
LENGTH = 0.12
WIDTH = 0.012
THICKNESS = 0.012
MASS = 0.045
V0 = 6e-06
B = 1.2e-06
SUPPLY_VOLUME = 4e-05


def scene_xml(n=12, fingers=1, dt=0.0001, fixture='none', gravity=True,
              object_mass=0.04, object_kind='cylinder', object_yaw=30.0):
    if n < 3 or fingers not in (1, 3) or not np.isfinite(dt) or dt <= 0:
        raise ValueError('Invalid discretization')
    ds = LENGTH / n
    chains=[]
    for i in range(fingers):
        yaw = i*2*math.pi/3
        parts=[f'<body name="root_{i}" pos="{0.055*math.cos(yaw)} {0.055*math.sin(yaw)} 0" quat="{math.cos(yaw/2)} 0 0 {math.sin(yaw/2)}">']
        for j in range(n):
            # Half dual cell at the clamped root; continuum EI does not vary with mesh.
            k=0.0025/ds*(2 if j == 0 else 1)
            c=0.025
            parts.append(f'''<body name="link_{i}_{j}" pos="0 0 {0 if j==0 else -ds}">
              <joint name="lateral_{i}_{j}" type="hinge" axis="1 0 0" stiffness="{4*k}" damping="{4*k*c}"/>
              <joint name="twist_{i}_{j}" type="hinge" axis="0 0 1" stiffness="{2*k}" damping="{2*k*c}"/>
              <joint name="bend_{i}_{j}" type="hinge" axis="0 1 0" stiffness="{k}" damping="{k*c}"/>
              <geom name="pad_{i}_{j}" type="capsule" fromto="0 0 0 0 0 {-ds}" size="{THICKNESS/2}" mass="{MASS/n}" contype="{2<<i}" conaffinity="{17+(14 & ~(2<<i))}" rgba="0.08 0.45 0.65 1"/>
              <site name="tip_{i}_{j}" pos="0 0 {-ds}" size="0.001"/>
            ''')
        parts.extend(['</body>']*(n+1))
        chains.append(''.join(parts))
    obj=''
    if fixture in ('object','fixed'):
        joint='<freejoint name="object_free"/>' if fixture=='object' else ''
        if object_kind=='cylinder':
            geoms=f'<geom name="object_geom" type="cylinder" size="0.025 0.035" mass="{object_mass}"/>'
        elif object_kind=='shoulder':
            geoms=f'<geom name="object_geom" type="cylinder" size="0.024 0.025" mass="{object_mass*0.8}"/><geom name="object_neck" type="cylinder" pos="0 0 0.035" size="0.015 0.01" mass="{object_mass*0.2}"/>'
        elif object_kind=='box':
            geoms=f'<geom name="object_geom" type="box" size="0.022 0.018 0.035" mass="{object_mass}"/>'
        elif object_kind in ('teapot','figurine'):
            from .objects import object_geoms
            geoms=object_geoms(object_kind,object_mass)
        else: raise ValueError('Unknown object kind')
        height=0.026 if object_kind=='shoulder' else (0.046 if object_kind in ('teapot','figurine') else 0.036)
        angle=math.radians(object_yaw)
        obj=f'<body name="object" pos="0 0 {height}" quat="{math.cos(angle/2)} 0 0 {math.sin(angle/2)}">{joint}{geoms}</body>'
    pairs=''.join(f'<pair geom1="pad_{i}_{j}" geom2="object_geom" friction="0.7 0.7 0.0001 1e-05 1e-05" condim="3"/>'
                  for i in range(fingers) for j in range(n)) if obj else ''
    if obj and object_kind=='shoulder':
        pairs += ''.join(f'<pair geom1="pad_{i}_{j}" geom2="object_neck" friction="0.7 0.7 0.0001 1e-05 1e-05" condim="3"/>' for i in range(fingers) for j in range(n))
    if object_kind in ('teapot','figurine') and obj:
        import xml.etree.ElementTree as ET
        names=[g.attrib['name'] for g in ET.fromstring('<root>'+geoms+'</root>')]
        pairs=''.join(f'<pair geom1="pad_{i}_{j}" geom2="{name}" friction="0.7 0.7 0.0001 1e-05 1e-05" condim="3"/>' for i in range(fingers) for j in range(n) for name in names)
    return f'''<mujoco model="{VERSION}">
      <compiler angle="radian"/>
      <option timestep="{dt}" integrator="implicitfast" solver="Newton" cone="elliptic" iterations="100" tolerance="1e-10" gravity="0 0 {-9.81 if gravity else 0}"/>
      <size memory="32M"/>
      <default><pair solref="0.003 1" solimp="0.999 0.9999 0.0001"/><geom contype="16" conaffinity="15" rgba="0.8 0.38 0.12 1" friction="0.7 0.0001 1e-05" solref="0.003 1" solimp="0.999 0.9999 0.0001"/></default>
      <worldbody>
        <geom name="floor" type="plane" size="0.5 0.5 0.01" contype="1" conaffinity="30" rgba="0.55 0.56 0.57 1"/>
        <body name="carriage" pos="0 0 0.13">
          <joint name="stage_x" type="slide" axis="1 0 0" damping="4"/>
          <joint name="stage_z" type="slide" axis="0 0 1" damping="4"/>
          <geom name="palm" type="cylinder" pos="0 0 0.012" size="0.073 0.01" mass="0.35" contype="0" conaffinity="0" rgba="0.25 0.28 0.3 1"/>
          {''.join(chains)}
        </body>{obj}
      </worldbody>
      <contact>{pairs}</contact>
      <actuator><position name="x" joint="stage_x" kp="3000" kv="50" forcelimited="true" forcerange="-40 40"/>
      <position name="z" joint="stage_z" kp="3000" kv="50" forcelimited="true" forcerange="-40 40"/></actuator>
    </mujoco>'''


class World:
    def __init__(self, n=12, fingers=1, dt=0.0001, fixture='none',
                 gravity=True, object_mass=0.04, object_kind='cylinder', object_yaw=30.0):
        self.n=n;self.fingers=fingers;self.dt=dt
        self.xml=scene_xml(n,fingers,dt,fixture,gravity,object_mass,object_kind,object_yaw)
        self.model=mujoco.MjModel.from_xml_string(self.xml)
        self.data=mujoco.MjData(self.model)
        self.qids=np.array([[self.model.jnt_qposadr[self.model.joint(f'bend_{i}_{j}').id] for j in range(n)] for i in range(fingers)])
        self.dids=np.array([[self.model.jnt_dofadr[self.model.joint(f'bend_{i}_{j}').id] for j in range(n)] for i in range(fingers)])
        self.sids=np.array([[self.model.site(f'tip_{i}_{j}').id for j in range(n)] for i in range(fingers)])
        self.mass=np.full(fingers,ATM*V0/RT)
        self.supply_mass=ATM*SUPPLY_VOLUME/RT
        self.valves=np.zeros((fingers,2))
        self.mass_initial=self.mass.sum()+self.supply_mass
        self.external_mass=0.0;self.pressure_work=0.0;self.external_work=0.0
        mujoco.mj_forward(self.model,self.data)

    def volumes(self):
        v=V0+B*self.data.qpos[self.qids].sum(axis=1)
        if np.any(v<=V0*0.1):raise RuntimeError('Outside rod cavity domain')
        return v

    def pressures(self):
        return self.mass*RT/self.volumes()

    def snapshot(self):
        contacts=[]
        for c in self.data.contact[:self.data.ncon]:
            contacts.append([int(c.geom1),int(c.geom2),float(c.dist)])
        return dict(time=float(self.data.time),qpos=self.data.qpos.copy(),qvel=self.data.qvel.copy(),
                    pressure=self.pressures(),supply_pressure=self.supply_mass*RT/SUPPLY_VOLUME,
                    volume=self.volumes(),tips=self.data.site_xpos[self.sids].copy(),
                    mass_error=float(self.mass.sum()+self.supply_mass-self.mass_initial-self.external_mass),
                    max_penetration=max([0.0]+[-x[2] for x in contacts]),contacts=len(contacts),
                    warnings=int(sum(x.number for x in self.data.warning)))
