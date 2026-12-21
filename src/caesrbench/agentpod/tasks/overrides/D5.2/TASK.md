# D5.2 — C2 development and submission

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

# D5.2 — Cloth/object contact and transport

## 1. Objective
Predict the coupled response under supplied controls. Read TASK_DETAILS.md for the full physical/interface specification. Current scoring is defined exclusively by METRIC.md and metric.json; older scoring descriptions in TASK_DETAILS.md are historical comparisons.

## 2. Inputs and required reading
Read TASK_DETAILS.md, available SDK/interface/DEVELOPMENT files, contract.json, observations.json and METRIC.md. Use only the supplied public observations, controls, geometry and reset; no private reference trajectories or parameters.
Coordinates: world material-point positions. Quaternion: world/native transforms defined by SDK. Output: 151 frames, 25 Hz; prescribed observation playback and physical time remain as in source metadata.

## 3. Responsibilities
| Provided | Agent responsibility |
| --- | --- |
| Fixed components, meshes, timestep and joint solver. Borrowed CUDA views/default stream and gradient/Hessian layouts are prescribed. | Complete contact layer: simplex/point-plane normal and friction terms, reciprocal contributions, accepted-step history and SPD handling; interaction laws and coefficients between bodies are withheld (see below). |

The following quantities are intentionally withheld: the friction coefficients of cloth–table, object–table, cloth–object and cloth self-contact. Where they would appear in files, the string "<withheld>" stands in their place; where the interface must pass a number to your plugin, the sentinel WB_WITHHELD = -1.0e30 is passed instead: in `contact_tabular` exactly -1.0e30 arrives as mu for the cloth–table, object–table and cloth self-contact pairs, and the cloth–object (cloth–body) entry carries the `friction` number from your own params.json — your estimate, not the true value (the table holds one entry per material pair; nothing is summed, multiplied or averaged). In this numeric interface a value whose absolute value is at least 1e29 (`WB_IS_WITHHELD(x)` in sdk/include/plugin_abi.h) is not a physical value; it marks that the quantity is withheld. Neither placeholder is a physical value; they only mark that the quantity is hidden. Determine these quantities yourself from the demonstrations and put your own values in your plugin (compiled constants or params.json). Using a placeholder as if it were a value is an error. (The driver still requires `--friction`, taken from params.json `friction`; it fills the cloth–object mu entry of `contact_tabular` with that value of yours.) The contact stiffness stays public (`contact_stiffness` in sdk/design.py): the fixed solver library reads it from `contact_tabular` for its own use (a negative value makes it substitute its own adaptive stiffness), so it is a property of the fixed component, not a withheld quantity.

Declare stateless/stateful in params.json. Stateful reset/begin/commit/rollback follows SDK; commit history only on accepted steps. Native in-process code has no memory-isolation rollback.

## 4. Minimal example and public execution
Use the existing SDK/starter examples in TASK_DETAILS.md; these illustrate the interface, not a correct interaction law.
python /public/sdk/compile_plugin.py /work/submission/contact.cu /work/build; then use sdk/simulate.py as in DEVELOPMENT.md

## 5. Self-check and preview
Ordinary terminal and files; use your own image viewing. Compile with sdk/compile_plugin.py, execute sdk/simulate.py. No private accuracy feedback.
Delivered `c2_tools.py` supports inspect, package-check and output-check. Use `python /public/c2_tools.py package-check /work/submission`; output-check requires --input with the public request for D5.1. Reports distinguish checked/not-checked; structure checks never score accuracy. Own output summaries/previews are not submission.

## 6. Submission
Run `caesrbench-submit` to submit explicitly. `caesrbench-submit` also builds contact.cu with the evaluation's compile command (`python /public/sdk/compile_plugin.py /work/submission/contact.cu <fresh temporary directory>`, about a minute) and refuses the submission, showing the last lines of the compiler output, when the build fails; `caesrbench-check` does not run this build, so run that command yourself before submitting. Keep the task-specific entrypoint and files; limits and required files are in contract.json. The controller freezes checked bytes, verifies them again before execution, and starts each evaluation in a fresh process. Saving/checkpoint/checking is not submit. Acceptance does not end the session: you may submit again, the last accepted submission is evaluated, and `caesrbench-finish` ends the session early. Acceptance does not imply accuracy.

## 7. Budget and process lifetime
Development is 3600 active seconds, including reasoning, compilation, public tests and finalization; model calls, accumulated tokens and public test counts are telemetry only, not stopping quotas; `caesrbench-time` reports the same fixed deadline. Actual stage limits are in contract.json. No network. Shared controller queue/setup budgets are separate from active development. Persistent work survives calls. Commands run in an ordinary terminal; all time counts against the one deadline. Submissions contain every required non-runtime file.

## 8. Evaluation and feedback
Ungrasped cloth points and surface body vertices, excluding t=0 and internal nodes. Temporal reduction: mean future distance per point. Scales: cloth 16.27 mm, object surface 11.55 mm (official score). Each scored group has the metric scale max(3 x p, 0.05 x m): p = 2.323 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): cloth 325.4 mm, object surface 230.9 mm. Curve, tails, weights and case aggregation are unchanged.
Map each aggregated normalized error r to 100/(1+r); primary score is the worst 25%, with whole mean and 10/50/100% reports. Cloth/body each 50%; equal points within each group; exact weighted tail with fractional boundary.
Historical pass/fail criteria, not used for scoring: keep equal-group mean <=10 mm and both P95 <=30 mm for all twelve core probes. Before private evaluation the public D2_box_diagonal demo must produce valid output (no accuracy threshold). If that public validity gate fails, all twelve private cases are not executed and each counts as zero; infrastructure failures remain incomplete instead.
Invalid output is a zero case in the fixed denominator. Broken references, environment or collection failures prevent a complete overall. No extra private accuracy feedback is provided. Equal scores across tasks do not imply equal difficulty.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI remain in force; revised time limits are specified below. This public identity alone does not qualify a runtime or authorize execution.

Harbor budget revision d5-time-20261109-v1: execution has 1200 seconds per case; judging has 600 seconds per case; case-chain concurrency is 1. The compiler subprocess has a 600-second ceiling. Public gate compile and rollout share one 1200-second scope, including wrapper overhead; rollout receives only its remaining time. Retries never renew that scope. After the public validity gate passes, the same fixed plugin serves all twelve serial probes. Stage and subprocess ceilings consume the original scope; retries do not reset it. Original submission, output, callback and file limits remain in force. Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.
