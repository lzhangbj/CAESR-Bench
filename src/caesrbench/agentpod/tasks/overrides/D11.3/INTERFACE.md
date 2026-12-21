# Interface — D11.3

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK finish/end_episode/Session.finalize never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep a local World, or a loopback server and its client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands. Standalone service commands below describe service options; coordinate server and client within one command, or use a provided local_test helper. The trusted target session persists separately across your commands until the session ends.

Hidden reset and rewind are disabled. reset() returns reset_disabled with no state, tick, episode, accounting or deadline change; it does not close the session. Local World reset remains available. See c4_interaction.json for the sealed interaction policy.

Target requests publish immediately after computation, rendering and encoding. Observe, single-step and metadata requests have a 60-second compute ceiling. The entire batch request also has a 60-second ceiling, not 60 seconds per action. A compute overrun invalidates the test as an infrastructure failure; it is not an agent accuracy score. These checks do not extend the development or case deadline and are separate from transport/renderer watchdogs.

## Minimal SDK use

```python
from caesrbench.tasks.d11_3_bottle_task.file_client import FileClient
client = FileClient()
reply = client.observe()  # live target; choose subsequent experiments yourself
```

## Physical interaction and observations

### Physical boundaries

The supplied physics is the task's definition: 46 finite-torque robot joints,
free bottle and cap bodies, a radial shell approximation and compliant,
finite-length analytic thread contacts. The model does not claim calibrated
polymer FEM. Robot self/cross-arm collision is filtered; collision proxies,
radial displacement limits and all other simplifications are visible in the
original model. Effects of any action follow that same fixed model.

A command consists of exactly 46 joint-position targets in radians, ordered by
`joint_order`; all must lie within `joint_command_bounds_rad`. Each action
advances 0.05 simulated seconds using fixed 0.0001-second physics steps. Joint
targets drive bounded PD plus bias-compensation torques. There is no command to
set object poses, material values or contact forces in the target world.

### Tools and access

Use `caesrbench.tasks.d11_3_bottle_task.world.World` for original or edited local
worlds. The target uses `FileClient('/work')` under the isolated task session;
the directory argument is accepted and ignored, and the client reaches the
trusted target over the network, one request at a time. Both use the same
action and observation meanings. `Client(url)` is available for your local
loopback service; the trusted target is reached only through `FileClient`.

- `observe()` returns the current fixed RGB bundle without advancing physics.
- `step(action)` advances one action and returns its resulting RGB bundle.
- `execute(actions)` accepts 1–20 actions and returns only the last completed
  state's RGB, with requested/executed action counts. Use individual steps to
  observe intermediate states.
- Hidden `reset()` returns `reset_disabled` without changing the target.
- `end_episode()` permanently stops actions for this session. `time_left()` / `get_time()` report
  the remaining wall-clock budget. `finish()` closes the target session.

Every observation contains three simultaneous 960×720 RGB images:
`left_gripper` on the bottle-holding lower hand, `right_gripper` on the cap-holding
upper hand, and a fixed third-person `side` camera. Each first-person camera has
a fixed transform in its hand frame and follows the actual simulated hand pose;
it does not track the bottle or remove occlusion. These are ideal optical mounts,
with no added housing mass. Public calibration provides intrinsics and fixed
hand attachments, not measured moving-camera world poses.
The remaining observations are command-derived tick and
simulation time, and the last requested joint target. There is no channel
selection, depth, actual joint telemetry, contact force, deformation vector,
object pose, hidden value, success flag or live diagnosis score. No physics
advances while you compute or transfer data. Rendering uses Blender 4.5.3 LTS,
Cycles CUDA, eight samples and GPU OpenImageDenoise.

Requests have identifiers and episode/tick guards. A retry must use the exact
same identifier and request content. An evicted response cannot execute again.
A stale episode/tick or malformed batch does not move the world. Inspect partial
execution receipts on interruption; do not assume the full requested batch ran.

Responses are published as soon as simulation, rendering, encoding and packet writing complete. No artificial minimum response delay is added. Transport and all computation consume the existing wall-clock deadline. Infrastructure failures are reported separately; retries do not renew the deadline. The current whole-request compute ceilings are specified in the request-limit section above.

## Field queries and byte-level checking

The field catalogue can be large. Query it locally and print only the fields you need:

```python
import json
from pathlib import Path
contract = json.loads(Path('/public/field_contract.json').read_text())
print(contract['task_id'], contract['record_count'], len(contract['fields']))
# Replace this with an object/field name selected through your own analysis.
needle = 'your_element_or_field'
for field in contract['fields']:
    if needle in field['element'] or needle in field['field']:
        print(json.dumps(field))
```

```sh
python /public/check_submission.py /work/result.json
```

Use the actual result path. Always check raw file bytes with this entrypoint or public-check; parsing with json.load before validation loses duplicate-key information. For D12, this CLI checks a returned JSON result, while public-check validates the submitted program packaging. It does not run hidden cases or report accuracy.
