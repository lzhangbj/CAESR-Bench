# Interface — D11.2

Read TASK.md for the goal, the submission and the frozen calls; RUNTIME.md defines the actual workspace, tools and completion rules. SDK finish/end_episode never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep a local World, or a loopback server and its client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands. Standalone service commands below describe service options; coordinate server and client within one command. The trusted target session persists separately across your commands until the session ends.

Hidden reset and rewind are disabled. reset() returns reset_disabled with no state, tick, episode, accounting or deadline change; it does not close the session. Local World reset remains available. See c4_interaction.json for the sealed interaction policy.

Target requests publish immediately after computation, rendering and encoding. Observe, single-step and metadata requests have a 60-second compute ceiling. The entire batch request also has a 60-second ceiling, not 60 seconds per action. A compute overrun invalidates the test as an infrastructure failure; it is not an agent accuracy score. These checks do not extend the development or case deadline and are separate from transport/renderer watchdogs.

## Minimal SDK use

```python
from caesrbench.tasks.d11_2_insertion.file_client import FileClient
client = FileClient()
reply = client.observe()  # live target; choose subsequent experiments yourself
```

A local copy of the simulator, without rendering:

```python
import sys
sys.path.insert(0, '/work/mysim/src')          # a copy of /public/src
from caesrbench.tasks.d11_2_insertion.world import World
with World(render=False) as world:
    world.step(world.target)                   # hold the initial command for one action
    print(world.data.xpos[world.model.body('peg').id])
```

## Physical interaction and observations

### Controls and observations

Each action is 16 numbers: left q1..q7 (radians), left total jaw opening (metres),
right q1..q7, right total jaw opening. Use the bounds and initial command in `interface.json`.
One action advances 1/30 s through forty fixed 1/1200 s physics steps. Joint reference
slew is limited to 0.8 rad/s; total jaw-opening slew to 0.06 m/s. Arm drive limits
are [87,87,87,87,12,12,12] N m and each finger drive limit is 30 N.
Objects are held through finite contact forces; they are not attached to the hands.

Every observation holds three simultaneous RGB images: `overview`, `left_gripper`,
`right_gripper`, each 800x600. The overview is fixed; the two wrist-camera mounts are
fixed in their corresponding hand frames. All surfaces remain opaque and ordinary
occlusion applies. No measured joint state, contact force, touch, success indicator,
depth, object pose or measured moving-camera extrinsics are returned. `applied_target`
is the slew-limited command, calculated from command history, not measured motion.
The simulator pauses between control calls. `observe()` and time queries do not advance it.

`control.inverse_kinematics(model, arm, position_m, rotation, guess)` is a public
robot-only numerical utility for your local model. It takes a desired grasp-site pose
and seven seed joint angles. It does not inspect or move the target. No grasping,
insertion or identification routine is supplied.

### Local and target clients

Run a local service of the package in the current Python path with:
`python -m caesrbench.tasks.d11_2_insertion.service`
Connect with `caesrbench.tasks.d11_2_insertion.client.Client(url)`.
For the isolated live target use `caesrbench.tasks.d11_2_insertion.file_client.FileClient()`.
Both clients provide `observe`, `step`, `execute`, `get_time`, `time_left`,
`end_episode`, and `finish`. Call `observe()` first to synchronize episode/tick guards.
`execute` accepts 1..20 actions and returns only the final executed state's observation.
The client handles request IDs; retry timed-out requests with the same ID and payload.
Do not submit a new ID to repeat an uncertain action. Old IDs cannot execute again.

Hidden reset is disabled, including after end_episode. Local World/service reset remains available.
Rewind, state injection and target editing are forbidden at the service boundary.
Drops and unsuccessful contacts do not produce labels or automatically stop the episode.

Responses are published as soon as simulation, rendering, encoding and packet writing complete. No artificial minimum response delay is added. Transport and all computation consume the existing wall-clock deadline. Infrastructure failures are reported separately; retries do not renew the deadline. The current whole-request compute ceilings are specified in the request-limit section above. No private rendering timings or PNG text metadata are provided.

## Checking the submission

```sh
public-check
```

It checks the package under /work/submission/sim (size, file types, Python syntax). It does not run the package, run hidden sequences or report accuracy.
