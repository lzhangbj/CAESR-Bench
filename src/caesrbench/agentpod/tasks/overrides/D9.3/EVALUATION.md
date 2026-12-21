# D9.3 v4 scoring and stopping

Action count is actual completed actions on the current episode branch (including holding and recovery). Restarting policy does not reset N; rewind restores branch N, never real development time.

- aligned: selected-port axial error magnitude <0.16 m, lateral error norm <0.07 m, full orientation error <7 degrees at stopping.
- captured: aligned, a flange has previously physically contacted selected seat/jaw (contact distance <=0.0005 m), current axial error <0.045 m, lateral <0.04 m, relative linear speed <0.08 m/s and all three selected jaws inward >0.055 m.
- stable_lock: captured, all three selected jaws >0.088 m, relative linear speed <0.025 m/s and relative angular speed <0.015 rad/s throughout the last continuous 2 seconds. Checked at each 0.002 s physics substep; violation restarts the window.

Position uses flange center relative to compliant selected seat; orientation is the full vehicle/station rotation difference, including roll. Linear speeds compare material points; angular speeds compare body rates. Closed jaws in empty space, guide contact and wrong-port capture are not selected-port capture.

Completing checkpoints earns partial credit. Aim to complete the entire task within the available time using as few control actions as possible. Additional efficiency reward requires full success. Waiting, recovery and holding actions count; batching does not reduce the action count.

Full success requires all predicates and no task failure. Current partial credit is not retained historical credit. Initial/no-action termination earns no checkpoint credit.

## Task failure

1. Structural collision: any vehicle/station cross-body contact with signed distance <=0, except vehicle flange/collar/neck mating surfaces against either port's guide/seat/jaw/tunnel surfaces. Contacts internal to station mechanisms are not failures. Ordinary intended mating contact may recover. Contacting a station shell, solar array, truss or marker plate, or contacting with a non-mating spacecraft surface, is failure. This is a task exclusion rule, not an uncalibrated physical damage threshold. Wrong-port mating contact alone is not permanent failure but does not earn selected-port credit.
2. Fuel exhausted without selected-port capture: insufficient propellant for even one jet's shortest 0.010 s pulse. Threshold is `20*0.010/(220*9.80665)` kg (about 0.00009270 kg), with 1e-12 kg tolerance: exhausted iff fuel+tolerance<threshold. One requested multi-jet combination exceeding available fuel does NOT by itself establish exhaustion. Already captured: allow no-thrust evolution and separately powered station jaws; stable lock can still be completed. Exhaustion alone does not invalidate an existing lock. Once exhausted, losing captured status is failure, even if a prior stable window existed.

At action start, fuel below threshold disables all commanded thrust. During a previously affordable action the original finite-pulse fuel accounting applies; a physics substep with an unaffordable simultaneous jet set produces no thrust for that set. Failure is latched at the first violating substep after contact/state update (and fuel availability checked at action start), the current 0.1 s action completes and counts once, then no further action executes. Later recovery within that same action does not erase the failure. Structural collision takes precedence if both rules trigger at the same check. Public feedback gives rule/category, not contact identities or relative pose errors. There is no distance-based failure.

A task failure sets stable-lock credit, success and efficiency to zero. Current aligned/captured credit remains valid if their geometry/history predicates still hold at the completed-action state. No historical score maximum is used. Development may rewind/reset while time remains; final evaluation closes this case. Rewind restores failure flags, selected-port contact history and stable window.

## Other stops

Policy None, max_steps for a development run, user stop, and final 6000-action horizon use the last completed state. They are not task failures. Success never stops execution automatically. Policy invalid actions, crash, initialization/callback/wall timeout stop the run and retain its last completed state's score (initial state if none). Illegal batches are rejected atomically before executing even a valid prefix. Simulator numerical or transport faults mark the run invalid; incomplete physics actions are rolled back and not counted. Report infrastructure errors separately; do not silently remove missing cases from the mean.

Final aggregate is the arithmetic mean of the three hidden case scores, equally weighted, plus per-case records and success rate; the three public cases (dev_1, dev_2, dev_3) are for development self-tests only and are not scored. If the session ends without an accepted submission, the content of /work/submission at that moment is submitted automatically once, as is; if that is not accepted either, there is no valid program and the score is zero. Current engineering checks are not reference solutions or measured model performance. The `family.aggregate` entry of scene.json describes an earlier scoring rule that also counted the public cases; scoring follows this file.

Shared-interface revision: runtime visibility and development permissions follow INTERFACE.md and the fixed feedback.json configuration. Numerical scoring formulas and parameters are maintainer-only. Rewind is optional in development and always forbidden in final evaluation.

Numerical scoring formulas, checkpoint weights, efficiency reference scales and numerical scores are not disclosed. When task_progress is enabled, feedback exposes checkpoint states only, without weighted progress or score changes.
