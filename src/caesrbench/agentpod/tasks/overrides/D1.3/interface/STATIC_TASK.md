# D1.3 full-scene native reconstruction

This contract applies when task_profile.json declares capture_format
`d1.3-frozen-blend-v1`.

Reconstruct the whole observable room: architecture, furniture, fixtures, and
small objects. The public input is 16 RGB photographs at 2048 × 1365. Camera
calibration, poses, source meshes, and held-out photographs are private. Estimate
and save one camera per opaque input ID with the scene.json bindings.
Use any common scene frame and positive uniform scale.

Submit the completed `scene.blend`, `scene.json`, assets, `summary.md`, and the
package manifest. See BLEND_SUBMISSION.md for the schema and development saving
helper. scene.json maps each input image ID to a saved camera object and optional
estimated calibration. No submitted Python entry point runs after acceptance.
Blender is pinned to 4.5.3. Preparation and judging are offline. Pack every texture
and environment; source packages have a 4 GiB total allowance; internal captures share the
16 GiB preparation workspace.

The isolated preparation worker freezes evaluated meshes and instances once. Native UVs, image
textures, normal/bump maps, roughness, metallic materials, physical glass
transmission, emission, static lights, and world environments are preserved.
Bake displacement into actual surfaces. No volumetric media, alpha cutouts,
transparent/holdout shaders, camera/window coordinates, Light Path/Camera Data,
OSL scripts, per-instance Object Info random shaders, animation, drivers,
external libraries, or external resources are admitted. Geometry and shaders
must be static and agree for camera, shadow, and indirect rays. The frozen scene
is the evaluated artifact; preview it through the public tool.
Apply modifiers whose viewport and render settings differ, or make those
settings agree, before capture. Keep render-visible objects and collections
visible in the active view layer. Bake Geometry Nodes that use Is Viewport.
Every surface needs an explicit node material.
Exactly zero-area triangles are allowed alongside valid surfaces. Numeric
geometry evaluation omits only those triangles, with no area threshold; tiny
positive-area triangles remain. The native Blender scene and inspection mesh
retain their faces. Validation rejects nonfinite geometry, invalid triangle
indices, or a scene with no nonzero-area surface after world transforms.
Public validation reports input, retained, and omitted zero-area triangle counts
under `surface_geometry`; judge diagnostics report the same numeric policy.
Generated texture space is retained for constructive geometry operations.
For deforming modifiers, Geometry Nodes, or shape keys, bake Generated-dependent
materials to UVs or use explicit object coordinates before capture; unsupported
undeformed coordinate fields are rejected. Bake point-density textures and keep
IES profiles in internal text resources.
Holdout/shadow-catcher objects, indirect-only collections, and light linking
are unsupported; bake their intended appearance into the supported scene model.

Run PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.domains.d1_tool
inspect|package|validate|preview --public /public --submission /work/submission.
Preview requires --camera INPUT_ID --output /work/preview.png. It uses the same
native capture and renderer as grading. Default preview is 32 samples; use
--render-samples 512 for the judge policy. The last accepted
`caesrbench-submit` is the final package that is evaluated. Packaging and previewing alone do not submit it.

Rendering uses 512 Cycles samples, seed 0, no denoising, Standard color
transform, exposure 0 and gamma 1. Match the input photographs under this fixed
pipeline. Only supplied RGB is target evidence; do not obtain source/reference
data, hidden cameras or leaked solutions. Preparation and rendering are offline.

## Development resource profile

Development provides 16 logical CPUs, 128 GiB RAM and two exclusive H100 80 GB
GPUs. The judge has the same CPU/RAM/GPU allocation. The preview tool enables
both GPUs by default. To run two previews concurrently, assign each process one
GPU with `CUDA_VISIBLE_DEVICES` and pass `--gpu-count 1 --cpu-threads 8` to
`d1_tool preview`. Both processes share the development time, RAM and workspace
budgets. Each submitted package may be at most 4 GiB. Internal captures share the
16 GiB preparation workspace and remain subject to stage memory/time limits.
See budget.json for stage-specific preparation limits and active time budgets.
