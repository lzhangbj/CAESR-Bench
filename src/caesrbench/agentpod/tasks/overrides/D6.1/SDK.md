# D6.1 — multi-impactor executable interface

**Point-output interface unchanged from the historical 24-case release; current selection contains 12 core cases.**
The public export includes a matching machine-readable `interface.json`.
[SUPPORT.md](SUPPORT.md) defines the optional process hooks;
[contract.json](contract.json) defines the public interface and resource limits.
Release qualification is checked by the maintainer.
Interface changes require renewed qualification and must preserve
agent freedom over material response and state.

The optional host is invoked as
`python -m caesrbench.tasks.d6_1_process.serve --process my_module:MyProcess`.
The process is required; there is no original/default material model. The host
handles JSONL, known controls and material-point export. Its default internal step is
1/960 s, independently of the 60 Hz export cadence. This is a convenience path;
the submission may implement the outer contract using its own simulator.

## Lifecycle and coordinates

Use stdin/stdout JSONL with request_id, method and payload; replies echo request_id,
status and output. Diagnostics go to stderr. Fresh process and material reset per
case. SI units, right-handed Z-up, quaternions XYZW, rigid origins at each mesh COM.

| Method | Input | Obligation |
| --- | --- | --- |
| init | scene_path; control_program (including initial tool states); output_times_s; output_directory | Start at t=0 with fresh agent-owned material state |
| advance | Positive dt_s | Advance to current time + dt_s, resolving every intervening event; own internal steps/solver allowed |
| export_state | Requested current time | Return time_s, material points_path and rigid_states for every supplied object; no state mutation |
| capture_complete | time_s and copied flag | Acknowledge that the harness has finished reading the exported file; reuse is now allowed; do not advance simulation |

Capture every 1/60 s from t=0 through the final timestamp; tolerance 1e-6 s. Validate
initial output without awarding credit. Export cadence is not an integration step.
Demo videos capture the same times; frames include both endpoints.

At a release/capture boundary, finish the preceding coupled physical interval before
applying the event. Exports at the boundary describe the state after the event.
Do not apply a release velocity early while retaining a held body's effective mass.
The supplied controller exposes `apply(..., before_events=True)` for the left limit
and `interval_endpoint(...)` to advance prescribed motion while restoring parked
poses after a provisional rigid solve. Agent integrations may implement equivalent
semantics without using these helpers.

## Scene assets and control schema

Each tool record declares object_id, render/collision mesh paths, COM convention,
mass_kg, inertia_kg_m2, contact settings and initial pose/velocities. Tools are S/B/W
as geometry identities only, not material-law hints. Ground and material geometry,
density, texture and known preparation are explicit. All tool shapes are public.

A control program contains duration_s, output_hz and ordered events. Each event has:
object_id; release_time_s; capture_time_s; release_position_m;
release_quaternion_xyzw; launch_linear_velocity_m_s; launch_angular_velocity_rad_s;
withdraw_end_s; clearance_position_m; transport_end_s; destination_position_m;
destination_quaternion_xyzw. Schema validates references, ordered finite times,
quaternions, physical ranges and non-overlapping dynamic-tool windows. Any separate
prepositioning moves are explicit commands under the same prescribed-motion policy.

Only one impactor is dynamically released at a time. Other tools are held at known
safe poses. Tool switching is a control event, not a material reset, object teleport
or disappearance. Before a tool's first release, it must have been continuously
positioned at its declared launch pose; init may already place the first tool there.
The generator publishes actual commands and the harness executes them identically.

## Public actuator policy

- Held: impose the known pose, clear of the material. Known parking tools remain held.
- Release: position/orientation are continuous; apply the explicit commanded linear
  and angular velocity impulse, then use free dynamic mechanics/coupling. First
  corpus has zero commanded angular velocity; do not zero spin during free response.
