# D10.4 — Three-view forest-road diagnosis, dev-v3.4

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

The same unknown field identities AND new values apply across all supplied
sequences. Submit one shared diagnosis explaining all old/new pairs, not a
separate set of changes for each sequence.

Sequence-specific starting poses/headings, object or payload configurations and
control schedules disclosed in this task and its public records are known
experimental inputs. Differences in these settings BETWEEN sequences are not
additional hidden changes and must not be reported as changed fields.
Use each sequence's published setup and reset/settling procedure when replaying
candidate parameters. Match old and new recordings within the same sequence;
each pair uses the same known setup and commands.

Identical construction and inputs need not produce identical settled states,
motion, deformation, slip or body-mounted camera world trajectories after the
physical parameters change. These differences are outcomes to analyze from RGB,
not extra independent unknown initial-state or camera-setting changes. No target
numeric states or explanation of individual observed differences is supplied.


You receive the executable original model, equations/source, known terrain and
assets, original parameters, three control records, calibration and paired RGB.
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

Use evidence_manifest.json for the public input index. Source and assets remain fully available. Field definitions are in field_contract.json; SDK/control metadata is also in interface.json where provided.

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


All 37 independent mutable scalars are in schema.json, with the original values.
There are no hidden instance-specific candidate restrictions. Fixed properties
below cannot be submitted as changes in this version; source edits for local
hypothesis testing are permitted but do not expand the task's change space.

| Class | Mutable | Fixed / derived |
|---|---|---|
| Mass distribution | chassis mass (kg), cg_x and cg_y (m) | wheel/carrier/knuckle masses 33/8/4 kg; chassis covariance shape; payload mass and location disclosed per experiment; combined center and inertia derived by parallel-axis theorem |
| Tires, per wheel | unloaded gauge pressure Pa; friction coefficient; rotational damping Nm·s | R=.37 m, crown R=.09 m, width=.27 m, gas volume=.045 m³, gamma=1.4, atmosphere=101325 Pa, carcass K=22000 N/m, cubic K=8e6, contact damping=220 Ns/m |
| Suspension, per wheel | spring N/m; rebound and compression damping Ns/m; signed preload m | vertical slide links, travel [-.20,.14] m, fixed locations; no editable redundant link masses or inertias |
| Chassis losses | linear N·s/m and quadratic N·s²/m² drag | acts on horizontal COM velocities; no attitude stabilization |
| Steering | kp Nm/rad, kd Nm·s/rad, maximum torque Nm | common front command, bounded PD; fixed joint damping 20 Nm·s/rad |
| Braking | maximum torque Nm | smooth tanh wheel-speed law; same brake command for all wheels |
| Geometry/environment | none as hidden changes | known height surface/rock caps, rigid terrain, driver eye, convex mirror surfaces, camera intrinsics, light, vegetation (noncolliding outside corridor) |

Mass, tire pressures, spring stiffness, steering kp and torque limits must be
strictly positive. Damping, friction and drag are nonnegative. CG offsets and
preload are finite signed real values. Public legality does not guarantee every
arbitrarily extreme hypothesis remains inside the tire model's validity domain:
rollouts exceeding 0.07 m tire deflection fail explicitly. There are no sampling
ranges or integer grids in the public API.

At each wheel, five points over ±0.18 m along the wheel heading estimate the rigid
support envelope. They feed ONE pneumatic contact patch and gas volume, not five
independent springs. The known surface has embedded rounded rock caps (8–13 cm),
transverse slope and low undulations. The render mesh samples this function on a
0.1 m grid; normal contact evaluates it analytically. This is a bounded envelope
approximation, not exact multi-point sidewall contact or a model of sharp cliffs.
Four chassis underside corners have normal penalty contact (180000 N/m and
2000 Ns/m); no underside sliding friction is modeled. The supplied demonstrations
stay supported and do not claim airborne/recontact validation.

Pneumatic law: lost volume π√(R·C)d²; patch area 2π√(R·C)d;
absolute gas pressure p_abs V^gamma=constant. Elastic normal force is gauge
pressure×area plus carcass Kd+K3d³. Damping is nonadhesive. Tangential brush force
uses deformation-dependent patch length and friction saturation. Suspension
compression and rebound use separate velocity signs. All source is supplied.

## 4. Available capabilities

Inspect, copy, edit and simulate the complete original world; compare local hypotheses with the supplied RGB. Local reset and rewind are permitted. No new target observations, target client, private truth, maintainer solutions or review Sites are available.

INTERFACE.md contains SDK operations, controls, observations and runnable local examples. No correctness feedback is available.

## 5. Submission

Write a UTF-8 JSON array to **/work/submission/diagnosis.json**. submission_template.json is a format skeleton showing the shape of one record; replace every placeholder. The list may hold as many records as you decide.

Select distinct scalar field identities, one record per quantity you conclude has changed: at least one record, at most one record per field of the contract; the number of records is your choice. Each changed quantity you report earns credit according to the accuracy of its value; a changed quantity you do not report earns nothing; reporting quantities that did not change lowers the score, and the more such records, the lower the score. Each explicitly indexed vector component is a scalar field; do not submit a whole vector. Every record has exactly `element`, `change_type`, `field`, `estimate`. Values are **current values, not deltas**, in the contract's units and frame. Aliases resolve before duplicate detection. Unknown identities, extra keys, duplicate fields/JSON keys, booleans, nonfinite values and domain/shape violations are rejected. The field-result JSON limit is 65536 bytes.

The complete field identity contract is field_contract.json. It is not a shortlist of this instance's changed fields. The physical boundaries in section 3 still apply: the broad original-model identity catalogue may also describe fixed properties. A format-valid identity does not establish that it is permitted to change or actually changed. Use INTERFACE.md to query fields without reading the entire catalogue into context.

A syntax example from an unrelated fictional model is `{"element":"fictional_valve","change_type":"parameter","field":"opening_time","estimate":0.4}`. It is not a valid identity or answer for this task. Use the contract's actual change_type, units and identities.

Use the **public-check** command to check the artifact in its final location. For a field-result file, the byte-level CLI is `python /public/check_submission.py /work/result.json` (replace the argument with your actual result path). It uses the same strict decoder as final acceptance. It reports format/domain errors only, never correctness. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.


## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once; it must still pass the format check to count.
