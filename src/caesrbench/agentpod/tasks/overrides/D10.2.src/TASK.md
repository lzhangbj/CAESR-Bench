# D10.2 v5.0 — Make the simulator reproduce the changed sweeping world

## 1. Objective

The changed world differs from the original world in one or more numeric physical quantities; which quantities and how many is not given. Modify the supplied simulator source so that it reproduces the changed world, and submit the modified simulator package. The evidence is fixed paired original/changed RGB; there is no live target access. Only how closely your simulator's motion matches the changed world affects the score; there are no efficiency points. Detailed scoring equations and constants are private. Public checks establish packaging and Python syntax only, not hidden accuracy.

Use the available time and resources to produce the most accurate simulator you can under the public evaluation criteria. Use only the permitted evidence, observations and feedback. Missing hidden accuracy feedback does not remove the objective to improve.

A valid package or passing check is only a starting point. Build a complete candidate early, compare and improve candidates using permitted local experiments, and preserve your best valid version. Continue while further work reasonably promises meaningful improvement and enough time remains to finalize. Candidate files can be saved; this does not permit restoring a hidden trajectory.
No extra explanation file is required. Reserve time to validate, package and explicitly submit your selected candidate before the fixed deadline.

## 2. Provided information

S01, S02 and S03 are independent experiments in the SAME original world and
SAME changed world. The changed physical quantities and their current values are
shared across all three sequences. Submit ONE simulator for the entire task, not
separate answers per sequence.

The robot's starting position and heading intentionally differ BETWEEN sequences.
These poses and the controls are known experimental inputs, NOT hidden changes.
The nominal debris layout and geometry are shared. Each old/new pair uses the SAME
sequence-specific starting pose, control commands, timing and reset construction.
Each sequence starts from its own reset; it does not continue from the preceding
sequence's final state.

| Sequence | Robot initial x (m) | y (m) | yaw (rad) |
| --- | --- | --- | --- |
| s01 | -0.70 | 0.08 | 0 |
| s02 | 0.82 | -0.43 | pi |
| s03 | -0.60 | -0.58 | pi/2 |

These are construction poses before the disclosed 0.6 s physical settling.
Settling uses the world's physical properties; resulting settled states may
therefore differ between old and changed worlds. That is a consequence of the
same physical changes, not an extra unknown initial-state change.

Replay each candidate simulator with the matching sequence setup
(`World("s02")` or CLI `--sequence s02`). One simulator should explain all three
changed-world recordings. Do not interpret differences between S01 and S02 alone
as evidence of a change; compare each old/new pair under its matching known setup,
then combine evidence.

There are three paired original/changed recordings, one body-mounted RGB view
per world. Each MP4 is 10 s (500 frames at 50 Hz), totaling 30 s per world.
Frames sample simulation times 0 to 9.98 s, with the last frame held for .02 s.
Each pair uses identical commands, timing and reset construction. Commands run
on intervals [t,t+.02), followed by the next frame; no hidden intermediate reset.
`evidence/manifest.json` provides camera calibration, timestamps, filenames and
world/view mappings. All initial positions, orientations and 0.6 s settling are
in the executable original model. There is no live changed-world connection.

Use evidence_manifest.json for the public input index. The simulator source and assets are fully available in `/public/caesrbench/tasks/d10_2_sweeper_v5/`.

## 3. Physical boundaries

The scene has ten densely scattered rigid objects with distinct compound collision
shapes, fixed four-sided walls and a differential-drive sweeper. The brush is
15 reduced bristle strands in three fans; each strand has four thin colliding
capsules and four planar bending joints, with shared stiffness and damping.
The nominal bristle lower surface is 3.2 mm above the floor (hub center 16 mm,
strand center 6 mm, strand radius 2.8 mm). The low open-ring object is 20 mm
tall, so its collision geometry overlaps the brush sweep in height.
Stiffness tapers by [1,.85,.70,.55] along a strand. This is planar articulated
bristle-bundle elasticity, not continuum fibres or dust/suction simulation.
There is no bristle/bristle self-contact. The brush has no phase marker.
The chassis shell, tires and casters have physical collision geometry; covers,
trim and the room outside the physical enclosure are visual-only. Shape geometry, strand count, joint
axes/limits, lighting, camera, gravity, solver and reset layouts are fixed.
The changes are among the physical quantities of the world (such as masses,
stiffness, damping, motor dynamics and friction); shapes, layout, strand count,
joint axes/limits, camera, gravity, solver settings and the sequences' starting
poses and controls are not changed.

## 4. Available capabilities

Inspect, copy, edit and simulate the complete original world; compare local hypotheses with the supplied RGB. Local reset and rewind are permitted. No new target observations, target client, private truth, maintainer solutions or review Sites are available.

INTERFACE.md contains SDK operations, controls, observations and runnable local examples. No correctness feedback is available.

## 5. Submission

Copy the simulator package `/public/caesrbench/tasks/d10_2_sweeper_v5/` (the whole directory, including `assets/`) to **/work/submission/sim/**, modify the copy so that it reproduces the changed world, and submit it. Any file of the package may be edited, but these calls must keep working with the same signatures, because the evaluation uses only them:

- `world.World(sequence)` with `sequence` one of `"s01"`, `"s02"`, `"s03"` (construction pose; reset and the 0.6 s settling happen inside, as in the original);
- `World.step(action)`: one 20 ms control interval; `action` = left wheel, right wheel, brush speed targets in rad/s;
- `World.model` and `World.data`: the MuJoCo model and data (`model.body(name).id`, `data.xpos`, `data.xmat`) of the bodies `brush` and `object_A` .. `object_J`;
- `World.close()`.

The package is imported from `/work/submission/sim/` as a package on its own (its relative imports such as `from .model import ...` must resolve inside it); keep it self-contained and do not rely on files outside it.

Scoring: our runner imports your package in a fresh offline environment, runs it on action sequences you have not seen (starting from the three construction poses above), without rendering, and compares the motion of points on the brush hub and on the debris objects with that of the changed world. Closer is better; an unmodified simulator scores near the bottom of the scale. A simulator that fails on a sequence, raises, returns non-finite values or changes the body set scores zero for that sequence. Every evaluation sequence has a wall-time limit of about 5 times what the original simulator needs for it (never less than one minute); a simulator made much slower times out on that sequence and scores zero for it.

What is checked at submit time: the directory exists and is not a link, only regular files (no links), at most 64 files and 8 MiB, file types of the original package only (`.py`, `.png`, `.txt`), the files `__init__.py`, `model.py` and `world.py` present, and every `.py` file is valid Python syntax. Nothing is imported or run at submission; there is no correctness feedback.

Use the **public-check** command to check the package in its final location. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.

## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once; it must still pass the submission check to count.
