# D1.5 scoring contract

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

Scorer: `d1.5-reconstruction-v3-arithmetic`.
**Overall = 100 × (0.50G + 0.25A + 0.25D)** (weighted arithmetic mean).
Every component must be measured; a zero component earns no credit for that component.

L is the private input-supported reference bounding-box diagonal; its numeric
value is not supplied. G averages the three soft surface F-scores,
with equal recall weights for terrain, trees/wood and rocks/understory. Predicted
surfaces in observed free space remain precision-eligible. Free-space credit is diagnostic only; it adds no multiplier to G. Unknown backsides remain unknown.
Dense raster samples form nearest-neighbor search sets; only query points are
sampled, with the existing 1% query approximation and negligible far-distance cutoff.

A covers the **whole image**, including sky, fog, water and disocclusions. Average
raw SSIM/LPIPS/RGB equally over the four hidden views, then apply shared A.
Keep observed/unobserved RGB diagnostics. Geometry masks never trim appearance.
The fixed Filmic/compositing rendering pipeline remains.
D uses reliable input-observable reference surface pixels and
`exp(-abs(aligned_prediction_Z-reference_Z)/reference_Z/0.05)`.
Average pixels per view, then views equally. Missing hits receive zero credit.
Reference masks exclude ambiguous water/reflection/sky and mixed raster samples.

Acquisition remains **16 inputs / 4 hidden views**. All 20 required camera
outputs must be present. One similarity fitted to input camera centers and
orientations resolves scene gauge; hidden RGB/depth never select it.

Every required measurement must be available; missing evidence never redistributes
component weights. PSNR, hard surface scores, distance/coverage diagnostics and
camera residuals have no additional weight. Scientific admission and official-run
status are separate from engineering score availability. Official use requires
qualification bound to the exact case and source revision.
