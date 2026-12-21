"""Private baked workcell assets; body-local bindings and reusable live boot mesh."""
import json,hashlib,math
from pathlib import Path

def asset_dir():
 local=Path(__file__).with_name('workcell_assets');staged=Path(__file__).with_name('assets')/'workcell_v7'
 return staged if (staged/'manifest.json').exists() else local

def style(bpy,robot_scene,bodies,cams):
 from mathutils import Matrix
 root=asset_dir();manifest=json.loads((root/'manifest.json').read_text());library=root/'geometry.blend'
 if hashlib.sha256(library.read_bytes()).hexdigest()!=manifest['library_sha256']:raise RuntimeError('Workcell asset hash mismatch')
 use_baked_wire='wire_B_46' in bodies
 for o in list(robot_scene.objects):
  if o.type in ['MESH','FONT','CURVE','LIGHT']:
   # Wire capsules follow the current compiled discretization, not old baked links.
   o.hide_render=not (not use_baked_wire and o.type=='MESH' and o.parent and o.parent.name.startswith('wire_'))
 with bpy.data.libraries.load(str(library),link=False) as (src,dst):
  dst.meshes=[r['mesh'] for r in manifest['objects']];dst.worlds=[manifest['world']]
 robot_scene.world=dst.worlds[0]
 for r,mesh in zip(manifest['objects'],dst.meshes):
  if not use_baked_wire and r['parent'] and r['parent'].startswith('wire_'):continue
  o=bpy.data.objects.new(r['name'],mesh);robot_scene.collection.objects.link(o)
  if r['parent']:o.parent=bodies[r['parent']]
 for r in manifest['lights']:
  d=bpy.data.lights.new('wc '+r['name'],'AREA');d.energy=r['energy'];d.size=r['size'];d.size_y=r['size_y'];d.shape='RECTANGLE';d.color=r['color']
  o=bpy.data.objects.new(d.name,d);robot_scene.collection.objects.link(o);o.matrix_world=Matrix(r['matrix'])
 robot_scene.view_settings.view_transform=manifest['view_transform'];robot_scene.view_settings.exposure=manifest['exposure']
 # Existing fixed robot bases are at z=0; new tabletop is at z=-.008.
 for x,y in [(-.46,-.10),(.46,.29)]:
  bpy.ops.mesh.primitive_cube_add(size=1,location=(x,y,-.004));o=bpy.context.object;o.name='wc robot mounting plate';o.dimensions=(.18,.18,.008);bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
  o.data.materials.append(bpy.data.materials['study cast aluminium']);m=o.modifiers.new('edge break','BEVEL');m.width=.001;m.segments=2
 me=bpy.data.meshes.new('wc flexible boot');me.from_pydata([(0,0,0)]*(21*48),[],[(i*48+j,i*48+(j+1)%48,(i+1)*48+(j+1)%48,(i+1)*48+j) for i in range(20) for j in range(48)])
 for p in me.polygons:p.use_smooth=True
 o=bpy.data.objects.new('wc flexible boot',me);robot_scene.collection.objects.link(o);me.materials.append(bpy.data.materials['study elastomer'])
 robot_scene['workcell_revision']='workcell-v7';robot_scene['workcell_boot_updates']=0

def update(bpy,robot_scene,bodies,visual_state):
 from mathutils import Vector
 bpy.context.view_layer.update()
 plug=bodies['plug'];p0=plug.matrix_world@Vector((-.024,0,0));p1=plug.matrix_world@Vector((-.039,0,0));p3=bodies['wire_B_last'].location.copy()
 p2=p3+bodies['wire_B_last'].matrix_world.to_3x3()@Vector((.008,0,0))
 coords=[]
 for i in range(21):
  t=i/20;p=(1-t)**3*p0+3*(1-t)**2*t*p1+3*(1-t)*t*t*p2+t**3*p3
  tangent=3*(1-t)**2*(p1-p0)+6*(1-t)*t*(p2-p1)+3*t*t*(p3-p2)
  if tangent.length<1e-10:tangent=Vector((1,0,0))
  tangent.normalize();ref=Vector((0,0,1)) if abs(tangent.z)<.95 else Vector((0,1,0));u=tangent.cross(ref).normalized();v=tangent.cross(u).normalized()
  r=.010*(1-t)+.0062*t+.00045*math.sin(t*math.pi*5)**2*math.sin(t*math.pi)
  for j in range(48):
   a=j*math.tau/48;coords.extend(p+r*(math.cos(a)*u+math.sin(a)*v))
 me=bpy.data.objects['wc flexible boot'].data;me.vertices.foreach_set('co',coords);me.update();robot_scene['workcell_boot_updates']+=1
