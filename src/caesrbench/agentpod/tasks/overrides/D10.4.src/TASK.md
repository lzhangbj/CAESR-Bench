# D10.4 — Three-view forest-road world, simulator-source form

## 1. Objective

Some numeric physical quantities of the changed world differ from the original world (one or more; the number is not given). Find them from the fixed paired original/changed RGB recordings and edit a copy of the supplied simulator source so that it behaves like the changed world. You submit the modified simulator package itself. One modified simulator must explain all sequences; there is no live target access. Only how closely your simulator reproduces the hidden changed world's motion affects the score; there are no efficiency points. Detailed scoring equations and constants are private. Public checks establish packaging and syntax, not hidden accuracy.

Use the available time and resources to produce the most accurate simulator you can under the public
evaluation criteria. Use only the permitted evidence, observations and feedback. Missing hidden
accuracy feedback does not remove the objective to improve.

A valid package or passing interface check is only a starting point. Build a
complete candidate early, compare and improve candidates using permitted local
experiments, and preserve your best valid version. Continue while further work
reasonably promises meaningful improvement and enough time remains to finalize.
Candidate files can be saved; this does not permit restoring a hidden trajectory.
No extra explanation
file is required. Reserve time to validate, package and explicitly
submit your selected candidate before the fixed deadline.

## 2. Provided information

The same unknown changes apply across all supplied sequences. Submit one shared
simulator explaining all old/new pairs, not a separate simulator for each sequence.

Sequence-specific starting poses/headings, object or payload configurations and
control schedules disclosed in this task and its public records are known
experimental inputs. Differences in these settings BETWEEN sequences are not
additional hidden changes and must not be built into the simulator as changes.
Use each sequence's published setup and reset/settling procedure when replaying
candidate simulators. Match old and new recordings within the same sequence;
each pair uses the same known setup and commands.

Identical construction and inputs need not produce identical settled states,
motion, deformation, slip or body-mounted camera world trajectories after the
physical quantities change. These differences are outcomes to analyze from RGB,
not extra independent unknown initial-state or camera-setting changes. No target
numeric states or explanation of individual observed differences is supplied.


You receive the executable original simulator source (`/public/sdk`; the physical
quantities of the original world are the numbers written in its modelling code),
known terrain and assets, three control records, calibration and paired RGB. The
recordings named "old" show the original world; those named "new" show the changed world.
No target pose, wheel speed, force, pressure, depth, masks or live target access is
provided. You may edit and simulate the local model, inspect its state, reset,
rewind, run your own controls, and select timestamps for all three rendered views.
The rendered views are front, left mirror interior and right mirror interior.
Mirrors use physical specular reflection on convex paraboloids (R=1.2 m) from a fixed driver eye; there is no
rear camera, stabilized camera or target-dependent tracking.

Each old/new pair executes the same controls and payload. Sequences are 9, 9 and
10 seconds (28 seconds total), with zero payload, centered 250 kg, then 250 kg
at body x=-0.65 m. Each world starts from the disclosed construction and settles
for 2 seconds with brakes applied, then sets time to zero. Settling is unobserved
initialization with no driving experiment. Controls run at 30 Hz; images at 15 Hz
on [0,duration), with the last image 1/15 second before the terminal state.
Vehicle/body x is forward, y left, z up; SI units; quaternion wxyz.

Use evidence_manifest.json for the public input index. Source and assets remain fully available.

## 3. Physical boundaries

Authoritative engine: MuJoCo 3.3.2, implicitfast, dt=1/1500 s, gravity 9.81 m/s²,
Newton solver with MuJoCo defaults (100 iterations, tolerance 1e-8). Control is
per-wheel drive torque [-500,500] Nm, common front steering [-0.35,0.35] rad and
brake fraction [0,1]. Drive can reverse. Body trajectories are not prescribed.
Renderer: Blender 4.5.3 LTS, GPU Cycles, 16 samples, GPU OpenImageDenoise, fixed geometry,
lighting and calibration. The front output is 640×360; mirror outputs are fixed
equal 268×154 native pixel crops recorded in camera_calibration.json. Both use fixed centered integer crops within their original rendered borders. Do not stretch mirrors
for measurement. Display composites may letterbox the native images.

