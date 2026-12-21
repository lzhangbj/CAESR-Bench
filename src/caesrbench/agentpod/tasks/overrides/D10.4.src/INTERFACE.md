# Interface — D10.4

Read TASK.md for the goal and physical boundaries; RUNTIME.md defines the actual workspace, tools and completion rules. SDK end_episode or local helpers never replace caesrbench-submit. Public inputs live under /public; all generated files belong under /work. The supplied runtime is already installed.

Background processes keep running across commands until you stop them or the session ends; stop any that could still write the submission before submitting. Keep local worlds, or a loopback server and client, in one Python invocation and close them before exit. Save results/checkpoints to /work to reuse across commands.

## Your copy of the simulator

```sh
cp -r /public/sdk /work/submission/sim     # edit the numbers/code in this copy
```

```python
import sys
sys.path.insert(0, '/work/submission')     # your copy is the package "sim"
from sim.session_v3 import Session         # /public/sdk stays importable as "sdk"
```

Every world is built from the source as it is when the module is imported; start a new Python
process (or a fresh import under another package name) after editing. Numba caches compiled
functions by file: when one file is imported under two different package names, give each process its
own NUMBA_CACHE_DIR.

## Local session and renderer

```python
import json
from pathlib import Path
from sim.session_v3 import Session
s = Session()  # 2 s physical settling; fixed wall-clock deadline
controls = json.loads(Path('/public/sequence_01/controls.json').read_text())
s.execute(controls['actions'])
s.rewind(90)   # control-frame index; discard future history
s.reset()      # rebuild and settle from the same source and payload; preserves deadline
print(s.get_time())
```

For another known payload, construct Session(payload=tuple(controls['payload'])).
State snapshots are local data, never target telemetry. `execute` validates the
whole action batch before advancing; a timeout/error during an action stops work
and may leave an incomplete local action (rewind to a saved frame to recover).
The external supervisor owns the authoritative monotonic deadline.

```python
from sim.render_client import Renderer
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
comparisons.

## Calls the evaluation uses (keep them)

The evaluation imports your directory /work/submission/sim as the Python package `sdk` (only files
inside it; relative imports such as `from . import tire` work; the runtime's own packages such as
numpy, numba and mujoco are available) and uses only these calls, with these meanings:

```python
from sdk import model_v3
v = model_v3.Vehicle(payload=(mass_kg, x_m, y_m))   # known payload of the sequence
v.settle()                       # 2 s with brakes applied ([0, 0, 1]), then time set to zero
v.step([drive_Nm, steer_rad, brake_fraction])   # one physics step of 1/1500 s; 50 steps per 30 Hz control
s = v.snapshot()                 # s['body_position']: (nbody, 3) world positions in m
                                 # s['body_rotation']: (nbody, 9) row-major world rotation matrices
v.model.body(name).id            # for 'chassis', 'wheel_FL', 'wheel_FR', 'wheel_RL', 'wheel_RR'
```

Before the first action and after each 30 Hz control, it records the world positions of points
fixed to the chassis and of the four wheel centres. Each test sequence runs in its own process
with a wall-time limit of about 5 times what the original simulator needs for it (at least 60 s);
keep the simulation speed comparable to the original.

## Checking the package

```sh
public-check
```

It checks /work/submission/sim as caesrbench-submit does (directory of regular files, no links, at
most 64 files and 8 MiB, only `.py` files, `__init__.py` and `model_v3.py` present, every `.py` file
compiles). It does not run your code or report accuracy.
