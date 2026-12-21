# Interface — D10.2

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK finish/end_episode/Session.finalize never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep local worlds, or a loopback server and client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands. Service commands below describe service options; coordinate both ends within one command, or use a provided local_test helper.

## Local replay

```sh
python -m caesrbench.tasks.d10_2_sweeper_v5.cli replay --sequence s01 --output /work/local-replay --render-every 25
```

## Actuation and timing

Commands are left wheel, right wheel, brush angular-speed targets in rad/s,
bounded by ±[5,5,20]. Positive equal wheels move along body +x; unequal wheels
turn; negative equal wheels reverse. World-sideways motion requires turning,
not a direct lateral force. Coordinate convention is right-handed, world +z up.
All motor commands act through finite torques and published lag, never direct
velocity assignments. Brush PI gains are Kp=.09 and Ki=.65, integral clamp ±.3,
conditional anti-windup; torque authority and lag are public model parameters.
Commands need not equal realized speeds. Full equations are in `world.py`.
MuJoCo 3.3.2, implicitfast, 1 ms physics step; 20 ms control/sample interval.

Only target RGB is provided: no target depth, masks, poses, camera-world paths,
forces, contact labels or numeric trajectories. Own local hypothetical states
are freely inspectable. Local experiments and parameter fitting are permitted.

## Reset and local state

`World.reset()` restores the fixed initial state and controller integral;
`rewind(n)` restores completed control steps, motor, solver and PI state.
Edits discard old history. None refunds the fixed deadline. Observation is
paused; execute returns only the final actual observation. The outer runner
must enforce the trusted deadline; this SDK clock alone is not an isolation boundary.

## Hypothesis parameters

The replay CLI accepts --parameters /work/hypothesis.json (a mapping of schema field names to values) and --actions /work/actions.npz (an actions array of shape N×3). Omit --render-every for physics-only diagnostics. Local observe uses the supplied GPU renderer.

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
