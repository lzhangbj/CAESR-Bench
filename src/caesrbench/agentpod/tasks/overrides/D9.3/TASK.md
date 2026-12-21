# D9.3 — Near-field spacecraft docking, v4

Approach the instructed target port A or B on a freely rotating station. Align, physically capture, and maintain a stable locked connection during the final continuous 2 seconds. One action advances 0.1 s. Success does not automatically stop the simulation: return None when you choose to stop. Only the stopping state and the final stability window earn credit, never the historical best state.

Three checkpoints: alignment, capture and stable lock. Complete all three with as few actions as possible; efficiency reward requires full success. Read EVALUATION.md for exact predicates and failure rules. Task feedback follows feedback.json; efficiency and total scores are never returned; relative pose/velocity truth is not supplied.

A structural collision stops the episode after the completed action. Intended mating surfaces are exempt; see EVALUATION.md. Propellant exhaustion without selected-port capture fails. If already captured, zero-thrust coasting and station jaw control remain possible; losing capture after exhaustion fails. There is no 40 m distance cutoff. Failure is distinct from a policy's normal stop or runtime error.

## Case variation contract

Develop on dev_1, dev_2 and dev_3. These three are for development self-tests only and are not scored; final evaluation runs three hidden cases, equally weighted (arithmetic mean), with success rate and per-case reporting. One frozen program runs in a fresh isolated process and empty writable workspace for each case. Final case names, group and order are not provided; target_port A/B remains an explicit instruction.

Frames are right-handed: world/station initial +X points outward from port, +Y across the two ports, +Z up. Vehicle nose is body -X; quaternions are wxyz. Initial station attitude is identity. The vehicle initial attitude is yaw about world +Z. Initial configuration variations:

| Parameter | Public range |
|---|---|
| target_port | A or B |
| nominal nose distance | [8,11] m; vehicle body center x = 2.30 + distance + 1.05; nominal flange x at zero yaw = 2.30 + distance. The compliant seat reference is x=2.345 m, so this parameter is not exactly the measured flange-to-seat error. |
| lateral offset | [-1.5,1.5] m; vehicle center y minus selected port y (A=+1.45, B=-1.45) |
| vertical offset | [-0.3,0.5] m; vehicle center world z |
| yaw | [-0.09,0.08] rad |
| vehicle velocity | [-0.025,0.020] m/s along world +X; negative moves toward station |
| station initial angular rate | [-0.003,0.003] rad/s about station +Z |

All combinations within these declared configuration ranges are permitted by the family definition; this is not a claim that every combination is solution-qualified. Except these variations, all initialization geometry, mass/inertia, propellant, actuator, sensor and same-version appearance settings are fixed. Positions, contact, velocities and joint states subsequently evolve physically. Public ranges do not give each case's true state.

## Development and submission

Use observe, step(action), execute(actions), reset and rewind(n). There is one active episode. Development has the wall-clock deadline fixed when the session starts (stated in the session preface and shown by `caesrbench-time`; nothing extends it), no cumulative tick/reset/model-call quotas. Real computation/rendering/time continues to consume the budget even when physics is rewound. Get time with get_time or `caesrbench-time`; one reminder appears about 10 minutes before the deadline. Prioritize packaging and explicit submission in the final 10 minutes.

`python3 /public/run_policy.py start DIR [--max-steps N]` (a script you run yourself; `run` waits in the foreground; one run at a time, development cases only, final-evaluation protocol and limits, no score) starts the policy of DIR in a new process from the CURRENT simulator state, without resetting unless `--case dev_k` is given. `run_policy.py status` reveals running/elapsed status, and returns results after completion; `run_policy.py stop` stops the run and its policy process. Policy execution owns the episode and workspace until finished. Do not reset, rewind or act by hand while a run_policy.py run is active (an action from elsewhere ends the run with a simulator error). Each run starts with fresh program memory; rewind restores simulator history, not old Python memory. To test from the initial state, pass `--case dev_k` to run_policy.py or reset first.

Submit submission.json, policy.py and summary.md in /work/submission using the public SDK and template. run_policy.py or format checks do not submit. `caesrbench-submit` answers ACCEPTED or REJECTED with the reason; the session continues after either answer, failed validation may be corrected before the deadline, and the last accepted version is the one evaluated. `caesrbench-finish` ends the session (when it may be used is stated in the Finishing paragraph at the top of these instructions). If the session ends without an accepted submission, the content of /work/submission at that moment is submitted automatically once, as is; if that is not accepted either, the run is recorded as no_submission/development_limit with score 0. Final evaluation permits no reset/rewind/edit and at most 6000 actions (600 simulation seconds) per case. Initialization limit 60 s, callback 10 s, per-case wall ceiling 1200 s; simulator/transport faults invalidate the run, not a policy score.

The current implementation has completed engineering acceptance. Reference solutions, model-agent trials and difficulty grading are excluded from this acceptance scope at the user's request; six-case solvability and model performance are not certified. No maintainer solutions or review videos are included in the policy package.

Shared-interface revision: runtime visibility and development permissions follow INTERFACE.md and the fixed feedback.json configuration. Numerical scoring formulas and parameters are maintainer-only. Rewind is optional in development and always forbidden in final evaluation.
