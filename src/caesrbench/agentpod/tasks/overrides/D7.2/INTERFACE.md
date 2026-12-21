# D7.2 interaction contract

Use the C3 SDK in `c3_client.py`. `interface.json` defines the exact schema and limits; `scene.json` gives the joint ordering, finite efforts, gains and target slew. The single action field `joint_targets_rad` contains all 43 absolute position targets in that order. Targets are finite and within joint ranges. Measured joint positions can slightly exceed nominal joint limits under compliant contact; observations are not clipped. Requested targets must still lie within the published action bounds. Native position servos have finite torque; requested targets slew at 1.5 rad/s for body joints and 2 rad/s for fingers. They provide no coordinated posture, balance or gait assistance.

Each accepted action advances 0.020 s using 20 physics substeps of 0.001 s. The entire batch is validated before mutation, with at most 20 actions. Duplicate request IDs are idempotent; stale expected ticks are rejected. There is no reset or recovery endpoint. A fall permits further actions until full success, optional early finish or deadline. There is no latched path violation: falls may be recovered from; already earned milestones remain recorded. No walking, distance or heading goal applies.

At each tick you receive joint positions, velocities, applied servo targets and motor saturation flags; pelvis-local raw gyro and specific force; and body-local xyz contact forces/contact flags in left sole, left palm, right sole, right palm order. These are ideal declared instruments. `robot_model.json` supplies robot-local geometry and inertial properties; it supplies no episode root pose.

`scene.json.instrument_calibration` gives the static sensor mounts, component clipping limits and tactile boxes. The IMU is offset from the pelvis origin, so its specific force includes acceleration at that site; it is not a gravity-direction or orientation sensor. Dividing the accelerometer vector by its norm does not generally give world up during motion. The gyro components clip at ±34.9 rad/s and accelerometer components at ±157 m/s²; no noise is added. Tactile forces are body-local vector sums, including self-contact within the published boxes, not world-vertical ground-support loads. The palm sensors do not measure separate finger-link contacts. Contact flags indicate any included force above the published threshold, not whether the vector sum is nonzero.

For each geom, `robot_model.json` now publishes `contact_filter` and `rendered`. The older `collides` flag means collision with something, not necessarily the floor. Ground contact uses mesh convex hulls (`ground_eligible=true`); simplified geometry participates in self-collision. Do not treat every geom as a floor collider. Native parent/body/exclusion filtering still applies to eligible self-contact pairs. `scene.json.mechanics` includes joint armature as well as damping, friction loss, servo gains, effort limits and target slew. These are model parameters, not a supplied motion planner or an independent simulator endpoint.

The only camera is `head_rgb`, 640×480 RGB, horizontal field of view 90°, refreshed every five ticks (10 simulated Hz). It is fixed on torso_link at (0.060, 0, 0.390) m, pitched down 10°. Camera calibration specifies its exact transform. Observe does not generate future frames or advance time. Cached frames retain acquisition timestamps; batches return only the last actually executed observation, never intermediate observations. Camera states are sampled every five ticks, but RGB rendering is deferred until an image is requested. Only the latest sampled state is retained; for example, a batch ending at tick 18 returns the tick-15 image, not a tick-18 image. Repeated observations reuse that image without advancing physics or rendering it again. There is no depth, external camera, body tracking camera, global velocity, numeric score, distance or private evaluator sensor. Optional milestone states follow feedback.json.

Full success automatically closes the episode at a complete action boundary. `finish()` is only an optional early stop; it adds no settling time and preserves earned milestones. No controller or action file is required. Repeated finish returns the fixed terminal record; later actions are rejected. The active wall-time deadline is fixed when the session starts (stated in the session preface and shown by `caesrbench-time`) and nothing extends it; there is no cumulative action/request quota.

The SDK supports `observe()`, `step(action)`, `execute(actions)`, and `get_time()`. observe/get_time never advance physics. Batches return `requested_actions`, `executed_actions`, `control_ticks` and only the last `observation`; success, deadline or fault truncates the batch. Invalid actions reject the entire batch before any execution; `action_index` in server validation errors is zero-based. The request format is bounded JSON; batches contain 1–20 actions, each a complete 43-joint target vector. Fix invalid input and retry within the same session. Requests use stable IDs for retry recovery; conflicting payloads under the same ID are rejected.

