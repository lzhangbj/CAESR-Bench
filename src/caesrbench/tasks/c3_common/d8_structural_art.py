"""R2 construction meshes. Blender-only, original artwork, fixed task envelopes.

The first iteration changed finish, not construction. This module replaces
large visible surfaces with explicitly assembled components. No physics imports.
"""
import math
import json
from collections import defaultdict


class Builder:
    def __init__(self, bpy, scene, bodies):
        self.bpy, self.scene, self.bodies = bpy, scene, bodies
        self.objects = []
        self.audit = []

    def mat(self, name, color, metal=0, rough=.4):
        m = self.bpy.data.materials.new('r2 '+name); m.use_nodes = True
        p = m.node_tree.nodes['Principled BSDF']
        p.inputs['Base Color'].default_value = (*color, 1)
        p.inputs['Metallic'].default_value = metal
        p.inputs['Roughness'].default_value = rough
        return m

    def mesh(self, name, vertices, faces, mat, parent=None, bevel=0):
        bpy = self.bpy
        data = bpy.data.meshes.new('r2 '+name)
        data.from_pydata(vertices, [], faces); data.update()
        obj = bpy.data.objects.new('r2 '+name, data); self.scene.collection.objects.link(obj)
        obj.parent = parent; data.materials.append(mat)
        if bevel:
            mod = obj.modifiers.new('formed edge', 'BEVEL'); mod.width = bevel; mod.segments = 3
            mod = obj.modifiers.new('face normals', 'WEIGHTED_NORMAL'); mod.keep_sharp = True
            bpy.context.view_layer.objects.active = obj
            for mod in list(obj.modifiers): bpy.ops.object.modifier_apply(modifier=mod.name)
        self.objects.append(obj)
        self.audit.append(dict(name=obj.name, parent=parent.name if parent else None,
                               vertices=len(data.vertices), bevel_m=bevel))
        return obj

    def box(self, name, center, size, mat, parent=None, bevel=0):
        x,y,z = center; a,b,c = [v/2 for v in size]
        return self.mesh(name, [(x+i*a,y+j*b,z+k*c) for i,j,k in
                               [(-1,-1,-1),(-1,-1,1),(-1,1,-1),(-1,1,1),(1,-1,-1),(1,-1,1),(1,1,-1),(1,1,1)]],
                         [(0,4,6,2),(1,3,7,5),(0,1,5,4),(2,6,7,3),(0,2,3,1),(4,5,7,6)], mat,parent,bevel)

    def rod(self, name, a, b, radius, mat, parent=None, sides=24):
        from mathutils import Vector
        a,b = Vector(a),Vector(b); q=(b-a).to_track_quat('Z','Y')
        vertices = [tuple(p+q@Vector((radius*math.cos(j*math.tau/sides),radius*math.sin(j*math.tau/sides),0)))
                    for p in (a,b) for j in range(sides)]
        faces=[(j,(j+1)%sides,(j+1)%sides+sides,j+sides) for j in range(sides)]
        faces += [tuple(reversed(range(sides))),tuple(range(sides,2*sides))]
        obj=self.mesh(name,vertices,faces,mat,parent)
        for face in obj.data.polygons[:sides]:face.use_smooth=True
        return obj

    def bounds(self, obj):
        from mathutils import Vector
        self.bpy.context.view_layer.update()
        pts=[obj.matrix_local@Vector(p) for p in obj.bound_box]
        return [min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]

    def hide(self, obj):
        obj.hide_render = True

    def finish(self, task):
        # Merge only our new static parts, within one real rigid body's frame.
        # Dynamic links, original camera/geometry bindings and labels remain intact.
        bpy=self.bpy; groups=defaultdict(list)
        for obj in self.objects:groups[obj.parent].append(obj)
        for parent, objects in groups.items():
            if len(objects)<2:continue
            bpy.ops.object.select_all(action='DESELECT')
            for obj in objects:obj.select_set(True)
            bpy.context.view_layer.objects.active=objects[0];bpy.ops.object.join()
            objects[0].name='r2 assembled '+(parent.name if parent else 'world')
        self.scene['d8_r2_construction']=json.dumps(self.audit)
        self.scene['d8_visual_revision']='structural-rebuild-r2-'+task


