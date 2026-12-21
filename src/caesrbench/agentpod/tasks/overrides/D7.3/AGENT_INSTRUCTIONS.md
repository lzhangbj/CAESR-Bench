Reverse the B-double into the marked docking bay, align the rear hitch, bring both trailers into the lane and hold all three vehicle bodies still for one simulated second.
Earn five permanent checkpoints, in any order, once each:
C1: at least 50% of the rear trailer's projected envelope area in
bay x=[-1.4,12], y=[-1.75,1.75] m. C2: its entire envelope in that bay.
C3: rear hitch at (10.4,0) within (0.30,0.20) m and rear yaw within 2 degrees
of +x, independently of containment. C4: both trailer envelopes inside
lane x=[-1.4,21.5], y=[-2,2] m, independently of C2. White bay lines and yellow
lane lines mark different regions. Boundary equality counts as inside.
C1-C4 require only one complete action boundary, with no intermediate hold.
You may earn several together; leaving afterwards does not remove credit.
C5: current C2, C3 and C4 simultaneously true, all three bodies' linear
speeds <=0.03 m/s and angular speeds <=0.01 rad/s, no body tilted over 60 degrees,
continuously for 1 s (11 distinct 0.1 s action boundaries). An interrupted
unfinished hold restarts; historical milestones cannot replace current docking.
Alignment tolerance alone does not guarantee containment at all combinations.
Final success automatically ends the episode and stops the remaining batch.
Completing checkpoints earns partial credit. Aim to complete the entire task within the available time using as few control actions as possible. Additional efficiency reward requires full success. Waiting, recovery and holding actions count; batching does not reduce the action count.


Collisions, crossing apron lines and rollover carry no penalty,
never clear credit and do not end the episode; physical collisions still apply.
Use observe(), step(action), execute(actions), get_time(). One action advances
0.1 s with 0.002 s physics substeps. Batches have at most 20 actions, are fully
validated before execution, and return only the final actual observation plus
requested/executed action counts and cumulative control_ticks. Invalid members
identify their zero-based action_index and execute nothing. Use one action writer.
Reconnect by observing; request retries must not repeat actions. No reset, rewind,
second episode, policy submission or replay is available. finish()
is an optional early stop retaining earned credit, not required for success; `caesrbench-finish` ends the session, and if the episode is still running it is ended and scored as it stands.
When the episode ends first (success or `finish()`), the session ends automatically. There is no submission file and `caesrbench-submit` is not used in this task.
After success, finish or deadline, stop actions. Simulator/infrastructure faults
invalidate the run rather than turn it into an ordinary task zero.
Use the three fixed tractor RGB cameras and declared instruments only. Images
are 896x672, sampled every two actions (5 Hz), retaining their acquisition ticks;
an odd-tick observation can contain a frame from the preceding even tick.
Save RGB arrays as PNG and open them with your own image-viewing tool to see the pixels;
saving alone does not show the image. No global pose or articulation sensor exists.
feedback.json declares fixed trusted switches. Missing feedback is unavailable,
not false. Default: task_success=true, task_progress=false, task_failure_details=false.
With progress enabled, checkpoint states may be returned;
numerical scores and their changes are never returned by the live interface.
Checkpoint definitions remain public regardless of feedback switches.
The active wall-time deadline is fixed when the session starts (stated in the session preface and shown by `caesrbench-time`); nothing extends it. The active wall time includes thinking, coding, tools,
transport, rendering and simulation. Only actions advance physics. Observe and
get_time never do and never advance the hold. One reminder appears about 10
minutes before the deadline; get_time and `caesrbench-time` report the remaining time, and nothing extends the deadline. There is no total action/request quota.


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

Generated current contract (harbor-c3-runtime-v1): control period 0.1 s; at most 20 actions per batch. The active wall-time deadline is fixed when the session starts, stated in the session preface and shown by `caesrbench-time`; nothing extends it. Success automatically ends the live episode; finish is optional early stopping, and no artifact is submitted. Reset is forbidden. Final action cap: none; The action cap is a hard execution limit. Null quota values are qualified by null_semantics: not_applicable or unbounded; never unspecified. Read feedback.json for this run; task_success is a switch and success is the response field. Numerical scores, checkpoint weights and scoring parameters are never exposed on the public runtime channel. Artifact limits: {"action_file_bytes": null, "entries": null, "file_bytes": null, "kind": null, "metadata_bytes": null, "null_semantics": {"action_file_bytes": "not_applicable", "entries": "not_applicable", "file_bytes": "not_applicable", "kind": "not_applicable", "metadata_bytes": "not_applicable", "summary_bytes": "not_applicable", "tree_bytes": "not_applicable"}, "summary_bytes": null, "tree_bytes": null}. SDK/service contract mismatches are rejected before actions. Raw legacy transport requests without identity are retained for trusted integrations; legacy task_success response consumers must migrate to success.

Run timing: the active deadline is fixed when the session starts and nothing extends it. One reminder appears about 10 minutes before the deadline; get_time and `caesrbench-time` report the remaining time and never extend it. Queue, setup, transfer and cleanup use separate controller limits.
