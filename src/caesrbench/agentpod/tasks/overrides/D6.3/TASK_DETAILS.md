# D6.3 — Infer history-dependent tire response from fixed-view motion

Build one reusable causal condition/response model that predicts vehicle motion
under new driving and leak-opening controls. You receive executable nominal
vehicle mechanics, static geometry, fixed calibrated RGB and six complete history demonstrations. The evaluator supplies driving commands; this is not a driving-policy task.

## Physical scope: mechanisms are disclosed, equations and parameters are unknown

This bounded synthetic vehicle includes all of the following:

- Gas mass and energy loss through each controlled opening.
- Evolving gas temperature and finite heat exchange with a fixed ambient bath.
- Heat exchange that depends on current wheel speed.
- Tire compression and cavity-volume changes under current normal load; coupling
  between mechanical compression/expansion, gas energy and pressure.
- Condition-dependent lateral stiffness and rolling resistance, affecting motion.

Closing an opening stops gas outflow but does not freeze or reset condition:
thermal recovery and load conditioning can continue. Equal cumulative opening
can leave different states after different speed, opening or recovery histories.
There is no additional hidden puncture growth, material damage or blowout. All
wheels share construction and channel type. Ambient conditions remain fixed.
This is not empirically calibrated real-tire physics or a detailed rubber thermal
model. You may use any predictively equivalent causal state representation; exact
pressure, temperature, compression, mass or physical parameter identity is NOT
scored. Infer the necessary response/evolution relationships from observations.

## Known mechanics and initial conditions

`support.py` supplies nominal steering geometry, vehicle dimensions/inertia,
drive/brake forces, load transfer, tire-force saturation and planar integration.
`support.simulate(case)` runs the nominal response, and may be used on arbitrary
permitted controls. Off-nominal response and state evolution are absent.
Normal support is an approximation to the sealed reference, not an exact thermal
simulator; the accompanying audit reports its small discrepancy.

Wheel order FL, FR, RL, RR. World Z up, body X forward/Y left. SI units. Initial
gauge pressure is 200000 Pa in every tire; gas and ambient temperature 293.15 K;
ambient pressure 101325 Pa. Vehicle mass is 2500 kg, with no additional payload
in this task. Each episode starts at rest, x=y=yaw=0, with disclosed normal
initial loads and no unobserved conditioning. All conditioning is inside the
provided controls and videos. Loads evolve during acceleration/braking/turning.

## Public observations

The six complete demonstrations are L1, L2, L3, L4, L5 and L12; each has two fixed views. Normal/leaking video pairing is not required. `pairs.json` describes three optional history contrasts L1/L2, L1/L3 and L1/L4, not twelve normal/leaking pairs. All three contrasts use the same later control schedule; compare their different earlier controls. Equal opening integrals are equal commanded area-time, not equal gas loss. The moving history L2 also changes pose and thermal state; L1/L2 does not isolate a speed or load coefficient.

L1 is parked early opening of both front tires (8 s integral per tire); L2 changes to moving prehistory with the same opening; L3 moves opening late; L4 splits the same total exposure into two pulses. L5 adds a 12 s front-axle exposure with a sustained circular probe. L12 adds a 12 s single rear-left exposure with the alternating probe. L5 and L12 each change multiple factors relative to L1 and are not single-factor experiments. Mechanical loads vary through acceleration, braking and turning; vehicle mass remains 2500 kg, with no added payload.

The public nominal mechanics remain available as approximate normal support. Removing normal video companions sacrifices independent sealed thermal calibration; the support is not an exact sealed thermal reference. Use known geometry/calibration and the supplied six observations. No additional normal motion targets are supplied. Core tests retain their original combinations and modest amplitude differences; a precisely matched demo for each test is not promised. This revision makes no new learnability or agent-performance claim.
Each `/public/demos/ID/` contains controls.json, cameras.json, fixed_high.mp4 and
fixed_side.mp4. Each video is 2560×1440, 451 frames encoded at 50 fps (9.02 seconds), played at 8× speed.
The physical sampling interval is 0.16 s, covering 0–72.00 s.
`video_timestamps` are playback seconds; `physical_timestamps` are simulation
seconds. Map physical_seconds = 8 * video_seconds; the final frame is held until
9.02 playback seconds. All controls, integration, outputs and grading use physical
time, never playback time. No physical time or conditioning has been omitted. Both cameras stay fixed in world coordinates
throughout a clip. Intrinsics are pixels; T_cw is OpenCV world-to-camera, x right,
y down, z forward, with zero distortion. Camera parameters do not encode motion.

The first 32 seconds form a state history; the following 40 seconds probe the
response. Histories include early/late leakage, interrupted leakage, and leakage
while parked or driving. Subsequent probes include compact alternating turns, circles,
and braking/restart within turns. Opening integrals and individual wheel histories
vary; shared normal controls do not imply shared realized speeds or wheel loads.

No wheel closeup, following-camera pose, numeric target trajectory or latent-state
history is provided. You may use fixed calibration, known geometry and the retained
history contrasts to interpret RGB. Pixels can be decoded with ffmpeg/Pillow. Longer
videos need not be loaded into memory all at once. New cases use the disclosed mechanisms and new combinations of histories, maneuvers and opening exposures; the numerical controls need not exactly match a demonstration.
Every public/demo/development case is excluded from private final evaluation.

## Interface and controls

Submit `/work/submission/process.py` defining `Process` with:

