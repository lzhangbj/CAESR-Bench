"""Public original-world construction, SI units.

Each of 15 bristle strands is four articulated slender collision capsules with
planar bending springs. This is a reduced bristle-bundle model, not continuum
hair, dust, suction, or an unconstrained three-dimensional fibre simulation.
"""
import math
import re
from pathlib import Path
import numpy as np

VERSION = 'd10.2-sweeper-prototype-v5.0-cycles-interior'
ARENA_BOUNDS = (-1.15, 1.25, -0.9, 0.9)
WALL_HEIGHT, WALL_THICKNESS = 0.24, 0.04
DT, CONTROL_DT = 0.001, 0.02
WIDTH, HEIGHT = 640, 480
CAMERAS = ('ego',)
SEQUENCES = ('s01', 's02', 's03')
# 500 RGB frames at 50 Hz encode exactly 10 s, including the final frame hold.
FRAME_COUNT = 500
STRANDS, LINKS = 15, 4
BRISTLE_LENGTH, BRISTLE_RADIUS = 0.041, 0.0028
# Hub bottom stays above the floor; flexible strands attach to its lower rim.
BRUSH_MOUNT_Z = -0.104
BRISTLE_ROOT_Z = -0.01
# Nominal bottom: 0.12 - 0.104 - 0.01 - 0.0028 = 0.0032 m.
NOMINAL_BRISTLE_CLEARANCE = 0.0032
BLOCKS = tuple(f'object_{c}' for c in 'ABCDEFGHIJ')
COLORS = dict(zip(BLOCKS, [(0.82,0.24,0.17),(0.14,0.63,0.39),(0.16,0.4,0.83),(0.88,0.65,0.12),
    (0.65,0.31,0.71),(0.12,0.66,0.71),(0.9,0.4,0.54),(0.49,0.61,0.17),(0.81,0.43,0.15),(0.44,0.49,0.62)]))
# Fixed scattered positions and orientations. Geometries, layouts and visual
# marks are identical in old/new worlds; contacts, never scripted translations.
LAYOUT = [(-0.19,-0.122,0.3),(0.032,-0.188,-0.7),(0.308,-0.23,0.8),(0.38,0.04,-0.4),(0.206,0.214,0.2),
          (-0.07,0.178,-0.5),(0.08,0.055,0.7),(0.26,0.118,1.1),(-0.19,0.04,0.5),(0.104,-0.344,-0.4)]
SHAPES = ('L bracket','T piece','cross','U bracket','triangular prism',
          'dumbbell','rounded bar','open ring','irregular prism','stepped piece')


def _shape_parts(i):
    """Analytic compound collision parts, each (XML attributes, relative mass),
    followed by the sliding friction against the floor and against the bristles."""
    def box(x,y,sx,sy):
        return (f'type="box" pos="{x} {y} 0" size="{sx} {sy} 0.022"', sx*sy)
    def capsule(x1,y1,x2,y2,r):
        return (f'type="capsule" fromto="{x1} {y1} 0 {x2} {y2} 0" size="{r}"', r*r*(math.hypot(x2-x1,y2-y1)+4*r/3))
    if i == 0: return [box(-0.025,0,0.012,0.05),box(0.013,-0.038,0.026,0.012)], 0.2, 0.48
    if i == 1: return [box(0,0.033,0.05,0.012),box(0,-0.012,0.012,0.033)], 0.2, 0.48
    if i == 2: return [box(0,0,0.012,0.052),box(-0.032,0,0.02,0.012),box(0.032,0,0.02,0.012)], 0.2, 0.48
    if i == 3: return [box(-0.038,0,0.012,0.045),box(0.038,0,0.012,0.045),box(0,-0.033,0.026,0.012)], 0.2, 0.48
    if i == 4: return [('type="mesh" mesh="triangle"',1)], 0.2, 0.48
    if i == 5: return [capsule(-0.047,0,0.047,0,0.01),('type="sphere" pos="-0.047 0 0" size="0.024"',6e-05),('type="sphere" pos="0.047 0 0" size="0.024"',6e-05)], 0.2, 0.48
    if i == 6: return [capsule(-0.035,0,0.035,0,0.022)], 0.2, 0.48
    if i == 7:
        # 7/8 ring leaves a real opening; collision union preserves concavity.
        return [capsule(0.044*math.cos(a),0.044*math.sin(a),0.044*math.cos(a+math.pi/4),0.044*math.sin(a+math.pi/4),0.01) for a in np.arange(7)*math.pi/4], 0.2, 0.48
    if i == 8: return [('type="mesh" mesh="irregular"',1)], 0.2, 0.48
    return [box(-0.03,-0.015,0.015,0.035),box(0,0,0.015,0.035),box(0.03,0.015,0.015,0.035)], 0.2, 0.48


