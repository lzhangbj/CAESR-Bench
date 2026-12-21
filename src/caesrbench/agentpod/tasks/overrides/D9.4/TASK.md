# D9.4 — Variable-gate slung-load delivery

Current implementation candidate: d94-slung-load-policy. Build one policy for three development and three hidden cases. Final evaluation uses only the three hidden cases, equally weighted (arithmetic mean), each with a fresh process and writable memory; the development cases are for self-tests only and are not scored. No reference solution is supplied.

Carry the attached cargo through numbered gates 01, 02 and 03 in order. Aircraft, cargo and the declared straight cable swept envelope must fit through the aperture. Place the entire cargo inside the 1 × 1 m target on the 1.5 × 1.5 m platform. Release only after legal passage and supported placement. At stop, cargo must remain supported, speed <0.05 m/s, angular speed <0.1 rad/s, tilt <10°, continuously for the final 2 s. During the same window, aircraft lowest collision point must be above 2.3 m, its center within 1 m horizontally of platform center, speed <0.15 m/s and angular speed <0.2 rad/s.

Task feedback follows the fixed feedback.json configuration; efficiency and total scores are never exposed. Success does not stop execution. A later state may lose placement/finish credit. Legal gate achievements persist unless rewound; illegal passage, gate contact, reverse crossing after completion, release before valid supported placement and flight-envelope exit invalidate the current branch and stop after the current complete action. Development may rewind or reset. See EVALUATION for exact scoring.

## Family contract

World axes: +X advances along gate order, +Y lateral, +Z up; metres, kilograms, seconds. Body +X is forward. Range endpoints are included. These are a fixed six-case design, not independent uniform random draws.

| Parameter | Range / constraint |
|---|---|
| Cargo mass | 0.3–0.8 kg |
| Cable maximum length L | 0.8–1.4 m |
| Constant wind | horizontal; x −1 to 1, y −2 to 2 m/s; norm ≤3 m/s |
| First gate x | 5.8–6.4 m |
| Consecutive gate x spacing | 2.5–3.5 m |
| Gate center y | −1.4 to 1.4 m; later gates alternate lateral side |
| Aperture width | 1.3–1.8 m, per gate |
| Aperture bottom | 0.55–1.85 m, per gate |
| Aperture height | L + 0.9–1.1 m, per gate |
| Nominal start x | 2.0 m before first gate |
| Nominal start y | within ±0.4 m of first gate center |
| Nominal start z | 2.5–3.7 m |
| Nominal start yaw | −23 to +23 degrees about world Z |
| Platform center | last gate x +2 m; y −0.4 to +0.4 m |

Three seconds of deterministic initialization stabilization precede the first delivered observation; delivered time and tick then start at zero. The delivered state is not exactly the nominal start. Exact per-case layout, mass, wind and cable length are not supplied. Public dev names select scenarios, not parameter truth. Outside the listed variations and dependencies, initialization configuration is fixed: robot, cube cargo dimensions 0.3 m, platform dimensions, sensors, controller response and same-version appearance. Physics evolves after initialization. Odometry bias and drift are fixed across this family but unknown: per-axis bias is bounded by ±0.02 m and drift by ±0.004 m/s. Fixed does not mean known; actual values are not supplied. Odometry is not an exact position channel.

Two attached RGB cameras (forward, downward), attitude, gyro, acceleration, altitude, biased odometry, cable tension, motor speeds, voltage and release latch are supplied. There is no gimbal, depth, cargo pose, wind sensor or world-state dump. Turning the aircraft changes camera direction. Follow camera exists only in maintainer reviews.

The cable is a massless unilateral maximum-length tendon, without rope collision response. Its declared gate-exclusion envelope is a straight segment, including slack states; released visualization hangs vertically. Rotor collision envelopes are conservative disks. This is a declared model approximation, not a flexible-rope simulator.

Shared-interface revision: runtime visibility and development permissions follow INTERFACE.md and the fixed feedback.json configuration. Numerical scoring formulas and parameters are maintainer-only. Rewind is optional in development and always forbidden in final evaluation.
