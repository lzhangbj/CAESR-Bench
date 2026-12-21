# D1.2 scoring contract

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

Scorer: `d1.2-reconstruction-v3-shared`.
**Overall = 100 × (0.50G + 0.25A + 0.25D).**

L is the reference object's bounding-box diagonal. Appearance uses only fixed
reference-object foreground, pooling raw SSIM/LPIPS/RGB measurements across
views weighted by their reference foreground pixel counts. Background is excluded.
D averages each view's foreground credit equally over all six hidden views:
`exp(-abs(reference_Z-aligned_prediction_Z)/(0.05L))`, with missing hits scoring
zero. The single geometry-derived similarity supplies the depth scale.
Six input and six hidden views and 128-sample hidden RGB renders remain.

Input-ray precision eligibility and geometry-only registration are retained:
observed surfaces/free space are eligible, occluded backsides are unknown,
outside-frustum submitted samples receive zero credit. Node names and
retessellation do not define semantic groups. Recall uses fixed input-supported
reference samples. Registration and scoring have independent sample streams;
hidden imagery never selects alignment.

Every required measurement must be available; missing evidence never redistributes
component weights. PSNR, hard surface scores, distance/coverage diagnostics and
camera residuals have no additional weight. Scientific admission and official-run
status are separate from engineering score availability. SSIM, LPIPS and RGB MAE
feed A; they are not diagnostic-only in this scoring version. The scored
foreground measurements live under
`appearance.views[].reconstruction.appearance`; top-level `appearance.views[]`
image diagnostics cover the full image for this case and do not enter A.
Silhouette overlap and raw depth errors have no separate overall weights.

Qualification binds the exact case, reference appearance, capture interface and
runtime. Changing source appearance or supported material semantics requires fresh
qualification even when these equations are unchanged. Historical reports retain
their original formulas and references; score availability alone does not admit a
new case or interface revision.
