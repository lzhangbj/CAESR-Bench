# Interface — D12.3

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
`python3 -m caesrbench.tasks.d12_common.submission_runner --task D12.3`.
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

The complete original Go2-derived model, meshes, foot modules, static room,
controller, physics and renderer are provided. Authoritative local world:
caesrbench.tasks.d12_3_quadruped.world.World(parameters=None). It supports
step(action), observe(), reset(), rewind(n), set_parameters(values) and close().
Local rewind restores complete physics/firmware state for up to 250 steps and
branches history. Reset or parameter edits clear history; edits start a new
known initial state. No wall time is refunded. The source and local hypotheses may be changed during
development. Original assets include a single nominal assembly pose, not a
hidden trace. Local simulator state is inspectable. Hidden target state is not.

The fixed nominal walking/attitude controller uses its own ideal IMU and joint
encoders internally. It does not infer parameters or adapt gains. The program
receives no physical numeric sensors. Commands are eighteen values: forward
velocity, left velocity, yaw rate, height offset, forward/left body shift and
12 additive joint torque excitations, before real finite actuator limits.
Velocity commands are references, not promises of perfect tracking. Each action
advances 0.04 simulation seconds using 0.001-second physics and 0.005-second
firmware updates. Episodes end after exactly 250 control ticks (10 seconds).
Falls, slip and contacts do not create numeric event labels or stop batches.

Target feedback is only one rigid body-mounted forward RGB view at 960x720,
plus tick/time, command echo and execution/budget receipts. Camera calibration
is public. There is no depth, segmentation, pose, actual joint angle/torque,
contact, change mask, correctness feedback or selectable camera. Rendering uses
Blender exactly 4.5.3 LTS, Cycles GPU, GPU OpenImageDenoise, fixed seed, 64 samples,
no motion blur or stabilization. A simulator with no assigned GPU fails; there
is no CPU renderer fallback. Use the provided Blender binary described in RUNTIME.md.

The harness supplies FileClient with observe(), step(action), execute(actions),
end_episode(), get_time(), time_left() and finish(). observe(), step(action) and
execute(actions) each return the whole reply (a dict), not an image array;
execute takes 1..20 controls and its reply describes only the last completed
state. A successful reply (`ok` true) has the top-level keys `ok`, `observation`,
`requested_actions`, `executed_actions`, `episode_ended`, `total_actions`,
`resets`, `episode`, `tick` and `remaining_s`; a failed call returns `ok` false
with `error` and no `observation`. `observation` holds `tick`, `time_s`,
`applied_target` and `cameras`; the image array is
`reply['observation']['cameras']['ego']['rgb']`, a 720×960×3 uint8 array after
client decoding. The local World differs: its observe() returns the observation
dict itself (keys `tick`, `time_s`, `applied_target`, `cameras`; no `ok` or
`observation` level) and its step() returns nothing. There the image
`obs['cameras']['ego']['rgb']` is still an encoded payload
(`{'encoding': 'png/base64', 'data': ...}`); decode it with
`caesrbench.tasks.d12_3_quadruped.client.decode`.

```python
from caesrbench.tasks.d12_3_quadruped.file_client import FileClient
client = FileClient()  # with a target-session open (or inside the evaluated program)
reply = client.observe()  # a dict, not an image
assert reply['ok'], reply.get('error')
rgb = reply['observation']['cameras']['ego']['rgb']  # numpy uint8, shape (720, 960, 3)
```

The world pauses
between requests; time queries/observe do not advance physics. Retry a timed-out
request using retry_last() or the identical request_id and payload, never a new
action ID. Exact retries do not repeat execution. Responses are published as soon as simulation, rendering, encoding and packet writing complete. No artificial minimum response delay is added. Transport and all computation consume the existing wall-clock deadline. Infrastructure failures are reported separately; retries do not renew the deadline. The current whole-request compute ceilings are specified in the request-limit section above. Images contain no auxiliary metadata. Hidden reset is disabled. Each case has one trajectory of at most 250 ticks total;
end_episode stops further actions for the case. Local hypotheses may still reset. Hidden
rewind and snapshot restoration are rejected.

Each initiated target control tick costs one action, including an interrupted
tick. Hidden reset requests are rejected without advancing or restoring the world. Batches charge constituent initiated ticks;
malformed/rejected commands cost zero. Observe/time queries and local computation
have no action cost but consume wall time. Besides parameter-estimation accuracy, the action count affects the score as stated in TASK.md; reset counts are recorded. Timeout/crash/missing/malformed output scores zero for that case;
all five remain in the equal mean. Infrastructure failures require a rerun.

## Local rehearsal on your own hypothesis

After implementing and packaging your estimator, use:

```sh
python -m caesrbench.tasks.d12_3_quadruped.local_test --archive /work/estimator.zip --work /work/fresh-output --original /public --parameters /work/hypothesis.json
```

The output directory must be new. This helper owns its local service/program lifetime and deadline. It is a local development tool using your hypothesis, not a private evaluation endpoint.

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
