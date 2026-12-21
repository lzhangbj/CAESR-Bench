# D6.5 observable metric

Version: `c2-observable-v1:D6.5`.

The primary score is the worst 25% of fixed observation-unit scores; whole mean and worst 10%/50% are also reported. Observable errors are aggregated over declared time phases before the curve `100/(1 + error/scale)`. Select the tail once per complete unit trajectory. A score of 50 means error equals its scale; it is not a pass threshold. No latent material/process state is scored. Use corresponding reference mesh nodes with fixed rest-area lumped weights. On evaluation_frames, average Euclidean distance per node within loaded, unloading and unloaded, then average phases equally. Apply the rational curve at 13.55 mm and select an exact weighted-mass tail. Preparation frames do not count. Invalid or incomplete cases get zero. Keep ordinary/challenge weights 1/2 each and the three equal A/B pair means. Historical RMS and the old 8 mm exponential score remain separately labelled diagnostics. See `metric_config.json` for the frozen policy. Nonuniform output grids use their fixed prescribed samples, not playback fps; arbitrary resampling is invalid. Weighted tails include a fractional boundary unit, so identical splitting/reordering with preserved weight cannot change the score.


## Corpus aggregation

The six public demos are outside the private score denominator. Evaluate all
twelve core cases: six ordinary and six challenging, each weighted 1/12.
For each fraction 10%, 25%, 50% and 100%, report the ordinary mean, challenging
mean and their equal-weight Avg. The primary field is `scores.tail_25.avg`.
The trusted corpus manifest binds private case IDs and groups; public corpus.json
exposes demo IDs and group counts. Missing cases or infrastructure/reference
failures yield no complete primary score. Invalid agent predictions retain zero
in the fixed denominator. A subset evaluation is a diagnostic, not a full score.
