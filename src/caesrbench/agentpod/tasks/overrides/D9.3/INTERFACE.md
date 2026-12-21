# Shared D9 interaction contract — d9-agent-simulator-v1

Read interface.json for this task's exact action bounds, units, controller response and sensor channels. TASK.md and EVALUATION.md disclose all task failure predicates before execution. Your policy computes locally; no external model API or network access is available.

## Feedback and permissions

The fixed run configuration is in feedback.json. Defaults: task_success=true, task_progress=false, task_failure_details=false, allow_rewind=true. Sensors, execution counts/time, ended/can_continue status and interface/simulator errors are always available. Success is optional; checkpoint states require task_progress. Specific task failure reasons require task_failure_details. When disabled, the stop receipt says task_ended without identifying the condition. Combined unmet-condition explanations may require both detail switches. All numerical scores and their deltas are never returned. Checkpoint conditions remain public; pursue complete success with fewer actions. Coding agent, development policy and final policy share this configuration. Failure details never add event measurements, excess amounts, contact forces/depths, distances or poses. Only categorical causes and previously published rule constants/thresholds/windows are allowed. Declared sensor readings and basic execution counts/time remain available. Complete scoring and measured diagnostics are maintainer-only.

## Development client

Use `from c3_client import Client, observation_from`. Methods are observe(), step(action), execute(actions), reset(case='dev_1'), get_time(), and rewind(n) when enabled. There is one active episode. A batch is validated in full before executing: an illegal element rejects the entire batch with zero actions executed. Errors give a zero-based batch_index, field and message. Requests have idempotency IDs and episode/tick guards; retries cannot repeat physics. step/execute return observation, requested_actions, executed_actions and stop_reason, plus terminal when appropriate. Only the final actually executed observation is returned; no intermediate images, scores or decisions. Success does not stop actions. Declared task failures, execution limits or infrastructure failures can interrupt. None/max_steps/horizon stops use the last completed state and declared task history, never a historical best score.

rewind(n) accepts an integer 0..current tick, restores physics/integrator, actuator/controller, sensor sampling, task events/windows and terminal flags, discards the current future branch and returns the restored observation. It cannot refund wall time or recover policy process memory. A still-failed restored state remains failed. Disabling rewind hides its SDK method and makes the service reject direct calls; reset remains available. Final evaluation prohibits both reset and rewind; only the trusted evaluator initializes a case once.

## Isolated policy experiments

Write policy.py, submission.json and summary.md; use submission_example.json and c3_policy_sdk.serve(Policy). `Policy(public_root,case,seed).act(observation)` returns one action, a list bounded by interface.json.batch_max_actions, or None. Optional on_terminal(observation,result,stop_reason) is notification only and cannot issue actions. Init gets public task goals, not private geometry; the first observation may have a nonzero tick.

The script `python3 /public/run_policy.py run|start [DIR=/work/submission] [--case dev_k] [--max-steps N]`, which you run yourself in your own container, starts the policy of DIR (its submission.json command, with /submission/ mapped to DIR) in a new process FROM CURRENT STATE, or after reset(case=dev_k) with --case (development cases only); `run` waits and prints one JSON result, `start` returns at once. It never resets implicitly. Every run has fresh Python memory and an empty writable workspace. The trial runs your program with the same module search path as the evaluation: the submission directory and /public only. Modules that live elsewhere under /work are not importable in a trial, exactly as in the evaluation, so put every module your program needs in the submission directory. All completed actions join the same rewind history. During a `start` run use `python3 /public/run_policy.py status`, `python3 /public/run_policy.py stop` and get_time; only one run at a time, and the running policy owns the episode. `run_policy.py status` returns running/finished, steps so far and elapsed time until finished; then it returns the result: stop status, start/episode ticks, executed steps, timing, the policy's stderr tail on a fault, and the terminal exactly as the simulator returned it to your container (filtered like your own calls, no score). It never exposes intermediate task feedback to the coding agent. Stop/fault leaves the last completed simulator state for continued development; simulator faults invalidate the run. --max-steps counts actual actions including batches and clips the final batch. Initialization timeout is 60 s; callback/terminal notification timeout is 10 s; process wall ceiling is 1200 s, always bounded by the remaining development deadline. run_policy.py takes no per-run wall-time argument; the protocol and limits are those of final evaluation, and no score is returned.

