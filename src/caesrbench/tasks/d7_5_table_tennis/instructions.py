"""Current outcome-based goal, shared by the public package and live prompt."""
PUBLIC_GOAL = ('Use the fixed-foot G1 to send the whole ball through holes 1, 2, 3 in order, '
               'from the front through the full wall thickness. Choose your own technique.')
AGENT_INSTRUCTIONS = PUBLIC_GOAL + '''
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
remaining batch actions are not executed. No submit call or artifact is required.
finish() or submit is optional early stopping. Stopping never adds flight time.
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
sample. Save RGB as an image and inspect_image(mode="native") to view it.
current_target and the target light remain available as required goal information.
feedback.json fixes this run's visibility: by default task_success=true,
task_progress=false, task_failure_details=false, allow_rewind=false. With progress
enabled, earned hole checkpoints may be returned. Efficiency
points and total score are never directly returned. Missing feedback is unavailable,
not false. The target order can itself reveal progress; it is not a secret.
Misses, dropped balls and ordinary robot/environment contacts neither erase credit
nor end the episode. Nonfinite simulation, simulator warnings, or ball speed above
the validated 30 m/s envelope invalidate the run; they are not ordinary zero scores.
The active wall budget is 6000 seconds unless budget.json explicitly specifies a
probe budget. Thinking, code, tools, transport, rendering and simulation share it.
There is no cumulative action/request quota. get_time() reports remaining time
without advancing physics. Reminders arrive every 20 minutes and at 10 minutes
remaining (coincident reminders are merged); they never extend the deadline.
'''
FINALIZATION_GUIDANCE = (
    'Complete the three ordered full-ball crossings using your chosen technique. '
    'Each hole earns permanent credit; full success adds efficiency reward. '
    'Success stops automatically. finish/submit is optional early stopping, with '
    'no artifact required. Only actions advance ball flight; use get_time() for wall time.')
