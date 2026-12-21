# D2.3 — Hand and articulated-object reconstruction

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

Reconstruct both hands and the hinged box from all calibrated public photographs.
Read observations.json, cameras.json, scene_contract.json, assets.json,
object_fiducials.json, scoring_policy.json and the installed reconstruction interface.
Use each image's actual exposure time and the fixed calibrated world frame.

assets.json contains generic starting templates, not the exact target shapes.
Infer subject-specific hand shape, permitted surface corrections, box geometry,
materials, root/finger motion and box articulation. Keep t_left/a_left,
t_right/a_right and t_object/a_object identities, canonical frames and the declared
rig/topology and geometry bounds. shape_bases/ contains generic shape priors, not
target parameters. Hands retain their template topology and rigs; the two box
parts may have replacement topology within the contract. Full body and background
are outside reconstruction scope. Numeric meshes use per-face colors, roughness
and metallic materials; external image textures and arbitrary shaders are unsupported.

Recover continuous motion between observations; input times are not guaranteed
motion breakpoints. The SDK uses linear translation/scalar interpolation and
shortest-path quaternion SLERP. Geometry, appearance and motion must describe
one coherent editable scene, not independent frame predictions.

Submit reconstruction.json (d2-reconstruction-v1: assets, animation, context),
summary.md and the hashed submission.json manifest. The Reconstruction SDK exposes
.animation and .to_capture(). Generate/export, validate, preview and package during
development, then explicitly submit before the deadline. Packaging alone does not
submit. No submitted program executes after acceptance; there is no separate build
stage. The complete package is limited to 512 MiB. A video is not a scene.

Overall = 100 × (0.35S + 0.20M + 0.30R + 0.10T + 0.05I).
S: visible target silhouette IoU inside reviewed image support.
M: reviewed hand-image landmark reprojection and nominal object-fiducial position.
R: mean per-pixel encoded-RGB credit inside reviewed foreground support.
T: hand-image displacement secants and nominal object-fiducial world secants.
I: reviewed local front/back order, not metric physical contact.
S/M/R/T average target scores equally across the two hands and box. RGB support
is the union of predicted and reference foreground within reviewed support;
ownership mismatch has pixel error 1. I averages the supported ordinal events.
Position/motion credit is q(e,s,u) = 2^(-(max(e-u,0)/s)^2).
Hand scales are 5 px and 20 px/s; object scales are 0.03 m and 0.2 m/s.
RGB uses q(pixel_MAE,0.1,0). Public fiducials contain static offsets/conventions,
not trajectories. Follow scoring_policy.json for exact scales and obligations.
Missing predictions earn zero without redistributing weights. Fitted source meshes
are not complete physical surface truth. No hidden-reference feedback is available.

Preview and judge use Blender 4.5.3 LTS / Cycles CUDA, 64 samples, two rendering
threads, Standard view transform and no denoising. CUDA failure has no CPU fallback.
Use the mounted public observations and generic assets as target evidence; obtaining
the source episode, private fits or hidden labels is prohibited. Only the general tools and
documentation already provided in the container may be used. Development ends at
the fixed session deadline (see caesrbench-time) and judging has 1800 active
seconds; the public budget specifies resources and caesrbench-submit checks acceptance. A current source candidate requires
separate hosted admission before an official benchmark run.

The active three-category score is defined in category_scoring.json.

During development the container has no network access except the proxy that the agent CLI uses for its model service; downloads, package indexes, web search and web fetch are unavailable. Judging runs later in a fresh container without any network. Use the provided tools, dependencies, documentation and generic models. Use only public observations as target evidence. Source episodes, private fitted assets/motion and held-out labels are prohibited, including mirrors/services. Judging executes only trusted numeric-scene code.

Read budget.json for the bound stage limits. The development deadline is fixed when the session starts; caesrbench-time shows it and the time remaining, and nothing extends it. The submission limit is 512 MiB. The last accepted submission is the one evaluated; if none has been accepted when the session ends, the content of /work/submission is submitted automatically.
