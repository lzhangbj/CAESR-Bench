Recover T1, T2 and T3 into their matching visible docks. The entire base of each device must lie inside the inner edge of the dock line without touching it. Release the devices and keep all three stable together for 2 simulated seconds.
The base is the complete rectangular lower case: T1 0.6x0.6 m, T2 0.5x2.4 m,
T3 1.2x1.4 m, in device-local axes. Suspended handles do not count toward
containment but still collide. Touching or crossing any boundary fails arrival;
a conservative 1e-9 m numerical equality band is treated as touching. There is
no required centering, yaw, robot parking location or robot stopping condition.
One agent controls both Fetch robots. Coordinated pushing/pulling may help with
heavy equipment, but using both robots is not a scoring condition.
Each currently arrived device earns checkpoint credit. Leaving or touching the line removes that credit; reentry restores it.

There is no credit for an incompletely placed device, no historical latch and
no additional penalty. Arrival points do not require release or rest.
Full success requires all three arrivals, every robot-target contact force
norm <=1 N, each device's planar speed <0.02 m/s and absolute yaw speed
<0.03 rad/s continuously for 2 s. Any interruption resets the common hold.
Conditions are checked at every 0.0005 s substep using the current state; the
first qualifying sample starts the timer. Observe/get_time add no hold time.
Robot motion is allowed unless it disturbs the devices or release condition.
Success automatically ends the run at the first complete 0.05 s action boundary
where the hold is valid, truncating remaining batch actions. Both robots advance in one action. Waiting, recovery and holding count.

Pursue full success with fewer actions. Ordinary collisions and lost grasps
are recoverable physical events; they carry no separate scoring penalty.
Use observe(), step(action), execute(actions), get_time(). Supply all 26 controls
on each action. Batches contain at most 500 actions, are validated in full
before execution and return only the last actual observation, requested_actions,
executed_actions and cumulative control_ticks. Invalid members identify their
zero-based action_index. Repeated request IDs must not repeat physical actions.
Use one action writer. Reconnect by observing the same episode. No reset, rewind,
second episode or policy submission is available. Client.finish() remains an
optional early stop; it is not required for success. `caesrbench-finish` ends the session, and if the episode is still running it is ended and scored as it stands;
when the episode ends first (success or `finish()`), the session ends automatically. There is no submission file and `caesrbench-submit` is not used in this task. Started actions complete
atomically: a valid successful boundary wins over wall expiry noticed after that
action; numerical/partial-action faults invalidate the run and always win.
There are four onboard 640x480 RGB cameras at 5 Hz, encoders and local contact
readings at 20 Hz. No depth, map, external poses or external-object identity
sensor is supplied. Wheels can slip; integrated encoder odometry is not truth.
RGB timestamps refer to acquisition, so frames can predate current encoders.
include_images=False avoids rendering/transferring arrays; it does not change
sampling or physics. A later observe() can retrieve the last sampled frame,
including after success/deadline, without allowing further actions.
Save RGB arrays as PNG and open them with your own image-viewing tool to inspect them.
Own-robot mesh vertices and faces are included in robot_model.json, in geom-local
coordinates; use the declared transforms. No private world model is supplied.
feedback.json fixes trusted visibility. Defaults: task_success=true,
task_progress=false, task_failure_details=false. Missing feedback is unavailable,
not false. Progress may expose current arrival states only when
enabled. Numerical scores and their changes are never returned by the live interface.
Task rules stay public regardless of feedback settings.
The single active wall-time deadline is fixed when the session starts (stated in the session
preface and shown by `caesrbench-time`); it covers thinking, code, tools,
transport, simulation and rendering. get_time() reports actual remaining time;
only actions advance physics. One reminder appears about 10 minutes before the deadline; nothing
extends the deadline, and `caesrbench-time` also reports the remaining time. There is no total action/request/token quota. Restarting
your program never resets the world, action count or clock. Simulator or
infrastructure faults invalidate the run rather than count as task failure.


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

Generated current contract (harbor-c3-runtime-v1): control period 0.05 s; at most 500 actions per batch. The active wall-time deadline is fixed when the session starts, stated in the session preface and shown by `caesrbench-time`; nothing extends it. Success automatically ends the live episode; finish is optional early stopping, and no artifact is submitted. Reset is forbidden. Final action cap: none; The action cap is a hard execution limit. Null quota values are qualified by null_semantics: not_applicable or unbounded; never unspecified. Read feedback.json for this run; task_success is a switch and success is the response field. Numerical scores, checkpoint weights and scoring parameters are never exposed on the public runtime channel. Artifact limits: {"action_file_bytes": null, "entries": null, "file_bytes": null, "kind": null, "metadata_bytes": null, "null_semantics": {"action_file_bytes": "not_applicable", "entries": "not_applicable", "file_bytes": "not_applicable", "kind": "not_applicable", "metadata_bytes": "not_applicable", "summary_bytes": "not_applicable", "tree_bytes": "not_applicable"}, "summary_bytes": null, "tree_bytes": null}. SDK/service contract mismatches are rejected before actions. Raw legacy transport requests without identity are retained for trusted integrations; legacy task_success response consumers must migrate to success.

Run timing: the active deadline is fixed when the session starts and nothing extends it. One reminder appears about 10 minutes before the deadline; get_time and `caesrbench-time` report the remaining time and never extend it. Queue, setup, transfer and cleanup use separate controller limits.
