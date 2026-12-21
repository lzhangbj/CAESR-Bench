# D9.5 checkpoint and stopping rules

Profile `d95-absolem-policy`.

| Checkpoint | Predicate |
|---|---|
| stairs | Whole robot clears the stair/crest zone with valid support for one second (21 consecutive control boundaries). Historical credit persists after reversing or subsequent failure. |
| turn | Whole robot clears the confined turn zone with valid support for one second (21 consecutive control boundaries). Historical credit persists after reversing or subsequent failure. |
| gap | Whole robot clears the equal-bank gap zone with valid support for one second (21 consecutive control boundaries). Historical credit persists after reversing or subsequent failure. |
| goal | Whole robot is currently inside the destination with valid support and all terrain cleared; no physical failure. |
| stopped | All final 21 control-boundary samples satisfy the destination and stationary conditions; no physical failure. |

Terrain checkpoint names refer to terrain type, independent of order. Clear means the rearmost projection of the conservative whole-robot collision envelope exceeds the zone end by 0.005 m. Valid terrain support retains the preceding candidate's corridor envelope, both-side upward support, attitude below 45 degrees, and no pit-floor contact. A terrain checkpoint is earned at the control boundary where this condition has held at 21 consecutive control boundaries, spanning one second, and is then kept as historical credit: later reversing, losing valid support, rollover or falling into the gap does not revoke it. Rewind to a state before that boundary restores the checkpoint history of that state; discarded branch achievements never transfer. The goal checkpoint uses the current sample; leaving the destination revokes it. Stopped credit uses the final one-second window and is revoked when the condition is lost. No historical best score is selected.

Goal geometry and stationary thresholds are unchanged: longitudinal half-length 0.85 m, lateral margin 0.015 m, linear speed below 0.02 m/s, angular speed below 0.05 rad/s and drive encoder rates below 0.1 rad/s. Complete success requires all five checkpoints.

Completing checkpoints earns partial credit. Aim to complete the entire task within the available time using as few control actions as possible. Additional efficiency reward requires full success. Waiting, recovery and holding actions count; batching does not reduce the action count.

All executed 0.05-second control actions in the effective episode count, including stationary holds. Batches and callbacks are not the counting unit.

Limits stay at 10000 actions (500 simulation seconds), 1200 policy wall seconds (bounded by the active deadline), 60 seconds initialization, 10 seconds per callback, at most 20 actions per batch. Rollover beyond 75 degrees or falling into the gap terminates physics. Policy exception, malformed output, protocol fault, callback/init timeout, policy lifetime timeout or wall/resource exhaustion ends at the last complete state and scores that state, including success and efficiency. Infrastructure failure is reported separately. Only the latest returned camera sample is rendered.

This shared-interface revision uses three dev and three new hidden cases. Every final case starts fresh; the score is the equal-weight mean of the three hidden cases, and the three dev cases are for development self-tests only and are not scored. Historical V3 campaign scores remain under their original rules.

Shared-interface revision: runtime visibility and development permissions follow INTERFACE.md and the fixed feedback.json configuration. Numerical scoring formulas and parameters are maintainer-only. Rewind is optional in development and always forbidden in final evaluation.

Numerical scoring formulas, checkpoint weights, efficiency reference scales and numerical scores are not disclosed. When task_progress is enabled, feedback exposes checkpoint states only, without weighted progress or score changes.
