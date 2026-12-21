# Evaluation — c2-observable-v1:D5.5

{
  "metric_version": "c2-observable-v1:D5.5",
  "core": "c2-observable-v1",
  "units": "Fixed body surface points plus 20 fixed x regions on each 80/160 mm deposited volume/velocity grid; no particle-ID matching",
  "temporal_operator": "mean future raw errors before any clipping or curve; t=0 validated but excluded",
  "scales": "body points 27.20 mm, volume regions 0.009054 (relative L1), velocity regions 0.03216 m/s (official score). Each scored group has the metric scale max(3 x p, 0.05 x m): p = 4.323 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): body points 544.0 mm, volume regions 0.1811 (relative L1), velocity regions 0.6431 m/s. Volume regions and velocity regions have no pixel equivalent and use 0.05 x m only. Curve, tails, weights and case aggregation are unchanged.",
  "weights": "Body/volume/velocity 50/25/25; bodies equal, grids equal, fixed regions equal; exact weighted tail.",
  "curve": "100/(1+error/scale)",
  "primary_tail": 0.25,
  "report_tails": [
    0.1,
    0.25,
    0.5,
    1.0
  ],
  "legacy": "v0.3 reference-only velocity denominators retained; false motion contributes nonnegative error. Report old per-frame clipped linear score separately.",
  "invalid": "whole case zero; trusted-reference/infrastructure failure has no complete overall",
  "comparability": "Shared score convention, not equal task difficulty; no scale fitted to pilot scores"
}

The complete corpus is 12 equal-weight cases (6 ordinary + 6 challenge). Its primary score is the mean of case score_tail_25; report score_tail_10/50/100 as well. Invalid candidate output zeros its whole case; infrastructure failure is not an overall score.

The raw output ABI, finite-value, shape, time, volume and geometry validity requirements remain unchanged. Whole future trajectories are required; t=0 is validated but excluded from scoring. Historical v0.3 per-frame clipped scores are auxiliary diagnostics only.