The model is an idealized rigid vehicle with reduced independent suspension and
pneumatic tires on rigid rounded rock relief. It is not an empirical commercial
vehicle or a soil/sidewall/finite-element model. The detailed physical scope follows below.

The known environment includes mixed forest, grass, scanned roadside stones and
static clouds. These visual assets are identical across paired worlds. Vegetation,
roadside dressing and material bump mapping do not add contact bodies; tire
contact uses the supplied analytic terrain, including the seven embedded rounded
rock features. The supplied driving sequences stay clear of the large decorative
stones. The extended background uses the same terrain height function.


The changed world uses the same model equations and structure as the original; it
differs only in some of the numeric physical quantities written in the modelling
code. The changes are among the physical quantities of the model; the terrain and
scene, the cameras and lights, the solver settings, the payloads of the sequences
and the recorded controls are not changed.

Arbitrarily extreme values may leave the tire model's validity domain:
rollouts exceeding 0.07 m tire deflection fail explicitly.

At each wheel, five points over ±0.18 m along the wheel heading estimate the rigid
support envelope. They feed ONE pneumatic contact patch and gas volume, not five
independent springs. The known surface has embedded rounded rock caps (8–13 cm),
transverse slope and low undulations. The render mesh samples this function on a
0.1 m grid; normal contact evaluates it analytically. This is a bounded envelope
approximation, not exact multi-point sidewall contact or a model of sharp cliffs.
Four chassis underside corners have normal penalty contact; no underside sliding
friction is modeled. The supplied demonstrations
stay supported and do not claim airborne/recontact validation.

Pneumatic law: lost volume π√(R·C)d²; patch area 2π√(R·C)d;
absolute gas pressure p_abs V^gamma=constant. Elastic normal force is gauge
pressure×area plus carcass Kd+K3d³. Damping is nonadhesive. Tangential brush force
uses deformation-dependent patch length and friction saturation. Suspension
compression and rebound use separate velocity signs. All source is supplied.

## 4. Available capabilities

Inspect, copy, edit and simulate the complete original world; compare local hypotheses with the supplied RGB. Local reset and rewind are permitted. No new target observations, target client, private truth, maintainer solutions or review Sites are available.

INTERFACE.md contains SDK operations, controls, observations, the calls the evaluation uses and runnable local examples. No correctness feedback is available.

## 5. Submission

Copy the public simulator package and edit your copy: `cp -r /public/sdk /work/submission/sim`, then change the numbers (or code) in **/work/submission/sim/** so that it simulates the changed world. The submission is that directory: a modified copy of `/public/sdk`.

How it is evaluated: in a fresh container without network, with the same runtime, your package is imported on its own and run on action sequences you have not seen (throttle, steering and brake profiles of similar duration, with known payloads), each from the simulator's own construction and 2-second settling. The recorded positions of points fixed to the chassis and of the wheel centres are compared, over the whole run, with those of the hidden changed world under the same actions. Closer trajectories score higher; an unmodified copy of the original simulator scores near the bottom; a sequence on which your package fails, raises, diverges, gives non-finite or misshaped output, or exceeds its wall-time limit scores zero for that sequence. Every evaluation sequence has a wall-time limit of about 5 times what the original simulator needs for it (at least 60 seconds). The task score is the mean over the sequences. Keep the calls listed in INTERFACE.md ("Calls the evaluation uses") working with the same signatures and meanings.

What is checked when you submit (nothing is run): /work/submission/sim is a directory with only regular files (links are not accepted), at most 64 files and 8 MiB in total, only `.py` files, including `__init__.py` and `model_v3.py`, and every `.py` file compiles with the runtime's Python 3.12 (syntax only; `__pycache__` is ignored). Other files in /work/submission are ignored.

Use the **public-check** command to run the same checks on /work/submission/sim. It reports packaging and syntax errors only, never correctness. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.


## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once; it must still pass the submission check to count.
