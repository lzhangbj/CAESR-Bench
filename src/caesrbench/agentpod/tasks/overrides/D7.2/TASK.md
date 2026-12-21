# D7.2 — Get up and stand stably

Development profile: `d72-g1-getup-online-dev-v3`.

Control a Unitree G1 with articulated hands (43 actuated joints), starting from a fixed passively settled prone posture. The scene contains the robot and flat ground only, with no walls or fixed supports. Get up and stand independently on both feet with the whole body, including all fingers, still for two simulated seconds.

There are four milestones: **body raised**, **higher posture**, **independent standing**, and **stable standing**. Their exact physical conditions and continuous windows are in EVALUATION.md and scene.json. Earned milestones are retained permanently: later falls do not remove them, and repeating a milestone earns nothing extra. An unfinished holding window restarts if its conditions fail. You need not pause at each intermediate milestone; full stable standing satisfies all four.

Pursue complete success while minimizing the cumulative number of executed control actions. Additional efficiency reward requires full success. Recovery, waiting and holding actions all count; batching does not reduce the count. Numerical scores, weights and efficiency parameters are not disclosed.

This is one continuing episode without reset, rollback or final replay. You may act step by step, in bounded batches, or through your own program. Full success automatically ends the episode at a complete action boundary and skips the remainder of a batch. No `finish()`, submission file or controller artifact is required for success, and `caesrbench-submit` is not used in this task. When the episode ends first (success or `finish()`), the session ends automatically; `caesrbench-finish` ends the session, and if the episode is still running it is ended and scored as it stands. `finish()` is retained only as an optional early stop; the active wall-time deadline also ends the episode and retains earned milestones. Observe, thinking and ending do not advance physics or provide extra holding time.

Hands, knees and other body parts may support rising. Falls are recoverable through further legal actions. Final standing permits only sole-floor support. Numerical/infrastructure faults invalidate the run; they are not normal task zeros. There is no walking, heading, distance or location requirement. The floor grid and arrows are static visual texture, not targets or progress indicators.

Use head-mounted first-person RGB and the declared joint, IMU and sole/palm instruments. There is no depth, third-person camera, global pose or balance/get-up policy. Configured task feedback follows feedback.json; milestone definitions are always available, but earned milestone states are optional. No numerical scoring is returned even if progress feedback is enabled.

Read INTERFACE.md, EVALUATION.md, AGENT_INSTRUCTIONS.md, scene.json, robot_model.json, camera_calibration.json and budget.json. MuJoCo 3.3.2 and G1 meshes rendered with Blender 4.5.3 LTS are used. Ground contact uses mesh convex hulls; self-collision uses simplified source geometry. This is rigid-body simulation, not hardware certification.
