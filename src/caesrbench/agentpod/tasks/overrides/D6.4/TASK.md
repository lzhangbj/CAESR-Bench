# D6.4 — C2 development and submission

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


Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.
