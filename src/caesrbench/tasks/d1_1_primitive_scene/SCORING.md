# D1.1 scoring contract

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

Scorer: `d1.1-shared-metrics-v1`; renderer: `d1.1-r4096-shared-v1`.
**Overall = 100 × (0.50G + 0.25A + 0.25D).**

L is the private object-arrangement bounding-box diagonal, excluding the table.
G scores supported object geometry; table geometry remains diagnostic.
For appearance, calculate separate object and table metrics, each equally
averaged across hidden views, then **A = 0.75 A_objects + 0.25 A_table**.
Both reference regions are required. Exclude background RGB.
D retains object/table/background depth weights 0.75/0.125/0.125 (renormalized
only over present reference depth regions). Positive depth credit is
`exp(-abs(reference_Z-prediction_Z)/(0.05L))`; missing hits score zero. Reliable
empty-background rays score one only when the prediction also has no hit.
One geometry-derived similarity applies throughout. Six input and six hidden
views remain; reference and submitted RGB use 4096 samples, fixed seed 0,
without denoising or adaptive sampling.

Every required measurement must be available; missing evidence never redistributes
component weights. PSNR, hard surface scores, distance/coverage diagnostics and
camera residuals have no additional weight. Scientific admission and official-run
status are separate from engineering score availability. The current case is
`artifacts/d1_release_v2/cases/D1.1`; its admission binds the frozen source at
`artifacts/d1_release_v2/qualified_code/src`. Changes to code, public interface or
case data require fresh qualification before official use. Recorded results keep
their original source identities and scores.
