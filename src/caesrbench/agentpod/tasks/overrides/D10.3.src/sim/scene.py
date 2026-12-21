"""Simple, shared geometric scene. All nearby visuals are real raycastable geometry."""
import numpy as np


def geometry():
    g=[]
    def add(name,kind,pos,size,color):
        g.append(dict(name=name,type=kind,pos=list(pos),size=list(size),rgba=[*color,1]))
    box=lambda n,p,s,c:add(n,'box',p,s,c)
    box('ground',(0,0,-0.12),(120,120,0.12),(0.26,0.31,0.22))
    box('yard',(0,0,0.005),(9,6,0.005),(0.4,0.41,0.38))
    # A single connected yard with useful foreground, middle and distant structure.
    box('warehouse',(7,5,2.4),(4,1,2.4),(0.53,0.49,0.39))
    for i,x in enumerate(np.arange(3.5,11,0.8)):
        box(f'window_{i}',(x,3.98,2.6),(0.25,0.035,0.48),(0.13,0.23,0.28))
        box(f'window_sill_{i}',(x,3.92,2.08),(0.32,0.1,0.035),(0.68,0.66,0.59))
    for i,x in enumerate([4,7,10]):
        box(f'door_{i}',(x,3.94,0.95),(0.55,0.045,0.95),(0.27+0.06*i,0.29,0.28))
        for j in range(6):box(f'door_seam_{i}_{j}',(x,3.88,0.2+j*0.27),(0.54,0.015,0.015),(0.43,0.44,0.4))
    box('container',(9,-3,1.3),(1.1,2.2,1.3),(0.28,0.38,0.4))
    for i,y in enumerate(np.arange(-5,-0.9,0.24)):
        box(f'container_rib_{i}',(7.86,y,1.3),(0.035,0.035,1.28),(0.32,0.42,0.43))
    box('canopy',(1,6,3.8),(2.8,1.6,0.1),(0.35,0.37,0.36))
    for i,(x,y) in enumerate([(-1.6,4.5),(3.6,4.5),(-1.6,7.4),(3.6,7.4)]):
        box(f'column_{i}',(x,y,1.9),(0.11,0.11,1.9),(0.22,0.25,0.25))
    for i,(x,y) in enumerate([(5,3),(5.8,3),(-2.8,4.3),(7,-0.2)]):
        box(f'crate_{i}',(x,y,0.42),(0.38,0.36,0.42),(0.43+0.035*i,0.33,0.21))
        box(f'crate_band_{i}',(x-0.39,y,0.42),(0.012,0.05,0.42),(0.2,0.22,0.21))
    # Static stylized vegetation. No wind telemetry from leaf animation.
    for i,(x,y,h) in enumerate([(-6,4,3.8),(-4,-5,3.2),(4,-7,4),(12,1,4.2),(-7,-1,4),(0,9,4.3),(11,8,4.5)]):
        add(f'trunk_{i}','cylinder',(x,y,h/2),(0.16,h/2),(0.27,0.19,0.12))
        add(f'crown_{i}','ellipsoid',(x,y,h),(0.9,1,1.15),(0.15+0.015*i,0.3,0.12))
    rng=np.random.default_rng(712)
    for i in range(32):
        x,y=rng.uniform([-12,-11],[14,12])
        if -8<x<11 and -6<y<8:continue
        add(f'rock_{i}','ellipsoid',(x,y,0.2),tuple(rng.uniform(0.15,0.6,3)),(0.37,0.36,0.32))
    # Ground surface joints and ordinary irregular wear: not identity-coded markers.
    for i,x in enumerate(range(-8,10,2)):box(f'joint_x_{i}',(x,0,0.012),(0.012,5.9,0.002),(0.25,0.27,0.25))
    for i,y in enumerate(range(-5,6,2)):box(f'joint_y_{i}',(0,y,0.012),(8.9,0.012,0.002),(0.25,0.27,0.25))
    for i in range(220):
        x,y=rng.uniform([-8.8,-5.8],[8.8,5.8]);v=rng.uniform(0.25,0.48)
        box(f'wear_{i}',(x,y,0.016),(*rng.uniform(0.025,0.12,2),0.001),(v,v*0.98,v*0.92))
    for i,x in enumerate(range(-12,15,3)):
        add(f'hill_{i}','ellipsoid',(x,20,-0.5),(3,3,2+i%3),(0.22,0.32,0.23))
    # Only physical solids collide. Surface marks and small decorative overlays
    # stay visible/raycastable but cannot become fake steps on the ground.
    decorative=('joint_', 'wear_', 'window_', 'door_', 'container_rib_', 'crate_band_', 'hill_')
    for item in g:
        solid=not item['name'].startswith(decorative)
        item['contype']=1 if solid else 0
        item['conaffinity']=1 if solid else 0
    return g