def object_geom_names():
    return {name: [f'{name}_part{j}' for j in range(len(_shape_parts(i)[0]))] for i,name in enumerate(BLOCKS)}


def _prism(name, points):
    vertices = ' '.join(f'{x} {y} {z}' for z in [-0.022,0.022] for x,y in points)
    return f'<mesh name="{name}" vertex="{vertices}"/>'


def _bristles():
    output=[]
    for strand in range(STRANDS):
        bundle, fan = divmod(strand,5)
        angle = bundle*2*math.pi/3 + (fan-2)*0.09
        color = ['0.22 0.2 0.16 1','0.3 0.27 0.21 1','0.38 0.34 0.26 1'][fan%3]
        chain=''
        for link in reversed(range(LINKS)):
            pos=f'{0.035*math.cos(angle)} {0.035*math.sin(angle)} {BRISTLE_ROOT_Z}' if link==0 else f'{BRISTLE_LENGTH} 0 0'
            quat=f'quat="{math.cos(angle/2)} 0 0 {math.sin(angle/2)}"' if link==0 else ''
            taper=1-0.15*link
            fibres=''.join(f'<geom type="capsule" fromto="0 {dy} 0.002 {BRISTLE_LENGTH} {dy} 0.002" size="0.00048" mass="0" contype="0" conaffinity="0" rgba="{color}"/>' for dy in [-0.0018,-0.0006,0.0006,0.0018])
            chain=f'''<body name="bristle_{strand}_{link}" pos="{pos}" {quat}>
              <joint name="bend_{strand}_{link}" axis="0 0 1" stiffness="{0.005*taper}" damping="8e-05" armature="2e-08" limited="true" range="-1.3 1.3"/>
              <geom name="hair_{strand}_{link}" type="capsule" fromto="0 0 0 {BRISTLE_LENGTH} 0 0" size="{BRISTLE_RADIUS}" contype="2" conaffinity="5" mass="{0.0012/LINKS}" rgba="{color}"/>{fibres}{chain}</body>'''
        output.append(chain)
    return ''.join(output)



def _shell_mesh():
    # Lathed manufactured cover; collision shell remains separately specified.
    verts=[];faces=[]
    rings=[(0.151,-0.042),(0.159,-0.035),(0.161,-0.02),(0.161,0.02),(0.158,0.039),(0.15,0.047),(0.135,0.052),(0.03,0.055)]
    n=96
    for r,z in rings:
        verts.extend((r*math.cos(i*2*math.pi/n),r*math.sin(i*2*math.pi/n),z) for i in range(n))
    for j in range(len(rings)-1):
        for i in range(n):
            a=j*n+i;b=j*n+(i+1)%n;c=b+n;d=a+n
            faces.extend([(a,b,c),(a,c,d)])
    vertices=' '.join(' '.join(map(str,v)) for v in verts)
    triangles=' '.join(' '.join(map(str,f)) for f in faces)
    return f'<mesh name="cover_mesh" vertex="{vertices}" face="{triangles}" smoothnormal="true"/>'

