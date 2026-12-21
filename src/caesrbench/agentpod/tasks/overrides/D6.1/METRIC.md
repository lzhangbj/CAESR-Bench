# D6.1 observable metric

Version: `c2-observable-v1:D6.1`.

The primary score is the worst 25% of fixed observation-unit scores; whole mean and worst 10%/50% are also reported. Observable errors are aggregated over declared time phases before the curve `100/(1 + error/scale)`. Select the tail once per complete unit trajectory. A score of 50 means error equals its scale; it is not a pass threshold. No latent material/process state is scored. The existing H/Q-balanced material/tool point metric is mathematically unchanged except for its scale, now 7.979 mm. Pool 1024 material points and 256 points for each used tool with equal point weight; use ceil(N*f) tail rounding. Score tools only strictly between release and capture, equally averaging their nonempty H/Q phases. Invalid eligible point observations give zero to the affected fixed unit, which remains in the denominator. The C2 session score field stays 0–1; score_percent and all auxiliary scores are 0–100. Six ordinary and six challenge cases keep equal split weights. See `metric_config.json` for the frozen policy. Nonuniform output grids use their fixed prescribed samples, not playback fps; arbitrary resampling is invalid. This equal-point metric selects ceil(N*f) units; it does not use a fractional boundary point.


## Corpus aggregation

The six public demos are outside the private score denominator. Evaluate all
twelve core cases: six ordinary and six challenging, each weighted 1/12.
For each fraction 10%, 25%, 50% and 100%, report the ordinary mean, challenging
mean and their equal-weight Avg. The primary field is `scores.tail_25.avg`.
The trusted corpus manifest binds private case IDs and groups; public corpus.json
exposes demo IDs and group counts. Missing cases or infrastructure/reference
failures yield no complete primary score. Invalid agent predictions retain zero
in the fixed denominator. A subset evaluation is a diagnostic, not a full score.
