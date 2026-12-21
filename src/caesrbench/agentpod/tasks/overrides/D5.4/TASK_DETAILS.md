# D5.4 — Predict a quadruped towing a passive cart

Implement `rollout(task, support)` in a Python solution file. This is response
prediction under supplied motor commands, not locomotion-policy design.
Return `time_s` (121,), `qpos` (121,32), `qvel` (121,30) at 20 Hz for 6 seconds,
including the supplied t=0 state. Arrays must be finite and free-body quaternions
normalized. The runner validates finite arrays, shape, the exact 20 Hz clock, and absolute
quaternion norm error <= 1e-6. The host validates again and scores corresponding
visual surface positions; the runner has no answers or scoring implementation.
The selected maintained corpus and interface are declared in corpus.json and contract.json.

## Supplied vs your work

Supplied component support advances contact-disabled articulated dynamics,
actuators, passive damping and internal joint bearing-friction/limit constraints.
It returns kinematics, point Jacobians, mass matrix and smooth force terms at
states you supply. It does **not** detect/resolve ground contacts or create a
robot/cart tow force. With zero external loads the robot and cart fall.

Implement all interactions between bodies: contact of the collision geometry
(especially feet and wheels against ground) and the tow hitch between the two
hitch points. The components are given: bodies, masses and inertias, joints with their damping, friction loss and limits, actuators and controller, collision shapes and poses, and the two hitch points. The laws and parameters of the interactions between bodies (ground contact of feet, wheels and bodies; the tow hitch), including their numerical conventions, are not given. The following quantities are intentionally withheld: per collision geom friction, contact dimension, solver reference/impedance/mix, margin, gap, priority; the tow element's stiffness, damping, rest length, force law and the two descriptive notes of the connector (the mass of the tow arm itself is given); the contact-related solver options, the solver settings, the update schedule of the interactions and the reference engine version. Where they would appear in the files, the string "<withheld>" stands in their place. It is not a physical value; it only marks that the quantity is hidden. Determine these quantities yourself from the demonstrations and put your own values in your program. Using a placeholder as if it were a value is an error. The six demonstration videos, with their controls, cameras, timestamps and the shared initial state, are the only evidence.
Contact and internal bearing constraints interact:
your contact solve may need to iterate with the component response. Do not treat
a contact-free component solve as a full-system response oracle.

Pass your interaction loads to `step` as one 30-vector of generalized forces; map
world forces and moments with `point_jacobian`. The link drawn between the hitch
points in the videos is a display aid, not a scored body.

## State, commands and ordering

Generalized positions: robot free root [0:7] (xyz then quaternion wxyz), robot
12 joints [7:19], cart free root [19:26], six wheel/swivel hinges [26:32].
Velocities use root translational/rotational 6-vectors, so robot root [0:6],
robot joints [6:18], cart root [18:24], wheel/swivel hinges [24:30]. Exact joint
names, axes, addresses and bounds are in model.json. These indices are fixed.

`state` contains qpos, qvel, time_s and qacc_warmstart (30, numerical integration
memory, initially zero). Pass returned memory to the next component step.
The support is stateless between requests; it resets from the complete state.
There are no activated motors or hidden plugin states in this model.

At each tick: evaluate the supplied motor command, evaluate your coupled external
loads at the current full state, then call `step(state, torque, loads, dt_s)`.
Use an integer tick times dt for command timing, not accumulated floating time.
Position and velocity targets interpolate linearly at 100 Hz; feedforward torque
is held over 10 ms. PD gains and torque clipping limits are public.
PD feedback is evaluated at every integration step. There is no additional fixed-period hold of the PD output.
The exact initial state is supplied; do not settle it again at a new timestep.
`actuator_torque` implements those known actuator rules. Default dt is 0.00025 s;
smaller component steps are supported (1e-5 <= dt <= .01), with output clocks fixed.
Component parameters are in model.json; interaction laws and parameters are not
given (`"<withheld>"` there). The component integrates each step with a
semi-implicit Euler, implicit in the velocity derivatives of joint damping and actuator forces;
interaction_force is held constant over each step.

## Support library API

The component is a prebuilt library loaded into your process. Reading, patching or bypassing its memory or code is not allowed; use only the four operations.
`sdk.SupportClient()` loads it; the runner passes it to `rollout` as `support`. It exposes only:

