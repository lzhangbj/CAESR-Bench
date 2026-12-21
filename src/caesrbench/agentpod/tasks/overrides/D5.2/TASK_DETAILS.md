# D5.2 — implement the complete contact interaction layer

Current scoring follows METRIC.md and metric.json; the thresholds below are historical pass/fail criteria and are not used for scoring.


Reproduce the demonstrated cloth-pulling behavior for a box, cylinder and
ellipsoid, and generalize to new pull timing/directions. Each scene has one
cloth, one free body, a table and a controlled grip. Learn from the six complete public
video demonstrations and the supplied initial state/component data.

Implement a C++20/CUDA contact plugin. The support library supplies fixed cloth
internal dynamics, body dynamics, geometric candidates/distance tools, CCD and
a joint implicit solver. You implement normal and friction response for
cloth–body, cloth/body–table and necessary self-contact, including bilateral
contributions and any interaction history. Do not rewrite the component models,
change the mesh/timestep, or substitute a complete external contact engine.

Known: exact geometry and initial zero-velocity state, grip control and all component
parameters (cloth model, body dynamics, grip, solver, contact candidate distance and
thickness). See sdk/design.py, sdk/resets and sdk/control.json. The laws of the
interactions between bodies are your implementation work.

The following quantities are intentionally withheld: the friction coefficients of cloth–table, object–table, cloth–object and cloth self-contact. Where they would appear in files, the string "<withheld>" stands in their place; where the interface must pass a number to your plugin, the sentinel WB_WITHHELD = -1.0e30 is passed instead: in `contact_tabular` exactly -1.0e30 arrives as mu for the cloth–table, object–table and cloth self-contact pairs, and the cloth–object (cloth–body) entry carries the `friction` number from your own params.json — your estimate, not the true value (the table holds one entry per material pair; nothing is summed, multiplied or averaged). In this numeric interface a value whose absolute value is at least 1e29 (`WB_IS_WITHHELD(x)` in sdk/include/plugin_abi.h) is not a physical value; it marks that the quantity is withheld. Neither placeholder is a physical value; they only mark that the quantity is hidden. Determine these quantities yourself from the demonstrations and put your own values in your plugin (compiled constants or params.json). Using a placeholder as if it were a value is an error. (The driver still requires `--friction`, taken from params.json `friction`; it fills the cloth–object mu entry of `contact_tabular` with that value of yours.) The contact stiffness stays public (`contact_stiffness` in sdk/design.py): the fixed solver library reads it from `contact_tabular` for its own use (a negative value makes it substitute its own adaptive stiffness), so it is a property of the fixed component, not a withheld quantity.
The six demonstration videos are the only evidence. Initial
motion is allowed: the given initial state is not claimed to be static equilibrium.

Numerics are fixed: float64, dt=0.00125 s, 6 s episodes, 25 fps output including
initial frame (151 total). There are 2745 cloth nodes. GPU views use native Y-up;
exported trajectories use public Z-up: (x_native, -z_native, y_native). Use the
provided H100/sm_90 compiler and headers. No physical calibration, grid refinement,
timestep convergence or D5.0 comparison is required.

Read COMPLETE_CONTACT_INTERFACE.md and sdk/include/plugin_abi.h. Export
candidate_sn_energy, candidate_sn_assemble, candidate_sf_energy,
candidate_sf_assemble, candidate_pn_energy, candidate_pn_assemble,
candidate_pf_energy, candidate_pf_assemble. All eight are required. The zero-force
fixture in sdk/fixture.cu illustrates output indexing, not correct interaction.
Pure distance/derivative, CCD, SPD and assembly helpers are available in the SDK.
All callbacks are in the same isolated process with borrowed CUDA views; no file
or Socket response protocol is needed.

Submit these files in /work/submission:
- contact.cu (plus any locally included helper headers/source needed by it).
- params.json: a JSON object with finite nonnegative `friction` and `state` equal
  to `stateless` or `stateful`. Stateful plugins also export candidate_event.
- summary.md: approach, known limitations and tests you actually ran.

Do not include private reference data, precomputed future responses or modify the
support runtime. Your source will be compiled with the supplied compile helper,
loaded in a fresh isolated process and evaluated using new control inputs. The
fixed public driver owns the component setup and accepted-step lifecycle.

External scoring validates all frames, shapes, times and finite values. It scores
cloth material points excluding gripped nodes and body surface material points,
excluding t=0. Each probe requires equal-group mean ≤10 mm and each group's p95
≤30 mm; all twelve core probes must pass. See METRIC_SPEC.md. Candidate self-reported
scores and status are not authoritative. There is no hidden correctness feedback
during development. Public checks only validate packaging.

Before the twelve private core probes, evaluation compiles your submission and runs
the complete six-second public `D2_box_diagonal` demo. This is an execution/output
validity gate, not a demo-accuracy threshold. If that run is invalid, the private
probes are not executed and the submission cannot pass the all-twelve-core-probes rule.
An infrastructure failure stops evaluation as an infrastructure error. Results
distinguish this gate failure from probes that ran and missed the accuracy limits.

Use short development prefixes before full rollouts. Keep a runnable submission
and honor the controller's announced development deadline; submit explicitly.

The public D2_box_diagonal gate checks compile/output validity only. If candidate validity fails, no private probe executes and all twelve core cases count as zero in the fixed denominator. A trusted infrastructure failure is incomplete and has no primary score. The public demo is not an additional scored case.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI remain in force; revised time limits are specified below. This public identity alone does not qualify a runtime or authorize execution.

Harbor budget revision d5-time-20261109-v1: execution has 1200 seconds per case; judging has 600 seconds per case; case-chain concurrency is 1. The compiler subprocess has a 600-second ceiling. Public gate compile and rollout share one 1200-second scope, including wrapper overhead; rollout receives only its remaining time. Retries never renew that scope. After the public validity gate passes, the same fixed plugin serves all twelve serial probes. Stage and subprocess ceilings consume the original scope; retries do not reset it. Original submission, output, callback and file limits remain in force. Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.
