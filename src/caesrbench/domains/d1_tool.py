"""Public static scene tools; validate/preview must run inside development sandbox."""
import argparse,json,sys,tempfile
from pathlib import Path
from caesrbench.runtime.d1_submission import inspect_package,seal_package
from caesrbench.domains.mesh_scene import parse_capture,MAX_BYTES
from caesrbench.domains.scene_tool import run_process

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=('inspect','package','validate','preview'));p.add_argument('--submission',required=True);p.add_argument('--public',required=True);p.add_argument('--blender',default='/opt/blender/blender');cameras=p.add_mutually_exclusive_group();cameras.add_argument('--camera');cameras.add_argument('--camera-json');p.add_argument('--width',type=int);p.add_argument('--height',type=int);p.add_argument('--output');p.add_argument('--scratch',default='/work');p.add_argument('--render-samples',type=int,default=32);p.add_argument('--device',choices=('CPU','CUDA'),default='CUDA');p.add_argument('--model-dir',default='/stage/models');p.add_argument('--gpu-count',type=int,choices=(1,2));p.add_argument('--cpu-threads',type=int);a=p.parse_args()
    if not 1<=a.render_samples<=4096:p.error('render samples must be between 1 and 4096')
    public=Path(a.public).resolve();root=Path(a.submission).resolve();profile=json.loads((public/'task_profile.json').read_text());task=profile['task_id']
    from caesrbench.runtime.d1_profiles import stage_allocation
    allocation=stage_allocation(task,'development').execution
    gpu_count=a.gpu_count or allocation.gpu_count
    cpu_threads=allocation.cpu_cores if a.cpu_threads is None else a.cpu_threads
    if gpu_count>allocation.gpu_count or not 1<=cpu_threads<=allocation.cpu_cores:
        p.error('Preview resources exceed development allocation')
    if a.command in ('inspect','package'):
        print(json.dumps((inspect_package if a.command=='inspect' else seal_package)(root,task)));return
    inspect_package(root,task)
    obs=json.loads((public/'observations.json').read_text());ids=[o['id'] for o in obs]
    custom = None
    if a.command == 'preview':
        if not a.output or not (a.camera or a.camera_json):
            p.error('preview requires --camera or --camera-json, plus --output')
        if a.camera is not None and a.camera not in ids:
            p.error('Unknown input camera ID')
        width, height = profile['image_sizes'][a.camera or ids[0]]
        if a.width is not None or a.height is not None:
            if not a.camera_json or a.width is None or a.height is None or min(a.width, a.height) <= 0:
                p.error('--width and --height require a custom camera and positive dimensions')
            width, height = a.width, a.height
        if a.camera_json:
            from caesrbench.domains.mesh_scene import parse_json, validate_camera
            limit = 4*1024**3 if task in ('D1.3', 'D1.5') else 512*1024**2
            with Path(a.camera_json).open('rb') as stream:
                raw = stream.read(limit + 1)
            if len(raw) > limit: p.error('Custom camera exceeds task total byte allowance')
            custom = validate_camera(parse_json(raw), width=width, height=height)
            # A custom ID is a label, never an output path or input inventory key.
            custom = dict(custom, id='custom_preview')
            if task == 'D1.5' and (custom['skew'] != 0 or any(custom['distortion']) or abs(custom['fx']-custom['fy']) > 1e-6):
                p.error('D1.5 native previews require square pixels, zero skew and zero distortion')
    with tempfile.TemporaryDirectory(dir=a.scratch,prefix='d1-tool-') as folder:
        work=Path(folder);capture=work/'capture.json'
        expression="import sys,runpy; sys.dont_write_bytecode=True; sys.path.insert(0,"+repr(str(public/'interface'))+"); sys.argv=['d1_build','--submission',"+repr(str(root))+",'--public',"+repr(str(public))+",'--output',"+repr(str(capture))+"]; runpy.run_module('caesrbench.domains.d1_build',run_name='__main__')"
        seconds=run_process([a.blender,'--background','--factory-startup','--disable-autoexec','--python-exit-code','2','--python-expr',expression],work,300)
        if task=='D1.5' or (task=='D1.3' and profile.get('capture_format')=='d1.3-frozen-blend-v1'):
            if task=='D1.3':
                from caesrbench.domains.d13_native_scene import read_capture
            else:
                from caesrbench.domains.native_scene import read_capture
            native=read_capture(capture,profile['image_sizes'])
            result=dict(valid=True,preparation_seconds=seconds,build_seconds=seconds,camera_ids=ids,
                        submission_format='d1-blend-scene-v1',executes_submission_program=False,
                        correctness_score=None,artifact='scene.blend')
            if task=='D1.3':
                prefix='D13_GEOMETRY '
                diagnostics=[line[len(prefix):] for line in (work/'process.log').read_text().splitlines()
                             if line.startswith(prefix)]
                if len(diagnostics)!=1:
                    raise ValueError('Missing D1.3 surface geometry preparation diagnostics')
                result['surface_geometry']=json.loads(diagnostics[0])
            if a.command=='preview':
                camera=custom or next(c for c in native['cameras'] if c['id']==a.camera)
                job=work/'job.json'
                job.write_text(json.dumps(dict(mode='render',image_sizes=profile['image_sizes'],
                    cameras=[dict(camera,width=width,height=height,**({'depth_camera':dict(camera,width=width,height=height)} if task=='D1.3' else {}))],samples=a.render_samples,device=a.device,gpu_count=gpu_count,cpu_threads=cpu_threads)))
                expression="import sys,runpy;sys.dont_write_bytecode=True;sys.path.insert(0,"+repr(str(public/'interface'))+");sys.argv=['native_worker','--capture',"+repr(str(capture))+",'--job',"+repr(str(job))+",'--output',"+repr(str(work/'renders'))+"];runpy.run_module('caesrbench.domains.native_worker',run_name='__main__')"
                if task=='D1.3':expression=expression.replace('caesrbench.domains.native_worker','caesrbench.domains.d13_native_worker')
                run_process([a.blender,'--background','--factory-startup','--disable-autoexec','--python-exit-code','2','--python-expr',expression],work,1200)
                import shutil
                shutil.copyfile(work/'renders'/(camera['id']+'.png'),Path(a.output).resolve())
                result.update(preview=a.output,render_samples=a.render_samples,device=a.device)
            print(json.dumps(result))
            return
        scene=parse_capture(capture.read_bytes(),ids,shared_intrinsics=profile['shared_intrinsics'],image_sizes=profile['image_sizes'])
        from caesrbench.domains.texture_assets import read_texture
        for texture in scene.get('textures',[]):read_texture(work,texture)
        result=dict(valid=True,preparation_seconds=seconds,build_seconds=seconds,camera_ids=ids,
                    submission_format='d1-blend-scene-v1',executes_submission_program=False,correctness_score=None)
        if task=='D1.4':
            from caesrbench.domains.human_capture import validate_human,read_artifact
            try:
                artifact=validate_human(scene,expected_sha256=read_artifact(root/'bodies.json')['bodies_sha256'],require_binding=True)
                from caesrbench.domains.smplx_numpy import regenerate_bodies
                generated=regenerate_bodies(artifact,a.model_dir)
                result['body_artifact_valid']=True
                result['regenerated_body_count']=len(generated)
            except ValueError as error:
                result.update(valid=False,body_artifact_valid=False,body_error=str(error))
        if a.command=='preview':
            script=work/'preview.py'
            camera=custom or next(c for c in scene['cameras'] if c['id']==a.camera)
            script.write_text("import sys,json\nsys.dont_write_bytecode=True\nsys.path.insert(0,"+repr(str(public/'interface'))+")\nfrom pathlib import Path\nfrom caesrbench.domains.mesh_renderer import load_scene,render_camera\ns=json.loads(Path("+repr(str(capture))+").read_text())\nc="+repr(camera)+"\nrender_camera(load_scene(s,Path("+repr(str(work))+")),c,Path("+repr(str(Path(a.output).resolve()))+"),width="+str(width)+",height="+str(height)+",samples="+str(a.render_samples)+",device="+repr(a.device)+")\n")
            run_process([a.blender,'--background','--factory-startup','--disable-autoexec','--python-exit-code','2','--python',str(script)],work,1200)
            result.update(preview=a.output,render_samples=a.render_samples,device=a.device)
        print(json.dumps(result))
        if not result['valid']:raise SystemExit(2)
if __name__=='__main__':main()
