"""Candidate recovery devices with shared geometry and physical fixture definitions."""
import json,math
from pathlib import Path
import xml.etree.ElementTree as ET
from .fetch_probe import make_scene

# Local x is approach depth; local y is width along the line of handles.
DEVICES={
 'blocker':dict(body_xy=(.7,.7),mass=5.,handles_y=(0.,),color='.55 .4 .65 1'),
 'compact':dict(body_xy=(.6,.6),mass=5.,handles_y=(0.,),color='.25 .65 .4 1'),
 'long':dict(body_xy=(.5,2.4),mass=10.,handles_y=(-.75,.75),color='.8 .45 .15 1'),
 'wide':dict(body_xy=(1.2,1.4),mass=10.,handles_y=(-.6,.6),color='.3 .5 .8 1'),
}


def envelope(name):
    x,y=DEVICES[name]['body_xy']
    # Handle protrudes 0.1 m beyond front face, plus its 0.015 m half thickness.
    # Return long-side-first dimensions of an enclosing rectangle, centred on its own bbox.
    return sorted((x+.115,y),reverse=True)


def make_device_scene(source:Path,out:Path,name:str,timestep=.001,spec_override=None):
    spec={**DEVICES[name],**(spec_override or {})};x,y=spec['body_xy'];mass=spec['mass'];ys=spec['handles_y']
    path=make_scene(source,out,cart=False,robots=len(ys),timestep=timestep)
    root=ET.parse(path).getroot();world=root.find('worldbody');hx=-x/2-.1;center=.92-hx
    for i,ry in enumerate(ys):world.find(f"body[@name='r{i}/base_link']").set('pos',f'0 {ry} .005')
    body=ET.SubElement(world,'body',name='r0/cart',pos=f'{center} 0 0')
    z=.6;inertia=[mass*(y*y+z*z)/12,mass*(x*x+z*z)/12,mass*(x*x+y*y)/12]
    ET.SubElement(body,'inertial',pos='0 0 .30',mass=str(mass),diaginertia=' '.join(map(str,inertia)))
    for n,t,axis in [('cart_x','slide','1 0 0'),('cart_y','slide','0 1 0'),('cart_yaw','hinge','0 0 1')]:
        attrs={}
        if spec.get('dry_floor'):
            limit=.12*mass*9.81*(math.hypot(x/2,y/2) if n=='cart_yaw' else 1.)
            attrs=dict(frictionloss=str(limit),solreffriction='.002 1',solimpfriction='.999 .999 .001')
        ET.SubElement(body,'joint',name='r0/'+n,type=t,axis=axis,**attrs)
    attrs=dict(contype='2',conaffinity='3',rgba=spec['color'])
    ET.SubElement(body,'geom',name='device_box',type='box',pos='0 0 .30',size=f'{x/2} {y/2} .30',**attrs)
    # Hardware v7: direct-mounted horizontal bent handles for every case.
    from .case_handles import add_handle
    for i,ry in enumerate(ys):add_handle(body,i,x/2,ry,.40)
    handle_frames=None
    if spec.get('retaining_handles'):
        from .retaining_handles import install
        handle_frames=install(body,spec['body_xy'])
    ET.indent(root);ET.ElementTree(root).write(path)
    adaptation=json.loads((out/'adaptation.json').read_text());adaptation.update(device=name,device_spec=spec,cart=f'{mass} kg planar candidate; bbox inertia estimate, handles included in contact geometry but mass distribution uncalibrated',envelope_xy=envelope(name),kind='isolated grasp/translation fixture; not a route or complete scene')
    if spec.get('dry_floor'):
        adaptation['floor_resistance']='Solver dry friction, independent world x/y/yaw constraints, equal sticking/sliding bounds; equivalent corner supports, not isotropic surface contact. Coefficient 0.12; yaw radius is footprint half-diagonal.'
    if handle_frames is not None:
        adaptation['handle_frames']=handle_frames
        adaptation['envelope_xy']=sorted((x+.224,y+.224),reverse=True)
        adaptation['handles']='Six rigid extended side bail handles across four faces; overhead fingers close across local x. Ordinary contact and jaw opening only; no attachment constraint.'
    (out/'adaptation.json').write_text(json.dumps(adaptation,indent=2)+'\n');return path
