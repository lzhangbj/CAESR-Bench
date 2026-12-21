# D7.3 public execution interface

Development profile: `d73-bdouble-checkpoints-online-dev-v4`. The machine-readable schema in
`interface.json` is authoritative for field names and bounds. Current control
period is 0.1 s, physics integration 0.002 s, and all three 896×672 RGB cameras
sample every two ticks (5 Hz). No depth channel is supplied.

## Actions

An action has exactly these four fields:

| Field | Values | Semantics |
| --- | --- | --- |
| steering_wheel_target_rad | [-9.36,9.36] radians | Positive left; 18:1 centre-road-wheel ratio, 7.2 rad/s steering-wheel target slew; bounded steering actuators and Ackermann geometry |
| throttle | [0,1] | Four drive-wheel torque demands with a 0.3 s first-order response; torque decreases with speed and is multiplied by (1-brake) |
| brake | [0,1] | All wheel joints receive up to 1600 N m dry-friction braking each; no instantaneous velocity setting |
| gear | -1, 0, +1 | Reverse, neutral, forward. Other numbers, strings and booleans are invalid |

Neutral is accepted at any speed. A request to reverse the actual gear is accepted
only below 0.15 m/s absolute speed; otherwise the current gear remains selected.
Brake, read the actual gear, and request again as needed. Rejected physical gear
changes do not invalidate an otherwise legal action. The transmission does not
queue a pending switch. Braking reduces requested drive torque; residual drive
torque decays with its declared response. Exact geometry and dynamics are in
scene.json and robot_model.json. No controller automatically seeks the goal.

## Observations and calibration

- `road_speed_m_s`: signed own longitudinal speed.
- `steering_wheel_angle_rad`: 18 times the mean of the two measured front steering
  angles (a declared equivalent steering-wheel instrument, not an articulation reading).
- `gear`: actual integer gear.
- `front`, `mirror_left`, `mirror_right`: fixed camera RGB frames, calibration,
  timestamp and freshness metadata. These are pinhole cameras at declared physical
  mounts, not images of an optically simulated mirror. Frames are not flipped.

Coordinates are SI, vehicle x forward, y left, z up. Camera calibration gives
intrinsics and mounting transforms, not current global camera poses. Root pose and
articulation state are not supplied numerically. Robot geometry and fixed yard
geometry are public specifications, not a current-state sensor.

Collision uses the published rigid box/cylinder geometry, including contacts
between connected vehicle bodies. Mirror housings, lamps, door hardware and
other cosmetic fittings do not have separate collision shapes. Trailer goal
envelopes are defined explicitly in EVALUATION.md; the tractor and its mirrors
are not part of the trailer lane-envelope predicate. This is a declared low-speed
collision approximation, not millimetre-accurate contact with every rendered fitting.

## Protocol

Use the public `c3_client.py` SDK and its observe-only example. `observe`, `step`,
`execute` (1–20 actions), `get_time` and optional `finish` are available. Automatic
success needs no `finish()` or `caesrbench-finish`; `caesrbench-finish` ends the session, and if the episode is still running it is ended and scored as it stands. There is no submission file and `caesrbench-submit` is not used in this task. No reset, rewind, second episode or action export.
Invalid batches execute zero actions and identify the zero-based `action_index`.
Retries are deduplicated; reconnect by observing, without renewing state or time.
An expired retry cache reports `response_expired`, never re-executes its actions.

A batch returns one final `observation`, `requested_actions`, `executed_actions`,
`control_ticks`, and a filtered `terminal` when ended. No intermediate observations
or batch-internal decisions are available. Actions stop at success or deadline.
Frames retain actual sampling tick/time and `fresh`; odd-tick returns can contain
an even-tick frame. Deferred rendering preserves sampled transforms and rasterizes
only the returned frame. `include_images=false` omits arrays without changing physics
or sampling. A later observe can retrieve them, including after normal termination.

Default trusted feedback switches: task_success=true, task_progress=false,
task_failure_details=false, allow_rewind=false. The run's feedback.json is fixed
before activation. Progress enables checkpoint flags only;
no response includes numerical scores or private positions/contacts/errors.
Hidden success may be reported as generic `task_ended` without changing the stop tick.
Physical collisions, apron crossings and rollover never penalize or stop the task.
Simulator or observation faults lock an invalid session with sanitized public errors.
A failed incomplete action earns no new credit; a completed action is not replayed
when its image or receipt fails. Faulted sessions cannot resume.

The active wall-time deadline is fixed when the session starts (stated in the session preface and shown by
`caesrbench-time`) and nothing extends it; it covers reasoning, code, tools, transport,
rendering and simulation. Provisioning is excluded. No total action/request cap;
single batches and request payloads are bounded (20 actions, 128 KiB gateway JSON).
get_time returns elapsed/remaining wall seconds, deadline and cumulative control_ticks
without advancing physics. The session preface states the deadline; one reminder appears about 10 minutes before
the deadline, without per-turn countdown injection, and `caesrbench-time` reports the remaining time. Deadline, success and
voluntary finish close the unique episode, retain legitimate credit and stop guest jobs.
Only final current docking requires a one-second simulated hold; queries cannot supply it.

## Development process environment (current harness)

All commands share one persistent container for the session. `/work`, `/tmp`,
and background children survive terminal returns. Terminal waits for its initial
command; shell background children may still be running after it exits. To run a program
asynchronously, start it in the background with its output redirected to files
under /work and poll those files. `ps`, `pgrep`, and `pkill` are available inside the container.
All processes share the original CPU, memory, disk and active-time budget; starting
or reconnecting a process does not renew the clock. All guest processes are killed
at automatic success, voluntary finish, timeout or session teardown. Programs cannot access the host,
simulator private state or credentials. Native image inspection is available;
shared perception is not configured.

Each new `Client()` must first call `observe()` to establish its episode and
expected tick. This observes the existing episode; it does not reset it. Prefer
one process issuing simulator actions: concurrent writers can race and receive
`stale_tick`. Other local computation may run concurrently. Use the actual gear
and current observations after recovery; a completed shell is not proof that all
its background actions finished.

当前协议 `c3-runtime-v3`：`task_success` 是配置开关名；公开成功字段统一为 `success`，不再发送 `task_success` 别名。当前 SDK 发送合同哈希并核对服务回执；合同不匹配时拒绝动作。旧版本报告与冻结包保持原字段。

Actual run feedback configuration: `{"task_success": true, "task_progress": false, "task_failure_details": false, "allow_rewind": false}`.
