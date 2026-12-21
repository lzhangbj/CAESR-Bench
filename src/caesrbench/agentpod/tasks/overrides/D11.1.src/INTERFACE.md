# Interface — D11.1

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK finish/end_episode/Session.finalize never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep a local World, or a loopback server and its client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands. Standalone service commands below describe service options; coordinate server and client within one command, or use a provided local_test helper. The trusted target session persists separately across your commands until the session ends.

Hidden reset and rewind are disabled. reset() returns reset_disabled with no state, tick, episode, accounting or deadline change; it does not close the session. Local World reset remains available. See c4_interaction.json for the sealed interaction policy.

## Minimal SDK use

```python
from caesrbench.tasks.d11_1_inspection_lamp.file_client import FileClient
client = FileClient()
reply = client.observe()  # live target; choose subsequent experiments yourself
```

## Physical interaction and observations

The lamp is a continuous round shaft with asymmetric orange/navy ends and four
thin axial colour lines. Local +x points to the navy end, +y to green and +z to
red. The fixed local origin x=0 is a coordinate datum, with no special grip
feature.

Two independent, fixed, upward-open U-shaped cradles locate the rod for pickup
and return. They have no springs, balance beam, gimbal or weighing scale. Their
geometry and contact laws are public. Design experiments through the gripper:
grasp, lift, reorient, accelerate, disturb, release and observe the rod and arm.
Contact is unilateral: no weld or attachment keeps the rod in the hand or cradles.
The tray catches a dropped rod. Hidden reset is disabled; plan one continuous experiment.

Control eight values: seven Panda joint targets in radians and total finger
opening in metres [0, 0.08]. Joint limits are in the model. The commanded targets
slew at at most 0.5 rad/s and 0.04 m/s. From 80 mm opening, reaching a zero
opening target takes at least 2 simulated seconds; commanding zero does not
close the fingers instantly. The published gripper servo has a finite 80 N
actuator-force limit. Each action advances 0.020 s, using exactly
80 MuJoCo 3.3.2 steps of 0.00025 s (implicitfast, elliptic cone, 80 iterations,
1e-10 tolerance). Initialization performs the same 3 s of passive settling in
all worlds. Do not expect exactly zero velocity after settling.

Every target observation contains two RGB views, `overview` and `wrist`, each
960×720, and only command-derived bookkeeping: tick, simulation time and applied
slew-limited target. There is no measured joint position, velocity, force,
torque, touch, support displacement, object pose, depth, grasp/success label or
measured wrist extrinsics. Camera intrinsics, overview pose and wrist attachment
are in the public model. `applied_target` is a command, not measured motion.
Robot motion under load must also be read from images. Physical falls, workspace exits and failed grasps do not shorten execution or return
numeric threshold labels. Rendering is instantaneous at the completed tick;
the world pauses between calls. Repeated observations are cached while paused.

The trusted endpoint is reached over the network through the task FileClient:

```python
from caesrbench.tasks.d11_1_inspection_lamp.file_client import FileClient
client = FileClient()  # one request at a time
observation = client.observe()
# client.step([q1, q2, q3, q4, q5, q6, q7, width])
# client.execute([...])  # 1–500 actions; returns only the final observation
```

`get_time()` and `finish()` are also available. Hidden reset and rewind are disabled. Invalid
batches are rejected before execution. Keep the same request ID when retrying an
uncertain RPC; IDs are idempotent within a session. Older evicted replies return
`response_expired` and do not repeat actions. Use observe to obtain current state.
An infrastructure failure is not evidence about the rod. Responses are published as soon as simulation, rendering, encoding and packet writing complete. No artificial minimum response delay is added. Transport and all computation consume the existing wall-clock deadline. Infrastructure failures are reported separately; retries do not renew the deadline.

## Local hypotheses

The original local model is unrestricted within your resource budget. You may
inspect all its state, edit hypotheses and run numerical approximations:

```python
from caesrbench.tasks.d11_1_inspection_lamp.world import World
with World() as original:
    observation = original.observe()
```

`World(render=False)` permits fast numerical-only local simulation. To test a modified copy,
copy the package directory (for example to /work/submission/sim) and import it from there as a
package (insert its parent directory at the front of sys.path); its `model.py` finds the robot
assets at /public/data/d11_1_inspection_lamp/panda by itself, or at `$CAESRBENCH_D111_ROBOT`.

Local diagnostic sensors are not returned by the target.

## Submitted simulator package

Submit a modified copy of the package in /work/submission/sim (see TASK.md for the frozen calls).
Check it in place with the public-check command (structure and Python syntax only; nothing is
run and there is no correctness feedback), then run caesrbench-submit.
