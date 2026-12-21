# D2.4 operation guide

Read /public/TASK.md. observations.json lists input image paths, camera IDs and
actual exposure times; cameras.json provides calibration. scene_contract.json
specifies target IDs, coordinate conventions, interval, interpolation, geometry
bounds and supported materials. assets.json contains generic starting templates,
not target geometry. Where supplied, target_identities.json identifies targets.
Optional SMPL templates; custom topology, rigs, clothing/hair and embedded RGB image textures are supported. Read D24_RECONSTRUCTION.md for wrist bindings and texture details.
Fixed context must remain unchanged; absent background is outside scope.
Lights, environment and calibrated cameras are fixed. They are not editable
reconstruction parameters. Numeric materials support face colors, roughness and
metallic values; additional textures require explicit contract support.

## Minimal example and workflow

Create /work/authoring and /work/submission. The template command creates a generic
build_reconstruction.py; edit its assets and continuous animation using the public
observations. It is a format example, not a reconstructed answer. Build/export is
performed during development. Run:

```sh
PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.domains.reconstruction_tool inspect --public /public
PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.domains.reconstruction_tool template --public /public --output /work/authoring/build_reconstruction.py
PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.domains.reconstruction_tool build --public /public --submission /work/authoring --output /work/submission/reconstruction.json
PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.domains.reconstruction_tool validate --public /public --capture /work/submission/reconstruction.json
PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.domains.reconstruction_tool preview --public /public --capture /work/submission/reconstruction.json --camera CAMERA_ID --time SECONDS --output /work/preview.png
```

Replace CAMERA_ID and SECONDS with a matching observation camera/time. Use the
contract's exact schema; D2.4 uses d2-reconstruction-v2 with landmark_bindings,
other tasks use d2-reconstruction-v1. The SDK exposes .animation and .to_capture().
Write /work/submission/summary.md describing methods, refinements and limitations. Then run:

```sh
PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.domains.reconstruction_tool package --public /public --submission /work/submission
PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.domains.reconstruction_tool inspect-package --public /public --submission /work/submission
```

Repackage after changes. The complete package, including the manifest and embedded
resources, is limited to 512 MiB. Exporting, packaging, validation and checkpoints
do not submit. Run caesrbench-submit, which submits /work/submission, before the
deadline. An accepted receipt records the exact bytes of that submission and does
not end the session: you may submit an improved package again, and the last
accepted one is evaluated. Rejected packages may be repaired within the remaining
time. Receipt checks
paths, size and hashes; scene semantics are independently checked by the judge.
Validation is not a reconstruction quality score. No submitted program executes
after acceptance; a video is not a scene and there is no separate build stage.

## Batch previews and input comparison

Use observation IDs from observations.json (the path field when there is no id):

```sh
PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.domains.reconstruction_tool preview-batch --public /public --capture /work/submission/reconstruction.json --observations OBSERVATION_PATH_1 OBSERVATION_PATH_2 --compare --overlay --output /work/preview-batch
```

The output directory must be new. Select at most 32 entries; --timeout limits the
whole batch to at most 1200 seconds, within the remaining development time.
Alternatively --requests FILE reads a JSON list whose entries are
{"observation":"observations/image.png"} or {"camera":"CAMERA_ID","time":0.0}.
The batch uses each actual exposure and calibration. An arbitrary camera/time
without a matching public observation has no reference comparison. report.json
records per-item status, time and files; numbered PNGs and montage.jpg show the
result. --compare places existing input on the left and reconstruction on the
right; --overlay saves a 50/50 blend. No new reference images, annotations or
hidden scores are supplied. Failed/incomplete batches exit nonzero and preserve
completed items and their report. All rendering consumes development resources.

## Resources and rendering

Read /public/budget.json for stage CPU/RAM/GPU, workspace and time limits.
The fixed session deadline governs development; caesrbench-time shows it and the
time remaining, and nothing extends it. All
fitting, export and preview work consumes that budget. Preview and judge use the
same public render_settings: Blender 4.5.3 LTS / Cycles CUDA. GPU failure is an
error; there is no CPU fallback. Explicit unit fixtures may use their declared CPU
renderer. Fixed settings do not guarantee photographic appearance accuracy.

Use only public observations as target evidence. Source episodes, private fitted
assets/motion and held-out labels are prohibited, including mirrors/services.

During development the container has no network access except the proxy that the agent CLI uses for its model service; downloads, package indexes, web search and web fetch are unavailable. Judging runs later in a fresh container without any network. Use the provided tools, dependencies, documentation and generic models. Use only public observations as target evidence. Source episodes, private fitted assets/motion and held-out labels are prohibited, including mirrors/services. Judging executes only trusted numeric-scene code.
