# D6.4 — learn retained structural response from visual demonstrations

Implement a reusable simulator for this three-story frame under new X/Y base
acceleration histories. The same structure and unknown history-dependent joint
response govern all demonstrations and tests. Foundation coordinates are fixed:
outputs are ground-relative, not absolute ground motion. Loading never resets
between mainshock and aftershock. Do not infer physical cracks from display geometry.

Known: exact initial geometry/equilibrium, topology, masses, elastic members,
constraints, gravity, P–delta geometric feedback, damping and integration support.
Unknown: the rotational connections' nonlinear force/history evolution, including
how excursions/reversals affect subsequent response. Do not just fit a named law's
provided parameters: no target law or update recipe is supplied.

Read SDK.md. Optional support.py simulates the known mechanics with your material
callback; you may instead implement a different simulator. NumPy/SciPy/OpenCV/Pillow
and ffmpeg are installed. track_video.py is optional RGB-only slab feature tracking:
it computes estimates when run, not numeric reference tracks. You may modify it
and should inspect its accuracy. It consumes only videos and camera metadata.

Evidence: demos/D01_pulses_x, D02_pulses_y, D03_cross_xy, D04_cross_yx, D05_orbit_ccw and D07_sweep each contain two calibrated RGB videos, control JSON and
camera JSON. Frames are t=0:.05:24s,960x720,20fps. Input acceleration units m/s²;
piecewise linear interpolation at supplied knots. Initial equilibrium is in
mechanics.npz u0. All demo controls and future controls use the same mechanical
system. New controls recombine disclosed pulse, rotating, staggered and chirped
families, within the demonstrated excitation regime; .5–9.5s mainshock,12–19s
later forcing. You receive complete control knots at evaluation, never test video.

Output: write /work/submission/submission.json containing
{"command":["python3","/work/submission/main.py"]} plus summary.md. Evaluator appends
--controls /tmp/control.json --output /work/prediction.npz. Write NPZ time(481,)
and disp(481,40,6): nodal translations(m) and rotations(rad), in the node ordering
of mechanics.npz nodes. Every case is a fresh process. No target names or lookup
on known inputs; predictions must respond to supplied controls. Support output
contains the required fields. Material latent states are not scored.

Evaluation reconstructs consistent member material sites from endpoint translation
and rotation using cubic Hermite interpolation, plus floor corners. Fixed foundation
is excluded. Columns, beams and floor corners have equal group weights. Per-site
error uses the phase-balanced mean Euclidean distance and rational curve described below. The old RMS/squared-curve score is retained only as a legacy diagnostic. Aftershock(t>=12) is reported separately.
No trajectory alignment; no private material-state score. Missing/nonfinite frames
or timeout are invalid. The reference is numerical, not real-building certification.

Budget: 3600-second development session, 8 CPU affinity,
no GPU/network, 2400 seconds per fresh evaluation. See budget.json.
No private truth or numeric correctness feedback is available. Packaging checks
only validate format. Submit explicitly before deadline; arbitrary own demo tests
and video inspection are allowed. Files under /public are read-only; /work and
/tmp are persistent writable directories. No additional installation is required.

Commands run in an ordinary terminal; all time counts against the one deadline. Independent scoring is limited to 600 seconds per case.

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
tools and finalization share the original remaining deadline. Explicit accepted submission ends
development. Per-case execution is 2400 s, subsequent private scoring 600 s.
Public checks never use hidden trajectories or return physical correctness scores.
The check result lists performed and untested capabilities. Do not interpret
observable reset equivalence as proof about every internal variable.

Run `python /public/self_check.py --task D6.4` for public interface checks. Failed checks may be repaired within the remaining budget.

Startup is bounded; a slow executable need not finish a full demo during submission checks. Completed output is schema-checked. Optional material checks can be selected with `material_entrypoint: "module.py:ClassName"` in submission.json; this field is not required for complete simulators.

## Scoring and corpus

Read METRIC.md for the exact observable metric, temporal operators, scales and
tail rule. The public corpus.json lists the six complete demos and group counts;
private evaluation uses six ordinary and six challenging cases, equally weighted.
At each fraction 10%, 25%, 50% and 100%, report Ordinary, Challenging and their
equal-weight Avg. The current primary score is scores.tail_25.avg.

Harbor publication: active development is 3600 seconds. The deadline is fixed when the session starts; one reminder appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.
