# D5.1 — executable interface

Protocol: `d50-rigid-state-evaluator-initial-v1`. Use stdin/stdout JSONL with request_id, method and payload; reply with matching
request_id, status and output. Diagnostics go to stderr.
init resets all state and receives public asset references, case initialization,
control curve and output_times_s; return time_s=0.
advance receives dt_s; advance the existing world continuously, never reset at
export times. export_state returns the current state at the requested timestamp.
The evaluator records the supplied exact t=0 itself and does not request an initial
export_state. The agent must still reset its internal simulator correctly. Only future
scheduled samples enter response_states.json; no future predictions are corrected. Absolute timestamp tolerance is 1e-6 s inclusive.

The packaged interface.json specifies requests/replies, units, frames, clock/precision and finite-value rules. Captures and messages share the stage RAM and 50 GiB storage budgets; no independent small quota applies.
Fresh evaluation processes see one case input; no future responses.
Submissions include submission.json (the `command` field is an argv list), executable files and
summary.md within 5 GiB. Submission files must remain inside the assigned submission directory; no escaping symlinks or path traversal.

Output: time_s and all dynamic bodies, each with object_id, position_m,
quaternion_xyzw, linear_velocity_m_s and angular_velocity_rad_s.
Use the supplied origin/COM/inertia and normal conventions. Pusher motion is
queried from the supplied control module and excluded from response points.
Outputs are 30 Hz; use the exact schedule supplied with each case. The schedules span 5 s (150 future states).
init includes public mass/inertia and initial state but no contact coefficients.
Public sdk/sdk.py provides rotation, point_query, free_velocity, integrate and kinematic_state. free_velocity applies gravity and gyroscopic free motion; integrate applies caller-supplied resultant force/torque with a kick/drift step. These helpers never construct contacts or compute interaction responses. You may replace this integration with an equivalent method. No fixed internal step is prescribed.

Pusher control: each adjacent pair of control.times_s / positions_m knots is
interpolated with q(u)=10u³−15u⁴+6u⁵ for 0≤u≤1. Velocity is the analytic
time derivative; endpoints have zero velocity and acceleration. Orientation is
the supplied constant XYZW quaternion. The first 0.5 s is a known conditioning
interval, with all dynamic bodies initially at rest and no cached interactions.
Geometry coordinates are metres, right-handed Z-up. Body origins are their
centres of mass; inertia diagonals are in the supplied body frame.

## Submission and public tests

Minimal submission.json:

```json
{"schema_version":"1.0","command":["python3","/work/submission/main.py"]}
```

`python3 /public/c2_tools.py package-check /work/submission` validates packaging only.
No public demo runner is provided: run your program on a public demo yourself
and check its states with `python3 /public/c2_tools.py output-check STATES.json --input REQUEST.json`
(REQUEST.json holds output_times_s and body_ids). This shares remaining development time and
returns no numerical reference score. Stderr is continuously drained; the first
8 KiB is retained with an explicit truncation flag. Verbosity alone does not
invalidate a run. Evaluation exposes the same /work/submission path read-only.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI remain in force; revised time limits are specified below. This public identity alone does not qualify a runtime or authorize execution.

Harbor budget revision d5-time-20261109-v1: execution has 1200 seconds per case; judging has 600 seconds per case; case-chain concurrency is 2. Stage and subprocess ceilings consume the original scope; retries do not reset it. Original submission, output, callback and file limits remain in force. Original physical clocks, metrics, validity gates and fixed twelve-case denominator remain in force.
