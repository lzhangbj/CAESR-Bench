"""Cycles appearance study driven by recorded v4.6 poses; Blender 4.5.3 only."""
import argparse,json,math,sys,time,hashlib,os
from pathlib import Path
import bpy
from mathutils import Vector,Matrix

def main():
 p=argparse.ArgumentParser();p.add_argument('--jobs',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--frames',default='0,150,250');p.add_argument('--samples',type=int,default=8);p.add_argument('--serve',action='store_true');p.add_argument('--width',type=int,default=960);p.add_argument('--overview',action='store_true');p.add_argument('--save-scene',action='store_true');a=p.parse_args(sys.argv[sys.argv.index('--')+1:]);assert bpy.app.version==(4,5,3)
 job=json.loads(a.jobs.read_text());a.output.mkdir(parents=True,exist_ok=True)
 bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
 scene=bpy.context.scene;scene.render.engine='CYCLES';scene.cycles.device='CPU';scene.cycles.samples=a.samples;scene.cycles.use_denoising=True;scene.render.use_persistent_data=True
 scene.render.resolution_x=a.width;scene.render.resolution_y=a.width*3//4;scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG';scene.render.image_settings.color_mode='RGB';scene.render.threads_mode='FIXED';scene.render.threads=4;scene.view_settings.view_transform='AgX';scene.view_settings.look='AgX - Medium High Contrast'
 device=os.environ.get('D102_RENDER_DEVICE','CUDA')
 if device=='CUDA':
  prefs=bpy.context.preferences.addons['cycles'].preferences;prefs.compute_device_type='CUDA';prefs.get_devices()
  devices=[d for d in prefs.devices if d.type=='CUDA']
  if len(devices)!=1:raise RuntimeError('Exactly one leased CUDA GPU must be visible')
  for d in prefs.devices:d.use=d.type=='CUDA'
  scene.cycles.device='GPU';scene.cycles.denoising_use_gpu=True
 elif device!='CPU':raise ValueError('D102_RENDER_DEVICE must be CPU or CUDA')
 scene.cycles.denoiser='OPENIMAGEDENOISE';scene.cycles.use_adaptive_sampling=False;scene.cycles.seed=0;scene.cycles.use_animated_seed=False
 scene.world.use_nodes=True;scene.world.node_tree.nodes['Background'].inputs['Color'].default_value=(0.7,0.75,0.8,1);scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=0.06
 def mat(name,color,rough=0.5,metal=0,bump=False):
  m=bpy.data.materials.new(name);m.use_nodes=True;b=m.node_tree.nodes.get('Principled BSDF');b.inputs['Base Color'].default_value=(*color,1);b.inputs['Roughness'].default_value=rough;b.inputs['Metallic'].default_value=metal
  if bump:
   tex=m.node_tree.nodes.new('ShaderNodeTexNoise');tex.inputs['Scale'].default_value=1600
   n=m.node_tree.nodes.new('ShaderNodeBump');n.inputs['Strength'].default_value=0.14;n.inputs['Distance'].default_value=6e-05;m.node_tree.links.new(tex.outputs['Fac'],n.inputs['Height']);m.node_tree.links.new(n.outputs['Normal'],b.inputs['Normal'])
  return m
 wall=mat('warm matte painted wall',(0.62,0.6,0.55),0.85,0,True);trim=mat('painted skirting',(0.64,0.63,0.59),0.5)
 plastic=mat('satin molded shell',(0.28,0.3,0.29),0.3,0,True);rubber=mat('soft rubber',(0.024,0.028,0.03),0.78,0,True);metal=mat('brushed fastener steel',(0.33,0.36,0.38),0.3,0.8);dark=mat('graphite housing',(0.055,0.065,0.07),0.4);glass=mat('sensor window',(0.009,0.014,0.018),0.17)
 fibre=mat('nylon fibre',(0.028,0.025,0.02),0.48)
 wood=mat('pale oak',(0.45,0.38,0.28),0.62)
 nodes=wood.node_tree.nodes;links=wood.node_tree.links
 tex=nodes.new('ShaderNodeTexImage');tex.image=bpy.data.images.load(job['texture_path']);tex.projection='BOX';tex.projection_blend=0.1
 coord=nodes.new('ShaderNodeTexCoord');mapping=nodes.new('ShaderNodeVectorMath');mapping.name='grain_scale';mapping.operation='SCALE';mapping.inputs[3].default_value=0.7;links.new(coord.outputs['Object'],mapping.inputs[0]);links.new(mapping.outputs[0],tex.inputs['Vector'])
 hsv=nodes.new('ShaderNodeHueSaturation');hsv.inputs['Saturation'].default_value=0.24;links.new(tex.outputs['Color'],hsv.inputs['Color'])
 mix=nodes.new('ShaderNodeMixRGB');mix.name='grain_mix';mix.blend_type='MIX';mix.inputs[0].default_value=0.4;mix.inputs[2].default_value=(0.22,0.19,0.145,1);links.new(hsv.outputs['Color'],mix.inputs[1]);links.new(mix.outputs[0],nodes['Principled BSDF'].inputs['Base Color'])
 ceramics=mat('warm ceramic',(0.54,0.5,0.42),0.32);blue=mat('muted blue polymer',(0.08,0.16,0.19),0.42,0,True);charcoal=mat('charcoal molded polymer',(0.055,0.065,0.06),0.58,0,True)
 timber=wood.copy();timber.name='machined oak pieces';timber.node_tree.nodes.get('grain_mix').inputs[0].default_value=0.72;timber.node_tree.nodes.get('grain_mix').inputs[2].default_value=(0.23,0.14,0.065,1);timber.node_tree.nodes.get('grain_scale').inputs[3].default_value=12
 object_mats=[timber,blue,charcoal,timber,timber,rubber,ceramics,charcoal,timber,timber]
 roots={};hair={}
 def bevel(o,width=0.001,segments=3):
  mod=o.modifiers.new('manufactured edge radius','BEVEL');mod.width=width;mod.segments=segments
 def smooth(o):
  for face in o.data.polygons:face.use_smooth=True
 for idx,g in enumerate(job['geoms']):
  name=g['name'];typ=g['type'];sz=g['size']
  if name.startswith('hair_'):hair[name]=idx;continue
  if name.startswith('wall_'):continue
  root=bpy.data.objects.new(name,None);bpy.context.collection.objects.link(root);roots[idx]=root;parts=[]
  if typ==0:
   bpy.ops.mesh.primitive_cube_add(size=2,location=(0,0,-0.012));o=bpy.context.object;o.scale=(4,4,0.012);parts.append(o)
  elif typ==6:
   bpy.ops.mesh.primitive_cube_add(size=2);o=bpy.context.object;o.scale=sz;bpy.ops.object.transform_apply(location=False,rotation=False,scale=True);bevel(o,min(0.001,min(sz)*0.12));parts.append(o)
  elif typ in [3,5]:
   bpy.ops.mesh.primitive_cylinder_add(vertices=48,radius=sz[0],depth=sz[1]*2);o=bpy.context.object;smooth(o);parts.append(o)
   if typ==5:bevel(o,min(0.001,sz[1]*0.2))
   else:
    for z in [-sz[1],sz[1]]:
     bpy.ops.mesh.primitive_uv_sphere_add(segments=24,ring_count=12,radius=sz[0],location=(0,0,z));o=bpy.context.object;smooth(o);parts.append(o)
  elif typ==2:
   bpy.ops.mesh.primitive_uv_sphere_add(segments=32,ring_count=16,radius=sz[0]);o=bpy.context.object;smooth(o);parts.append(o)
  elif typ==7:
   mesh=bpy.data.meshes.new(name);mesh.from_pydata(g['vertices'],[],g['faces']);mesh.update();o=bpy.data.objects.new(name+'_surface',mesh);bpy.context.collection.objects.link(o);parts.append(o)
   if name=='sculpted_cover':smooth(o)
   else:bevel(o,0.0005,2)
  else:raise ValueError((name,typ))
  material=dark
  if name=='floor':material=wood
  elif name.startswith('room_'):material=wall
  elif name.startswith('skirting_'):material=trim
  elif g['body'].startswith('object_'):material=object_mats[ord(g['body'][-1])-65]
  elif name in ['sculpted_cover','lid']:material=plastic
  elif 'tire' in name or 'caster' in name or name=='chassis_shell':material=rubber
  elif 'screw' in name or name=='hub_cap':material=metal
  elif 'sensor' in name:material=glass
  for o in parts:o.parent=root;o.data.materials.append(material)
 # Fibres run continuously along the actual four-link collision strand. No animation interpolation.
 curves=[]
 for strand in range(15):
  ids=[hair[f'hair_{strand}_{k}'] for k in range(4)]
  for k in range(7):
   angle=k*2*math.pi/7;offset=Vector((0.0017*math.cos(angle),0.0017*math.sin(angle),0))
   curve=bpy.data.curves.new('continuous nylon strand','CURVE');curve.dimensions='3D';curve.resolution_u=1;curve.bevel_depth=0.00055;curve.bevel_resolution=2
   poly=curve.splines.new('POLY');poly.points.add(4);obj=bpy.data.objects.new(f'fiber_{strand}_{k}',curve);bpy.context.collection.objects.link(obj);obj.data.materials.append(fibre);curves.append((poly,ids,offset))
 # Small collars on the brush support convey an assembled joint, following its rigid transform.
 mount=next(root for i,root in roots.items() if job['geoms'][i]['name']=='brush_mount')
 for z in [-0.06,0.06]:
  bpy.ops.mesh.primitive_cylinder_add(vertices=48,radius=0.015,depth=0.008,location=(0,0,z));o=bpy.context.object;o.parent=mount;o.data.materials.append(dark);bevel(o,0.001);smooth(o)
 for pos,power,size in [((-0.6,-0.3,2.5),100,2.1),((0.7,0.4,2.1),45,1.6)]:
  bpy.ops.object.light_add(type='AREA',location=pos);o=bpy.context.object;o.data.energy=power;o.data.shape='DISK';o.data.size=size;o.rotation_euler=(Vector((0,0,0))-o.location).to_track_quat('-Z','Y').to_euler()
 bpy.ops.object.camera_add();camera=bpy.context.object;scene.camera=camera;camera.data.sensor_fit='VERTICAL';camera.data.sensor_height=24;camera.data.lens=12/math.tan(math.radians(job['fovy'])/2);camera.data.clip_start=0.005;camera.data.clip_end=20
 def render_frame(frame,index,output):
  for i,o in roots.items():
   o.location=frame['position'][i];o.rotation_mode='QUATERNION';o.rotation_quaternion=Matrix(frame['rotation'][i]).to_quaternion()
   name=job['geoms'][i]['name']
   if name=='room_north':o.location.y-=0.02
   elif name=='room_south':o.location.y+=0.02
   elif name=='room_east':o.location.x-=0.02
   elif name=='room_west':o.location.x+=0.02
  for poly,ids,offset in curves:
   points=[]
   for j,i in enumerate(ids):
    R=Matrix(frame['rotation'][i]);c=Vector(frame['position'][i]);half=job['geoms'][i]['size'][1]
    if j==0:points.append(c+R@(offset+Vector((0,0,half))))
    points.append(c+R@(offset+Vector((0,0,-half))))
   for point,co in zip(poly.points,points):point.co=(*co,1)
  camera.location=frame['camera_position'];camera.rotation_mode='QUATERNION';camera.rotation_quaternion=Matrix(frame['camera_rotation']).to_quaternion()
  if a.overview:
   camera.location=(0.12,-0.65,1.3);camera.rotation_quaternion=(Vector((-0.25,0,0.06))-camera.location).to_track_quat('-Z','Y');camera.data.lens=14
  scene.render.filepath=str(output);start=time.perf_counter();bpy.ops.render.render(write_still=True);return {'frame':index,'time':frame['time'],'render_seconds':time.perf_counter()-start}

 if a.serve:
  print('D102_READY',flush=True)
  for line in sys.stdin:
   request=json.loads(line);incoming=json.loads(Path(request['job']).read_text())
   assert incoming['geoms']==job['geoms'], 'Geometry changed; create a new renderer'
   target=Path(request['output']);target.parent.mkdir(parents=True,exist_ok=True)
   row=render_frame(incoming['frames'][0],0,target)
   print('D102_DONE '+json.dumps(row),flush=True)
  return
 indices=[int(x) for x in a.frames.split(',')];receipt=[]
 for index in indices:receipt.append(render_frame(job['frames'][index],index,a.output/f'{index:04d}.png'))
 if a.save_scene:bpy.ops.wm.save_as_mainfile(filepath=str((a.output/'scene.blend').resolve()))
 (a.output/'receipt.json').write_text(json.dumps({'blender':bpy.app.version_string,'renderer':'Cycles '+device,'samples':a.samples,'gpu_denoising':scene.cycles.denoising_use_gpu,'denoiser':scene.cycles.denoiser,'devices':[d.name for d in prefs.devices if d.use] if device=='CUDA' else ['CPU'],'resolution':[a.width,a.width*3//4],'view':'overview review only' if a.overview else 'original ego calibration','source_states_sha256':job['source_states_sha256'],'renderer_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'frames':receipt,'status':'candidate RGB; validation recorded separately'},indent=2))
if __name__=='__main__':main()
