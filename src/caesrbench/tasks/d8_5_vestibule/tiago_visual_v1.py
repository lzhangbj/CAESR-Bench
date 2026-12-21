"""Optional visual-only review candidate; never changes MuJoCo or the frozen dev-v2 look.
Procedural finishes and flat paint/lettering, no new contact obstacles or lights.
"""
import importlib.util
from pathlib import Path

def material(bpy,name,color,rough=.65,metal=0):
 m=bpy.data.materials.new(name);m.use_nodes=True
 p=m.node_tree.nodes.get('Principled BSDF');p.inputs['Base Color'].default_value=(*color,1);p.inputs['Roughness'].default_value=rough;p.inputs['Metallic'].default_value=metal
 return m,p

def noise_color(m,p,a,b,scale,stretch=(1,1,1)):
 n=m.node_tree.nodes;l=m.node_tree.links
 uv=n.new('ShaderNodeTexCoord');mul=n.new('ShaderNodeVectorMath');mul.operation='MULTIPLY';mul.inputs[1].default_value=stretch;l.new(uv.outputs['Generated'],mul.inputs[0])
 tex=n.new('ShaderNodeTexNoise');tex.inputs['Scale'].default_value=scale;tex.inputs['Detail'].default_value=2;l.new(mul.outputs[0],tex.inputs['Vector'])
 ramp=n.new('ShaderNodeValToRGB');ramp.color_ramp.elements[0].color=(*a,1);ramp.color_ramp.elements[1].color=(*b,1);l.new(tex.outputs['Fac'],ramp.inputs[0]);l.new(ramp.outputs[0],p.inputs['Base Color'])
 return ramp.outputs[0]

def style(bpy,scene,bodies,cams):
 spec=importlib.util.spec_from_file_location('baseline',Path(__file__).with_name('tiago_style.py'));base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base);base.style(bpy,scene,bodies,cams)
 wall,p=material(bpy,'v1_warm_mineral_paint',(.74,.73,.67),.84)
 # World-position paint band is flush with the unchanged wall faces.
 n=wall.node_tree.nodes;l=wall.node_tree.links;geo=n.new('ShaderNodeNewGeometry');xyz=n.new('ShaderNodeSeparateXYZ');l.new(geo.outputs['Position'],xyz.inputs[0]);mask=n.new('ShaderNodeMath');mask.operation='LESS_THAN';mask.inputs[1].default_value=.11;l.new(xyz.outputs['Z'],mask.inputs[0]);mix=n.new('ShaderNodeMixRGB');mix.inputs[1].default_value=(.74,.73,.67,1);mix.inputs[2].default_value=(.16,.20,.19,1);l.new(mask.outputs[0],mix.inputs[0]);l.new(mix.outputs[0],p.inputs['Base Color'])
 door,p=material(bpy,'v1_oak_laminate',(.34,.19,.08),.43)
 grain=noise_color(door,p,(.22,.105,.045),(.43,.26,.12),3,(3,38,1.2))
 n=door.node_tree.nodes;l=door.node_tree.links;uv=n.new('ShaderNodeTexCoord');xyz=n.new('ShaderNodeSeparateXYZ');l.new(uv.outputs['Generated'],xyz.inputs[0]);low=n.new('ShaderNodeMath');low.operation='LESS_THAN';low.inputs[1].default_value=.13;l.new(xyz.outputs['Z'],low.inputs[0]);mix=n.new('ShaderNodeMixRGB');l.new(grain,mix.inputs[1]);mix.inputs[2].default_value=(.32,.35,.36,1);l.new(low.outputs[0],mix.inputs[0]);l.new(mix.outputs[0],p.inputs['Base Color']);l.new(low.outputs[0],p.inputs['Metallic'])
 steel,p=material(bpy,'v1_satin_stainless',(.52,.56,.59),.27,.82)
 floor,p=material(bpy,'v1_vinyl_tiles',(.34,.37,.36),.69)
 n=floor.node_tree.nodes;l=floor.node_tree.links;geo=n.new('ShaderNodeNewGeometry');brick=n.new('ShaderNodeTexBrick');brick.offset=0;brick.inputs['Scale'].default_value=1;brick.inputs['Brick Width'].default_value=.60;brick.inputs['Row Height'].default_value=.60;brick.inputs['Mortar Size'].default_value=.0015;brick.inputs['Mortar Smooth'].default_value=.001;brick.inputs['Color1'].default_value=(.32,.35,.34,1);brick.inputs['Color2'].default_value=(.38,.40,.38,1);brick.inputs['Mortar'].default_value=(.22,.25,.24,1);l.new(geo.outputs['Position'],brick.inputs['Vector']);l.new(brick.outputs['Color'],p.inputs['Base Color'])
 shell,p=material(bpy,'v1_robot_powdercoat',(.79,.82,.80),.33,.12)
 dark,p=material(bpy,'v1_robot_graphite',(.055,.067,.073),.46,.16)
 rubber,p=material(bpy,'v1_grip_rubber',(.022,.027,.029),.88)
 goal,p=material(bpy,'v1_goal_floor_paint',(.09,.31,.36),.77)
 for obj in list(bpy.data.objects):
  if obj.type!='MESH':continue
  name=obj.name;mat=None
  if name.startswith(('wall','vest_','outer_')):mat=wall
  elif name.endswith('_panel'):mat=door
  elif name.startswith(('handle1','bar2')):mat=steel
  elif name=='ground':mat=floor
  elif name=='goal_mark':mat=goal
  elif '_visual_' in name:
   old=obj.data.materials[0] if obj.data.materials else None
   rgb=old.node_tree.nodes.get('Principled BSDF').inputs['Base Color'].default_value[:3] if old and old.use_nodes else (.5,.5,.5)
   mat=rubber if 'wheel' in name or 'finger' in name else (shell if sum(rgb)>1.2 else dark)
  if mat:obj.data.materials.clear();obj.data.materials.append(mat)
 for obj in bpy.data.objects:
  if obj.type=='LIGHT':obj.data.energy=80.;obj.data.color=(1.,.94,.84)
 bg=scene.world.node_tree.nodes['Background'];bg.inputs['Color'].default_value=(.66,.72,.80,1);bg.inputs['Strength'].default_value=.32
 scene.view_settings.view_transform='AgX';scene.view_settings.look='AgX - Medium High Contrast';scene.view_settings.exposure=.35
 # Flat typography on existing wall lintels, no objects in the robot's route.
 from mathutils import Matrix
 for i,x in enumerate([-.051,1.299]):
  curve=bpy.data.curves.new('v1_lintel_label','FONT');curve.body=['01 / VESTIBULE','02 / EXIT'][i];curve.size=.065;curve.align_x='CENTER';curve.extrude=0
  obj=bpy.data.objects.new('v1_lintel_label_'+str(i),curve);scene.collection.objects.link(obj);obj.location=(x,0,2.20);obj.rotation_mode='QUATERNION';obj.rotation_quaternion=Matrix(((0,0,-1),(-1,0,0),(0,1,0))).to_quaternion();obj.data.materials.append(dark)