def vestibule(bpy, scene, bodies):
    b=Builder(bpy,scene,bodies)
    steel=b.mat('brushed architectural steel',(.38,.42,.44),.8,.3)
    trim=b.mat('folded frame enamel',(.18,.215,.22),.15,.34)
    seal=b.mat('jamb joint and seals',(.025,.032,.034),0,.7)
    wood=bpy.data.materials['v1_oak_laminate']
    # R1's applied rectangles and floating lintel case are superseded by assembled
    # doors and a frame-integrated closer cover. No decorative kinematic linkage.
    for o in list(scene.objects):
        if o.name.startswith(('v2_frame_','v2_header_','v2_closer_','r1 lever spindle backing',
                              'r1 escutcheon','r1 pushbar mounting')):o.hide_render=True
    for i,direction in ((1,-1),(2,1)):
        panel=bpy.data.objects[f'door{i}_panel']; parent=panel.parent
        lo,hi=b.bounds(panel);b.hide(panel)
        y0,y1=lo[1],hi[1];z0,z1=lo[2],hi[2]
        mid=(y0+y1)/2; width=y1-y0
        # Solid-lipped wood leaf. Stiles/rails have real mitred-sized assembly
        # breaks, with a shallow inset centre, all within the old 40mm leaf.
        for y in (y0+.035,y1-.035):
            b.box(f'door{i} hardwood edge stile',(0,y,(z0+z1)/2),(.04,.07,z1-z0),wood,parent,.001)
        for z,h in ((z0+.13,.26),(z1-.055,.11)):
            b.box(f'door{i} cross rail',(0,mid,z),(.04,width-.14,h),wood,parent,.001)
        b.box(f'door{i} inset veneered field',(0,mid,(z0+.26+z1-.11)/2),
              (.037,width-.142,z1-z0-.372),wood,parent,.001)
        # Kickplate is now a manufactured sheet with folded edge return, rather
        # than a color mask that follows every piece's generated coordinates.
        for face in (-1,1):
            b.box(f'door{i} kick sheet',(face*.02005,mid,z0+.125),(.0003,width-.025,.23),steel,parent,.0001)
            for y in (y0+.03,y1-.03):
                for z in (z0+.025,z0+.225):
                    b.rod('countersunk kick screw',(face*.0201,y,z),(face*.02025,y,z),.002,seal,parent,12)
        # Edge lock face sits within the unchanged free edge; it does not invent
        # a latch protrusion or change the simulated latch/interlock mechanism.
        free=y0 if direction<0 else y1
        b.box(f'door{i} edge lock face',(0,free-direction*.0001,1),(.033,.0002,.20),steel,parent,.0001)
        if i==1:
            # A circular rose and collar fit the existing physical spindle.
            b.rod('handle rose',(-.0201,-.91,1),(-.0204,-.91,1),.032,steel,parent,48)
            handle=bodies['handle1']
            b.rod('handle spindle end sleeve',(.039,0,0),(.059,0,0),.0119,steel,handle,32)
            for z in (.978,1.022):b.rod('rose screw',(-.0204,-.91,z),(-.0206,-.91,z),.0016,seal,parent,12)
        else:
            for y in (.17,.83):
                b.box('pushbar fixed base',(-.0202,y,1),(.0004,.065,.15),steel,parent,.0002)
                for z in (.94,1.06):b.rod('pushbar base screw',(-.0204,y,z),(-.0206,y,z),.002,seal,parent,12)
            bar=bodies['bar2']
            for y in (-.33,.33):
                b.rod('pushbar sliding guide sleeve',(.023,y,0),(.048,y,0),.0119,steel,bar,32)
        # Frame reconstruction: retain outer wall and doorway extent. The frame
        # has a shallow <=2mm rebate, not a new obstacle inside the clear opening.
        for side in ('left','right'):
            wall=bpy.data.objects[f'wall{i}_{side}'];low,high=b.bounds(wall);b.hide(wall)
            positive=(low[1]+high[1])>0; sign=1 if positive else -1
            inner=low[1] if positive else high[1]; outer=high[1] if positive else low[1]
            cy=(inner+sign*.08+outer)/2; wy=abs(outer-inner)-.08
            b.box('wall field',((low[0]+high[0])/2,cy,(low[2]+high[2])/2),
                  (high[0]-low[0],wy,high[2]-low[2]),wall.data.materials[0],wall.parent)
            for offset,width,depth in ((.009,.018,.096),(.034,.032,.098),(.065,.03,.100)):
                b.box(f'door{i} folded jamb step',((low[0]+high[0])/2,inner+sign*offset,1.05),
                      (depth,width,2.10),trim,wall.parent,.0007)
            # Wall above the frame retains the original opaque extent.
            b.box('jamb overwall',((low[0]+high[0])/2,inner+sign*.04,2.25),(.1,.08,.3),wall.data.materials[0],wall.parent)
        lintel=bpy.data.objects[f'wall{i}_lintel'];low,high=b.bounds(lintel)
        x=(low[0]+high[0])/2
        for face in (-1,1):
            b.box('frame head facing',(x+face*.0501,0,2.14),(.0003,1.,.08),trim,lintel.parent,.0001)
            b.box('frame closer service cover',(x+face*.0503,.24,2.19),(.0003,.27,.075),steel,lintel.parent,.0001)
    # Keep wood grain in the door's physical coordinates across assembled parts.
    # Existing kickplate color masking used Generated coordinates and is removed.
    for i in (1,2):
        mat=wood.copy();mat.name=f'r2 continuous door{i} veneer'
        nodes=mat.node_tree.nodes;links=mat.node_tree.links;p=nodes['Principled BSDF']
        tex=next(n for n in nodes if n.type=='TEX_IMAGE')
        coord=nodes.new('ShaderNodeTexCoord')
        sep=nodes.new('ShaderNodeSeparateXYZ');comb=nodes.new('ShaderNodeCombineXYZ')
        links.new(coord.outputs['Object'],sep.inputs[0]);links.new(sep.outputs['Y'],comb.inputs['X']);links.new(sep.outputs['Z'],comb.inputs['Y'])
        links.new(comb.outputs[0],tex.inputs['Vector']);links.new(tex.outputs['Color'],p.inputs['Base Color'])
        for link in list(p.inputs['Metallic'].links):links.remove(link)
        p.inputs['Metallic'].default_value=0
        tex.extension='REPEAT';tex.projection='FLAT'
        for obj in b.objects:
            if obj.parent==bodies[f'door{i}'] and obj.data.materials[0]==wood:obj.data.materials[0]=mat
    b.finish('d85')


