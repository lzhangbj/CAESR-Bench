# D6.5 material SDK — d6.5-permanent-pilot-v2

## Submission

`material.py` exports `class Material` with:

```python
initial_state(context) -> state
evaluate(F, state) -> (U, P, proposed_state)
```

`context` contains `triangle_count=512`, dimensionless initial `rest_material_coordinates` (289×2), and `triangles` (512×3). `F` is a float64 array (512×3×2), the trial surface deformation gradient relative to the initial material mesh. `U` is one dimensionless incremental potential density per triangle (512,); `P=dU/dF` has shape (512,3,2). Normalize energy/stress by μ=300000 Pa, positions by L=0.16 m; thickness is 0.003 m. The environment supplies area integration, incompressible-geometric bending regularization, external work and equilibrium. Do not include bending or external loads in `U,P`.

`state` may contain dictionaries (string keys), lists, finite scalar values, and finite real NumPy arrays, with serialized size ≤8 MiB. Array dtype and dimensions survive checkpoints. There is no imposed hidden state representation. The environment passes copies to `evaluate`, never committed references. `evaluate` must be deterministic and side-effect-free: do not modify module/object globals, accumulate history during trial calls, cache answers by callback count, read case identity or write geometry. All persistent material memory must be in the returned state. The solver commits that state only after accepting an equilibrium increment. Rejected optimizer trials discard it. `DomainError` from the SDK signals inadmissible trial geometry; other exceptions fail the run. Return finite correctly shaped arrays, and an energy-consistent stress; the optimizer uses your gradient.

The environment may subdivide a failing displacement/force increment, committing accepted subincrements in order; spring increments use the exact frozen discretization. State remains continuous through all rounds. `checkpoint.json` contains your own state, current solved geometry, last target/force, boundary indices and the control quantities the runner derived for the current stage; it does not contain reference state. It is intended for debugging and exact continuation, not partial scored submissions.

## Outputs and score

The runner writes `trajectory.npz` with `x_m` of shape (T,289,3) and integer `frame_ids`, plus `run.json` and an own-state checkpoint. A scored run includes **every** state from frame 0 through the final frame, in order. The scorer selects `evaluation_frames`, uses `phase_by_frame`, preserves pose, and uses nodal weights equal to one third of each incident initial triangle area, normalized to one.

The final completely unloaded endpoint and three hold frames belong to `unloaded`; earlier decreasing-load frames belong to `unloading`; increasing-load frames belong to `loaded`. Equal phase weighting prevents repeated tail frames from dominating the score. The current rational curve uses a 13.55 mm scale; the former exponential score is retained only as a labelled legacy diagnostic; it is distinct from the accepted 7.5 mm A/B physical challenge gate. No agent pass/fail difficulty threshold is inferred from the reference check.

## Runtime and limits

Python, NumPy 1.26.4, SciPy 1.13.1, Pillow and ffmpeg are available in the isolated development runtime. The environment source is read-only. Implement only the material module; maintainer evaluation runs the original environment with the submitted module, ignoring any modified runner. Checkpoint/trial correctness and stress consistency are part of preflight. Numerical solver residual acceptance is 2e-7 in dimensionless units, following qualified v8. No Blender is needed for numerical prediction; existing RGB was rendered with Blender 4.5.3 LTS.

The prepared pilot controller allows one explicit opt-in run, 3600 total development seconds with no additional request-count or cumulative-model-time cap, and development commands bounded by the original remaining deadline. Evaluation is subsequent and score-blind during development. Reference and scoring files are never mounted into the agent sandbox. No fallback provider/model is permitted.

Time limits for new runs: 3600 seconds total development, including model calls, tools and finalization; development tools and finalization may use the original remaining deadline; no separate per-tool or packaging quota. Frozen evaluation execution has 1200 seconds per case; subsequent independent scoring has 600 seconds per case. In evaluation the solver runs in a separate container and calls your material over a network connection (about 0.2 ms per call, three calls per energy evaluation); the 1200-second limit per case includes this. No additional model-request-count or cumulative-model-time cap applies. See `budget.json`.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.
