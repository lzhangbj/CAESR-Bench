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
c.reset()                      # restarts physical history at t=0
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

## Calls the evaluation uses (keep them)

The evaluation imports your directory /work/submission/sim as one Python package (only files
inside it; its modules import each other relatively, e.g. `from .model import World`; the
runtime's numpy, scipy and mujoco are available), compiles `rollout.cpp` through
`native.library()` with g++ into a fresh `$TMPDIR` as the package does now, and per sequence calls:

```python
w = model.World(fingers=3, fixture='object', dt=0.0001,
                object_kind=kind, object_mass=mass, object_yaw=yaw_degrees)   # kind 'teapot' or 'figurine'
r = native.rollout(w, controls, 400)     # controls: (steps, 9) float64, one row per 0.0001 s step
```

`controls` columns are pump, fill_0..2, vent_0..2, stage_x, stage_z as above. The result must
keep `r['tips']` with shape (rows, 3, w.n, 3) (world positions of the `tip_<finger>_<link>` sites)
and `r['qpos']` with shape (rows, nq), one row at the start and one after every 400 steps;
`w.n` and the `object_free` joint (`w.model.joint('object_free')`, `w.model.jnt_qposadr`) are
read to locate the object's position and quaternion in `qpos`. Everything else may be edited.

## Submission check

```sh
public-check
```

It checks /work/submission/sim as caesrbench-submit does (structure and Python syntax). It does not run your simulator or report accuracy.
