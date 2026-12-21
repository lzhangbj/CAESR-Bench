# D5.5 — c2-core12-v1

The maintained corpus contains **6 complete public demos and 12 core tests**, split into 6 ordinary and 6 challenge cases. Every core case has weight 1/12. The formal development budget remains **3600 seconds (60 minutes)**. This corpus migration performs **no agent runs and no model calls**; historical model results remain historical.

The primary case score uses the **worst 25%** of observable-unit scores. Also report worst 10%, 50% and 100%; the 12 case scores are then averaged equally. This changes corpus coverage, not the per-case physical metric, hidden response, solver validity threshold or native resource policy.

Clock: 201 frames at 20 Hz; 0–10 s. RGB spans the whole physical sequence, including the initial and final recorded times. Reference numeric responses stay private; public inputs remain initial state, exact controls, known geometry/components, calibrated cameras and complete RGB.

Metric: `c2-observable-v1:D5.5`. Observable units: Fixed body surface points plus 20 fixed x regions on each 80/160 mm deposited volume/velocity grid; no particle-ID matching. Temporal reduction: mean future raw errors before any clipping or curve; t=0 validated but excluded. Scales: body points 27.20 mm, volume regions 0.009054 (relative L1), velocity regions 0.03216 m/s (official score). Each scored group has the metric scale max(3 x p, 0.05 x m): p = 4.323 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): body points 544.0 mm, volume regions 0.1811 (relative L1), velocity regions 0.6431 m/s. Volume regions and velocity regions have no pixel equivalent and use 0.05 x m only. Curve, tails, weights and case aggregation are unchanged. Weights within a case: Body/volume/velocity 50/25/25; bodies equal, grids equal, fixed regions equal; exact weighted tail..

Public demos:

- `demo_surge`
- `demo_cross`
- `demo_left`
- `demo_phase`
- `demo_stop`
- `demo_mixed`

The public `corpus.json`, `contract.json` and `observations.json` agree on demo inventory and case weights. `METRIC.md` defines primary and auxiliary scores. Existing component interfaces and explicit-submit semantics are unchanged. Invalid candidate output gives its whole case zero; infrastructure failure does not produce a complete overall score.

The development simulator whitelist accepts exactly the six demo IDs in corpus.json. Test controls and private raw states are not development feedback.
