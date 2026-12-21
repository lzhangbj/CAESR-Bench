# D10.2 v5.0 — Diagnose the changed sweeping world

## 1. Objective

Infer the changed scalar physical field identities (one or more; the number is not given) and their current values from fixed paired original/changed RGB. One shared diagnosis must explain all sequences. Identification and value accuracy are the objective; there is no live target access. Aim to estimate every required field as accurately as possible. Only parameter-estimation accuracy affects the score; there are no efficiency points. Detailed scoring equations and constants are private. Public checks establish format and execution compatibility, not hidden accuracy.

Use the available time and resources to produce the most accurate diagnosis or
reusable estimator you can under the public evaluation criteria. Use only the
permitted evidence, observations and feedback. Missing hidden accuracy feedback
does not remove the objective to improve.

A valid format or passing interface check is only a starting point. Build a
complete candidate early, compare and improve candidates using permitted local
experiments, and preserve your best valid version. Continue while further work
reasonably promises meaningful improvement and enough time remains to finalize.
Candidate files can be saved; this does not permit restoring a hidden trajectory.
No extra explanation
file or output field is required. Reserve time to validate, package and explicitly
submit your selected candidate before the fixed deadline.

## 2. Provided information

S01, S02 and S03 are independent experiments in the SAME original world and
SAME changed world. The identities AND current values of the changed
physical fields are shared across all three sequences. Submit ONE diagnosis
for the entire task, not separate answers per sequence.

The robot's starting position and heading intentionally differ BETWEEN sequences.
These poses and the controls are known experimental inputs, NOT hidden changes
and NOT fields to diagnose. The nominal debris layout and geometry are shared.
Each old/new pair uses the SAME sequence-specific starting pose, control commands,
timing and reset construction. Each sequence starts from its own reset; it does
not continue from the preceding sequence's final state.

| Sequence | Robot initial x (m) | y (m) | yaw (rad) |
| --- | --- | --- | --- |
| s01 | -0.70 | 0.08 | 0 |
| s02 | 0.82 | -0.43 | pi |
| s03 | -0.60 | -0.58 | pi/2 |

These are construction poses before the disclosed 0.6 s physical settling.
Settling uses the world's physical parameters; resulting settled states may
therefore differ between old and changed worlds. That is a consequence of the
same physical changes, not an extra unknown initial-state change.

Replay each candidate parameter hypothesis with the matching sequence setup
(e.g. `World(values, sequence="s02")` or CLI `--sequence s02`). One common set
of field edits should explain all three changed-world recordings. Do not
interpret differences between S01 and S02 alone as evidence of a changed field;
compare each old/new pair under its matching known setup, then combine evidence.

There are three paired original/changed recordings, one body-mounted RGB view
per world. Each MP4 is 10 s (500 frames at 50 Hz), totaling 30 s per world.
Frames sample simulation times 0 to 9.98 s, with the last frame held for .02 s.
Each pair uses identical commands, timing and reset construction. Commands run
on intervals [t,t+.02), followed by the next frame; no hidden intermediate reset.
`evidence/manifest.json` provides camera calibration, timestamps, filenames and
world/view mappings. All initial positions, orientations and 0.6 s settling are
in the executable original model. There is no live changed-world connection.

Use evidence_manifest.json for the public input index. Source and assets remain fully available. Field definitions are in field_contract.json; SDK/control metadata is also in interface.json where provided.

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
Mass, stiffness, damping, motor dynamics and explicit object/floor and
object/bristle sliding friction are mutable through the full general schema.
Brush friction applies to EVERY collision part/strand pair for that object.

## 4. Available capabilities

Inspect, copy, edit and simulate the complete original world; compare local hypotheses with the supplied RGB. Local reset and rewind are permitted. No new target observations, target client, private truth, maintainer solutions or review Sites are available.

INTERFACE.md contains SDK operations, controls, observations and runnable local examples. No correctness feedback is available.

## 5. Submission

Write a UTF-8 JSON array to **/work/submission/diagnosis.json**. submission_template.json is a format skeleton showing the shape of one record; replace every placeholder. The list may hold as many records as you decide.

Select distinct scalar field identities, one record per quantity you conclude has changed: at least one record, at most one record per field of the contract; the number of records is your choice. Each changed quantity you report earns credit according to the accuracy of its value; a changed quantity you do not report earns nothing; reporting quantities that did not change lowers the score, and the more such records, the lower the score. Each explicitly indexed vector component is a scalar field; do not submit a whole vector. Every record has exactly `element`, `change_type`, `field`, `estimate`. Values are **current values, not deltas**, in the contract's units and frame. Aliases resolve before duplicate detection. Unknown identities, extra keys, duplicate fields/JSON keys, booleans, nonfinite values and domain/shape violations are rejected. The field-result JSON limit is 1048576 bytes.

The complete field identity contract is field_contract.json. It is not a shortlist of this instance's changed fields. The physical boundaries in section 3 still apply: the broad original-model identity catalogue may also describe fixed properties. A format-valid identity does not establish that it is permitted to change or actually changed. Use INTERFACE.md to query fields without reading the entire catalogue into context.

A syntax example from an unrelated fictional model is `{"element":"fictional_valve","change_type":"parameter","field":"opening_time","estimate":0.4}`. It is not a valid identity or answer for this task. Use the contract's actual change_type, units and identities.

Use the **public-check** command to check the artifact in its final location. For a field-result file, the byte-level CLI is `python /public/check_submission.py /work/result.json` (replace the argument with your actual result path). It uses the same strict decoder as final acceptance. It reports format/domain errors only, never correctness. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.


## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once; it must still pass the format check to count.
