"""Candidate runner: GPU base + submitted fluid hooks + PBD-only/contact plugin."""
import argparse,importlib.util,json,math,os,time,sys
from pathlib import Path
import numpy as np
try:
    from .rotation import matrix, quaternion
    from .diagnostics import RunJournal
except ImportError:
    from rotation import matrix, quaternion
    from diagnostics import RunJournal
DT=1/1600
WITHHELD='<withheld>'   # stands for a hidden quantity in the scene files
WB_WITHHELD=-1.0e30     # the number the contact query carries instead (sdk/interface.h)

def native_scene(scene):
    """Per-body values for the rigid component, which sums the two bodies' friction and multiplies
    their restitution: the query then carries friction WB_WITHHELD, stiffness WB_WITHHELD and
    restitution -WB_WITHHELD. Values other than the marker pass unchanged."""
    per_body={'friction':WB_WITHHELD/2,'restitution':1e15}
    for body in scene['RigidBodies']:
        for key,value in per_body.items():
            if body.get(key)==WITHHELD:body[key]=value
    if scene['Simulation'].get('contactStiffnessRigidBody')==WITHHELD:scene['Simulation']['contactStiffnessRigidBody']=WB_WITHHELD
    return scene

def motion(t,pulses):
    x=v=0.
    for start,duration,amplitude in pulses:
        u=(t-start)/duration
        if 0<u<1:x+=amplitude*math.sin(math.pi*u)**2;v+=amplitude*math.pi/duration*math.sin(2*math.pi*u)
    return x,v

def run(a, *, native_type=None, solver_type=None, initialize_gpu=None, interaction=None):
    if not np.isfinite(a.duration) or a.duration<=0 or abs(a.duration*20-round(a.duration*20))>=1e-9:
        raise ValueError('duration must be a positive multiple of 0.05 s')
    a.out.mkdir(parents=True,exist_ok=False);states=a.out/'states';states.mkdir()
    journal=RunJournal(a.out);native=None;receipt=None
    try:
        if native_type is None:
            from native_adapter import Native
            native_type=Native
        if solver_type is None:
            from support import Solver
            solver_type=Solver
        if initialize_gpu is None:
            import taichi as ti
            def initialize_gpu():
                ti.init(arch=ti.cuda,default_fp=ti.f64,fast_math=False,device_memory_GB=4,offline_cache=True)
                if ti.lang.impl.current_cfg().arch!=ti.cuda:raise RuntimeError('CUDA backend required')
        if interaction is None:
            journal.phase='plugin_load'
            sys.path.append(str(Path(a.fluid_plugin).resolve().parent))
            spec=importlib.util.spec_from_file_location('candidate_fluid',a.fluid_plugin)
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            interaction=module.Interaction
        journal.phase='initialization'
        with np.load(a.inputs/'initial_input.npz',allow_pickle=False) as data:
            inputs={key:data[key] for key in data.files}
        initial={key:inputs[key] for key in ('velocities','pressure_rho2','pressure_rho2_v')}
        scene=json.loads((a.inputs/'scene.json').read_text())
        for body in scene['RigidBodies']:body['geometryFile']=str((a.inputs/Path(body['geometryFile']).name).resolve())
        scene.pop('FluidModels',None);journal.write('scene.json',native_scene(scene))
        native=native_type(a.library,a.out/'scene.json',a.contact_plugin)
        for i,row in enumerate(inputs['native']):native.set(i,row)
        initialize_gpu()
        journal.phase='plugin_initialize';plugin=interaction()
        journal.phase='solver_initialize'
        solver=solver_type(inputs['fluid'],inputs['boundary'],inputs['body'],inputs['volumes'],inputs['local'],initial,plugin)
        solver.rho.from_numpy(inputs['density']/1000)
        control=json.loads((a.controls or a.inputs/'controls.json').read_text())[a.case]
        components=json.loads((a.inputs/'geometry.json').read_text())['components']
        def save(t):
            journal.phase='output'
            b=native.get();x=solver.x.to_numpy()[:solver.n];v=solver.v.to_numpy()[:solver.n]
            fields=dict(positions=x,velocities=v,density=solver.rho.to_numpy()*1000,
                        pressure_rho2=solver.p.to_numpy(),pressure_rho2_v=solver.pv.to_numpy(),dt=DT,time=t,
                        body_positions=b[7:,22:25],
                        body_quaternions_xyzw=np.array([quaternion(r.reshape(3,3)) for r in b[7:,25:34]]),
                        body_velocities=b[7:,3:6],body_angular_velocities=b[7:,6:9],paddle_positions=b[5:7,22:25])
            if t==0:fields['density']=inputs['density'].copy()
            if not all(np.isfinite(z).all() for z in fields.values()):raise RuntimeError('nonfinite output state')
            np.savez_compressed(states/f'{round(t*20):04d}.npz',**fields)
            journal.last_output_time_s=t
        save(0.)
        for k in range(1,round(a.duration/DT)+1):
            journal.enter_step(k,k*DT)
            b=native.get();poses=np.c_[b[:,:9],np.array([matrix(q).ravel() for q in b[:,18:22]])]
            force,stats=solver.step_gpu(poses)
            journal.check_step(force,stats,int(solver.err[None]),DT)
            journal.phase='native_step';native.step(force,DT,(k-1)*DT)
            for i,key in [(5,'left'),(6,'right')]:
                x,v=motion(k*DT,control[key]);c=components[i];d=c['direction']
                native.set(i,np.r_[np.array(c['position'])+[d*x,0,0],inputs['native'][i,3:7],[d*v,0,0],[0,0,0]])
            journal.completed_steps=k
            if k%80==0:
                save(k*DT);journal.write('progress.json',dict(time=k*DT,wall_s=time.perf_counter()-journal.started))
        receipt=dict(duration=a.duration,frames=round(a.duration*20)+1,
                     contact_calls=[native.lib.d55_contact_calls(i) for i in [0,1]],
                     backend='Taichi CUDA float64 plus PBD-only support')
    except BaseException as exc:
        journal.failed(exc)
        raise
    finally:
        cleanup_error=None
        try:
            journal.phase='cleanup'
            if native is not None:native.close()
        except Exception as exc:
            cleanup_error=exc;journal.failed(exc)
        result=journal.finish(cleanup_error is None,receipt)
        if cleanup_error is not None and receipt is not None:raise cleanup_error
    print(json.dumps(result,allow_nan=False),flush=True)
    return result


def main():
    p=argparse.ArgumentParser()
    for key in ('inputs','out','library','fluid-plugin','contact-plugin'):
        p.add_argument('--'+key,type=Path,required=True)
    p.add_argument('--duration',type=float,required=True);p.add_argument('--case',required=True)
    p.add_argument('--controls',type=Path)
    run(p.parse_args())


if __name__=='__main__':main()
