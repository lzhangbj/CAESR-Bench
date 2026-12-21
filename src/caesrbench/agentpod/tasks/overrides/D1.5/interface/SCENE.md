# D1.5 native static scene interface

Reconstruct one frozen scene from the sixteen supplied RGB images. Geometry,
materials, lighting and fog must remain identical across all camera queries.
Estimate one perspective camera per opaque input ID with shared intrinsics;
use any common scene coordinate frame and positive uniform scale.
Save camera bindings in scene.json; the SDK saving helper can create them. Use any overall scene frame
and scale. Native v1 supports square pixels, zero skew and no lens distortion.

Submit the completed `scene.blend`, `scene.json`, self-contained assets,
`summary.md` and the package manifest. See BLEND_SUBMISSION.md for the schema and
optional development saving helper. The isolated preparation worker validates
and freezes the native scene; it executes no submitted Python program. Source
has a 4 GiB aggregate cap; internal captures share the 16 GiB preparation workspace. Other D1 tasks retain their own limits.

Use Blender 4.5.3. Static geometry nodes, instancing, native material graphs,
water surfaces, physical reflection, alpha/transmission, displacement, lights, environment textures and procedural
volumes are supported. Bake animations, drivers, simulations and constraints;
pack all textures. External caches/libraries, OSL scripts, animated textures,
camera-dependent geometry and submission render callbacks are unsupported.
Keep a fixed scene camera for adaptive-subdivision dicing. Changing the queried
camera cannot change geometry. All evaluation views use frame 1.

The benchmark replaces the compositor, color management, Cycles quality and
render cameras. Its exact settings are in `caesrbench/domains/native_render_policy.json`.
The main view layer is `main_scene` (the first layer is renamed if needed).
An optional `fog` layer may add volume-only scattering with other surfaces as
holdouts. It may not add alternate visible surface geometry. Build materials,
lighting and fog to match observations under this fixed pipeline. Arbitrary
submission image compositing is not accepted.

Native files are inspected and rendered in fresh offline workers without
reference answers. Independent processes align and score numeric render outputs.
All inspection, registration, rendering and scoring share one judge time budget.
Effective stage limits are disclosed in budget.json. This native
contract defines D1.5 features; the generic SCENE.md mesh feature list does not
replace the native materials, geometry and volume support described above.

Tools:
`PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.domains.d1_tool
inspect|package|validate|preview --public /public --submission /work/submission`.
Preview requires `--camera INPUT_ID --output /work/preview.png` and supports
`--render-samples` and `--device CPU|CUDA`. Preview runs only in development.
Package/validate is not submission; only `caesrbench-submit` submits, and the last accepted submission is the one evaluated.

Source retrieval, mirrors, reference assets and hidden evidence
are prohibited. Development sees only supplied RGB and this generic interface.
## Development resource profile

Development provides 16 logical CPUs, 128 GiB RAM and two exclusive H100 80 GB
GPUs. The judge has the same CPU/RAM/GPU allocation. The preview tool enables
both GPUs by default. To run two previews concurrently, assign each process one
GPU with `CUDA_VISIBLE_DEVICES` and pass `--gpu-count 1 --cpu-threads 8` to
`d1_tool preview`. Both processes share the development time, RAM and workspace
budgets. Each submitted package may be at most 4 GiB. Internal captures share the
16 GiB preparation workspace and remain subject to stage memory/time limits.
See budget.json for stage-specific preparation limits and active time budgets.
