# D10.1 — Diagnose a changed physical workbench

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

- The complete executable original model, assets, original parameter values and
  actuator/contact laws under `src/`, `artifacts/` and `original.xml`.
- Three recorded control sequences under `records/01`, `02` and `03`, lasting
  9, 9 and 10 physical seconds. The total is 28 seconds.
- For each sequence: `commands.npz`, `reset.json`, `configuration.json`,
  `record.json`, `cameras.json`, `frame_times.npy`, and paired `old/` and `new/`
  RGB recordings from `inspection` and `wrist` cameras.
- A local simulator SDK, submission format checker, placeholder template and
  runtime instructions in `INTERFACE.md` and `RUNTIME.md`.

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

Use evidence_manifest.json for the public input index. Source and assets remain fully available. Field definitions are in field_contract.json; SDK/control metadata is also in interface.json where provided.

## 3. Physical boundaries

The `PARAMETERS` dictionary of the public model holds its 33 editable parameters;
field_contract.json lists exactly these 33 parameters, and the changed
quantities are among them.
The complete source model is available for inspection and modification. Hidden
changes concern scalar physical properties (for example masses, constitutive,
contact or actuator properties), not camera calibration, image encoding,
geometry, numerical integrator settings, supplied commands or initialization
recipes. You may edit these locally for investigation, but doing so does not
change the supplied target evidence. Inspect the original source for units and
parameter definitions; the model's engineering approximations are authoritative.

## 4. Available capabilities

Inspect, copy, edit and simulate the complete original world; compare local hypotheses with the supplied RGB. Local reset and rewind are permitted. No new target observations, target client, private truth, maintainer solutions or review Sites are available.

INTERFACE.md contains SDK operations, controls, observations and runnable local examples. No correctness feedback is available.

## 5. Submission

Write a UTF-8 JSON array to **/work/submission/submission.json**. submission_template.json is a format skeleton showing the shape of one record; replace every placeholder. The list may hold as many records as you decide.

Select distinct scalar field identities, one record per quantity you conclude has changed: at least one record, at most one record per field of the contract; the number of records is your choice. Each changed quantity you report earns credit according to the accuracy of its value; a changed quantity you do not report earns nothing; reporting quantities that did not change lowers the score, and the more such records, the lower the score. Each explicitly indexed vector component is a scalar field; do not submit a whole vector. Every record has exactly `element`, `change_type`, `field`, `estimate`. Values are **current values, not deltas**, in the contract's units and frame. Aliases resolve before duplicate detection. Unknown identities, extra keys, duplicate fields/JSON keys, booleans, nonfinite values and domain/shape violations are rejected. The field-result JSON limit is 65536 bytes.

The field identity contract is field_contract.json. Its 33 entries are the 33 editable parameters of the public model, and the changed quantities are among them. A format-valid identity does not establish that it changed.

A syntax example from an unrelated fictional model is `{"element":"fictional_valve","change_type":"parameter","field":"opening_time","estimate":0.4}`. It is not a valid identity or answer for this task. Use the contract's actual change_type, units and identities.

Use the **public-check** command to check the artifact in its final location. For a field-result file, the byte-level CLI is `python /public/check_submission.py /work/result.json` (replace the argument with your actual result path). It uses the same strict decoder as final acceptance. It reports format/domain errors only, never correctness. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.


## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once; it must still pass the format check to count.
