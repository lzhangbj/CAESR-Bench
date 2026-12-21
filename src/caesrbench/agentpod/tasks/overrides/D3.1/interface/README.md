# D3 native construction interface — engineering revision 2026-10-31

Start with TASK.md, then scene_contract.json and the task-specific evidence listed
there. The contract defines coordinates, FPS, component/control names, cameras and
native limits. Public requirements and evaluation_policy.json define acceptance
and scoring; budget.json defines the enforced session resources. For D3.1 the
explicit requirements.json ranges resolve drawing precision; for D3.2 the
furnishing schedule defines placement and component images define appearance.
Report conflicting files rather than inventing a hidden requirement.

Use Blender **4.5.3 LTS**. Work offline. Save exactly these three files in
`/work/submission`: `scene.blend`, `mapping.json`, `summary.md`. Pack dependencies
inside the blend file. Keep build scripts and preview output elsewhere.

## Mapping and native behavior

The mapping schema is `{"version":"d3-native-mapping-oriented-v1","task_id":"D3.X",
"components":{...},"controls":{...},"orientations":{...}}`. Every component maps to a list of selectors
`{"object":"ObjectName","polygons":null}` (whole evaluated object) or
`{"object":"ObjectName","polygons":[0,1]}` (evaluated polygon indices, not triangle
indices). Every evaluated face must belong to exactly one component. Empty,
missing or overlapping selections fail. Static components may share one merged
object; selectors remain authoritative. Modifiers must preserve your selectors.

A control binding is `{"object":"Rig","data_path":"[\"control\"]","index":null}`
for an existing numeric custom property; transform channels such as `location` or
`pose.bones["bone"].rotation_euler` use a channel index. Controls cannot alias.
Set scene FPS to the contract value, including fps_base. Time is seconds:
`frame = origin_frame + time * fps`, including subframes. Each query reloads the
saved file, sets time, then applies explicit controls. No state carries over.

D3.1/2 are static and have no controls. D3.3 has 35 controls and time=0; use all
control names in queries (the preview helper fills defaults before overrides).
D3.4 uses scenario=0/1/2 and baked native animation. Its evaluated faces must be
triangles with fixed connectivity: triangulate before building/baking animation.
A dynamic triangulation modifier is not a guarantee. Keep UV/material assignment
fixed, use the supplied packed print and a single manifold surface with two
openings. Shape keys are allowed; live physics and external caches are not.
D3.5 has body/hair/eyes, each one whole mesh, and controls={}. Apply object
transforms and modeling modifiers; use one shared armature and normalized weights,
static neutral mesh/material data, and bone animation. Shape keys are not allowed.
The rest state is neutral mesh + armature REST, distinct from animation frame 1.

Pack images and fonts. External libraries/caches, live simulation, Geometry Nodes
and scripted callbacks are unsupported. Supported modifier viewport settings are
normalized to render settings. Cameras and lighting are benchmark-owned; render
border/crop is cleared. View-layer material overrides are rejected: assign the
intended materials to mapped objects. Native limits and development time/memory
limits are separate constraints; both apply.

## Build, check and preview

The container provides `/usr/bin/python3`, `/bin/sh` and
`/opt/blender/blender`. Run the shell snippets below through `/bin/sh -c`.
Use `/usr/bin/python3` directly for Python commands and Python `pathlib` or
`shutil` for filesystem operations. Keep `/opt/vendor` in `PYTHONPATH` when
adding the public SDK; it contains the preinstalled scientific packages.

The public builder below creates an **interface-only synthetic example**. It is
not a reconstruction or a task-quality baseline; its geometry and control response
must be replaced. It illustrates the exact mapping and packed-file format using
only this public package. The example output path must be new or empty.

```sh
/opt/blender/blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python /public/interface/caesrbench/domains/construction_example.py -- --public /public --output /work/example
PYTHONPATH=/public/interface:/opt/vendor /usr/bin/python3 -m caesrbench.domains.construction_tool inspect --public /public
PYTHONPATH=/public/interface:/opt/vendor /usr/bin/python3 -m caesrbench.domains.construction_tool validate --public /public --submission /work/example
```

