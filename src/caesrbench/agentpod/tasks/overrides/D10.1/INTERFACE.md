# Interface — D10.1

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK finish/end_episode/Session.finalize never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep local worlds, or a loopback server and client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands. Service commands below describe service options; coordinate both ends within one command, or use a provided local_test helper.

## Minimal SDK use

```python
from caesrbench.tasks.d10_1_workbench.replay import replay_record
result = replay_record('/public/records/01')  # local hypothesis only
```

## Controls, calibration and replay


Controls are held for 0.02 s per row; six joint-position targets are radians.
The seventh column is the gripper position command in [0,255]. The optional eighth
is the angular fixed-tendon generalized drive cap in [0,5] N m, not fingertip force.
The supplied controls all have eight columns. The controller law, gains, limits
and compensation are specified by the original model and runtime source.

Integration step: 0.0005 s. Each camera: 960 x 720 lossless RGB at 50 fps.
Use frame_times.npy: frame 0 is at 0.01 s. Frame k is at 0.01 + 0.02*k s.
Records 01/02 contain 450 frames per view; record 03 contains 500. Each row of
commands is one executed interval; no extra endpoint command is executed.
Old/new share cameras, times and control arrays. A fixed mount is not a fixed
world pose for the wrist camera; its installation is public, its target trajectory
is not supplied. No depth or numeric target sensor channels are provided.

Configuration drawer_ballast_kg installs a rigid steel plate of width 0.40 m
and length 0.30 m. Its thickness is mass/(0.40*0.30*7870), using steel density
7870 kg/m3. Two visible clamps each weigh 0.08 kg. Record 01 uses 40 kg and
record 02 uses 1 kg. Loose tools are placed on the tabletop by the public reset
recipe to avoid intersection with the plate. Both worlds use exactly the same
record construction. Initial settling is included in the recorded controls.

The source uses SI units: lengths m, masses kg, time s, angles rad, forces N,
torques N m. Viscous joint coefficients have force or torque times seconds per
metre or radian; friction coefficients are dimensionless. Read the complete
source for each field definition and any actuator transmission convention.


## Original-world SDK

For direct Client use, explicitly select timestep=0.0005 and the record reset/configuration;
replay_record already reads these settings from record.json.
Client offers execute/observe/inspect/reset/rewind/edit/get_time. Local state
inspection is allowed. execute accepts 1–1000 actions at a time, with six joint
position targets, gripper command and optional drive cap. edit rebuilds local
hypotheses from the convenience dictionary; you may also edit complete source
or XML for other hypotheses. All original model data remain available.

`replay_record` replays a supplied record locally and can render selected frames.
Reset and rewind affect only the local hypothesis. New clients do not renew the
outer development deadline. Do not mistake local state arrays for target observations.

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
