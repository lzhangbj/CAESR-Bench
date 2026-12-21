# Interface — D12.2

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK finish/end_episode/Session.finalize never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep local worlds, or a loopback server and client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands. Service commands below describe service options; coordinate both ends within one command, or use a provided local_test helper.

Target client operations in this document apply inside isolated submitted-program execution and in rehearsal sessions (target-session) on your own parameters. During development you can also use the public local World or your own loopback service; no hidden target endpoint exists. Local service timers never extend the outer development deadline.

Hidden reset and rewind are disabled. reset() returns reset_disabled with no state, tick, episode, accounting or deadline change; it does not close the session. Local World reset remains available. The rehearsal target follows the hidden policy. See c4_interaction.json for the sealed interaction policy.

## Submission rehearsal

Run `target-session open` to start a fresh rehearsal target with the original
parameters, or `target-session open --parameters '{"parameter_key": 0.0, "...": 0.0}'`
with exactly the three legal constructor keys from the public parameter module.
The example keys are placeholders. There are no preset public test cases.
`--seconds N` optionally sets a diagnostic active-case limit from 1 to 1200
(default 1200), never beyond the development deadline. The command prints a JSON
object; the target is ready when it returns. The session's clock starts when the
target starts, so the target's start-up is part of the session's seconds.

While a session is open, the task FileClient talks to that target over the
network (`FileClient()` and `FileClient('/work')` both work; the directory
argument is accepted and ignored). Run your program yourself, in your own
container, the same way evaluation runs it: from /work, run
`python3 -m caesrbench.tasks.d12_common.submission_runner --task D12.2`.
The result file is written to /work/diagnosis.json; read it directly and
check it with `python /public/check_submission.py /work/diagnosis.json`. The program's
own output and errors appear in your terminal. Without an open session a client
call returns `ok: false` with `error` `no_session`; after the development
deadline `deadline_passed`; after the target ended `target_closed`; a malformed
request `invalid_request`.

`target-session close` ends the session and prints the feedback: how it ended,
the target-side cost ledger (`actions`, `resets` and `cost`), wall seconds and the
session's seconds. `target-session status` shows the state; a session that ended
by itself (the program called `finish`, or its seconds ran out) is reported there
with the same feedback. No score and no accuracy information is ever returned.
One session at a time; there is no limit on the number of sessions. Sessions are
independent: each starts a fresh target with a fresh ledger and clock. The
rehearsal target follows the hidden policy; reset is refused. A rehearsal does
not freeze a snapshot of your program and does not run it in a separate isolated
unit; your working copy runs in your own container. Rehearsal time counts against
the development deadline and never extends it. A rehearsal neither submits nor
ends development; submitting is done with caesrbench-submit. public-check only
checks packaging.


Score: besides estimation accuracy, the number of target actions in each hidden case affects the score as stated in TASK.md (fewer actions score higher; efficiency multiplies accuracy); reset counts are recorded. Only executed control ticks are actions: `observe`, time queries and `finish` are not. Original-parameter tests check execution compatibility; they do not establish recovery of changed parameters. To test estimation accuracy, choose your own feasible configuration with all three parameters changed. No preset public cases are supplied.

Target requests publish immediately after computation, rendering and encoding. Observe, single-step and metadata requests have a 60-second compute ceiling. The entire batch request also has a 60-second ceiling, not 60 seconds per action. A compute overrun invalidates the test as an infrastructure failure; it is not an agent accuracy score. These checks do not extend the development or case deadline and are separate from transport/renderer watchdogs.

## Minimal SDK use

```python
from caesrbench.tasks.d12_2_humanoid.world import World
with World() as original:
    observation = original.observe()  # original world only, no hidden target
```

## Controls, observations and local rehearsal

Control: `[forward velocity, left velocity, yaw rate, bilateral knee torque excitation, bilateral ankle torque excitation]`, with absolute limits `[0.25, 0.15, 0.35, 3, 2]` in m/s, m/s, rad/s, N m, N m. Each action advances 40 ms using fixed 1 ms physics. The fixed walking controller updates at 50 Hz and privately uses ideal proprioception. Its weights/gains are never adapted to hidden parameters.

On the target, `observe()`, `step(action)` and `execute(actions)` each return the whole reply (a dict), not an image array. A successful reply (`ok` true) has the top-level keys `ok`, `observation`, `episode`, `requested_actions`, `executed_actions`, `total_actions`, `stop_reason`, `resets`, `cost` and `remaining_s` (deadline and action/reset receipts); a failed call returns `ok` false with `error` and no `observation`. `observation` holds `tick`, `time_s` (simulated time), `applied_target` (submitted-command echo) and `cameras`. Only one 960x720 rigid onboard RGB image is returned: `reply['observation']['cameras']['ego']['rgb']`, a 720×960×3 uint8 array after client decoding. The local `World` differs: its `observe()` returns the observation dict itself (keys `tick`, `time_s`, `applied_target`, `cameras`; no `ok` or `observation` level) and its `step()` returns nothing; there the image is `obs['cameras']['ego']['rgb']`, already a 720×960×3 uint8 array.

```python
from caesrbench.tasks.d12_2_humanoid.file_client import FileClient
client = FileClient()  # with a target-session open (or inside the evaluated program)
reply = client.observe()  # a dict, not an image
assert reply['ok'], reply.get('error')
rgb = reply['observation']['cameras']['ego']['rgb']  # numpy uint8, shape (720, 960, 3)
```

No actual joint state, IMU, contact, torque, world pose, depth, success/fall flag or controller state is returned. Camera calibration is in `interface.json`. There is no stabilization.

Use `FileClient` from `caesrbench.tasks.d12_2_humanoid.file_client` for the target (`/work`). Available methods are `observe`, `step`, `execute` (1..100 actions; its reply holds the final state's image only), `get_time`, and `finish`. Exact duplicate request IDs are idempotent; never retry an action with a new ID. Target reset and rewind are forbidden. Local hypotheses may still reset. Local editable `World` and loopback service use identical observation semantics; direct local state access is permitted. The no-render diagnostic mode is not a target observation mode.

## Action accounting

Each completed target control tick costs one action, including completed ticks recovered after a failed operation. Hidden reset is disabled; rejected requests do not change state or accounting. A batch charges individual executed actions. Rejected malformed commands and exact retries do not create extra executions. Observation/time queries and local computation cost no target actions, but consume wall time.

## Immediate responses and compute limits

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
