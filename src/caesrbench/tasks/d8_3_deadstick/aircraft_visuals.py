"""Detailed-v1 shared scene for recorded review and live RGB; no dynamics or guidance.

World is north/left/up; aircraft local frame is forward/left/up. Ground landmarks
are static paint/materials on the existing flat terrain, not collision obstacles.
"""
import math, random
import bpy
from mathutils import Matrix, Vector

from visual_config import VERSION,CAMERAS,LANDMARKS

def material(name,color,rough=.6,metal=0):
    m=bpy.data.materials.new(name);m.diffuse_color=(*color,1);m.use_nodes=True
    bs=m.node_tree.nodes.get('Principled BSDF');bs.inputs['Base Color'].default_value=(*color,1);bs.inputs['Roughness'].default_value=rough;bs.inputs['Metallic'].default_value=metal
    return m

def noise_material(name,a,b,scale,detail=3,bump=.03):
    m=material(name,a);n=m.node_tree.nodes;l=m.node_tree.links;bs=n.get('Principled BSDF')
    tex=n.new('ShaderNodeTexCoord');noise=n.new('ShaderNodeTexNoise');noise.inputs['Scale'].default_value=scale;noise.inputs['Detail'].default_value=detail
    l.new(tex.outputs['Object'],noise.inputs['Vector']);r=n.new('ShaderNodeValToRGB');r.color_ramp.elements[0].position=.15;r.color_ramp.elements[0].color=(*a,1);r.color_ramp.elements[1].position=.85;r.color_ramp.elements[1].color=(*b,1)
    l.new(noise.outputs['Fac'],r.inputs[0]);l.new(r.outputs['Color'],bs.inputs['Base Color'])
    if 'grass' in name.lower() or 'parcel' in name.lower():
        finecolor=n.new('ShaderNodeTexNoise');finecolor.inputs['Scale'].default_value=.65;finecolor.inputs['Detail'].default_value=2;l.new(tex.outputs['Object'],finecolor.inputs['Vector'])
        grain=n.new('ShaderNodeValToRGB');grain.color_ramp.elements[0].color=(.32,.38,.27,1);grain.color_ramp.elements[1].color=(1,1,1,1);l.new(finecolor.outputs['Fac'],grain.inputs[0])
        multiply=n.new('ShaderNodeMixRGB');multiply.blend_type='MULTIPLY';multiply.inputs[0].default_value=.65;l.new(r.outputs['Color'],multiply.inputs[1]);l.new(grain.outputs['Color'],multiply.inputs[2]);l.new(multiply.outputs[0],bs.inputs['Base Color'])
    if bump:
        fine=n.new('ShaderNodeTexNoise');fine.inputs['Scale'].default_value=8;l.new(tex.outputs['Object'],fine.inputs['Vector']);bu=n.new('ShaderNodeBump');bu.inputs['Strength'].default_value=.22;bu.inputs['Distance'].default_value=bump;l.new(fine.outputs['Fac'],bu.inputs['Height']);l.new(bu.outputs[0],bs.inputs['Normal'])
    return m

def mesh(name,verts,faces,mat,parent=None,smooth=False):
    me=bpy.data.meshes.new(name);me.from_pydata(verts,[],faces);me.update();o=bpy.data.objects.new(name,me);bpy.context.collection.objects.link(o);o.data.materials.append(mat)
    if parent:o.parent=parent
    if smooth:
        for p in me.polygons:p.use_smooth=True
    return o

def box(name,loc,size,mat,parent=None,bevel=0):
    bpy.ops.mesh.primitive_cube_add(size=1,location=loc);o=bpy.context.object;o.name=name;o.dimensions=size;bpy.ops.object.transform_apply(location=False,rotation=False,scale=True);o.data.materials.append(mat)
    if parent:o.parent=parent
    if bevel:
        m=o.modifiers.new('Soft manufactured edges','BEVEL');m.width=bevel;m.segments=3;o.modifiers.new('Weighted normals','WEIGHTED_NORMAL')
    return o

