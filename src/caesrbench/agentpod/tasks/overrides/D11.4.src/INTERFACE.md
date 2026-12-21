# Interface — D11.4

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK finish/end_episode/Session.finalize never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep a local World, or a loopback server and its client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands. Standalone service commands below describe service options; coordinate server and client within one command, or use a provided local_test helper. The trusted target session persists separately across your commands until the session ends.

Hidden reset and rewind are disabled. reset() returns reset_disabled with no state, tick, episode, accounting or deadline change; it does not close the session. Local World reset remains available. See c4_interaction.json for the sealed interaction policy.

Target requests publish immediately after computation, rendering and encoding. Observe, single-step and metadata requests have a 60-second compute ceiling. The entire batch request also has a 60-second ceiling, not 60 seconds per action. A compute overrun invalidates the test as an infrastructure failure; it is not an agent accuracy score. These checks do not extend the development or case deadline and are separate from transport/renderer watchdogs.

## Minimal SDK use

```python
from caesrbench.tasks.d11_4_surface_craft_v2.file_client import FileClient
client = FileClient()
reply = client.observe()  # live target; choose subsequent experiments yourself
```

## Physical interaction and observations

### Controls and observations

One action is `[shaft_command_rad_s, rudder_command_rad]`: shaft in `[0,100]`, rudder in
`[-25°,25°]` expressed in radians. Each action advances exactly 0.05 simulated seconds
using ten fixed 0.005-second RK4 steps. Out-of-range actions are rejected, not clipped.
The actuator response is finite; commanded and actual shaft/rudder values can differ.

Each episode permits **200 actions / 10 simulated seconds**. This count limit keeps
experiments in the approved open-water regime; there is no collision or grounding model.
The hidden target permits one continuous trajectory of at most 200 actions total.
Reset and rewind are disabled; reaching the horizon cannot be undone.
Local original-world and edited-source experiments may still reset.

Observations contain only `tick`, `time_s`, input-driven shaft/rudder telemetry and one
800×450 lossless RGB image named `ego`. The forward camera is rigidly mounted on the boat;
it follows heave, roll, pitch and yaw without stabilization. Its fixed body transform and
intrinsics are public. World-space pose, IMU, velocity, force, distance and collision
events are not returned. Camera choice, target-state writes and target rewind are unavailable.

The world pauses between actions. `observe()` does not advance it. `execute(actions)`
accepts 1–100 actions and returns only the final observation. A batch with an invalid
action or exceeding the episode's remaining action count is rejected in full.

### Target client

```python
from caesrbench.tasks.d11_4_surface_craft_v2.file_client import FileClient
client = FileClient()
first = client.observe()
reply = client.step([60.0, 0.0])
rgb = reply['observation']['cameras']['ego']['rgb']  # uint8 H×W×3
remaining = client.get_time()
# Hidden target reset is disabled.
```

State-changing requests carry an episode and expected tick. Stale requests are rejected.
Request IDs bind exact requests. On transport uncertainty retry the exact request with
the same ID and state fields; never issue an uncertain action under a new ID. Four recent
replies are retained; older used IDs remain tombstoned and cannot execute again.
There are at most 32768 distinct requests per session. A simulator/observation failure
invalidates the run; hidden reset is unavailable. Report infrastructure failures rather than
treating them as target evidence.

Responses are published as soon as simulation, rendering, encoding and packet writing complete. No artificial minimum response delay is added. Transport and all computation consume the existing wall-clock deadline. Infrastructure failures are reported separately; retries do not renew the deadline. The current whole-request compute ceilings are specified in the request-limit section above. Cold initialization and transfer consume actual elapsed time.

### Local simulation

```python
from caesrbench.tasks.d11_4_surface_craft_v2.world import World
with World() as original:
    original.step([60.0, 0.0])
    observation = original.observe()  # local RGB is lossless PNG bytes
```

To run an edited copy locally, put the directory that contains your copy of the `caesrbench`
tree first on `sys.path`, or load your package copy directly. Use the exact provided numerical settings, Blender 4.5.3 LTS, Cycles CUDA,
8 samples and GPU OpenImageDenoise. Local model state is accessible; target state is not.

## Submitted package

Submit a modified copy of `/public/src/caesrbench/tasks/d11_4_surface_craft_v2/` in
`/work/submission/sim/` (the package's files directly in that directory, including
`__init__.py`). The evaluation loads that directory as a Python package under its own name
(relative imports work; `caesrbench.*` and `/public` are not importable there), imports its
`model` module, and uses only these calls, whose names and signatures are frozen:

- `model.Boat()`: no arguments; builds the boat in its initial state at time 0.
- `Boat.step(action)`: `action` is a list `[shaft_command_rad_s, rudder_command_rad]` of two
  floats within the public action bounds; advances exactly one 0.05 s control interval.
- `Boat.state`: after construction and after every step, a sequence of at least six floats:
  `state[0:3]` the world position (m) of the centre of mass, `state[3:6]` roll, pitch, yaw (rad)
  in the convention of `model.rotation` (world = R(roll, pitch, yaw) @ body).

The evaluation records fixed points on the hull from `state[0:6]` after every step. Nothing
else in the package is called; everything else may be edited. Only the Python standard
library and numpy are available; nothing is rendered and there is no network. Each sequence
runs in a fresh process with a wall-time limit of about 5 times what the original simulator
needs for it (at least 60 seconds).

```sh
mkdir -p /work/submission && cp -r /public/src/caesrbench/tasks/d11_4_surface_craft_v2 /work/submission/sim
public-check
```

`public-check` checks size, file types and Python syntax of /work/submission/sim only; it runs
nothing and reports no accuracy.
