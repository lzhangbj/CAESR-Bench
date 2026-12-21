# D5.4 — C2 development and submission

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
No numerical accuracy or score feedback is available for any case, including the public demos.

# D5.4 — Quadruped towing a passive cart

## 1. Objective
Predict the coupled response under supplied controls. Read TASK_DETAILS.md for the full physical/interface specification. Current scoring is defined exclusively by METRIC.md and metric.json; older scoring descriptions in TASK_DETAILS.md are historical comparisons.

## 2. Inputs and required reading
Read TASK_DETAILS.md, available SDK/interface/DEVELOPMENT files, contract.json, observations.json and METRIC.md. Use only the supplied public observations, controls, geometry and reset; no private reference trajectories or parameters.
Coordinates: free-root body origins; fixed atlas/world transforms. Quaternion: WXYZ. Output: 121 frames, 20 Hz; prescribed observation playback and physical time remain as in source metadata.

## 3. Responsibilities
| Provided | Agent responsibility |
| --- | --- |
| Component library geometry/point_jacobian/smooth_dynamics/step (in-process), contact-disabled response, internal constraints and necessary qacc_warmstart. | All interactions between bodies: foot/wheel/body-ground contact and the tow hitch, with their laws, parameters and numerical conventions. No contact resolver or full-system simulator is exposed. |
The component is a prebuilt library loaded into your process. Reading, patching or bypassing its memory or code is not allowed; use only the four operations. `sdk.SupportClient()` loads it and the runner passes it to `rollout` as `support`. Each evaluation case runs in a fresh process; no generic rollback is promised.
The components are given: bodies, masses and inertias, joints with their damping, friction loss and limits, actuators and controller, collision shapes and poses, and the two hitch points. The laws and parameters of the interactions between bodies (ground contact of feet, wheels and bodies; the tow hitch), including their numerical conventions, are not given. The following quantities are intentionally withheld: per collision geom friction, contact dimension, solver reference/impedance/mix, margin, gap, priority; the tow element's stiffness, damping, rest length, force law and the two descriptive notes of the connector (the mass of the tow arm itself is given); the contact-related solver options, the solver settings, the update schedule of the interactions and the reference engine version. Where they would appear in the files, the string "<withheld>" stands in their place. It is not a physical value; it only marks that the quantity is hidden. Determine these quantities yourself from the demonstrations and put your own values in your program. Using a placeholder as if it were a value is an error. The six demonstration videos, with their controls, cameras, timestamps and the shared initial state, are the only evidence.

## 4. Minimal example and public execution
Use the existing SDK/starter examples in TASK_DETAILS.md; these illustrate the interface, not a correct interaction law.
Run `run_demo DEMO_ID [SOLUTION]` (in /public, on PATH; SOLUTION defaults to /work/submission/solution.py) to run a solution implementing rollout(task, support) on a public demo; it reports output validity and a summary, never a score.

## 5. Self-check and preview
Python package with solution.py and arbitrary package-local helpers/data; the program uses no shell/subprocesses and one process/thread; evaluation gives each case 1 CPU, 2 GiB of memory and 1200 seconds, with no limit on support calls; the submission is read-only and at most 5 GiB. The demo videos are MP4 files for your own viewing. No numerical feedback is given for any case.
Delivered `c2_tools.py` supports inspect, package-check and output-check. Use `python /public/c2_tools.py package-check /work/submission` and `python /public/c2_tools.py output-check OUTPUT.npz`. Commands run in an ordinary terminal; all time counts against the one deadline. Reports distinguish checked/not-checked; structure checks never score accuracy. Own output summaries/previews are not submission.

## 6. Submission
Run `caesrbench-submit` to submit explicitly; you may submit again and the last accepted submission is evaluated (see the preface for how the session ends). Keep the task-specific entrypoint and files; limits and required files are in contract.json. The controller freezes checked bytes, verifies them again before execution, and starts each evaluation in a fresh process. Saving/checkpoint/checking is not submit. Acceptance does not imply accuracy.

## 7. Budget and process lifetime
Development is 3600 active seconds, including reasoning, compilation, public tests and finalization; model calls, accumulated tokens and public test counts are telemetry only, not stopping quotas; `caesrbench-time` reports the same fixed deadline. Actual stage limits are in contract.json. No network. Shared controller queue/setup budgets are separate from active development. Submissions contain every required non-runtime file.

## 8. Evaluation and feedback
5248 fixed surface points; wheel spin quotiented by axisymmetry; qvel validity-only; t=0 excluded. Temporal reduction: future RMS distance per surface point. Scales: robot body 8.757 mm, robot feet 8.705 mm, cart chassis 8.705 mm, cart wheels 8.705 mm (official score). Each scored group has the metric scale max(3 x p, 0.05 x m): p = 2.902 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): robot body 175.1 mm, robot feet 158.5 mm, cart chassis 78.19 mm, cart wheels 78.95 mm. Curve, tails, weights and case aggregation are unchanged.
Map each aggregated normalized error r to 100/(1+r); primary score is the worst 25%, with whole mean and 10/50/100% reports. Body/feet/cart/wheels each 25%; existing part balance and area weights within groups; exact weighted tail.
Keep four group RMS and old exponential group mean. New per-point rational tail differs from mapping the group RMS.
Invalid output is a zero case in the fixed denominator. Broken references, environment or collection failures prevent a complete overall. No extra private accuracy feedback is provided. Equal scores across tasks do not imply equal difficulty.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI remain in force; revised time limits are specified below. This public identity alone does not qualify a runtime or authorize execution.

Harbor budget revision d5-time-20261109-v1: execution has 1200 seconds per case; judging has 600 seconds per case; case-chain concurrency is 1. Each evaluation case runs your program for at most 1200 seconds in its own Pod with 1 CPU and 2 GiB of memory; `run_demo` stops a public run after 1200 seconds. There is no limit on the number of support calls. Retries do not reset the deadline. Original submission and output limits remain in force. Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.
