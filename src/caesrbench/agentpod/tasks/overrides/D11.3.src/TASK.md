# D11.3 — Bottle and screw cap in two hands: match the hidden world

## 1. Objective

A live changed world (the hidden target) differs from the supplied public simulator in one or more numeric physical quantities. Which quantities and how many are not given. Choose experiments in the live target, find out how it differs, and modify a copy of the public simulator package so that it behaves like the hidden world. Submit the modified simulator package. Completing a manipulation and using fewer actions earn no additional credit; only how closely your simulator reproduces the hidden world's motion affects the score. Detailed scoring equations and constants are private. Public checks establish format only, not accuracy. The hidden target provides one continuous trajectory. Reset is disabled server-side; a reset request returns reset_disabled without changing state, tick, episode, counters or deadline and does not itself close the session. Local simulator experiments may still reset. Reconnecting, end_episode and finish never create a fresh hidden trajectory.

Use the available time and resources to produce the most accurate simulator you can under the public evaluation criteria. Use only the permitted evidence, observations and feedback. Missing hidden accuracy feedback does not remove the objective to improve.

A valid format or passing interface check is only a starting point. Build a
complete candidate early, compare and improve candidates using permitted local
experiments, and preserve your best valid version. Continue while further work
reasonably promises meaningful improvement and enough time remains to finalize.
Candidate files can be saved; this does not permit restoring a hidden trajectory.
No extra explanation
file or output field is required. Reserve time to validate, package and explicitly
submit your selected candidate before the fixed deadline.

## 2. Provided information

The complete executable public simulator source (`/public/src/caesrbench/tasks/d11_3_bottle_task/`, with its model files `scene.xml`, meshes, `model.json` and the native force law `contact_native.cpp` in the same directory), actuator laws, initial state and camera calibration are supplied. interface.json describes the controls and observations. A separately isolated changed world is available through the task FileClient. Target values, files and internal state are private.

Use evidence_manifest.json for the public input index. Source and assets remain fully available.

## 3. Physical boundaries

The robots, their controls, the cameras, the initial state and the numerical integration settings are the same in the hidden world. The hidden world is built by the same code with some numbers changed.

## 4. Available capabilities

Inspect, run and edit local copies of the public simulator. Use the task FileClient for the live target. Hidden target reset, rewind and state/parameter injection are forbidden. Local state is inspectable; target internal state is not. Finish/end_episode are SDK operations, not final submission.

INTERFACE.md contains SDK operations, controls, observations and runnable local examples. No correctness feedback is available.

## 5. Submission

Copy the public simulator package to **/work/submission/sim/** (the files of `/public/src/caesrbench/tasks/d11_3_bottle_task/` directly in that directory: `world.py`, `physics.py`, `native.py`, `scene.xml`, the meshes, ... with `__init__.py`), modify it so that it behaves like the hidden world, and submit it. Only `/work/submission/sim/` is evaluated.

Frozen calls (keep them working; everything else in the package may change):

- the package is imported as a Python package from an arbitrary directory under an arbitrary package name, so imports inside it must stay relative (`from .physics import ...`); it may import only the Python standard library, `numpy`, `scipy` and `mujoco` from the supplied runtime, plus its own modules, and it must find its own model files relative to its own directory (as the public package does);
- `world.World(render=False)` constructs the world in its initial state with no other argument;
- `World.step(action)` advances one action (46 joint targets, 0.05 s), exactly as in the public package;
- `World.model` and `World.data` are the MuJoCo model and data of the world; the bodies named `bottle`, `cap` and the shell segments `wall_<ring>_<sector>` must exist; their positions and orientations (`data.xpos`, `data.xmat` of these bodies) are read after every action;
- `World.close()` releases the world.

The public package compiles its native force law `contact_native.cpp` with the runtime's `g++` on first use (`native_build.py`); an edited `.cpp` in your package is compiled the same way in the evaluation environment, before the timed sequences. The evaluator imports your package in a fresh offline environment, without rendering, and runs it.

At submit time only the package files are checked: total size, file types (the file types of the public package), and Python syntax. Nothing is run at submit time, so test your package yourself before submitting: copy it, import it from a different directory, construct `World(render=False)` and step it.

Use the **public-check** command to check the package in its final location. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.

Every evaluation sequence has a wall-time limit of about 5 times what the unmodified public simulator needs for it; a simulator made much slower will time out, and a timed-out sequence scores zero.

Scoring in words: after the session, your simulator is run on robot action sequences you have not seen, and the motion of the bottle, the cap and the bottle wall is compared with the hidden world's motion under the same actions. Closer is better. An unmodified public simulator scores near the bottom. A simulator that fails, raises an error or produces non-finite states on a sequence scores zero for that sequence.


## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission/sim is submitted automatically once; it must still pass the format check to count.
