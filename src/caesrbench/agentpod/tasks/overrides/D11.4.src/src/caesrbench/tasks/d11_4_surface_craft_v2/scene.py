"""Natural harbor, deterministic water mesh, actual integrated vessel pose."""
import math
import os
from pathlib import Path
import numpy as np
import bpy
from mathutils import Vector, Matrix
from .model import wave_height, rotation, COM_HEIGHT


def material(name, color, rough=0.5, metal=0):
    m=bpy.data.materials.new(name);m.diffuse_color=(*color,1);m.use_nodes=True
    b=m.node_tree.nodes.get('Principled BSDF');b.inputs['Base Color'].default_value=(*color,1)
    b.inputs['Roughness'].default_value=rough;b.inputs['Metallic'].default_value=metal
    return m


def box(name, loc, size, mat, parent=None, bevel=0):
    bpy.ops.mesh.primitive_cube_add(size=1,location=loc);o=bpy.context.object;o.name=name
    o.dimensions=size;bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
    if mat:o.data.materials.append(mat)
    o.parent=parent
    if bevel:
        m=o.modifiers.new('rounded manufactured edges','BEVEL');m.width=bevel;m.segments=2
        o.modifiers.new('face normals','WEIGHTED_NORMAL')
    return o


def cylinder(name, a, b, radius, mat, parent=None, vertices=12):
    a,b=Vector(a),Vector(b);delta=b-a
    bpy.ops.mesh.primitive_cylinder_add(vertices=vertices,radius=radius,depth=delta.length,location=(a+b)/2)
    o=bpy.context.object;o.name=name;o.rotation_euler=delta.to_track_quat('Z','Y').to_euler()
    o.data.materials.append(mat);o.parent=parent
    for p in o.data.polygons:p.use_smooth=True
    return o


def mesh(name, v, f, mat, parent=None):
    m=bpy.data.meshes.new(name);m.from_pydata(v,[],f);m.update()
    o=bpy.data.objects.new(name,m);bpy.context.collection.objects.link(o);o.data.materials.append(mat);o.parent=parent
    return o


def text_object(body, loc, size, mat, parent, rotation_euler=(0,0,0)):
    c=bpy.data.curves.new(body,'FONT');c.body=body;c.size=size;c.extrude=0.0003;c.align_x='CENTER'
    o=bpy.data.objects.new(body,c);bpy.context.collection.objects.link(o);o.location=loc;o.rotation_euler=rotation_euler
    o.data.materials.append(mat);o.parent=parent
    return o


def imported(path):
    before=set(bpy.data.objects);bpy.ops.import_scene.gltf(filepath=str(path))
    return [o for o in bpy.data.objects if o not in before]


def bounds(objects):
    bpy.context.view_layer.update()
    a=np.array([o.matrix_world@Vector(v) for o in objects if o.type=='MESH' for v in o.bound_box])
    return a.min(0),a.max(0)


def group_objects(objects, name):
    p=bpy.data.objects.new(name,None);bpy.context.collection.objects.link(p)
    for o in objects:
        if o.parent not in objects:
            mw=o.matrix_world.copy();o.parent=p;o.matrix_world=mw
    return p


