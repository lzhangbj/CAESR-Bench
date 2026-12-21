# Interface — D12.4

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
`python3 -m caesrbench.tasks.d12_common.submission_runner --task D12.4`.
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


Score: besides estimation accuracy, the number of target actions in each hidden case affects the score as stated in TASK.md (fewer actions score higher; efficiency multiplies accuracy); reset counts are recorded. Only executed control ticks are actions: `observe`, time queries and `finish` are not. Original-parameter tests check execution compatibility; they do not establish recovery of changed parameters. To test estimation accuracy, choose your own feasible configuration with all three parameters changed. No preset public cases are supplied.

Target requests publish immediately after computation, rendering and encoding. Observe, single-step and metadata requests have a 60-second compute ceiling. Batch requests have a ceiling of max(60, 15 * action_count) seconds, up to 300 seconds for 20 actions. A compute overrun invalidates the test as an infrastructure failure; it is not an agent accuracy score. These checks do not extend the development or case deadline and are separate from transport/renderer watchdogs.

## Controls, observations and local rehearsal

Actions contain 16 numbers: seven joint position references (radians), then one
finger/tendon reference (metres), for arm 0 followed by arm 1. See `interface.json`
for bounds and initial commands. Each action interpolates from the previous target
over 50 physics steps of 1/1500 s, advancing 1/30 s. Maximum changes per action
are 0.06 rad per joint and 0.004 m per jaw; they are command constraints, not
measured joint tracking guarantees. The finite PD drives and force caps are public.
An entire batch is validated before any action executes. There is no automatic IK,
grasp, probe sequence or parameter recovery routine in the SDK.

`observe()` returns the whole reply (a dict), not an image array; the reply
describes the current state, and observe does not advance physics. `step(action)`
executes one action. `execute(actions)` accepts 1–20 actions; both return the same
kind of reply, carrying only the last executed state's fixed two-camera bundle. A
successful reply (`ok` true) has the top-level keys `ok`, `observation`,
`requested_actions`, `executed_actions`, `total_actions`, `resets`, `episode`,
`tick` and `remaining_s`; a failed call returns `ok` false with `error` and no
`observation`. `observation` holds `tick`, `time_s`, `applied_target` and
`cameras`. Both RGB images are 676×960×3 uint8 arrays after client decoding,
`reply['observation']['cameras'][name]['rgb']` with names `overview` and `profile`.
The local `World` differs: its `observe()` returns the observation dict itself
(keys `tick`, `time_s`, `applied_target`, `cameras`; no `ok` or `observation`
level) and its `step()` returns nothing. There each image
`obs['cameras'][name]['rgb']` is still an encoded payload
(`{'encoding': 'png/base64', 'data': ...}`); decode it with
`caesrbench.tasks.d12_common.client.decode`.

```python
from caesrbench.tasks.d12_common.file_client import FileClient
client = FileClient()  # with a target-session open (or inside the evaluated program)
reply = client.observe()  # a dict, not an image
assert reply['ok'], reply.get('error')
cams = reply['observation']['cameras']
overview, profile = cams['overview']['rgb'], cams['profile']['rgb']  # uint8, (676, 960, 3) each
```

Both share the same simulation tick/time.
Calibration is in `data/d12_4_panel/binding.json`. No view selection is available.
Command echoes and receipts are not measured joint states or proof of a grasp.
No target proprioception, force/current, contact/grasp/slip labels, depth, mesh
coordinates, deformation measures, accuracy or score is returned.

`reset()` is disabled for hidden cases and rehearsal sessions (target-session).
It remains available on local original-world and editable-hypothesis instances. `time_left()` / `get_time()` report remaining wall time.
`finish()` closes the target. Rewind/snapshot restoration is forbidden on target.
Physics pauses between calls; wall clock keeps running. Repeated holds cost one
action each; a batch of n costs n; hidden reset is rejected. Observations, time queries
and local simulation cost no target actions but consume wall time.

Each case has 1200 seconds including program and target initialization, simulation,
rendering, local computation, transport, reset and final output. Responses are published as soon as simulation, rendering, encoding and packet writing complete. No artificial minimum response delay is added. Transport and all computation consume the existing wall-clock deadline. Infrastructure failures are reported separately; retries do not renew the deadline. The current whole-request compute ceilings are specified in the request-limit section above. Remaining time reflects actual elapsed wall time. Deadline checks never renew
the budget. A deadline may interrupt a batch; completed actions and total initiated
actions are reported, and no partial-tick image is returned. Every initiated action
is charged; timeout cases receive zero regardless of cost.

Use a serial client. Request IDs provide deduplication. Retry the exact original
request (same ID, operation and payload); changing an existing ID is rejected.
After a timeout, retain that request instead of issuing a replacement action.
The service retains four response bodies and all mutation identities (up to
100,000 requests); an expired reply cannot replay the action.

Local hypotheses use `python -m caesrbench.tasks.d12_4_panel.service --parameters
/work/hypothesis.json --port 8765 --seconds 1200` and
`caesrbench.tasks.d12_common.client.Client('http://127.0.0.1:8765/rpc')`.
This loopback server is a development tool, not a security boundary. It uses the
same physics/RGB/protocol; trusted evaluation additionally pads release timing and
isolates the target in a separate execution unit. Local direct `World` access is
unrestricted because it contains your own hypothesis, never the hidden target.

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