def _manufactured_details():
    """Zero-mass, noncolliding trim tied to the actual chassis body."""
    rows=[]
    def g(name,attributes,color):
        rows.append(f'<geom name="detail_{name}" {attributes} mass="0" contype="0" conaffinity="0" rgba="{color} 1"/>')
    for i in range(32):
        a=i*2*math.pi/32;b=(i+1)*2*math.pi/32
        g(f'seam_{i}',f'type="capsule" fromto="{0.148*math.cos(a)} {0.148*math.sin(a)} 0.047 {0.148*math.cos(b)} {0.148*math.sin(b)} 0.047" size="0.0012"','0.07 0.09 0.09')
    for i,a in enumerate([0.6,2.5,3.8,5.6]):
        x,y=0.115*math.cos(a),0.115*math.sin(a)
        g(f'screw_{i}',f'type="cylinder" pos="{x} {y} 0.054" size="0.0035 0.001"','0.35 0.38 0.39')
        g(f'slot_{i}',f'type="box" pos="{x} {y} 0.0552" size="0.0025 0.0005 0.0002"','0.05 0.06 0.06')
    for i in range(7):
        g(f'vent_{i}',f'type="box" pos="-0.065 {-0.033+i*0.011} 0.054" size="0.025 0.002 0.0006"','0.12 0.15 0.15')
    g('sensor_base','type="cylinder" pos="-0.015 0 0.058" size="0.031 0.006"','0.13 0.17 0.18')
    g('sensor_cap','type="cylinder" pos="-0.015 0 0.067" size="0.027 0.003"','0.32 0.37 0.38')
    return ''.join(rows)


def _room_dressing():
    """Tall enclosing visual walls, with the original collision boundary below."""
    rows=[]
    for name,pos,size in [('north',' 0.05 0.94 1.5','1.28 0.02 1.5'),('south','0.05 -0.94 1.5','1.28 0.02 1.5'),('west','-1.19 0 1.5','0.02 0.94 1.5'),('east','1.29 0 1.5','0.02 0.94 1.5')]:
        rows.append(f'<geom name="room_{name}" type="box" pos="{pos}" size="{size}" material="wall_mat" mass="0" contype="0" conaffinity="0"/>')
    for name,pos,size in [('north','0.05 0.895 0.035','1.2 0.005 0.035'),('south','0.05 -0.895 0.035','1.2 0.005 0.035'),('west','-1.145 0 0.035','0.005 0.9 0.035'),('east','1.245 0 0.035','0.005 0.9 0.035')]:
        rows.append(f'<geom name="skirting_{name}" type="box" pos="{pos}" size="{size}" rgba="0.78 0.77 0.72 1" mass="0" contype="0" conaffinity="0"/>')
    # Panel seams and a wall outlet create consistent real-world scale cues.
    for x in [-0.65,0.05,0.75]:
        rows.append(f'<geom type="box" pos="{x} 0.897 0.85" size="0.0007 0.001 0.61" rgba="0.68 0.66 0.61 1" mass="0" contype="0" conaffinity="0"/>')
    rows.append('<geom type="box" pos="0.65 0.887 0.37" size="0.04 0.008 0.04" rgba="0.89 0.88 0.84 1" mass="0" contype="0" conaffinity="0"/>')
    for x in [0.638,0.662]:
        rows.append(f'<geom type="box" pos="{x} 0.878 0.37" size="0.002 0.001 0.009" rgba="0.2 0.2 0.19 1" mass="0" contype="0" conaffinity="0"/>')
    return ''.join(rows)