class Scene:
    OBSERVATION_VERSION = 'd11.4-waves-v2-ego-offshore-v2'
    AGENT_CAMERAS = ('ego',)

    def __init__(self, assets, width=800, height=450):
        if bpy.app.version!=(4,5,3):raise RuntimeError('Blender 4.5.3 required')
        if not os.environ.get('CUDA_VISIBLE_DEVICES') or ',' in os.environ['CUDA_VISIBLE_DEVICES']:
            raise RuntimeError('Requires a single-card GPU lease')
        bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
        self.assets=Path(assets);s=self.scene=bpy.context.scene
        s.render.engine='CYCLES';s.cycles.device='GPU';s.cycles.samples=8;s.cycles.use_adaptive_sampling=False
        s.cycles.use_denoising=True;s.cycles.denoiser='OPENIMAGEDENOISE';s.cycles.denoising_use_gpu=True
        s.cycles.seed=114;s.cycles.use_animated_seed=False;s.cycles.max_bounces=4
        s.cycles.diffuse_bounces=2;s.cycles.glossy_bounces=2;s.cycles.transmission_bounces=2
        s.cycles.transparent_max_bounces=4;s.cycles.caustics_reflective=False;s.cycles.caustics_refractive=False
        s.render.use_persistent_data=True;s.render.threads_mode='FIXED';s.render.threads=16
        prefs=bpy.context.preferences.addons['cycles'].preferences;prefs.compute_device_type='CUDA';prefs.get_devices()
        gpu=[d for d in prefs.devices if d.type=='CUDA']
        if len(gpu)!=1:raise RuntimeError('Expected one visible CUDA GPU, no CPU fallback')
        for d in prefs.devices:d.use=d.type=='CUDA'
        self.gpu=gpu[0].name
        s.render.resolution_x=width;s.render.resolution_y=height;s.render.resolution_percentage=100
        s.render.image_settings.file_format='PNG';s.render.image_settings.color_mode='RGB';s.render.image_settings.compression=5
        s.view_settings.view_transform='AgX';s.view_settings.look='AgX - Medium High Contrast';s.view_settings.exposure=0
        s.world.use_nodes=True;n=s.world.node_tree.nodes;l=s.world.node_tree.links
        sky=n.new('ShaderNodeTexEnvironment')
        sky.image=bpy.data.images.load(str(self.assets/'kloofendal_48d_partly_cloudy_puresky/kloofendal_48d_partly_cloudy_puresky_2k.hdr'))
        l.new(sky.outputs['Color'],n['Background'].inputs['Color']);n['Background'].inputs['Strength'].default_value=0.75
        self.build_land();self.build_boat();self.build_water()
        # Keep repeated rocks/plants as shared mesh instances; joining them
        # expands geometry and makes Cycles synchronization substantially slower.
        self.cameras={}
        for name,pos,target,lens in [
            ('harbor',(6,-11,4),(0,0,1.2),32),
            ('shore',(2.8,-3.6,1.15),(0.0,0.1,0.15),38),
            ('overview',(7,-10,5.0),(0,4,1.7),32)]:
            bpy.ops.object.camera_add(location=pos);c=bpy.context.object;c.name=name
            c.rotation_euler=(Vector(target)-c.location).to_track_quat('-Z','Y').to_euler()
            c.data.lens=lens;c.data.clip_start=0.04;c.data.clip_end=400
            self.cameras[name]=c
        # A rigid forward-looking mount just outside the cabin windscreen.
        # Blender camera local -Z is optical forward; +Y is image up.
        bpy.ops.object.camera_add()
        c=bpy.context.object;c.name='ego';c.parent=self.boat
        c.location=(0.145,0,0.255)
        c.rotation_euler=Vector((1,0,-math.tan(math.radians(8)))).to_track_quat('-Z','Y').to_euler()
        c.data.lens=18;c.data.sensor_width=36;c.data.clip_start=0.01;c.data.clip_end=1500
        self.cameras['ego']=c
        bpy.context.view_layer.update()

    def build_land(self):
        stone=material('weathered granite',(0.2,0.23,0.2),0.9)
        soil=material('shore earth',(0.21,0.25,0.14),0.95)
        timber=material('old quay timber',(0.19,0.105,0.052),0.85)
        plaster=material('warm painted timber',(0.6,0.45,0.22),0.8)
        red=material('oxide red boat shed',(0.26,0.045,0.023),0.83)
        trim=material('weathered ivory trim',(0.7,0.68,0.57),0.75)
        roof=material('blue slate roof',(0.075,0.1,0.115),0.6)
        glass=material('dark window glazing',(0.04,0.08,0.1),0.16,0.25)
        iron=material('dark iron bollards',(0.025,0.035,0.035),0.45,0.65)
        sand=material('wet shore sand',(0.25,0.21,0.15),0.8)
        # Fixed spatial weathering, subtle rather than uniform plastic surfaces.
        for mat,base in [(soil,(0.2,0.24,0.12)),(timber,(0.19,0.105,0.052)),(plaster,(0.6,0.45,0.22)),(red,(0.26,0.045,0.023)),(roof,(0.075,0.1,0.115))]:
            n=mat.node_tree.nodes;l=mat.node_tree.links;bs=n['Principled BSDF']
            noise=n.new('ShaderNodeTexNoise');noise.inputs['Scale'].default_value=18 if mat!=soil else 1.6
            noise.inputs['Detail'].default_value=3
            geo=n.new('ShaderNodeNewGeometry');l.new(geo.outputs['Position'],noise.inputs['Vector'])
            ramp=n.new('ShaderNodeValToRGB')
            ramp.color_ramp.elements[0].color=(*(c*0.6 for c in base),1)
            ramp.color_ramp.elements[1].color=(*(min(1,c*1.2) for c in base),1)
            l.new(noise.outputs['Fac'],ramp.inputs[0]);l.new(ramp.outputs['Color'],bs.inputs['Base Color'])
            bump=n.new('ShaderNodeBump');bump.inputs['Strength'].default_value=0.22
            bump.inputs['Distance'].default_value=0.035 if mat==soil else 0.008
            l.new(noise.outputs['Fac'],bump.inputs['Height']);l.new(bump.outputs['Normal'],bs.inputs['Normal'])
        nt=sand.node_tree;n=nt.nodes;l=nt.links
        coord=n.new('ShaderNodeTexCoord');mapping=n.new('ShaderNodeVectorMath');mapping.operation='SCALE';mapping.inputs[3].default_value=0.35
        l.new(coord.outputs['Object'],mapping.inputs[0])
        for suffix,socket in [('diff','Base Color'),('rough','Roughness')]:
            tex=n.new('ShaderNodeTexImage');tex.image=bpy.data.images.load(str(self.assets/f'coast_sand_01/coast_sand_01_{suffix}_1k.jpg'))
            tex.projection='BOX';tex.projection_blend=0.25
            if suffix!='diff':tex.image.colorspace_settings.name='Non-Color'
            l.new(mapping.outputs[0],tex.inputs['Vector']);l.new(tex.outputs['Color'],n['Principled BSDF'].inputs[socket])
        normal=n.new('ShaderNodeTexImage');normal.image=bpy.data.images.load(str(self.assets/'coast_sand_01/coast_sand_01_nor_gl_1k.jpg'));normal.image.colorspace_settings.name='Non-Color'
        normal.projection='BOX';normal.projection_blend=0.25;l.new(mapping.outputs[0],normal.inputs['Vector'])
        bump=n.new('ShaderNodeBump');bump.inputs['Strength'].default_value=0.22;bump.inputs['Distance'].default_value=0.07
        l.new(normal.outputs['Color'],bump.inputs['Height']);l.new(bump.outputs['Normal'],n['Principled BSDF'].inputs['Normal'])
        # Sloping shore, with open water in front. No rectangular test basin.
        v=[];f=[]
        for j in range(25):
            y0=1.6+j*0.6
            for i in range(41):
                x=-20+i
                y=y0+0.18*math.sin(x*0.45)
                z=self.land_height(x,y)
                v.append((x,y,z))
        for j in range(24):
            for i in range(40):
                k=j*41+i;f.append((k,k+1,k+42,k+41))
        land=mesh('continuous sloping sand and rock shoreline',v,f,sand)
        for poly in land.data.polygons:poly.use_smooth=True
        box('visible shallow seabed',(0,2,-0.55),(44,35,0.2),sand)
        # Coast Rocks scan is retained as a source reference, but its open scan
        # perimeter is unsuitable here. Use isolated boulders on continuous terrain.
        # Authored quay: solid deck geometry, piles and individually varied boards.
        for x in np.arange(-4.7,-1.7,0.14):box('quay plank',(x,1.5,0.2),(0.132,2.0,0.09),timber,bevel=0.008)
        for x in (-4.6,-3.2,-1.8):
            for y in (0.7,2.3):
                cylinder('timber pile',(x,y,-0.65),(x,y,0.25),0.085,timber)
                cylinder('mooring bollard',(x,y,0.25),(x,y,0.48),0.035,iron)
        # Imported modular wooden pier is a separate far quay, normalized by bounds.
        pier=imported(self.assets/'modular_wooden_pier/modular_wooden_pier_1k.gltf')
        keep=[o for o in pier if o.type=='MESH' and o.name.startswith('modular_wooden_pier_section_01')]
        for o in pier:
            if o.type=='MESH' and o not in keep:o.hide_render=True
        lo,hi=bounds(keep);p=group_objects(pier,'scanned far wooden pier');p.scale=(0.65,)*3
        p.location=(3-(hi[0]+lo[0])*0.325,2.6-(hi[1]+lo[1])*0.325,0.35-hi[2]*0.65)
        # Buildings use clear nonrepeating silhouettes and physical window/deck geometry.
        for x,y,w,d,h,mat in [(-3.3,4.2,2.7,2.5,2.1,red),(0.1,5.0,2.0,2.3,1.75,plaster),(3.1,5.8,2.4,2.5,2.5,red)]:
            z=0.45
            box('harbor boat house',(x,y,z+h/2),(w,d,h),mat,bevel=0.025)
            rv=[(x-w/2-0.15,y-d/2-0.15,z+h),(x+w/2+0.15,y-d/2-0.15,z+h),
                (x-w/2-0.15,y+d/2+0.15,z+h),(x+w/2+0.15,y+d/2+0.15,z+h),
                (x,y-d/2-0.15,z+h+0.6),(x,y+d/2+0.15,z+h+0.6)]
            mesh('pitched slate roof',rv,[(0,2,5,4),(4,5,3,1)],roof)
            mesh('closed front and rear gable',rv,[(0,1,4),(2,5,3)],mat)
            cylinder('roof front bargeboard',(x-w/2-0.15,y-d/2-0.16,z+h),(x,y-d/2-0.16,z+h+0.6),0.035,trim)
            cylinder('roof front bargeboard',(x+w/2+0.15,y-d/2-0.16,z+h),(x,y-d/2-0.16,z+h+0.6),0.035,trim)
            for side in (-1,1):cylinder('roof gutter',(x+side*(w/2+0.13),y-d/2-0.16,z+h),(x+side*(w/2+0.13),y+d/2+0.16,z+h),0.04,iron)
            box('stone foundation',(x,y,z/2),(w+0.1,d+0.1,z),stone,bevel=0.02)
            for wx in (-0.25,0.25):
                box('window frame',(x+wx*w,y-d/2-0.025,z+h*0.6),(0.5,0.06,0.7),trim,bevel=0.01)
                box('window glass',(x+wx*w,y-d/2-0.061,z+h*0.6),(0.42,0.012,0.61),glass)
                box('window mullion',(x+wx*w,y-d/2-0.075,z+h*0.6),(0.035,0.025,0.62),trim)
            for sx in np.arange(-w/2+0.08,w/2,0.18):
                box('timber siding seam',(x+sx,y-d/2-0.012,z+h*0.5),(0.014,0.018,h-0.1),timber)
            box('roof chimney',(x+w*0.22,y+0.2,z+h+0.35),(0.25,0.32,0.8),stone)
        # Far navigational beacon, small enough to keep the scene grounded.
        cylinder('beacon tower',(7.8,5.5,0.4),(7.8,5.5,2.7),0.24,trim,vertices=20)
        cylinder('beacon gallery',(7.8,5.5,2.7),(7.8,5.5,2.82),0.36,iron,vertices=20)
        cylinder('beacon lantern',(7.8,5.5,2.82),(7.8,5.5,3.25),0.2,glass,vertices=12)
        bpy.ops.mesh.primitive_cone_add(vertices=20,radius1=0.34,depth=0.25,location=(7.8,5.5,3.35));bpy.context.object.data.materials.append(red)
        # Shared scan meshes, deterministic scattered tufts; source collection hidden.
        grass=imported(self.assets/'grass_medium_01/grass_medium_01_1k.gltf')
        for mat in {m for o in grass if o.type=='MESH' for m in o.data.materials if m}:
            if mat.use_nodes:
                tex=mat.node_tree.nodes.new('ShaderNodeTexImage')
                tex.image=bpy.data.images.load(str(self.assets/'grass_medium_01/textures/grass_medium_01_alpha_1k.png'),check_existing=True)
                tex.image.colorspace_settings.name='Non-Color'
                bs=mat.node_tree.nodes.get('Principled BSDF')
                if bs:mat.node_tree.links.new(tex.outputs['Color'],bs.inputs['Alpha'])
        candidates=[o for o in grass if o.type=='MESH' and ('small' in o.name or 'tiny' in o.name)]
        rng=np.random.default_rng(114)
        for i in range(130):
            source=candidates[i%len(candidates)]
            new=source.copy();new.data=source.data;bpy.context.collection.objects.link(new);new.parent=None
            # glTF import may use rotated parents: preserve orientation, reset translation.
            new.matrix_world=source.matrix_world.copy()
            x=float(rng.uniform(-10,10));y=float(rng.uniform(3.3,10));j=(y-2.7)/0.8
            z=self.land_height(x,y)
            new.location=(x,y,z);scale=float(rng.uniform(1.2,3.0));new.scale*=scale
        for o in grass:o.hide_render=True
        self.add_natural_objects()
        # Background hills with varied, subdued relief.
        for x,y,z,scale in [(-15,23,0,(14,9,5)),(3,28,1,(17,11,6)),(22,26,0,(16,12,7))]:
            bpy.ops.mesh.primitive_uv_sphere_add(segments=24,ring_count=12,location=(x,y,z));o=bpy.context.object;o.name='distant coastal hill';o.scale=scale;o.data.materials.append(soil)
            for p in o.data.polygons:p.use_smooth=True
        tree_path=self.assets/'island_tree_02/island_tree_02_1k.gltf'
        if tree_path.exists():
            items=imported(tree_path);trees=[o for o in items if o.type=='MESH']
            for mat in {m for o in trees for m in o.data.materials if m and 'leaves' in m.name}:
                tex=mat.node_tree.nodes.new('ShaderNodeTexImage')
                tex.image=bpy.data.images.load(str(self.assets/'island_tree_02/textures/island_tree_02_leaves_alpha_1k.png'),check_existing=True)
                tex.image.colorspace_settings.name='Non-Color'
                bs=mat.node_tree.nodes.get('Principled BSDF')
                if bs:mat.node_tree.links.new(tex.outputs['Color'],bs.inputs['Alpha'])
            bpy.context.view_layer.update()
            for o in trees:
                mw=o.matrix_world.copy();coords=np.array([mw@v.co for v in o.data.vertices]);lo=coords.min(0);hi=coords.max(0)
                coords-=np.r_[(lo[:2]+hi[:2])/2,lo[2]]
                o.parent=None;o.matrix_world=Matrix.Identity(4)
                o.data.vertices.foreach_set('co',coords.astype(np.float32).ravel());o.data.update()
                bpy.context.view_layer.objects.active=o
                dec=o.modifiers.new('fixed camera tree working LOD','DECIMATE');dec.ratio=0.06
                bpy.ops.object.modifier_apply(modifier=dec.name)
                o.hide_render=True
                for i,(x,y,scale) in enumerate([(-6,6.5,0.9),(-9,9,1.15),(5.7,8,1.05),(8.5,9.2,1.2),(0.2,10,0.85),(-3,12,1.2)]):
                    new=o.copy();new.data=o.data;bpy.context.collection.objects.link(new);new.hide_render=False
                    new.name=f'coastal broadleaf tree {i}';new.location=(x,y,self.land_height(x,y));new.scale=(scale,)*3;new.rotation_euler.z=i*1.3

    @staticmethod
    def land_height(x,y):
        return 0.48*math.tanh((y-2.4)*1.5)+0.08*max(y-5,0)+0.06*math.sin(x*0.9+y*0.7)

    def add_natural_objects(self):
        """Real isolated scan boulders and bushes; placements deterministic."""
        rng=np.random.default_rng(60114)
        for asset in ('rock_09','rock_moss_set_01','shrub_03'):
            path=self.assets/asset/(asset+'_1k.gltf')
            if not path.exists():continue
            items=imported(path);sources=[o for o in items if o.type=='MESH']
            if asset=='shrub_03':
                for mat in {m for o in sources for m in o.data.materials if m}:
                    if mat.use_nodes:
                        tex=mat.node_tree.nodes.new('ShaderNodeTexImage')
                        tex.image=bpy.data.images.load(str(self.assets/'shrub_03/textures/shrub_03_alpha_1k.png'),check_existing=True)
                        tex.image.colorspace_settings.name='Non-Color'
                        bs=mat.node_tree.nodes.get('Principled BSDF')
                        if bs:mat.node_tree.links.new(tex.outputs['Color'],bs.inputs['Alpha'])
            # Normalize source geometry itself so specimen-layout origins cannot leak.
            bpy.context.view_layer.update()
            for o in sources:
                mw=o.matrix_world.copy();o.data=o.data.copy()
                coords=np.array([mw@v.co for v in o.data.vertices]);lo=coords.min(0);hi=coords.max(0)
                shift=np.r_[(lo[:2]+hi[:2])/2,lo[2]]
                coords-=shift
                o.parent=None;o.matrix_world=Matrix.Identity(4)
                o.data.vertices.foreach_set('co',coords.astype(np.float32).ravel());o.data.update()
                o.hide_render=True
                if 'rock' in asset:
                    bpy.context.view_layer.objects.active=o
                    dec=o.modifiers.new('shore boulder working LOD','DECIMATE');dec.ratio=0.35
                    bpy.ops.object.modifier_apply(modifier=dec.name)
            bpy.context.view_layer.update()
            for i in range(65 if 'rock' in asset else 90):
                source=sources[i%len(sources)];new=source.copy();new.data=source.data
                bpy.context.collection.objects.link(new);new.hide_render=False
                if 'rock' in asset:
                    x=float(rng.uniform(-9,10));y=2.2+0.32*math.sin(x*0.8)+float(rng.uniform(-0.35,0.8))
                    desired=float(rng.uniform(0.25,0.7));z=self.land_height(x,y)-0.1
                else:
                    x=float(rng.uniform(-11,11));y=float(rng.uniform(6.4,12));desired=float(rng.uniform(0.25,0.6))
                    z=self.land_height(x,y)
                width=max(source.dimensions.x,source.dimensions.y,0.001)
                new.scale=(desired/width,)*3;new.location=(x,y,z);new.rotation_euler.z=float(rng.uniform(0,6.28))

    def build_boat(self):
        navy=material('painted deep navy hull',(0.018,0.055,0.075),0.28,0.15)
        red=material('antifouling lower hull',(0.2,0.036,0.022),0.52)
        cream=material('warm ivory cabin',(0.74,0.71,0.58),0.42)
        orange=material('ochre roof',(0.62,0.24,0.045),0.44)
        rubber=material('rubber fenders',(0.012,0.017,0.018),0.74)
        metal=material('brushed hardware',(0.4,0.44,0.43),0.27,0.8)
        window=material('marine glazing',(0.025,0.055,0.075),0.12,0.35)
        deck=material('teak deck',(0.25,0.12,0.052),0.65)
        self.boat=bpy.data.objects.new('physical launch',None);bpy.context.collection.objects.link(self.boat)
        sections=[(-0.4,0.095),(-0.36,0.125),(-0.2,0.132),(0,0.13),(0.18,0.111),(0.3,0.074),(0.37,0.035),(0.405,0.002)]
        v=[];f=[]
        for x,w in sections:v.extend([(x,-w,0.105),(x,w,0.105),(x,w*0.92,-0.035),(x,w*0.55,-0.095),(x,0,-0.12),(x,-w*0.55,-0.095),(x,-w*0.92,-0.035)])
        f.append(tuple(range(6,-1,-1)))
        for i in range(len(sections)-1):
            for j in range(7):f.append((i*7+j,i*7+(j+1)%7,(i+1)*7+(j+1)%7,(i+1)*7+j))
        f.append(tuple(range((len(sections)-1)*7,len(sections)*7)))
        hull=mesh('curved displacement hull',v,f,navy,self.boat)
        mod=hull.modifiers.new('hull fairing','BEVEL');mod.width=0.014;mod.segments=3
        hull.modifiers.new('hull normals','WEIGHTED_NORMAL')
        box('teak deck',(-0.025,0,0.107),(0.68,0.225,0.018),deck,self.boat,0.025)
        box('cabin',(-0.05,0,0.205),(0.34,0.18,0.18),cream,self.boat,0.018)
        box('roof',(-0.05,0,0.305),(0.39,0.222,0.018),orange,self.boat,0.014)
        for y in (-0.091,0.091):
            for x in (-0.14,0.015):box('side window',(x,y,0.233),(0.12,0.004,0.085),window,self.boat,0.008)
            cylinder('side handrail',(-0.24,y*1.28,0.18),(0.29,y*1.28,0.18),0.0035,metal,self.boat)
            for x in (-0.24,0.1,0.29):cylinder('rail stanchion',(x,y*1.28,0.113),(x,y*1.28,0.18),0.003,metal,self.boat)
            for x in (-0.28,0.2):
                bpy.ops.mesh.primitive_torus_add(major_radius=0.028,minor_radius=0.009,major_segments=16,minor_segments=6,location=(x,y*1.49,0.065),rotation=(math.pi/2,0,0))
                o=bpy.context.object;o.name='hanging tire fender';o.parent=self.boat;o.data.materials.append(rubber)
        box('windshield',(0.122,0,0.235),(0.005,0.145,0.08),window,self.boat,0.006)
        box('battery hatch',(-0.3,0,0.125),(0.12,0.14,0.012),cream,self.boat,0.008)
        cylinder('antenna',(-0.1,0.045,0.32),(-0.1,0.045,0.46),0.002,metal,self.boat)
        cylinder('navigation mast',(-0.05,0,0.32),(-0.05,0,0.39),0.006,cream,self.boat)
        box('mast light',(-0.05,0,0.397),(0.015,0.018,0.017),cream,self.boat,0.003)
        for x in np.arange(-0.34,0.35,0.042):box('deck plank seam',(x,0,0.117),(0.002,0.19,0.001),rubber,self.boat)
        # Conventional painted identity, not a parameter-coded fiducial.
        text_object('HARBOR  04',(-0.05,0,0.316),0.027,cream,self.boat)
        cylinder('propeller shaft',(-0.15,0,-0.105),(-0.29,0,-0.105),0.007,metal,self.boat)
        self.prop=bpy.data.objects.new('shaft rotation',None);bpy.context.collection.objects.link(self.prop);self.prop.parent=self.boat;self.prop.location=(-0.28,0,-0.105)
        for a in (0,2*math.pi/3,4*math.pi/3):
            o=box('propeller blade',(0,0,0),(0.009,0.085,0.018),metal,self.prop,0.004);o.rotation_euler.x=a
        self.rudder=bpy.data.objects.new('independent flat rudder',None);bpy.context.collection.objects.link(self.rudder);self.rudder.parent=self.boat;self.rudder.location=(-0.34,0,-0.07)
        box('rudder blade',(0,0,-0.035),(0.075,0.008,0.09),metal,self.rudder,0.003)
        cylinder('rudder stock',(0,0,-0.05),(0,0,0.19),0.004,metal,self.rudder)

    def build_water(self):
        water=material('harbor water',(0.028,0.105,0.115),0.1)
        bs=water.node_tree.nodes['Principled BSDF'];bs.inputs['Transmission Weight'].default_value=0.65;bs.inputs['IOR'].default_value=1.333
        # Geometry drives all macroscopic waves; no independent animated normal waves.
        # Keep the same dense local wave grid and extend it to the distant
        # horizon for the low onboard camera. Both use the same wave function.
        x=np.r_[np.linspace(-500,-20,31)[:-1],np.linspace(-20,20,321),np.linspace(20,500,31)[1:]]
        y=np.r_[np.linspace(-500,-15,31)[:-1],np.linspace(-15,25,321),np.linspace(25,500,31)[1:]]
        xx,yy=np.meshgrid(x,y)
        self.water_xy=np.column_stack([xx.ravel(),yy.ravel()])
        self.water_vertices=np.column_stack([self.water_xy,np.zeros(len(self.water_xy))]).astype(np.float32)
        faces=[]
        nx=len(x)
        for j in range(len(y)-1):
            for i in range(nx-1):
                k=j*nx+i;faces.append((k,k+1,k+nx+1,k+nx))
        self.water=mesh('shared physical wave surface',self.water_vertices,faces,water)
        for p in self.water.data.polygons:p.use_smooth=True

    def pack_static_geometry(self):
        """Reduce per-observation object sync; retain large tree mesh instances."""
        bpy.ops.object.select_all(action='DESELECT')
        def dynamic(o):
            while o:
                if o==self.boat or o==self.water:return True
                o=o.parent
            return False
        objects=[o for o in bpy.data.objects if o.type=='MESH' and not o.hide_render
                 and not dynamic(o) and len(o.data.polygons)<200000 and not o.name.startswith('coastal broadleaf tree')]
        for o in objects:o.select_set(True)
        bpy.context.view_layer.objects.active=objects[0]
        bpy.ops.object.convert(target='MESH')
        bpy.ops.object.join();bpy.context.object.name='static harbor geometry'
        bpy.ops.object.select_all(action='DESELECT')

    def update(self, state, t):
        R=rotation(state[3:6]);self.boat.location=state[:3]-R@np.array([0,0,COM_HEIGHT])
        if not hasattr(self,'_last_time') or t<self._last_time:self._shaft_angle=0.0;self._last_time=t;self._last_shaft=float(state[12])
        self._shaft_angle+=(t-self._last_time)*(0.5*self._last_shaft+0.5*float(state[12]))
        self._last_time=t;self._last_shaft=float(state[12])
        self.boat.rotation_euler=state[3:6];self.rudder.rotation_euler.z=float(state[13]);self.prop.rotation_euler.x=self._shaft_angle
        self.water_vertices[:,2]=wave_height(self.water_xy,t)
        self.water.data.vertices.foreach_set('co',self.water_vertices.ravel());self.water.data.update()
        bpy.context.view_layer.update()

    def render(self, camera, path):
        self.scene.camera=self.cameras[camera];self.scene.render.filepath=str(path)
        bpy.ops.render.render(write_still=True)

    def render_observation(self, output):
        """Fixed agent image route; never accepts an arbitrary review camera."""
        output=Path(output);output.mkdir(parents=True,exist_ok=True)
        path=output/'ego.png';self.render('ego',path)
        return {'ego':str(path)}

    def calibration(self, *, for_review=False):
        if not for_review:
            c=self.cameras['ego']
            body_from_hull=Matrix.Translation((0,0,-COM_HEIGHT))
            # matrix_basis is the authored mount. matrix_local is recomputed
            # through the moving parent and can pick up floating-point jitter.
            body_from_camera=body_from_hull@c.matrix_basis
            return {'ego':{'body_from_camera':[list(row) for row in body_from_camera],
                           'body_origin':'center_of_mass','camera_axes':'Blender: -Z optical forward, +Y image up',
                           'focal_length_mm':c.data.lens,'sensor_width_mm':c.data.sensor_width,
                           'sensor_fit':c.data.sensor_fit,'pixel_aspect':[1,1],
                           'resolution':[self.scene.render.resolution_x,self.scene.render.resolution_y],
                           'stabilization':False}}
        return {name:{'world_from_camera':[list(row) for row in c.matrix_world],
                      'focal_length_mm':c.data.lens,'sensor_width_mm':c.data.sensor_width,
                      'resolution':[self.scene.render.resolution_x,self.scene.render.resolution_y]}
                for name,c in self.cameras.items()}