def lift(bpy, scene, bodies):
    b=Builder(bpy,scene,bodies)
    paper=b.mat('kraft fibreboard',(.40,.235,.105),0,.86)
    cut=b.mat('compressed cardboard edge',(.22,.12,.052),0,.9)
    tape=b.mat('packing tape',(.49,.32,.16),0,.28)
    paint=bpy.data.materials['Rack powder coat']
    steel=b.mat('rack zinc hardware',(.38,.41,.42),.78,.33)
    recess=b.mat('pressed slot interior',(.022,.033,.035),.2,.56)
    o=bpy.data.objects['load_surface'];lo,hi=b.bounds(o);b.hide(o);parent=o.parent
    x0,y0,z0=lo;x1,y1,z1=hi;cx=(x0+x1)/2;cy=(y0+y1)/2;cz=(z0+z1)/2
    # Six separate panels, two long top flaps, and physically thin tape. The
    # closed rigid carton keeps its original outer size, mass and convex hull.
    b.box('carton bottom',(cx,cy,z0+.0015),(x1-x0,y1-y0,.003),paper,parent,.0006)
    for x in (x0+.0015,x1-.0015):
        b.box('carton side panel',(x,cy,cz),(.003,y1-y0,z1-z0-.003),paper,parent,.0008)
    for y in (y0+.0015,y1-.0015):
        b.box('carton folded end',(cx,y,cz),(x1-x0-.006,.003,z1-z0-.003),paper,parent,.0008)
    b.box('inner folded flaps',(cx,cy,z1-.003),(x1-x0-.004,y1-y0-.004,.002),cut,parent,.0002)
    for left,right in ((x0+.001,cx-.0006),(cx+.0006,x1-.001)):
        b.box('outer top flap',((left+right)/2,cy,z1-.001),(right-left,y1-y0-.003,.002),paper,parent,.0006)
    b.box('top sealing tape',(cx,cy,z1+.00006),(.045,y1-y0-.001,.00012),tape,parent,.00004)
    for y,sgn in ((y0,-1),(y1,1)):
        b.box('tape folded over end',(cx,y+sgn*.00006,z1-.027),(.045,.00012,.054),tape,parent,.00004)
        # Broad fold score, confined inside the face, also visible in clay.
        for x in (x0+.004,x1-.004):
            b.box('carton scored end edge',(x,y-sgn*.0002,cz),(.0007,.0003,z1-z0-.009),cut,parent,.0001)
    # Bake deterministic fibre roughness into one tiny texture; no displacement.
    import numpy as np
    rng=np.random.default_rng(8202);n=256
    grain=rng.normal(0,.012,(n,n))+rng.normal(0,.006,(n,1))
    rgba=np.ones((n,n,4),np.float32)
    rgba[:,:,:3]=np.clip(np.array([.40,.235,.105])+grain[:,:,None],0,1)
    im=bpy.data.images.new('r2 kraft fibre atlas',width=n,height=n,alpha=False)
    im.colorspace_settings.name='Non-Color';im.pixels.foreach_set(rgba.ravel());im.pack()
    tex=paper.node_tree.nodes.new('ShaderNodeTexImage');tex.image=im;tex.projection='BOX'
    coord=paper.node_tree.nodes.new('ShaderNodeTexCoord')
    paper.node_tree.links.new(coord.outputs['Object'],tex.inputs['Vector'])
    paper.node_tree.links.new(tex.outputs['Color'],paper.node_tree.nodes['Principled BSDF'].inputs['Base Color'])
    # Reconstruct closed folded sheet assemblies, not hollow visual holes in a
    # solid collider. Top, bottom and side envelopes remain sealed and aligned.
    for name in ('platform','shelf_deck','shelf_back','shelf_front_lip'):
        o=bpy.data.objects[name];low,high=b.bounds(o);b.hide(o)
        center=[(a+c)/2 for a,c in zip(low,high)];size=[c-a for a,c in zip(low,high)]
        mat=o.data.materials[0]
        if name=='shelf_back':
            # Folded rear backstop, visibly divided end returns.
            b.box('rack backplate',center,size,mat,o.parent,.0012)
            for y in (low[1]+.014,high[1]-.014):
                b.box('backplate return seam',(low[0]-.0001,y,center[2]),(.0002,.0018,size[2]-.012),recess,o.parent)
            continue
        if name=='shelf_front_lip':
            b.box('formed safety lip',center,size,mat,o.parent,.0015)
            b.box('lip folded end cap',(center[0],low[1]+.001,center[2]),(size[0]-.001,.002,size[2]-.001),steel,o.parent,.0005)
            continue
        thick=.002
        for z in (low[2]+thick/2,high[2]-thick/2):
            b.box('shelf folded skin',(center[0],center[1],z),(size[0],size[1],thick),paint,o.parent,.0007)
        for y in (low[1]+thick/2,high[1]-thick/2):
            b.box('shelf capped end',(center[0],y,center[2]),(size[0],thick,size[2]-.004),paint,o.parent,.0007)
        for x in (low[0]+thick/2,high[0]-thick/2):
            # Double rolled edges and recessed centre of the closed fascia.
            for z,h in ((low[2]+.005,.006),(high[2]-.005,.006),(center[2],max(.004,size[2]-.016))):
                b.box('shelf formed fascia',(x+(thick/2 if x<center[0] else -thick/2),center[1],z),
                      (thick,size[1]-.004,h),paint,o.parent,.0007)
    # Upright folded seams and blind punched-slot representations. These shallow
    # pockets are never shown as through holes that could accept a finger.
    for name in ('shelf_post_left','shelf_post_right'):
        o=bpy.data.objects[name];low,high=b.bounds(o)
        x=low[0]-.0001;y=(low[1]+high[1])/2
        for z in [.10+j*.05 for j in range(20)]:
            for yy in (y-.012,y+.012):
                b.box('rack pressed slot',(x,yy,z),(.0002,.005,.013),recess,o.parent,.0001)
        for z in (.36,.94):
            b.rod('rack attachment washer',(x,y,z),(x-.0004,y,z),.008,steel,o.parent,24)
            b.rod('rack hex fastener',(x-.0004,y,z),(x-.0007,y,z),.0045,steel,o.parent,6)
    b.finish('d82')


