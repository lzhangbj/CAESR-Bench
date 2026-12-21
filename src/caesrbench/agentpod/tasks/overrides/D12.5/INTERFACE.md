# Interface — D12.5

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
`python3 -m caesrbench.tasks.d12_common.submission_runner --task D12.5`.
For this task first copy /work/submission/estimator.zip to /work/estimator.zip,
where the runner reads it. The runner unpacks the archive into /work/program and refuses
to run if that directory exists, so remove /work/program before running it again. The result file is written to /work/diagnosis.json; read it directly and
check it with `python /public/check_submission.py /work/diagnosis.json`. The program's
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

### Physical boundaries
The seven joint-position targets drive finite actuators. Each action advances
0.04 simulation seconds, with 0.0005-second physics steps. A command-only slew
limiter changes each applied joint target by at most 0.06 rad per action.
All command bounds are public. The sphere has no prescribed trajectory.
Falling, contact, slipping and joint tracking errors do not stop action batches
or produce special event labels. Infer physical behavior from the images.

### Tools and access
Development may inspect/edit the original world and construct local hypotheses.
It has no hidden-world access. Local World supports reset(), rewind(n) and
set_parameters(values); changing parameters clears history. Changing original
source constructs a new world. Local service example:
python -m caesrbench.tasks.d12_5_tray_ball.service
Use LocalClient for this development service. To rehearse hidden semantics on
your own hypothesis, add --evaluation-mode --seconds 1200, and use Client.
To run the exact frozen entry point with a deadline on your own hypothesis:
python -m caesrbench.tasks.d12_5_tray_ball.local_test --archive /work/estimator.zip --work /work/fresh-output --original /public --parameters /work/hypothesis.json
This local rehearsal is trusted local execution, not a security boundary;
formal evaluation uses the isolated runner. --physics-only is diagnostic only.

During hidden testing, the frozen program uses FileClient provided by the
harness: observe(), step(action), execute(actions), get_time(),
time_left(), end_episode(), finish(). observe(), step(action) and
execute(actions) each return the whole reply (a dict), not an image array. A
successful reply (`ok` true) has the top-level keys `ok`, `observation`,
`episode`, `requested_actions`, `executed_actions`, `stop_reason`, `remaining_s`,
`total_actions` and `resets`; a failed call returns `ok` false with `error` and no
`observation`. Each observation (`reply['observation']`, keys `tick`, `time_s`,
`applied_target`, `cameras`) always contains oblique and side RGB at 1280x720,
sampling tick/time and applied command echo. The image arrays are
`reply['observation']['cameras']['oblique']['rgb']` and
`reply['observation']['cameras']['side']['rgb']`, each a 720×1280×3 uint8 array
after client decoding. The local World differs: its observe() returns the
observation dict itself (keys `tick`, `time_s`, `applied_target`, `cameras`; no
`ok` or `observation` level) and its step() returns nothing; there the images are
`obs['cameras']['oblique']['rgb']` and `obs['cameras']['side']['rgb']`, already
720×1280×3 uint8 arrays.

```python
from caesrbench.tasks.d12_5_tray_ball.file_client import FileClient
client = FileClient()  # with a target-session open (or inside the evaluated program)
reply = client.observe()  # a dict, not an image
assert reply['ok'], reply.get('error')
cams = reply['observation']['cameras']
oblique, side = cams['oblique']['rgb'], cams['side']['rgb']  # uint8, (720, 1280, 3) each
```

There is
no image-channel selector, depth, actual joint state, ball state, contact label,
force/torque, hidden change mask or live score. Calibration is fixed and public.
execute accepts 1..20 actions and returns only the LAST completed state's
observation. Physics pauses between requests; observe and time queries do not
advance it. Use short batches or individual steps to inspect intermediate motion.
Retries must use the SAME request_id; never replay a timed-out action with a
new ID. Responses are published as soon as simulation, rendering, encoding and packet writing complete. No artificial minimum response delay is added. Transport and all computation consume the existing wall-clock deadline. Infrastructure failures are reported separately; retries do not renew the deadline. The current whole-request compute ceilings are specified in the request-limit section above.

Each completed target control tick costs one action. Hidden reset is disabled;
rejected reset calls leave state and accounting unchanged. Batches count their constituent completed actions. Observe, time queries and
local computation have no action cost, but consume wall time. Malformed/rejected
actions do not advance physics or cost actions. Exact repeated requests do not
repeat execution. Crash, timeout or missing/invalid output gives zero for the
case; infrastructure failures are reported separately and require rerun.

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
