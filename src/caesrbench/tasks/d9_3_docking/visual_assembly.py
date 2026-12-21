"""Manufactured orbital hardware, fitted blankets and offline-baked finishes.

Display-only details follow their actual rigid bodies. Contact ring plane, bore,
jaw envelope, targets and camera calibration stay unchanged. No flight-CAD claim.
"""
import math
from pathlib import Path

def refine(bpy,scene,bodies):
    from mathutils import Vector
    assets=Path(__file__).with_name('assets')
    def material(name,color,metal,rough):
        m=bpy.data.materials.new(name);m.use_nodes=True;p=m.node_tree.nodes['Principled BSDF']
        p.inputs['Base Color'].default_value=(*color,1);p.inputs['Metallic'].default_value=metal;p.inputs['Roughness'].default_value=rough
        return m
    cloth=material('R6 fitted white thermal cloth',(.74,.735,.69),0,.78)
    alu=material('R6 satin machined aluminium',(.57,.59,.60),.92,.26)
    edge=material('R6 polished machining edges',(.66,.68,.70),.95,.18)
    graphite=material('R6 recessed graphite',(.018,.022,.025),0,.64)
    tape=material('R6 woven seam binding',(.48,.48,.43),0,.72)
    frame=material('R6 anodized structural frame',(.20,.23,.25),.8,.32)
    foil=bpy.data.materials['V5 folded amber MLI']
    p=foil.node_tree.nodes['Principled BSDF'];p.inputs['Base Color'].default_value=(.55,.32,.085,1);p.inputs['Metallic'].default_value=.87
    for filename,target in [('cloth_normal.png','Normal'),('cloth_rough.png','Roughness')]:
        im=bpy.data.images.load(str(assets/filename),check_existing=True);im.colorspace_settings.name='Non-Color';im.pack()
        tex=cloth.node_tree.nodes.new('ShaderNodeTexImage');tex.image=im
        if target=='Normal':
            normal=cloth.node_tree.nodes.new('ShaderNodeNormalMap');normal.inputs['Strength'].default_value=1.0
            cloth.node_tree.links.new(tex.outputs['Color'],normal.inputs['Color']);cloth.node_tree.links.new(normal.outputs['Normal'],cloth.node_tree.nodes['Principled BSDF'].inputs[target])
        else:cloth.node_tree.links.new(tex.outputs['Color'],cloth.node_tree.nodes['Principled BSDF'].inputs[target])
    # Geometry buffers combine immediately by rigid body/material, avoiding hundreds of objects.
    buffers={}
    def mesh(parent,mat,vs,fs,uv=None,smooth=False):
        key=(parent,mat.name);b=buffers.setdefault(key,[[],[],[],[],mat]);start=len(b[0]);b[0].extend(vs)
        b[1].extend(tuple(start+i for i in f) for f in fs);b[2].extend(uv or [(p[1]*2,p[2]*2) for p in vs]);b[3].extend([smooth]*len(fs))
    def lathe(parent,mat,profile,center=(0,0,0),n=96):
        vs=[];uv=[]
        for j,(x,r) in enumerate(profile):
            for i in range(n+1):
                a=2*math.pi*i/n;vs.append((x+center[0],r*math.cos(a)+center[1],r*math.sin(a)+center[2]));uv.append((i/n,j/(len(profile)-1)))
        fs=[(j*(n+1)+i,j*(n+1)+i+1,(j+1)*(n+1)+i+1,(j+1)*(n+1)+i) for j in range(len(profile)-1) for i in range(n)]
        # Separate profile strips keep planar annuli flat while cylinders are smooth.
        for j in range(len(profile)-1):
            ids=list(range(j*(n+1),(j+2)*(n+1)));v=[vs[k] for k in ids];f=[tuple(k-j*(n+1) for k in row) for row in fs[j*n:(j+1)*n]]
            mesh(parent,mat,v,f,[uv[k] for k in ids],profile[j][0]!=profile[j+1][0])
    def box(parent,mat,c,s):
        vs=[(c[0]+a*s[0],c[1]+b*s[1],c[2]+d*s[2]) for a,b,d in [(-1,-1,-1),(-1,-1,1),(-1,1,-1),(-1,1,1),(1,-1,-1),(1,-1,1),(1,1,-1),(1,1,1)]]
        mesh(parent,mat,vs,[(0,4,6,2),(1,3,7,5),(0,1,5,4),(2,6,7,3),(0,2,3,1),(4,5,7,6)])
    def bolt(parent,x,y,z,r=.009):
        lathe(parent,edge,[(x-.002,r*.82),(x-.001,r),(x,r),(x,r*.48),(x-.001,r*.48)],(0,y,z),n=12)
        lathe(parent,graphite,[(x-.0011,0),(x-.0011,r*.49)],(0,y,z),n=6)
    # Replace repeated tile cylinders with tailored sections and softly gathered seams.
    remove=('V5 thermal quilt','V5 tunnel ','V5 capture seat ','V5 seat gasket ','V5 MLI panel','V5 blanket edge tape','Blanket retaining tape','Blanket perimeter tape','Capture face fastener','Capture outer machining','Jaw wear insert','Pressure vessel seam','Thermal blanket fastener')
    for o in list(scene.objects):
        if o.type=='MESH' and o.name.startswith(remove):bpy.data.objects.remove(o,do_unlink=True)
    def wrap(parent,x0,x1,radius,sectors,mat,seed=0):
        for j in range(sectors):
            a0=2*math.pi*j/sectors+.005;a1=2*math.pi*(j+1)/sectors-.005
            nu,nv=16,12;vs=[];uv=[]
            for i in range(nu+1):
                u=i/nu
                for k in range(nv+1):
                    v=k/nv;a=a0+(a1-a0)*v
                    # Creases emerge from hems, taper into the center, and do not repeat as tiles.
                    hems=math.exp(-u*9)+math.exp(-(1-u)*9)
                    fold=.0017*math.sin(v*37+u*8+seed+j)*hems+.0012*math.sin(u*19+v*8+j)
                    r=radius-.003+math.sin(math.pi*u)*math.sin(math.pi*v)*(.003+fold)
                    vs.append((x0+(x1-x0)*u,r*math.cos(a),r*math.sin(a)));uv.append((u,v))
            fs=[(i*(nv+1)+k,(i+1)*(nv+1)+k,(i+1)*(nv+1)+k+1,i*(nv+1)+k+1) for i in range(nu) for k in range(nv)]
            mesh(parent,mat,vs,fs,uv,True)
            # Narrow lapped seam, within existing 6 mm blanket skin.
            seam=[]
            for i in range(17):
                x=x0+(x1-x0)*i/16
                for a in [a0-.004,a0+.004]:seam.append((x,(radius+.0005)*math.cos(a),(radius+.0005)*math.sin(a)))
            mesh(parent,tape,seam,[(i*2,i*2+1,i*2+3,i*2+2) for i in range(16)],smooth=True)
    for i,(a,b) in enumerate([(-1.55,-.79),(-.78,.02),(.03,.80),(.81,1.55)]):
        wrap('station',a,b,1.006,8,cloth,i)
        lathe('station',tape,[(a-.002,1.004),(a+.006,1.004)])
    for port in ['A','B']:
        parent='mount_'+port;cap='capture_'+port
        # The hollow metal sleeve retains original .36/.56 radii and axial envelope.
        lathe(parent,alu,[(-.8,.36),(-.8,.550),(-.79,.553),(-.035,.553),(-.025,.550),(-.025,.36),(-.8,.36)])
        wrap(parent,-.76,-.07,.562,10,cloth,3)
        for x in [-.74,-.095]:lathe(parent,tape,[(x,.562),(x+.014,.562)])
        # Front face remains exactly x=.020, with shallow recessed concentric finishes.
        lathe(cap,alu,[(-.02,.315),(-.02,.503),(-.018,.505),(.018,.505),(.020,.503),(.020,.315),(-.02,.315)])
        lathe(cap,edge,[(.0201,.317),(.0201,.335),(.019,.337)])
        lathe(cap,graphite,[(.02015,.343),(.02015,.352)])
        lathe(cap,edge,[(.0201,.354),(.0201,.365)])
        lathe(cap,graphite,[(.02015,.487),(.02015,.496)])
        for j in range(24):
            a=j*math.pi/12;bolt(cap,.0204,.474*math.cos(a),.474*math.sin(a),.007)
        for j in range(12):
            a=(j+.5)*math.pi/6
            # Narrow inset mounting pockets, outside the bore and touch pads.
            cy,cz=.451*math.cos(a),.451*math.sin(a)
            box(cap,graphite,(.0202,cy,cz),(.0001,.008,.008))
        for j in range(3):
            jaw='jaw_'+port+'_'+str(j)
            # Recessed central track and two retainers stay inside the original jaw box.
            box(jaw,frame,(.0251,0,0),(.0001,.052,.066))
            box(jaw,graphite,(.0253,0,0),(.0001,.036,.011))
            for z in [-.051,.051]:bolt(jaw,.0255,.035,z,.005)
    # Fitted blankets for the service craft; small folds concentrate around fastening edges.
    for axis in range(3):
        others=[k for k in range(3) if k!=axis];half=[.65,.55,.55]
        for sign in [-1,1]:
            if axis==0 and sign==-1:continue
            nu,nv=24,20;vs=[];uv=[]
            for i in range(nu+1):
                u=i/nu
                for j in range(nv+1):
                    v=j/nv;p=[0.,0.,0.];p[others[0]]=(2*u-1)*(half[others[0]]-.018);p[others[1]]=(2*v-1)*(half[others[1]]-.018)
                    hem=math.exp(-u*10)+math.exp(-(1-u)*10)+math.exp(-v*10)+math.exp(-(1-v)*10)
                    fold=.0013*math.sin(37*u+12*v+axis)*hem+.001*math.sin(19*v+8*u)
                    p[axis]=sign*(half[axis]+.001+math.sin(math.pi*u)*math.sin(math.pi*v)*(.0015+fold));vs.append(p);uv.append((u,v))
            fs=[]
            for i in range(nu):
                for j in range(nv):
                    q=i*(nv+1)+j;ids=(q,q+1,q+nv+2,q+nv+1);c=[sum(vs[k][a] for k in ids)/4 for a in range(3)]
                    if axis==1 and abs(c[0])<.455 and -.315<c[2]<.415:continue
                    if axis==2 and sign==1 and abs(c[0])<.405 and abs(c[1])<.345:continue
                    fs.append(ids if sign==1 else ids[::-1])
            mesh('vehicle',foil,vs,fs,uv,True)
    # Aluminum blanket bindings and black frame corners have physical assembly purpose.
    for y in [-.553,.553]:
        for x in [-.615,.615]:box('vehicle',tape,(x,y,0),(.014,.001,.527))
        for z in [-.522,.522]:box('vehicle',tape,(0,y,z),(.625,.001,.012))
        for x in [-.43,.43]:box('vehicle',frame,(x,y,.05),(.012,.001,.36))
    # Existing parts receive coherent finishes, avoiding a white plastic look on everything.
    for o in list(scene.objects):
        if o.type!='MESH':continue
        mat=None
        if o.name.startswith(('V5 pressure vessel','node')):mat=cloth
        elif o.name.startswith(('V5 vehicle flange','V5 vehicle collar','guide_','V5 mount band')):mat=alu
        elif o.name.startswith(('Service radiator','Radiator fin')):mat=None
        elif o.name.startswith(('vehicle_bus','vehicle_neck')):mat=frame
        if mat:o.data.materials.clear();o.data.materials.append(mat)
    # Fitted front-node cover: soft local panel relief over the existing rigid box.
    vs=[];uv=[];ny,nz=72,24
    for i in range(ny+1):
        y=-1.79+3.58*i/ny
        for j in range(nz+1):
            z=-.64+1.28*j/nz
            fold=.0015*math.sin(y*24+z*13)*math.sin(math.pi*j/nz)**2
            vs.append((1.703+fold,y,z));uv.append((i/ny*3,j/nz))
    mesh('station',cloth,vs,[(i*(nz+1)+j,(i+1)*(nz+1)+j,(i+1)*(nz+1)+j+1,i*(nz+1)+j+1) for i in range(ny) for j in range(nz)],uv,True)
    for y in [-1.76,-.72,.72,1.76]:box('station',tape,(1.704,y,0),(.0004,.004,.63))
    for z in [-.63,.63]:box('station',tape,(1.704,0,z),(.0004,1.77,.004))
    # Reusable photovoltaic laminate tile replaces eight almost identical shaders.
    solar=material('R6 photovoltaic laminate',(.012,.033,.065),.35,.34)
    tex=solar.node_tree.nodes.new('ShaderNodeTexImage');tex.image=bpy.data.images.load(str(assets/'solar_cell.png'));tex.image.pack()
    solar.node_tree.links.new(tex.outputs['Color'],solar.node_tree.nodes['Principled BSDF'].inputs['Base Color'])
    for o in scene.objects:
        if o.type=='MESH' and o.name.startswith('Solar array cell laminate'):
            o.data.materials.clear();o.data.materials.append(solar);layer=o.data.uv_layers.new(name='UVMap')
            for poly in o.data.polygons:
                poly.material_index=0
                for li,uv in zip(poly.loop_indices,[(0,0),(1,0),(1,1),(0,1)]):layer.data[li].uv=uv
    # Camera sees black space; metal sees a restrained Earth-facing reflection field.
    nodes=scene.world.node_tree.nodes;links=scene.world.node_tree.links
    output=nodes.get('World Output');camera_bg=nodes.get('Background')
    tex=nodes.new('ShaderNodeTexEnvironment');tex.image=bpy.data.images.load(str(assets/'orbital_reflection.hdr'));tex.image.pack()
    refl=nodes.new('ShaderNodeBackground');refl.inputs['Strength'].default_value=.65
    links.new(tex.outputs['Color'],refl.inputs['Color'])
    ray=nodes.new('ShaderNodeLightPath');mix=nodes.new('ShaderNodeMixShader')
    links.new(ray.outputs['Is Camera Ray'],mix.inputs[0]);links.new(refl.outputs[0],mix.inputs[1]);links.new(camera_bg.outputs[0],mix.inputs[2]);links.new(mix.outputs[0],output.inputs['Surface'])
    for (parent,name),(vs,fs,uv,sm,mat) in buffers.items():
        data=bpy.data.meshes.new(name);data.from_pydata(vs,[],fs);data.update();o=bpy.data.objects.new(name+' / '+parent,data);scene.collection.objects.link(o);o.parent=bodies[parent];data.materials.append(mat)
        layer=data.uv_layers.new(name='UVMap')
        for p,smooth in zip(data.polygons,sm):
            p.use_smooth=smooth
            for li in p.loop_indices:layer.data[li].uv=uv[data.loops[li].vertex_index]