def crane(bpy, scene, bodies):
    b=Builder(bpy,scene,bodies)
    zinc=b.mat('machined pin steel',(.44,.47,.49),.86,.24)
    dark=b.mat('bearing seals',(.025,.032,.035),.05,.58)
    enamel=bpy.data.materials['Beam / marine blue enamel']
    # A fabricated crosshead has separate cap plates and a closed central weldment,
    # retaining the full original outer collision envelope.
    o=bpy.data.objects['carrier_block'];lo,hi=b.bounds(o);b.hide(o)
    center=[(a+c)/2 for a,c in zip(lo,hi)];size=[c-a for a,c in zip(lo,hi)]
    paint=o.data.materials[0]
    for z,h in ((lo[2]+.011,.022),(hi[2]-.011,.022),(center[2],size[2]-.045)):
        b.box('crosshead fabricated section',(center[0],center[1],z),(size[0],size[1],h),paint,o.parent,.003)
    for y in (-.48,.48):
        for x in (-.17,.17):
            b.rod('crosshead cap washer',(x,y,hi[2]-.001),(x,y,hi[2]+.00015),.024,zinc,o.parent,32)
            b.rod('crosshead recessed socket',(x,y,hi[2]+.00015),(x,y,hi[2]+.0003),.009,dark,o.parent,6)
    # End caps and the flange/web seam make the beam's three-piece construction
    # visible. Existing web thickness is preserved rather than drawing a thin
    # web through a solid physical collider.
    for name in ('beam_top','beam_bottom'):
        o=bpy.data.objects[name];low,high=b.bounds(o);b.hide(o)
        c=[(a+d)/2 for a,d in zip(low,high)];sz=[d-a for a,d in zip(low,high)]
        b.box('rolled beam flange',c,sz,enamel,o.parent,.002)
        for x in (low[0]+.0001,high[0]-.0001):
            b.box('beam saw-cut end',(x,c[1],c[2]),(.0002,sz[1]-.004,sz[2]-.004),zinc,o.parent,.0001)
    # Split bearing rings belong to the real swivel body; the exposed shaft and
    # keeper remain separate moving parts with exactly the existing travel.
    for o in list(scene.objects):
        if o.name.startswith(('Swivel collar','Keeper guide housing','Lift pin end')):b.hide(o)
    hook=bodies['hook'];beam=bodies['beam']
    for z,r,h in ((.515,.075,.027),(.565,.09,.027)):
        b.rod('swivel machined collar',(0,0,z-h/2),(0,0,z+h/2),r,zinc,hook,64)
        b.rod('swivel seal band',(0,0,z-.002),(0,0,z+.002),r+.0001,dark,hook,48)
    # Closed guide casing with end flange, not a fictitious self-locking hook.
    for yy,wy in ((.418,.034),(.47,.067),(.522,.034)):
        b.box('keeper bearing casing',(.22,yy,.4),(.092,wy,.088),paint,hook,.005)
    for x in (.189,.251):
        for z in (.37,.43):
            b.rod('keeper end fastener',(x,.539,z),(x,.540,z),.006,zinc,hook,6)
    # The lift pin keeps its original capsule contour; buried decorative end
    # caps are omitted rather than adding invisible geometry or contact lips.
    b.finish('d84')


