# D10.3 v3 — Aircraft physical-parameter diagnosis in shared random wind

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

The same unknown field identities AND new values apply across all supplied
sequences. Submit one shared diagnosis explaining all old/new pairs, not a
separate set of changes for each sequence.

Sequence-specific starting poses/headings, object or payload configurations and
control schedules disclosed in this task and its public records are known
experimental inputs. Differences in these settings BETWEEN sequences are not
additional hidden changes and must not be reported as changed fields.
Use each sequence's published setup and reset/settling procedure when replaying
candidate parameters. Match old and new recordings within the same sequence;
each pair uses the same known setup and commands.

Identical construction and inputs need not produce identical settled states,
motion, deformation, slip or body-mounted camera world trajectories after the
physical parameters change. These differences are outcomes to analyze from RGB,
not extra independent unknown initial-state or camera-setting changes. No target
numeric states or explanation of individual observed differences is supplied.


There are three pairs (8, 10, 10 simulated seconds), one rigid onboard camera.
Each old/new pair has exactly the same reset, rotor target commands, timestamps
and frozen random wind record. PNG frames at 50 Hz are authoritative; MP4 copies
include the final frame, so actual video durations total 28.06 seconds per world.
Wind has irregular nonperiodic three-dimensional gusts. It is a public exogenous
spatial/time field, NOT telemetry of the new aircraft. Different flight paths
sample different local wind. The record is never resampled during replay.

Use evidence_manifest.json for the public input index. Source and assets remain fully available. Field definitions are in field_contract.json; SDK/control metadata is also in interface.json where provided.

## 3. Physical boundaries

The complete old world, old values, geometry, camera, controls and environment
are public. No appearance, camera, wind, contact-material, mass or inertia field
changes. Aircraft thrust, motor-response and fore-aft/lateral drag properties
are mutable; the full representation is fields.json, not a case-specific shortlist.

Commands specify four motor target speeds in rad/s. Motor response, thrust,
reaction torque, gravity and distributed drag produce motion. Original-world
control authoring used a nominal planner/controller; its output is frozen and
replayed open loop in BOTH worlds. No stabilizer or target-aware corrections
are used during replay. A collision, drift, ground impact or inversion is a
valid outcome. The public contact model simulates a protected rigid aircraft,
with no permanent rotor damage. Decorative surface marks are noncolliding.
Contacts do not stop/reset the recording or change the requested commands.
A disclosed contact interlock latches on the first penetrating airframe contact
and disables motor power until reset: actual speeds decay with each motor time
constant. This same actuator rule applies to BOTH worlds. There is no damage
parameter change and no state/trajectory correction.

Coordinate convention: world z up; body x forward/y left/z up; quaternion wxyz.
Initial linear velocity is world-frame, angular velocity body-frame. Camera
calibration contains only body extrinsics, not target world poses. Model timing,
reset state, motor state and wind origin are explicit in experiments.json.

Visual revision: warehouse yard v1. Public CC0 assets and provenance are in sdk/assets. Powered by Poly Haven. Trees use simplified trunk/crown collision proxies; leaves, shallow surface trim, grass and distant scenery are static visual detail. Both worlds share identical artwork and lighting. Vegetation does not encode wind through animation.

## 4. Available capabilities

Inspect, copy, edit and simulate the complete original world; compare local hypotheses with the supplied RGB. Local reset and rewind are permitted. No new target observations, target client, private truth, maintainer solutions or review Sites are available.

INTERFACE.md contains SDK operations, controls, observations and runnable local examples. No correctness feedback is available.

## 5. Submission

Write a UTF-8 JSON array to **/work/submission/diagnosis.json**. submission_template.json is a format skeleton showing the shape of one record; replace every placeholder. The list may hold as many records as you decide.

Select distinct scalar field identities, one record per quantity you conclude has changed: at least one record, at most one record per field of the contract; the number of records is your choice. Each changed quantity you report earns credit according to the accuracy of its value; a changed quantity you do not report earns nothing; reporting quantities that did not change lowers the score, and the more such records, the lower the score. Each explicitly indexed vector component is a scalar field; do not submit a whole vector. Every record has exactly `element`, `change_type`, `field`, `estimate`. Values are **current values, not deltas**, in the contract's units and frame. Aliases resolve before duplicate detection. Unknown identities, extra keys, duplicate fields/JSON keys, booleans, nonfinite values and domain/shape violations are rejected. The field-result JSON limit is 65536 bytes.

The complete field identity contract is field_contract.json. It is not a shortlist of this instance's changed fields. The physical boundaries in section 3 still apply: the broad original-model identity catalogue may also describe fixed properties. A format-valid identity does not establish that it is permitted to change or actually changed. Use INTERFACE.md to query fields without reading the entire catalogue into context.

A syntax example from an unrelated fictional model is `{"element":"fictional_valve","change_type":"parameter","field":"opening_time","estimate":0.4}`. It is not a valid identity or answer for this task. Use the contract's actual change_type, units and identities.

Use the **public-check** command to check the artifact in its final location. For a field-result file, the byte-level CLI is `python /public/check_submission.py /work/result.json` (replace the argument with your actual result path). It uses the same strict decoder as final acceptance. It reports format/domain errors only, never correctness. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.


## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once; it must still pass the format check to count.
