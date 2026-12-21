# Interface — D12.1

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
`python3 -m caesrbench.tasks.d12_common.submission_runner --task D12.1`.
The result file is written to /work/result.json; read it directly and
check it with `python /public/check_submission.py /work/result.json`. The program's
own output and errors appear in your terminal. Without an open session a client
call returns `ok: false` with `error` `no_session`; after the development
deadline `deadline_passed`; after the target ended `target_closed`; a malformed
request `invalid_request`.

`target-session close` ends the session and prints the feedback: how it ended,
the target-side cost ledger (`actions` and `resets`), wall seconds and the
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


Score: besides estimation accuracy, the number of target actions in each hidden case affects the score as stated in TASK.md (fewer actions score higher; efficiency multiplies accuracy); reset counts are recorded. Only executed control ticks are actions: `observe`, time queries, `finish` and `end_episode` are not. Original-parameter tests check execution compatibility; they do not establish recovery of changed parameters. To test estimation accuracy, choose your own feasible configuration with all three parameters changed. No preset public cases are supplied.

Target requests publish immediately after computation, rendering and encoding. Observe, single-step and metadata requests have a 60-second compute ceiling. The entire batch request also has a 60-second ceiling, not 60 seconds per action. A compute overrun invalidates the test as an infrastructure failure; it is not an agent accuracy score. These checks do not extend the development or case deadline and are separate from transport/renderer watchdogs.

## Controls, observations and local rehearsal

The target's fixed firmware uses its internal gyro/encoders. Target physics, sensor
measurements, firmware state and actual motor torque are inaccessible to your code.
The client is a transport, not a simulator object. Use the single RGB camera to
observe target response; the complete original-world model remains available for
your own hypotheses. Sensor models are ideal; no artificial noise forces vision.

Each action is `[forward_velocity_reference_m_s, common_torque_excitation_Nm]`,
bounded by ±0.25 m/s and ±0.20 Nm. Firmware integrates the velocity reference,
adds excitation before drive saturation and the fixed actuator lag, and applies
the same command to both motors. Each action advances exactly 0.04 s (40 steps at
1 ms). Commands outside bounds are rejected, never silently clipped by the API.
Firmware saturation remains a declared part of the physical model.

`observe()` returns the whole reply (a dict), not an image array; the reply
describes the current state. `step(action)` executes one action; `execute(actions)`
accepts 1–20 actions; both return the same kind of reply, for the final executed
state only. A successful reply (`ok` true) has the top-level keys `ok`,
`observation`, `episode`, `requested_actions`, `executed_actions`, `total_actions`,
`stop_reason` and `remaining_s` (episode and execution receipts); `observation`
holds `tick`, `time_s`, `applied_target` and `cameras`. A failed call returns `ok`
false with `error` and no `observation`. The image array is
`reply['observation']['cameras']['ego']['rgb']`, a 720×960×3 uint8 array after
client decoding. The local `World` differs: its `observe()` returns the observation
dict itself (keys `tick`, `time_s`, `applied_target`, `cameras`; no `ok` or
`observation` level) and its `step()` returns nothing. There the image
`obs['cameras']['ego']['rgb']` is still an encoded payload
(`{'encoding': 'png/base64', 'data': ...}`); decode it with
`caesrbench.tasks.d12_1_balance.client.decode`.

```python
from caesrbench.tasks.d12_1_balance.file_client import FileClient
client = FileClient()  # with a target-session open (or inside the evaluated program)
reply = client.observe()  # a dict, not an image
assert reply['ok'], reply.get('error')
rgb = reply['observation']['cameras']['ego']['rgb']  # numpy uint8, shape (720, 960, 3)
```

Applied target is your command echo, not measured motion.
Camera calibration is in `data/d12_1_balance/binding.json`. No depth is returned.

`reset()` is disabled for the isolated case, including rehearsal sessions.
Use reset freely only in local original-world or editable-hypothesis experiments.
`get_time()`/`time_left()` return remaining wall time and cumulative actions/resets.
Rewind and target snapshot restoration are unavailable and rejected server-side.
Physics pauses between calls. Fall/contact do not produce state flags or truncate
actions. A 1200 s case deadline includes startup, simulation, rendering, computation,
transport, reset and output; queries and retries do not renew it. Use a serial
client. Retry exact request IDs/bytes; reuse with different bytes is rejected.

For local hypotheses, launch `python -m caesrbench.tasks.d12_1_balance.service
--parameters /work/hypothesis.json --port 8765 --seconds 1200` and connect
`client.Client("http://127.0.0.1:8765/rpc")`. Local service is not an isolation
boundary. Use a rehearsal session (target-session) for runtime compatibility checks on
your own cases. General local model inspection/rewind is permitted; target-like client mode
enforces the hidden-test restrictions. Local and hidden rendering are identical.
To run the submitted entry point end to end locally, use
`python -m caesrbench.tasks.d12_1_balance.local_test --submission /work/submission
--public /public --parameters /work/hypothesis.json --seconds 1200`.
This helper includes a deadline and process-group cleanup, but is a development
tool, not a sandbox or a private evaluation service.

## Action accounting

Each completed target control tick costs one action, including completed ticks recovered after a failed operation. Hidden reset is disabled; rejected requests do not change state or accounting. A batch charges individual executed actions. Rejected malformed commands and exact retries do not create extra executions. Observation/time queries and local computation cost no target actions, but consume wall time.

## Immediate responses and compute limits

Responses are published as soon as simulation, rendering, encoding and packet writing complete. No artificial minimum response delay is added. Transport and all computation consume the existing wall-clock deadline. Infrastructure failures are reported separately; retries do not renew the deadline. The current whole-request compute ceilings are specified in the request-limit section above. The rehearsal target uses this same immediate-response policy; rehearsal start-up, retries and execution remain inside the development deadline.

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
