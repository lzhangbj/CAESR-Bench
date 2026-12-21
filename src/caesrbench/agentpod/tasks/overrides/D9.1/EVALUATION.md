# D9.1 v3 evaluation

Profile `d91-inhand-policy`.

- p1 / flip: legally hand-supported, bright blue outward face normal within 10° of world +Z. Arrow direction does not matter for p1.
- p2 / turn: legally hand-supported and full SO(3) rotation error from world identity ≤10°. This also requires the blue face upward. Error is acos((trace(R_goalᵀR_object)−1)/2), not a yaw-only comparison.
- p3 / stable: every physics substep in the final continuous 2 s satisfies legal support and full orientation error ≤10°, linear speed ≤0.01 m/s, angular speed ≤0.15 rad/s. Initial settling earns no stability credit. No free holding time after a policy stops.

Completing checkpoints earns partial credit. Aim to complete the entire task within the available time using as few control actions as possible. Additional efficiency reward requires full success. Waiting, recovery and holding actions count; batching does not reduce the action count.

Full success requires all three predicates. There is no historical best or compulsory phase order.

Legal support means object contact with an explicitly enumerated hand body, no external contact, and object center inside the palm-frame envelope: x∈(−0.005,0.18), y∈(−0.17,0.17), z∈(−0.12,0.19), metres. Any object contact of distance ≤0 with a non-hand body permanently invalidates this branch and makes all credit zero. This includes the stand, tray and floor. Physics continues. Envelope exit alone and brief free flight are recoverable but interrupt support/stability. Rewind restores the previous validity and stable-window history. The decorative installation mount is not permitted support; the underlying stand collision remains unchanged.

Only actual completed control actions count. observe/get_time/status do not advance physics. Restarting a policy does not reset N. Rewind restores N and historical predicates on the selected branch; deleted future actions remain audit-only.

Stopping: None, 8000 final actions, requested development stop, deadline or policy fault. Success itself does not stop execution. Invalid policy output, crash or callback timeout preserves the score at the last completed action and reports a separate stop/fault reason. Simulator/numerical/transport failures are invalid runs, not policy zeroes; rerun the same frozen program/configuration. No incomplete action is scored.

Final aggregate is the arithmetic mean of the three hidden cases, equally weighted, with success rates and per-case results also reported; the three public cases (dev_1, dev_2, dev_3) are for development self-tests only and are not scored. Same frozen package and fresh process/writable memory for each case; all case names/groups/order/seed labels are withheld. Public mechanics and the target are still provided. Init timeout 60 s, callback timeout 10 s. Development runs share the fixed development deadline; final execution additionally uses a 1200 s per-case infrastructure deadline. This is separate from the 8000-action limit. Infrastructure validity and reference/agent qualification remain pending where explicitly marked in the implementation report. The `family.aggregate` entry of scene.json describes an earlier scoring rule that also counted the public cases; scoring follows this file.

Shared-interface revision: runtime visibility and development permissions follow INTERFACE.md and the fixed feedback.json configuration. Numerical scoring formulas and parameters are maintainer-only. Rewind is optional in development and always forbidden in final evaluation.

Numerical scoring formulas, checkpoint weights, efficiency reference scales and numerical scores are not disclosed. When task_progress is enabled, feedback exposes checkpoint states only, without weighted progress or score changes.
