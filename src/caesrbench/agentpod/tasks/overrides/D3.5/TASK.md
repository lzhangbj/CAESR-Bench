# D3.5 — Build and rig a horse from calibrated neutral images
Reconstruct the pictured textured horse, design a skeletal rig and skinning, and
animate the supplied one-second gallop. No mesh, texture atlas, source skeleton
or skin weights are supplied. Work offline from these public files only.

Read scene_contract.json, evaluation_policy.json and the native interface.
observations/ contains eight neutral RGB views, with exact orthographic cameras,
metre scale, Z-up coordinates and disclosed lighting. Matching *_parts.png
images identify body in red, hair in green and eyes in blue. These are trusted
opaque surface masks; their scoring ignores your material colors. landmark_guides/ contains
numbered projections, including occluded anchors; use the clean RGB for appearance.
landmarks.json provides only 25 semantic neutral patch-centroid positions (no source
vertex indices). motion_targets.json retains nine poses and the hoof contacts.

Build three mesh components: body (connected torso/head/legs/hooves), hair
(mane/tail; multiple strands/islands allowed), and eyes (both eyes may share one
mesh). Each maps to one whole mesh object. Different topology, UVs, materials,
textures, bone counts and skeleton hierarchies are allowed. There is no hidden
neutral/intermediate surface or source-rig matching. Shape is semantic-mask IoU
across the supplied views (body 70%, hair 20%, eyes 10%, two-pixel boundary tolerance); appearance compares their foreground RGB/SSIM.
Both reconstruction and motion have quality floors; read the full policy.

Apply modeling modifiers and object transforms before submission. Keep meshes
static in neutral coordinates, with one active Armature modifier per component
and a single shared armature. Use normalized vertex-group weights. Animate the
armature; no shape keys, mesh animation, mesh caches, auxiliary visible geometry,
or remaining modeling/corrective modifiers. Pack all texture images. Materials
must be static. These rules keep rest capture and skeletal ablation unambiguous.

Landmarks are NOT arbitrary points you may attach to bones. The trusted evaluator
binds each public neutral anchor to your substantial surface and keeps fixed
convex weights through motion. It uses a containing tetrahedron of up to four
nearby surface vertices for interior patch centroids, otherwise the nearest
triangle. The public helper specifies deterministic radius and vertex bounds. Body anchors use
the largest connected surface; it must contain at least 90% of body area. Hair
anchors use islands containing at least 0.2% of hair area. Anchors must be within
0.03 character lengths (0.075 m), with local surface support as defined in the
policy. Detached markers cannot replace anatomical geometry. You can reproduce
bindings with the public horse_images.surface_bindings helper on your rest meshes.
Keep topology fixed during animation. Skinning must actually drive all components.

Motion policy v4 uses neutral-area mean principal stretch error and exact neutral-area RMS for temporal and armature-ablation measurements. Other weights and bands are unchanged; see evaluation_policy.json. Collision policy v2 replaces the 0.027 crossed-triangle-area limit with transverse crossing-curve length / character length <= 1.45 at every motion sample. The legacy collision fields in motion_targets.json and the motion contract are inactive compatibility metadata; evaluation_policy.json contains the active collision definition.
The evaluator captures rest plus the same 61 motion states, and renders eight
neutral views only. Rest capture uses raw mesh coordinates and armature REST
mode; animation begins at frame 1 (24 fps). The public targets are surface points,
not joint centers. Match cycle displacement and loop position/velocity, contact
height and ground-relative velocity. No exact hidden intermediate poses are used.

Submit exactly scene.blend, mapping.json, summary.md. mapping.json uses
version d3-native-mapping-v2, task_id D3.5, components body/hair/eyes with one
object selector each and polygons null; controls is {}. Development ends at the deadline, or earlier with
`caesrbench-finish` after a submission has been accepted.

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

The deadline is fixed when the session starts. Read budget.json for the bound stage limits. `caesrbench-time` shows the deadline and the time remaining; nothing extends the deadline. The submission limit is 4 GiB. The last accepted submission is the one evaluated; if none has been accepted when the session ends, the content of /work/submission is submitted automatically.
