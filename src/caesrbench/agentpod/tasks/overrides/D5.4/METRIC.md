# Current scoring: c2-observable-v1:D5.4

{
  "metric_version": "c2-observable-v1:D5.4",
  "core": "c2-observable-v1",
  "units": "5248 fixed surface points; wheel spin quotiented by axisymmetry; qvel validity-only; t=0 excluded",
  "temporal_operator": "future RMS distance per surface point",
  "scales": "robot body 8.757 mm, robot feet 8.705 mm, cart chassis 8.705 mm, cart wheels 8.705 mm (official score). Each scored group has the metric scale max(3 x p, 0.05 x m): p = 2.902 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): robot body 175.1 mm, robot feet 158.5 mm, cart chassis 78.19 mm, cart wheels 78.95 mm. Curve, tails, weights and case aggregation are unchanged.",
  "weights": "Body/feet/cart/wheels each 25%; existing part balance and area weights within groups; exact weighted tail.",
  "curve": "100/(1+error/scale)",
  "primary_tail": 0.25,
  "report_tails": [
    0.1,
    0.25,
    0.5,
    1.0
  ],
  "legacy": "Keep four group RMS and old exponential group mean. New per-point rational tail differs from mapping the group RMS.",
  "invalid": "whole case zero; trusted-reference/infrastructure failure has no complete overall",
  "comparability": "Shared score convention, not equal task difficulty; no scale fitted to pilot scores"
}

The complete corpus is 12 equal-weight cases (6 ordinary + 6 challenge). Its primary score is the mean of case score_tail_25; report score_tail_10/50/100 as well. Invalid candidate output zeros its whole case; infrastructure failure is not an overall score.