def cable(bpy, scene, bodies):
    b=Builder(bpy,scene,bodies)
    steel=bpy.data.materials['Satin stainless steel']
    dark=bpy.data.materials['Graphite anodized housing']
    seam=b.mat('machined joint recess',(.012,.019,.023),.15,.48)
    # Rebuild the closed gripper housing as a bolted base, guide carriage and
    # cap. Finger pads and their 0.04mm contact bound remain untouched.
    for side in ('left','right'):
        o=bpy.data.objects[side+'_hand_housing'];lo,hi=b.bounds(o);b.hide(o)
        c=[(a+d)/2 for a,d in zip(lo,hi)];sz=[d-a for a,d in zip(lo,hi)]
        z0,z1=lo[2],hi[2]
        for z,h,mat in ((z0+.003,.006,steel),(z1-.0025,.005,dark),((z0+.006+z1-.005)/2,sz[2]-.0112,dark)):
            b.box(side+' gripper assembled case',(c[0],c[1],z),(sz[0],sz[1],h),mat,o.parent,.00015)
        for x in (lo[0]+.004,hi[0]-.004):
            b.box(side+' guide rail shoulder',(x,c[1],z1-.00004),(.004,sz[1]-.012,.00008),steel,o.parent,.00002)
        # These are assembly seams, not additional sensors or controls.
        for y in (lo[1]+.007,hi[1]-.007):
            b.box(side+' housing end joint',(c[0],y,z1+.00002),(sz[0]-.005,.00025,.00004),seam,o.parent)
    # The socket remains keyed and rectangular. Its mounting block is explicitly
    # constructed as a fixed base and a raised socket support, not a catalog
    # connector with a different mating mechanism.
    o=bpy.data.objects['Socket pedestal'];lo,hi=b.bounds(o);b.hide(o)
    c=[(a+d)/2 for a,d in zip(lo,hi)];sz=[d-a for a,d in zip(lo,hi)]
    b.box('socket mounting foot',(c[0],c[1],lo[2]+.003),(sz[0],sz[1],.006),steel,o.parent,.00015)
    b.box('socket support casting',(c[0],c[1],(lo[2]+.006+hi[2])/2),
          (sz[0],sz[1],sz[2]-.0062),dark,o.parent,.00015)
    for y in (lo[1]+.007,hi[1]-.007):
        for x in (lo[0]+.005,hi[0]-.005):
            b.rod('socket foot counterbore',(x,y,lo[2]+.006),(x,y,lo[2]+.00603),.0024,seam,o.parent,24)
    # Assemble the grip block into end cap / central grip / bearing seat. The
    # annular collar and exposed key retain their exact functional contours.
    o=bpy.data.objects['plug_rear'];lo,hi=b.bounds(o);b.hide(o)
    c=[(a+d)/2 for a,d in zip(lo,hi)];sz=[d-a for a,d in zip(lo,hi)]
    for x,w,mat in ((lo[0]+.0015,.003,steel),(hi[0]-.0015,.003,steel),(c[0],sz[0]-.0062,dark)):
        b.box('connector grip casing',(x,c[1],c[2]),(w,sz[1],sz[2]),mat,o.parent,.00008)
    for i in range(5):
        x=lo[0]+.004+i*max(0,(sz[0]-.008))/4
        for y in (lo[1]-.000025,hi[1]+.000025):
            b.box('grip fine recess',(x,y,c[2]),(.00035,.00005,sz[2]-.005),seam,o.parent)
    # Real perforated worktop construction uses the same board surface; slots
    # are engraved marks only and do not add holes or alter cable support.
    bench=bpy.data.objects.get('workbench')
    if bench:
        lo,hi=b.bounds(bench);c=[(a+d)/2 for a,d in zip(lo,hi)];sz=[d-a for a,d in zip(lo,hi)]
        b.hide(bench)
        b.box('workbench laminated top',(c[0],c[1],hi[2]-.006),(sz[0],sz[1],.012),bench.data.materials[0],bench.parent,.001)
        b.box('workbench folded tray',(c[0],c[1],(lo[2]+hi[2]-.012)/2),(sz[0],sz[1],sz[2]-.0122),dark,bench.parent,.001)
    b.finish('d81')


