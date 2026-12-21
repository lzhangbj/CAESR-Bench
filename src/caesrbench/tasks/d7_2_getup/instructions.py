"""Agent-facing instructions: goals and physical rules, never score constants."""
PUBLIC_GOAL = 'Get up from the fixed prone posture on flat ground and stand independently on both feet, with the whole body including all fingers still for two simulated seconds.'
AGENT_INSTRUCTIONS = PUBLIC_GOAL + '''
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
Full success automatically ends the episode and truncates the batch. No submit
or finish is needed for success; finish remains an optional early-stop command.
No reset, rewind, second world, policy submission or final replay is available.
Ordinary falls are recoverable using actions. Numerical/infrastructure faults
invalidate the run, not a normal task zero. Use one action writer; reconnect by
observing. Save program state in /work; background processes do not persist.
Use head RGB plus the declared instruments; no third-person view or pose truth.
Save the RGB array as PNG and use inspect_image(mode="native") to see pixels;
saving a file alone does not show it to you. Frames retain acquisition ticks.
feedback.json declares trusted switches. Milestone definitions are always
available; earned milestone feedback is optional, not implied by this document.
Missing feedback means unavailable, not false. Success visibility never changes
automatic stopping. No numerical scoring is returned even with progress enabled.
Thinking, coding, observations, rendering and transport share the fixed active
wall budget in budget.json. Only actions advance simulation; observe/get_time
never do. Reminders arrive every 20 minutes and at 10 minutes remaining, without
extending time. Continue physical work and the required hold, not artifact
preparation. When ended, stop issuing actions. No controller submission required.
'''
FINALIZATION_GUIDANCE = 'Complete the live get-up milestones and full-body two-second hold using as few cumulative actions as practical. Success stops automatically; no controller submission or explicit finish is required. Use get_time() for actual remaining wall time.'
