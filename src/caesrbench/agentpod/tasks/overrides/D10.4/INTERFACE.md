# Interface — D10.4

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK finish/end_episode/Session.finalize never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep local worlds, or a loopback server and client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands. Service commands below describe service options; coordinate both ends within one command, or use a provided local_test helper.

## Local session and renderer

```python
import json
from pathlib import Path
from sdk.session_v3 import Session
s = Session()  # 2 s physical settling; fixed wall-clock deadline
controls = json.loads(Path('/public/sequence_01/controls.json').read_text())
s.execute(controls['actions'])
s.rewind(90)   # control-frame index; discard future history
p = s.vehicle.p.copy()
p[2] = 1600.25
s.edit(p)      # atomically rebuild/settle; preserves deadline
s.reset()     # same parameters and payload; preserves deadline
print(s.get_time())
```

For another known payload, construct Session(payload=tuple(controls['payload'])).
State snapshots are local data, never target telemetry. `execute` validates the
whole action batch before advancing; a timeout/error during an action stops work
and may leave an incomplete local action (rewind to a saved frame to recover).
`submit(records)` validates and replaces a provisional answer; `finalize()` freezes
it. These methods are development conveniences; the external supervisor freezes
its own bytes and owns the authoritative monotonic deadline.

```python
from sdk.render_client import Renderer
s.export('/work/local.npz')
# Exact 4.5.3 binary; checks version and the renderer asserts it again.
with Renderer('/public', blender='/opt/blender/blender', cache='/work/render-cache',
              remaining=s.get_time) as r:
    files = r.render('/work/local.npz', frames=[0,30,60])
```

The renderer stays alive across calls and renders all three views at each selected
frame. Simulate alone by default. Cache keys hash trajectory, requested frames,
renderer, terrain and assets; changes invalidate cached images. Files contain
native mirror crops and camera calibration. Missing GPUs cause an explicit error
in the SDK; no silent slow CPU fallback. Use the same backend/settings for local
comparisons. Use the common check_submission.py entry described below.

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
