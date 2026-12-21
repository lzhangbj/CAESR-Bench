# D10.5 — Offline soft-gripper world, simulator-source form

## 1. Objective

Some numeric physical quantities of the changed world differ from the original world (one or more; which and how many is not given). Find them from the fixed paired original/changed RGB recordings and edit a copy of the supplied simulator source so that it behaves like the changed world. You submit the modified simulator package itself. One modified simulator must explain all sequences; there is no live target access. Only how closely your simulator reproduces the hidden changed world's motion affects the score; there are no efficiency points. Detailed scoring equations and constants are private. Public checks establish packaging and syntax, not hidden accuracy.

Use the available time and resources to produce the most accurate
simulator you can under the public evaluation criteria. Use only the
permitted evidence, observations and feedback. Missing hidden accuracy feedback
does not remove the objective to improve.

A valid package or passing interface check is only a starting point. Build a
complete candidate early, compare and improve candidates using permitted local
experiments, and preserve your best valid version. Continue while further work
reasonably promises meaningful improvement and enough time remains to finalize.
Candidate files can be saved; this does not permit restoring a hidden trajectory.
No extra explanation
file is required. Reserve time to validate, package and explicitly
submit your selected candidate before the fixed deadline.

## 2. Provided information

Three 10-second sequences, total **30 simulated seconds**, include initialization
and settling. s01: 60 g empty rigid teapot, yaw 30 degrees; s02: same teapot,
yaw 90 degrees with staggered inflation and mid-motion vent; s03: 45 g rigid
figurine, opposite horizontal motion with a vent pulse. Lids and limbs are fixed.
Two synchronized cameras per world: fixed oblique and palm-mounted wrist.
The 12 MP4s are 640×480, 25 fps, exactly 10 seconds, timestamps 0..9.96 seconds.
World endpoints at 10 seconds are not an additional frame. There is no hidden warmup.
Calibration uses Blender camera coordinates (local -Z forward, +Y up), 36 mm
sensor width, horizontal sensor fit, square pixels and centered principal point.
The wrist mount is relative to the palm geom frame; its look-at is also in that
frame. Only fixed mounting calibration is supplied, never target camera motion.

Use evidence_manifest.json for the public input index. Source and assets remain fully available.

## 3. Physical boundaries

The changed world uses the same model equations and structure as the original; some of the
numeric physical quantities written in the simulator source differ (one or more; which and how
many is not given). Find them using the complete original simulator source and the paired RGB
sequences. The changes are among the physical quantities of the model; geometry, layout, camera
mounts, lighting, the recorded controls and the numerical solver settings are not changed. No numeric target state or live target
connection is available. Every clip shares the same changes.

Authoritative physics is MuJoCo **3.3.2**, fixed **dt=0.0001 s**, implicitfast,
Newton, elliptic cones, 100 iterations, tolerance 1e-10. Controls update at dt;
RGB interval is 0.04 s. Blender **4.5.3 LTS** renders the physical transforms.
No cross-timestep convergence assumption is required.

Each 120 mm finger has 12 spatial rod links, bending, lateral and torsional
coordinates. Lateral and torsional stiffness are proportional to bending stiffness.
The cavity volume is affine in the sum of the bend angles; the pressure moment on each
bend joint is the gauge pressure times that slope. Air is isothermal. A shared finite
supply plenum feeds independent inlet / exhaust valves. Joint damping is rigidity times retardation divided by link length.
Contact uses compound object surfaces with real handle openings. Fingers use
capsule contacts with a continuous visual envelope and rounded ends. This is an
authored reduced model inspired by three-finger pneumatic grippers, not a commercial
digital twin or chamber-wall FEM. Wall bulging, variable temperature, same-finger
self-contact and deformable object surfaces are outside this model. The working support plane is physical. Compact palm, cartridges and wrist hardware
are noncontact visual fixtures with a fixed inertial proxy. Their geometry is
public in `hardware.py`; the first two finger cells attach within each cartridge.
Hardware clearance from the object and free fingers is checked on the fixed
recordings. Arbitrary local controls are not guaranteed to avoid these fixtures.

The silicone surface is a voxel-tessellated union of the actual contact capsules
(0.3 mm voxel size), including their real rounded tips. It does not shrink the
contact radius or add carved surface grooves. The object uses the same analytic
compound primitives with ordinary polygon tessellation. Fixed videos and SDK
observations use the same renderer, 640×480 resolution, 8 Cycles samples, CUDA GPU
rendering, GPU OpenImageDenoise and AgX color transform. A single visible leased
GPU is required. Repeated observations reuse one Blender process; call `close()`
to release it. CPU mesh updates remain synchronized with every physical state. Lighting and materials are fixed. Finite
polygon/voxel resolution, denoising and MP4 encoding affect pixel precision.

## 4. Available capabilities

Inspect, copy, edit and simulate the complete original world; compare local hypotheses with the supplied RGB. Local reset and rewind are permitted. No new target observations, target client, private truth, maintainer solutions or review Sites are available.

INTERFACE.md contains SDK operations, controls, observations and runnable local examples. No correctness feedback is available.

## 5. Submission

Copy the public simulator package and edit your copy: `cp -r /public/caesrbench/tasks/d10_5_softgripper_v5 /work/submission/sim`, then change the numbers (or code) in **/work/submission/sim/** so that it simulates the changed world. The submission is that directory: a modified copy of the package `/public/caesrbench/tasks/d10_5_softgripper_v5`.

How it is evaluated: in a fresh container without network, with the same runtime and compiler, your package is imported on its own and run, without rendering, on control sequences you have not seen (a few seconds each, with the teapot or figurine of the supplied sequences in the scene), each from the simulator's own construction. The recorded positions of points on the fingers and on the grasped object, every 0.04 s, are compared over the run with those of the hidden changed world under the same controls. Closer trajectories score higher; an unmodified copy of the original simulator scores near the bottom; a sequence on which your package fails, raises, diverges, gives non-finite or misshaped output, or exceeds its wall-time limit scores zero for that sequence. Every evaluation sequence has a wall-time limit of about 5 times what the original simulator needs for it (at least 60 seconds); a simulator made much slower will time out. The task score is the mean over the sequences. Keep the calls listed in INTERFACE.md ("Calls the evaluation uses") working with the same signatures and meanings.

What is checked when you submit (nothing is run): /work/submission/sim is a directory with only regular files (links are not accepted), at most 64 files and 8 MiB in total, only `.py` and `.cpp` files, including `__init__.py`, `model.py`, `native.py` and `rollout.cpp`, and every `.py` file compiles with the runtime's Python 3.12 (syntax only; `__pycache__` is ignored). Other files in /work/submission are ignored.

Use the **public-check** command to run the same checks on /work/submission/sim. It reports packaging and syntax errors only, never correctness. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.


## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once; it must still pass the submission check to count.
