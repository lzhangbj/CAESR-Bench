# D10.3 v3 — Aircraft in shared random wind, simulator-source form

## 1. Objective

Some numeric physical quantities of the changed world differ from the original world (one or more; which and how many is not given). Find them from the fixed paired original/changed RGB recordings and edit a copy of the supplied simulator source so that it behaves like the changed world. You submit the modified simulator package itself. One modified simulator must explain all sequences; there is no live target access. Only how closely your simulator reproduces the hidden changed world's motion affects the score; there are no efficiency points. Detailed scoring equations and constants are private. Public checks establish packaging and syntax, not hidden accuracy.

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

The same unknown changes apply across all supplied sequences. Submit one
simulator explaining all old/new pairs, not a separate simulator for each sequence.

Sequence-specific starting poses/headings, object or payload configurations and
control schedules disclosed in this task and its public records are known
experimental inputs. Differences in these settings BETWEEN sequences are not
additional hidden changes and must not be built into the simulator as changes.
Use each sequence's published setup and reset/settling procedure when replaying
candidate simulators. Match old and new recordings within the same sequence;
each pair uses the same known setup and commands.

Identical construction and inputs need not produce identical settled states,
motion, deformation, slip or body-mounted camera world trajectories after the
physical quantities change. These differences are outcomes to analyze from RGB,
not extra independent unknown initial-state or camera-setting changes. No target
numeric states or explanation of individual observed differences is supplied.


There are three pairs (8, 10, 10 simulated seconds), one rigid onboard camera.
Each old/new pair has exactly the same reset, rotor target commands, timestamps
and frozen random wind record. PNG frames at 50 Hz are authoritative; MP4 copies
include the final frame, so actual video durations total 28.06 seconds per world.
Wind has irregular nonperiodic three-dimensional gusts. It is a public exogenous
spatial/time field, NOT telemetry of the new aircraft. Different flight paths
sample different local wind. The record is never resampled during replay.

Use evidence_manifest.json for the public input index. The simulator source (`/public/sim`), the rendering bridge and its assets (`/public/sdk`) remain fully available.

## 3. Physical boundaries

The complete old world, geometry, camera, controls and environment are public.
No appearance, camera, wind or contact-material property changes. The changed
world differs from the original in one or more numeric physical quantities of
the aircraft; which and how many is not given. The simulator source has no list
of adjustable quantities: every number in it is part of the original model.

Commands specify four motor target speeds in rad/s. Motor response, thrust,
reaction torque, gravity and distributed drag produce motion. Original-world
control authoring used a nominal planner/controller; its output is frozen and
replayed open loop in BOTH worlds. No stabilizer or target-aware corrections
are used during replay. A collision, drift, ground impact or inversion is a
valid outcome. The public contact model simulates a protected rigid aircraft,
with no permanent rotor damage. Decorative surface marks are noncolliding.
Contacts do not stop/reset the recording or change the requested commands.
A disclosed contact interlock latches on the first penetrating airframe contact
and disables motor power until reset: actual speeds decay under the motor
response law. This same actuator rule applies to BOTH worlds. There is no damage
change and no state/trajectory correction.

Coordinate convention: world z up; body x forward/y left/z up; quaternion wxyz.
Initial linear velocity is world-frame, angular velocity body-frame. Camera
calibration contains only body extrinsics, not target world poses. Model timing,
reset state, motor state and wind origin are explicit in experiments.json.

Visual revision: warehouse yard v1. Public CC0 assets and provenance are in sdk/assets. Powered by Poly Haven. Trees use simplified trunk/crown collision proxies; leaves, shallow surface trim, grass and distant scenery are static visual detail. Both worlds share identical artwork and lighting. Vegetation does not encode wind through animation.

## 4. Available capabilities

Inspect, copy, edit and simulate the complete original world; compare local hypotheses with the supplied RGB. Local reset and rewind are permitted. No new target observations, target client, private truth, maintainer solutions or review Sites are available.

INTERFACE.md contains the simulator calls, controls, observations and runnable local examples. No correctness feedback is available.

## 5. Submission

Copy the public simulator package and edit your copy: `cp -r /public/sim /work/submission/sim`, then change the numbers (or code) in **/work/submission/sim/** so that it simulates the changed world. The submission is that directory: a modified copy of `/public/sim`.

How it is evaluated: in a fresh container without network, with the same runtime, your package is imported on its own and run on rotor-command sequences you have not seen (some similar to the public experiments, some under new conditions: other starting poses, wind time origins, amplitudes and timing; a few seconds each), each from a reset to a known initial state. The wind is part of each sequence: the evaluation writes the public wind record (identical to `/public/wind_record.json`) as `wind_record.json` into a copy of your package and passes each sequence's wind time origin through `reset`, so every simulator sees the same wind. The recorded positions of points fixed to the aircraft body (the rotor hubs and the body centre) are compared, frame by frame, with those of the hidden changed world under the same commands. Closer trajectories score higher; an unmodified copy of the original simulator scores near the bottom; a sequence on which your package fails, raises, diverges, gives non-finite or misshaped output, or exceeds its wall-time limit scores zero for that sequence. Every evaluation sequence has a wall-time limit of about 5 times what the original simulator needs for it (at least 60 seconds); a simulator made much slower will time out. The task score is the mean over the sequences. Keep the calls listed in INTERFACE.md ("Calls the evaluation uses") working with the same signatures and meanings.

What is checked when you submit (nothing is run): /work/submission/sim is a directory with only regular files (links are not accepted), at most 64 files and 8 MiB in total, only `.py` and `.json` files, including `__init__.py` and `model.py`, and every `.py` file compiles with the runtime's Python 3.12 (syntax only; `__pycache__` is ignored). Other files in /work/submission are ignored.

Use the **public-check** command to run the same checks on /work/submission/sim. It reports packaging and syntax errors only, never correctness. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.


## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once; it must still pass the submission check to count.
