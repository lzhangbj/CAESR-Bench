# D9.2 — G1 load passage, version 4

Develop one reusable vision-and-proprioception policy to carry an initially held 2 kg box through a doorway and an L-shaped corridor. Finish with the entire robot and box inside the green, white-outlined goal, still holding the box. No final heading, stationary posture or dwell time is required. Arrival does not stop simulation: return `None` when ready to finish. This implementation candidate has not yet been qualified with six-case reference solutions or model agents.

The robot is a 34.394 kg Unitree G1 with hands and 43 actuated joints. A pinned recurrent walking controller drives the 12 leg joints from your commanded body velocity. You control the remaining 31 joint position targets (waist, arms and fingers). The physical box is 0.25 × 0.55 × 0.20 m; there is no weld, external grasp assistance or pose teleport. The initial state restores the ready-v1 gait, servo and recurrent-controller state. Use `upper_command_rad` as the initial holding command; measured joint positions are not the same as servo targets. Zero commanded velocity may still step in place and cannot remove momentum instantaneously.

You receive four RGB cameras (head_left, head_right, wrist_left, wrist_right), joint and inertial readings, own-body velocity estimates, local foot/hand contact forces, wrist wrench and actuator readings. Head cameras are fixed to the torso: no independently actuated neck. Waist/body motion changes their view and can disturb grasp. Read the supplied own robot model, mesh assets, camera calibration and sensor guidance. No environment map, external pose, object contact identity or layout parameters are supplied through observations. Both coding agent and policy receive only the task feedback enabled in feedback.json.

## Family

There are three selectable development cases `dev_1`–`dev_3` and three hidden cases. The development cases are for self-tests only and are not scored; final evaluation runs your frozen program on the three hidden cases, equally weighted (arithmetic mean), in fresh processes and workspaces; case identity/group is withheld. The following parameters may combine independently; all other physics and initial grasp parameters stay fixed:

| Parameter | Range and definition |
|---|---|
| Door clear width W | 0.78–0.90 m |
| Door-to-turn distance D | 1.15–1.55 m, from the rear edge of the 0.20 m-thick door to the intersection of corridor centerlines |
| Turn direction | Left or right, 90 degrees |
| Second straight length L | 2.60–3.10 m, measured from the end of the turn connection at signed y=0.60 m |

For the geometric definition only: the fixed centerline intersection is (2.5,0); door center x=2.40-D, rear plane x=door_x+0.10. Second-leg end is at signed y=L+0.60; goal center (2.5, turn_sign*(L+0.05)); goal size 1.0 m across × 0.9 m along, far edge 0.10 m before the end. Moving the door also changes initial-to-door distance. These relationships define the family, not the selected case. Infer the selected layout from cameras.

Red stripe centerlines mark the nominal allowed polygon; white outline centerlines mark the exact goal. Paint has no collision. Wall occlusion is possible. Floor continuing outside the red end line is not allowed passage. The second straight is at least 2.60 m to leave observation room after turning; this does not guarantee the goal is visible from every pose. There are no route arrows.

## Five failures that immediately stop execution

1. `fallen`: base height below 0.45 m, tilt above 1 rad, or non-foot ground normal contact force above 10 N continuously for 0.10 s.
2. `load_dropped`: box center height below 0.45 m, or box-ground normal contact force above 1 N.
3. `released_load`: summed hand-box normal contact force below 1 N continuously for 0.10 s.
4. `environment_support`: upward environment support exceeds 10% robot weight or 20% box weight for an accumulated 0.50 s in a rolling 1 s window. Normal foot-ground support is excluded.
5. `outside_passage`: actual robot or box collision geometry extends more than 0.02 m outside the allowed passage polygon.

Ordinary wall contact does not itself terminate. A wall encounter can still trigger one of these five conditions, such as excessive upward support or a fall. Feedback always gives actual action count and time; specific failure explanations require task_failure_details, and checkpoint credit requires task_progress. Efficiency and total score are never exposed. A healthy live policy receives an `on_terminal` notification before closing; it cannot execute another action. A crashed/timed-out policy cannot be guaranteed delivery, and delivery status is recorded.

On failure, previously earned door/corner points survive; arrival and efficiency are zero. Final test cases close permanently: no reset, rewind or restart recovery. During development the episode stops advancing but you can rewind to before failure or reset. Rewind restores physics, recurrent controller, servos, branch history and scores, discarding later branch credit.

Development has only the wall-clock deadline fixed when the session starts (stated in the session preface and shown by `caesrbench-time`; nothing extends it), with no action/trial/reset quotas. `get_time` and `caesrbench-time` report time; one reminder appears about 10 minutes before the deadline. Each final case allows 10000 actions (at most 200 s simulated time). Initialization is limited to 60 s, each callback to 10 s and each policy process lifetime to 1200 s, also bounded by the active session deadline. `caesrbench-submit` validates the exact bytes and answers ACCEPTED or REJECTED with the reason; the session continues after either answer, you may improve and submit again, and the last accepted submission is the one evaluated. `caesrbench-finish` ends the session (when it may be used is stated in the Finishing paragraph at the top of these instructions). If the session ends without an accepted submission, the content of /work/submission at that moment is submitted automatically once, as is. Build the files described in INTERFACE.md.

Shared-interface revision: runtime visibility and development permissions follow INTERFACE.md and the fixed feedback.json configuration. Numerical scoring formulas and parameters are maintainer-only. Rewind is optional in development and always forbidden in final evaluation.
