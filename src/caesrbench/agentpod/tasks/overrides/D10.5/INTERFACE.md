# Interface — D10.5

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK finish/end_episode/Session.finalize never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep local worlds, or a loopback server and client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands. Service commands below describe service options; coordinate both ends within one command, or use a provided local_test helper.

## Local replay

```sh
python -m caesrbench.tasks.d10_5_softgripper_v5.sdk --sequence s01 --seconds 1 --output /work/replay --blender /opt/blender/blender --view wrist
```

## Local SDK

```python
from caesrbench.tasks.d10_5_softgripper_v5.sdk import Client
c = Client('s01')
c.execute(1.0)                  # supplied sequence; final state only
c.checkpoint('before')
c.execute(.2)
state = c.inspect()             # only this LOCAL hypothesis's numeric state
c.rewind('before')              # mechanical, gas, valves, warm-start, bookkeeping
c.edit({'supply.pump_gain': 1.1}) # rebuilds at t=0; invalidates old checkpoints
c.reset()                      # preserves edits; restarts physical history
```

`execute(seconds, controls=None)` requires a positive integer multiple of dt.
It clips at the sequence's 10-second endpoint and reports the actual executed
step count. Controls may be one constant 9-value row or one row per requested
step: pump, fill_0..2, vent_0..2 in [0,1], stage_x in [-0.08,0.08] m, stage_z in
[0,0.08] m relative to its initial mount. Coordinates: z up, x along the carriage,
y transverse; finger IDs start at +x then advance counterclockwise around +z.
The carriage uses finite ±40 N servos, not kinematic position overrides.
`observe(directory, blender=..., view='wrist'|'oblique')` saves final RGB and
fixed calibration; `render_jobs()` exports only local render geometry.
Failed integration invalidates that local world: reset before continuing.

## Fixed solver refresh and passive observation

The discrete simulator performs an additional full MuJoCo forward solve after
every **400 physics steps (0.04 s)** on an absolute simulation-step grid. This
fixed refresh cadence is part of the disclosed numerical model and is shared by
original, changed and local worlds. It does not depend on execute batch size,
RGB requests or numeric sampling. Intermediate observations update Cartesian
kinematics only. Contact summaries describe the most recent solved contact state.
Reset starts the same phase; rewind restores the simulation time and integrator
state. This explicitly preserves the evidence-generation numerical trajectory
while removing the earlier SDK's accidental output-stride dependence.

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
