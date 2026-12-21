"""Prepare submitted .blend assets in the separately supervised scene sandbox."""
import argparse
import json
from pathlib import Path
import sys

def main():
    import bpy
    from caesrbench.domains import scene_sdk
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--submission',required=True);parser.add_argument('--public',required=True);parser.add_argument('--output',required=True)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else None)
    root=Path(args.submission).resolve();profile=json.loads((Path(args.public)/'task_profile.json').read_text())
    from caesrbench.runtime.d1_submission import inspect_package
    inspect_package(root,profile['task_id'])
    human_artifact=None
    if profile['task_id']=='D1.4':
        from caesrbench.domains.human_capture import read_artifact
        human_artifact=read_artifact(root/'bodies.json')
    from caesrbench.domains.blend_submission import load_blend_submission
    sys.dont_write_bytecode=True
    load_blend_submission(root, scene_sdk, task_id=profile['task_id'],
                          image_sizes=profile['image_sizes'])
    Path(args.output).parent.mkdir(parents=True,exist_ok=True)
    if profile['task_id']=='D1.3' and profile.get('capture_format')=='d1.3-frozen-blend-v1':
        from caesrbench.domains.d13_native_scene import capture_scene
        capture_scene(args.output,profile['image_sizes'])
    elif profile['task_id']=='D1.5':
        from caesrbench.domains.native_scene import capture_scene
        capture_scene(args.output,profile['image_sizes'])
    else:
        scene_sdk.capture_scene(args.output,image_sizes=profile['image_sizes'],human_artifact=human_artifact)
if __name__=='__main__':main()