def rod(name,a,b,r,mat,parent=None,vertices=16):
    a,b=Vector(a),Vector(b);d=b-a;bpy.ops.mesh.primitive_cylinder_add(vertices=vertices,radius=r,depth=d.length,location=(a+b)/2);o=bpy.context.object;o.name=name;o.rotation_euler=d.to_track_quat('Z','Y').to_euler();o.data.materials.append(mat)
    if parent:o.parent=parent
    for p in o.data.polygons:p.use_smooth=True
    return o

def paint(name,x,y,sx,sy,mat,z=.025):
    return mesh(name,[(x-sx/2,y-sy/2,z),(x+sx/2,y-sy/2,z),(x+sx/2,y+sy/2,z),(x-sx/2,y+sy/2,z)],[(0,1,2,3)],mat)

def text(name,body,loc,size,mat,rotation=0,parent=None,scale=(1,1,1)):
    curve=bpy.data.curves.new(name,'FONT');curve.body=body;curve.align_x='CENTER';curve.align_y='CENTER';curve.size=size;curve.resolution_u=8
    o=bpy.data.objects.new(name,curve);bpy.context.collection.objects.link(o);o.location=loc;o.rotation_euler[2]=rotation;o.scale=scale;o.data.materials.append(mat)
    if parent:o.parent=parent
    return o

def loft(name,rings,mat,parent,glass=None):
    count=40;verts=[]
    for x,y,z,ry,rz in rings:
        verts.extend((x,y+ry*math.cos(2*math.pi*j/count),z+rz*math.sin(2*math.pi*j/count)) for j in range(count))
    faces=[];windows=[]
    for i in range(len(rings)-1):
        for j in range(count):
            faces.append((i*count+j,i*count+(j+1)%count,(i+1)*count+(j+1)%count,(i+1)*count+j))
            midx=(rings[i][0]+rings[i+1][0])/2;theta=2*math.pi*(j+.5)/count
            windows.append(glass is not None and -.7<midx<.8 and math.sin(theta)>.28 and (midx>.35 or math.sin(theta)<.90))
    faces.extend((tuple(reversed(range(count))),tuple((len(rings)-1)*count+j for j in range(count))))
    o=mesh(name,verts,faces,mat,parent,True)
    if glass:
        o.data.materials.append(glass)
        for p,is_window in zip(o.data.polygons,windows):p.material_index=int(is_window)
    return o

def wing_panel(name,y0,y1,leading,trailing,z,mat,parent,tip_leading=None,tip_trailing=None):
    # Rounded, thin airfoil loft matching the original span/chord/height envelope.
    vs=[];n=24
    for y,le,te in ((y0,leading,trailing),(y1,tip_leading if tip_leading is not None else leading,tip_trailing if tip_trailing is not None else trailing)):
        for j in range(n):
            a=2*math.pi*j/n;u=(1-math.cos(a))/2
            vs.append((le+(te-le)*u,y,z+.053*math.sin(a)*(1-.65*u)))
    fs=[(j,(j+1)%n,n+(j+1)%n,n+j) for j in range(n)]+[tuple(reversed(range(n))),tuple(range(n,2*n))]
    return mesh(name,vs,fs,mat,parent,True)