- `reset(initial)`: initialize carried state from the provided initial conditions.
- `response(load_N, wheel_speed_mps)`: return two finite length-four arrays,
  lateral stiffness multipliers and additional resistance coefficients.
  Multipliers must be positive; nominal values are 1 and 0. Total resistance
  coefficient `.014 + additional` must remain nonnegative.
- `advance(dt, opening, load_N, wheel_speed_mps)`: advance condition once through
  the current interval. Opening values in [0,1] are effective channel-area
  fractions, NOT flow rates or pressures. The return value is ignored.

`response` does not advance time; repeated identical queries must not drift.
Current loads and absolute longitudinal wheel speeds come from your predicted
vehicle, not ground truth. Same-time load conditioning can occur in `response`.
Do not modify public support. Include `/work/submission/summary.md` describing the
model, fitting and limitations. Use one reusable model, not case lookup or stored
answer trajectories. You are not required to expose physical latent variables.

Controls give duration, probe_start_s and piecewise-linear throttle, brake, rack
steer (radians) and four opening schedules. `support.controls` defines exact
interpolation and endpoint holding. Drive commands are not measured speeds.
Any pattern field is camera provenance only. The known integrator uses dt=0.005 s;
output is sampled at 12.5 Hz, including 0 and 72 s (901 frames).

Run `python3 /public/predict.py --process /work/submission/process.py --case CASE.json --output PREDICTION.json`.

## Score and submission

Every new private case must satisfy all four bounds:

| Metric | Limit |
| --- | ---: |
| Full-episode maximum planar position error | 0.30 m |
| Full-episode maximum wrapped heading error | 1.5 degrees |
| Probe-interval planar position RMS error | 0.12 m |
| Probe-interval wrapped heading RMS error | 0.6 degrees |

Probe frames satisfy t >= case.probe_start_s; there is no fitted alignment,
coordinate shift or time warp. Global world coordinates are used throughout.
The whole conditioning stage remains covered by maximum-error bounds. All twelve
private cases must pass for full success; invalid/nonfinite/mistimed/incomplete
outputs fail. Latent state and wheel shape are not scored. The accompanying protocol summary records the frozen limits.

Development provides packaging and public interface checks only, never private scores or reference motion. The last accepted submission is the one evaluated. Pilot traces, submissions and private scores are not agent inputs.

## Exploratory runtime

3600 seconds total development including model calls, tools and finalization;
16 CPUs and one H100 GPU during development (the submitted program is later
executed with 16 CPUs and no GPU); 32 GiB memory; `/work` (with home and
temporary files) is a 64 GiB volume, and writes fail when it is full. Each
private case is capped at 1200 seconds. No network, host repository/private
source, previous trials or other trial's workspace. Python includes NumPy,
SciPy, Numba and Pillow. Do not change CPU allocation.

Optional Blender work must use exactly Blender 4.5.3 LTS through
`python3 /public/scripts/blender.py -- --background ...`.

## Tool lifecycle and resumable optimization

Commands run in an ordinary terminal; all time counts against the one deadline. Files in `/work` and `/tmp`
persist between commands within this trial, and background processes keep running until the deadline.
An optimizer started with `&` continues after the command returns; stop it before `caesrbench-submit` if it
could still write to /work/submission. Finish each chunk within the
original remaining total budget, and periodically save parameters, optimizer state or a
checkpoint to `/work`. Resume the next chunk by loading those files. Prefer atomic
checkpoint writes (temporary file followed by rename). Reserve time for writing
and checking the final submission. An accepted submission does not end development: you may keep improving and
submit again; the last accepted submission is evaluated.

## Public interface check

Run `python3 /public/contract_check.py --process /work/submission/process.py`.
Optionally add `--case /public/demos/L2/controls.json` to exercise another public
control sequence. It checks response dimensions, finite values and allowed bounds,
repeated-query stability, finite advance startup, and observable reset equivalence.
It does not run a full trajectory at submission. Add `--full-rollout` or use
`python3 /public/c2_tools.py run-demo DEMO_ID` to explicitly execute a complete public rollout. It supplies no trajectory target, fit residual or private score.
It cannot inspect whether every internal variable was reset; it compares observable
behavior against a fresh instance. A valid nominal model can pass these checks
without solving leakage. Public checks consume the same development time budget.

## Common D6 execution contract

Read `task_contract.json` for the submission kind, required/optional callbacks,
state ownership and applicable lifecycle checks. Read `observations.json` for
public file roles and clock sources. The task-specific SDK defines all units,
array layouts and solver coupling; those interfaces remain authoritative.
Reset each independent episode; retain history across its loading stages. Choose
your own valid state representation. Optional support remains optional where the
contract permits a complete simulator. Query/trial calls do not represent an
accepted physical step. Do not infer physical time from video playback fps.

Development includes inference, tools, interface checks and freezing: 3600 s total,
tools and finalization share the original remaining deadline. The last accepted submission is the one
evaluated; development lasts until the session ends as described at the top of this instruction. Per-case execution is 1200 s, subsequent private scoring 600 s.
Public checks never use hidden trajectories or return physical correctness scores.
The check result lists performed and untested capabilities. Do not interpret
observable reset equivalence as proof about every internal variable.

Run `python /public/self_check.py --task D6.3` for public interface checks. Failed checks may be repaired within the remaining budget.

## Scoring and corpus

Read METRIC.md for the exact observable metric, temporal operators, scales and
tail rule. The public corpus.json lists the six complete demos and group counts;
private evaluation uses six ordinary and six challenging cases, equally weighted.
At each fraction 10%, 25%, 50% and 100%, report Ordinary, Challenging and their
equal-weight Avg. The current primary score is scores.tail_25.avg.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.
