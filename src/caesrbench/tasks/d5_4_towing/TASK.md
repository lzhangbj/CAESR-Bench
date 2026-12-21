# D5.4 — Predict a quadruped towing a passive cart

Implement `rollout(task, support)` in a Python solution file. This is response
prediction under supplied motor commands, not locomotion-policy design.
Return `time_s` (121,), `qpos` (121,32), `qvel` (121,30) at 20 Hz for 6 seconds,
including the supplied t=0 state. Arrays must be finite and free-body quaternions
normalized. The runner validates finite arrays, shape, the exact 20 Hz clock, and absolute
quaternion norm error <= 1e-6. The host validates again and scores corresponding
visual surface positions; the runner has no answers or scoring implementation.
This is a limited challenge pilot, not an official release.

## Supplied vs your work

Supplied component support advances contact-disabled articulated dynamics,
actuators, passive damping and internal joint bearing-friction/limit constraints.
It returns kinematics, point Jacobians, mass matrix and smooth force terms at
states you supply. It does **not** detect/resolve ground contacts or create a
robot/cart tether force. With zero external loads the robot and cart fall.

Implement external contacts for responsive collision geometry (especially feet
and wheels against ground), unilateral connector activation, equal/opposite
point loads and within-step synchronization. Use actual simultaneous robot/cart
states to evaluate the hitches. Contact and internal bearing constraints interact:
your contact solve may need to iterate with the component response. Do not treat
a contact-free component solve as a full-system response oracle.

`connector_internal(extension, rate, parameters)` supplies k*x+c*v without
clamping or activation. You own the slack rule and noncompression. At length <=L
tension must be zero; otherwise use max(0, trial force). Map world forces to the
30 generalized velocity coordinates using point Jacobians, including hitch
moments. The two world forces must cancel. A slack display curve is not a
physical rope state; no waves/wrapping/rope-ground interactions are modeled.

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
PD feedback, tether forces and external contact response are evaluated at every
integration step. There is no additional fixed-period hold of the PD output.
The exact initial state is supplied; do not settle it again at a new timestep.
`actuator_torque` implements those known actuator rules. Default dt is 0.00025 s;
smaller component steps are supported (1e-5 <= dt <= .01), with output clocks fixed.
Native component integration is MuJoCo 3.3.7 implicitfast. Physics parameters,
including all relevant native solver options, are explicitly in model.json.

## Socket API

The evaluator/maintainer launches a host-side component service and supplies the
Unix socket path. `SupportClient` exposes only:

- `geometry(state)`: body/geom world positions/rotation matrices and hitch points.
- `point_jacobian(state, body_id, point_world)`: translational/rotational 3x30 maps.
- `smooth_dynamics(state, torque)`: 30x30 mass, bias, smooth passive and actuator
  forces; no contact force, contact manifold or resolved trajectory.
- `step(state, torque[12], interaction_force[30], dt_s)`: next complete state,
  with native external contacts disabled and no tether automatically applied.

Arrays/lists are accepted by the client and serialized as JSON. Model/time/force
inputs cannot select files, hidden cases, native flags or a reference resolver.
Unsupported operations and nonfinite inputs are rejected. The service does not
know which control sequence is being evaluated.

Geom type codes follow the pinned native model: plane=0, sphere=2, capsule=3,
ellipsoid=4, cylinder=5, box=6. Sizes are native half-extents/radii; capsule and
cylinder axes are local +Z. Joint types: free=0, ball=1, slide=2, hinge=3.
Use body transforms and published contact masks/exclusions/solver parameters.
`collision_exclusions` stores native `exclude_signature` body-pair values; contacts between a
body and its parent are filtered according to native_options. No colliding mesh
geometry is present. Visual demonstrations are observations, not numeric answers.

## Run

From this public directory, with a provided running support socket:

```bash
python runner.py --case demos/T2_replant/task.json --solution solution_template.py --socket /path/to/support.sock --output result.npz
```

`zero_interactions.py` is a runnable, deliberately incorrect plumbing baseline.
It supplies no contacts or tether, so it must not reproduce the grounded demos.
The implementation template intentionally requires you to write the interactions.
All seven included controls have already been publicly reviewed and are development
demos, including names beginning T. Fresh held-out controls/answers, native model,
correct resolver and host implementation are excluded from this directory.

## Observation provenance

Current observations replay the r3 reference at 0.25 ms. Each development case
has side/oblique PNGs at 3.5 s; T2_replant also has full side/oblique videos.
`task.json` lists available observation files and their reference timestep.
Images are observations, not numerical response arrays.

The maintenance public candidate also contains `video_frames/index.json` and
PNG frames decoded from the already-public r3 T2 videos. Use `read_public` on
that index and its PNG paths; every frame includes case, view, version and time.
This works with the existing PNG-only image tool. Other cases retain their
existing stills; historical 2 ms videos are not relabeled as r3.

## Pilot runtime and metric

Python 3.12 with NumPy 1.26.4 and SciPy 1.13.1. A single Python solution file
exports rollout(task, support). No subprocesses, threads or external network;
BLAS uses one thread. The SDK socket is the only host interface.

Per rollout: one shared CPU affinity for learner/support; 900 s wall time;
900 CPU seconds and 2 GiB virtual address space per process; 500,000 total
support requests (invalid requests count); 16 MiB per file; workspace monitored
at 64 MiB / 128 files. Request/response caps: 1 MiB / 4 MiB. Call timeout 30 s.
The completed P5 protocol used 1,800 s development, at most 12 development runs,
Model calls, accumulated tokens and public test counts are telemetry only; the original 6000-second deadline is the sole total development budget. Runtime errors are not evidence of physical difficulty.

Outputs must have exactly the three required arrays. The host excludes t=0,
uses 5,248 fixed visual surface samples and four equally weighted groups:
robot body, robot feet, cart chassis, cart wheels. Group RMS errors map to
100 * mean(exp(-RMS / 0.01 m)); wheel spin is excluded for axisymmetric tyres.
qvel must be valid but has no independent score. Current r3 observations are
in demos/; the prepared pilot also provides them in observations_r3/.
