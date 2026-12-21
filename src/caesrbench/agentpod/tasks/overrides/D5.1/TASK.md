# D5.1 — C2 development and submission

Read contract.json first, then the listed task-specific ABI, physics and public
inputs. Build a reusable solution for unseen controls. Six public demonstrations
are separate from the six ordinary and six challenging evaluation cases.

Use the available time and resources to produce the highest-quality result
you can achieve under the public task goals and evaluation criteria. Use only
public evidence, permitted tools and the feedback made available for this run.
Missing numerical accuracy or score feedback does not remove the objective to
improve; judge progress from the permitted observations and diagnostics.

Improve prediction accuracy, reliability and generalization to unseen inputs.
Use the declared task interfaces and evaluate your own outputs with the allowed
public checks. Choose improvements using the public evaluation criteria; this
guidance does not prescribe a particular metric name, tail fraction or weight.

A format-valid artifact or a passing interface check is only a starting point.
Build and validate a complete candidate early, then compare and improve candidates
while preserving your best valid version. Continue while further work reasonably
promises meaningful improvement and enough time remains to finalize safely.
Use the task's available summary field or file to explain your choices and the
remaining limitations; this adds no required file or submission field.
Reserve time to validate, package and explicitly submit the selected candidate.
Checks, saved files and completed experiments do not submit it; only an accepted
explicit submission counts, and the last accepted one is the artifact that is evaluated.

Place the complete self-contained package in the declared submission directory.
The total unfolded regular-file limit is 5368709120 bytes (5 GiB).
Auxiliary modules, configurations, data and weights are allowed; preserve the
required entrypoint and ABI. Runtime outputs, messages and state have separately
declared limits. Package/interface checks do not submit or establish accuracy.
Use explicit submit; you may submit again after an acceptance, and the last accepted submission is the one evaluated.

The run's budget and initial time notice define the actual development allowance
and fixed deadline, including any explicit diagnostic override. Reasoning, tools, compilation, checks and submission all
consume the original deadline. Run `caesrbench-time` to see the deadline; nothing resets the clock.
There is no cumulative token, model-call or public-test quota. The final
10-minute notice advises submission; it does not forbid further public tests.
Model response limits and declared compute/ABI boundaries still apply.

The evaluator computes and reports scores using the task's public evaluation
contract, including its declared metrics, aggregation rules and diagnostic fields.
Read that contract for the applicable scoring configuration. You submit the
implementation; you are not required to compute unavailable evaluation scores.
Public validity and own-output diagnostics; no private accuracy feedback.

# D5.1 — Rigid-body interactions

## 1. Objective
Predict the coupled response under supplied controls. Read TASK_DETAILS.md for the full physical/interface specification. Current scoring is defined exclusively by METRIC.md and metric.json; older scoring descriptions in TASK_DETAILS.md are historical comparisons.

## 2. Inputs and required reading
Read TASK_DETAILS.md, available SDK/interface/DEVELOPMENT files, contract.json, observations.json and METRIC.md. Use only the supplied public observations, controls, geometry and reset; no private reference trajectories or parameters.
Coordinates: body pose origin defined by scene.json. Quaternion: XYZW. Output: 150 frames, 30 Hz; prescribed observation playback and physical time remain as in source metadata.

## 3. Responsibilities
| Provided | Agent responsibility |
| --- | --- |
| Body geometry, mass/inertia, gravity/free motion, reset and kinematic controls; elementary geometric queries. | Contact construction and release, modes/history, reciprocal forces/moments and joint response; equivalent complete simulators are allowed. |
init resets the case; advance commits forward time; export_state is read-only. Evaluator supplies exact t=0. No general rollback/checkpoint guarantee.

## 4. Minimal example and public execution
Use the existing SDK/starter examples in TASK_DETAILS.md; these illustrate the interface, not a correct interaction law.
No public demo runner is provided: run your simulator on the public demos (/public/demos/DEMO_ID, /public/initial_conditions/demo_DEMO_ID.json) yourself.

## 5. Self-check and preview
Ordinary terminal and files, and your own image viewing; you execute your simulator with public inputs yourself. Public accuracy is unavailable.
Delivered `c2_tools.py` supports inspect, package-check and output-check. On shell-enabled tasks use `python /public/c2_tools.py package-check /work/submission`; output-check requires --input with the public request for D5.1 (a JSON file with output_times_s and body_ids). Commands run in an ordinary terminal; all time counts against the one deadline. Reports distinguish checked/not-checked; structure checks never score accuracy. Own output summaries/previews are not submission.

## 6. Submission
Run `caesrbench-submit` to submit explicitly. Keep the task-specific entrypoint and files; limits and required files are in contract.json. The controller freezes checked bytes, verifies them again before execution, and starts each evaluation in a fresh process. Saving/checkpoint/checking is not submit. Acceptance does not end the session: you may submit again, the last accepted submission is evaluated, and `caesrbench-finish` ends the session early. Acceptance does not imply accuracy.

## 7. Budget and process lifetime
Development is 3600 active seconds, including reasoning, compilation, public tests and finalization; model calls, accumulated tokens and public test counts are telemetry only, not stopping quotas; `caesrbench-time` reports the same fixed deadline. Actual stage limits are in contract.json. No network. Shared controller queue/setup budgets are separate from active development. Files under `/work` persist for the whole session; background processes keep running between commands until the deadline; temporary files go to `/work/tmp`. Submissions contain every required non-runtime file.

## 8. Evaluation and feedback
256 corresponding points per responsive body; fixed sample identity and whole-body symmetries. Temporal reduction: phase-weighted mean distance: 5% conditioning, 95% split equally over later control intervals. Scales: scored body points 27.45 mm (official score). Each scored group has the metric scale max(3 x p, 0.05 x m): p = 5.732 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): scored body points 548.9 mm. Curve, tails, weights and case aggregation are unchanged.
Map each aggregated normalized error r to 100/(1+r); primary score is the worst 25%, with whole mean and 10/50/100% reports. Equal point weights; ceil(N*f) lower tail, stable object-ID/sample order; 12 equal-weight cases; ordinary/challenge each50%.
Equivalent at the primary 25% tail; adds whole mean and auxiliary tails.
Invalid output is a zero case in the fixed denominator. Broken references, environment or collection failures prevent a complete overall. No extra private accuracy feedback is provided. Equal scores across tasks do not imply equal difficulty.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI remain in force; revised time limits are specified below. This public identity alone does not qualify a runtime or authorize execution.

Harbor budget revision d5-time-20261109-v1: execution has 1200 seconds per case; judging has 600 seconds per case; case-chain concurrency is 2. Stage and subprocess ceilings consume the original scope; retries do not reset it. Original submission, output, callback and file limits remain in force. Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.
