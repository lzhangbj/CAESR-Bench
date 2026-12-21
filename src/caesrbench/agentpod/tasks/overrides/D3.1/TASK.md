# D3.1 — Rocky trail, reference appearance protocol

Build a static 5.5 × 7.5 metre rocky-trail scene, in metres with Z up. Use the
supplied drawings and `requirements.json` for the site, trail corridor, terrain
samples, interpolation envelopes, object size bands, and planting requirements.
Explicit numeric ranges resolve ambiguous drawing precision.

Required semantic components are terrain, soil_base, L01–L05, P01–P05, and
groundcover. L01–L04 are four whole rocks; L05 includes branched deadwood and ivy;
P01–P05 include each shrub's branches and leaves. Soil_base includes slab and
perimeter skirt; terrain contains only the ground surface. Optional pebbles or
plants belong to groundcover only if its height/coverage requirements are met.
Measured presence uses actual faces, area, dimensions and occupied geometry;
labels, empty selectors and flat substitutes cannot satisfy those obligations.
Support uses the submitted terrain and the disclosed embedment bands.

A scores the ten specified rocks/deadwood/shrubs using twenty supplied images.
It does not score terrain, soil or groundcover appearance. Required sizes remain
world-axis extents, and G/Q constrain the submitted geometry before A alignment.
Native ceilings remain 512 MiB, 2,000,000 evaluated vertices and triangles,
512 objects, one static query, and absolute coordinates bounded by 1,000 metres;
consult `scene_contract.json` for exact limits and separate runtime budgets.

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

The deadline is fixed when the session starts. Read budget.json for the bound stage limits. `caesrbench-time` shows the deadline and the time remaining; nothing extends the deadline. The submission limit is 512 MiB. The last accepted submission is the one evaluated; if none has been accepted when the session ends, the content of /work/submission is submitted automatically.