class DetailedScene:
    def __init__(self,camera_names=('forward','downward','review')):
        assert bpy.app.version[:3]==(4,5,3),bpy.app.version_string
        bpy.ops.wm.read_factory_settings(use_empty=True)
        self.scene=s=bpy.context.scene;s.render.engine='BLENDER_EEVEE_NEXT';s.eevee.taa_render_samples=32;s.render.resolution_percentage=100;s.render.image_settings.file_format='PNG';s.render.film_transparent=False
        s.view_settings.view_transform='AgX';s.view_settings.look='AgX - Medium High Contrast';s.view_settings.exposure=.25
        world=bpy.data.worlds.new('Clear late morning');s.world=world;world.use_nodes=True;n=world.node_tree.nodes;l=world.node_tree.links;bg=n.get('Background')
        sky=n.new('ShaderNodeTexSky');sky.sky_type='NISHITA';sky.sun_elevation=math.radians(38);sky.sun_rotation=math.radians(125);sky.air_density=1.0;sky.dust_density=.45;sky.ozone_density=1;sky.sun_disc=False;l.new(sky.outputs['Color'],bg.inputs['Color']);bg.inputs['Strength'].default_value=.22
        bpy.ops.object.light_add(type='SUN',location=(0,0,1000));sun=bpy.context.object;sun.name='Morning sun';sun.rotation_euler=(math.radians(38),math.radians(-25),math.radians(-30));sun.data.energy=2.6;sun.data.angle=math.radians(2)
        self.white=material('Warm white enamel',(.79,.83,.84),.29,.16);self.blue=material('Midnight blue enamel',(.018,.067,.11),.28,.32);self.gold=material('Ochre livery',(.72,.32,.06),.4,.18)
        self.rubber=noise_material('Rubber sidewall',(.012,.015,.018),(.038,.042,.043),12,bump=.002)
        self.metal=material('Brushed aluminium',(.45,.5,.53),.27,.75);self.dark=material('Cockpit matte graphite',(.018,.025,.028),.85)
        self.glass=material('Transparent glazing',(.19,.32,.39),.12,.05);bs=self.glass.node_tree.nodes.get('Principled BSDF');bs.inputs['Alpha'].default_value=.04;self.glass.surface_render_method='DITHERED';self.glass.diffuse_color=(.19,.32,.39,.04)
        self.root=bpy.data.objects.new('Aircraft actual CG',None);bpy.context.collection.objects.link(self.root)
        self.wheels=[];self.controls={};self.ground();self.aircraft();self.cameras={}
        for name in camera_names:
            bpy.ops.object.camera_add();cam=bpy.context.object;cam.name=name;cam.data.clip_start=.035;cam.data.clip_end=30000;self.cameras[name]=cam
            if name in CAMERAS:
                cam.parent=self.root;cam.data.lens=18;cam.data.sensor_width=36;cam.location=CAMERAS[name][0];cam.rotation_euler=Vector(CAMERAS[name][1]).to_track_quat('-Z','Y').to_euler()
            else:cam.data.lens=46;cam.data.sensor_width=36
    def ground(self):
        white=noise_material('Weathered white runway paint',(.62,.65,.60),(.96,.96,.86),1.3,bump=0)
        yellow=material('Yellow airfield paint',(.96,.55,.035),.85);charcoal=material('Dark survey pad',(.035,.045,.04),.9)
        grass=noise_material('Ground soil and grass',(.09,.13,.035),(.31,.37,.105),.018,4,.035)
        rng=random.Random(83031)
        palette=[((.10,.18,.025),(.22,.30,.06)),((.20,.19,.045),(.36,.30,.09)),((.065,.13,.025),(.17,.25,.05)),((.22,.15,.035),(.38,.27,.08))]
        field_mats=[noise_material('Grass parcel '+str(i),a,b,.035,3,.02) for i,(a,b) in enumerate(palette)]
        verge=noise_material('Mown airfield grass',(.12,.21,.035),(.26,.36,.07),.025,3,.015)
        asphalt=noise_material('Aggregate asphalt',(.025,.032,.036),(.07,.08,.09),.16,4,.012)
        dirt=noise_material('Unmarked service dirt road',(.25,.14,.065),(.46,.31,.17),.12,4,.018)
        apron=noise_material('Concrete service apron',(.23,.24,.21),(.40,.40,.34),.07,3,.008)
        # A single non-overlapping tiled mesh. Layering kilometre-scale planes only
        # millimetres apart loses the runway at oblique views due to depth precision.
        mats=[grass,*field_mats,verge,asphalt,apron,charcoal,dirt]
        regions=[(-135,1035,-120,120,5),(355,585,90,210,7),(416,434,20,120,6),
                 (-2250,2250,-852.25,-847.75,9),(-1552.25,-1547.75,-1500,1500,9),(0,900,-20,20,6)]
        regions += [(q['north_m']-12,q['north_m']+12,-q['east_m']-12,-q['east_m']+12,8) for q in LANDMARKS]
        xs=sorted(set([-12000,12000,*range(-2800,3201,200),*(v for r in regions for v in r[:2])]))
        ys=sorted(set([-12000,12000,*range(-2600,2801,200),*(v for r in regions for v in r[2:4])]))
        vertices=[];faces=[];indices=[]
        colors={(ix,iy):rng.randrange(1,5) for ix in range(-14,16) for iy in range(-13,14)}
        for x0,x1 in zip(xs,xs[1:]):
            for y0,y1 in zip(ys,ys[1:]):
                x,y=(x0+x1)/2,(y0+y1)/2;mi=colors.get((math.floor(x/200),math.floor(y/200)),0)
                for xa,xb,ya,yb,idx in regions:
                    if xa<x<xb and ya<y<yb:mi=idx
                k=len(vertices);vertices.extend([(x0,y0,0),(x1,y0,0),(x1,y1,0),(x0,y1,0)]);faces.append((k,k+1,k+2,k+3));indices.append(mi)
        ground=mesh('Continuous flat airfield and parcels',vertices,faces,mats[0])
        for m in mats[1:]:ground.data.materials.append(m)
        for poly,idx in zip(ground.data.polygons,indices):poly.material_index=idx
        mow=noise_material('Mown grass bands',(.13,.22,.035),(.24,.33,.07),.12,3,.01)
        for x in range(-100,1000,24):
            for side in (-1,1):paint('Mowing band',x,side*73,12,94,mow,.04)
        for y in (-19.2,19.2):paint('Runway edge',450,y,898,.45,white,.03)
        for x in range(100,830,40):paint('Runway centreline',x,0,24,.75,white,.032)
        for x in (10,890):
            for y in (-15,-11,-7,7,11,15):paint('Threshold piano key',x,y,18,1.7,white,.035)
        # Planar text up-vector points north at the southern threshold, south at the northern end.
        text('Runway designation northbound','36',(44,0,.04),9,white,-math.pi/2,scale=(1,1.6,1))
        text('Runway designation southbound','18',(856,0,.04),9,white,math.pi/2,scale=(1,1.6,1))
        for x in (80,300):
            paint('Exact touchdown boundary',x,0,1.1,37,yellow,.044)
            for side in (-1,1):
                paint('Boundary shoulder checker',x,side*28,12,12,charcoal,.025)
                for i in (-1,1):
                    for j in (-1,1):
                        if i==j:paint('Shoulder checker white',x+i*3,side*28+j*3,6,6,yellow,.035)
        for x in (120,220):
            for y in (-8,8):paint('Touchdown aiming bars',x,y,22,2.5,white,.037)
        for x in range(0,901,100):
            for side in (-1,1):
                paint('Distance ground plaque',x,side*45,12,18,charcoal,.025)
                text('Distance in metres',str(x),(x,side*45,.04),5.8,white,-math.pi/2)
        # Static surveyed ground references, independent of trajectory and chosen solution.
        for lm in LANDMARKS:
            x,y=lm['north_m'],-lm['east_m'];# Survey pads are already cut into the ground mesh.
            paint('Survey north arm',x,y,18,1,white,.028);paint('Survey east arm',x,y,1,18,white,.028)
            text('Survey ID '+lm['id'],lm['id'],(x+7,y+6,.035),4.5,white,-math.pi/2)
        # Flat apron paint does not create new solid obstacles.
        for x in (390,430,470,510,550):
            paint('Stand centre',x,150,.25,45,yellow,.025);paint('Stand stop',x,170,14,.35,yellow,.025)
        for y in range(20,180,15):paint('Taxi centreline',425,y,.28,12,yellow,.028)
        for x in range(0,901,30):
            for side in (-1,1):paint('Inset runway edge reflector',x,side*20.5,.55,.55,white,.038)
    def aircraft(self):
        root=self.root;white=self.white;blue=self.blue
        rings=[(-3.9,0,.02,.055,.06),(-3.4,0,-.015,.14,.15),(-2.6,0,-.06,.22,.23),(-1.55,0,-.02,.36,.31),(-.95,0,.015,.51,.44),(-.35,0,.015,.55,.48),(.35,0,.015,.54,.47),(.8,0,-.10,.50,.36),(1.12,0,-.24,.47,.27),(1.65,0,-.25,.35,.22),(1.85,0,-.25,.19,.16)]
        loft('Riveted tapered fuselage',rings,white,root,self.glass)
        # Narrow side stripes, doors and window frames follow the cabin instead of opaque blocks.
        for side in (-1,1):
            mesh('Swept blue fuselage stripe',[(x,side*y,z) for x,y,z in [(1.65,.355,-.25),(.6,.525,-.21),(-.9,.515,-.18),(-3.5,.115,-.01),(-2.4,.245,-.14),(-.9,.52,-.29),(.6,.53,-.31),(1.65,.36,-.32)]],[tuple(range(8))],blue,root)
            rod('Cabin door rear frame',(-.72,side*.52,-.29),(-.72,side*.49,.38),.013,white,root)
            rod('Cabin door front frame',(.7,side*.49,-.27),(.48,side*.49,.40),.013,white,root)
            rod('Door sill',(-.72,side*.53,-.08),(.66,side*.52,-.08),.015,white,root)
            rod('Door handle',(-.45,side*.555,-.14),(-.28,side*.555,-.14),.012,self.metal,root)
            rod('Wing brace',(.18,side*.48,-.32),(-.08,side*3.15,.55),.026,white,root)
            rod('Windshield slender pillar',(.87,side*.46,.02),(.48,side*.47,.43),.008,self.dark,root)
        box('Anti glare instrument panel',(.70,0,-.10),(.18,1.0,.18),self.dark,root,.055)
        # Main wing retains original 10.912 m span and 1.49 m maximum chord.
        for side in (-1,1):
            wing_panel('Main wing leading section',0,side*5.456,.725,-.43,.59,white,root,tip_leading=.53,tip_trailing=-.43)
            for name,lo,hi in [('flap',.68,2.85),('aileron',2.89,5.40)]:
                hinge=bpy.data.objects.new(f'{name}_{side}',None);bpy.context.collection.objects.link(hinge);hinge.parent=root;hinge.location=(-.43,0,.59)
                wing_panel(name,side*lo,side*hi,0,-.335,0,white,hinge);self.controls[(name,side)]=hinge
            # Wingtip color panels and a small navigation lamp; not task guidance.
            wing_panel('Blue wing tip',side*5.25,side*5.456,.54,-.425,.592,blue,root,tip_leading=.53)
            rod('Wing leading seam',(.72,side*.6,.596),(.54,side*5.3,.596),.003,self.metal,root,8)
        wing_panel('Horizontal stabilizer',-1.5,1.5,-2.91,-3.52,.18,white,root)
        elevator=bpy.data.objects.new('Elevator hinge',None);bpy.context.collection.objects.link(elevator);elevator.parent=root;elevator.location=(-3.52,0,.18)
        wing_panel('Elevator',-1.5,1.5,0,-.49,0,white,elevator);self.controls['elevator']=elevator
        mesh('Vertical stabilizer',[(-3.02,-.045,.2),(-3.45,-.045,1.35),(-3.72,-.045,1.35),(-3.72,-.045,.2),(-3.02,.045,.2),(-3.45,.045,1.35),(-3.72,.045,1.35),(-3.72,.045,.2)],[(0,1,2,3),(4,7,6,5),(0,4,5,1),(1,5,6,2),(2,6,7,3)],blue,root,True)
        rud=bpy.data.objects.new('Rudder hinge',None);bpy.context.collection.objects.link(rud);rud.parent=root;rud.location=(-3.72,0,.2)
        mesh('Rudder',[(-.01,-.035,0),(-.01,-.035,1.13),(-.28,-.035,.95),(-.28,-.035,.0),(-.01,.035,0),(-.01,.035,1.13),(-.28,.035,.95),(-.28,.035,0)],[(0,1,2,3),(4,7,6,5),(1,5,6,2),(2,6,7,3)],white,rud,True);self.controls['rudder']=rud
        # Cowling and spinner retained; propeller blades omitted for RGB visibility.
        # Visual-only simplification: the unpowered flight dynamics are unchanged.
        loft('Spinner',[(1.84,0,-.25,.13,.13),(2.00,0,-.25,.105,.105),(2.10,0,-.25,.01,.01)],self.metal,root)
        for side in (-1,1):
            box('Cooling inlet',(1.73,side*.18,-.21),(.012,.16,.10),self.dark,root,.025)
            rod('Exhaust',(1.1,side*.25,-.44),(.9,side*.29,-.56),.026,self.metal,root)
        cg=[sum(m*xyz[i] for m,xyz in [(1500,(41,0,36.5)),(180,(36,-14,24)),(100,(56,-112,59.4)),(100,(56,112,59.4))])/1880 for i in range(3)]
        for i,(x,y,z) in enumerate([(-6.8,0,-19.5),(58.2,-43,-15.5),(58.2,43,-15.5)]):
            pos=Vector(((cg[0]-x)*.0254,-(y-cg[1])*.0254,(z-cg[2])*.0254));assembly=bpy.data.objects.new(f'Wheel assembly {i}',None);bpy.context.collection.objects.link(assembly);assembly.parent=root;assembly.location=pos+Vector((0,0,.17));self.wheels.append((assembly,assembly.location.copy()))
            bpy.ops.mesh.primitive_torus_add(major_segments=32,minor_segments=12,major_radius=.12,minor_radius=.05,location=(0,0,0),rotation=(math.pi/2,0,0));t=bpy.context.object;t.name='Treaded tyre';t.parent=assembly;t.data.materials.append(self.rubber)
            for poly in t.data.polygons:poly.use_smooth=True
            rod('Wheel hub',(0,-.065,0),(0,.065,0),.081,self.metal,assembly,24)
            rod('Suspension fork',(0,0,.03),(0,0,.43),.032,self.metal,assembly)
            anchor=(.9,0,-.37) if i==0 else (-.1,0,-.35)
            rod('Gear leg',anchor,tuple(pos+Vector((0,0,.34))),.032,white,root)
        # Panel rivets and wing rib seams are geometric detail, not UI overlays.
        for side in (-1,1):
            for x in (-.6,-.35,-.1,.15,.4):rod('Door rivet',(x,side*.54,-.30),(x,side*.545,-.30),.006,self.metal,root,8)
    def pose(self,s):
        phi,theta,psi=s['phi'],s['theta'],s['psi'];cr,sr,cp,sp,cy,sy=math.cos(phi),math.sin(phi),math.cos(theta),math.sin(theta),math.cos(psi),math.sin(psi)
        R=Matrix(((cp*cy,sr*sp*cy-cr*sy,cr*sp*cy+sr*sy),(cp*sy,sr*sp*sy+cr*cy,cr*sp*sy-sr*cy),(-sp,sr*cp,cr*cp)));D=Matrix(((1,0,0),(0,-1,0),(0,0,-1)))
        self.root.location=(s['x'],-s['y'],s['h']);self.root.rotation_euler=(D@R@D).to_euler()
        act=s.get('actuator',[0,0,0,0,0,0]);a,e,r=act[:3]
        # Source XML asymmetric aerosurface_scale, with its exact 0.01745 conversion.
        aileron=a*(15 if a>=0 else 20)*.01745;elevator=e*(23 if e>=0 else 28)*.01745;rudder=r*16*.01745
        self.controls[('aileron',1)].rotation_euler[1]=-aileron;self.controls[('aileron',-1)].rotation_euler[1]=aileron
        for side in (-1,1):self.controls[('flap',side)].rotation_euler[1]=-math.radians(s.get('flap_deg',0))
        self.controls['elevator'].rotation_euler[1]=-elevator;self.controls['rudder'].rotation_euler[2]=-rudder
        for i,(o,base) in enumerate(self.wheels):
            o.location=base+Vector((0,0,s.get('gear_compression_m',[0,0,0])[i]));o.rotation_euler[2]=math.radians(act[2]*10) if i==0 else 0
        if 'review' in self.cameras:
            cam=self.cameras['review'];cam.location=self.root.location+Vector((-23,17,10));target=self.root.location+Vector((2,0,.1));cam.rotation_euler=(target-cam.location).to_track_quat('-Z','Y').to_euler()
    def render(self,name,path):
        s=self.scene;s.camera=self.cameras[name];s.render.resolution_x=1280 if name=='review' else 800;s.render.resolution_y=720 if name=='review' else 450;s.render.filepath=str(path);bpy.ops.render.render(write_still=True)
