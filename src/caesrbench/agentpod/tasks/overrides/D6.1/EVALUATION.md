# D6.1 — corresponding material-point trajectory metric

Metric identity: `c2-observable-v1:D6.1`; previous `d6.1-material-point-tail25-5mm-1` is the equivalent legacy baseline.
This metric supersedes surface-distance scoring. Previous results remain historical;
the preceding material-point release used a historical 24-case corpus. The current core inventory is defined in corpus.json.
Changed controllers or public inputs require their own fresh admission; the selected maintenance receipt binds the current candidate and its execution controller.

## Fixed samples

| Object / initial region | Point count |
| --- | ---: |
| Material top outer layer | 768 |
| Material side outer layers | 256 |
| Each tool with a scheduled free-motion interval | 256 |

Material markers are fixed identities from the disclosed initial particle layout.
They lie in the outermost volume-particle layer, about 7.5 mm inside the boundary,
not exactly on the rendered surface. Initial nearest-face classification and a
15 mm layer threshold identify candidates; deterministic seed-0 selection chooses
markers without replacement. Bottom markers are excluded. Public material_points.npz
provides ordered particle_ids, initial positions_m and region labels. These labels
control sampling only: they carry no score weight. Track the same material points
through deformation; do not rematch nearest surfaces at each frame.

Tool markers are 256 seed-0 area-uniform points on each supplied tool mesh, fixed
in its local coordinates. Transform them with predicted/reference poses. Even
geometrically symmetric tools retain point identities; rotation can affect error.
Tools that never enter free motion are excluded from the case's point pool.

## Error and score

For each point i and eligible scheduled timestamp t:

```text
d(i,t) = ‖predicted_position(i,t) − reference_position(i,t)‖₂
e(i) = mean of the available phase-mean distances for point i
s(i) = 1 / (1 + e(i) / 0.007979 m)
N = 1024 + 256 × number_of_active_tools
K = ceil(0.25 × N)
case_score = 100 × mean(the K lowest s(i) across ALL points)
ordinary_score = mean(the 6 ordinary case scores)
challenge_score = mean(the 6 challenging case scores)
overall_score = mean(all 12 core case scores) = (ordinary_score + challenge_score) / 2
```

Select the worst quarter only once, after each point's full-trajectory error is
computed. There are no separate material/tool, top/side, phase or object tail
quotas, and no 75/25 object weights. Sampling counts determine representation,
not guaranteed contributions to the final score. Errors 0, 2.5, 5 and 10 mm give
100%, 66.67%, 50% and 33.33%. The curve is applied after temporal averaging.

Ignore t=0 and pre-release frames. H runs from first release up to but excluding
last release; Q runs from last release onward. Material points average H and Q
means equally. Tool points use only strictly-after-release, strictly-before-capture
frames, averaging the phase means in which that tool has free motion. Prescribed
motion earns no tool credit. Output cadence remains 60 Hz; internal step is free.

The two split scores must also be reported separately. An incomplete split has no
complete split score. Pre-core12 historical twelve-case scores were ordinary-only and must not
be compared with the combined score as though they used the same case set.

## Output validation

Export time_s, points_path and rigid_states. The point NPZ contains only positions_m,
float32/float64 shape (1024,3), in public marker order. Values must be finite and
within ±3 m; files must stay under output_directory and at most 65,536 bytes.
Rigid states retain the existing pose/velocity schema. Velocities are validated,
but not scored. No appearance, parameter or hidden internal-state score is used.

Missing/invalid eligible point positions give infinite error (zero point score),
not omitted timestamps. Other valid objects remain independently eligible.
The CPU judge validates archives and clocks and reports point errors, scores and
selected worst-quarter indices. Reference admission is separate from model scoring.

## Current report

See [METRIC.md](METRIC.md) for the four tails, group aggregation and complete-corpus requirements.
