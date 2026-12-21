# D1.3 scoring contract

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

Scorer: `d1.3-geometry-appearance-depth-v2-shared`.
Evaluator: `d1.3-zero-area-surface-v1`. Exactly zero-area faces are omitted
from numeric alignment/scoring without a size threshold; tiny positive-area
faces remain. Nonfinite geometry, invalid indices and empty surfaces are rejected.
**Overall = 100 × (0.50G + 0.25A + 0.25D).**

L is the frozen private reference room extent; its numeric value is not supplied.
G uses all 177 input-supported regions, equal stratum mass across structure,
furniture and small objects, then equal region mass within each stratum.
Surface F-scores use soft distance credit.
One geometry-only similarity is frozen for the entire room, cameras and depth.

Appearance retains full source-valid photographs and fixed regional comparisons:
S is mean full-view SSIM; Lp is the equal average of mean full-view LPIPS and
region-balanced LPIPS; C is region-balanced RGB MAE over each region's held-out
appearances. Apply the shared appearance formula to S, Lp, C. Regional LPIPS
uses the fixed reference-selected 512-pixel crop. The fixed 175-region appearance
inventory excludes regions 70 and 101 for insufficient pixels; both remain in
geometry and full-photo appearance. Required region failures never shrink weights.

D compares scan-derived axial depth, **not independent sensor depth truth**.
Render a separate one-sample unfiltered Z pass at the exact private ray-map
camera resolution (longest edge 1024), under the same scene and alignment as RGB.
Use the reference-valid scan mask intersected with the fixed input-supported
photo mask (nearest resize). Those masks exclude scan holes, privacy pixels,
uncertain edges and grazing surfaces, and require two-input-view support.
Credit is `exp(-abs(aligned_prediction_Z-reference_Z)/reference_Z/0.05)`;
missing predicted hits score zero. Average pixels per view, then four views equally.
Depth artifacts are hash-bound and checked for bounded shape/type before loading.

Acquisition remains **16 inputs / 4 hidden views**, with 512-sample hidden RGB.
All four RGB/depth comparisons and all fixed eligible appearance regions are
required. No reference subset is chosen based on submission quality.

Every required measurement must be available; missing evidence never redistributes
component weights. PSNR, hard surface scores, distance/coverage diagnostics and
camera residuals have no additional weight. Scientific admission and official-run
status are separate from engineering score availability. Official use requires
the selected release's matching case, source and hash-bound qualification receipts.
Working-tree changes require fresh qualification.
