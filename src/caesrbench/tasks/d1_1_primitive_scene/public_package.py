"""Allowlist export for the images-only D1.1 development package.

No private generator imports. Never recursively copy a case root to a session.
The bundle remains explicitly non-session-ready until full integration passes.
"""
import argparse
import hashlib
import json
from pathlib import Path

from caesrbench.perception.png import decode_rgb_png
from caesrbench.domains.scene_limits import PROFILE,PACKAGE_BYTES,CAPTURE_BYTES,PACKAGE_FILES,MANIFEST_BYTES,VERTICES,TRIANGLES,TEXTURE_SIDE,TEXTURE_PIXELS

IMAGE_IDS=tuple('image_%02d'%i for i in range(6))
from caesrbench.runtime.d1_instructions import task_prompt, interface_readme

PROMPT = task_prompt('D1.1')


def declared_budget():
    """Reviewable contract, deliberately not a live resource/deadline claim."""
    common=dict(memory_mib=32768,gpu_count=1,gpu_model='NVIDIA H100 80 GB',
                whole_gpu=True,shared_memory_mib=1024,shared_memory_included_in_ram=True,
                processes=256,open_files_per_process=1024,storage_medium='disk')
    return dict(schema='d1.1-declared-budget-v2',profile=PROFILE,session_ready=False,enforcement_qualified=False,
                submission_deadline_utc=None,clock_start='trusted stage readiness',
                setup_and_queue_excluded=True,finalization_warning_seconds=600,
                stages=dict(development=dict(common,cpu_cores=8,workspace_mib=32768,seconds=6000),
                            build=dict(common,cpu_cores=4,workspace_mib=16384,seconds=300,purpose='scene_preparation',executes_submission_program=False),
                            judge=dict(common,cpu_cores=4,workspace_mib=16384,seconds=1200)),
                source=dict(total_bytes=PACKAGE_BYTES,files=PACKAGE_FILES,file_bytes=None,manifest_bytes=MANIFEST_BYTES,
                            path_bytes=4096,path_component_bytes=255,path_components=64,transfer_manifest_bytes=MANIFEST_BYTES),
                capture=dict(total_bytes=CAPTURE_BYTES,files=PACKAGE_FILES,file_bytes=None),
                geometry=dict(vertices=VERTICES,triangles=TRIANGLES),
                textures=dict(max_side=TEXTURE_SIDE,total_decoded_pixels=TEXTURE_PIXELS),
                agent_actions=None,provider_attempts=None,
                note='Design limits only. No real agent session may use this unqualified development bundle.')


def package(observations):
    """Return bytes keyed by safe relative paths; input map is exactly six PNGs."""
    if set(observations)!=set(IMAGE_IDS):
        raise ValueError('Exactly the six public image IDs are required')
    files={}
    manifest=[]
    for name in IMAGE_IDS:
        image=decode_rgb_png(observations[name])
        if (image.width,image.height)!=(512,512):
            raise ValueError('D1.1 input dimensions must be 512 by 512')
        # Decode/re-encode removes EXIF/text/other source metadata, preserving RGB.
        data=image.png()
        if len(data)>1024*1024:
            raise ValueError('Public image byte limit')
        path='observations/'+name+'.png'
        files[path]=data
        manifest.append(dict(id=name,path=path,width=512,height=512,
                             sha256=hashlib.sha256(data).hexdigest()))
    files['observations/manifest.json']=(json.dumps(manifest,indent=2)+'\n').encode()
    files['TASK.md']=PROMPT.encode()
    files['budget.json']=(json.dumps(declared_budget(),indent=2)+'\n').encode()
    files['interface/README.md'] = interface_readme('D1.1').encode()
    domains=Path(__file__).resolve().parents[2]/'domains'
    for name in ('scene_sdk.py','mesh_scene.py','mesh_renderer.py','blender_build.py','scene_tool.py','camera_projection.py','texture_assets.py','scene_limits.py','blend_submission.py','minimal_scene.py'):
        files['interface/'+name]=(domains/name).read_bytes()
    files['interface/CAMERAS.md']=(domains/'CAMERA_INTERFACE.md').read_bytes()
    files['interface/SCENE.md']=(domains/'SCENE_INTERFACE.md').read_bytes()
    files['interface/BLEND_SUBMISSION.md']=(domains/'BLEND_SUBMISSION.md').read_bytes()
    perception=domains.parent/'perception'
    files['interface/image_png.py']=(perception/'png.py').read_bytes().replace(
        b'from .evidence import RGBImage',b'from image_evidence import RGBImage')
    files['interface/image_evidence.py']=(perception/'evidence.py').read_bytes()
    files['interface/blender_submission.py']=(Path(__file__).parent/'blender_submission.py').read_bytes()
    if sum(map(len,files.values()))>8*1024*1024 or len(files)>256:
        raise ValueError('Public package limit')
    return files


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--observations',required=True)
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    source=Path(args.observations)
    evidence={}
    for name in IMAGE_IDS:
        path=source/(name+'.png')
        if path.is_symlink() or not path.is_file() or path.stat().st_size>1024*1024:
            raise ValueError('Invalid input image file')
        evidence[name]=path.read_bytes()
    files=package(evidence)
    target=Path(args.output)
    target.mkdir(parents=True,exist_ok=False)
    target.chmod(0o700)
    for name,data in files.items():
        path=target/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(data)
    print(json.dumps({'files':len(files),'bytes':sum(map(len,files.values())),
                      'status':'development_only_not_session_ready'}))


if __name__=='__main__':
    main()
