"""D8.3 r3: formed airframe, scanned surfaces and collision-matched landscape."""
import math,random,json,gzip,os
from pathlib import Path
import bpy
import numpy as np
from mathutils import Vector
from aircraft_visuals import DetailedScene,mesh,material,box,rod,paint
import terrain_r3
VERSION='d83-natural-airfield-r3.1'
ASSETS=Path(__file__).with_name('assets')/'visual_r3'

def shader(m):return m.node_tree.nodes['Principled BSDF']
def teximage(nodes,name,channel,noncolor=False):
    suffix={'Diffuse':'diff','normal':'nor_gl','rough':'rough'}[channel]
    path=ASSETS/(name+'_'+suffix+'_2k.jpg')
    im=bpy.data.images.load(str(path),check_existing=True)
    if noncolor:im.colorspace_settings.name='Non-Color'
    t=nodes.new('ShaderNodeTexImage');t.image=im;t.projection='BOX';t.projection_blend=.2
    return t

def scanned(name,asset,meters,rough=.8,normal=.4,tint=(1,1,1)):
    m=material(name,(.2,.2,.2),rough);n=m.node_tree.nodes;l=m.node_tree.links;p=shader(m)
    coords=n.new('ShaderNodeTexCoord');mapping=n.new('ShaderNodeVectorMath');mapping.operation='SCALE';mapping.inputs[3].default_value=1/meters
    l.new(coords.outputs['Object'],mapping.inputs[0])
    diff=teximage(n,asset,'Diffuse');l.new(mapping.outputs[0],diff.inputs['Vector'])
    color=n.new('ShaderNodeMixRGB');color.blend_type='MULTIPLY';color.inputs[0].default_value=1;color.inputs[2].default_value=(*tint,1)
    l.new(diff.outputs['Color'],color.inputs[1]);l.new(color.outputs[0],p.inputs['Base Color'])
    r=teximage(n,asset,'rough',True);l.new(mapping.outputs[0],r.inputs['Vector']);l.new(r.outputs[0],p.inputs['Roughness'])
    nor=teximage(n,asset,'normal',True);l.new(mapping.outputs[0],nor.inputs['Vector'])
    # Box-projected texture directions do not supply a tangent UV frame. A
    # grayscale detail bump is stable across projections and distance filtering.
    b=n.new('ShaderNodeBump');b.inputs['Strength'].default_value=normal;b.inputs['Distance'].default_value=.008
    l.new(diff.outputs['Color'],b.inputs['Height']);l.new(b.outputs[0],p.inputs['Normal'])
    if asset in ('asphalt_track','sparse_grass','brown_mud_03'):
        # World-mapped flat meshes have a shared XY tangent frame, set below.
        nm=n.new('ShaderNodeNormalMap');nm.space='WORLD';nm.inputs['Strength'].default_value=normal;l.new(nor.outputs['Color'],nm.inputs['Color']);l.new(nm.outputs[0],p.inputs['Normal'])
    return m,coords,color

def ground_grass():
    m,c,color=scanned('R3 dry meadow / soil mosaic','sparse_grass',8,normal=.12,tint=(.80,.95,.65))
    n=m.node_tree.nodes;l=m.node_tree.links;p=shader(m)
    # Warped world mapping destroys visible repeated scan features.
    warp=n.new('ShaderNodeTexNoise');warp.inputs['Scale'].default_value=.035;warp.inputs['Detail'].default_value=2;l.new(c.outputs['Object'],warp.inputs[0])
    amplitude=n.new('ShaderNodeVectorMath');amplitude.operation='SCALE';amplitude.inputs[3].default_value=22;l.new(warp.outputs['Color'],amplitude.inputs[0])
    add=n.new('ShaderNodeVectorMath');add.operation='ADD';l.new(c.outputs['Object'],add.inputs[0]);l.new(amplitude.outputs[0],add.inputs[1])
    for node in list(n):
        if node.type=='VECT_MATH' and node.operation=='SCALE' and node!=amplitude:l.new(add.outputs[0],node.inputs[0])
    macro=n.new('ShaderNodeTexNoise');macro.inputs['Scale'].default_value=.008;macro.inputs['Detail'].default_value=4;macro.inputs['Roughness'].default_value=.7;l.new(c.outputs['Object'],macro.inputs[0])
    ramp=n.new('ShaderNodeValToRGB');ramp.color_ramp.elements[0].position=.2;ramp.color_ramp.elements[0].color=(.025,.055,.012,1);ramp.color_ramp.elements[1].position=.8;ramp.color_ramp.elements[1].color=(.13,.14,.045,1)
    l.new(macro.outputs['Fac'],ramp.inputs[0])
    distance=n.new('ShaderNodeCameraData');fade=n.new('ShaderNodeMapRange');fade.inputs['From Min'].default_value=20;fade.inputs['From Max'].default_value=250;fade.inputs['To Min'].default_value=.7;fade.inputs['To Max'].default_value=.06;l.new(distance.outputs['View Distance'],fade.inputs[0])
    mix=n.new('ShaderNodeMixRGB');l.new(fade.outputs[0],mix.inputs[0]);l.new(ramp.outputs[0],mix.inputs[1]);l.new(color.outputs[0],mix.inputs[2]);l.new(mix.outputs[0],p.inputs['Base Color'])
    return m

