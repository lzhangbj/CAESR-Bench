"""Persistent Blender 4.5.3 CUDA observations using MuJoCo geometry and cameras."""
import bpy,sys,json,time,math,argparse,os
from pathlib import Path
from mathutils import Matrix,Vector
start=time.perf_counter();p=argparse.ArgumentParser();p.add_argument('--engine',choices=['eevee','cycles'],required=True);p.add_argument('--input',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--device',choices=['CPU','CUDA','OPTIX'],default='CPU');p.add_argument('--require-hardware-gpu',action='store_true');p.add_argument('--gpu-denoise',action='store_true');a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);assert bpy.app.version==(4,5,3)
devices=[]
if a.device!='CPU':
 assert a.engine=='cycles', 'CUDA/OptiX device selection is specific to Cycles'
 assert os.environ.get('CUDA_VISIBLE_DEVICES','').startswith('GPU-') and ',' not in os.environ['CUDA_VISIBLE_DEVICES'], 'Require one explicitly leased GPU UUID'
 prefs=bpy.context.preferences.addons['cycles'].preferences;prefs.compute_device_type=a.device;prefs.get_devices()
 selected=[d for d in prefs.devices if d.type==a.device]
 assert len(selected)==1, 'Expected exactly one available GPU; no CPU fallback'
 for d in prefs.devices:d.use=d.type==a.device
 devices=[{'name':d.name,'type':d.type,'id':d.id,'use':bool(d.use)} for d in prefs.devices]
 print('SELECTED_DEVICES',json.dumps(devices),flush=True)
source=json.loads(a.input.read_text());a.out.mkdir(exist_ok=True);rows=[]
for job in source['jobs']:
 setup=time.perf_counter();bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
 scene=bpy.context.scene;scene.render.engine='BLENDER_EEVEE_NEXT' if a.engine=='eevee' else 'CYCLES'
 scene.render.resolution_x,scene.render.resolution_y=source['resolution'];scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG';scene.render.image_settings.color_mode='RGB';scene.render.threads_mode='FIXED';scene.render.threads=4
 scene.view_settings.view_transform='AgX';scene.view_settings.look='AgX - Medium High Contrast'
 if a.engine=='eevee':scene.eevee.taa_render_samples=16
 else:scene.cycles.device='CPU' if a.device=='CPU' else 'GPU';scene.cycles.samples=8;scene.cycles.use_denoising=True;scene.cycles.use_adaptive_sampling=False;scene.cycles.max_bounces=4;scene.cycles.seed=0
 if a.gpu_denoise:
  assert a.engine=='cycles' and a.device!='CPU'
  scene.cycles.denoiser='OPENIMAGEDENOISE';scene.cycles.denoising_use_gpu=True
 scene.render.use_persistent_data=True
 scene.world.use_nodes=True;bg=scene.world.node_tree.nodes.get('Background');bg.inputs['Color'].default_value=(0.16,0.18,0.21,1);bg.inputs['Strength'].default_value=0.35
 mats={};meshes={};objects={}
 def material(g):
  key=(g['material'],tuple(g['rgba']))
  if key in mats:return mats[key]
  mat=bpy.data.materials.new(g['material'] or g['name']);mat.use_nodes=True;bs=mat.node_tree.nodes.get('Principled BSDF');bs.inputs['Base Color'].default_value=g['rgba'];bs.inputs['Roughness'].default_value=0.4
  name=g['material'];metal=0;rough=0.4
  if name=='workshop_steel':metal=0.9;rough=0.26
  elif name=='workshop_paint':metal=0.25;rough=0.34
  elif name=='workshop_rubber':rough=0.78
  elif name in ('workshop_polymer','workshop_tray'):rough=0.42
  elif name=='workshop_wall' or g['type']==0:rough=0.8
  elif not name and max(g['rgba'][:3])-min(g['rgba'][:3])<0.1:metal=0.5;rough=0.35
  bs.inputs['Metallic'].default_value=metal;bs.inputs['Roughness'].default_value=rough
  if name=='workshop_wood':
   tex=mat.node_tree.nodes.new('ShaderNodeTexImage');tex.image=bpy.data.images.load(source['wood'],check_existing=True);tex.projection='BOX';tex.projection_blend=0.1;coord=mat.node_tree.nodes.new('ShaderNodeTexCoord');mat.node_tree.links.new(coord.outputs['Generated'],tex.inputs['Vector']);mat.node_tree.links.new(tex.outputs['Color'],bs.inputs['Base Color']);bs.inputs['Roughness'].default_value=0.48
  mats[key]=mat;return mat
 for g in job['geoms']:
  if a.engine=='cycles' and g['name']=='visual_pliers_other_pivot':
   # Both plier halves include the same decorative cylinder. Ray tracing
   # exposes their coincident surfaces; keep one copy of the visible union.
   pivot=next(x for x in job['geoms'] if x['name']=='visual_pliers_pivot')
   assert g['type']==pivot['type']==5 and g['size']==pivot['size']
   assert (Vector(g['pos'])-Vector(pivot['pos'])).length<1e-06
   axis=Matrix(g['mat']).col[2];other_axis=Matrix(pivot['mat']).col[2]
   assert abs(axis.dot(other_axis))>0.999999
   continue
  typ=g['type'];size=g['size'];parts=[]
  if typ==7:
   name=g['mesh']
   if name not in meshes:
    z=source['meshes'][name];me=bpy.data.meshes.new(name);me.from_pydata(z['vertices'],[],z['faces']);me.update()
    for f in me.polygons:f.use_smooth=not name.startswith('visual_bevel')
    me.set_sharp_from_angle(angle=math.radians(30))
    meshes[name]=me
   o=bpy.data.objects.new(g['name'],meshes[name]);bpy.context.collection.objects.link(o);parts=[o]
  elif typ in (0,6):
   bpy.ops.mesh.primitive_cube_add(size=2);o=bpy.context.object;o.scale=(size[0] or 3,size[1] or 3,0.002) if typ==0 else size;parts=[o]
  elif typ in (3,5):
   # MjvGeom uses xyz half-extents; capsule/cylinder half-length is size[2].
   bpy.ops.mesh.primitive_cylinder_add(vertices=48,radius=size[0],depth=2*size[2]);parts=[bpy.context.object]
   if typ==3:
    for z in [-size[2],size[2]]:
     bpy.ops.mesh.primitive_uv_sphere_add(segments=32,ring_count=16,radius=size[0],location=(0,0,z));parts.append(bpy.context.object)
  elif typ in (2,4):
   bpy.ops.mesh.primitive_uv_sphere_add(segments=32,ring_count=16,radius=1);o=bpy.context.object;o.scale=(size[0],)*3 if typ==2 else size;parts=[o]
  else:raise ValueError((typ,g['name']))
  transform=Matrix(g['mat']).to_4x4();transform.translation=Vector(g['pos'])
  for o in parts:
   o.name=g['name'];local=Matrix.Translation(o.location)@o.rotation_euler.to_matrix().to_4x4()@Matrix.Diagonal((*o.scale,1));o.matrix_world=transform@local;objects.setdefault(g['name'],[]).append((o,local));o.data.materials.clear();o.data.materials.append(material(g))
   if typ in (2,3,4,5):
    for face in o.data.polygons:face.use_smooth=len(face.vertices)<=4
    o.data.set_sharp_from_angle(angle=math.radians(30))
 for loc,power,size in [((-1.5,-2,3.8),220,3),((1.8,1.0,3),140,2.5)]:
  bpy.ops.object.light_add(type='AREA',location=loc);l=bpy.context.object;l.data.energy=power;l.data.shape='DISK';l.data.size=size;l.rotation_euler=(Vector((0,0,0.9))-l.location).to_track_quat('-Z','Y').to_euler()
 cam=job['camera'];bpy.ops.object.camera_add();c=bpy.context.object;c.matrix_world=Matrix(cam['rotation']).to_4x4();c.matrix_world.translation=Vector(cam['position']);c.data.type='PERSP';c.data.sensor_fit='VERTICAL';c.data.sensor_height=24;c.data.lens=12/math.tan(math.radians(cam['fovy'])/2);c.data.clip_start=cam['near'];c.data.clip_end=100;scene.camera=c
 print('D101_READY',flush=True)
 for line in sys.stdin:
  request=json.loads(line)
  if request.get('op')=='close':break
  st=time.perf_counter()
  for g in request['geoms']:
   transform=Matrix(g['mat']).to_4x4();transform.translation=Vector(g['pos'])
   for obj,local in objects.get(g['name'],[]):obj.matrix_world=transform@local
  cam=request['camera'];c.matrix_world=Matrix(cam['rotation']).to_4x4();c.matrix_world.translation=Vector(cam['position'])
  c.data.lens=12/math.tan(math.radians(cam['fovy'])/2);c.data.clip_start=cam['near']
  bpy.context.view_layer.update();scene.render.filepath=request['output'];bpy.ops.render.render(write_still=True)
  print('D101_DONE '+json.dumps({'seconds':time.perf_counter()-st,'samples':8,'device':a.device,'gpu_denoise':scene.cycles.denoising_use_gpu,'denoiser':scene.cycles.denoiser,'blender':bpy.app.version_string,'devices':[d for d in devices if d['use']]}),flush=True)
 break
