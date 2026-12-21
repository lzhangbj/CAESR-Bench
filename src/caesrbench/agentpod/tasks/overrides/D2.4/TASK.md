# D2.4 — Reconstruct both people's 4D shape, appearance and motion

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

Reconstruct both people from all calibrated public photographs over [0,3] seconds.
Read observations.json, cameras.json, target_identities.json, scene_contract.json,
scoring_policy.json and interface/D24_RECONSTRUCTION.md. Use each actual exposure time.
Deliver a complete editable 4D scene, including body/clothing geometry, appearance
and continuous motion. t0 wears a gray shirt/black trousers; t1 wears a patterned
blue-gray shirt/tan trousers. The background is outside the reconstruction scope.

SMPL assets and shape bases are optional references, not required geometry or rigs.
You may replace meshes, change topology and skinning, create custom rigs, and add
clothing/hair meshes within each person's asset. Keep t0/a0 and t1/a1 identities.
Image textures and UV mapping are supported via mesh-capture-v6-image-dev. Embed
RGB PNGs with embedded_textures.promote/add_texture. Follow the public allocation
limits rather than template correspondence. Bind each person's left/right wrists
to fixed local patches of rendered vertices (mesh/vertices/weights). Bare joint
origins are not accepted. Read landmark_policy and the interface examples.

Repeatedly render and compare against the supplied images across cameras and times.
Use the public scoring criteria to guide improvements in shape, appearance, motion
and occlusion. Do not mistake valid packaging or roughly positioned bodies for a
high-quality reconstruction. Preserve your best candidate as you experiment.
Use only public observations as target evidence; withheld source episodes, fitted
answers and hidden references are prohibited. Only general tools/models already provided
in the container may be used; no hidden evaluation feedback exists.

Submit reconstruction.json (d2-reconstruction-v2: assets, animation, context and
landmark_bindings), summary.md and the hashed submission.json manifest. Export and
validate within development time, then explicitly submit. No submitted program runs
after acceptance. Textures are contained in reconstruction.json. A video is not a scene.

Overall = 100 × (0.35S + 0.20M + 0.30R + 0.10T + 0.05I).
S: visible-person silhouette IoU inside reviewed support, equal weight per person.
M: reviewed wrist reprojection with pixel uncertainty; semantic anatomical bindings.
R: mean per-pixel encoded-sRGB credit within each person, then equal across people.
The region is the union of predicted/reviewed foreground intersected with reviewed
support. Ownership mismatch has pixel error 1; missing geometry earns zero.
T: supported same-camera wrist displacement secants with propagated endpoint uncertainty.
I: visible ordinal front/back order on reviewed regions, not metric contact.
RGB credit is 2^(-(pixel_MAE/0.1)^2). Motion/temporal credit is
2^(-(max(error-uncertainty,0)/scale)^2), at 5 pixels and 20 pixels/second.
Reviewed masks include hair/clothing and exclude uncertain boundaries. Scoring uses
held-out times through calibrated cameras; no claim is made about exact hidden
surfaces, full world-space pose or physical contact. Missing predictions earn zero;
missing required references are unavailable without weight redistribution.

Preview and judge use Blender 4.5.3 LTS, Cycles CUDA, 64 samples, Standard transform,
no denoising or motion blur. The public policy gives exact settings and resource
limits. The deadline is fixed when the session starts; caesrbench-time shows it and the
time remaining, and nothing extends it. Keep enough time to validate and
submit your best scene. This successor is an unofficial pilot candidate; official
launch requires admission of the exact case, harness and runtime.

The active three-category score is defined in category_scoring.json.

During development the container has no network access except the proxy that the agent CLI uses for its model service; downloads, package indexes, web search and web fetch are unavailable. Judging runs later in a fresh container without any network. Use the provided tools, dependencies, documentation and generic models. Use only public observations as target evidence. Source episodes, private fitted assets/motion and held-out labels are prohibited, including mirrors/services. Judging executes only trusted numeric-scene code.

Read budget.json for the bound stage limits. The development deadline is fixed when the session starts; caesrbench-time shows it and the time remaining, and nothing extends it. The submission limit is 512 MiB. The last accepted submission is the one evaluated; if none has been accepted when the session ends, the content of /work/submission is submitted automatically.
