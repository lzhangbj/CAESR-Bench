"""Integrated recovery candidate: handling clearance and a remote staging alcove."""
import math
from . import full_scene

def configuration():
    doors=list(full_scene.DOORS)
    doors=[(axis,c,lo,hi,mid,3.2 if (axis,c,lo)==('x',10,5) else width) for axis,c,lo,hi,mid,width in doors]
    doors=[(axis,5.6 if (axis,c,lo)==('y',5,10) else c,lo,hi,mid,width) for axis,c,lo,hi,mid,width in doors]
    objects=list(full_scene.OBJECTS)
    objects=[('T2','long',8.6,3.0,0.) if o[0]=='T2' else ('T1','compact',9.0,1.2,math.pi) if o[0]=='T1' else ('T3','wide',12.8,8.8,math.pi/2) if o[0]=='T3' else ('B3','wide',12.5,12.0,math.pi/2) if o[0]=='B3' else ('B1','blocker',7.5,12.5,math.pi/2) if o[0]=='B1' else ('B4','blocker',3.7,4.2,0) if o[0]=='B4' else o for o in objects]
    shelves=list(full_scene.SHELVES)
    replacements={3:(.4,11.3,.25,.5),6:(14.75,14.6,.15,.2),7:(10.6,14.6,.35,.2),8:(14.7,9.2,.15,.6),9:(6.1,8.5,.55,.9),10:(5.6,5.6,.3,.3),11:(5.6,4.4,.3,.35),12:(5.5,.7,.25,.3)}
    shelves=[replacements.get(i,v) for i,v in enumerate(shelves)]
    outer=[(-.1,7.5,.1,7.7),(15.1,6.9,.1,8.3),(5,-.1,5,.1),(10,-.7,.1,.7),(12.5,-1.3,2.5,.1),(3.2,15.1,3.2,.1),(11.8,15.1,3.2,.1),(6.4,16.1,.1,1),(8.6,16.1,.1,1),(7.5,17.1,1.2,.1)]
    goals=[('T1',12.8,.5,3.6,2.),('T2',12.8,2.5,3.6,1.8),('T3',12.8,4.5,3.6,2.)]
    return dict(revision='compact-recovery-20261101',loading_bounds=[10.1,-1.2,15.,5.5],starts=[(7.4,1.8,0.),(12.8,10.5,-math.pi/2)],enhanced_signage=True,device_overrides={'T2':dict(mass=220.,dry_floor=True,retaining_handles=True)},timestep=.0005,goals=goals,doors=doors,objects=objects,shelves=shelves,outer_walls=outer,north_alcove=True,staging=[('S1',7.5,16,1.4,1.4),('S2',8.7,8.7,1.6,1.6)],tours=[])

def build(source,out):
    import xml.etree.ElementTree as ET
    path,metadata=full_scene.build(source,out,configuration())
    tree=ET.parse(path)
    for camera in tree.getroot().iter('camera'):
        camera.set('name',camera.get('name').replace('/','_'))
        if camera.get('name').endswith('wrist_rgb'):
            camera.set('pos','0 -.14 .18');camera.attrib.pop('xyaxes',None);camera.set('quat','0.9426974255172325 0.32603114997460786 -0.023170320428679975 -0.06699544328272652')
    ET.indent(tree);tree.write(path)
    return path,metadata
