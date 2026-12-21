# D10.1 — Changed physical workbench, simulator-source form

## 1. Objective

Some numeric physical quantities of the changed world differ from the original world (one or more; the number is not given). Find them from the fixed paired original/changed RGB recordings and edit a copy of the supplied simulator source so that it behaves like the changed world. You submit the modified simulator package itself. One modified simulator must explain all sequences; there is no live target access. Only how closely your simulator reproduces the hidden changed world's motion affects the score; there are no efficiency points. Detailed scoring equations and constants are private. Public checks establish packaging and syntax, not hidden accuracy.

Use the available time and resources to produce the most accurate simulator you can under the public
evaluation criteria. Use only the permitted evidence, observations and feedback. Missing hidden
accuracy feedback does not remove the objective to improve.

A valid package or passing interface check is only a starting point. Build a
complete candidate early, compare and improve candidates using permitted local
experiments, and preserve your best valid version. Continue while further work
reasonably promises meaningful improvement and enough time remains to finalize.
Candidate files can be saved; this does not permit restoring a hidden trajectory.
No extra explanation
file is required. Reserve time to validate, package and explicitly
submit your selected candidate before the fixed deadline.

## 2. Provided information

- The complete executable original simulator source under `src/` (the package
  `src/caesrbench/tasks/d10_1_workbench`; the physical quantities of the original world are
  the numbers written in its modelling code) and the robot, gripper and visual assets under
  `artifacts/`.
- Three recorded control sequences under `records/01`, `02` and `03`, lasting
  9, 9 and 10 physical seconds. The total is 28 seconds.
- For each sequence: `commands.npz`, `reset.json`, `configuration.json`,
  `record.json`, `cameras.json`, `frame_times.npy`, and paired `old/` and `new/`
  RGB recordings from `inspection` and `wrist` cameras. The recordings named "old"
  show the original world; those named "new" show the changed world.
- A local simulator SDK and runtime instructions in `INTERFACE.md` and `RUNTIME.md`.

Each old/new pair executes identical commands with identical timing and the same
public initialization recipe. The two cameras record the same execution; twelve
video files represent three paired control sequences, not twelve experiments.
The initial settling interval is included in the controls and duration. There is
no unrecorded warm-up or intermediate reset. Different sequences can have
publicly declared configurations; these are identical within each pair.

The recordings are fixed target evidence. There is no new-world query API.
You receive no target poses, velocities, force traces, contact labels, depth,
segmentation or frame-by-frame wrist-camera world poses. Commands are desired
inputs, not measurements of actual motion. Mount calibration and original-model
values are public information, not additional target measurements.

Use evidence_manifest.json for the public input index. Source and assets remain fully available.

## 3. Physical boundaries

The changed world uses the same model equations and structure as the original; it
differs only in some of the numeric physical quantities written in the modelling code.
The changes are among the physical quantities of the model; geometry, layout, cameras,
image encoding, numerical integrator settings, the supplied commands and the
initialization recipes are not changed. You may edit these locally for investigation, but doing so does not
change the supplied target evidence. Inspect the original source for units and
definitions; the model's engineering approximations are authoritative.

## 4. Available capabilities

Inspect, copy, edit and simulate the complete original world; compare local hypotheses with the supplied RGB. Local reset and rewind are permitted. No new target observations, target client, private truth, maintainer solutions or review Sites are available.

INTERFACE.md contains SDK operations, controls, observations, the calls the evaluation uses and runnable local examples. No correctness feedback is available.

## 5. Submission

Copy the public simulator package and edit your copy: `cp -r /public/src/caesrbench/tasks/d10_1_workbench /work/submission/sim`, then change the numbers (or code) in **/work/submission/sim/** so that it simulates the changed world. The submission is that directory: a modified copy of the public package.

How it is evaluated: in a fresh container without network, with the same runtime and the same robot and gripper assets, your package is imported on its own and run on action sequences you have not seen (arm, gripper and drive-cap command profiles of the same kind as the supplied ones, each a few seconds long, with publicly declared scene configurations and reset recipes), each from the simulator's own reset. The recorded positions of points fixed to the drawer, lid, latches, tray, loose tools, staging block and gripper finger pads are compared with those of the hidden changed world under the same actions. Closer trajectories score higher; an unmodified copy of the original simulator scores near the bottom; a sequence on which your package fails, raises, diverges, gives non-finite or misshaped output, or exceeds its wall-time limit scores zero for that sequence. Every evaluation sequence has a wall-time limit of about 5 times what the original simulator needs for it (at least 60 seconds); a simulator made much slower times out. The task score is the mean over the sequences. Keep the calls listed in INTERFACE.md ("Calls the evaluation uses") working with the same signatures and meanings.

What is checked when you submit (nothing is run): /work/submission/sim is a directory with only regular files (links are not accepted), at most 64 files and 8 MiB in total, only `.py` files, including `__init__.py`, `model.py` and `runtime.py`, and every `.py` file compiles with the runtime's Python 3.12 (syntax only; `__pycache__` is ignored). Other files in /work/submission are ignored.

Use the **public-check** command to run the same checks on /work/submission/sim. It reports packaging and syntax errors only, never correctness. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.


## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once; it must still pass the submission check to count.
