"""Procedural forged-profile hook, shared by MuJoCo convex pieces and Blender.

Original geometry, not a manufacturer's rated component. The powered transverse
keeper deliberately retains the task's gate slide; it is not a spring latch.
"""
import math

# x,z, in-plane radius, half thickness. Continuous forged back/bowl/tapered tip.
PROFILE=[(0.,.53,.072,.080),(-.115,.415,.080,.088),(-.205,.285,.070,.090),
         (-.208,.125,.068,.090),(-.130,.012,.065,.090),(.005,-.010,.060,.090),
         (.135,.025,.050,.075),(.218,.105,.032,.052),(.230,.160,.012,.027)]
SIDES=16
SUBDIVISIONS=5

def sections():
    values=[]
    for i in range(len(PROFILE)-1):
        a=PROFILE[max(0,i-1)];b=PROFILE[i];c=PROFILE[i+1];d=PROFILE[min(len(PROFILE)-1,i+2)]
        for j in range(SUBDIVISIONS):
            t=j/SUBDIVISIONS
            values.append(tuple(.5*((2*b[k])+(-a[k]+c[k])*t+(2*a[k]-5*b[k]+4*c[k]-d[k])*t*t+(-a[k]+3*b[k]-3*c[k]+d[k])*t*t*t) for k in range(4)))
    values.append(PROFILE[-1]);rings=[]
    for i,(x,z,r,w) in enumerate(values):
        before=values[max(0,i-1)];after=values[min(len(values)-1,i+1)];dx=after[0]-before[0];dz=after[1]-before[1];norm=math.hypot(dx,dz)
        nx,nz=-dz/norm,dx/norm
        rings.append([(x+nx*r*math.cos(j*2*math.pi/SIDES),w*math.sin(j*2*math.pi/SIDES),z+nz*r*math.cos(j*2*math.pi/SIDES)) for j in range(SIDES)])
    return rings

def surface():
    rings=sections();verts=[v for ring in rings for v in ring];faces=[]
    for i in range(len(rings)-1):
        for j in range(SIDES):faces.append((i*SIDES+j,i*SIDES+(j+1)%SIDES,(i+1)*SIDES+(j+1)%SIDES,(i+1)*SIDES+j))
    faces.extend([tuple(range(SIDES-1,-1,-1)),tuple((len(rings)-1)*SIDES+j for j in range(SIDES))]);return verts,faces

def replace_hook(root):
    """Replace the block-built load-bearing hook; leave the powered gate joint."""
    import xml.etree.ElementTree as ET
    body=root.find(".//body[@name='hook']")
    for geom in list(body.findall('geom')):body.remove(geom)
    asset=root.find('asset')
    if asset is None:asset=ET.SubElement(root,'asset')
    rings=sections()
    for i in range(len(rings)-1):
        name='forged_hook_%02d'%i
        vertices=rings[i]+rings[i+1]
        ET.SubElement(asset,'mesh',name=name,vertex=' '.join('%.9f'%v for xyz in vertices for v in xyz))
        ET.SubElement(body,'geom',name='hook_forging_%02d'%i,type='mesh',mesh=name,mass=str(18/(len(rings)-1)),rgba='.78 .22 .035 1')
    # A real cylinder connects the forged shank into the swivel bearing.
    ET.SubElement(body,'geom',name='hook_swivel_shank',type='cylinder',pos='0 0 .555',size='.055 .055',mass='0',rgba='.35 .38 .40 1')

    ET.SubElement(body,'geom',name='hook_lock_bridge',type='capsule',fromto='0 0 .49 .22 0 .40',size='.035',mass='0',rgba='.35 .38 .40 1')
    ET.SubElement(body,'geom',name='hook_lock_rail',type='capsule',fromto='.22 -.09 .40 .22 .54 .40',size='.018',mass='0',rgba='.55 .58 .60 1')
    gate=body.find("body[@name='gate']")
    keeper=gate.find("geom[@name='hook_gate']")
    keeper.set('type','ellipsoid');keeper.set('pos','0 0 .05');keeper.set('size','.018 .055 .15');keeper.set('rgba','.55 .58 .60 1')
    ET.SubElement(gate,'geom',name='hook_keeper_bushing',type='cylinder',pos='0 0 .20',size='.033 .075',quat='.70710678 .70710678 0 0',mass='0',rgba='.35 .38 .40 1')
