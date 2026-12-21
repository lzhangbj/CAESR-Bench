"""Generate the common D2 operation guide; task capabilities remain explicit."""


def interface_readme(task_id):
    features = {
        'D2.1': 'Three rigid targets; fixed context. Follow the allowed motion-knot times and interpolation in scene_contract.json.',
        'D2.2': 'Ten rigid targets; fixed context. Authored animation is allowed; physics recovery and simulator replay are not required.',
        'D2.3': 'Two hands and a hinged box. Hand topology/rigs remain fixed; box-part topology may change within the contract. Background is outside scope.',
        'D2.4': 'Optional SMPL templates; custom topology, rigs, clothing/hair and embedded RGB image textures are supported. Read D24_RECONSTRUCTION.md for wrist bindings and texture details.',
        'D2.5': 'Reconstruct static surroundings inside the declared context bounds and reconstruct the measured vehicles. Use each photograph\'s actual exposure time, including asynchronous camera streams.',
    }[task_id]
    tool = 'PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.domains.reconstruction_tool'
    return f'''# {task_id} operation guide

Read /public/TASK.md. observations.json lists input image paths, camera IDs and
actual exposure times; cameras.json provides calibration. scene_contract.json
specifies target IDs, coordinate conventions, interval, interpolation, geometry
bounds and supported materials. assets.json contains generic starting templates,
not target geometry. Where supplied, target_identities.json identifies targets.
{features}
{'Fixed context must remain unchanged; absent background is outside scope.' if task_id != 'D2.5' else ''}
Lights, environment and calibrated cameras are fixed. They are not editable
reconstruction parameters. Numeric materials support face colors, roughness and
metallic values; additional textures require explicit contract support.

## Minimal example and workflow

Create /work/authoring and /work/submission. The template command creates a generic
build_reconstruction.py; edit its assets and continuous animation using the public
observations. It is a format example, not a reconstructed answer. Build/export is
performed during development. Run:

```sh
{tool} inspect --public /public
{tool} template --public /public --output /work/authoring/build_reconstruction.py
{tool} build --public /public --submission /work/authoring --output /work/submission/reconstruction.json
{tool} validate --public /public --capture /work/submission/reconstruction.json
{tool} preview --public /public --capture /work/submission/reconstruction.json --camera CAMERA_ID --time SECONDS --output /work/preview.png
```

Replace CAMERA_ID and SECONDS with a matching observation camera/time. Use the
contract's exact schema; D2.4 uses d2-reconstruction-v2 with landmark_bindings,
other tasks use d2-reconstruction-v1. The SDK exposes .animation and .to_capture().
Write /work/submission/summary.md describing methods, refinements, limitations
and any decision to submit early. Then run:

```sh
{tool} package --public /public --submission /work/submission
{tool} inspect-package --public /public --submission /work/submission
```

Repackage after changes. The complete package, including the manifest and embedded
resources, is limited to 512 MiB. Exporting, packaging, validation, public_check
and checkpoints do not submit. Use the controller's explicit submit tool with
/work/submission before its announced deadline. Accepted receipts freeze exact
bytes; rejected packages may be repaired within the remaining time. Receipt checks
paths, size and hashes; scene semantics are independently checked by the judge.
Validation is not a reconstruction quality score. No submitted program executes
after acceptance; a video is not a scene and there is no separate build stage.

## Batch previews and input comparison

Use observation IDs from observations.json (the path field when there is no id):

```sh
{tool} preview-batch --public /public --capture /work/submission/reconstruction.json --observations OBSERVATION_PATH_1 OBSERVATION_PATH_2 --compare --overlay --output /work/preview-batch
```

The output directory must be new. Select at most 32 entries; --timeout limits the
whole batch to at most 1200 seconds, within the controller's remaining budget.
Alternatively --requests FILE reads a JSON list whose entries are
{{"observation":"observations/image.png"}} or {{"camera":"CAMERA_ID","time":0.0}}.
The batch uses each actual exposure and calibration. An arbitrary camera/time
without a matching public observation has no reference comparison. report.json
records per-item status, time and files; numbered PNGs and montage.jpg show the
result. --compare places existing input on the left and reconstruction on the
right; --overlay saves a 50/50 blend. No new reference images, annotations or
hidden scores are supplied. Failed/incomplete batches exit nonzero and preserve
completed items and their report. All rendering consumes development resources.

## Resources and rendering

Read /public/budget.json for stage CPU/RAM/GPU, workspace and time limits.
The controller's deadline and remaining-time notices govern development. All
fitting, export and preview work consumes that budget. Preview and judge use the
same public render_settings: Blender 4.5.3 LTS / Cycles CUDA. GPU failure is an
error; there is no CPU fallback. Explicit unit fixtures may use their declared CPU
renderer. Fixed settings do not guarantee photographic appearance accuracy.

Use only public observations as target evidence. Source episodes, private fitted
assets/motion and held-out labels are prohibited, including mirrors/services.
Development networking uses the provided HTTP(S) proxy; shared model/storage
hosts require the checked helper:

```sh
PYTHONPATH=/public/interface:/opt/vendor python3 -m caesrbench.runtime.source_fetch URL --output PATH
```

General tools, documentation and models may be acquired within the budget and
network policy. Judging is offline and executes only trusted numeric-scene code.
'''
