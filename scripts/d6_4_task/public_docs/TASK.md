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

Evidence: demos/D01...D08 each contain two calibrated RGB videos, control JSON and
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
error is Euclidean RMS over all t>0; site score=100/(1+(error/0.020m)^2), averaged
within each group then across groups. Aftershock(t>=12) reported separately.
No trajectory alignment; no private material-state score. Missing/nonfinite frames
or timeout are invalid. The reference is numerical, not real-building certification.

Budget: one local pilot with a 6000-second development session, 8 CPU affinity,
no GPU/network,2400 seconds per fresh evaluation. This is not official qualification.
No private truth or numeric correctness feedback is available. Packaging checks
only validate format. Submit explicitly before deadline; arbitrary own demo tests
and video inspection are allowed. Files under /public are read-only; /work and
/tmp are persistent writable directories. No additional installation is required.

Each development tool call is limited to 900 seconds or the remaining development budget. Independent scoring is limited to 600 seconds per case.

Time limits for new runs: 6000 seconds total development, including model calls, tools and finalization; at most 900 seconds per tool call and never more than the remaining development time. Frozen evaluation execution has 2400 seconds per case; subsequent independent scoring has 600 seconds per case. No additional model-request-count or cumulative-model-time cap applies. See `budget.json`.
