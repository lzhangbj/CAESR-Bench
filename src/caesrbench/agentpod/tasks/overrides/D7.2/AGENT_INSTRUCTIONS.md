Get up from the fixed prone posture on flat ground and stand independently on both feet, with the whole body including all fingers still for two simulated seconds.
Four milestones: body raised; higher posture; independent standing; stable standing.
The first requires pelvis height at least 0.35 H_ref and pelvis/torso tilt at most
60 degrees; the second requires height at least 0.60 H_ref and tilt at most 30
degrees. Both require total vertical ground support at least 0.5 mg for 0.5 s;
hands and knees may support you. Independent standing requires height at least
0.85 H_ref, pelvis/torso tilt at most 15 degrees, each sole load at least 0.10 mg,
total sole load at least 0.80 mg, non-foot clearance at least 5 mm and total
nonsole ground force below 1 N, continuously for 0.5 s. Stable standing requires
all independent-standing conditions for 2 s, root linear speed at most 0.05 m/s,
root angular speed at most 0.10 rad/s, and every joint speed (including all
fingers) at most 0.20 rad/s. H_ref, mass and sensor calibration are in scene.json.
Milestones are retained permanently after their first complete window. Falling
never removes earned milestones, repeating one earns nothing extra, and a
window that has not yet completed restarts when its conditions fail. You need
not stop at each intermediate pose; full stable standing satisfies all milestones.
Pursue full success while minimizing cumulative executed control actions.
Additional efficiency reward requires full success. Recovery, waiting and
holding all count; batching does not reduce the count. No numerical scores,
weights or efficiency reference are disclosed. Read EVALUATION.md for the rules.
Use observe(), step(action), execute(actions), get_time(). One action advances
0.020 s; up to 20 actions per batch, returning only the last actual observation
and executed/requested counts. Whole batches are validated before execution.
Full success automatically ends the episode and truncates the batch. No
finish is needed for success; `Client.finish()` remains an optional early stop that scores the current state.
`caesrbench-finish` ends the session, and if the episode is still running it is ended and scored as it stands; when the episode ends first (success or `finish()`), the session ends automatically.
There is no submission file and `caesrbench-submit` is not used in this task.
No reset, rewind, second world, policy submission or final replay is available.
Ordinary falls are recoverable using actions. Numerical/infrastructure faults
invalidate the run, not a normal task zero. Use one action writer; reconnect by
observing. Save program state in /work; background processes keep running until the session ends.
Use head RGB plus the declared instruments; no third-person view or pose truth.
Save the RGB array as PNG and open it with your own image-viewing tool to see pixels;
saving a file alone does not show it to you. Frames retain acquisition ticks.
feedback.json declares trusted switches. Milestone definitions are always
available; earned milestone feedback is optional, not implied by this document.
Missing feedback means unavailable, not false. Success visibility never changes
automatic stopping. No numerical scoring is returned even with progress enabled.
Thinking, coding, observations, rendering and transport share one active
wall-time deadline, fixed when the session starts (stated in the session preface and shown by `caesrbench-time`); nothing extends it. Only actions advance simulation; observe/get_time
never do. One reminder appears about 10 minutes before the deadline, without
extending time; get_time and `caesrbench-time` report the remaining time. Continue physical work and the required hold, not artifact
preparation. When ended, stop issuing actions. No controller submission required.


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
