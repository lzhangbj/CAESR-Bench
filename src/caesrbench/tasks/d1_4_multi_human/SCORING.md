# D1.4 scoring contract

All components are in [0, 1], and the final score is in [0, 100]. Shared
metric profile: `d1-shared-metrics-v1`. Geometry G is the mean soft surface
F-score at **0.25%, 0.5%, and 1%** of a frozen reference scale L. At each band b,
precision and recall use `exp(-distance/b)` credit and combine as `2PR/(P+R)`
(zero when both are zero). Keep each task's reference support and balancing.

Appearance uses **A = (max(SSIM,0) × exp(-LPIPS/0.25) × exp(-RGB_MAE/0.25))^(1/3)**.
SSIM uses an 11-pixel Gaussian window (sigma 1.5), measured at reference-mask
centers with excluded pixels filled with neutral 0.5 RGB. LPIPS is the pinned
offline AlexNet v0.1 implementation, longest edge at most 256, minimum short edge
64, with the same neutral mask fill. RGB is display RGB in [0,1]. LPIPS weights
are required (SHA-256 `1e928944af0fa4f37ab4f27f2ba4ffc7aade75ba7ae7748296d501550fdb5969`).
No prediction mask, per-view alignment, exposure fit or color fit can change
reference support. Missing predicted surfaces remain in appearance comparisons.
Raw metrics are averaged with the fixed weights below before applying A.

Scorer: `d1.4-reconstruction-v2-shared-body`.
**Overall = 100 × (0.35 * geometry + 0.35 * body_fit + 0.15 * silhouette + 0.15 * appearance).**

L is mean private canonical standing height; its numeric value is not supplied. Geometry recall is equally balanced across the two people; all submitted
meshes, including context, enter precision. Existing input visibility/parallax
and contact-seam exclusions remain. Appearance uses fixed reference-person
foreground, equally averaging raw metrics across both people and both hidden
views; background RGB is excluded. Silhouette is mean reference union IoU across
both hidden views, including all submitted geometry and reliable background
false positives. Fixed uncertain reference boundaries remain excluded.

Body-fit B uses regenerated SMPL-X common anatomical joints against fitted SMPL
reference joints. Apply the **single frozen scene similarity**, assign people
by Hungarian pelvis distance, and never refit a person independently. Let e_i
be each matched person's mean common-joint distance. With N_ref reference people
and N_pred submitted people:
**B = 2 × sum(exp(-e_i/(0.05L))) / (N_ref + N_pred)**.
Thus missing and extra people lose credit, exact complete agreement scores 1,
and no matched people scores 0. This is versioned engineering reference-fit
agreement; it neither subtracts the cross-model discrepancy nor claims physical
joint ground truth. Body score version: `d1.4-common-joints-v1`.

Two hidden views at 128 samples are required. Malformed/missing required body
artifacts force overall zero after a complete evaluation, preserving measured
components. Missing reference/model dependencies are unavailable or infrastructure
errors, not agent zero scores. Hand/face accuracy, clothing/body consistency,
per-person silhouette, pelvis displacement and hard F-scores remain diagnostic.
There is no scored depth term.

Every required measurement must be available; missing evidence never redistributes
component weights. PSNR, hard surface scores, distance/coverage diagnostics and
camera residuals have no additional weight. Scientific admission and official-run
status are separate from engineering score availability. The live readiness checker must pass before official evaluation. Qualification is
bound to exact case, code and evidence hashes; source changes require fresh
qualification on Blender 4.5.3 LTS. Frozen reports retain their recorded versions.
