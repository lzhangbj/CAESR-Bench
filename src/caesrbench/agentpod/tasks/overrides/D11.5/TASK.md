# D11.5 — Estimate three rigid-object parameters

## 1. Objective

Choose experiments in the live changed world and estimate the current values of all three public ticket fields. All three have changed. Value accuracy is the objective; completing a manipulation and using fewer actions earn no additional credit. Aim to estimate every required field as accurately as possible. Only parameter-estimation accuracy affects the score; there are no efficiency points. Detailed scoring equations and constants are private. Public checks establish format and execution compatibility, not hidden accuracy. The hidden target provides one continuous trajectory. Reset is disabled server-side; a reset request returns reset_disabled without changing state, tick, episode, counters or deadline and does not itself close the session. Local original-world and editable hypothesis experiments may still reset; local rewind remains available where supported. Reconnecting, end_episode and finish never create a fresh hidden trajectory.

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

The complete executable original world, original parameters, geometry/assets, actuator laws, initial state and camera calibration are supplied. interface.json describes the public ticket, controls and observations. A separately isolated changed world is available through the task FileClient. Target values, files and internal state are private.

Use evidence_manifest.json for the public input index. Source and assets remain fully available. Field definitions are in field_contract.json; SDK/control metadata is also in interface.json where provided.

## 3. Physical boundaries

The object is the approved 120×60×35 mm sealed shell with two symmetric steel
cylinders. Its external shape, centre of mass, texture and inertia axes are fixed.
Each cylinder has mass 0.14–0.30 kg, height 0.027 m, density 7850 kg/m³, and centre
offset 0.024–0.035 m along local x. `parameters.properties` derives the complete
inertia tensor uniquely from mass and Izz. Arbitrary independent mass/Izz pairs
need not be physically feasible. Marginal ranges are approximately
0.416685–0.736685 kg and 0.000459539–0.001138987 kg m².

The specimen/table friction range is 0.30–0.65. There is one Coulomb sliding
coefficient, with no independently variable static/kinetic pair. The fixed
MuJoCo compliant elliptic contact law, condim 4, torsional coefficient and all
other material properties are public in the original model. Finger contact
friction is fixed. Do not infer continuous-time or ideal point-contact dynamics
in place of the supplied numerical model.

Original values and precision scales are in `interface.json`. The log precision
scales are mass 0.05, friction 0.05 and Izz 0.10. Each target field differs from
its original value by at least twice that field's log precision. Smaller errors
receive higher accuracy; fields have equal importance. These are normalization
scales, not a flat full-credit tolerance.

## 4. Available capabilities

Inspect/edit local original-world hypotheses. Use the task FileClient for the live target. Hidden target reset, rewind and state/parameter injection are forbidden. Local state is inspectable; target internal state is not. Finish/end_episode are SDK operations, not final submission.

INTERFACE.md contains SDK operations, controls, observations and runnable local examples. No correctness feedback is available.

## 5. Submission

Write a UTF-8 JSON array to **/work/submission/diagnosis.json**. submission_template.json is a format skeleton; replace every placeholder.

Cover the three public ticket identities exactly. Only a field whose declared shape is a vector accepts a vector estimate; it still counts as one record. Every record has exactly `element`, `change_type`, `field`, `estimate`. Values are **current values, not deltas**, in the contract's units and frame. Aliases resolve before duplicate detection. Unknown identities, extra records/keys, duplicate fields/JSON keys, booleans, nonfinite values and domain/shape violations are rejected. The field-result JSON limit is 65536 bytes.

| Element | Change type | Field | Original | Unit | Shape | Legal output domain | Precision scale |
| --- | --- | --- | --- | --- | --- | --- | --- |
| specimen | parameter | mass | 0.6166848 | kg | [] | {"kind": "positive"} | 0.05 log-ratio |
| specimen | parameter | friction | 0.3 | 1 | [] | {"kind": "positive"} | 0.05 log-ratio |
| specimen | parameter | inertia_z | 0.0009433277143191619 | kg m^2 | [] | {"kind": "positive"} | 0.1 log-ratio |

Precision scales are normalization floors, not flat full-credit tolerances. Physical joint feasibility constraints remain in the supplied model and interface.

A syntax example from an unrelated fictional model is `{"element":"fictional_valve","change_type":"parameter","field":"opening_time","estimate":0.4}`. It is not a valid identity or answer for this task. Use the contract's actual change_type, units and identities.

Use the **public-check** command to check the artifact in its final location. For a field-result file, the byte-level CLI is `python /public/check_submission.py /work/result.json` (replace the argument with your actual result path). It uses the same strict decoder as final acceptance. It reports format/domain errors only, never correctness. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.


## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once; it must still pass the format check to count.
