# D4.1 — C2 development and submission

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



# D4.1 — Plant response modeling

## 1. Objective
Build one reusable simulator for the supplied system and new prescribed controls.
Read TASK_DETAILS.md for the full physical and numerical contract. It defines physical equations and interface fields. TAIL_METRIC.md and tail_metric.json define the current scoring revision and supersede earlier score aggregation descriptions.

## 2. Inputs and required reading
Read TASK_DETAILS.md, SDK.md, LAWS.md, EVALUATION.md, challenge_envelope.json, TAIL_METRIC.md, tail_metric.json, inputs.json, contract.json, observations.json and budget.json.
Public evidence: 6 demonstrations. World Z-up, metres and seconds; fixed public boundary ordering; free displacement relative to supplied reset.
All prescribed controls may be supplied; reference response trajectories remain private.

## 3. Responsibilities
| Provided | Agent implements or infers |
| --- | --- |
| External geometry, rest state and fixed supports, prescribed force controls, calibrated RGB cameras. | Internal discretization, material/mass law and response model; no hidden coefficients or numeric demo trajectories. |
init resets all state; advance accepts dt; export_state is a read-only query. Generic rollback/checkpoint is not provided.

The reference simulator's numerical settings are not given. The following quantities are intentionally withheld: the reference simulator's time integrator, its internal step size, its solver tolerances (relative and absolute), its iteration and line-search limits and its solver history length (every entry of numerical.json; reference_integrator and reference_dt_s in evaluation.json; secondary_integrator in scene.json). Where they would appear in the files, the string "<withheld>" stands in their place. It is not a physical value; it only marks that the quantity is hidden. Choose your own numerical method and settings and reproduce the demonstrated response at the required output times. Using a placeholder as if it were a value is an error. The optional generic solver support (`sdk.serve` and `generic_solver.py`) is a tool, not a description of the reference simulator: it runs with its own default step and solver settings, which `sdk.serve` reads from `numerical_support.json`; you may change them or use another solver.

## 4. Minimal example
Use the existing starter or SDK example described in TASK_DETAILS.md; it demonstrates the interface, not a correct physical solution.
The original request/output schema is unchanged. Public demonstration execution: run your own program on the public demo inputs under /public (no `c2-public-test` command exists in this session).

## 5. Self-check and preview
Run `python3 /public/c2_tools.py package-check /work/submission` for packaging.
Use `python3 /public/c2_tools.py output-check PATH` for output validity; D4.2/D4.5 also require `--input PUBLIC_REQUEST`.
Use `preview PATH --output /work/preview.json` with the same input argument for your own numeric summary. It does not show reference accuracy.
These tools never read private responses. All self-tests count against development time. They do not submit or require a full demo at every checkpoint.

## 6. Submission
Submit explicitly with `caesrbench-submit` after checks. Place all required code/assets in /work/submission, with summary.md and the task's existing entrypoint/manifest.
Package limit: 5368709120 bytes. A checkpoint, a saved file or a successful check is not acceptance. Acceptance records the checked files as the current submission (the last accepted one is evaluated); it does not establish physical correctness.
Evaluation uses a fresh process/work directory and read-only public inputs. Keep dependencies inside submission. The harness preserves the existing /work/submission and task-specific /submission aliases.

## 7. Budget and process lifetime
Development: 60 minutes / 3600 active seconds, including model reasoning, tools, compilation, self-tests and finalization. Detailed stage resources: contract.json and budget.json. Queue/provisioning transfers and private judging are separate controller phases. Final submission transfer, validation and freezing consume the original development deadline; start submission early enough to finish before it.
Use your shell, file tools and your own image viewing; network access is only as stated at the top of this instruction. /public is read-only; /work persists within development. Background processes keep running between commands until the run ends; /tmp is on the workspace volume. Save persistent checkpoints under /work and resume explicitly within the remaining budget.

## 8. Evaluation and feedback
1024 material-point scores after six-phase error averaging; 100/(1+e_mm/0.5408). Equal mean over all 12 cases. Equal mean of 12 cases. Metric version: c2-observable-v1. Sort unit scores ascending and average the lowest ceil(N*f) units for f=0.10,0.25,0.50,1.00; report score_tail_10/25/50/100 and whole_mean in [0,100]. The trusted configured tail_fraction=0.25 selects the primary score. Invalid cases have zero at all four fractions; existing case/group weights remain. Fixed output clocks are validated; missing or irregular samples are invalid. Mapping is after temporal error aggregation, once per trajectory. Scale e=tau means 50 points, not an automatic success threshold.
Malformed/missing/timed-out output counts as a failed case in the fixed evaluation denominator. Broken trusted references or judging infrastructure abort the evaluation; they are not agent zero scores. Subset diagnostics explicitly declare their coverage and are not full-task results.
Only public validity checks and your own outputs are available during development; no hidden scores, private trajectories or maintainer evidence are exposed.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.
