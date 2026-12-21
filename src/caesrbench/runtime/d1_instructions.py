"""Agent-facing reconstruction instructions, separate from private evaluation."""

TARGETS = {
    'D1.1': 'Reconstruct the complete static scene visible in the supplied images.',
    'D1.2': 'Reconstruct the detailed object and its supporting structure visible in the supplied images.',
    'D1.3': 'Reconstruct the whole observable room, including architecture, furniture, fixtures and small objects.',
    'D1.4': 'Reconstruct the clothed people and their relative positions. Also fit a SMPL-X body to each person and bind the person meshes to its body record.',
    'D1.5': 'Reconstruct the complete static outdoor scene, including terrain, vegetation, water, reflections, transmission, lighting and fog visible in the supplied images.',
}


def task_prompt(task_id):
    from .scene_instructions import QUALITY_GUIDANCE
    target = TARGETS[task_id]
    return f'''# {task_id}: scene reconstruction from images

{target}
Use the supplied multiview RGB images to reconstruct geometry, materials and
lighting. Keep one static scene across viewpoints. Estimate one camera for every
input image ID; use any common coordinate frame and positive uniform scale.
The observations manifest lists image paths, IDs and dimensions.
{'Estimate independent intrinsics for each input camera.' if task_id in ('D1.3', 'D1.4') else 'All input cameras must share the same intrinsics.'}
Read the camera interface for projection conventions.
No camera calibration, poses, depth or scene measurements are supplied.
Only supplied RGB is target evidence. Do not retrieve source/reference assets,
hidden images or cameras, or leaked solutions, including mirrors and relays.

Finish reconstruction during development. Submit scene.blend, scene.json,
summary.md, submission.json and all required self-contained assets.
{'Include bodies.json and person/context bindings in scene.json.' if task_id == 'D1.4' else ''}
Read interface/README.md for commands, supported features and a minimal example.
Read budget.json for resources. The controller announces the submission deadline
and remaining time. Save working notes in /work/memory and the scene package in
/work/submission. Save and validate a minimal package early, then improve it.
Package, validation and public_check checkpoints are not final submission.
Explicitly submit before the deadline; acceptance freezes the submitted bytes.
Repair rejected submissions within the remaining time. The preparation stage
loads the completed scene with automatic script execution disabled; no submitted
reconstruction program or dependency installer runs after acceptance.

{QUALITY_GUIDANCE}
'''


def interface_readme(task_id):
    flat = task_id == 'D1.1'
    tool = ('python3 /public/interface/scene_tool.py' if flat else
            'PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.domains.d1_tool')
    args = '/work/submission' if flat else '--public /public --submission /work/submission'
    manifest = 'observations/manifest.json' if flat else 'observations.json'
    features = 'STATIC_TASK.md' if task_id in ('D1.3', 'D1.5') else 'SCENE.md'
    return f'''# {task_id} operation guide

Read /public/TASK.md. Input paths, IDs and dimensions are in /public/{manifest}.
Use BLEND_SUBMISSION.md for scene.json and saving, CAMERAS.md for projection,
and {features} for supported scene features.
{'HUMANS.md defines the required bodies.json and person/context bindings.' if task_id == 'D1.4' else ''}
Use Blender 4.5.3 LTS. Save all dependencies inside the package or pack them.
The generic minimal_scene.py example reads the actual input inventory and saves
a format-valid starting scene; replace its geometry, materials and camera guesses.
Run it during development with Blender --background --python-exit-code 2
--python /public/interface/minimal_scene.py -- --public /public
--output /work/submission.

```sh
{tool} package {args}
{tool} inspect {args}
{tool} validate {args}
{tool} preview {args} --camera INPUT_ID --output /work/preview.png
{tool} preview {args} --camera-json /work/my-camera.json --output /work/preview.png
```

Replace INPUT_ID with an ID from the observations manifest. A custom camera is
only a preview of your scene; it does not add an input camera. Its image dimensions
default to the first input image; D1.2–D1.5 also accept --width and --height together.
Repackage after every change to scene, metadata or assets. Validation checks
structure and supported features; use previews to compare with the input images.
For D1.2–D1.5 preview quality use --render-samples and --device CPU|CUDA.

The total submission allowance is {'4 GiB' if task_id in ('D1.3', 'D1.5') else '512 MiB'}.
All submitted files, including the manifest, share this allowance. No smaller
per-file quota applies. Stage CPU/RAM/GPU, workspace and time limits are in
/public/budget.json. The controller's deadline and remaining-time notices govern
development. Save summary.md and all required files, package and validate, then
use the controller's explicit submit tool/action with /work/submission.
An accepted submit freezes the package; a rejected submit may be repaired before
the deadline. Saving, packaging, validation and checkpoints alone do not submit.
'''
