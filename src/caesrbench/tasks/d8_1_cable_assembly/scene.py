"""Workcell collision candidate. Preserve DOFs and inertias; change contact shapes."""
import json,math,xml.etree.ElementTree as ET
from pathlib import Path
import mujoco,numpy as np
from . import robot_scene as base

def assets():
 p=Path(__file__).with_name('assets')/'workcell_v7'
 return p if p.exists() else Path(__file__).with_name('workcell_assets')

def revise(xml,original):
 root=ET.fromstring(xml);root.set('model','d81-workcell-contact-v7');asset=root.find('asset');world=root.find('worldbody');bodies={b.get('name'):b for b in root.iter('body')};bodies['world']=world
 def remove(body,predicate):
  for g in list(bodies[body].findall('geom')):
   if predicate(g.get('name','')):bodies[body].remove(g)
 def box(body,name,pos,half):return base.box(bodies[body],name,pos,half,mass='0')
 def mesh(body,name,verts):
  ET.SubElement(asset,'mesh',name=name,vertex=base.vec(np.asarray(verts).ravel()))
  g=ET.SubElement(bodies[body],'geom',name=name,type='mesh',mesh=name,mass='0')
  if body.endswith(('_hand_positive','_hand_negative')):g.set('friction','.8 .003 .0001')
 # Preserve all affected dynamic bodies' aggregate mass properties explicitly.
 for name,b in bodies.items():
  if name=='world' or b.find('inertial') is not None:continue
  i=original.body(name).id
  if original.body_mass[i]>0:ET.SubElement(b,'inertial',mass=str(original.body_mass[i]),pos=base.vec(original.body_ipos[i]),quat=base.vec(original.body_iquat[i]),diaginertia=base.vec(original.body_inertia[i]))
 remove('plug',lambda n:n=='plug_rear')
 for side in ['left','right']:
  remove(side+'_hand_palm',lambda n:True)
  remove(side+'_arm_attachment',lambda n:n.startswith(side+'_adapter'))
  for label,z,r,h in [('flange',.008,.029,.006),('neck',.031,.022,.017),('front',.052,.030,.004)]:ET.SubElement(bodies[side+'_arm_attachment'],'geom',name='wc_'+side+'_'+label,type='cylinder',pos=base.vec((0,0,z)),size=base.vec((r,h)),mass='0')
  for sign in ['positive','negative']:remove(side+'_hand_'+sign,lambda n:True)
 for r in json.loads((assets()/'collisions.json').read_text()):mesh(r['body'],r['name'],r['vertices'])
 # Barrel shoulder plus continuous annulus approximated by convex wedges.
 mesh('plug','wc_plug_shoulder',[(x,r*math.cos(j*math.tau/32),r*math.sin(j*math.tau/32)) for x,r in [(-.010,.0145),(-.007,.0155),(.006,.0155),(.008,.013)] for j in range(32)])
 ET.SubElement(bodies['plug'],'geom',name='wc_cable_gland',type='cylinder',pos='-.027 0 0',size='.012 .003',quat='.7071067812 0 .7071067812 0',mass='0')
 remove('collar',lambda n:n.startswith('collar_segment_'))
 for i in range(48):
  verts=[]
  for x,radii in [(-.007,(.018,.022)),(-.0055,(.018,.02455)),(.0045,(.018,.02455)),(.007,(.018,.022))]:
   for a in [i*math.tau/48,(i+1)*math.tau/48]:
    for r in radii:verts.append((x,r*math.cos(a),r*math.sin(a)))
  mesh('collar','wc_ring_'+str(i),verts)
 # Open square bore and key slot: never use one convex hull for the receptacle.
 remove('socket',lambda n:n.startswith(('socket_side','socket_bottom','socket_top','socket_back','socket_mount')))
 for sign in [-1,1]:
  box('socket','wc_socket_side_'+str(sign),(.035,sign*.0204,0),(.011,.0066,.025))
  box('socket','wc_socket_top_'+str(sign),(.035,sign*.00865,.0194),(.011,.00515,.0056))
 box('socket','wc_socket_bottom',(.035,0,-.0194),(.011,.0138,.0056))
 box('socket','wc_socket_back',(.047,0,0),(.001,.027,.025))
 box('socket','wc_keyway_roof',(.035,0,.02275),(.011,.0035,.00225))
 # Two convex pieces provide the tapered pedestal and broad foot.
 profile=[(.026,-.026),(.052,-.026),(.056,-.087),(.061,-.092),(.022,-.092),(.028,-.083)]
 mesh('socket','wc_pedestal',[(x,y,z) for y in [-.025,.025] for x,z in profile])
 box('socket','wc_mounting_foot',(.043,0,-.096),(.0295,.048,.004))
 # Thick boot's conservative capsule follows the same physical end segment.
 for g in root.iter('geom'):
  if g.get('name')=='workbench':g.set('pos','0 0 -.027');g.set('size','.68 .47 .019')
  if g.get('name')=='task_board':g.set('contype','1');g.set('conaffinity','1')
 remove('world',lambda n:n=='source_clamp')
 box('world','wc_source_foot',(-.296,-.13,.003),(.020,.025,.003))
 box('world','wc_source_upright',(-.300,-.13,.024),(.006,.013,.018))
 ET.SubElement(world,'geom',name='wc_source_clamp',type='cylinder',pos='-.290 -.13 .045',size='.010 .007',quat='.7071067812 0 .7071067812 0',mass='0')
 for x in [-.61,.61]:
  for y in [-.40,.40]:box('world','wc_leg_'+str(x)+'_'+str(y),(x,y,-.36),(.0225,.0225,.275))
 for y in [-.465,.465]:box('world','wc_frame_'+str(y),(0,y,-.066),(.67,.014,.020))
 for i,(x,y) in enumerate([(-.46,-.10),(.46,.29)]):box('world','wc_robot_mount_'+str(i),(x,y,-.004),(.09,.09,.004))
 return ET.tostring(root,encoding='unicode')

