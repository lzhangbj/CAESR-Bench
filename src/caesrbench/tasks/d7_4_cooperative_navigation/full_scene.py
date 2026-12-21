"""Maintainer nine-zone recovery graybox. Candidate layout, not a qualified task."""
import copy,json,math
from pathlib import Path
import xml.etree.ElementTree as ET
from .fetch_probe import make_scene
from .recovery_devices import make_device_scene,DEVICES

TRAVEL=dict(shoulder_pan_joint=0,shoulder_lift_joint=1.45,upperarm_roll_joint=0,elbow_flex_joint=-2.15,forearm_roll_joint=0,wrist_flex_joint=2.,wrist_roll_joint=0)
ROOMS=[('A','Start / west loop',0,0),('S','South transport',1,0),('D','Loading',2,0),('C','Compact store',0,1),('J','Junction',1,1),('B','East start / bypass',2,1),('L','Long store',0,2),('N','Turning / staging',1,2),('W','Wide store',2,2)]
# Axis, fixed coordinate, interval start/end, opening centre, clear width.
DOORS=[('x',5,0,5,2.5,2.4),('x',5,5,10,7.5,.95),('x',5,10,15,12.5,3.2),('x',10,0,5,2.5,3.2),('x',10,5,10,7.5,2.4),('x',10,10,15,12.5,1.05),('y',5,0,5,1.4,1.05),('y',5,5,10,7.5,3.2),('y',5,10,15,12.5,3.2),('y',10,0,5,3.6,2.4),('y',10,5,10,7.5,3.2),('y',10,10,15,12.5,3.2)]
OBJECTS=[('T1','compact',1.4,7.5,0),('T2','long',2.5,13,math.pi/2),('T3','wide',12.5,13,math.pi/2),('B1','blocker',8.1,12.5,0),('B2','blocker',5,7.5,0),('B3','wide',12.5,10.1,math.pi/2),('B4','blocker',3.7,3.5,0),('B5','blocker',8.7,8.7,math.pi/2)]
SHELVES=[(.4,6.05,.3,.6),(.9,9.1,.7,.45),(3.9,8.1,.55,.55),(.55,11.5,.3,.85),(4.1,14.6,.55,.2),(6,14.6,.7,.2),(14.4,13,.35,1.25),(11,14.45,.7,.3),(14.3,6.5,.45,1),(6.1,8.5,.35,.9),(8.9,6.1,.7,.35),(6.1,3.8,.3,.75),(8.8,1,.65,.35),(1,1,.65,.35),(.4,3.9,.25,.65)]
STAGING=[('S1',6.2,10.9,1.2,1.2),('S2',8.7,8.7,1.2,1.2)]
GOALS=[('T1',13,1,2.8,1.4),('T2',13,2.6,2.8,1.4),('T3',13,4.2,2.8,1.4)]
STARTS=[(2.5,2.5,math.pi/2),(12.5,7.5,math.pi/2)]
TOURS=[[(2.5,2.5),(1.4,2.5),(1.4,5.8),(2.5,5.8),(2.5,7.5),(2.5,9.3),(3.6,9.3),(3.6,11.2),(4.3,11.2),(4.3,12.5),(6.5,12.5),(6.5,13.7),(8.8,13.7)],[(12.5,7.5),(12.5,8.2),(13.65,8.2),(13.65,11.2),(12.5,11.2),(13.65,11.2),(13.65,8.2),(12.5,8.2),(12.5,7.5),(11.2,7.5),(7.5,7.5),(7.5,2.5),(10.9,2.5),(10.9,1.1),(13,1.1)]]