def apply_style(bpy,scene,bodies,task,cache_dir):
    """Load offline-built body-local meshes; keep construction as a rebuild path.

    Packed images and materials are dependencies of the mesh library. No scene,
    cameras, lights, scripts, controllers or physics states are loaded from it.
    """
    import os,hashlib
    from pathlib import Path
    cache_dir=Path(cache_dir);manifest=cache_dir/'manifest.json';library=cache_dir/'geometry.blend'
    source_hash=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    bake=os.environ.get('D8_REBUILD_BAKE')=='1'
    if manifest.exists() and library.exists() and not bake:
        data=json.loads(manifest.read_text())
        if data['generator_sha256']!=source_hash:raise RuntimeError('Stale D8 structural artwork cache; rebuild assets')
        if hashlib.sha256(library.read_bytes()).hexdigest()!=data['library_sha256']:raise RuntimeError('D8 artwork asset hash mismatch')
        for name in data['hidden']:
            if name not in bpy.data.objects:raise RuntimeError('D8 artwork binding missing: '+name)
            bpy.data.objects[name].hide_render=True
        with bpy.data.libraries.load(str(library),link=False) as (source,target):
            target.meshes=[item['mesh'] for item in data['objects']]
        for item,mesh in zip(data['objects'],target.meshes):
            obj=bpy.data.objects.new(item['name'],mesh);scene.collection.objects.link(obj)
            obj.parent=bodies[item['parent']] if item['parent'] else None
        scene['d8_r2_construction']=data['construction']
        scene['d8_visual_revision']='structural-rebuild-r2-'+task
        scene['d8_r2_cached']=True
        return
    before=set(o.name for o in scene.objects if o.hide_render)
    {'d81':cable,'d82':lift,'d84':crane,'d85':vestibule}[task](bpy,scene,bodies)
    scene['d8_r2_cached']=False
    if bake:
        cache_dir.mkdir(parents=True,exist_ok=True)
        objects=[o for o in scene.objects if o.type=='MESH' and o.name.startswith('r2 ') and not o.hide_render]
        bpy.data.libraries.write(str(library),{o.data for o in objects},fake_user=True,compress=True)
        data=dict(generator_sha256=source_hash,library_sha256=hashlib.sha256(library.read_bytes()).hexdigest(),
                  construction=scene['d8_r2_construction'],
                  hidden=sorted(set(o.name for o in scene.objects if o.hide_render)-before),
                  objects=[dict(name=o.name,mesh=o.data.name,parent=o.parent.name if o.parent else None) for o in objects])
        manifest.write_text(json.dumps(data,indent=2)+'\n')
