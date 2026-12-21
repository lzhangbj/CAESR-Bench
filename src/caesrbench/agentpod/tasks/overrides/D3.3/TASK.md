# Construct the complete configurable G1 robot

Reconstruct the major visible components, fixed head/hands/feet and materials from
these public drawings and calibrated images. Implement all 29 body and six root
controls. The evaluator sets poses; locomotion, balance and motion planning are
outside the task. Different internal rigs and tessellation are permitted.

Read scene_contract.json, articulation_v3/README.md, assembly_sheets.svg and
construction_details_v4.json. The latter explicitly gives each drawing's visual
attachment frame, the root reference placement and per-link material finishes.
It supplies no finished geometry. Earlier overview photographs use historical
illustration lighting; the 24 posed images show the declared evaluation lighting.
Historical image poses do not expand the authoritative current control bounds.

The target is observable exterior construction. Fully occluded manufacturing
interiors are not required. evaluation_policy.json defines the new exterior
geometry, silhouette/profile structure and exterior control-response metrics.
Matched foreground RGB/SSIM appearance remains required. evaluation_schedule.json
specifies all 47 numerical states and 36 rendered images. No per-pose shape fitting,
camera alignment or evaluator-side control remapping occurs. Finite ray sampling
is not exhaustive surface or continuous-motion certification.

Submit exactly scene.blend, mapping.json and summary.md, with supported materials
and image dependencies packed. Use Blender 4.5.3 LTS and the supplied native
interface. Read EVALUATION.md for resource and scoring rules. Development is offline.
Do not retrieve source meshes, private captures, target programs or source rigs.


The assembled_neutral_v4/ views show the default pose from front, left and back under the evaluation lighting. Its manifest records controls and cameras.

Read interface/README.md for mapping, native preflight, previews and explicit submission.

A structurally valid submission is a prerequisite, not the completion criterion.
Save and validate a minimal candidate early, then improve all required aspects
using the public evidence and permitted tools. Preserve your best valid candidate.
Continue while further work reasonably promises meaningful improvement and enough
time remains to finalize safely. Use the whole development time: keep improving and resubmit whenever a candidate is
better, until the deadline. End earlier with `caesrbench-finish` only if you are
sure nothing more can be improved (it works only after a submission has been
accepted). Explain remaining limitations
in summary.md. Reserve time for validation, packaging and explicit submission.
Saving, packaging, validation and checkpoints alone do not submit. Run `caesrbench-submit` before
the deadline; the last accepted submission is the one evaluated.

Read interface/README.md for mapping, native preflight, previews and explicit submission.

Active score: c1-three-category-v1; G 40%, A 30%, Q 30%. Read EVALUATION.md and evaluation_policy.json.category_scoring for leaf weights. Existing mandatory requirements remain in force.

The deadline is fixed when the session starts. Read budget.json for the bound stage limits. `caesrbench-time` shows the deadline and the time remaining; nothing extends the deadline. The submission limit is 512 MiB. The last accepted submission is the one evaluated; if none has been accepted when the session ends, the content of /work/submission is submitted automatically.