def scene_xml(sequence='s01'):
    starts={'s01':(-0.7,0.08,0.0),'s02':(0.82,-0.43,math.pi),'s03':(-0.6,-0.58,math.pi/2)}
    if sequence not in starts: raise ValueError('Unknown initial-state construction')
    x,y,yaw=starts[sequence]
    objects=[]; pairs=[]; detail_meshes=[]
    for i,name in enumerate(BLOCKS):
        ox,oy,angle=LAYOUT[i];parts,floor_mu,brush_mu=_shape_parts(i);mass=0.024+0.002*(i%4);mass_sum=sum(m for _,m in parts)
        c=' '.join(map(str,COLORS[name]));geoms=[]
        for j,(attributes,share) in enumerate(parts):
            g=f'{name}_part{j}'
            geoms.append(f'<geom name="{g}" {attributes} mass="{mass*share/mass_sum}" material="object_mat_{i}" rgba="1 1 1 1" contype="4" conaffinity="15"/>')
            if 'type="box"' in attributes:
                dims=list(map(float,re.search(r'size="([^"]+)"',attributes)[1].split()))
                center=re.search(r'pos="([^"]+)"',attributes)[1]
                bevel=0.0018; verts=[]
                for axis in range(3):
                    for signs in __import__('itertools').product([-1,1],repeat=3):
                        verts.append([signs[k]*(dims[k] if k==axis else dims[k]-bevel) for k in range(3)])
                vertex=' '.join(str(v) for point in verts for v in point)
                detail_meshes.append(f'<mesh name="bevel_{g}" vertex="{vertex}"/>')
                geoms[-1]=geoms[-1].replace('rgba="1 1 1 1"','rgba="1 1 1 0"')
                geoms.append(f'<geom name="visual_{g}" type="mesh" mesh="bevel_{g}" pos="{center}" material="object_mat_{i}" mass="0" contype="0" conaffinity="0"/>')
            for other,mu in [('floor',floor_mu)]+[(f'hair_{s}_{k}',brush_mu) for s in range(STRANDS) for k in range(LINKS)]:
                ground_settings='solref="0.002 1" solimp="0.99 0.999 0.001"' if other=='floor' else ''
                pairs.append(f'<pair geom1="{other}" geom2="{g}" {ground_settings} condim="3" friction="{mu} {mu} 0.001 0.0001 0.0001"/>')
        objects.append(f'<body name="{name}" pos="{ox} {oy} 0.028" quat="{math.cos(angle/2)} 0 0 {math.sin(angle/2)}"><freejoint name="{name}_free"/>{"".join(geoms)}</body>')
    xmin,xmax,ymin,ymax=ARENA_BOUNDS;h,t=WALL_HEIGHT/2,WALL_THICKNESS/2
    walls=''.join(f'<geom name="wall_{n}" type="box" pos="{wx} {wy} {h}" size="{sx} {sy} {h}" contype="1" conaffinity="14" material="wall_mat" priority="1" solref="0.002 1" solimp="0.99 0.999 0.001"/>' for n,wx,wy,sx,sy in [
        ('south',(xmin+xmax)/2,ymin-t,(xmax-xmin)/2+2*t,t),('north',(xmin+xmax)/2,ymax+t,(xmax-xmin)/2+2*t,t),('west',xmin-t,(ymin+ymax)/2,t,(ymax-ymin)/2),('east',xmax+t,(ymin+ymax)/2,t,(ymax-ymin)/2)])
    camera_pos=np.array([0.1,-0.045,0.2]);look=np.array([0.5,-0.18,-0.09])
    z=(camera_pos-look)/np.linalg.norm(camera_pos-look);cx=np.cross([0,0,1],z);cx/=np.linalg.norm(cx);cy=np.cross(z,cx)
    axes=' '.join(map(str,np.r_[cx,cy]))
    meshes=_prism('triangle',[(-0.05,-0.035),(0.05,-0.035),(-0.02,0.05)])+_prism('irregular',[(-0.05,-0.02),(-0.02,-0.045),(0.044,-0.03),(0.055,0.015),(0.005,0.044),(-0.04,0.027)])
    return f'''<mujoco model="D10.2 flexible bristle bundles and compound debris">
    <compiler angle="radian"/>
    <option timestep="{DT}" integrator="implicitfast" solver="Newton" cone="elliptic" iterations="60" tolerance="1e-09" gravity="0 0 -9.81"/>
    <size njmax="6000" nconmax="1500"/>
    <visual><global offwidth="{WIDTH}" offheight="{HEIGHT}"/><quality shadowsize="2048"/><headlight ambient="0.48 0.48 0.47" diffuse="0.22 0.22 0.21" specular="0.05 0.05 0.05"/><map znear="0.01"/></visual>
    <default><joint armature="1e-06"/><geom contype="8" conaffinity="5" solref="0.006 1" solimp="0.95 0.99 0.001" friction="0.5 0.002 0.0001" condim="3"/></default>
    <asset>{meshes}{''.join(detail_meshes)}{_shell_mesh()}{''.join(f'<material name="object_mat_{i}" texture="{("floor_tex" if i in [0,3,4,8,9] else "wall_tex")}" texuniform="true" texrepeat="{8 if i in [0,3,4,8,9] else 16} {8 if i in [0,3,4,8,9] else 16}" rgba="{col} 1" specular="0.12" shininess="0.15"/>' for i,col in enumerate(['0.8 0.69 0.5','0.38 0.42 0.37','0.26 0.29 0.32','0.72 0.62 0.45','0.85 0.76 0.59','0.36 0.31 0.25','0.73 0.57 0.44','0.3 0.32 0.29','0.65 0.51 0.34','0.76 0.69 0.55']))}<texture name="studio_sky" type="skybox" builtin="gradient" rgb1="0.27 0.32 0.36" rgb2="0.65 0.69 0.7" width="512" height="512"/><material name="debris_finish" specular="0.25" shininess="0.18"/><material name="shell_finish" specular="0.4" shininess="0.35"/><material name="rubber_finish" specular="0.08" shininess="0.05"/><texture name="floor_tex" type="2d" file="laminate_floor_03.png"/><texture name="wall_tex" type="2d" file="white_plaster_02.png"/><material name="wall_mat" rgba="0.88 0.86 0.81 1" specular="0.05"/><material name="floor_mat" texture="floor_tex" texuniform="true" texrepeat="2 2" reflectance="0"/></asset>
    <worldbody><light name="wall_fill" directional="true" pos="0 0 1" dir="0 1 -0.2" diffuse="0.4 0.4 0.4" castshadow="false"/><light name="wall_fill_reverse" directional="true" pos="0 0 1" dir="0 -1 -0.2" diffuse="0.4 0.4 0.4" castshadow="false"/><light name="key" pos="-0.8 -0.6 3" dir="0.2 0.1 -1" diffuse="0.72 0.69 0.62" specular="0.22 0.22 0.2" castshadow="true"/><light name="fill" pos="1.5 1 2.5" dir="-0.3 -0.2 -1" diffuse="0.28 0.31 0.34" specular="0.08 0.08 0.08" castshadow="false"/>
    {_room_dressing()}
    <geom name="floor" type="plane" size="2 1.5 0.1" contype="1" conaffinity="14" friction="0.001 1e-05 1e-05" material="floor_mat"/>
    <camera name="overhead" pos="0.05 0 2.9" xyaxes="1 0 0 0 1 0" fovy="52"/>
    <camera name="oblique" pos="1.8 -2.4 2.3" xyaxes="0.8 0.6 0 -0.36 0.48 0.8" fovy="52"/>
    {walls}
    <body name="chassis" pos="{x} {y} 0.12" quat="{math.cos(yaw/2)} 0 0 {math.sin(yaw/2)}"><freejoint name="chassis_free"/>
      <camera name="ego" pos="0.1 -0.045 0.2" xyaxes="{axes}" fovy="95"/>
      <geom name="chassis_shell" material="shell_finish" type="cylinder" size="0.16 0.045" mass="2.8" rgba="0.18 0.19 0.2 1"/>
      <geom name="lid" material="shell_finish" type="cylinder" pos="0 0 0.048" size="0.14 0.005" mass="0" contype="0" conaffinity="0" rgba="0.83 0.85 0.83 1"/>
      <geom name="sculpted_cover" type="mesh" mesh="cover_mesh" material="shell_finish" rgba="0.72 0.73 0.71 1" mass="0" contype="0" conaffinity="0"/>
      {_manufactured_details()}
      <geom name="heading_mark" type="box" pos="0.07 0 0.055" size="0.04 0.012 0.003" mass="0" contype="0" conaffinity="0" rgba="0.1 0.45 0.35 1"/>
      <body name="left_wheel" pos="0 0.145 -0.055"><joint name="left_wheel" axis="0 1 0" damping="0.003"/><geom name="left_tire" material="rubber_finish" type="cylinder" quat="0.70710678 0.70710678 0 0" size="0.065 0.014" mass="0.12" friction="1.3 0.003 0.0001" rgba="0.09 0.09 0.09 1"/></body>
      <body name="right_wheel" pos="0 -0.145 -0.055"><joint name="right_wheel" axis="0 1 0" damping="0.003"/><geom name="right_tire" material="rubber_finish" type="cylinder" quat="0.70710678 0.70710678 0 0" size="0.065 0.014" mass="0.12" friction="1.3 0.003 0.0001" rgba="0.09 0.09 0.09 1"/></body>
      <geom name="caster_front" type="sphere" pos="0.12 0 -0.105" size="0.015" mass="0.02" friction="0.002 1e-05 1e-05"/>
      <geom name="caster_rear" type="sphere" pos="-0.12 0 -0.105" size="0.015" mass="0.02" friction="0.002 1e-05 1e-05"/>
      <geom name="brush_mount" type="capsule" fromto="0.1 -0.09 -0.005 0.25 -0.2 -0.092" size="0.012" mass="0.03" contype="0" conaffinity="0" rgba="0.22 0.23 0.24 1"/>
      <body name="brush" pos="0.25 -0.2 {BRUSH_MOUNT_Z}"><joint name="brush_spin" axis="0 0 1" damping="0.0008"/>
      <inertial pos="0 0 0" mass="0.12" diaginertia="0.00045 0.00045 0.00045"/>
      <geom name="hub" type="cylinder" size="0.035 0.008" mass="0" rgba="0.24 0.29 0.27 1"/>
      <geom name="hub_cap" type="cylinder" pos="0 0 0.009" size="0.021 0.001" mass="0" contype="0" conaffinity="0" rgba="0.46 0.49 0.49 1"/>
      {_bristles()}</body>
    </body>{''.join(objects)}
    </worldbody><contact>{''.join(pairs)}<exclude body1="left_wheel" body2="chassis"/><exclude body1="right_wheel" body2="chassis"/></contact>
    <actuator><motor name="left" joint="left_wheel"/><motor name="right" joint="right_wheel"/><motor name="brush" joint="brush_spin"/></actuator></mujoco>'''


