# D5.1 — evaluation

Current outer metric: `c2-observable-v1:D5.1`. Unchanged native compatibility default metric: `d5.0-absolute-point-tail25-tau5mm-k1-1`. Score absolute corresponding-surface-point
trajectory accuracy using the globally worst-scoring 25% of points from the
predeclared responsive bodies. There is no appearance, velocity-accuracy,
nearest-neighbour, size-normalization, static-baseline subtraction or alignment term.

## Fixed surface points and symmetry

Each body has **256 points**, drawn uniformly by surface area: triangle probability
is proportional to area, then barycentric coordinates are sampled uniformly inside
that triangle. The deterministic PCG64 seed is 20261021. Published local points,
triangle IDs, barycentric coordinates and mesh hashes are fixed across all frames,
cases, models and tail-fraction comparisons. Each point has equal score weight.
Points are stored in `evaluation_geometry/*_points.json`; mesh scale is applied.

At each future timestamp, transform these same local points using predicted and
reference poses. Use the whole-body symmetry rule: select ONE allowed symmetry
for the entire body that minimizes exact area-weighted whole-surface RMS, with the
first stored symmetry breaking ties. The existing quadrature/moments provide this
selection only, not the new accuracy score. Compute the 256 corresponding-point
Euclidean distances under that single symmetry, in millimetres. Symmetry may be
selected per timestamp; individual points cannot choose separate symmetries or
nearest neighbours. No arbitrary rigid alignment is allowed.

## Full-trajectory error and global lower tail

For each point, average distances within each control interval (start,end]. Give
conditioning (0–0.5 s) 5% weight and divide the remaining 95% equally over subsequent
intervals in `control.times_s`. This gives one full-trajectory mean distance e_i.
The exact framework-owned t=0 state is unscored. This is a mean of Euclidean point
distances, not an RMS over points or time, and not a mean of per-frame scores.

```text
point_score_i = 100 / [1 + (e_i / τ)^k]
τ = metric scale (scored body points 27.45 mm); k = 1
case_score = mean of the lowest ceil(N × 0.25) point scores
regular_score = equal mean of the 6 regular case scores (analysis)
challenge_score = equal mean of the 6 challenging case scores (analysis)
overall_score = equal mean of all 12 case scores
              = (regular_score + challenge_score) / 2
```

Overall is the primary reported score. Use unrounded case/split scores; do not
pool surface points across cases or select another tail across the 12 cases.
A complete overall requires both complete splits. Invalid predictions stay zero
in the denominator; infrastructure-incomplete cases must be resolved first.
The historical full ID domain was 000–011 for regular cases and challenge_000–challenge_011
for challenges. The current package selects six regular and six challenge cases declared by the trusted corpus. Public corpus.json exposes only group counts and demo IDs; unselected historical cases are extended data outside the core score.
Split-level runner reports retain their own means; the combined report supplies
the 12-case overall.

Combine ALL points from the case's responsive bodies before selecting the tail.
N = 256 × number of responsive bodies. Flatten bodies by ascending object ID and
points in stored order; sort scores stably to resolve ties. Select the tail ONCE
per complete case, not per frame, phase or body. A poorly predicted body can supply
all selected points. Equal counts do not imply equal body weights after selection.
Per-body mean scores are diagnostics only; do not average them again for the total.

Point errors of 0, τ, 2τ and 5τ score 100, 50, 33.33 and 16.67. Each scored group has the metric scale max(3 x p, 0.05 x m): p = 5.732 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): scored body points 548.9 mm. The judge reports at its native τ = 5 mm; the official score is recomputed from the same point errors at this metric scale. Static predictions
can score above zero; report their score without normalization. Diagnostic tail
fractions of 10%, 50% and 100% use the exact same points, errors and curve. Current reports expose score_tail_10, score_tail_25, score_tail_50 and score_tail_100 under c2-observable-v1:D5.1. Historical d5.0-absolute-point-tail*-tau5mm-k1-1 identities are native compatibility aliases.
The production/default fraction is 25%.

## Target bodies, validity and reporting

The following table describes regular tests. Challenging cases 000–002 score
body_000; 003–005 score body_003/004/005; 006–011 score body_004/005.

| Family | Scored bodies |
| --- | --- |
| Single-body, tests 000–002 | body_000 |
| Collision chain, tests 003–005 | body_003, body_004, body_005 |
| Obstacle interaction, tests 006–008 | body_004, body_005 |
| Support withdrawal, tests 009 and 011 | body_003, body_004, body_005 |
| Retained support, test 010 | body_004, body_005 |

Parked props, table, fence and prescribed pusher earn no accuracy credit. All four
dynamic bodies must still be exported with valid full states. All scheduled future
frames are required. Missing/extra/duplicate/wrong-time/nonfinite/malformed states
or execution failure zero the whole case: the full-trajectory point metric cannot
be improved by omitting an inaccurate part of a trajectory. Timestamp tolerance remains 1e-6 s. Velocities
must be valid but do not contribute accuracy points. All cases stay in the denominator.

Reports include metric identity, τ, k, tail fraction, per-point trajectory errors
and scores, selected indices, per-body means/selected counts, phase errors and
validity. Shared `score` is 0–1; `score_percent` and point scores are 0–100.
Rescoring saved pilot
outputs is retrospective evaluation, not a new pilot under the revised objective.
