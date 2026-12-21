"""Native libuipc shell/affine-body coupled scene review; no model calls."""
import argparse,hashlib,json,os,resource,sys,time
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1';os.environ['OMP_NUM_THREADS']='1'
import numpy as np
from design import *
DURATION=6.

def write(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2)+'\n')
# Withheld quantities: the string '<withheld>' in design.py becomes the sentinel WB_WITHHELD in contact_tabular.
WB_WITHHELD=-1.0e30
def _num(v):return WB_WITHHELD if v=='<withheld>' else v

def run(root,name,native,plugin,mu,state,dt=DT,contact_stiffness=None,variant="reference",reset_mode="fresh",prefix="candidate_"):
 if not np.isfinite(mu) or mu<0:raise ValueError("Candidate friction must be finite and nonnegative")
 validate_dt(dt)
 if os.environ.get('D52_TENSION_CONTROL')=='1':
  revision=json.loads(Path(os.environ.get('D52_CONTROL_PLAN','artifacts/d5_2/refinement_20261022/control_revision_plan.json')).read_text())
  CASES[name]=dict(CASES[name],times=revision['times'],offsets=revision['offsets_m'],arcs={int(k):v for k,v in revision['arcs'].items()},revision='tension-maintaining candidate')
 sys.path.insert(0,str(native));import uipc
 if uipc.build_info()['version']!='0.0.28':raise RuntimeError('This review requires libuipc 0.0.28')
 from uipc import view,builtin
 from uipc.core import Engine,World,Scene,FiniteElementStateAccessorFeature,AffineBodyStateAccessorFeature
 from uipc.geometry import trimesh,tetmesh,label_surface,ground
 from uipc.constitution import ElasticModuli2D,StrainLimitingBaraffWitkinShell,DiscreteShellBending,SoftPositionConstraint,AffineBodyConstitution
 uipc.Logger.set_level(uipc.Logger.Level.Warn)
 out=root/name;out.mkdir(parents=True,exist_ok=False);start=time.monotonic();p=dict(PHYSICS,dt_s=dt)
 if contact_stiffness is not None:p['contact_stiffness']=contact_stiffness
 p['cloth_object_friction']=mu
 x,faces,grip=cloth_mesh();obj,tets,obj_faces,volume=object_mesh(CASES[name]['shape']);target=x[grip].copy()
 area=np.linalg.norm(np.cross(x[faces[:,1]]-x[faces[:,0]],x[faces[:,2]]-x[faces[:,0]]),axis=1)/2
 # Shell thickness parameter is a radius, hence physical thickness 2r.
 masses=np.zeros(len(x))
 for j in range(3):np.add.at(masses,faces[:,j],area*(2*p['thickness_radius_m'])*p['density_kg_m3']/3)
 cfg=Scene.default_config();cfg['dt']=dt;cfg['gravity']=[[0.],[-9.81],[0.]]
 cfg['contact']['d_hat']=p['contact_distance_m'];cfg['contact']['d_hat_relative']=0.;cfg['contact']['eps_velocity']=p['friction_velocity_m_s'];cfg['contact']['eps_velocity_relative']=0.
 p['solver_velocity_tol_m_s']=float(os.environ.get('D52_VELOCITY_TOL',p['solver_velocity_tol_m_s']));cfg['newton']['velocity_tol']=p['solver_velocity_tol_m_s'];cfg['newton']['velocity_tol_relative']=0.;cfg['newton']['max_iter']=400;cfg['newton']['semi_implicit']['enable']=0;cfg['linear_system']['tol_rate']=float(os.environ.get('D52_LINEAR_TOL','1e-5'));cfg['line_search']['max_iter']=30
 
 if os.environ.get('D52_FIXED_CORRIDOR')=='1':
  raise ValueError('Fixed numerical configuration required')
 scene=Scene(cfg);tab=scene.contact_tabular();tab.default_model(_num(p['self_friction']),_num(p['contact_stiffness']))
 ce=tab.create('cloth');be=tab.create('object');ge=tab.create('table')
 import ctypes
 from plugin_session import PluginSession
 session=PluginSession(native,plugin,prefix=prefix,state=state)
 route_lib=session.native

 for a,b,mu in [(ce,ce,p['self_friction']),(ce,be,p['cloth_object_friction']),(ce,ge,p['cloth_table_friction']),(be,ge,p['object_table_friction'])]:tab.insert(a,b,_num(mu),_num(p['contact_stiffness']),enable=not(variant=='disabled_contact' and a is ce and b is be))
 mesh=trimesh(to_native(x),faces);label_surface(mesh)
 StrainLimitingBaraffWitkinShell().apply_to(mesh,stretch_moduli=ElasticModuli2D.youngs_poisson(p['stretch_E'],p['poisson']),shear_moduli=ElasticModuli2D.youngs_poisson(p['shear_E'],p['poisson']),mass_density=p['density_kg_m3'],thickness=p['thickness_radius_m'],strain_rate=p['extension_cubic_rate'])
 DiscreteShellBending().apply_to(mesh,p['bending_E'],p['poisson']);SoftPositionConstraint().apply_to(mesh,1.)
 view(mesh.vertices().find(builtin.is_constrained))[grip]=1
 strength=view(mesh.vertices().find('strength_ratio'));strength[grip]=(p['attachment_stiffness_N_m']*dt**2/masses[grip]).reshape(strength[grip].shape)
 ce.apply_to(mesh);cloth_obj=scene.objects().create('cloth');cloth_obj.geometries().create(mesh)
 body=tetmesh(to_native(obj),tets);label_surface(body);AffineBodyConstitution().apply_to(body,p['rigid_kappa'],p['object_mass_kg']/volume);be.apply_to(body);scene.objects().create('object').geometries().create(body)
 floor=ground(0);ge.apply_to(floor);scene.objects().create('table').geometries().create(floor)
 def animate(info):
  geo=info.geo_slots()[0].geometry();v=view(geo.vertices().find(builtin.aim_position));v[grip]=to_native(target).reshape(v[grip].shape)
 scene.animator().insert(cloth_obj,animate)
 engine=Engine('cuda',str(out/'native'));world=World(engine);world.init(scene)
 if not world.is_valid():raise RuntimeError('invalid native initialization')
 fa=world.features().find(FiniteElementStateAccessorFeature);fb=fa.create_geometry()
 for attr in [builtin.position,builtin.velocity]:fb.vertices().create(attr,uipc.Vector3.Zero())
 aa=world.features().find(AffineBodyStateAccessorFeature);ab=aa.create_geometry();ab.instances().create(builtin.transform,uipc.Matrix4x4.Identity());ab.instances().create(builtin.velocity,uipc.Matrix4x4.Zero())
 def read_state():
  fa.copy_to(fb);aa.copy_to(ab)
  xx=to_public(np.asarray(fb.positions().view()).reshape(-1,3).copy());vv=to_public(np.asarray(fb.vertices().find(builtin.velocity).view()).reshape(-1,3).copy());H=np.asarray(ab.transforms().view()).reshape(-1,4,4)[0].copy();V=np.asarray(ab.instances().find(builtin.velocity).view()).reshape(-1,4,4)[0].copy()
  pts=np.column_stack([to_native(obj),np.ones(len(obj))]);oo=to_public((pts@H.T)[:,:3]);ov=to_public((pts@V.T)[:,:3]);return xx,vv,oo,ov,H,V
 stats=[]
 def advance():
  session.begin()
  try:
   world.advance();world.retrieve()
   if not world.is_valid():raise RuntimeError('native solver invalid')
   step_stats=engine.frame_stats()
   if not step_stats.get('completed') or not step_stats.get('converged'):raise RuntimeError(f'Incomplete or unconverged solver step {session.step+1}: {step_stats}')
   if state=='stateful':
    accepted=read_state();session.commit(accepted[0],accepted[2])
   else:session.commit()
  except BaseException as exc:
   if session.active:session.rollback()
   write(out/'failure.json',dict(step=session.step+1,error=repr(exc),elapsed_s=time.monotonic()-start))
   write(out/'frame_stats.json',stats)
   write(out/'lifecycle.json',session.report())
   raise
  if os.environ.get('D52_FRAME_STATS')=='1':stats.append(engine.frame_stats())
  if not world.is_valid():raise RuntimeError('native solver invalid')
  if time.monotonic()-start>1200:raise TimeoutError('per-case 1200 s cap')
 reset=np.load(Path(os.environ.get('D52_RESET_ROOT','artifacts/d5_2/scene_review_v5_20261022'))/name/'initial_state.npz')
 view(fb.positions())[:]=to_native(reset['cloth']).reshape(view(fb.positions()).shape);view(fb.vertices().find(builtin.velocity))[:]=0;fa.copy_from(fb)
 view(ab.transforms())[:]=reset['object_transform'].reshape(view(ab.transforms()).shape);view(ab.instances().find(builtin.velocity))[:]=0;aa.copy_from(ab)
 before=read_state();k=-1;settle_speed=0.;drift=0.
 np.testing.assert_allclose(before[0],reset['cloth'],atol=1e-10)
 np.testing.assert_allclose(before[2],reset['object_vertices'],atol=1e-10)
 np.savez_compressed(out/'initial_state.npz',cloth=before[0],cloth_velocity=np.zeros_like(before[0]),object_vertices=before[2],object_velocity=np.zeros_like(before[2]),object_transform=before[4])
 frames=[];objects=[];object_velocities=[];velocities=[];targets=[];transforms=[];times=[]
 for tick in range(round(DURATION/dt)+1):
  t=tick*dt
  if tick%round(1/FPS/dt)==0:
   xx,vv,oo,ov,H,V=read_state();frames.append(xx);objects.append(oo);object_velocities.append(ov);velocities.append(vv);targets.append(target.copy());transforms.append(H);times.append(t)
  if tick<round(DURATION/dt):target=x[grip]+motion((tick+1)*dt,name);advance()
  if tick%round(1/dt)==0:print(name,'motion',t,'wall',round(time.monotonic()-start,1),flush=True)
 xx=np.array(frames);oo=np.array(objects);hh=np.array(transforms);edges=np.unique(np.sort(np.concatenate([faces[:,[0,1]],faces[:,[1,2]],faces[:,[2,0]]]),axis=1),axis=0);l=np.linalg.norm(x[edges[:,1]]-x[edges[:,0]],axis=1);strain=np.linalg.norm(xx[:,edges[:,1]]-xx[:,edges[:,0]],axis=-1)/l-1
 np.savez_compressed(out/'trajectory.npz',times_s=times,cloth=xx,cloth_velocity=velocities,object_vertices=oo,object_velocity=object_velocities,object_faces=obj_faces,cloth_faces=faces,rest_cloth=x,grip=grip,targets=targets,object_transform=hh)
 np.savez_compressed(out/'controls.npz',times_s=times,targets_m=targets,knot_times=CASES[name]['times'],offsets_m=CASES[name]['offsets'])
 # Triangle principal stretches distinguish shear from yarn-direction elongation.
 a=xx[:,faces[:,1]]-xx[:,faces[:,0]];b=xx[:,faces[:,2]]-xx[:,faces[:,0]]
 area_now=np.linalg.norm(np.cross(a,b),axis=-1)/2
 report=dict(status='candidate rollout; not self-scored',variant=variant,reset_mode=reset_mode,reset_source='public exact initial_state.npz',settle_and_hold_performed_here=False,engine=uipc.build_info(),case=CASES[name],physics=p,native_config=cfg,cloth_vertices=len(x),cloth_triangles=len(faces),object_vertices=len(obj),frames=len(times),elapsed_s=time.monotonic()-start,peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,settle_time_cap_s=20,settle_steps=k+1,settle_max_speed_m_s=float(settle_speed),stationary_hold_max_drift_m=float(drift),max_edge_extension=float(strain.max()),max_edge_compression=float(-strain.min()),minimum_area_ratio=float((area_now/area).min()),min_cloth_height_m=float(xx[:,:,2].min()),min_object_height_m=float(oo[:,:,2].min()),max_grip_residual_m=float(np.linalg.norm(xx[:,grip]-np.array(targets),axis=-1).max()),max_rigid_singular_value_error=float(abs(np.linalg.svd(hh[:,:3,:3],compute_uv=False)-1).max()),finite=bool(np.isfinite(xx).all() and np.isfinite(oo).all()),model_calls=0,
 limitations=['Candidate output; external evaluator validates and scores it','Fixed simulated task, not real-world material calibration'])

 if stats:write(out/'frame_stats.json',stats)
 if os.environ.get('D52_DISPATCH_COUNTERS')=='1':
  import ctypes
  lib=ctypes.CDLL(str(native/'uipc/_native/libuipc_backend_cuda.so'));counts={}
  for kind in ['normal','frictional']:
   f=getattr(lib,'d52_'+kind+'_call_counts',None)
   if f is not None:
    a=ctypes.c_ulonglong();b=ctypes.c_ulonglong();f(ctypes.byref(a),ctypes.byref(b));counts[kind]=dict(energy=a.value,assemble=b.value)
  write(out/'dispatch_counts.json',counts)
 
 counts={}
 for tag in ['sn','sf','pn','pf']:
  e=ctypes.c_ulonglong();a=ctypes.c_ulonglong();fn=getattr(route_lib,'d52_plugin_counts_'+tag);fn.argtypes=[ctypes.POINTER(ctypes.c_ulonglong)]*2;fn(ctypes.byref(e),ctypes.byref(a));counts[tag]=dict(energy=e.value,assemble=a.value)
 write(out/'plugin_counts.json',counts)

 write(out/'lifecycle.json',session.report())
 write(out/'receipt.json',report);print(name,'COMPLETE',json.dumps({k:report[k] for k in ['max_edge_extension','stationary_hold_max_drift_m','elapsed_s']}),flush=True)

if __name__=='__main__':
 p=argparse.ArgumentParser()
 p.add_argument('--root',type=Path,required=True);p.add_argument('--case',choices=CASES,required=True)
 p.add_argument('--plugin',type=Path,required=True);p.add_argument('--friction',type=float,required=True)
 p.add_argument('--state',choices=['stateless','stateful'],required=True)
 p.add_argument('--duration',type=float,choices=[.04,.2,.8,6.],default=6.,help='Short development prefixes are not final submissions')
 p.add_argument('--control',type=Path,default=Path(__file__).parent/'control.json')
 a=p.parse_args();public=Path(__file__).resolve().parent.parent
 DURATION=a.duration
 os.environ['D52_TENSION_CONTROL']='1';os.environ['D52_CONTROL_PLAN']=str(a.control.resolve())
 os.environ['D52_RESET_ROOT']=str(public/'sdk/resets');os.environ['D52_FRAME_STATS']='1'
 for key in ['D52_FIXED_CORRIDOR','D52_VELOCITY_TOL','D52_LINEAR_TOL']:os.environ.pop(key,None)
 run(a.root.resolve(),a.case,public/'native',a.plugin.resolve(),a.friction,a.state)
