# D8.2 v5 interface

Action dimensions, units, rate limits, instrument order and camera calibration are in interface.json, robot_model.json and camera_calibration.json. Commands are finite-effort servo targets, not instantaneous poses. Thinking/observe do not advance physics. Frames retain their actual sample tick/time.

## Public feedback and execution

Read feedback.json for this run's four independent switches. Declared sensors, basic action counts/time, can_continue and interface/infrastructure errors are always available. Overall success is optional (task_success, default true). Checkpoint states are optional (task_progress, default false). Categorical failure explanations are optional (task_failure_details, default false). All numerical scores and their deltas are never directly returned. Missing optional feedback is unavailable, not false or zero. Failure explanations add no measured distances, forces, poses, excesses or private substep timestamps. All rules in EVALUATION remain public.

Use observe(), step(action), execute(actions), reset(), get_time(), export_actions(), end_episode(). execute validates the entire batch before executing any action and returns only its final executed observation, requested_actions, executed_actions and episode_actions. Success does not stop execution. end_episode stops the current branch without advancing, holding or submitting. observe/export remain available; reset or permitted rewind is required before further actions.

rewind(n) is available only when allow_rewind=true; the trusted server rejects it otherwise. It restores physics, controllers, sensor sampling history, scoring events/windows and the effective action branch. It does not restore program memory/files or refund wall time. Reset restores the unique initial scene. Both are prohibited in final replay. Export includes only current effective actions, excluding reset/rewind and discarded branches.

Illegal batches execute zero actions. Requests use session/request/episode/expected_tick identifiers; retries with the same request ID never repeat execution. A transport timeout does not prove that no action ran: recover the pending request through the SDK before issuing another action. Interface errors may be corrected. Physical task stops latch at substeps but finish the current valid action. Incomplete numerical actions do not count; infrastructure-invalid runs receive no task score. Completed actions survive later rendering errors.

Development uses only the wall-clock deadline fixed when the session starts (stated in the session preface and shown by `caesrbench-time`; nothing extends it); no cumulative tick/trial/request quota. One reminder appears about 10 minutes before the deadline. get_time and `caesrbench-time` report the active budget. Use the last ten minutes to prepare and explicitly submit. If the session ends without an accepted submission, the content of /work/submission at that moment is submitted automatically once, as is; there is no added hold.

## Fixed data submission

Write /work/submission/submission.json with schema_version="c3-plan-v2", the profile in task.json, and actions="actions.json". The actions JSON contains control_dt_s, columns (exactly client.spec.action_columns) and actions (flat numeric rows). Export supplies the selected branch. summary.md is optional (64 KiB); metadata is limited to 64 KiB. `python3 /public/public_check.py` checks the format of /work/submission only (it is neither acceptance nor a score). `caesrbench-submit` validates the exact bytes and hashes, accepts only before the deadline, and answers ACCEPTED or REJECTED with the reason; the session continues after either answer, you may improve and submit again, and the last accepted submission is the one evaluated. `caesrbench-finish` ends the session (when it may be used is stated in the Finishing paragraph at the top of these instructions). Rejection permits correction. The SDK does not supply client.submit(). Final evaluation uses a fresh simulator and executes only frozen data, no program callbacks, reset, rewind, automatic braking or extra hold. No run_policy API exists.

Final maximum 6000 actions at 50 ms; service limit 1200 s. Action JSON limit 16 MiB. The standing layer controls 12 leg joints only; support_shift is a COM reference, not pelvis translation.

Actual run feedback configuration: `{"task_success": true, "task_progress": false, "task_failure_details": false, "allow_rewind": true}`.