- `geometry(state)`: body/geom world positions/rotation matrices and hitch points.
- `point_jacobian(state, body_id, point_world)`: translational/rotational 3x30 maps.
- `smooth_dynamics(state, torque)`: 30x30 mass, bias, smooth passive and actuator
  forces; no contact force, contact manifold or resolved trajectory.
- `step(state, torque[12], interaction_force[30], dt_s)`: next complete state,
  with no contact and no tow force applied; only interaction_force is added.

Arrays/lists are accepted and converted to float64. Model/time/force
inputs cannot select files, hidden cases, solver flags or a reference resolver.
Invalid and nonfinite inputs are rejected with ValueError, as by the former client. Unlike the former
service there is no limit on the number of calls and no request-size limit (there is no connection
to close). The library does not
know which control sequence is being evaluated.

Geom type codes: plane=0, sphere=2, capsule=3,
ellipsoid=4, cylinder=5, box=6. Sizes are half-extents/radii; capsule and
cylinder axes are local +Z. Joint types: free=0, ball=1, slide=2, hinge=3.
No colliding mesh geometry is present. Visual demonstrations are observations, not numeric answers.

## Run

From this public directory (or use `run_demo T2_replant SOLUTION`, which also checks the output):

```bash
python runner.py --case demos/T2_replant/task.json --solution solution_template.py --output result.npz
```

`zero_interactions.py` is a runnable, deliberately incorrect plumbing baseline.
It supplies no contacts or tow force, so it must not reproduce the grounded demos.
The implementation template intentionally requires you to write the interactions.
The six public demonstrations are exactly the IDs listed in corpus.json, including T1_combo and T2_replant. The twelve core controls and reference responses are not development feedback; historical exposure is recorded separately. The reference model, correct resolver and host implementation are excluded from this directory.

## Video provenance

All delivered videos use the matching current 0.25 ms reference simulation. Per-demo timestamps.json and task.json define the exact clock.

## Pilot runtime and metric

Python 3.12 with NumPy 1.26.4 and SciPy 1.13.1. The complete package includes solution.py exporting rollout(task, support), plus any package-local auxiliary modules and data. No subprocesses, threads or external network;
BLAS uses one thread. The support library is the only component interface.

Per evaluation case: one Pod with 1 CPU and 2 GiB of memory; 1200 s wall time.
There is no limit on the number of support calls.
The total development budget is 3600 active seconds (60 minutes); token usage is counted without a cumulative task quota. Runtime errors are not evidence of physical difficulty.

Outputs must have exactly the three required arrays. The host excludes t=0 and uses 5,248 fixed visual surface samples across four equally weighted groups: robot body, robot feet, cart chassis and cart wheels. Each surface unit uses root-mean-square future Euclidean distance normalized by its group's metric scale (robot body 8.757 mm, robot feet 8.705 mm, cart chassis 8.705 mm, cart wheels 8.705 mm), mapped to 100/(1+r). Each scored group has the metric scale max(3 x p, 0.05 x m): p = 2.902 mm is the size of one pixel of the finest public demonstration view at the scored objects, and m is the error of the prediction that holds the initial state unchanged to the end (weighted mean over the worst 25% of the group, averaged over the 12 evaluation cases): robot body 175.1 mm, robot feet 158.5 mm, cart chassis 78.19 mm, cart wheels 78.95 mm. The weighted lowest 25% of unit scores is primary; report 10%, 50% and 100% too. Wheel spin is excluded for axisymmetric tyres. qvel must be valid but has no independent score. All six public demos now provide full matching 0.25 ms reference videos. See METRIC.md.

All six demos now provide complete side and oblique RGB videos from the matching 0.25 ms reference simulation, 121 frames at 20 Hz over 0–6 s. Per-demo timestamps.json and calibrated camera files define the exact clock. No historical stills or mismatched 2 ms videos are used as current observations.

The 3600-second development deadline is the sole total budget: no total model/token/demo count cap or final 150-second restriction. A physical rollout keeps its 1200-second limit. The submission package is read-only and at most 5 GiB.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI remain in force; revised time limits are specified below. This public identity alone does not qualify a runtime or authorize execution.

Harbor budget revision d5-time-20261109-v1: execution has 1200 seconds per case; judging has 600 seconds per case; case-chain concurrency is 1. Each evaluation case runs your program for at most 1200 seconds in its own Pod with 1 CPU and 2 GiB of memory; `run_demo` stops a public run after 1200 seconds. There is no limit on the number of support calls. Retries do not reset the deadline. Original submission and output limits remain in force. Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.
