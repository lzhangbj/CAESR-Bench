# D2.5 — Joint geometry, appearance and motion reconstruction

Your objective is to produce the highest-quality reconstruction you can achieve
within the available resources. Reconstruct all required geometry, appearance,
continuous motion and in-scope surroundings.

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
caesrbench-submit before the deadline; the last accepted submission is the one evaluated.

Reconstruct the target objects' geometry, appearance and continuous motion from
the calibrated images in observations.json. Read scene_contract.json, cameras.json,
assets.json and the installed reconstruction interface. All selected input views are supplied at each selected timestamp group; use each image's actual exposure time.

assets.json contains generic starting templates, not the exact target shapes.
Where target_identities.json is supplied, its image-space examples identify targets
without supplying their 3D poses.
Infer target dimensions, permitted shape corrections, materials, placements,
orientation and articulation. Keep target and asset IDs, canonical frames and
rig conventions. Follow the explicit geometry bounds in scene_contract.json.
Where shape_bases/ exists, its README explains root centering and shape parameters.
Use the material schemas enabled in the reconstruction policy. Numeric meshes
support per-face colors, roughness and metallic values. When enabled, the
mesh-capture-v5-procedural-dev schema adds bounded noise textures anchored to
per-corner rest coordinates. External image textures and arbitrary shaders are unsupported.

Reconstruct the surrounding static scene inside the declared context bounds. The road-plane reference fixes metric coordinates; it is not an answer for road appearance or curbs.
Recover continuous motion between observations. Input times are evidence, not guaranteed motion breakpoints.


Preview and judge RGB use Blender Cycles on a CUDA GPU with the render_settings disclosed in scene_contract.json and scoring_policy.json. CPU fallback is prohibited. Supplied real photographs retain their source appearance; the rendering policy does not make unreviewed photographic references qualified.
Do not infer object shape or pose from source names or obtain withheld source data.
Use only the mounted public observations and generic assets as target evidence.

Submit reconstruction.json containing the serialized d2-reconstruction-v1 SDK
scene with assets, animation and context, plus summary.md and the hashed
submission.json manifest. The Reconstruction SDK exposes .animation for continuous
motion and .to_capture() for numeric output. Generate and export the scene within
development time. An optional build_reconstruction.py may be used during development;
no submitted program executes after acceptance and there is no separate build stage.
Use reconstruction_tool to inspect, build/export, validate, preview and package.
Submitted video is not the scene.
Read interface/README.md for exact command syntax and submission acceptance.
Read category_scoring.json for active category/leaf weights and scoring_policy.json for measurement scales. Its old aggregate weights are diagnostic only.
Geometry measures associated nominal LiDAR point-to-surface agreement: dynamic targets 25%, static surroundings 10%. This one-sided term does not certify empty space or penalize every invented surface. Dynamic/static photographic agreement is 15% each; box-state agreement 20%, temporal agreement 10%, ordinal occlusion 5%.

Evaluation separates geometry, world-space pose/articulation, target appearance,
temporal behavior and supported interactions. Reconstructed surroundings receive
a separate score where required. Novel views, novel times and their combination
are distinguished. Unsupported references do not imply perfect credit. Development and
judge limits are given by the runtime budget in /public/budget.json;
an unqualified case budget is not an official resource allocation.

The active three-category score is defined in category_scoring.json.

During development the container has no network access except the proxy that the agent CLI uses for its model service; downloads, package indexes, web search and web fetch are unavailable. Judging runs later in a fresh container without any network. Use the provided tools, dependencies, documentation and generic models. Use only public observations as target evidence. Source episodes, private fitted assets/motion and held-out labels are prohibited, including mirrors/services. Judging executes only trusted numeric-scene code.

Read budget.json for the bound stage limits. The development deadline is fixed when the session starts; caesrbench-time shows it and the time remaining, and nothing extends it. The submission limit is 512 MiB. The last accepted submission is the one evaluated; if none has been accepted when the session ends, the content of /work/submission is submitted automatically.