def inset_ground_surfaces():
    """Replace layered paint with an offline-clipped, single planar surface.

    The bake preserves the original visible layer priority and material names,
    including converted text outlines. No coplanar faces remain under markings.
    Shapely is a maintainer bake dependency, never a simulator dependency.
    """
    objects=[o for o in bpy.context.scene.objects if o.type in ('MESH','FONT')]
    if os.environ.get('D83_EXPORT_GROUND'):
        bpy.context.view_layer.update()
        deps=bpy.context.evaluated_depsgraph_get();layers=[]
        for o in objects:
            ev=o.evaluated_get(deps);me=ev.to_mesh()
            vertices=[tuple(o.matrix_world@v.co) for v in me.vertices]
            for face in me.polygons:
                points=[vertices[i] for i in face.vertices]
                assert max(v[2] for v in points)-min(v[2] for v in points)<1e-5,o.name
                layers.append({'z':points[0][2],'material':o.data.materials[face.material_index].name,'points':[p[:2] for p in points]})
            ev.to_mesh_clear()
        Path(os.environ['D83_EXPORT_GROUND']).write_text(json.dumps(layers))
        return
    with gzip.open(ASSETS/'inset_ground.json.gz','rt') as f:data=json.load(f)
    for o in objects:bpy.data.objects.remove(o,do_unlink=True)
    materials=[bpy.data.materials[name] for name in data['materials']]
    surface=mesh('Single surface airfield with inset markings',data['vertices'],data['faces'],materials[0])
    for mat in materials[1:]:surface.data.materials.append(mat)
    for face,index in zip(surface.data.polygons,data['material_indices']):face.material_index=index
    surface['paint_method']='Non-overlapping planar material regions at z=0; no overlay geometry'

def ring_shell(name,sections,mat,parent,segments=64):
    # Catmull interpolation gives smooth large forms; local bounds avoid overshoot.
    sec=[]
    for i in range(len(sections)-1):
        a=np.array(sections[max(0,i-1)],float);b=np.array(sections[i],float);c=np.array(sections[i+1],float);d=np.array(sections[min(len(sections)-1,i+2)],float)
        for j in range(6):
            t=j/6;v=.5*(2*b+(-a+c)*t+(2*a-5*b+4*c-d)*t*t+(-a+3*b-3*c+d)*t*t*t)
            v=np.clip(v,np.minimum(b,c),np.maximum(b,c));v[0]=(1-t)*b[0]+t*c[0];sec.append(v)
    sec.append(sections[-1]);verts=[]
    for x,z,w,h in sec:
        for j in range(segments):
            a=math.tau*j/segments;verts.append((x,w*math.cos(a),z+h*math.sin(a)))
    faces=[(i*segments+j,i*segments+(j+1)%segments,(i+1)*segments+(j+1)%segments,(i+1)*segments+j) for i in range(len(sec)-1) for j in range(segments)]
    faces.extend([tuple(reversed(range(segments))),tuple((len(sec)-1)*segments+j for j in range(segments))])
    obj=mesh(name,verts,faces,mat,parent,True)
    obj['formed_sections']=[float(v) for row in sec for v in row]
    return obj

def curve(name,pts,r,mat,parent=None):
    c=bpy.data.curves.new(name,'CURVE');c.dimensions='3D';c.resolution_u=12;c.bevel_depth=r;c.bevel_resolution=3
    s=c.splines.new('POLY');s.points.add(len(pts)-1)
    for p,v in zip(s.points,pts):p.co=(*v,1)
    o=bpy.data.objects.new(name,c);bpy.context.collection.objects.link(o);o.data.materials.append(mat);o.parent=parent;return o

