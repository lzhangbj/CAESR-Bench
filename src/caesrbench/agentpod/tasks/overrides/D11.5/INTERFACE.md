# Interface — D11.5

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK finish/end_episode/Session.finalize never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep a local World, or a loopback server and its client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands. Standalone service commands below describe service options; coordinate server and client within one command, or use a provided local_test helper. The trusted target session persists separately across your commands until the session ends.

Hidden reset and rewind are disabled. reset() returns reset_disabled with no state, tick, episode, accounting or deadline change; it does not close the session. Local World reset remains available. See c4_interaction.json for the sealed interaction policy.

Target requests publish immediately after computation, rendering and encoding. Observe, single-step and metadata requests have a 60-second compute ceiling. The entire batch request also has a 60-second ceiling, not 60 seconds per action. A compute overrun invalidates the test as an infrastructure failure; it is not an agent accuracy score. These checks do not extend the development or case deadline and are separate from transport/renderer watchdogs.

## Minimal SDK use

```python
from caesrbench.tasks.d11_5_rigid_object.file_client import FileClient
client = FileClient()
reply = client.observe()  # live target; choose subsequent experiments yourself
```

## Physical interaction and observations

Use `caesrbench.tasks.d11_5_rigid_object.file_client.FileClient` to access the
isolated target. The client reaches the target directly over the network.
One outstanding request at a time is supported.

```python
from caesrbench.tasks.d11_5_rigid_object.file_client import FileClient
client = FileClient(timeout=120)
reply = client.observe()
top_rgb = reply['observation']['cameras']['top']['rgb']
# Choose your own seven joint position commands and gripper aperture.
action = reply['observation']['applied_target']
reply = client.step(action)
```

An action is eight numbers: seven joint targets in radians, followed by full
finger aperture in metres, between 0 and 0.08. Joint bounds are in the contract.
Each action advances exactly 50 steps of 0.001 seconds (0.05 simulated seconds).
The unchanged finite position actuators and contacts determine motion. Commands
do not set object poses, object forces, actual joint angles or grasp success.

`observe()`, `step(action)`, `execute(actions)`, `get_time()` and
`finish()` are supported. An execute batch has 1–100 actions and returns only
the final two-camera image pair. Invalid batches are rejected before execution.
No automatic early stop occurs on slip, drop, collision or workspace exit.
Hidden reset and rewind are unavailable. Local hypotheses may still reset. `finish()` ends target interaction; use the
submission mechanism to freeze your answer.

Each response provides fixed top/oblique RGB (960×720), command-derived tick,
simulated time and applied command, plus episode/action accounting. No actual
joint state, object pose/velocity, depth, contact forces or success labels are
returned. Fixed calibration is supplied in `interface.json`. Physical evidence
must be extracted from RGB. Pixels are transferred losslessly as PNG and decoded
by the client. Both original and target use Cycles CUDA, 8 samples, GPU OIDN,
fixed lights, materials, cameras and render seed.

Request IDs bind the complete request. Retrying the identical request with the
same ID will not advance physics twice. The last four responses are cached;
older IDs are rejected without reexecution. Conflicting reuse is rejected.
After a timeout, retry the exact saved request (including episode and expected
tick); never create a fresh action ID to guess whether an action executed.

Responses are published as soon as simulation, rendering, encoding and packet writing complete. No artificial minimum response delay is added. Transport and all computation consume the existing wall-clock deadline. Infrastructure failures are reported separately; retries do not renew the deadline. The current whole-request compute ceilings are specified in the request-limit section above.

## Local hypotheses

For local hypothesis simulation, instantiate
`caesrbench.tasks.d11_5_rigid_object.world.World(parameters)` with all three
fields, or `World()` for the original. Use a context manager to release renderer
processes. `render=False` is a local numerical diagnostic only; the formal target
always renders both views. The complete local model is inspectable and editable;
your local edits never change the trusted target.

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
