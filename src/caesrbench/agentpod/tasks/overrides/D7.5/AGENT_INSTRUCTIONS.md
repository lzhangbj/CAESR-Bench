Use the fixed-foot G1 to send the whole ball through holes 1, 2, 3 in order, from the front through the full wall thickness. Choose your own technique.
There is no required grasp, lift height, release interval, paddle contact, minimum
impact speed or free-flight sequence. Direct hits, pushes, throws, continuous
paddle contact and environmental rebounds are allowed through the published robot
controls. No automatic grasp, aim, launch or object-pose command is provided.
Each ordered hole earns permanent checkpoint credit once.
Grasping or touching the paddle earns no separate points. A ball generation can
earn only one hole; use refresh_ball() for the next ball. Wrong holes, rear-to-front
passage, partial entry and an edge rebound do not count. The whole 40 mm ball must
clear the actual polygonal aperture, including both edges of the 120 mm thick
wall. Nominal hole diameter is 260 mm. Credit survives misses and refreshes.
Completing checkpoints earns partial credit. Aim to complete the entire task within the available time using as few control actions as possible. Additional efficiency reward requires full success. Waiting, recovery and holding actions count; batching does not reduce the action count. Every successful refresh also advances one ordinary action that counts.

The third hit ends the episode automatically at the completed action boundary;
remaining batch actions are not executed. No submission file or artifact is required, and `caesrbench-submit` is not used in this task.
Client.finish() is optional early stopping; `caesrbench-finish` ends the session, and if the episode is still running it is ended and scored as it stands;
when the episode ends first (success or `finish()`), the session ends automatically. Stopping never adds flight time.
An action started before the deadline completes atomically; success at that valid
boundary takes precedence over expiry noticed afterwards. A simulator fault
invalidates the run even if a hit occurred within that incomplete action.
Use observe(), step(action), execute(actions), refresh_ball() and get_time().
Batches contain 1-20 actions, are fully validated first, and return only the last
actual observation plus requested/executed action counts and cumulative ticks.
Invalid members identify their zero-based action_index and execute nothing.
Rejected action requests also report zero executed actions and cumulative ticks;
requested_actions=null means the malformed request has no determinable count.
response_expired never repeats work: original_executed_actions reports the prior
execution count. Observe to synchronize before issuing a new action.
There is one irreversible episode, no reset, rewind or second trial world.
Refresh deletes only the old ball and spawns a new one at the public cradle
position, then advances one tick using current servo targets. It retains robot
state at replacement, earned hole credit, cumulative ticks and the wall deadline.
spawn_blocked means the old ball was retained and no tick executed; move the robot
away before retrying. Calls still consume wall time. Reconnect by observing;
request retries must not repeat actions or refreshes.
Read the 20-channel action specification, finite effort limits, target slew rates,
tool frames and moving-camera calibration. Targets are not measured joint angles.
Sensors are head and left-wrist RGB plus the declared own-body instruments only.
Images sample every two actions (25 simulated Hz); their frame.tick may precede
the current encoder tick. Each camera frame includes sampled_proprioception with
its sampled tick/time, joint_position_rad and gripper_opening_m; use those sampled
joint angles with public kinematics/calibration for that image, not current angles.
robot_model.json contains compiled mesh vertices/faces, transforms, collision masks
and fixed fixtures; scene.json.apertures gives actual polygon vertices and wall faces.
Observe does not advance physics or refresh a stale
sample. Save RGB as an image and open it with your own image-viewing tool to view it.
current_target and the target light remain available as required goal information.
feedback.json fixes this run's visibility: by default task_success=true,
task_progress=false, task_failure_details=false, allow_rewind=false. With progress
enabled, earned hole checkpoints may be returned. Efficiency
points and total score are never directly returned. Missing feedback is unavailable,
not false. The target order can itself reveal progress; it is not a secret.
Misses, dropped balls and ordinary robot/environment contacts neither erase credit
nor end the episode. Nonfinite simulation, simulator warnings, or ball speed above
the validated 30 m/s envelope invalidate the run; they are not ordinary zero scores.
The active wall-time deadline is fixed when the session starts (stated in the session preface and shown by `caesrbench-time`); nothing extends it. Thinking, code, tools, transport, rendering and simulation share it.
There is no cumulative action/request quota. get_time() reports remaining time
without advancing physics. One reminder appears about 10 minutes before the deadline; it never
extends the deadline, and `caesrbench-time` also reports the remaining time.


Use the available time and resources to produce the highest-quality result
you can achieve under the public task goals and evaluation criteria. Use only
public evidence, permitted tools and the feedback made available for this run.
Missing numerical accuracy or score feedback does not remove the objective to
improve; judge progress from the permitted observations and diagnostics.

Pursue full task success efficiently in the current irreversible episode.
Use observations to adapt, recover when possible, and avoid unnecessary actions
while completing every required condition and hold. There is no candidate world
to restore or replay. Success automatically ends the episode; stop issuing actions
after termination. If further action is unlikely to help, the declared early-stop
operation remains available. No artifact preparation or submission is required
for success, and no new explanation file is required for early stopping.

Completing checkpoints earns partial credit. Aim to complete the entire task within the available time using as few control actions as possible. Additional efficiency reward requires full success. Waiting, recovery and holding actions count; batching does not reduce the action count.

Generated current contract (harbor-c3-runtime-v1): control period 0.02 s; at most 20 actions per batch. The active wall-time deadline is fixed when the session starts, stated in the session preface and shown by `caesrbench-time`; nothing extends it. Success automatically ends the live episode; finish is optional early stopping, and no artifact is submitted. Reset is forbidden. Final action cap: none; The action cap is a hard execution limit. Null quota values are qualified by null_semantics: not_applicable or unbounded; never unspecified. Read feedback.json for this run; task_success is a switch and success is the response field. Numerical scores, checkpoint weights and scoring parameters are never exposed on the public runtime channel. Artifact limits: {"action_file_bytes": null, "entries": null, "file_bytes": null, "kind": null, "metadata_bytes": null, "null_semantics": {"action_file_bytes": "not_applicable", "entries": "not_applicable", "file_bytes": "not_applicable", "kind": "not_applicable", "metadata_bytes": "not_applicable", "summary_bytes": "not_applicable", "tree_bytes": "not_applicable"}, "summary_bytes": null, "tree_bytes": null}. SDK/service contract mismatches are rejected before actions. Raw legacy transport requests without identity are retained for trusted integrations; legacy task_success response consumers must migrate to success.

Run timing: the active deadline is fixed when the session starts and nothing extends it. One reminder appears about 10 minutes before the deadline; get_time and `caesrbench-time` report the remaining time and never extend it. Queue, setup, transfer and cleanup use separate controller limits.
