# D1.5: scene reconstruction from images

Reconstruct the complete static outdoor scene, including terrain, vegetation, water, reflections, transmission, lighting and fog visible in the supplied images.
Use the supplied multiview RGB images to reconstruct geometry, materials and
lighting. Keep one static scene across viewpoints. Estimate one camera for every
input image ID; use any common coordinate frame and positive uniform scale.
The observations manifest lists image paths, IDs and dimensions.
All input cameras must share the same intrinsics.
Read the camera interface for projection conventions.
No camera calibration, poses, depth or scene measurements are supplied.
Only supplied RGB is target evidence. Do not retrieve source/reference assets,
hidden images or cameras, or leaked solutions, including mirrors and relays.

Finish reconstruction during development. Submit scene.blend, scene.json,
summary.md, submission.json and all required self-contained assets.

Read interface/README.md for commands, supported features and a minimal example.
Read budget.json for resources. `caesrbench-time` shows the fixed deadline
and remaining time. Save working notes in /work/memory and the scene package in
/work/submission. Save and validate a minimal package early, then improve it.
Packaging and validation checkpoints are not a submission; only `caesrbench-submit` submits.
Run `caesrbench-submit` before the deadline; the last accepted submission is the one evaluated.
Repair rejected submissions within the remaining time. The preparation stage
loads the completed scene with automatic script execution disabled; no submitted
reconstruction program or dependency installer runs after acceptance.

A structurally valid submission is a prerequisite, not the completion criterion.
Save and validate a minimal candidate early, then improve all required aspects
using the public evidence and permitted tools. Preserve your best valid candidate.
Continue while further work reasonably promises meaningful improvement and enough
time remains to finalize safely. Use the whole development time: keep improving and resubmit whenever a candidate is
better, until the deadline. End earlier with `caesrbench-finish` only if you are
sure nothing more can be improved (it works only after a submission has been
accepted). Explain remaining limitations
in summary.md. Reserve time for validation, packaging and explicit submission.
Saving, packaging, validation and checkpoints alone do not submit. Run
`caesrbench-submit` before the deadline; the last accepted submission is the one evaluated.

The container has no network access: it reaches only the proxy that the agent CLI uses for its model service. Downloads, package indexes, web search and web fetch are unavailable; use the provided generic tools, documentation and resources. Build and judging run later in fresh containers without any network. Only the supplied RGB observations are target evidence; retrieving target assets, hidden data, body fits, calibration, mirrors or leaked solutions remains prohibited.
View images with your own file or image viewing tool; see interface/IMAGE_PREVIEWS.md for limits and detail crops.

Read budget.json for the bound stage limits. The deadline is fixed when the session starts; `caesrbench-time` shows it and the time remaining, and nothing extends it. The submission limit is 4 GiB. The last accepted submission is the one evaluated; if none has been accepted when the session ends, the content of /work/submission is submitted automatically.
