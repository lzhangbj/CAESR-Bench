# Current scoring: c2-observable-v1

1024 material-point scores after six-phase error averaging; 100/(1+e_mm/0.5408). Equal mean over all 12 cases. Equal mean of 12 cases. Metric version: c2-observable-v1. Sort unit scores ascending and average the lowest ceil(N*f) units for f=0.10,0.25,0.50,1.00; report score_tail_10/25/50/100 and whole_mean in [0,100]. The trusted configured tail_fraction=0.25 selects the primary score. Invalid cases have zero at all four fractions; existing case/group weights remain. Fixed output clocks are validated; missing or irregular samples are invalid. Mapping is after temporal error aggregation, once per trajectory. Scale e=tau means 50 points, not an automatic success threshold.

All score_tail_* fields use percentages, even when the legacy score field uses [0,1]. Tail fractions are benchmark configuration, never submission choices. Complete-corpus aggregation keeps the original case/group weights. Subset results remain diagnostic only.
