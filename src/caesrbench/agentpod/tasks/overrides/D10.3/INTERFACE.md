# Interface — D10.3

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK finish/end_episode/Session.finalize never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep local worlds, or a loopback server and client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands. Service commands below describe service options; coordinate both ends within one command, or use a provided local_test helper.

## Local replay

```sh
python -m sdk.client --experiment seq_01 --output /work/local-trial
```

## Local hypotheses

You may inspect, modify and simulate LOCAL models, author local controls, rewind
and render selected frames. There is NO live changed-world API, extra target
recording, correctness feedback, target pose/IMU/depth/mask/contact-label/actual
rotor-speed/wind trace. Local simulator outputs are hypothesis predictions.
Wind record time is [0,34] seconds; querying outside it raises an error. The
fixed spatial field decays to background wind away from its two local zones.

## Replay and rewind

sdk.model.World exposes reset(initial), snapshot() and restore(snapshot) for local hypotheses. Use sdk.client --parameters /work/hypothesis.json --experiment seq_02 --output /work/trial. The public experiments.json contains complete known resets and controls. For local frame rendering, append --render --frames 0,50,100. All outputs must be under /work. Use the provided Blender binary; its path is in RUNTIME.md.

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
