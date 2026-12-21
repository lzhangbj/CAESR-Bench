"""Blender 4.5.3 Cycles rendering of integrated MuJoCo rigid poses."""
import argparse,sys,json,time,hashlib
from pathlib import Path
import numpy as np
import bpy
from mathutils import Vector,Quaternion
from .scene_helpers import material,cube,cylinder,line,text_label,camera

def primitive(part):
    typ=part['type'];size=part['size']
    if typ==7:
        v=part['vertices'];f=part['faces']
    elif typ==6:
        v=np.array([[-1,-1,-1],[1,-1,-1],[1,1,-1],[-1,1,-1],[-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1]])*size
        f=[[0,3,2,1],[4,5,6,7],[0,1,5,4],[1,2,6,5],[2,3,7,6],[3,0,4,7]]
    elif typ==5:
        n=96;a=np.arange(n)*2*np.pi/n;v=np.r_[np.c_[size[0]*np.cos(a),size[0]*np.sin(a),np.full(n,-size[1])],np.c_[size[0]*np.cos(a),size[0]*np.sin(a),np.full(n,size[1])]]
        f=[list(range(n-1,-1,-1)),list(range(n,2*n))]+[[i,(i+1)%n,(i+1)%n+n,i+n] for i in range(n)]
    else:raise ValueError((part['name'],typ))
    q=Quaternion(part['quat']);v=[q@Vector(x)+Vector(part['pos']) for x in v]
    return v,f

