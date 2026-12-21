# D6.4 observable metric

Version: `c2-observable-v1:D6.4`.

The primary score is the worst 25% of fixed observation-unit scores; whole mean and worst 10%/50% are also reported. Observable errors are aggregated over declared time phases before the curve `100/(1 + error/scale)`. Select the tail once per complete unit trajectory. A score of 50 means error equals its scale; it is not a pass threshold. No latent material/process state is scored. Use the existing Hermite member sites and floor corners. Columns, beams and floors each carry 1/3 mass, equally split among their fixed sites. Average Euclidean site distances separately over 0<t<12 and t>=12, then average phases equally; the scales are 5.837 mm (columns), 6.284 mm (beams), 6.309 mm (floors). Pool groups before one exact weighted-mass tail selection. Report aftershock separately. The twelve core private cases remain equally weighted, with ordinary/combination/history-pair diagnostics; public demos never enter that denominator. Invalid or incomplete cases get zero. See `metric_config.json` for the frozen policy. Nonuniform output grids use their fixed prescribed samples, not playback fps; arbitrary resampling is invalid. Weighted tails include a fractional boundary unit, so identical splitting/reordering with preserved weight cannot change the score.


## Corpus aggregation

The six public demos are outside the private score denominator. Evaluate all
twelve core cases: six ordinary and six challenging, each weighted 1/12.
For each fraction 10%, 25%, 50% and 100%, report the ordinary mean, challenging
mean and their equal-weight Avg. The primary field is `scores.tail_25.avg`.
The trusted corpus manifest binds private case IDs and groups; public corpus.json
exposes demo IDs and group counts. Missing cases or infrastructure/reference
failures yield no complete primary score. Invalid agent predictions retain zero
in the fixed denominator. A subset evaluation is a diagnostic, not a full score.
