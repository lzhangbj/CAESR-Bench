# D11.4 — Reproduce a changed powered boat in simulator source from onboard visual experiments

## 1. Objective

A live changed world differs from the supplied original simulator in one or more numeric physical quantities. Which quantities and how many are not given. Choose experiments in the live changed world, then modify a copy of the original simulator source so that it reproduces the changed world, and submit the modified package. Reproduction accuracy is the objective; completing a manipulation and using fewer actions earn no additional credit. Detailed scoring equations and constants are private. Public checks establish format and packaging, not hidden accuracy. The hidden target provides one continuous trajectory. Reset is disabled server-side; a reset request returns reset_disabled without changing state, tick, episode, counters or deadline and does not itself close the session. Local original-world and edited-source experiments may still reset; local rewind remains available where supported. Reconnecting, end_episode and finish never create a fresh hidden trajectory. The existing 200-action horizon now applies to the entire hidden session/case; it cannot be renewed.

Use the available time and resources to produce the most accurate simulator you can under the public evaluation criteria. Use only the
permitted evidence, observations and feedback. Missing hidden accuracy feedback
does not remove the objective to improve.

A valid package or passing packaging check is only a starting point. Build a
complete candidate early, compare and improve candidates using permitted local
experiments, and preserve your best valid version. Continue while further work
reasonably promises meaningful improvement and enough time remains to finalize.
Candidate files can be saved; this does not permit restoring a hidden trajectory.
No extra explanation
file is required. Reserve time to validate, package and explicitly
submit your selected candidate before the fixed deadline.

## 2. Provided information

The complete executable original world, its source, geometry/assets, actuator laws, initial state and camera calibration are supplied. interface.json describes the controls and observations. A separately isolated changed world is available through the task FileClient. The changed world's files and internal state are private.

Use evidence_manifest.json for the public input index. Source and assets remain fully available.

## 3. Physical boundaries

The changed world uses the same model structure, integrator and controls as the original; it differs only in the values of one or more numeric physical quantities.
The original simulator is fully available for inspection and local experiments; the changed world's state and the scoring implementation are private.

## 4. Available capabilities

Inspect/edit local copies of the original simulator. Use the task FileClient for the live target. Hidden target reset, rewind and state injection are forbidden. Local state is inspectable; target internal state is not. Finish/end_episode are SDK operations, not final submission.

INTERFACE.md contains SDK operations, controls, observations, runnable local examples and the calls of your package that the evaluation uses. No correctness feedback is available.

## 5. Submission

Copy the simulator package `/public/src/caesrbench/tasks/d11_4_surface_craft_v2/` to **/work/submission/sim/** (the package's files directly in that directory, with its `__init__.py`), modify it there, and submit it.

Everything in the package may be edited except the calls the evaluation uses, which keep their names and signatures (see INTERFACE.md, "Submitted package"): `model.Boat()` without arguments, `Boat.step(action)` and `Boat.state`. Use relative imports inside the package; the evaluation provides only the Python standard library and numpy, without /public, rendering or network.

Evaluation: your simulator is run, without rendering, on action sequences you have not seen, each starting from the simulator's own initial state, and the motion of fixed points on the hull is compared with the changed world's motion under the same actions. Closer is better; an unmodified copy of the original simulator scores near the bottom. A sequence on which your simulator fails, raises, returns non-finite values or the wrong state shape, or exceeds its wall-time limit scores zero. Every evaluation sequence has a wall-time limit of about 5 times what the original simulator needs for it (at least 60 seconds); a simulator made much slower will time out.

At submit time only the package is checked: its size, the file types, and that every Python file parses. Nothing is run and no accuracy is reported. Use the **public-check** command to check /work/submission/sim before submitting. Then run **caesrbench-submit** for acceptance; checking or writing files does not submit.


## 6. Budget and completion

All task work, reset, retries and finalization share the development deadline. Read RUNTIME.md for the effective allowance, tools and resource limits. The caesrbench-time command is authoritative. Explicitly submit before expiry; an accepted submission does not end development, and the last accepted submission is evaluated. If nothing has been accepted when the session ends, the current content of /work/submission is submitted automatically once; it must still pass the packaging check to count.
