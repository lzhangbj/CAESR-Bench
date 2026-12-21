# D1.4: reconstruct the people in the photos

Reconstruct the people seen in the supplied multiview RGB photos: each person's
clothed surface and its appearance, and where the people stand relative to each
other. Fit a SMPL-X body to each person. Estimate the camera of every input image.

What is scored: each person's reconstructed clothed surface, the SMPL-X body fits,
the people's silhouettes and the people's appearance in held-out views, and the
position, orientation and intrinsics of the camera of every input image. Nothing
else is scored. The rest of the scene (floor, walls, backdrop, furniture) does not
need to be reconstructed. You may add such context meshes if they help you; they
are neither scored nor penalised, but they are rendered together with the people,
so they must not hide or shade the people.
Materials and lighting matter only through the people's appearance: it must match
the photos from other viewpoints too, not only from the input cameras.

Use one static reconstruction for all viewpoints, in any common coordinate frame
and positive uniform scale. Estimate one camera for every input image ID, with
independent intrinsics for each input camera.
The observations manifest lists image paths, IDs and dimensions.
Read the camera interface for projection conventions.
No camera calibration, poses, depth or scene measurements are supplied.
Only supplied RGB is target evidence. Do not retrieve source/reference assets,
hidden images or cameras, or leaked solutions, including mirrors and relays.

Finish reconstruction during development. Submit scene.blend, scene.json,
bodies.json, summary.md, submission.json and all required self-contained assets.
Bind each person's meshes to that person's ID of bodies.json with
`scene_sdk.register_person`, mark any other mesh with `scene_sdk.register_context`,
and save with `scene_sdk.save_submission`: this stores the bindings in scene.blend
and writes the matching `people` and `context` lists of scene.json. Do not edit
these lists in scene.json by hand; the two must agree (interface/HUMANS.md).
Every mesh in the scene must be bound to exactly one person or to context.
`validate` rejects an unbound mesh and a binding found in only one of the two
files; an unbound mesh also fails scene preparation, and the submission cannot be
scored. `caesrbench-submit` does not open scene.blend, so run `validate` before
submitting.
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

Read budget.json for the bound stage limits. The deadline is fixed when the session starts; `caesrbench-time` shows it and the time remaining, and nothing extends it. The submission limit is 512 MiB. The last accepted submission is the one evaluated; if none has been accepted when the session ends, the content of /work/submission is submitted automatically.
