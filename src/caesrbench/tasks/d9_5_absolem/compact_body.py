"""D9.5 custom enclosed upper body: shared visual/contact geometry in metres.

The SC1 undercarriage is retained. This is an engineered benchmark variant,
not a manufacturer's CAD or identified hardware inertia. Internal component
budgets retain total source mass while moving equipment into the enclosure.
"""
import math
import numpy as np

REVISION = 'compact-inspection-20261030'
# Convex X/Z outlines extruded across Y. The hull underside preserves clearance.
PROFILES = {
    'hull': ([(-.372,.050),(.150,.050),(.185,.083),(.185,.160),(.125,.225),(-.315,.225),(-.372,.180)], .128),
    'front_pedestal': ([(-.015,.225),(.115,.225),(.115,.401),(.070,.435),(.025,.401)], .037),
    'rear_pedestal': ([(-.350,.225),(-.255,.225),(-.270,.315),(-.300,.337),(-.335,.315)], .034),
}
CAMERAS = {'front':((.14,0,.43),1), 'rear':((-.32,0,.32),-1)}

def prism(outline, half_width):
    n=len(outline)
    vertices=[(x,y,z) for y in (-half_width,half_width) for x,z in outline]
    faces=[tuple(range(n)),tuple(range(2*n-1,n-1,-1))]+[(i,i+n,(i+1)%n+n,(i+1)%n) for i in range(n)]
    return vertices,faces

def camera_frame(name):
    position,sign=CAMERAS[name]
    forward=np.array([sign*math.cos(math.radians(20)),0,-math.sin(math.radians(20))])
    up=np.array([sign*math.sin(math.radians(20)),0,math.cos(math.radians(20))])
    lateral=np.cross(up,forward)
    rotation=np.column_stack((forward,lateral,up))
    return np.array(position),forward,rotation

# (component, mass kg, centre xyz m, representative full box dimensions m)
# Total 23.5783 kg = old base fixed lump 22.4783 + removed laser 1.1.
MASS_COMPONENTS = (
    ('housing_and_drive_mounts',8.0,(-.080,0,.125),(.52,.24,.14)),
    ('battery_pack',10.0,(-.150,0,.110),(.28,.18,.08)),
    ('internal_electronics_and_ballast',4.4,(.025,0,.170),(.17,.20,.08)),
    ('front_camera_support',.75,(.065,0,.325),(.10,.08,.20)),
    ('rear_camera_support',.4283,(-.295,0,.275),(.08,.07,.11)),
)

def mass_properties():
    mass=sum(p[1] for p in MASS_COMPONENTS)
    com=sum((m*np.array(c) for _,m,c,_ in MASS_COMPONENTS),np.zeros(3))/mass
    inertia=np.zeros((3,3))
    for _,m,c,size in MASS_COMPONENTS:
        x,y,z=size;d=np.array(c)-com
        inertia+=np.diag([m*(y*y+z*z)/12,m*(x*x+z*z)/12,m*(x*x+y*y)/12])
        inertia+=m*(np.dot(d,d)*np.eye(3)-np.outer(d,d))
    return mass,com,inertia