## Budget, submission and final evaluation

Development is limited only by the wall-clock deadline fixed when the session starts, stated in the session preface and shown by `caesrbench-time`; nothing extends it. No cumulative action, reset or model-call quota. All reasoning/tools/rendering/reset/rewind/policy runs consume it. get_time returns elapsed_seconds, remaining_seconds, deadline_monotonic and total_seconds without advancing physics. One reminder appears about 10 minutes before the deadline; no per-turn countdown. Use the last 10 minutes to package, briefly validate (`python3 /public/public_check.py` checks the format only) and submit with `caesrbench-submit`.

Only a program accepted by `caesrbench-submit` counts. `caesrbench-submit` validates the exact bytes and answers ACCEPTED or REJECTED with the reason; the session continues after either answer, you may improve and submit again, and the last accepted submission is the one evaluated. `caesrbench-finish` ends the session (when it may be used is stated in the Finishing paragraph at the top of these instructions). Format checking, run_policy.py and writing files do not submit. Correct failed validation before deadline; there is no best/latest candidate selection. If the session ends without an accepted submission, the content of /work/submission at that moment is submitted automatically once, as is. If no submission is accepted, including the automatic one, the run receives no_submission/development_limit and aggregate zero. Final evaluation uses 3 hidden cases, equal weight (arithmetic mean), with success rates; the 3 public dev cases are for development self-tests only and are not scored. Each case has an independent process/workspace and anonymous identity; necessary task goals remain available. Per-case action limits are in budget.json. Infrastructure failures are invalid runs, not policy zero scores. Task-specific fault scoring remains in EVALUATION.md.

## Protocol example (not a solver)

```python
from c3_client import Client, observation_from
c = Client()
o = observation_from(c.reset(case='dev_1'))
print(c.get_time())
# Construct a valid task-specific action using interface.json:
# o = observation_from(c.step(action))
# o = observation_from(c.execute([action, action]))
# if hasattr(c, 'rewind'): o = observation_from(c.rewind(1))
```

Then run `python3 /public/run_policy.py run /work/submission --max-steps 10` (or `start`, poll `status`, optionally `stop`) and submit the chosen package with `caesrbench-submit`.

## Task actions and sensors

Profile d93-docking-policy; c3-policy-v2 protocol. Every action is `{"pulse_s":[0,0,0,0,0,0,0,0,0,0,0,0],"lock":0}`. Twelve 20 N jets use simultaneous-start pulses: zero or 0.010–0.100 s in 0.002 s increments; no silent clipping. One action = 0.1 s / 50 physics substeps. lock numeric 0/1 opens/closes BOTH station port jaw sets, finite 40 N actuators, target 0.095 m travel; it does not select a port or snap the spacecraft. Station jaws do not consume spacecraft fuel. Invalid actions fail before mutation.

Observations: own inertial attitude quaternion wxyz; body gyro and specific force; nine forward range rays (1 mm quantization, -1 for no hit within 20 m); fuel; delivered pulses; local ring contact switch; last lock command; six actual jaw encoders A0/A1/A2/B0/B1/B2 and two compliance slides A/B (1 mm quantization); stereo RGB 640x480, 60 degree vertical FOV, sampled every fifth action (2 Hz). No depth or target-relative pose/velocity truth. Geometry/calibration are in scene.json, robot_model.json and camera_calibration.json. Optical target positions are body-fixed rendered features, not detected feature metadata. Range rays hit first collision surfaces, not necessarily the docking plane.

Appearance revision: `realism-20261030`; agent and review use the same Blender 4.5.3 EEVEE assets. Physics and camera calibration are unchanged. Display-ring smoothing differs from the segmented collision envelope by at most approximately 3 mm; shell rounding is inward up to 50 mm and decorative overlays up to approximately 8 mm. Texture maps are simulator assets, not additional public observations.

Actual run feedback configuration: `{"task_success": true, "task_progress": false, "task_failure_details": false, "allow_rewind": true}`.
