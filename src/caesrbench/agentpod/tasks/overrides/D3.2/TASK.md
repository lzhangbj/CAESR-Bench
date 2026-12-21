# D3.2 — Furnished workshop, reference appearance protocol

Construct a static Blender interior from the dimensioned plan, elevations,
sections and `furnishing_schedule.json`. The room is 6 × 4 × 2.8 metres, with the
supplied origin and axes. Build all 23 semantic assemblies, including the shell,
closed timber door, framed transparent window, seven furniture items, hammer,
wall-mounted saw and ceiling worklight. The schedule fixes counts, dimensions,
placement bands, facing and construction; doors/windows occupy labeled openings.

Use the finish schedule. Keep physical boundaries visible through openings and
capable of casting shadows. Exterior facades, landscaping, greenhouse, drainage
and exterior roof detailing are outside scope. Optional clutter must map into
its nearest assembly and preserve bounds, support and clearance obligations.
Use `requirements.json`, `task_policy.json` and the schedule for numeric G/Q.

A scores only bookshelf, workbench, stool and tool_chest using eight supplied
images, with equal object weights. The workbench reference axis is corrected.
The disclosed three-drawer maintainer cabinet replaces the historical open-lid
toolbox image that conflicted with the construction requirement. This change is
part of the new input protocol. All other assemblies remain required for G/Q.
Native ceilings remain 64 MiB, 100,000 evaluated vertices, 200,000 triangles,
1,024 objects, no bones and absolute coordinates bounded by 32 metres; consult
`scene_contract.json` for exact limits and separate runtime budgets.

Submit exactly `scene.blend`, `mapping.json`, and `summary.md`. Use
`d3-native-mapping-oriented-v1` and every required component ID from `scene_contract.json`.
Pack image textures. Bake collection/particle instances used by A-scored objects
into evaluated meshes; unsupported unbaked instances yield an incomplete A measurement.
Ordinary supported mesh modifiers remain allowed. Each evaluated face must have one semantic owner; polygon
subsets of merged meshes and separate objects are allowed. Native legality,
geometry, placement, support, clearance, and resource limits remain mandatory.
Read `interface/README.md` for preflight, previews and explicit submission.

For A, reconstruct the named objects from the two views per instance listed in
`reference_appearance_policy.json` and `appearance/`. The target is their visible
silhouette, grayscale structure, and foreground color distribution under the
specified neutral lighting. Topology and hidden surfaces are not equality targets.
Small variations receive the similarity measured by the published formulas;
arbitrary stylistic changes are not guaranteed equal scores. The required world-space front/up declaration fixes one rotation for both
views. Fixed area-centroid and radius normalization supplies translation and
uniform scale. There is no automatic rotation or translation refinement.
Read ORIENTATION.md and the reference axis diagrams before declaring directions. A does not score the layout or every assembly in the scene.
Original world-space G/Q measurements still enforce the full scene obligations.

Read `REFERENCE_APPEARANCE.md`, `EVALUATION.md`, and the appearance JSON policy.
These replace the historical material/visual rubric and historical category
images for A. No visual reviewer or model supplies A. Legacy diagnostic weights
and review instructions in inherited JSON or drawing metadata are not the active
aggregate; `scene_contract.json.category_scoring` is authoritative.

Blender 4.5.3 LTS is required. The original static `evaluation_schedule.json`
governs numeric G/Q queries. A uses the separately disclosed component cameras,
512-pixel CPU renders, 256 samples, seed 0, and no denoising. Original full-scene
cameras remain available for previews; they do not contribute to this A.

Validate a minimal scene early, then improve the required aspects using the
public evidence. Preserve your best valid candidate and reserve time for final
validation and explicit submission. Saving or checkpointing alone does not
submit. Run `caesrbench-submit` before the deadline; the last accepted submission is the one evaluated.
Explain remaining limitations in `summary.md`; that text cannot provide scores.

This is a qualified candidate package; no official campaign is activated by its creation. Historical
submissions regraded with these references are retrospective under a changed
protocol, not directly comparable official results. G 40%, A 30%, Q 30%; no extra
quality pass/fail threshold is imposed on a valid, completely measured submission.

Submission total512MiB; original64MiB scientific limits are unchanged. The deadline is fixed when the session starts; `caesrbench-time` shows it and the time remaining; nothing extends it.
