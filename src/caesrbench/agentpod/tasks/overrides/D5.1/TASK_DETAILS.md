# D5.1 — Build a simulator of interacting rigid bodies

Build a reusable simulator for the provided rigid bodies, tabletop, fixed fence
and moving pusher. Six calibrated multiview experiments show the response to
known pusher trajectories. Use those observations to construct the interactions
that predict all bodies' motion under new prescribed controls.
The action is an input; do not optimize a policy.

Inputs in public_manifest.json include visual/collision geometry, mass and inertia,
gravity/free-body behavior, initial conditions, pusher controls/interpolation,
six RGB demo sets with camera/timing data, basic geometric queries, generic
numerical support and interface/evaluation/budget definitions.
Interactions and their parameters or internal update rules are not supplied.
There are no numerical demo future states, forces or private-score feedback.

Geometry used for collision is explicit, including any difference from decorative
visual detail. Use the supplied known reset; any initial conditioning history is
included. A new case must not inherit memory from a previous case.
Build and maintain the interactions, compute the joint response and combine it
with the supplied component behavior. Basic queries and free-body tools do not
provide the interacting world's next state. You may replace them with equivalent
implementations or use other effective models.

## Output and evaluation

Return every dynamic body's position, XYZW orientation, linear velocity and
angular velocity at each requested time. Use the supplied per-case output schedule at 30 Hz.
Tests use known initial poses and prescribed controls; future body responses
are private. There are 12 tests: 6 ordinary and 6 challenging, using the same
objects and physical system as the six demonstrations. Challenging tests may
extrapolate to new push directions (including rotated pusher orientations),
leading-box yaw up to 40°, transverse staggering, a second contact stroke after
retreat, or greater diagonal support withdrawal. Pusher height is 0.16–0.51 m,
positions are within x=[-1.10,1.03] m, y=[-0.92,0.80] m, peak speed ≤4.2 m/s,
and top-body x offset ≤0.105 m. Parked objects may be repositioned clear of the
new push direction. Conditioning (0.5 s), horizon (5 s), interpolation and the
output interface remain unchanged. Initial poses and controls are supplied at
evaluation; there are no new demonstrations.
Each responsive body contributes 256 fixed area-uniform surface points. Compute
each point's full-trajectory mean distance error e in millimetres, then score it
as 100 / [1 + (e / s)^1] with the metric scale s: scored body points 27.45 mm. Each scored group has the metric scale max(3 x p, 0.05 x m): p = 5.732 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): scored body points 548.9 mm. The case score is the average of the globally lowest
25% point scores across all responsive bodies. Overall is the equal mean of all
12 case scores; regular/challenging means are also reported for analysis.
Whole-body geometric symmetries are respected. Conditioning has 5% temporal
weight; subsequent control intervals equally share 95%. Parked props earn no
points, but all four bodies and all future frames must be valid; incomplete or
invalid trajectories zero the case. See EVALUATION.md for the fixed sampling,
body sets, symmetry selection, aggregation and reporting contract.

## Development, submission and execution

You choose your development workflow and algorithms. Inspect videos/assets, code,
compile, train allowed models, run your own experiments and profile performance.
Prefer GPU where it helps; CPU and hybrid use are allowed. All work must fit the
declared resources. Network is unavailable; curated generic libraries and public
support are allowed. Reference engines, private code/data and test responses
are not available through the runtime or a remote service.

Submit submission.json with an argv entry command, summary.md and all required
non-runtime code/assets, at most 5 GiB. Implement the init, advance and export_state
JSONL interface described in SDK.md and the release interface.json.
Fresh evaluation processes receive one initial state/control schedule at a time.
Development caches outside the frozen submission do not transfer.
No separate build stage: compile during development or include startup work in
the simulation budget. Reasoning/edits stop when development ends.

The evaluator records the supplied exact t=0; no initial export is requested and it earns no prediction score.
Evaluation compares full future trajectories to private ground truth.
Missing/invalid outputs are handled by the published fixed-denominator/validity
rules. Exact formulas and the scale are published in evaluation.json (tau_mm there is the metric scale stated above; the judge reports at its native 5 mm and the official score is recomputed at this scale).
Public test tools can return your predictions and interface/runtime diagnostics,
but never numerical reference states or private accuracy scores.

All stages run in isolated cluster Pods. The execution budgets are:

| Stage | CPU cores | RAM GiB | GPUs | Writable storage GiB | Active time |
| --- | ---: | ---: | ---: | ---: | --- |
| Agent development | 16 | 32 | 1 | 50 | 60 min |
| Simulation / case | 16 | 32 | 1 | 50 | 30 min |
| Private scoring / case | 16 | 32 | 0 | 50 | 10 min |

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI remain in force; revised time limits are specified below. This public identity alone does not qualify a runtime or authorize execution.

Harbor budget revision d5-time-20261109-v1: execution has 1200 seconds per case; judging has 600 seconds per case; case-chain concurrency is 2. Stage and subprocess ceilings consume the original scope; retries do not reset it. Original submission, output, callback and file limits remain in force. Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.
