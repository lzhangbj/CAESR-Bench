# D5.2 — c2-core12-v1

Current scoring follows METRIC.md and metric.json; the thresholds below are historical pass/fail criteria and are not used for scoring.


The maintained corpus contains **6 complete public demos and 12 core tests**, split into 6 ordinary and 6 challenge cases. Every core case has weight 1/12. The formal development budget remains **3600 seconds (60 minutes)**. This corpus migration performs **no agent runs and no model calls**; historical model results remain historical.

The primary case score uses the **worst 25%** of observable-unit scores. Also report worst 10%, 50% and 100%; the 12 case scores are then averaged equally. This changes corpus coverage, not the per-case physical metric, hidden response, solver validity threshold or native resource policy.

Clock: 151 frames at 25 Hz; 0–6 s. RGB spans the whole physical sequence, including the initial and final recorded times. Reference numeric responses stay private; public inputs remain initial state, exact controls, known geometry/components, calibrated cameras and complete RGB.

Metric: `c2-observable-v1:D5.2`. Observable units: Ungrasped cloth points and surface body vertices, excluding t=0 and internal nodes. Temporal reduction: mean future distance per point. Scales: cloth 16.27 mm, object surface 11.55 mm (official score). Each scored group has the metric scale max(3 x p, 0.05 x m): p = 2.323 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): cloth 325.4 mm, object surface 230.9 mm. Curve, tails, weights and case aggregation are unchanged. Weights within a case: Cloth/body each 50%; equal points within each group; exact weighted tail with fractional boundary..

Public demos:

- `D2_box_diagonal`
- `D2_box_diagonal_second`
- `D3_cylinder_arc`
- `D3_cylinder_arc_second`
- `D4_ellipsoid_zigzag`
- `D4_ellipsoid_zigzag_second`

The public `corpus.json`, `contract.json` and `observations.json` agree on demo inventory and case weights. `METRIC.md` defines primary and auxiliary scores. Existing component interfaces and explicit-submit semantics are unchanged. Invalid candidate output gives its whole case zero; infrastructure failure does not produce a complete overall score.

The full public D2_box_diagonal compile/output-validity gate runs separately before the 12 private probes. It uses no reference accuracy threshold. The original mean≤10 mm and cloth/body P95≤30 mm criteria apply to each probe; core reporting remains the observable tail metric. New second-demo IDs select an existing native shape plus their own explicit control file.
