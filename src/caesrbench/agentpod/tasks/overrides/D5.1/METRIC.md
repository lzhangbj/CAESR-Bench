# D5.1 — c2-observable-v1:D5.1

{
  "metric_version": "c2-observable-v1:D5.1",
  "core": "c2-observable-v1",
  "units": "256 corresponding points per responsive body; fixed sample identity and whole-body symmetries",
  "temporal_operator": "phase-weighted mean distance: 5% conditioning, 95% split equally over later control intervals",
  "scales": "scored body points 27.45 mm (official score). Each scored group has the metric scale max(3 x p, 0.05 x m): p = 5.732 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): scored body points 548.9 mm. Curve, tails, weights and case aggregation are unchanged.",
  "weights": "Equal point weights; ceil(N*f) lower tail, stable object-ID/sample order; 12 equal-weight cases.",
  "curve": "100/(1+error/scale)",
  "primary_tail": 0.25,
  "report_tails": [
    0.1,
    0.25,
    0.5,
    1.0
  ],
  "legacy": "Equivalent at the primary 25% tail; adds whole mean and auxiliary tails.",
  "invalid": "whole case zero; trusted-reference/infrastructure failure has no complete overall",
  "comparability": "Shared score convention, not equal task difficulty; no scale fitted to pilot scores"
}
