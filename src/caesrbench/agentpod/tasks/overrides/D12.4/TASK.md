# D12.4 — Dual-arm flexible panel identification

## 1. Objective

Develop one reusable estimator for all three public ticket fields. The same frozen program is evaluated on five independent hidden cases. All three parameters change in every case, beyond the declared minimum change; values and seeds remain private. No preset public cases are provided. Use original or self-chosen feasible parameters for rehearsal. Aim to estimate every required field as accurately as possible. Besides parameter-estimation accuracy, the number of actions the program sends to the target simulator in each hidden case affects the score: fewer actions score higher. Efficiency multiplies accuracy: few actions pay off only when the estimates are accurate; an inaccurate estimate is not rescued by using few actions, and using no or too few actions to identify the parameters loses far more than it gains. Wall-clock time and computation within the per-case time limit do not affect the score; only target actions do. Actions are counted as in the action accounting of INTERFACE.md (the target-side `actions` ledger): a batch of k actions counts as k actions. Rehearsal sessions (target-session) report this action count. The reference scale for the action count is not disclosed. Detailed scoring equations and constants are private. Public checks establish format and execution compatibility, not hidden accuracy. The hidden target provides one continuous trajectory. Reset is disabled server-side; a reset request returns reset_disabled without changing state, tick, episode, counters or deadline and does not itself close the session. Local original-world and editable hypothesis experiments may still reset; local rewind remains available where supported. Reconnecting, end_episode and finish never create a fresh hidden trajectory. Rehearsal sessions (target-session) use this same no-reset rule on your chosen parameters.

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

The complete executable original model, assets, fixed control laws, initial state, camera calibration and public field ticket are supplied. interface.json contains task-specific control bounds and observation definitions. During development the hidden cases cannot be observed or contacted; no endpoint for them exists. You do have the original world, your own locally edited hypotheses, and rehearsal sessions (`target-session`, see INTERFACE.md): a rehearsal starts a real target with the original parameters or with parameters you choose, and your program can be run against it end to end the way evaluation runs it.

Use evidence_manifest.json for the public input index. Source and assets remain fully available. Field definitions are in field_contract.json; SDK/control metadata is also in interface.json where provided.

## 3. Physical boundaries

The ticket identifies panel bending rigidity in N·m, effective material Rayleigh
damping time in seconds, and pad sliding friction coefficient. The material is an
effective PC-like shell, not a calibrated specimen. Bending is implicit; edge
constraints approximate an inextensible membrane. Geometry, density, Poisson ratio,
support friction, actuator properties and all other parameters remain known/fixed.
Only pad contact friction changes with the third field. Self-collision is disabled;
the task concerns small-strain bending, not folds or crumpling. Full original-model
inspection and arbitrary local experiments are permitted.

## 4. Available capabilities

Development uses original and self-generated local worlds and rehearsal targets only; local inspection/editing/rewind is permitted. During development there is no client for the hidden cases: they cannot be observed or contacted, and only the frozen program receives the case client, in evaluation. The target client itself is usable in development through rehearsal sessions (see the next paragraph). In hidden testing, reset, rewind, snapshot restoration and target-parameter writes are forbidden. No agent/model intervention occurs after freezing.

Use target-session to rehearse the current program on original or self-chosen parameters, running it yourself with the same case runner as evaluation. Rehearsal feedback contains no score or accuracy information. No hidden-case feedback is available.

## 5. Submission

Submit **/work/submission/**, containing estimator.py and any supporting ordinary files; maximum 256 MiB total, no symbolic links or special files. Define `estimate(original_world, ticket, client)`. original_world is the public-package path, ticket contains the three public field records, and client is the current hidden case's client. Return a JSON-serializable list of records. Copy submission_template/estimator.py as an unfinished entrypoint skeleton. It deliberately raises until you implement it; it is not a solver. submission_template.json describes the returned field-record format, not the artifact to submit.

Cover the three public ticket identities exactly. Return all three values. Only a field whose declared shape is a vector accepts a vector estimate; it still counts as one record. Every record has exactly `element`, `change_type`, `field`, `estimate`. Values are **current values, not deltas**, in the contract's units and frame. Aliases resolve before duplicate detection. Unknown identities, extra records/keys, duplicate fields/JSON keys, booleans, nonfinite values and domain/shape violations are rejected. The field-result JSON limit is 65536 bytes.

| Element | Change type | Field | Original | Unit | Shape | Legal output domain | Precision scale |
| --- | --- | --- | --- | --- | --- | --- | --- |
| panel | parameter | bending_rigidity | 1.8537828756806864 | N*m | [] | {"kind": "positive"} | 0.02 log-ratio |
| panel | parameter | material_damping | 0.001 | s | [] | {"kind": "positive"} | 0.05 log-ratio |
| gripper_pads | parameter | grip_friction | 0.65 | 1 | [] | {"kind": "positive"} | 0.02 log-ratio |

The precision scale is not a tolerance, and it is never reached in this task: every hidden change is larger than it (d12_protocol.json states the minimum change). Physical joint feasibility constraints remain in the supplied model and interface.

A syntax example from an unrelated fictional model is `{"element":"fictional_valve","change_type":"parameter","field":"opening_time","estimate":0.4}`. It is not a valid identity or answer for this task. Use the contract's actual change_type, units and identities.

Use the **public-check** command to check the artifact in its final location. For a field-result file, the byte-level CLI is `python /public/check_submission.py /work/result.json` (replace the argument with your actual result path). It uses the same strict decoder as final acceptance. It reports format/domain errors only, never correctness. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.


## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once; it must still pass the packaging check to count. Each hidden case has its own fixed 1200-second budget. Actions inside a batch count individually; hidden reset requests are rejected. Observe, time queries and local computation consume wall time but no target actions. Interrupted-action accounting follows INTERFACE.md. A rejected reset changes no state or accounting and never renews the deadline. Cases share no writable state. Malformed/missing/late results and program failures fail that case; infrastructure faults are reported separately.