Numerical/infrastructure faults return a basic error and an invalid terminal state, never a normal task score. Incomplete physical actions are not committed or retried. If an observation fails after a complete action, that action remains counted. A retry/reconnect cannot repeat an already executed prefix. Stop issuing actions after any terminal; `observation_from()` requires an observation and is not suitable for a terminal-only finish/reconnect response.

Feedback switches are trusted startup configuration, not agent-editable: `task_success=true`, `task_progress=false`, `task_failure_details=false`, `allow_rewind=false` by default. Milestone definitions and sensor/control rules are always public. Progress enabled gives completion booleans only; score values, weights, formula and efficiency reference are never returned. Missing feedback is unavailable, not false. Disabling success feedback does not prevent automatic stopping.

Thinking, coding, tool calls, transmission, rendering and physics share the fixed wall budget. One reminder appears about 10 minutes before the deadline; `get_time()` and `caesrbench-time` report the remaining time. Use `get_time()` for elapsed/remaining seconds and the fixed monotonic deadline. The reminder adds no time. Use remaining time to complete the physical task and full hold, not to prepare a submission.

## SDK and tool usage

Every newly constructed `Client` must first call `observe()` to establish its episode and expected tick, including when reconnecting from another terminal command. Observation does not advance physics. `/public/sdk_example.py` only observes and validates an example locally; its mid-range targets are not a recommended pose or a get-up strategy.

To inspect the current image without acting:

```python
import struct, zlib
from pathlib import Path
import numpy as np
from c3_client import Client, observation_from, rgbd

def write_png(path, rgb):
    # RGB uint8 [h,w,3] -> PNG with the standard library only; this runtime has no image library
    rgb = np.ascontiguousarray(rgb, dtype=np.uint8)
    h, w = rgb.shape[:2]
    raw = b''.join(b'\x00' + rgb[y].tobytes() for y in range(h))
    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data))
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
                           + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))

client = Client()
obs = observation_from(client.observe())
if not obs['feedback']['terminated']:
    rgb, _ = rgbd(obs, 'head_rgb', client.spec)
    Path('/work/feedback').mkdir(parents=True, exist_ok=True)
    write_png('/work/feedback/head.png', rgb)
    print(obs['tick'], obs['cameras']['head_rgb']['tick'])
```

Open `/work/feedback/head.png` with your own image-viewing tool to view the saved image; saving a PNG alone does not deliver pixels to the model. The first public image is `head_rgb_initial.png`. Images can be stale relative to the latest action; use acquisition ticks. A batch can advance up to 0.4 simulated seconds, so choose its length deliberately.

For this D7.2 runtime, save cross-call state in `/work`. Background processes started with `&` keep running after a terminal command returns, until the session ends; redirect their output to files under `/work`, because a background process that keeps the command's output open can keep the command from returning. `ps`, `pgrep`, and `pkill` are available in the container. There is no session-long `process` tool in this task. Local parallel computation within a command is allowed within the resource budget; keep one simulator-action writer. Recreate a Client and observe before resuming control from another command. No controller program is required: short, successive action calls are sufficient.

MuJoCo 3.3.2 describes the simulator backend; the tested agent runtime does not include the `mujoco` Python package or the shell `time` command. Use Python's `time.perf_counter()` to measure local command work. SDK-decoded instrument arrays may be NumPy arrays; convert arrays to lists when serializing your own records to JSON. Saving data or computing locally does not advance physics, but it consumes the active wall-time budget.

The accepted visual profile is `d72-flat-fast32-v2` (EEVEE, 32 samples). The initial image is rendered and cached during environment initialization; the first observe reuses it without advancing physics. Later frames retain the sampling and deferred-rendering semantics above. The scene contains only the robot and flat ground; `scene.json.environment.room_boxes` is empty. No visible or invisible wall support is available.

Actual run feedback configuration: `{"task_success": true, "task_progress": false, "task_failure_details": false, "allow_rewind": false}`.
