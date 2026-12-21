# D6.2 — Material history under bending and twisting

Infer a reusable material response with persistent internal state from clean,
calibrated RGB demonstrations and complete known force histories. Predict the
sheet's full response under new loading histories, including reversals, local
probe response and permanent shape after unloading.

## Provided inputs

The environment supplies geometry, clamp, initial condition, elastic constants,
force mapping, fixed structural solver and complete discrete configuration.
Each history starts pristine and homogeneous, with its complete loading prefix
provided. There is no hidden conditioning or unknown contact law.

You receive six demonstration histories with three calibrated views each,
twelve public development control sequences, camera transforms, a frame clock,
an elastic material example and numerical tangent utilities. Videos are clean:
force arrows, human-review responses and baked review scenes are not agent inputs.
Twelve private core test histories are evaluated after the submission is frozen.

Each video has 96 frames and lasts eight seconds. The four prehistory stages
occupy the first two seconds; the last three probe/unloading stages occupy six.
Use `frame_times.json`: video time is not control-path time. These are quasistatic
paths, not rate-dependent experiments. Camera coordinates equal simulation
coordinates plus `[0, 0, 0.23] m`.

## Implement and submit

Submit `/work/submission/material.py`, defining a `Material` class:

- `initialize(n)` returns pristine state for n material integration points.
- `trial(strain, old_state)` returns `stress`, `tangent` and candidate `state`.
- Strain has shape `(n,3)` and components `[E11,E22,2E12]`.
- Stress has shape `(n,3)` and components `[S11,S22,S12]`, in Pa.
- Tangent has shape `(n,3,3)`, the stress derivative at fixed old state.

The solver commits candidate state only after equilibrium succeeds. Do not
mutate old state or accumulate hidden history in global variables. Use shared
parameters across all cases; state representation is your choice. Accurate
compact effective models are valid; recovering hidden variable names is not required.

Also submit `/work/submission/summary.md`; helpers may live in the same directory.
Do not modify the environment solver or branch on case IDs. Explicitly submit
through the submission tool. The environment independently computes each entire
trajectory from the initial state; reference shapes or states are never injected.

## Development environment

The development budget is 3600 seconds including model and tool time. Each tool
command may use the original remaining development time. Python 3.10.12,
NumPy 1.23.5, SciPy 1.15.3, Torch 2.5.1 CPU, Pillow and ffmpeg are available.
No Blender installation is needed for material implementation.

Use `/public/run_material.py` for independent numerical experiments:

```bash
python /public/run_material.py --material /work/submission/material.py \
  --controls /public/demos/demo_L1_a_controls.json \
  --protocol /public/protocol.json --output /work/prediction
```

There is no network, private-reference access or numeric truth feedback.
Commands run in an ordinary terminal; background processes keep running
between commands until the deadline. Save checkpoints under `/work`.

## Evaluation

The benchmark score uses twelve private core histories: six ordinary and six
challenging cases. Public demos and development histories are excluded from that
denominator; any separate development diagnostics are labelled separately.
Each evaluation history has 1200 seconds. `protocol.json` fixes 12×6 spline spans,
nine thickness points, seven segments and 32 steps per segment.

A valid case must complete all 224 steps plus the initial state, with finite
outputs on the expected time/coordinate grid and equilibrium residual ≤2e−5 N.
A usable case must simultaneously satisfy full-trajectory RMS ≤2 mm,
every phase RMS ≤3 mm, final residual RMS ≤3 mm, and every one of six
material-coordinate probe-region RMS errors ≤5 mm. All cases must be valid and
usable for the whole suite to pass. Continuous errors and case fractions are
also reported; incomplete predictions are not discarded from the denominator.

The target is this fixed discrete simulator. Cross-grid convergence and
reconstruction of a real alloy's constitutive law are outside the task.
This version adds the declared continuous metric. Original numerical validity and usability gates remain independent.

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

Run `python /public/self_check.py --task D6.2` for public interface checks. Failed checks may be repaired within the remaining budget.

## Scoring and corpus

Read METRIC.md for the exact observable metric, temporal operators, scales and
tail rule. The public corpus.json lists the six complete demos and group counts;
private evaluation uses six ordinary and six challenging cases, equally weighted.
At each fraction 10%, 25%, 50% and 100%, report Ordinary, Challenging and their
equal-weight Avg. The current primary score is scores.tail_25.avg.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.
