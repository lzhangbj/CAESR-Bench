# D8.4 v4 interface

Read interface.json for exact action columns, ranges, units, rates and sensor cadence; robot_model.json and camera_calibration.json declare geometry and coordinate systems. Commands have finite response; holding a target does not freeze physics. Sensor samples retain actual tick/time.

## Controls and sensor timing

Every action contains all five absolute targets, in this fixed column order: slew_rad, luff_rad, hoist_length_m, hook_yaw_rad, gate_m. Their limits are respectively [-0.95,0.95], [0.2,1.25], [0.5,6.0], [-3.3,3.3], [0,0.44]; rates are 0.10 rad/s, 0.08 rad/s, 0.28 m/s, 0.50 rad/s, 0.30 m/s. One action advances 0.04 s; physics uses 0.0002 s substeps. Observe, thinking and terminal waiting do not advance physics.

World Z points up. Slew rotates about base +Z; luff about boom −Y; hook_yaw is relative to the suspended carrier's +Z, not world yaw. The gate is a transverse sliding keeper along hook-local +Y. Hoist length is paid-out rest length per line. Holding targets lets the controller and dynamics continue responding.

Interactive actions are complete dictionaries with one-element arrays for each field. Exported rows contain five flat numbers in the order above. joint_targets has only four entries: slew, luff, hook_yaw, gate; insert hoist_length_m separately. Using the current targets is format-valid, not a guarantee of safe motion.

operator_rgb and hook_rgb are RGB-only 640×400 equipment-mounted cameras, sampled every 10 actions (5 Hz). Images carry their own tick/time_s and fresh flag; they can be 9 actions / 0.18 s older than the current instruments. Repeated observe at the same physics time does not capture a newer state. include_images=False is supported and omits arrays; it does not advance time or change sampling. Read images separately from compact text; do not print pixel arrays. Instruments are current joint positions/velocities/targets, hoist length and the two upper-line tensions. No depth, external object pose or contact list is returned.

## Public feedback and execution

Read feedback.json for this run's four independent switches. Declared sensors, basic action counts/time, can_continue and interface/infrastructure errors are always available. Overall success is optional (task_success, default true). Checkpoint states are optional (task_progress, default false). Categorical failure explanations are optional (task_failure_details, default false). All numerical scores and their deltas are never directly returned. Missing optional feedback is unavailable, not false or zero. Failure explanations add no measured distances, forces, poses, excesses or private substep timestamps. All rules in EVALUATION remain public.

Use observe(), step(action), execute(actions), reset(), get_time(), export_actions(), end_episode(). execute accepts 1–20 actions and validates the entire batch before executing any action and returns only its final executed observation, requested_actions, executed_actions and episode_actions. Success does not stop execution. end_episode stops the current branch without advancing, holding or submitting. observe/export remain available; reset or permitted rewind is required before further actions.

rewind(n) is available only when allow_rewind=true; the trusted server rejects it otherwise. It restores physics, controllers, sensor sampling history, scoring events/windows and the effective action branch. It does not restore program memory/files or refund wall time. Reset restores the unique initial scene. Both are prohibited in final replay. Export includes only current effective actions, excluding reset/rewind and discarded branches.

Illegal batches execute zero actions. Requests use session/request/episode/expected_tick identifiers; retries with the same request ID never repeat execution. A transport timeout does not prove that no action ran: recover the pending request through the SDK before issuing another action. Interface errors may be corrected. D8.4 has no task-specific irreversible stop; ordinary contact or a drop does not by itself invalidate a run. Incomplete numerical actions do not count; infrastructure-invalid runs receive no task score. Completed actions survive later rendering errors.

Development uses only the wall-clock deadline fixed when the session starts (stated in the session preface and shown by `caesrbench-time`; nothing extends it); no cumulative tick/trial/request quota. One reminder appears about 10 minutes before the deadline. get_time and `caesrbench-time` report the active budget. Use the last ten minutes to prepare and explicitly submit. If the session ends without an accepted submission, the content of /work/submission at that moment is submitted automatically once, as is; there is no added hold.

## Fixed data submission

Write /work/submission/submission.json with schema_version="c3-plan-v2", the profile in task.json, and actions="actions.json". The actions JSON contains control_dt_s, columns (exactly client.spec.action_columns) and actions (flat numeric rows). Export supplies the selected branch. summary.md is optional (64 KiB); metadata is limited to 64 KiB. `python3 /public/public_check.py` checks the format of /work/submission only (it is neither acceptance nor a score). `caesrbench-submit` validates the exact bytes and hashes, accepts only before the deadline, and answers ACCEPTED or REJECTED with the reason; the session continues after either answer, you may improve and submit again, and the last accepted submission is the one evaluated. `caesrbench-finish` ends the session (when it may be used is stated in the Finishing paragraph at the top of these instructions). Rejection permits correction. The SDK does not supply client.submit(). Final evaluation uses a fresh simulator and executes only frozen data, no program callbacks, reset, rewind, automatic braking or extra hold. No run_policy API exists.

Action JSON limit 16 MiB. Final action count and replay service wall limit are in budget.json.

## Recovery and completion details

A new Client must observe before sending motion. Use one action writer; local calculations may run in parallel. SDKError carries a failed request receipt; ok/error distinguish success from protocol or infrastructure failure. invalid_action executes no part of the batch, and stale_tick means the expected branch state no longer matches. A recovered_request receipt refers to an earlier unresolved request: inspect it and the current observation before sending a different action. Do not blindly resend commands or delete pending-request state after a timeout.

reset() starts the single initial scene (no case argument). get_time() reads the wall-clock budget. export_actions() exports only the current branch; there is no historical-episode selector. end_episode() is a branch stop, not submission; observe/export remain available. A valid reset or permitted rewind is required to resume actions. Rewind n counts complete actions to undo; n=0 may recover a latched infrastructure error only after the simulator successfully restores its last complete checkpoint. Recovery itself can fail and does not promise restoration of external services.

Normal final exhaustion is sequence_complete and is independent of task success. No accepted submission (explicit, or the automatic one when the session ends) is a separate no-score status. File/action-limit rejection is correctable before the development deadline; the final service timeout is an invalid/no-score result, not a partial task score. Numerical faults roll back the incomplete action to the last complete checkpoint. Rendering/transport faults after complete actions preserve those actions and their request identity. An accepted submission records its exact bytes; later development changes do not affect it unless a later submission is accepted, and the last accepted one is evaluated.

Actual run feedback configuration: `{"task_success": true, "task_progress": false, "task_failure_details": false, "allow_rewind": true}`.