def airfoil(name,span0,span1,leading,trailing,z,mat,parent,taper=.90,thickness=.10):
    verts=[];sections=8;count=40
    for j in range(sections+1):
        t=j/sections;y=span0+(span1-span0)*t;chord=(leading-trailing)*(1-(1-taper)*t)
        le=leading-.08*t
        for k in range(count):
            angle=math.tau*k/count;u=(1-math.cos(angle))/2
            thick=5*thickness*chord*(.2969*math.sqrt(u)-.126*u-.3516*u*u+.2843*u**3-.1036*u**4)
            verts.append((le-u*chord,y,z+math.copysign(thick,math.sin(angle))))
    faces=[(j*count+k,j*count+(k+1)%count,(j+1)*count+(k+1)%count,(j+1)*count+k) for j in range(sections) for k in range(count)]
    faces.extend([tuple(reversed(range(count))),tuple(sections*count+k for k in range(count))])
    return mesh(name,verts,faces,mat,parent,True)

class NaturalScene(DetailedScene):
    def __init__(self,camera_names=('forward','downward','review')):
        super().__init__(camera_names)
        self.scene.view_settings.look='AgX - Medium High Contrast';self.scene.view_settings.exposure=.10
        # Native-resolution two-camera observations: bounded EEVEE sampling.
        self.scene.eevee.taa_render_samples=8;self.scene.eevee.shadow_pool_size='1024';self.scene.render.image_settings.compression=15
        self.scene['d8_visual_revision']=VERSION
        # White paint is a dielectric coating; aluminium hardware is separate.
        p=shader(self.white);p.inputs['Base Color'].default_value=(.70,.73,.70,1);p.inputs['Metallic'].default_value=0;p.inputs['Roughness'].default_value=.29;p.inputs['Coat Weight'].default_value=.28;p.inputs['Coat Roughness'].default_value=.23
        p=shader(self.blue);p.inputs['Metallic'].default_value=0;p.inputs['Roughness'].default_value=.27;p.inputs['Coat Weight'].default_value=.3
        shader(self.metal).inputs['Metallic'].default_value=1
        # High-dynamic-range sky supplies reflection variation. Direct sun is
        # aligned with its brightest texel, using an identical world rotation.
        world=self.scene.world;n=world.node_tree.nodes;l=world.node_tree.links;n.clear()
        out=n.new('ShaderNodeOutputWorld');bg=n.new('ShaderNodeBackground');bg.inputs[1].default_value=.7
        env=n.new('ShaderNodeTexEnvironment');env.image=bpy.data.images.load(str(ASSETS/'kloppenheim_05_puresky_2k.hdr'),check_existing=True)
        coord=n.new('ShaderNodeTexCoord');mapping=n.new('ShaderNodeMapping');mapping.inputs['Rotation'].default_value[2]=.6
        l.new(coord.outputs['Generated'],mapping.inputs['Vector']);l.new(mapping.outputs[0],env.inputs[0]);l.new(env.outputs[0],bg.inputs[0]);l.new(bg.outputs[0],out.inputs[0])
        # HDR pixel centre --> world direction (inverse mapping rotation).
        w,h=env.image.size;pix=np.asarray(env.image.pixels[:],dtype=float).reshape(h,w,4);lum=pix[:,:,:3].sum(axis=2);iy,ix=np.unravel_index(np.argmax(lum),lum.shape)
        lon=math.tau*((ix+.5)/w-.5)-.6;lat=math.pi*((iy+.5)/h-.5)
        direction=Vector((math.cos(lat)*math.cos(lon),math.cos(lat)*math.sin(lon),math.sin(lat)))
        sun=bpy.data.objects['Morning sun'];sun.rotation_euler=(-direction).to_track_quat('-Z','Y').to_euler();sun.data.energy=1.8;sun.data.angle=math.radians(.7)
        # Low-intensity shadowless hemispheric approximation for diffuse sky
        # in EEVEE. Its world-fixed directions never follow the aircraft/camera.
        for name,direction,energy,color in [('Zenith sky',(0,0,-1),.65,(.76,.85,1)),('Horizon sky',(.5,.4,-.5),.3,(.84,.9,1))]:
            bpy.ops.object.light_add(type='SUN');fill=bpy.context.object;fill.name=name;fill.rotation_euler=Vector(direction).to_track_quat('-Z','Y').to_euler();fill.data.energy=energy;fill.data.color=color;fill.data.use_shadow=False
        # Explicitly configured EEVEE environment reflection probe.
        bpy.ops.object.lightprobe_add(type='SPHERE',location=(450,0,30));probe=bpy.context.object;probe.name='Airfield sky reflection';probe.data.influence_distance=18000
        for obj in self.scene.objects:
            if obj.type=='LIGHT' and hasattr(obj.data,'use_shadow_jitter'):obj.data.use_shadow_jitter=False
        for im in bpy.data.images:
            if im.source=='FILE':im.pack()

    def ground(self):
        super().ground()
        grass=ground_grass()
        asphalt,c,color=scanned('R3 airport asphalt','asphalt_track',4,normal=.3,tint=(.65,.70,.75))
        soil,_,_=scanned('R3 compacted service track','brown_mud_03',5,normal=.25,tint=(.8,.74,.60))
        mown=ground_grass();mown.name='R3 short airfield grass'
        ground=bpy.data.objects['Continuous flat airfield and parcels']
        for i,m in enumerate(list(ground.data.materials)):
            if m.name.startswith(('Ground soil','Grass parcel')):ground.data.materials[i]=grass
            elif m.name=='Aggregate asphalt':ground.data.materials[i]=asphalt
            elif m.name=='Unmarked service dirt road':ground.data.materials[i]=soil
            elif m.name=='Mown airfield grass':ground.data.materials[i]=mown
        for o in list(bpy.data.objects):
            if o.name.startswith('Mowing band'):bpy.data.objects.remove(o,do_unlink=True)
        # Edge transition patches lie outside surveyed pavement; they are flat
        # surface detail and never change tyre forces or runway width.
        rng=random.Random(830301)
        for side in (-1,1):
            vs=[]
            for x in range(-10,911,5):
                vs.extend([(x,side*20.01,.006),(x,side*(21.1+rng.random()*1.5),.006)])
            mesh('Irregular gravel and dry grass shoulder',vs,[(2*i,2*i+1,2*i+3,2*i+2) for i in range(len(vs)//2-1)],soil)
        # Broad agricultural parcels with irregular boundaries and subtle colors.
        # Exclude airfield, dirt roads, surveyed pads and the terrain footprint.
        base_colors=[(.22,.24,.11),(.28,.27,.14),(.15,.22,.09),(.32,.30,.18)]
        for i in range(30):
            x=rng.uniform(-2600,2800);y=rng.uniform(-2300,2300)
            if -1700<x<-500 and -850<y<350:continue
            if -300<x<1250 and abs(y)<350:continue
            # Thin field strips use textured same-coordinate material. No raised obstacles.
            w=rng.uniform(130,360);d=rng.uniform(90,220)
            if abs(y+850)<d or abs(x+1550)<w:continue
            mat=grass.copy();mat.name='R3 meadow parcel '+str(i)
            # Gentle per-field albedo shift; retain the scan and macro variation.
            p=shader(mat);l=mat.node_tree.links;n=mat.node_tree.nodes;old=p.inputs['Base Color'].links[0].from_socket
            mul=n.new('ShaderNodeMixRGB');mul.blend_type='MULTIPLY';mul.inputs[0].default_value=.3;mul.inputs[2].default_value=(*base_colors[i%4],1);l.new(old,mul.inputs[1]);l.new(mul.outputs[0],p.inputs['Base Color'])
            mesh('Distant irregular pasture',[(x-w,y-d,.002),(x+w*.9,y-d*.8,.002),(x+w,y+d,.002),(x-w*.8,y+d*.7,.002)],[(0,1,2,3)],mat)
        # Scuffed paint, with high enough contrast to retain all task markings.
        for m in bpy.data.materials:
            if 'Weathered white runway paint' not in m.name:continue
            p=shader(m);n=m.node_tree.nodes;l=m.node_tree.links
            noise=n.new('ShaderNodeTexNoise');noise.inputs['Scale'].default_value=110;noise.inputs['Detail'].default_value=2
            coord=n.new('ShaderNodeTexCoord');l.new(coord.outputs['Object'],noise.inputs[0])
            ramp=n.new('ShaderNodeValToRGB');ramp.color_ramp.elements[0].position=.23;ramp.color_ramp.elements[0].color=(.38,.40,.37,1);ramp.color_ramp.elements[1].position=.52;ramp.color_ramp.elements[1].color=(.82,.84,.78,1)
            l.new(noise.outputs['Fac'],ramp.inputs[0]);l.new(ramp.outputs[0],p.inputs['Base Color']);p.inputs['Roughness'].default_value=.82
        # Flat paving joints and restrained generic touchdown rubber, independent
        # of any recorded aircraft trajectory or accepted landing point.
        joint=material('Asphalt construction joints',(.045,.047,.041),.92)
        for y in (-12,-6,6,12):paint('Paving longitudinal joint',450,y,899,.025,joint,.009)
        for x in (345,660):paint('Asphalt repair joint',x,0,.04,39.8,joint,.009)
        rubber=material('Generic runway tyre scuff',(.035,.037,.034),.88)
        for side in (-1,1):
            for i in range(36):
                x=rng.uniform(95,265) if i<24 else rng.uniform(635,805);y=side*rng.uniform(1.1,3.0)
                paint('Weathered rubber streak',x,y,rng.uniform(1,7),rng.uniform(.025,.09),rubber,.003)
        inset_ground_surfaces()
        # Same triangles used by the flight_dynamics height query.
        rock,_,_=scanned('R3 stratified ridge rock','rock_face',12,normal=.35,tint=(.84,.83,.75))
        verts,faces=terrain_r3.mesh();faces=[f for f in faces if max(verts[k][2] for k in f)>.00001];hill=mesh('Collision matched natural ridge',verts,faces,rock)
        hill.data.materials.append(grass)
        for poly in hill.data.polygons:poly.use_smooth=True
        # Position/slope mixing gives weathered exposed rock without bands.
        n=rock.node_tree.nodes;l=rock.node_tree.links;p=shader(rock);old=p.inputs['Base Color'].links[0].from_socket
        geo=n.new('ShaderNodeNewGeometry');sep=n.new('ShaderNodeSeparateXYZ');l.new(geo.outputs['Position'],sep.inputs[0])
        ramp=n.new('ShaderNodeMapRange');ramp.inputs['From Min'].default_value=0;ramp.inputs['From Max'].default_value=180;ramp.inputs['To Min'].default_value=.06;ramp.inputs['To Max'].default_value=.85;l.new(sep.outputs['Z'],ramp.inputs[0])
        mix=n.new('ShaderNodeMixRGB');l.new(ramp.outputs[0],mix.inputs[0]);mix.inputs[1].default_value=(.055,.085,.025,1);l.new(old,mix.inputs[2]);l.new(mix.outputs[0],p.inputs['Base Color'])
        macro=n.new('ShaderNodeTexNoise');macro.inputs['Scale'].default_value=.008;macro.inputs['Detail'].default_value=4;macro.inputs['Roughness'].default_value=.7;l.new(geo.outputs['Position'],macro.inputs[0])
        tint=n.new('ShaderNodeValToRGB');tint.color_ramp.elements[0].position=.2;tint.color_ramp.elements[0].color=(.025,.055,.012,1);tint.color_ramp.elements[1].position=.8;tint.color_ramp.elements[1].color=(.13,.14,.045,1);l.new(macro.outputs['Fac'],tint.inputs[0]);l.new(tint.outputs[0],mix.inputs[1])

    def aircraft(self):
        root=self.root
        self.white.name='R3 painted aluminium skin';self.blue.name='R3 navy painted trim'
        # Main body and cowling are independently manufactured shells.
        ring_shell('Formed cabin and tailcone',[(-3.96,.06,.035,.045),(-3.55,.04,.12,.14),(-2.8,.02,.21,.22),(-1.65,.015,.33,.29),(-1.02,.02,.46,.39),(-.45,.02,.55,.46),(.15,.02,.55,.46),(.55,-.02,.51,.40),(.82,-.10,.46,.30)],self.white,root)
        ring_shell('Removable upper and lower engine cowling',[(.79,-.20,.455,.29),(1.05,-.22,.465,.27),(1.45,-.23,.40,.235),(1.75,-.23,.31,.205),(1.89,-.23,.20,.16)],self.white,root)
        ring_shell('Polished spinner',[(1.86,-.23,.14,.14),(1.99,-.23,.11,.11),(2.12,-.23,.015,.015)],self.metal,root,48)
        # Panel seam paths lie on the formed cowl surface; dark narrow gaps.
        for x,w,z,h in [(.83,.458,-.20,.29),(1.75,.312,-.23,.205)]:
            curve('Cowling perimeter joint',[(x,w*math.cos(t),z+h*math.sin(t)) for t in np.linspace(0,math.tau,97)],.0017,self.dark,root)
        for side in (-1,1):
            curve('Longitudinal cowl joint',[(.86,side*.415,-.075),(1.05,side*.432,-.12),(1.45,side*.37,-.14),(1.75,side*.28,-.14)],.002,self.dark,root)
            for x,y,z in [(1.03,.437,-.115),(1.42,.377,-.135),(1.70,.302,-.14)]:
                rod('Flush quarter-turn fastener',(x,side*y,z),(x,side*(y+.001),z),.004,self.metal,root,16)
            box('Recessed cooling aperture',(1.80,side*.205,-.22),(.04,.14,.085),self.dark,root,.025)
            rod('Exhaust outlet',(1.12,side*.27,-.43),(.97,side*.30,-.57),.025,self.metal,root,32)
            # Dark translucent glazing is a separate curved window surface.
            glass=material('Blue grey laminated side glass',(.075,.13,.16),.16,0)
            shader(glass).inputs['Coat Weight'].default_value=.5
            pts=[(-.85,side*.42,.26),(-.62,side*.39,.40),(.30,side*.42,.37),(.55,side*.49,.12),(-.85,side*.49,.12)]
            mesh('Cabin side glazing',pts,[(0,1,2,3,4)],glass,root)
            curve('Window rubber gasket',pts+[pts[0]],.009,self.dark,root)
            curve('Painted window surround',[(x,y+side*.004,z+.006) for x,y,z in pts]+[(pts[0][0],pts[0][1]+side*.004,pts[0][2]+.006)],.006,self.white,root)
            # Door shutline and handle; remain attached to the airframe.
            curve('Cabin door shutline',[(-.91,side*.48,.16),(-.89,side*.49,-.20),(-.65,side*.47,-.32),(.35,side*.47,-.32),(.59,side*.49,-.13),(.55,side*.50,.12)],.002,self.dark,root)
            rod('Flush door handle',(-.62,side*.535,-.06),(-.47,side*.535,-.06),.011,self.metal,root,24)
            stripe=[]
            for x,z,w,h in [(-3.55,.04,.12,.14),(-2.8,.02,.21,.22),(-1.65,.015,.33,.29),(-1.02,.02,.46,.39),(-.45,.02,.55,.46),(.15,.02,.55,.46),(.55,-.02,.51,.40)]:
                for angle in (-.34,-.22):stripe.append((x,side*(w+.001)*math.cos(angle),z+h*math.sin(angle)))
            mesh('Flush navy fuselage stripe',stripe,[(2*i,2*i+1,2*i+3,2*i+2) for i in range(len(stripe)//2-1)],self.blue,root)
            # Rounded aerofoil section and actual movable trailing edge pieces.
            airfoil('Main wing formed leading box',side*.34,side*5.456,.725,-.43,.59,self.white,root,taper=.94,thickness=.10)
            for name,lo,hi in [('flap',.68,2.85),('aileron',2.89,5.40)]:
                hinge=bpy.data.objects.new(f'{name}_{side}',None);bpy.context.collection.objects.link(hinge);hinge.parent=root;hinge.location=(-.43,0,.59)
                airfoil('Separate '+name,side*lo,side*hi,0,-.335,0,self.white,hinge,taper=1,thickness=.065);self.controls[(name,side)]=hinge
                curve(name+' hinge gap',[(0,side*lo,.009),(0,side*hi,.009)],.002,self.dark,hinge)
                for y in np.linspace(lo+.15,hi-.15,3):box(name+' hinge bracket',(-.018,side*y,-.014),(.045,.045,.018),self.metal,hinge,.004)
            airfoil('Navy composite wing tip',side*5.27,side*5.456,.65,-.43,.596,self.blue,root,thickness=.10)
            # Streamlined strut with attachment shoes.
            a=Vector((.1,side*.46,-.29));b=Vector((-.07,side*3.15,.55));d=b-a
            o=box('Streamlined wing lift strut',(a+b)/2,(.085,.035,d.length),self.white,root,.015);o.rotation_euler=d.to_track_quat('Z','Y').to_euler()
            for pos in (a,b):box('Strut bolted attachment',pos,(.11,.07,.06),self.metal,root,.012)
        # Windshield spans sloping forward cabin; camera sits above this surface
        # at the unchanged external RGB mount, so no new cockpit obstruction.
        wind=material('Laminated front windscreen',(.13,.21,.24),.12,0);shader(wind).inputs['Coat Weight'].default_value=.65
        pts=[(.33,-.38,.40),(.33,.38,.40),(.80,.40,.10),(.80,-.40,.10)]
        mesh('Forward curved windscreen',pts,[(0,1,2,3)],wind,root)
        curve('Windshield bonded frame',pts+[pts[0]],.012,self.white,root)
        box('Anti glare instrument coaming',(.67,0,.04),(.18,.82,.10),self.dark,root,.035)
        airfoil('Horizontal tailplane',-1.5,1.5,-2.91,-3.52,.18,self.white,root,thickness=.065,taper=1)
        elevator=bpy.data.objects.new('Elevator hinge',None);bpy.context.collection.objects.link(elevator);elevator.parent=root;elevator.location=(-3.52,0,.18)
        airfoil('Separate elevator',-1.5,1.5,0,-.49,0,self.white,elevator,thickness=.05,taper=1);self.controls['elevator']=elevator
        # Rounded vertical stabilizer from elliptical cross-sections.
        fin=ring_shell('Formed vertical stabilizer',[(-3.72,.74,.035,.55),(-3.60,.76,.055,.57),(-3.40,.70,.055,.49),(-3.12,.33,.025,.14),(-3.02,.22,.012,.03)],self.blue,root,48)
        rud=bpy.data.objects.new('Rudder hinge',None);bpy.context.collection.objects.link(rud);rud.parent=root;rud.location=(-3.72,0,.2)
        box('Separate rounded rudder',(-.13,0,.51),(.26,.07,1.02),self.white,rud,.035);self.controls['rudder']=rud
        # Source-model wheel centres. No visual shift of tyre contact locations.
        cg=[sum(m*xyz[i] for m,xyz in [(1500,(41,0,36.5)),(180,(36,-14,24)),(100,(56,-112,59.4)),(100,(56,112,59.4))])/1880 for i in range(3)]
        for i,(x,y,z) in enumerate([(-6.8,0,-19.5),(58.2,-43,-15.5),(58.2,43,-15.5)]):
            pos=Vector(((cg[0]-x)*.0254,-(y-cg[1])*.0254,(z-cg[2])*.0254+.24))
            wheel=bpy.data.objects.new('Nose gear' if i==0 else 'Main gear '+str(i),None);bpy.context.collection.objects.link(wheel);wheel.parent=root;wheel.location=pos;self.wheels.append((wheel,pos.copy()))
            # Lathed tyre profile around its axle (body Y), with a real shoulder.
            vs=[];profile=[(-.095,.11),(-.10,.16),(-.082,.215),(-.052,.239),(.052,.239),(.082,.215),(.10,.16),(.095,.11)]
            for yy,rr in profile:
                for k in range(64):t=math.tau*k/64;vs.append((rr*math.sin(t),yy,rr*math.cos(t)))
            fs=[(j*64+k,j*64+(k+1)%64,(j+1)*64+(k+1)%64,(j+1)*64+k) for j in range(len(profile)-1) for k in range(64)]
            mesh('Rounded tread tyre',vs,fs,self.rubber,wheel,True)
            rod('Wheel hub',(0,-.103,0),(0,.103,0),.105,self.metal,wheel,48)
            for side in (-1,1):
                rod('Recessed hub centre',(0,side*.104,0),(0,side*.108,0),.05,self.dark,wheel,32)
                for k in range(6):
                    a=math.tau*k/6;rod('Wheel hub bolt',(.073*math.sin(a),side*.106,.073*math.cos(a)),(.073*math.sin(a),side*.109,.073*math.cos(a)),.008,self.metal,wheel,12)
            for yy in (-.045,0,.045):curve('Tyre tread channel',[(.2395*math.sin(t),yy,.2395*math.cos(t)) for t in np.linspace(0,math.tau,97)],.002,self.dark,wheel)
            if i==0:
                for side in (-1,1):curve('Nosewheel fork',[(0,side*.13,0),(-.09,side*.13,.21),(-.12,side*.07,.32)],.025,self.white,wheel)
                rod('Nose oleo lower',(-.12,0,.26),(-.12,0,.45),.034,self.metal,wheel,32)
                rod('Nose oleo housing',(-.12,0,.39),(-.12,0,.67),.045,self.white,wheel,32)
            else:
                side=1 if pos.y>0 else -1
                a=pos+Vector((.03,-side*.84,.76));b=pos+Vector((0,-side*.10,.06));d=b-a
                o=box('Flat spring main gear',(a+b)/2,(.12,.035,d.length),self.white,root,.012);o.rotation_euler=d.to_track_quat('Z','Y').to_euler()
                curve('Hydraulic brake line',[tuple(a+Vector((-.06,0,0))),tuple((a+b)/2+Vector((-.06,0,0))),tuple(b+Vector((-.06,0,0)))],.006,self.dark,root)
        # Static panel details deliberately limited to visible, manufactured parts.
        for side in (-1,1):
            for x in np.linspace(-2.8,-1.5,12):
                w=.21+(x+2.8)*.10
                rod('Tailcone skin rivet',(x,side*w,.08),(x,side*(w+.001),.08),.003,self.metal,root,8)

        # Fit optical openings, seal strips and paint to the actual interpolated
        # skin, instead of planar polygons cutting through a curved cabin.
        body=bpy.data.objects['Formed cabin and tailcone'];sections=np.array(body['formed_sections']).reshape(-1,4)
        def onskin(x,angle,side,offset=.003):
            z,w,h=[float(np.interp(x,sections[:,0],sections[:,i])) for i in (1,2,3)]
            return (x,side*(w+offset)*math.cos(angle),z+(h+offset)*math.sin(angle))
        for o in list(bpy.data.objects):
            if o.name.startswith(('Cabin side glazing','Window rubber gasket','Painted window surround','Flush navy fuselage stripe','Cabin door shutline')):bpy.data.objects.remove(o,do_unlink=True)
        window=material('R3 smoked aircraft glazing',(.025,.055,.065),.11,0);shader(window).inputs['Coat Weight'].default_value=.7
        for side in (-1,1):
            corners=[(-.86,.20),(.54,.20),(.28,.96),(-.67,.96)]
            vs=[];steps=20
            for j in range(steps+1):
                t=j/steps
                for k in range(steps+1):
                    u=k/steps;a=np.array(corners[0])*(1-u)+np.array(corners[1])*u;b=np.array(corners[3])*(1-u)+np.array(corners[2])*u;x,theta=a*(1-t)+b*t;vs.append(onskin(x,theta,side))
            fs=[(j*(steps+1)+k,j*(steps+1)+k+1,(j+1)*(steps+1)+k+1,(j+1)*(steps+1)+k) for j in range(steps) for k in range(steps)]
            mesh('Curved cabin window',vs,fs,window,root,True)
            boundary=[]
            for a,b in zip(corners,corners[1:]+corners[:1]):
                for t in np.linspace(0,1,20):
                    x,theta=np.array(a)*(1-t)+np.array(b)*t;boundary.append(onskin(x,theta,side,.005))
            curve('Bonded window seal',boundary+[boundary[0]],.008,self.dark,root)
            curve('Window division',[onskin(-.24,t,side,.01) for t in np.linspace(.20,.96,20)],.014,self.white,root)
            stripe=[]
            for x in np.linspace(-3.55,.55,160):
                for theta in (-.32,-.22):stripe.append(onskin(x,theta,side,.002))
            mesh('Painted flush navy stripe',stripe,[(2*i,2*i+1,2*i+3,2*i+2) for i in range(len(stripe)//2-1)],self.blue,root,True)
            boundary=[];corners=[(-.9,.18),(-.86,-.58),(.38,-.58),(.57,.18)]
            for a,b in zip(corners,corners[1:]):
                for t in np.linspace(0,1,30):
                    x,theta=np.array(a)*(1-t)+np.array(b)*t;boundary.append(onskin(x,theta,side,.002))
            curve('Fitted cabin door seam',boundary,.0016,self.dark,root)
        airfoil('Wing centre carry through fairing',-.40,.40,.725,-.43,.59,self.white,root,taper=1,thickness=.10)

        # Curved front glazing follows the cabin skin, avoiding intersections
        # between the former planar windshield and the rounded shell.
        for o in list(bpy.data.objects):
            if o.name.startswith(('Forward curved windscreen','Windshield bonded frame','Longitudinal cowl joint')):bpy.data.objects.remove(o,do_unlink=True)
        vs=[];steps=24
        for j in range(steps+1):
            x=.32+.49*j/steps
            for k in range(steps+1):vs.append(onskin(x,.62+(math.pi-1.24)*k/steps,1,.004))
        fs=[(j*(steps+1)+k,j*(steps+1)+k+1,(j+1)*(steps+1)+k+1,(j+1)*(steps+1)+k) for j in range(steps) for k in range(steps)]
        wind=mesh('Fitted curved windscreen',vs,fs,window,root,True)
        border=[onskin(.32,t,1,.007) for t in np.linspace(.62,math.pi-.62,40)]
        border += [onskin(x,math.pi-.62,1,.007) for x in np.linspace(.32,.81,20)]
        border += [onskin(.81,t,1,.007) for t in np.linspace(math.pi-.62,.62,40)]
        border += [onskin(x,.62,1,.007) for x in np.linspace(.81,.32,20)]
        curve('Fitted windshield frame',border+[border[0]],.009,self.white,root)
        cowl=np.array(bpy.data.objects['Removable upper and lower engine cowling']['formed_sections']).reshape(-1,4)
        for side in (-1,1):
            pts=[]
            for x in np.linspace(.86,1.73,70):
                z,w,h=[float(np.interp(x,cowl[:,0],cowl[:,i])) for i in (1,2,3)]
                pts.append((x,side*(w+.002)*math.cos(.42),z+(h+.002)*math.sin(.42)))
            curve('Fitted cowl service seam',pts,.0015,self.dark,root)