class World(base.World):
 def __init__(self,mode='full',spec=base.Spec(),robots=False):
  super().__init__(mode,spec,robots)
  qpos=self.d.qpos.copy();ctrl=self.d.ctrl.copy();self.xml=revise(self.xml,self.m)
  self.m=mujoco.MjModel.from_xml_string(self.xml);self.d=mujoco.MjData(self.m)
  self.d.qpos[:]=qpos;self.d.ctrl[:]=ctrl
  self.qadr=self.m.jnt_qposadr[self.m.actuator_trnid[:,0]] if self.m.nu else np.array([],dtype=int);self.dadr=self.m.jnt_dofadr[self.m.actuator_trnid[:,0]] if self.m.nu else np.array([],dtype=int)
  # Recompile the expanded end segment so MuJoCo also rebuilds broad-phase bounds.
  # Preserve its manufactured mass/inertia while changing the contact envelope.
  import tempfile
  with tempfile.TemporaryDirectory() as tmp:
   target=Path(tmp)/'expanded.xml';mujoco.mj_saveLastXML(str(target),self.m);r=ET.fromstring(target.read_text())
  b=next(b for b in r.iter('body') if b.get('name')=='wire_B_last');bid=self.m.body('wire_B_last').id
  if b.find('inertial') is None:ET.SubElement(b,'inertial',mass=str(self.m.body_mass[bid]),pos=base.vec(self.m.body_ipos[bid]),quat=base.vec(self.m.body_iquat[bid]),diaginertia=base.vec(self.m.body_inertia[bid]))
  # The boot is tied to the manufactured plug/end-segment weld. Six short
  # capsules follow its curved centreline instead of enlarging the whole wire.
  mujoco.mj_forward(self.m,self.d)
  plug=self.d.body('plug');end=self.d.body('wire_B_last');R=end.xmat.reshape(3,3);P=plug.xmat.reshape(3,3)
  p0=R.T@(plug.xpos+P@np.array([-.024,0,0])-end.xpos)
  p1=R.T@(plug.xpos+P@np.array([-.039,0,0])-end.xpos);p2=np.array([.008,0,0]);p3=np.zeros(3)
  def point(t):return (1-t)**3*p0+3*(1-t)**2*t*p1+3*(1-t)*t*t*p2+t**3*p3
  def radius(t):return .010*(1-t)+.0062*t+.00045*math.sin(t*math.pi*5)**2*math.sin(t*math.pi)
  for i in range(6):
   a=i/6;b_t=(i+1)/6;rad=max(radius(t) for t in np.linspace(a,b_t,9))+.0018
   ET.SubElement(b,'geom',name='wc_boot_'+str(i),type='capsule',fromto=base.vec([*point(a),*point(b_t)]),size=str(rad),mass='0',friction='.45 .002 .0001')
  self.xml=ET.tostring(r,encoding='unicode');self.m=mujoco.MjModel.from_xml_string(self.xml);self.d=mujoco.MjData(self.m);self.d.qpos[:]=qpos;self.d.ctrl[:]=ctrl
  self.qadr=self.m.jnt_qposadr[self.m.actuator_trnid[:,0]];self.dadr=self.m.jnt_dofadr[self.m.actuator_trnid[:,0]]
  mujoco.mj_forward(self.m,self.d)

 def metadata(self):
  out=super().metadata();out.update(version="d81-workcell-contact-v7",scope="Opt-in workcell candidate; local short checks only, full qualification pending");return out
