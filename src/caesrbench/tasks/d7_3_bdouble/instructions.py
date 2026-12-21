"""Canonical D7.3 public goal and live-episode instructions."""
PUBLIC_GOAL = 'Reverse the B-double into the marked docking bay, align the rear hitch, bring both trailers into the lane and hold all three vehicle bodies still for one simulated second.'
AGENT_INSTRUCTIONS = PUBLIC_GOAL + '''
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
second episode, policy submission or replay is available. finish() (or submit)
is an optional early stop retaining earned credit, not required for success.
After success, finish or deadline, stop actions. Simulator/infrastructure faults
invalidate the run rather than turn it into an ordinary task zero.
Use the three fixed tractor RGB cameras and declared instruments only. Images
are 896x672, sampled every two actions (5 Hz), retaining their acquisition ticks;
an odd-tick observation can contain a frame from the preceding even tick.
Save RGB arrays as PNG and inspect_image(mode="native") to see the pixels;
saving alone does not show the image. No global pose or articulation sensor exists.
feedback.json declares fixed trusted switches. Missing feedback is unavailable,
not false. Default: task_success=true, task_progress=false, task_failure_details=false.
With progress enabled, checkpoint states may be returned;
numerical scores and their changes are never returned by the live interface.
Checkpoint definitions remain public regardless of feedback switches.
The fixed 6000-second active wall budget includes thinking, coding, tools,
transport, rendering and simulation. Only actions advance physics. Observe and
get_time never do and never advance the hold. Reminders at 20,40,60,80 and 90
minutes do not extend the deadline. There is no total action/request quota.
'''
FINALIZATION_GUIDANCE = 'Complete the live docking checkpoints and the final simultaneous one-second rest with as few cumulative actions as practical. Credit is permanent; success ends automatically. finish/submit is only optional early stopping, with no package required. Use get_time() for remaining wall time.'
