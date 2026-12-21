# Current scoring: c2-observable-v1:D5.3

{
  "metric_version": "c2-observable-v1:D5.3",
  "core": "c2-observable-v1",
  "units": "58 material chain nodes, input/output shaft markers (radius .13 m), idler center",
  "temporal_operator": "per-unit maximum RMS across whole future trajectory, control-event +/-0.25 s windows and all 0.5 s rolling windows",
  "scales": "chain 57.63 mm, shafts 12.71 mm, idler 5.437 mm (official score). Each scored group has the metric scale max(3 x p, 0.05 x m): p = 1.812 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): chain 1153 mm, shafts 254.3 mm, idler 2.429 mm. Curve, tails, weights and case aggregation are unchanged.",
  "weights": "Four groups each 25%; equal chain-node weights; exact weighted tail with fractional boundary.",
  "curve": "100/(1+error/scale)",
  "primary_tail": 0.25,
  "report_tails": [
    0.1,
    0.25,
    0.5,
    1.0
  ],
  "legacy": "Keep original full/event/rolling diagnostics, severity<=1 pass and geometry gate; old max-group squared curve is reported separately.",
  "invalid": "whole case zero; trusted-reference/infrastructure failure has no complete overall",
  "comparability": "Shared score convention, not equal task difficulty; no scale fitted to pilot scores"
}

The complete corpus is 12 equal-weight cases (6 ordinary + 6 challenge). Its primary score is the mean of case score_tail_25; report score_tail_10/50/100 as well. Invalid candidate output zeros its whole case; infrastructure failure is not an overall score.