After building your actual candidate in `/work/submission`:

```sh
PYTHONPATH=/public/interface:/opt/vendor /usr/bin/python3 -m caesrbench.domains.construction_tool validate --public /public --submission /work/submission
PYTHONPATH=/public/interface:/opt/vendor /usr/bin/python3 -m caesrbench.domains.construction_tool preview-job --public /public --time 0 --output /work/preview_job.json
/opt/blender/blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python /public/interface/caesrbench/domains/construction_worker.py -- --package /work/submission --job /work/preview_job.json --output /work/preview_capture
```

For D3.4 pass `--time 1.1 --controls '{"scenario":2}'` to preview-job. For D3.3
pass a JSON object of control overrides using the exact public names; all other
controls receive their defaults. For D3.5 use `--state rest` for scored neutral
views, or `--state motion --time 0` for the first animation frame. Both use the
same trusted preparation code as capture. Rest outputs eight RGB and eight
`*_parts.png` semantic views; masks ignore submitted material colors.

`preview_job.json` records query IDs and calibrated cameras. Output is
`preview_capture/<query-id>/<camera-id>.png`, numeric component NPZ files and
capture.json. Existing job/output paths are not overwritten; choose a fresh path.
Inspect the images before improving your scene. Numeric export is your own
geometry, not a hidden target or score.

## Public schedule and deeper checks

```sh
PYTHONPATH=/public/interface:/opt/vendor /usr/bin/python3 -m caesrbench.domains.construction_tool schedule-job --public /public --output /work/schedule_job.json
PYTHONPATH=/public/interface:/opt/vendor /usr/bin/python3 -m caesrbench.domains.construction_tool validate --public /public --submission /work/submission --full --timeout 1800
```

Run the same capture worker with schedule_job.json and a fresh output directory
for the published views. `schedule-job --query QUERY_ID` selects one state; repeat
--query for several. The full plan contains one state/five views for D3.1, one
state/six views for D3.2, 47 states/36 images for D3.3, 153 states/36 images for
D3.4, and rest + 61 motion states/16 neutral RGB+parts images for D3.5.
Large preview batches consume development time; select states when appropriate.

All five tasks have native preflight. Quick checks inspect the default state
(D3.4: all three scenario neutrals; D3.5: rest and animation time=0), including
package integrity, FPS, native restrictions, mappings and applicable public
asset constraints. Default timeout is 120 seconds. --full checks every published
state without rendering. It checks state integrity, not all public physical or
quality gates. Reports list queries, passed checks and unchecked items. Neither
mode compares private references or computes final quality. Exit code 1 means
invalid input/check failure; code 2 means timeout/incomplete, not success; code 3
means a preflight infrastructure failure. Process
groups are stopped on timeout. Failed checks identify the state and reason.

## Explicit submission

The quick `construction_tool validate` command above is not a
submission. To submit, run `caesrbench-submit` (no arguments) before the
deadline; it submits `/work/submission`, including the required summary.md. There is
no construction_tool submit subcommand. Saving, previewing, checkpointing or
saying "finished" does not submit.

`caesrbench-submit` checks the package files statically and does not open the
scene. Rejection allows repair while
time remains. The sealed snapshot must match the checked files; changed bytes are
rejected before acceptance. Accepted bytes are kept as submitted; the last accepted submission is the one evaluated; the session continues after a submission and ends at the deadline, or earlier with `caesrbench-finish` (it works only after a submission has been accepted).
Acceptance means valid delivery, not a quality pass. Tools, previews and preflight
consume the active budget. Reserve time for validation and explicit submission.

Native loading is performed inside the development/capture container. Feature
checks and --disable-autoexec are not a sandbox. The separate judge receives
numeric captures; private references never enter public tools or native workers.

Required per-component world-space front/up declarations: see ../ORIENTATION.md. Missing declarations are rejected. No automatic pose search is performed.
