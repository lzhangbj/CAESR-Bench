# D5.5 — C2 development and submission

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
Run `caesrbench-submit` to submit explicitly; you may submit again after an acceptance, and the last accepted submission is the one evaluated.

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

# D5.5 — Fluid/floating-body reciprocal coupling

## 1. Objective
Predict the coupled response under supplied controls. Read TASK_DETAILS.md for the full physical/interface specification. Current scoring is defined exclusively by METRIC.md and metric.json; older scoring descriptions in TASK_DETAILS.md are historical comparisons.

## 2. Inputs and required reading
Read TASK_DETAILS.md, available SDK/interface/DEVELOPMENT files, contract.json, observations.json and METRIC.md. Use only the supplied public observations, controls, geometry and reset; no private reference trajectories or parameters.
The components (fluid solver internals, wall and piston fluid response, rigid free motion, contact detection) are provided; the coefficients of the contacts between bodies (floater–floater, floater–wall, floater–piston) are not. The following quantities are intentionally withheld: friction and restitution of every rigid body (floor, walls, pistons, floaters); the rigid contact stiffness (Simulation.contactStiffnessRigidBody). Where they would appear in files, the string "<withheld>" stands in their place; where the interface must pass a number to your code, a sentinel is passed instead: in the numeric interface a value whose absolute value is at least 1e29 is not a physical value; it marks that the quantity is withheld. Neither the string nor such a number is a physical value; they only mark that the quantity is hidden. Determine these quantities yourself from the demonstrations and put your own values in your program. Using a placeholder as if it were a value is an error. In this task the three withheld quantities in the contact query are friction, restitution and contact stiffness; the query carries friction = -1.0e30 (the sum of the two bodies' values), restitution = +1.0e30 (the product of the two bodies' values) and stiffness = -1.0e30. sdk/interface.h defines WB_WITHHELD (-1.0e30) and WB_IS_WITHHELD(x) (|x| >= 1e29).
Coordinates: Raw mesh origins are converted to scoring centers of mass; own raw previews retain mesh origins. Quaternion: XYZW. Output: 201 frames, 20 Hz; prescribed observation playback and physical time remain as in source metadata.

## 3. Responsibilities
| Provided | Agent responsibility |
| --- | --- |
| Public water-internal and wall/piston support, geometry/reset/controls; public SDK source may be reused or overridden. | Fluid/free-body reciprocal coupling and native rigid contact; Taichi sample/divergence/pressure/operator/viscosity/reaction callbacks and contact cache ABI. |
New instance per case. Preserve warm-start and factor/reduction order; trial versus final reaction accumulation follows SDK. Fixed-iteration failures terminate; no generic rejected-step rollback.

## 4. Minimal example and public execution
Use the existing SDK/starter examples in TASK_DETAILS.md; these illustrate the interface, not a correct interaction law.
Public demo runner: `run_demo demo_surge 0.05` (`/public/run_demo DEMO_ID [DURATION]`, DURATION up to 10 s in multiples of 0.05 s, default 10). It compiles /work/submission/contact.cpp with the g++ line of SDK.md, runs /public/sdk/component_run.py with /work/submission/fluid.py on that public demo and writes the run and own-output previews under /work/runs/.

## 5. Self-check and preview
Commands run in an ordinary terminal; all time counts against the one deadline. The public demo runner is `run_demo PUBLIC_DEMO_ID [duration]`; use the delivered public demo inventory; write the submission in /work/submission and notes anywhere under /work; inspect PNGs with your own image viewing. Development includes compilation and tools; no request/demo count cap. No reference scores.
Delivered `c2_tools.py` supports inspect, package-check and output-check. On shell-enabled tasks use `python /public/c2_tools.py package-check /work/submission`; output-check requires --input with the public request for D5.1. Reports distinguish checked/not-checked; structure checks never score accuracy. Own output summaries/previews are not submission.

## 6. Submission
Run `caesrbench-submit` to submit explicitly. `caesrbench-submit` also builds contact.cpp with the evaluation's g++ command (the g++ line of SDK.md, output in a fresh temporary directory) and refuses the submission, showing the last lines of the compiler output, when the build fails; `caesrbench-check` does not run this build. Keep the task-specific entrypoint and files; limits and required files are in contract.json. The controller freezes checked bytes, verifies them again before execution, and starts each evaluation in a fresh process. Saving/checkpoint/checking is not submit. Acceptance does not end the session: you may submit again, the last accepted submission is evaluated, and `caesrbench-finish` ends the session early. Acceptance does not imply accuracy.

## 7. Budget and process lifetime
Development is 3600 active seconds, including reasoning, compilation, public tests and finalization; model calls, accumulated tokens and public test counts are telemetry only, not stopping quotas; `caesrbench-time` reports the same fixed deadline. Actual stage limits are in contract.json. No network. Shared controller queue/setup budgets are separate from active development. Files under `/work` persist for the whole session; background processes keep running between commands until the deadline; temporary files go to `/work/tmp`. Submissions contain every required non-runtime file.

## 8. Evaluation and feedback
Fixed body surface points plus 20 fixed x regions on each 80/160 mm deposited volume/velocity grid; no particle-ID matching. Temporal reduction: mean future raw errors before any clipping or curve; t=0 validated but excluded. Scales: body points 27.20 mm, volume regions 0.009054 (relative L1), velocity regions 0.03216 m/s (official score). Each scored group has the metric scale max(3 x p, 0.05 x m): p = 4.323 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): body points 544.0 mm, volume regions 0.1811 (relative L1), velocity regions 0.6431 m/s. Volume regions and velocity regions have no pixel equivalent and use 0.05 x m only. Curve, tails, weights and case aggregation are unchanged.
Map each aggregated normalized error r to 100/(1+r); primary score is the worst 25%, with whole mean and 10/50/100% reports. Body/volume/velocity 50/25/25; bodies equal, grids equal, fixed regions equal; exact weighted tail.
v0.3 reference-only velocity denominators retained; false motion contributes nonnegative error. Report old per-frame clipped linear score separately.
Invalid output is a zero case in the fixed denominator. Broken references, environment or collection failures prevent a complete overall. No extra private accuracy feedback is provided. Equal scores across tasks do not imply equal difficulty.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI remain in force; revised time limits are specified below. This public identity alone does not qualify a runtime or authorize execution.

Harbor budget revision d5-time-20261109-v1: execution has 1200 seconds per case; judging has 600 seconds per case; case-chain concurrency is 1. The compiler subprocess has a 600-second ceiling. Per-case compile and execution share one 1200-second scope, including wrapper overhead; rollout receives only its remaining time. Retries never renew that scope. Stage and subprocess ceilings consume the original scope; retries do not reset it. Original submission, output, callback and file limits remain in force. Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.
