"""Prepare an untrusted, finished Blender scene inside the isolated scene worker.

Only benchmark code runs. Loading a native asset still requires isolation from
the controller and private references; this module is not a sandbox itself.
"""
import argparse
import json
from pathlib import Path
import sys
import time


def main():
    import bpy
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--submission',required=True)
    parser.add_argument('--capture',required=True)
    parser.add_argument('--ready-marker',required=True)
    parser.add_argument('--start-marker',required=True)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import scene_sdk
    from blender_submission import inspect_package
    from blend_submission import load_blend_submission
    sys.dont_write_bytecode=True
    root=Path(args.submission).resolve()
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    bpy.context.scene.frame_set(1)
    bpy.context.scene.render.resolution_x=bpy.context.scene.render.resolution_y=512
    # The outer supervisor must observe readiness before allowing execution.
    # A guest-writable marker alone is NOT a trusted timer or resource boundary.
    Path(args.ready_marker).write_text(json.dumps({'event':'builder_initialized','monotonic':time.monotonic()}))
    # Do not open submitted assets before the outer supervisor starts its clock
    # and releases this gate. Qualification must protect the control directory.
    setup_deadline=time.monotonic()+300
    while not Path(args.start_marker).is_file():
        if time.monotonic()>=setup_deadline:
            raise RuntimeError('Infrastructure failure: supervisor did not release build gate')
        time.sleep(.05)
    inspect_package(root)
    load_blend_submission(root, scene_sdk, task_id='D1.1',
                          image_sizes={'image_%02d'%i: (512,512) for i in range(6)})
    scene_sdk.capture_scene(args.capture)


if __name__=='__main__':
    main()