def build(source:Path,out:Path,configuration=None):
    config=configuration or {}
    rooms=config.get("rooms",ROOMS);doors=config.get("doors",DOORS);objects=config.get("objects",OBJECTS);shelves=config.get("shelves",SHELVES)
    staging=config.get("staging",STAGING);goals=config.get("goals",GOALS);starts=config.get("starts",STARTS);tours=config.get("tours",TOURS)
    out.mkdir(parents=True,exist_ok=True)
    path=make_scene(source,out,cart=False,robots=2,timestep=config.get("timestep",.001))
    root=ET.parse(path).getroot();root.set('model','d74_full_recovery_graybox');world=root.find('worldbody');assets=root.find('asset')
    world.find("geom[@name='floor']").set('size','20 20 .1')
    ET.SubElement(world,'geom',name='ceiling',type='box',pos='7.5 7.5 3.05',size='7.5 7.5 .05',rgba='.55 .59 .62 1',contype='2',conaffinity='3',group='5')
    root.find('visual/headlight').set('ambient','.65 .65 .65')
    root.find('visual/headlight').set('diffuse','.7 .7 .7')
    walls=[]
    def box(name,x,y,hx,hy,height=2.7,color='.58 .63 .66 1',collision=True,z=None):
        ET.SubElement(world,'geom',name=name,type='box',pos=f'{x} {y} {height/2 if z is None else z}',size=f'{hx} {hy} {height/2}',rgba=color,contype='2' if collision else '0',conaffinity='3' if collision else '0')
        if collision:walls.append(dict(name=name,x=x,y=y,hx=hx,hy=hy,height=height))
    outer=config.get("outer_walls",[(-.1,7.5,.1,7.7),(15.1,7.5,.1,7.7),(7.5,-.1,7.5,.1),(7.5,15.1,7.5,.1)])
    for i,(x,y,hx,hy) in enumerate(outer):box(f'wall_outer_{i}',x,y,hx,hy)
    for i,(axis,c,lo,hi,mid,width) in enumerate(doors):
        for j,(a,b) in enumerate([(lo,mid-width/2),(mid+width/2,hi)]):
            if axis=='x':box(f'wall_partition_{i}_{j}',c,(a+b)/2,.1,(b-a)/2)
            else:box(f'wall_partition_{i}_{j}',(a+b)/2,c,(b-a)/2,.1)
    for i,(x,y,hx,hy) in enumerate(shelves):box(f'shelf_{i}',x,y,hx,hy,1.7,'.29 .34 .38 1')
    colors=['.40 .52 .57 1','.47 .52 .52 1','.49 .54 .42 1','.43 .56 .47 1','.49 .50 .55 1','.45 .50 .61 1','.59 .48 .37 1','.48 .54 .55 1','.42 .51 .64 1']
    # Floor zoning is visual only; boundaries are not guides or constraints.
    for (name,label,c,r),color in zip(rooms,colors):
        box('floor_zone_'+name,c*5+2.5,r*5+2.5,2.4,2.4,.002,color,False,z=.002)
        ET.SubElement(world,'light',name='light_'+name,pos=f'{c*5+2.5} {r*5+2.5} 2.95',dir='0 0 -1',diffuse='.4 .4 .4',castshadow='false')
    for i,(x,y,heading) in enumerate(starts):world.find(f"body[@name='r{i}/base_link']").set('pos',f'{x} {y} .005')
    for ident,kind,x,y,angle in objects:
        temp=out/'definitions'/ident;temp.mkdir(parents=True,exist_ok=True)
        device=make_device_scene(source,temp,kind,spec_override=config.get('device_overrides',{}).get(ident))
        body=copy.deepcopy(ET.parse(device).getroot().find("worldbody/body[@name='r0/cart']"))
        for element in body.iter():
            if 'name' in element.attrib:element.set('name',ident+'/'+element.get('name').removeprefix('r0/'))
        body.set('pos',f'{x} {y} 0')
        if ident.startswith('B'):
            for geom in body.findall('geom'):geom.set('rgba','.52 .44 .57 1')
        world.append(body)
    def rectangle_mark(name,x,y,w,h,color):
        for i,(dx,dy,hx,hy) in enumerate([(0,-h/2,w/2,.025),(0,h/2,w/2,.025),(-w/2,0,.025,h/2),(w/2,0,.025,h/2)]):box(name+str(i),x+dx,y+dy,hx,hy,.004,color,False,z=.006)
    for name,x,y,w,h in staging:rectangle_mark(name,x,y,w,h,'.9 .75 .2 1')
    for name,x,y,w,h in goals:rectangle_mark('goal_'+name,x,y,w+.05,h+.05,DEVICES[dict((v[0],v[1]) for v in objects)[name]]['color'])
    loading=config.get('loading_bounds',[10.1,0,15.,4.9])
    if config.get('enhanced_signage'):
        x0,y0,x1,y1=loading
        rectangle_mark('loading_boundary_', (x0+x1)/2,(y0+y1)/2,x1-x0+.05,y1-y0+.05,'.98 .95 .8 1')
        box('loading_extension_floor',12.5,-.6,2.5,.6,.002,'.49 .54 .42 1',False,z=.002)
        box('loading_extension_ceiling',12.5,-.6,2.5,.6,.1,'.55 .59 .62 1',True,z=3.05)
    # Pixel labels are generated from text, not external artwork.
    from PIL import Image,ImageDraw,ImageFont
    font_path=Path(__file__).with_name('assets')/'DejaVuSans-Bold.ttf'
    font=ImageFont.truetype(str(font_path) if font_path.is_file() else '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',90)
    def label(name,text,x,y,w=.8,h=.35,z=.012,parent=world):
        folder=out/'labels';folder.mkdir(exist_ok=True);im=Image.new('RGB',(512,256),(225,229,221));dr=ImageDraw.Draw(im);dr.text((256,128),text,font=font,anchor='mm',fill=(25,35,40));im.save(folder/(name+'.png'))
        ET.SubElement(assets,'texture',name='tex_'+name,type='2d',file=str((folder/(name+'.png')).resolve()))
        ET.SubElement(assets,'material',name='mat_'+name,texture='tex_'+name,texuniform='false')
        ET.SubElement(parent,'geom',name='label_'+name,type='box',pos=f'{x} {y} {z}',size=f'{w/2} {h/2} .002',material='mat_'+name,contype='0',conaffinity='0')
    for name,title,c,r in rooms:label('room_'+name,name,c*5+3.6,r*5+2.0)
    for name,x,y,w,h in staging:label('stage_'+name,name,x,y,.65,.3)
    for name,x,y,w,h in goals:label('goal_'+name,name,x,y,.65,.3)
    for ident,kind,x,y,angle in objects:label('object_'+ident,ident,0,0,.45,.26,.503,world.find(f"body[@name='{ident}/cart']"))
    if config.get('north_alcove'):
        box('alcove_floor',7.5,16,1,1,.002,'.48 .54 .55 1',False,z=.002)
        ET.SubElement(world,'geom',name='alcove_ceiling',type='box',pos='7.5 16 3.05',size='1 1 .05',rgba='.55 .59 .62 1',contype='2',conaffinity='3',group='5')
    ET.indent(root);ET.ElementTree(root).write(path)
    metadata=dict(revision=config.get('revision','legacy'),loading_bounds=loading,enhanced_signage=config.get('enhanced_signage',False),status='complete spatial graybox; unqualified candidate',rooms=[dict(id=n,label=t,bounds=[c*5,r*5,(c+1)*5,(r+1)*5]) for n,t,c,r in rooms],doors=doors,objects=[dict(id=n,kind=k,xy=[x,y],yaw=a,body_xy=DEVICES[k]['body_xy'],mass=DEVICES[k]['mass']) for n,k,x,y,a in objects],walls=walls,staging=staging,goals=goals,starts=starts,tours=tours,observation='head/wrist RGB, proprioception and declared local contact; no map or world state',tour_kind='kinematic inspection using actual head cameras; not a navigation/control/success witness',model_calls=0)
    for obj in metadata['objects']:
        obj.update(config.get('device_overrides',{}).get(obj['id'],{}))
    (out/'layout.json').write_text(json.dumps(metadata,indent=2)+'\n');return path,metadata


def initialize(probe,metadata=None):
    import mujoco
    for i,(_,_,heading) in enumerate(metadata["starts"] if metadata else STARTS):
        values={**TRAVEL,'base_yaw':heading,'head_tilt_joint':.12}
        for name,value in values.items():
            key=f'r{i}/'+name;probe.d.qpos[probe.m.joint(key).qposadr[0]]=value
            if not name.startswith('base_'):probe.targets[key]=value;probe.filtered[key]=value
    object_poses=[(o['id'],o['yaw']) for o in metadata['objects']] if metadata else [(o[0],o[4]) for o in OBJECTS]
    for ident,angle in object_poses:probe.d.qpos[probe.m.joint(ident+'/cart_yaw').qposadr[0]]=angle
    mujoco.mj_forward(probe.m,probe.d);probe.initial_qpos=probe.d.qpos.copy()
