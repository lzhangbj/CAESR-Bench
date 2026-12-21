# D6.1 — Learn and simulate a material's changing response

**Current metric:** fixed corresponding points, pooled across objects; score the lowest 25% after trajectory averaging. No object/region weights. See [EVALUATION](EVALUATION.md). This corpus revision uses 12 core tests with equal ordinary/challenge group weights. Model-free numerical and execution evidence is retained in the selected maintenance admission; it is not model performance.

Build a reusable simulator for the supplied material block, ground and three rigid
impactors. Six multiview demonstrations show responses to known control sequences.
Predict new sequences using the same material and known tool geometries. Controls
are prescribed: this is simulation, not action planning.

Determine from the demonstrations what persistent material state is needed, how
loading and unloading change it, and how it affects later shape and motion. Changes
may vary across the block. Choose your own representation and effective model;
exact reference variables, equations, computational particles and parameters are
not submission targets. You may use numerical, learned or hybrid methods.

## What is supplied and what remains your work

| Component | Supplied | Your responsibility |
| --- | --- | --- |
| Scene/reset | Initial material boundary/density, known repeatable uniform preparation, rigid meshes/mass/inertia and all initial poses/velocities | Initialize an equivalent material state; no varying hidden prehistory is injected |
| Evidence | 6 RGB demonstration triplets, selected lossless RGB frames from those same episodes, camera calibration, clocks and complete control programs | Infer the response process from images; no future meshes, tool trajectories, stresses or material-state labels are supplied |
| Supporting mechanics | Working reversible response with disclosed coefficients; gravity, rigid dynamics, contact/friction and reciprocal coupling | Connect the material process correctly and extend support if your representation needs it |
| Generic tools | Geometry/grid operations, linear algebra, numerical solvers, public controller, IO and rendering helpers | Choose a material representation, constitutive response, update structure, numerical integration and full simulator assembly |
| Target material process | No target law, parameter table, fitted baseline or ready-made material update | Implement irreversible changes, spatial memory, persistence and their mechanical feedback |
| Interface | init/advance/export_state and validation examples | Deliver a runnable, resource-bounded simulator preserving state across events and tool switches |

The support does not prescribe an internal variable, number of variables, yield
surface, evolution equation or material-law family. The optional host requires an
explicit material process and has no target-capable default. You may replace numerical support; it must not restrict you
to filling parameters in an otherwise complete material model.

Tool shapes, controls and the allowed action domain are known. Exact test programs
are hidden during development and supplied to your executable at evaluation. All
cases start with the same material preparation; later states arise from the visible
control history. Do not reset the material when the active tool changes.

The material has a fixed printed grid with sparse irregular dots on its top and
sides. These marks move with the material, making compression, shear and residual
deformation easier to track. They do not encode stress, damage or other hidden
state. Demos and test-reference videos share the same low-angle lighting and
calibrated cameras. Both video and selected lossless RGB use this appearance.

## Submission and evaluation

Submit submission.json (`schema_version: "1.0"` and a `command` argument array),
summary.md and necessary code/assets.
Implement [SDK.md](SDK.md); export the ordered material-marker positions and all rigid
poses/velocities at every requested timestamp. Output calls must not evolve state.

Evaluation compares corresponding material/tool point trajectories and averages the globally lowest 25% point scores. No object/region weights or appearance score apply. See [EVALUATION.md](EVALUATION.md).

Development and simulation are offline in the curated runtime. Private reference
source, responses and scoring services are unavailable. Generic algorithms are
allowed; a correct standard method is a valid high-scoring solution. Use the
[resource profile](DEVELOPMENT.md); there is no prescribed fitting workflow.

## Common D6 execution contract

Read `task_contract.json` for the submission kind, required/optional callbacks,
state ownership and applicable lifecycle checks. Read `observations.json` for
public file roles and clock sources. The task-specific SDK defines all units,
array layouts and solver coupling; those interfaces remain authoritative.
Reset each independent episode; retain history across its loading stages. Choose
your own valid state representation. Optional support remains optional where the
contract permits a complete simulator. Query/trial calls do not represent an
accepted physical step. Do not infer physical time from video playback fps.

Development includes inference, tools, interface checks and freezing: 3600 s total,
tools and finalization share the original remaining deadline. The last accepted submission is the one
evaluated; development lasts until the session ends as described at the top of this instruction. Per-case execution is 1200 s, subsequent private scoring 600 s.
Public checks never use hidden trajectories or return physical correctness scores.
The check result lists performed and untested capabilities. Do not interpret
observable reset equivalence as proof about every internal variable.

No public start-up check or full-demo runner exists in this container; SDK.md "Submission launch and validation" lists the commands you can run.

## Scoring and corpus

Read METRIC.md for the exact observable metric, temporal operators, scales and
tail rule. The public corpus.json lists the six complete demos and group counts;
private evaluation uses six ordinary and six challenging cases, equally weighted.
At each fraction 10%, 25%, 50% and 100%, report Ordinary, Challenging and their
equal-weight Avg. The current primary score is scores.tail_25.avg.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.