def build(trace):
    assert bpy.app.version==(4,5,3)
    scene=json.loads((trace/'scene.json').read_text());visual=json.loads((trace/'visual.json').read_text())
    bpy.ops.wm.read_factory_settings(use_empty=True);s=bpy.context.scene
    s.render.engine='CYCLES';s.cycles.device='GPU';s.cycles.samples=8;s.cycles.use_adaptive_sampling=False
    s.cycles.use_denoising=True;s.cycles.denoiser='OPENIMAGEDENOISE';s.cycles.denoising_use_gpu=True
    s.cycles.max_bounces=4;s.cycles.diffuse_bounces=2;s.cycles.glossy_bounces=2
    s.cycles.caustics_reflective=False;s.cycles.caustics_refractive=False;s.cycles.seed=0;s.cycles.use_animated_seed=False
    s.render.use_persistent_data=True;s.render.threads_mode='FIXED';s.render.threads=16
    s.render.resolution_x=960;s.render.resolution_y=720;s.render.resolution_percentage=100
    s.render.image_settings.file_format='PNG';s.render.image_settings.color_mode='RGB';s.render.image_settings.compression=15
    s.render.fps=30;s.view_settings.view_transform='AgX';s.view_settings.look='AgX - Medium High Contrast'
    pref=bpy.context.preferences.addons['cycles'].preferences;pref.compute_device_type='CUDA';pref.get_devices()
    devices=[d for d in pref.devices if d.type=='CUDA'];assert len(devices)==1
    for d in pref.devices:d.use=d.type=='CUDA'
    s.world=bpy.data.worlds.new('Laboratory ambient');s.world.use_nodes=True
    s.world.node_tree.nodes['Background'].inputs[0].default_value=(0.65,0.74,0.85,1);s.world.node_tree.nodes['Background'].inputs[1].default_value=0.22
    mat=dict(table=material('Grey laminate',(0.46,0.49,0.48),0.65),frame=material('Powder coated steel',(0.085,0.12,0.14),0.42,0.25),
       aluminum=material('Machined aluminum',(0.43,0.48,0.52),0.3,0.8),dark=material('Black polymer',(0.018,0.025,0.03),0.72),
       wall=material('Laboratory wall',(0.61,0.65,0.66),0.87),floor=material('Grey floor',(0.22,0.25,0.27),0.76),
       blue=material('Slate blue anodized aluminum',(0.055,0.14,0.18),0.36,0.72),
       amber=material('Amber anodized grip block',(0.52,0.25,0.035),0.34,0.65),steel=material('Ground tool steel',(0.36,0.41,0.45),0.26,0.88))
    cube('Floor',(0,0,-0.06),(8,8,0.1),mat['floor']);cube('Back wall',(0,2.2,1.7),(8,0.12,3.5),mat['wall'])
    cube('Wall skirting',(0,2.12,0.06),(8,0.04,0.12),mat['frame'],0.006)
    cube('Worktop',(0,0,0.735),(1.4,0.9,0.03),mat['table'],0.0005)
    cube('Edge band',(0,0,0.716),(1.405,0.905,0.008),mat['frame'],0.002)
    for x in (-0.59,0.59):
        for y in (-0.34,0.34):
            cube('Square tube leg',(x,y,0.36),(0.055,0.055,0.69),mat['frame'],0.002)
            cylinder('Leveling foot',(x,y,0.017),0.042,0.024,mat['dark']);cylinder('Leveling screw',(x,y,0.038),0.011,0.03,mat['aluminum'])
        cube('Lower cross brace',(x,0,0.23),(0.045,0.72,0.045),mat['frame'],0.002)
    cube('Rear brace',(0,0.34,0.52),(1.2,0.045,0.065),mat['frame'],0.002)
    cube('Front apron',(0,-0.39,0.66),(1.22,0.045,0.09),mat['frame'],0.003)
    text_label('Bench label','PRECISION ASSEMBLY  /  02',(-0.36,-0.416,0.644),0.019,mat['table'],(np.pi/2,0,0))
    for x,y,z in scene['bases']:
        cube('Reinforced mounting plate',(x,y,z-0.015),(0.24,0.25,0.03),mat['aluminum'],0.002)
        cube('Under-table reinforcement',(x,y,0.69),(0.27,0.28,0.045),mat['frame'],0.002)
        for dx in (-0.09,0.09):
            for dy in (-0.09,0.09):cylinder('Mounting screw',(x+dx,y+dy,z+0.003),0.0055,0.006,mat['dark'])
        line('Controller cable',[(x+0.07,y+0.04,z+0.025),(x+0.11,y+0.09,0.7),(x+0.11,y+0.18,0.4),(x*0.6,0.3,0.28)],0.007,mat['dark'])
    for spec in scene['supports']:
        pos=list(map(float,spec['pos'].split()));half=np.array(list(map(float,spec['size'].split())))
        o=cube(spec['name'],pos,half*2,mat['dark'],0.0002)
        if 'quat' in spec:o.rotation_mode='QUATERNION';o.rotation_quaternion=list(map(float,spec['quat'].split()))
    for x,label in [(-0.06,'01  /  GUIDE'),(0.179,'02  /  FLAT KEY')]:
        text_label('Nest name '+label,label,(x-0.05,-0.18,0.751),0.007,mat['dark'])
    # Rear equipment stays out of the manipulation sight line.
    cube('Controller',(-0.32,0.21,0.32),(0.28,0.26,0.39),mat['aluminum'],0.008)
    for z in np.linspace(0.22,0.4,8):cube('Controller vent',(-0.32,0.077,z),(0.2,0.004,0.004),mat['dark'])
    cube('Emergency stop base',(0.61,-0.35,0.77),(0.08,0.07,0.04),material('Safety yellow',(0.67,0.4,0.012)),0.004)
    cylinder('Emergency stop',(0.61,-0.35,0.802),0.023,0.022,material('Safety red',(0.5,0.012,0.006)))
    for x in (-0.65,0.65):
        cylinder('Camera mast',(x,0.4,1.25),0.012,1.0,mat['aluminum'])
        cube('Mast clamp',(x,0.4,0.78),(0.055,0.06,0.06),mat['dark'],0.003)
    cube('Camera crossbar',(0,0.4,1.75),(1.35,0.025,0.025),mat['aluminum'],0.002)
    cube('Overhead camera',(0,0.37,1.72),(0.06,0.065,0.045),mat['dark'],0.004)
    cylinder('Camera lens',(0,0.37,1.685),0.014,0.025,mat['dark'])
    cube('Storage cabinet',(1.25,1.45,0.54),(0.65,0.45,1.08),mat['frame'],0.008)
    for z in (0.3,0.56,0.82):
        cube('Drawer',(1.25,1.217,z),(0.6,0.017,0.24),mat['table'],0.003);cube('Drawer handle',(1.25,1.19,z+0.065),(0.22,0.025,0.014),mat['aluminum'],0.003)
    for name,pos,power,size,color in [('Ceiling',(-0.7,-0.5,2.8),190,2.0,(1,0.95,0.88)),('Side',(1.3,0.6,2.1),120,1.4,(0.83,0.91,1)),('Rear',(-0.4,1.2,2.2),100,1.1,(1,1,1))]:
        d=bpy.data.lights.new(name,'AREA');d.energy=power;d.shape='DISK';d.size=size;d.color=color
        o=bpy.data.objects.new(name,d);s.collection.objects.link(o);o.location=pos;o.rotation_euler=(Vector((0,-0.08,0.95))-o.location).to_track_quat('-Z','Y').to_euler()
    objects=[]
    for g in visual:
        # The source robot's old rubber tips are replaced by our explicit pad
        # boxes. Omit the old cosmetic mesh to avoid overlapping surface patches.
        if g['finish']=='robot' and 'finger' in g['name'] and max(g['rgba'][:3])<0.1:continue
        vertices=[];faces=[]
        for part in g['parts']:
            v,f=primitive(part);offset=len(vertices);vertices.extend(v);faces.extend([[x+offset for x in face] for face in f])
        mesh=bpy.data.meshes.new(g['name']);mesh.from_pydata(vertices,[],faces);mesh.update()
        o=bpy.data.objects.new(g['name'],mesh);s.collection.objects.link(o);o.rotation_mode='QUATERNION';o['physics_body_id']=g['body_id']
        finish=g['finish']
        if finish=='housing':m=mat['blue']
        elif finish in ('bushing','shaft'):m=mat['steel']
        elif finish=='handle':m=mat['amber']
        elif finish in ('pad','fastener'):m=mat['dark']
        else:m=material(g['name']+' finish',g['rgba'][:3],0.33)
        mesh.materials.append(m)
        if finish=='robot':
            for poly in mesh.polygons:poly.use_smooth=True
        # The insertion surfaces retain exactly the physical contour. Cosmetic
        # radii apply only to the rear grip block, away from the working shaft.
        if finish=='handle':
            b=o.modifiers.new('Handle edge radius','BEVEL');b.width=0.00025;b.segments=2
            o.modifiers.new('Handle normals','WEIGHTED_NORMAL')
        objects.append(o)
    cams=dict(overview=camera('Overview',(1.85,-2.35,1.95),(0,-0.02,0.91),48),
              detail=camera('Contact detail',(0.24,-0.52,1.095),(0.005,-0.1,1.025),62),
              overhead=camera('Overhead',(0.0,-0.1,1.72),(0.0,-0.1,1.01),56),
              parts=camera('Parts on nests',(0.36,-0.6,1.13),(0.065,-0.1,0.83),52))
    from .cameras import attach
    attach(cams,objects,trace)
    return s,objects,cams,devices[0].name
