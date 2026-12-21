# Current scoring: c2-observable-v1:D5.2

{
  "metric_version": "c2-observable-v1:D5.2",
  "core": "c2-observable-v1",
  "units": "Ungrasped cloth points and surface body vertices, excluding t=0 and internal nodes",
  "temporal_operator": "mean future distance per point",
  "scales": "cloth 16.27 mm, object surface 11.55 mm (official score). Each scored group has the metric scale max(3 x p, 0.05 x m): p = 2.323 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): cloth 325.4 mm, object surface 230.9 mm. Curve, tails, weights and case aggregation are unchanged.",
  "weights": "Cloth/body each 50%; equal points within each group; exact weighted tail with fractional boundary.",
  "curve": "100/(1+error/scale)",
  "primary_tail": 0.25,
  "report_tails": [
    0.1,
    0.25,
    0.5,
    1.0
  ],
  "legacy": "Keep equal-group mean <=10 mm and both P95 <=30 mm for all twelve core probes; public demo validity gate is separate and uses no accuracy.",
  "invalid": "whole case zero; trusted-reference/infrastructure failure has no complete overall",
  "comparability": "Shared score convention, not equal task difficulty; no scale fitted to pilot scores"
}

The complete corpus is 12 equal-weight cases (6 ordinary + 6 challenge). Its primary score is the mean of case score_tail_25; report score_tail_10/50/100 as well. Invalid candidate output zeros its whole case; infrastructure failure is not an overall score.
