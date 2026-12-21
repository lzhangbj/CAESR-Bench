"""Public development CLI. Run ONLY inside the coding-agent sandbox.

This tool loads untrusted .blend assets during validate/preview. It does not create
an isolation boundary. Frozen evaluation must use the separately supervised
builder and independent judge; never invoke this tool in a trusted controller.
"""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode=True


def run_process(argv, directory, seconds, *, ready=None, start=None):
    """Development wall clock includes startup; outer session remains authoritative."""
    log=Path(directory)/'process.log'
    began=time.monotonic()
    with log.open('wb') as output:
        process=subprocess.Popen(argv,stdout=output,stderr=subprocess.STDOUT,start_new_session=True)
        try:
            while process.poll() is None:
                if ready is not None and ready.is_file() and not start.exists():
                    start.write_text('development tool: active session clock is already running\n')
                if time.monotonic()-began>seconds:
                    raise TimeoutError('Development tool command deadline reached')
                if log.stat().st_size>1024*1024:
                    raise ValueError('Development tool diagnostic output exceeds 1 MiB')
                time.sleep(.05)
            if process.returncode:
                with log.open('rb') as stream:
                    stream.seek(max(0,log.stat().st_size-8192))
                    tail=stream.read(8192).decode('utf-8',errors='replace')
                raise ValueError('Scene command failed: '+tail)
        finally:
            try:
                os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
    return time.monotonic()-began


def main():
    from blender_submission import inspect_package,seal_package
    from mesh_scene import parse_capture,parse_camera,MAX_BYTES
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('inspect','package','validate','preview'))
    parser.add_argument('submission')
    parser.add_argument('--blender',default='/opt/blender/blender')
    cameras=parser.add_mutually_exclusive_group()
    cameras.add_argument('--camera')
    cameras.add_argument('--camera-json',help='Your own camera JSON; never a hidden evaluation camera')
    parser.add_argument('--device',choices=('CPU','CUDA'),default='CPU')
    parser.add_argument('--output')
    parser.add_argument('--observations-manifest',default='/public/observations/manifest.json')
    parser.add_argument('--scratch',default='/work')
    args=parser.parse_args()
    root=Path(args.submission).resolve()
    if args.command in ('inspect','package'):
        print(json.dumps((seal_package if args.command=='package' else inspect_package)(root)))
        return
    if args.command=='preview' and (not (args.camera or args.camera_json) or not args.output):
        parser.error('preview requires --camera or --camera-json, plus --output')
    inspect_package(root)
    manifest=json.loads(Path(args.observations_manifest).read_bytes())
    camera_ids=[record['id'] for record in manifest]
    if len(camera_ids)!=6 or len(set(camera_ids))!=6:
        raise ValueError('Expected six unique observation IDs')
    if args.camera is not None and args.camera not in camera_ids:
        raise ValueError('Unknown registered observation camera ID')
    custom=None
    if args.camera_json:
        with open(args.camera_json,'rb') as stream:
            custom=parse_camera(stream.read(MAX_BYTES+1))
    sdk=Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix='scene-tool-',dir=args.scratch) as folder:
        scratch=Path(folder)
        capture=scratch/'capture.json'
        ready,start=scratch/'ready.json',scratch/'start'
        build_seconds=run_process([args.blender,'--background','--factory-startup','--disable-autoexec',
                                   '--python-exit-code','2','--python',str(sdk/'blender_build.py'),'--',
                                   '--submission',str(root),'--capture',str(capture),
                                   '--ready-marker',str(ready),'--start-marker',str(start)],scratch,300,
                                   ready=ready,start=start)
        if capture.is_symlink() or not capture.is_file() or capture.stat().st_size>MAX_BYTES:
            raise ValueError('Invalid bounded capture file')
        with capture.open('rb') as stream:
            scene=parse_capture(stream.read(MAX_BYTES+1),camera_ids)
        if scene.get('textures'):
            from texture_assets import read_texture
            for texture in scene['textures']:
                read_texture(scratch,texture)
        result={'valid':True,'preparation_seconds':build_seconds,'build_seconds':build_seconds,
                'submission_format':'d1-blend-scene-v1','executes_submission_program':False,
                'mesh_nodes':len(scene['meshes']),
                'vertices':sum(len(mesh['vertices']) for mesh in scene['meshes']),
                'triangles':sum(len(mesh['triangles']) for mesh in scene['meshes']),
                'camera_ids':camera_ids,'textures':len(scene.get('textures',[])),
                'correctness_score':None}
        if args.command=='preview':
            camera_args=['--camera',args.camera]
            if custom is not None:
                custom_path=scratch/'custom-camera.json'
                custom_path.write_text(json.dumps(custom,allow_nan=False))
                camera_args=['--camera-json',str(custom_path)]
            result['render_seconds']=run_process([
                args.blender,'--background','--factory-startup','--disable-autoexec','--python-exit-code','2',
                '--python',str(sdk/'mesh_renderer.py'),'--','--capture',str(capture),*camera_args,
                '--device',args.device,'--output',str(Path(args.output).resolve()),'--camera-ids',*camera_ids],scratch,1200)
            result['preview']=str(Path(args.output))
        print(json.dumps(result))


if __name__=='__main__':
    try:
        main()
    except (ValueError,TimeoutError,OSError) as exc:
        print(json.dumps({'valid':False,'error':str(exc)[-8192:]}))
        sys.exit(1)
