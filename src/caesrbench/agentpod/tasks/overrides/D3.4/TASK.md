# D3.4: reconstruct a twirling dress from sparse sketches

Build and animate the printed open-surface dress in Blender 4.5.3 LTS. Read
design_brief.json, scene_contract.json, evaluation_policy.json and the sketches.
There are three supplied speed/stop scenarios, each with five timestamped panels.
Only these scenarios are evaluated: no new turning speeds or stopping times.
The speed ramps linearly up for .4 seconds, remains constant, ramps down over
the final .4 seconds before its specified stop, then remains zero. Motion lasts
five seconds including settling. The attachment support rotates about world Z.

Inputs contain three neutral shape drawings, fifteen motion drawings, dimensions,
the prescribed support curve, a print design and calibrated cameras. Cyan is the
amodal hem trace, including hidden portions; black is the projected silhouette.
Identical 2D paths are included in the contract. These are not raster-only inputs.
No garment mesh, dense posed 3D surfaces, cloth settings or deformation recipe is supplied.

Submit exactly scene.blend, mapping.json and summary.md. Map one component dress
and one scalar scenario selector (0,1,2). It chooses the complete reconstruction
for that supplied scenario. Use a connected manifold surface with two openings,
fixed indexed triangle topology (triangulate before baking animation), no thickness shell, and no extra physical objects.
There is no mannequin, floor or hidden collider. Support is kinematic attachment.
Implement motion/deformation using your own rig, simulation or procedural system.
Packed per-scenario shape-key animation is valid; live physics/external caches
must be baked to supported native animation before submission. No live solver,
bone count, or generalization to unseen parameters is required.

Pack artwork/dress.png unchanged. Assign fixed cylindrical UVs in the neutral
pose: u=atan2(y,x)/(2*pi)+.5 modulo one; v=(z-.15)/1.2. Triangles crossing the UV
seam must unwrap consistently. Use an unanimated direct Image Texture to
Principled Base Color to Material Output shader; arbitrary shader equivalence
is outside this version. Preserve the print throughout deformation.

Reconstruct all five seconds, not just the shown frames. Both openings, dimensions,
attachment to the rotating support, limited stretching, nonrigid motion, settling,
distinct scenario responses and strict self-intersection checks are mandatory.
The current reconstruction score compares withheld reference surfaces at 138
non-sketch states and RGB at 18 states / 36 oblique and top views. Geometry and
appearance each contribute 50%; per scenario/component aggregation is half the
mean plus half the worst-20-percent mean (round up). Geometry uses bidirectional
soft surface F at 3/6/12 mm; appearance uses the published SSIM/LPIPS/RGB formula.
Require total >=75, every scenario/component >=.60, every geometry frame and
appearance view/frame >=.50, plus all public validity gates including every
sketch >=.65. See evaluation_policy.json for exact formulas and tolerances.
The full 153-state validity schedule and 36 scored views are public. No alignment,
retiming or color fit is allowed. Hidden folds/intermediate motion are not uniquely
determined by the sketches; reference agreement is a stronger objective than
plausibility.  Finite
sampling does not prove continuous collision freedom.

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

Submission total:512MiB; original scientific limits are unchanged. The deadline is fixed when the session starts; `caesrbench-time` shows it and the time remaining; nothing extends it.
