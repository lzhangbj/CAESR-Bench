# D8.4 — Beam installation

Use the fixed-base crane to install the same long beam on the final supports: **red A on red support, blue B on blue support**. Leave the beam correctly oriented, quiet and independently supported; mechanically detach the hook and withdraw it to the clear zone. No welding, bolts or prescribed intermediate route or operation order is required.

Four current checkpoints earn partial credit:

1. A bearing point is within its designated support tolerance, with the whole beam aligned and quiet, and that support carries more than 30% of the beam's weight.
2. B meets the corresponding conditions on its designated support.
3. Both ends qualify, the two legal supports carry more than 95% of the weight, and other contact force magnitudes sum to less than 5 N.
4. Independent support holds, the pin is mechanically clear of the hook/keeper, and the hook origin is at world y ≤ 0.95 m, z ≥ 2.1 m.

Each checkpoint must hold at **all final 51 consecutive 25 Hz control-boundary samples**, spanning a full 2 seconds. Credit is not a permanent milestone: later actions can lose it. No hold is appended after your sequence. EVALUATION.md defines the exact geometry, inequalities, dependencies and checkpoint rules. Pursue complete success with fewer actions.

Ordinary collision, sway, misalignment, temporary support and dropped loads do not automatically stop an otherwise valid simulation. There is no task-specific irreversible damage condition. Success also does not stop execution. Numerical/infrastructure faults invalidate the run; illegal input can be corrected. INTERFACE.md distinguishes deadline, sequence completion, explicit branch stop and submission.

You have two RGB cameras and the declared crane instruments, not external beam/hook pose or contact identities. Read interface.json, robot_model.json and camera_calibration.json for controls, geometry and calibration. Read feedback.json for this run's feedback and rewind capabilities. Missing optional feedback means unavailable, not false. Rules remain public even when live scoring feedback is disabled.

Develop fixed action data within the wall-clock deadline fixed when the session starts, stated in the session preface and shown by `caesrbench-time`; nothing extends it. Reset starts the same scene; rewind is available only when enabled. Export the current branch and explicitly submit before the deadline. Read sdk_example.py for a single protocol step; it is not a safe-motion or solution example.
