# D8.2 v5 scoring and execution rules

Completing checkpoints earns partial credit. Aim to complete the entire task within the available time using as few control actions as possible. Additional efficiency reward requires full success. Waiting, recovery and holding actions count; batching does not reduce the action count.

Milestones are historical on the effective branch. Full success requires all milestones earned, branch eligibility, and the current complete stability window. Each action is 0.05 s.

## Lift

All these conditions accumulate at 0.001 s physics substeps for 0.5 s: both sides have hand/wrist contact with the box; entire box bottom is >0.665 m (>15 mm above the low platform); box has no contact with any fixed fixture; box centre satisfies 0.1<x<0.8 m and |y|<0.4 m; box linear speed norm <0.3 m/s. Contact need not share weight equally. The carry region uses world coordinates.

Unqualified intervals pause accumulation, without clearing accumulated lift time. No upper-shelf height or box tilt is required for this stage. An ineligible branch cannot earn new milestones.

## Place

After lift is earned, all six conditions must hold for 21 consecutive control-boundary samples spanning 1 s. Hands may still touch.

| Feedback condition | Exact rule |
|---|---|
| inside_target | Whole box world-axis-aligned bounds: xmin≥0.418, xmax≤0.758, ymin≥-0.358, ymax≤0.358 m |
| box_height_ok | Absolute difference between box bottom and 1.000 m shelf top <0.003 m |
| box_level | Box local up-axis tilt from world up ≤0.15 rad |
| shelf_support_ok | Actual deck contact with upward support ≥80% of box weight (31.392 N); incidental lip/edge contacts alone do not disqualify |
| box_linear_speed_ok | Free-joint linear velocity vector norm <0.02 m/s |
| box_angular_speed_ok | Free-joint angular velocity vector norm <0.1 rad/s |

## Release and stabilize; also final current success

Maintain all placement conditions plus these for 21 consecutive control-boundary samples (20 intervals = 1 s):

| Feedback condition | Exact rule |
|---|---|
| hands_clear | No hand/wrist contact; minimum distance between box and every hand/wrist collision geometry ≥0.015 m |
| robot_upright | Pelvis local up-axis tilt from world up ≤0.12 rad |
| robot_linear_speed_ok | Floating-base linear velocity norm <0.03 m/s |
| robot_angular_speed_ok | Floating-base angular velocity norm <0.15 rad/s |

Placement and release windows may overlap; they may finish on the same action boundary. Any failing condition resets the corresponding unfinished/current window. Checks are at adjacent 50 ms boundaries, not a claim of continuous qualification at all intervening 1 ms substeps. Norms are not per-coordinate limits. The final stance need not equal the initial posture. Hands-clear does not mean all body parts have zero box contact; the deck-support rule still applies.

Earned stages are never removed by ordinary later mistakes. If all three were earned but the final window is broken, completion credit remains and efficiency is zero. Recovery of a full current window restores success and its efficiency reward. Repeating a stage does not earn additional points. reset clears history; rewind restores history, windows, eligibility and counters at its destination, discarding later credit.

## Eligibility, stopping and invalid runs

- Each foot independently: horizontal site displacement >0.03 m from its initial reference OR upward displacement >0.03 m continuously for ≥0.1 s makes this branch ineligible for final success and further milestones. Already earned points remain; actions may continue. Timers are per-foot and checked at 1 ms substeps. Returning the foot does not remove this event; rewind before it or reset does.
- Pelvis height <0.45 m at a physics substep records a fall, makes the branch ineligible and stops after the current complete 50 ms action. Already earned points remain; rewind/reset is available during development.
- Short loss of grip, fixture contact, box drops and transient unstable placement are ordinary recoverable conditions unless another declared stop/invalid condition applies.
- Illegal requests: structured rejection, no action from that batch executes; correct and retry. Duplicate request IDs return their cached receipt, never execute twice.
- Numerical warnings/nonfinite integration or simulator failure: infrastructure-invalid, score=null; stop, restore the last complete action, discard the incomplete action. Recover by rewind/reset. Rendering failure retains already completed actions and also returns an invalid receipt; a retry cannot repeat them.
- Normal sequence exhaustion evaluates the actual last state, adds no hold and does not use peak historical score. Success does not stop execution. A physical fall may end the sequence early.
- Final sequence limit is 6000 actions; oversized files are rejected before simulation. Final replay service limit is 1200 wall-clock seconds; infrastructure failure/timeout is not ordinary task zero. If the session ends without an accepted submission, the content of /work/submission at that moment is submitted automatically once, as is; if that is not accepted, the run is unsubmitted, with no final score.


Runtime feedback follows INTERFACE.md; formulas here describe internal evaluation. Development rewind requires permission.

Numerical scoring formulas, checkpoint weights, efficiency reference scales and numerical scores are not disclosed. When task_progress is enabled, feedback exposes checkpoint states only, without weighted progress or score changes.
