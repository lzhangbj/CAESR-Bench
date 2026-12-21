# D10.5 — Offline soft-gripper diagnosis

## 1. Objective

Infer the changed scalar physical field identities (one or more; the number is not given) and their current values from fixed paired original/changed RGB. One shared diagnosis must explain all sequences. Identification and value accuracy are the objective; there is no live target access. Aim to estimate every required field as accurately as possible. Only parameter-estimation accuracy affects the score; there are no efficiency points. Detailed scoring equations and constants are private. Public checks establish format and execution compatibility, not hidden accuracy.

Use the available time and resources to produce the most accurate diagnosis or
reusable estimator you can under the public evaluation criteria. Use only the
permitted evidence, observations and feedback. Missing hidden accuracy feedback
does not remove the objective to improve.

A valid format or passing interface check is only a starting point. Build a
complete candidate early, compare and improve candidates using permitted local
experiments, and preserve your best valid version. Continue while further work
reasonably promises meaningful improvement and enough time remains to finalize.
Candidate files can be saved; this does not permit restoring a hidden trajectory.
No extra explanation
file or output field is required. Reserve time to validate, package and explicitly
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

Use evidence_manifest.json for the public input index. Source and assets remain fully available. Field definitions are in field_contract.json; SDK/control metadata is also in interface.json where provided.

## 3. Physical boundaries

Canonical material, pneumatic or contact parameter fields changed (one or more; the number is not given).
Find their identities and current values using the complete original simulator and
three fixed paired RGB sequences. Geometry, rigid masses, gas temperature, camera
mounts, lighting, controls and numerical settings are fixed. `schema.json` lists
all editable fields of this model, their original values, units and positive
numeric domains. It is not filtered using the changed instance. No numeric target
state or live target connection is available. Every clip shares the same changes.

Authoritative physics is MuJoCo **3.3.2**, fixed **dt=0.0001 s**, implicitfast,
Newton, elliptic cones, 100 iterations, tolerance 1e-10. Controls update at dt;
RGB interval is 0.04 s. Blender **4.5.3 LTS** renders the physical transforms.
No cross-timestep convergence assumption is required.

Each 120 mm finger has 12 spatial rod links, bending, lateral and torsional
coordinates. Lateral/torsional stiffness is fixed at 4×/2× bending stiffness.
Cavity V=6e-6 + 1.2e-6 sum(bend angles) m³; pressure moment=(p-101325)×1.2e-6 N m.
Air is isothermal at 293.15 K. The shared 40 ml supply feeds independent inlet /
exhaust valves. Joint damping is rigidity times retardation divided by link length.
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

Write a UTF-8 JSON array to **/work/submission/diagnosis.json**. submission_template.json is a format skeleton showing the shape of one record; replace every placeholder. The list may hold as many records as you decide.

Select distinct scalar field identities, one record per quantity you conclude has changed: at least one record, at most one record per field of the contract; the number of records is your choice. Each changed quantity you report earns credit according to the accuracy of its value; a changed quantity you do not report earns nothing; reporting quantities that did not change lowers the score, and the more such records, the lower the score. Each explicitly indexed vector component is a scalar field; do not submit a whole vector. Every record has exactly `element`, `change_type`, `field`, `estimate`. Values are **current values, not deltas**, in the contract's units and frame. Aliases resolve before duplicate detection. Unknown identities, extra keys, duplicate fields/JSON keys, booleans, nonfinite values and domain/shape violations are rejected. The field-result JSON limit is 1048576 bytes.

The complete field identity contract is field_contract.json. It is not a shortlist of this instance's changed fields. The physical boundaries in section 3 still apply: the broad original-model identity catalogue may also describe fixed properties. A format-valid identity does not establish that it is permitted to change or actually changed. Use INTERFACE.md to query fields without reading the entire catalogue into context.

A syntax example from an unrelated fictional model is `{"element":"fictional_valve","change_type":"parameter","field":"opening_time","estimate":0.4}`. It is not a valid identity or answer for this task. Use the contract's actual change_type, units and identities.

Use the **public-check** command to check the artifact in its final location. For a field-result file, the byte-level CLI is `python /public/check_submission.py /work/result.json` (replace the argument with your actual result path). It uses the same strict decoder as final acceptance. It reports format/domain errors only, never correctness. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.


## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once; it must still pass the format check to count.