def controls(sequence):
    """Finite wheel torques realize forward, reverse, left and right turns.

    Targets are continuous piecewise-linear speed ramps. Differential drive has
    no lateral-translation actuator: sideways world motion follows a turn.
    """
    if sequence not in SEQUENCES: raise ValueError('Unknown sequence')
    keyframes={
      's01':[(0,0,0),(0.5,0,0),(0.8,3.5,3.5),(2.6,3.5,3.5),(2.9,-1.5,4),(4.0,-1.5,4),(4.3,3,3),(5.5,3,3),(5.8,-3,-3),(6.5,-3,-3),(6.8,4,-1.5),(7.8,4,-1.5),(8.1,3,3),(9.1,3,3),(9.5,0,0),(9.98,0,0)],
      's02':[(0,0,0),(0.5,0,0),(0.8,3.2,3.2),(2.5,3.2,3.2),(2.8,4,-1.5),(4.1,4,-1.5),(4.4,3.4,3.4),(5.4,3.4,3.4),(5.7,-2.8,-2.8),(6.5,-2.8,-2.8),(6.8,-1.5,4),(7.7,-1.5,4),(8,3,3),(9.1,3,3),(9.5,0,0),(9.98,0,0)],
      's03':[(0,0,0),(0.5,0,0),(0.8,3.2,3.2),(2.3,3.2,3.2),(2.6,4,-1.5),(3.7,4,-1.5),(4.0,3.4,3.4),(5.1,3.4,3.4),(5.4,-3,-3),(6.2,-3,-3),(6.5,-1.5,4),(7.8,-1.5,4),(8.1,3,3),(9,3,3),(9.5,0,0),(9.98,0,0)]}
    k=np.asarray(keyframes[sequence]);t=np.arange(FRAME_COUNT-1)*CONTROL_DT
    u=np.zeros((len(t),3));u[:,0]=np.interp(t,k[:,0],k[:,1]);u[:,1]=np.interp(t,k[:,0],k[:,2])
    omega={'s01':11.0,'s02':13.0,'s03':9.0}[sequence]
    u[:,2]=omega*np.clip(t/0.7,0,1)
    # A disclosed speed change separates elastic settling from one steady load.
    if sequence=='s03':u[:,2]*=np.interp(t,[0,4.7,5.0,5.7,6,9.98],[1,1,0.55,0.55,1,1])
    return t,u