- Capture: take over the submission's own current pose/velocities, never reference
  response coordinates. Over the declared withdrawal interval use a quintic
  translation matching current position/velocity/zero acceleration and the clearance
  endpoint/zero velocity/zero acceleration.
- Withdrawal rotation: smoothly reduce captured spin with
  ω(u)=ω_capture × (1−3u²+2u³), u in [0,1], integrating from captured orientation.
- Transport: after clearing contact, translate to the destination with a quintic
  zero-end-velocity/acceleration path. Rotate from the resulting orientation to the
  commanded destination using shortest-arc quaternion interpolation with smoothstep
  s(u)=10u³−15u⁴+6u⁵. Both endpoint angular velocities are zero. Handle quaternion
  sign/180-degree ambiguity deterministically and publish the implementation.
- Hold the target pose until the next declared event. Any tool switch completes the
  outgoing tool's clearance before incoming contact. Material evolves throughout.

Use a public controller utility with deterministic fixtures for all solvers. Qualify
swept whole-tool clearance, especially wedge tips/box corners; a center-height check
alone is insufficient. The prescribed path depends on each simulator's capture state,
so executed trajectories can differ. Demo metadata gives commands, not the executed
numeric reference paths. Prescribed rigid motion earns no score.

The ordinary corpus uses 6 s/two-release and 9 s/three-release programs.
The challenging split adds 9 s programs with four to six releases.
Actual event times and allowed bounds are supplied in machine-readable controls;
do not infer them from prose, reference impact times or filenames. The earlier
20 s/six-release proposal is not the current qualification target.

## Outputs and validation

export_state returns time_s, points_path and rigid_states. Each rigid state has
object_id, position_m[3], quaternion_xyzw[4], linear_velocity_m_s[3] and
angular_velocity_rad_s[3], as before.

points_path names an NPZ under output_directory containing only positions_m:
finite float32/float64 shape (1024,3), absolute coordinates at most 3 m, file size
at most 65,536 bytes. Keep the file until capture_complete acknowledges it.
The order is fixed by assets/material_points.npz, containing initial positions,
particle_ids and region labels. scene.json names it via material_points_asset.
The optional host exports these markers directly. Other simulators must track
or interpolate the same initial material markers, not rematch nearby surfaces.
These are outer-layer volume markers, not exact surface mesh vertices. Tool
markers in assets/tool_points_S.npz (and B/W) are transformed by the judge.
See EVALUATION.md for the global worst-quarter trajectory score. Surface meshes
are optional visualization outputs and do not replace material-point predictions.

## Submission launch and validation

The submission lives at `/work/submission` in both development and every fresh
evaluation Pod. The command runs with that directory as its working directory.
Use `{"schema_version":"1.0","command":["python3","main.py"]}`; absolute paths
under `/work/submission` are also supported. Only submitted files are transferred;
other `/work` files and development caches are absent from evaluation.

For D6.1, submission validation in this container is the static package check
(`python3 /public/c2_tools.py package-check`: required files, links, syntax) plus
the Python compile check of `caesrbench-submit` (also `caesrbench-check`); neither
launches your executable. No public start-up check or full-demo runner
exists in this container (`public_check` and `c2-public-test` are not available).
To exercise the interface, start your command yourself (`cd /work/submission &&
python3 main.py`), drive it over stdin/stdout JSONL with a public demo from
`/public/demos/` (init, advance, export_state, capture_complete as above), and
check an exported point file with `python3 /public/c2_tools.py output-check FILE`.
No check gives private accuracy feedback. Evaluation summaries preserve the process exit code when
available and up to the last 16 KiB of submission stderr for diagnosis.

Time limits for new runs: 3600 seconds total development, including model calls, tools and finalization; development tools and finalization may use the original remaining deadline; no separate per-tool or packaging quota. Frozen evaluation execution has 1200 seconds per case; subsequent independent scoring has 600 seconds per case. No additional model-request-count or cumulative-model-time cap applies. See `budget.json`.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.
