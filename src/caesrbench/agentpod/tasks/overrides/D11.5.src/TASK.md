# D11.5 — Make the simulator reproduce the changed rigid-object world

## 1. Objective

A live changed world differs from the supplied original simulator in one or more numeric physical
quantities. Which quantities and how many is not given. Choose experiments in the live changed
world, find out how it differs, and modify the simulator source so that it reproduces the changed
world. Submit the modified simulator package. Completing a manipulation and using fewer actions
earn no additional credit. The hidden target provides one continuous trajectory. Reset is disabled
server-side; a reset request returns reset_disabled without changing state, tick, episode,
counters or deadline and does not itself close the session. Local simulator experiments may still
reset; local rewind remains available where supported. Reconnecting, end_episode and finish never
create a fresh hidden trajectory.

Use the available time and resources to produce the most accurate simulator you can under the
public evaluation criteria. Use only the permitted evidence, observations and feedback. Missing
hidden accuracy feedback does not remove the objective to improve.

A valid package or passing structure check is only a starting point. Build a complete candidate
early, compare and improve candidates using permitted local experiments, and preserve your best
valid version. Continue while further work reasonably promises meaningful improvement and enough
time remains to finalize. Candidate files can be saved; this does not permit restoring a hidden
trajectory. No extra explanation file is required. Reserve time to validate, package and
explicitly submit your selected candidate before the fixed deadline.

## 2. Provided information

The complete executable original world (its source under
`/public/src/caesrbench/tasks/d11_5_rigid_object/`), geometry/assets, actuator laws, initial state
and camera calibration are supplied. interface.json describes the controls and observations. A
separately isolated changed world is available through the task FileClient. Its files and
internal state are private. The changed world starts from the same initial state as the original
simulator (the `INITIAL` state in `model.py`).

Use evidence_manifest.json for the public input index. Source and assets remain fully available.

## 3. Physical boundaries

The changes are among the numeric physical quantities of the model. The MuJoCo version, time
step, integrator and solver settings, the form of the contact equations, the robot and its
actuators, the cameras, the scene layout and the initial state are not changed.
Do not infer continuous-time or ideal point-contact dynamics in place of the supplied numerical
model.

## 4. Available capabilities

Inspect and edit local copies of the original simulator. Use the task FileClient for the live
target. Hidden target reset, rewind and state injection are forbidden. Local state is
inspectable; target internal state is not. Finish/end_episode are SDK operations, not final
submission.

INTERFACE.md contains SDK operations, controls, observations and runnable local examples. No
correctness feedback is available.

## 5. Submission

Copy the simulator package `/public/src/caesrbench/tasks/d11_5_rigid_object/` to
**/work/submission/sim/**, modify it there, and submit that directory. Any file of the package
may be edited, but these calls must keep working, because the evaluation runner uses them:

- the directory is imported as the Python package `sim` (equivalent to
  `sys.path.insert(0, '/work/submission'); import sim.world`), so keep imports inside the package
  relative;
- `sim.world.World(render=False)`: parameterless construction of the world in its initial state;
- `World.step(action)`: one action of eight numbers (seven joint position targets in radians and
  the full gripper aperture in metres), advancing the world by 0.05 s;
- `World.model` and `World.data`: the MuJoCo model and data, with a body named `specimen` whose
  position and orientation (`data.xpos`, `data.xmat`) are read after construction and after every
  action;
- `World.close()`.

The package must still find the robot assets under `/public/data/d11_5_rigid_object` (as the
original does). Rendering is not used in the evaluation.

At submit time only the structure is checked: a directory of regular files (no links), at most 64
files and 8 MiB, only the file types of the original package (`.py`), the files `__init__.py`,
`model.py` and `world.py` present, and valid Python syntax. Nothing is imported or run.

Scoring in words: after the session, your simulator is run on action sequences you have not seen,
and the motion of the specimen is compared with the motion of the changed world under the same
actions; the closer the motion, the higher the score. An unmodified simulator scores near the
bottom. A simulator that fails, raises, diverges or returns non-finite values on a sequence scores
zero for that sequence. Every evaluation sequence has a wall-time limit of about five times what
the original simulator needs for it (at least 60 s); a simulator made much slower will time out
and score zero for that sequence.

Use the **public-check** command to check the package in its final location. Then run
**caesrbench-submit** for acceptance; checking or writing files does not submit.

## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md
for the effective allowance, tools and resource limits. The caesrbench-time command is
authoritative. Explicitly submit before expiry; an accepted submission does not end development,
and the last accepted submission is evaluated. If nothing has been accepted when the session ends,
the current content of /work/submission is submitted automatically once; it must still pass the
structure check to count.
