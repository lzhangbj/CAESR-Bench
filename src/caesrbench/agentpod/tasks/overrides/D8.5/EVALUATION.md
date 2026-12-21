# D8.5 v4 evaluation

Completing checkpoints earns partial credit. Aim to complete the entire task within the available time using as few control actions as possible. Additional efficiency reward requires full success. Waiting, recovery and holding actions count; batching does not reduce the action count.

Full success requires all six conditions and no safety failure. Complete 50 ms actions, including final holds, count. Final file limit: 16000 actions; replay service wall limit: 1200 s. Service timeout is infrastructure-invalid.

- Open door 1 to absolute hinge angle ≥30 degrees: historical checkpoint credit. The event is sampled each 1 ms physics substep without an extra dwell requirement, and committed only at a valid action boundary.
- Pass door 1 forward through its actual opening: historical checkpoint credit.
- After door 1, pass door 2 forward through its actual opening: historical checkpoint credit.
- After door 2, park full chassis in goal and both doors closed and latched for the final second: current checkpoint credit.
- After door 2, park in goal with both arms in travel posture for the final second: current checkpoint credit.
- After door 2, park in goal and stop for the final second: current checkpoint credit.

The chassis is a rotated rectangle of half extents .36/.30 m. Door planes x=0/1.35 m, wall slab ±.05 m, actual opening y∈[−.5,.5]. Forward passage starts with the entire chassis upstream and finishes with it entirely downstream; the swept crossing must stay inside the doorway. Wrong-side approach or crossing a wall does not count. Events count once; physical retreat does not erase them, rewind before the event does. No current-action event is committed until the whole action completes without a safety tilt; earlier complete-action events survive later failure.

The doorway condition applies to the whole chassis, not only to the part inside the wall: from the first instant any part of the chassis x-extent [x−ex, x+ex] overlaps a wall slab until the entire chassis is downstream of it, the whole chassis y-extent [y−ey, y+ey] (ex and ey as defined below) must lie within the opening y∈[−.5,.5], including the part of the chassis that is still outside the slab. Align the chassis before entering: correcting a lateral offset or yaw while entering can void that crossing. A voided crossing can be attempted again only after the entire chassis is upstream of the slab once more.

The goal is x∈[2.7,3.7], y∈[−1,1] m, entire rotated chassis inclusive; arms use a separate posture condition. The last three checks independently use the same final second: 21 consecutive 20 Hz boundary samples, 20 intervals. No automatic hold and initial stowing/parking does not earn them.

Both doors closed means each absolute hinge angle <1 degree AND its latch locked. Door 2 unlocks with bar >15 mm and absolute door 1 angle <1 degree. Strike zone <0.5 degree; door 1 lever >25 degrees retracts its latch. This does not enforce strict mutual exclusion after unlocking.

Both arms must match travel_arm_rad in scene.json within <.05 rad per joint. No independent gripper-opening requirement. Stopped: base linear speed norm <.02 m/s, angular speed norm <.02 rad/s, each arm joint rate absolute value <.1 rad/s, torso lift speed <.02 m/s (linear speed, not angular speed). Head, fingers and wheel joint rates are not independent vetoes; actual base motion still matters.

Tilt ≥45 degrees is latched at every physics substep. If physics remains valid, finish the current 50 ms action and stop subsequent actions. Discard all new events from that action, clear final three conditions and efficiency; retain earlier earned history. Recovery within the action does not clear failure. Development reset/permitted rewind can recover; final replay cannot. Ordinary contact or lost end conditions permits continued actions and later restabilization; success never automatically stops a batch.

Nonfinite states, integration reset/warning failures and infrastructure errors are invalid runs, not task zeros. Incomplete numerical actions do not count or grant credit. No accepted submission (explicit, or the automatic one when the session ends) yields a separate no-score status. Runtime failure details follow the common visibility boundary, never adding measured force/pose/angle or private event time.


Execution outcomes are distinct from task success. Exhausting a valid action file yields `sequence_complete`, even if its final task score is zero. Success does not truncate the file. Safety tilt stops after the complete action and preserves only earlier historical points. Invalid input rejects the entire batch/file before execution; it does not run a valid prefix. `end_episode` voluntarily stops the development branch without adding actions or submitting. A missing valid explicit submission is no-score. Development deadline and replay-service timeout are separate wall-clock limits, not physical failures.

All geometric comparisons above use the stated strict or inclusive operators on SI double-precision values, with no extra hidden tolerance. The crossing clearance is strict at x±0.05 m and inclusive at y=±0.5 m; the goal edges are inclusive. The chassis reference point is the base frame origin. For yaw ψ its planar half extents are ex=0.36|cos ψ|+0.30|sin ψ| and ey=0.36|sin ψ|+0.30|cos ψ|. Base linear speed is the free-root world-frame velocity norm; angular speed is its rotation-rate norm (invariant under coordinate rotation). Arm rates are joint encoder rates.

Numerical scoring formulas, checkpoint weights, efficiency reference scales and numerical scores are not disclosed. When task_progress is enabled, feedback exposes checkpoint states only, without weighted progress or score changes.
