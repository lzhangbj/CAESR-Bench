Current scoring is defined by TAIL_METRIC.md and tail_metric.json; the physical interface below is unchanged.

Current scoring is defined by TAIL_METRIC.md and tail_metric.json; the physical interface below is unchanged.

# D4.1 — Build a plant simulator from visual experiments

Build a reusable simulator of the supplied plant. You receive its external
geometry, fixed support, known initial rest state and six calibrated multiview
demonstrations under known applied forces. Use these observations to construct a
computational model that predicts the whole plant's subsequent deformation under
new controls. Material laws, material parameters and an internal computational
mesh are not supplied. You are not required to identify the exact hidden model.

Inputs are listed in public_manifest.json: scene/outer surface, clamp and
material-site observation definitions, reset, allowed_controls.json, demo RGB
videos/cameras/timestamps/controls, optional generic meshing and numerical
support, interface.json, evaluation.json and budget.json.
The response evidence is video only; there are no numerical demo future states.

The force definition specifies material-space patches and world-space force
vectors with physical units and interpolation. This known input definition is
not something you need to infer. The admitted scene does not involve self-contact
or external collisions. Each episode resets to the declared rest/zero state;
do not carry physical history between cases.

Choose your representation, internal states, discretization, material response,
mass/force assembly and output mapping. Generic solver support can advance your
model callbacks but contains no plant model or material implementation.
The reference simulator's numerical settings are not given. The following quantities are intentionally withheld: the reference simulator's time integrator, its internal step size, its solver tolerances (relative and absolute), its iteration and line-search limits and its solver history length (every entry of numerical.json; reference_integrator and reference_dt_s in evaluation.json; secondary_integrator in scene.json). Where they would appear in the files, the string "<withheld>" stands in their place. It is not a physical value; it only marks that the quantity is hidden. Choose your own numerical method and settings and reproduce the demonstrated response at the required output times. Using a placeholder as if it were a value is an error. The optional generic solver support (`sdk.serve` and `generic_solver.py`) is a tool, not a description of the reference simulator: it runs with its own default step and solver settings, which `sdk.serve` reads from `numerical_support.json`; you may change them or use another solver.
Required output
times are 0, 0.04, …, 4.00 s (101 states including reset).
Internal mesh resolution is your modeling choice; the public boundary sites do
not prescribe an internal volume mesh. You may use a different internal time
step or solver, but must reproduce the target response at the required times.
A finer mesh or smaller step does not automatically earn a better score.

## Output and evaluation

Return free-site displacements and velocities at every requested future output
time. The evaluator supplies the initial state and reconstructs fixed supports. Your internal degrees of freedom need not coincide with
these sites. Episodes last 4 s with 25 Hz observations; the release
schedule is explicit in each case. Regular tests use new control sequences within the demo amplitude/rate bounds.
Challenge tests extend those bounds as declared in challenge_envelope.json;
the plant, material and initial state are unchanged.
Use 1,024 fixed corresponding material points (256 per region). Average each
point's 3D error in millimetres over frames within each of six temporal phases,
then equally over phases. Point score = 100 / [1 + (e / τ)^k], where e is the point error,
τ = 0.5408 mm and k = 1.
Case score is the mean of the lowest 25% of point scores (256 points), selected
globally once per trajectory. Overall score is the equal mean of all 12 cases.
There is no normalization against static motion; static output can score above
zero. Invalid output or execution failure zeros the whole case. See EVALUATION.md.

## Development, submission and execution

Reserve the final **10 minutes** for packaging, short validation and explicit
`caesrbench-submit`. Keep a runnable submission ready before then; avoid long tests that
leave no time to inspect results or submit. `python3 /public/c2_tools.py package-check` is not submission.
This is workflow guidance within the development time budget stated at the top of this instruction.

You choose your development workflow and algorithms. Inspect videos/assets, code,
compile, train allowed models, run your own experiments and profile performance.
Prefer GPU where it helps; CPU and hybrid use are allowed. All work must fit the
declared resources. Network is unavailable; curated generic libraries and public
support are allowed. Reference engines, private code/data and test responses
are not available through the runtime or a remote service.

Submit submission.json with schema_version "1.0" and an argv entry command,
summary.md and all required
non-runtime code/assets, at most 5 GiB. Implement the init, advance and export_state
JSONL interface described in SDK.md and the release interface.json.
Fresh evaluation processes receive one initial state/control schedule at a time.
Development caches outside the frozen submission do not transfer.
No separate build stage: compile during development or include startup work in
the simulation budget. Reasoning/edits stop when development ends.

The evaluator constructs t=0 from its supplied initial state; this frame is unscored.
Evaluation compares full future trajectories to private ground truth.
Missing/invalid outputs are handled by the published fixed-denominator/validity
rules. Exact formulas and all scales are published in evaluation.json.
Public test tools can return your predictions and interface/runtime diagnostics,
but never numerical reference states or private accuracy scores.

The task declares the following limits in isolated cluster Pods:

| Stage | CPU cores | RAM GiB | GPUs | Writable storage GiB | Active time |
| --- | ---: | ---: | ---: | ---: | --- |
| Agent development | 16 | 32 | 1 | 50 | 60 min |
| Simulation / case | 16 | 32 | 1 | 50 | 30 min |
| Private scoring / case | 16 | 32 | 0 | 50 | 10 min |

## Test corpus and group reporting

The default corpus contains 12 cases: 6 ordinary and 6 challenge cases.
Each case uses the lowest 25% of 1,024 point scores, with τ = 0.5408 mm and k = 1.
Report the equal mean over all 12 cases as the overall score, plus the regular
and challenge 6-case means separately. Invalid cases remain zero in every
applicable denominator. Overall = (regular + challenge) / 2.
Challenge controls extrapolate amplitude, rate, direction/combinations and timing;
the objects, materials, initial world and reference simulator remain the same.
Six demonstration episodes form the current public corpus.

For challenge control bounds, consult `challenge_envelope.json`; it extends
the regular/demo bounds in `allowed_controls.json`.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.
