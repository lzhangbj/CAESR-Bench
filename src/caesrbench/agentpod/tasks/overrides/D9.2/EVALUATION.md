# D9.2 version 4 scoring

Completing checkpoints earns partial credit. Aim to complete the entire task within the available time using as few control actions as possible. Additional efficiency reward requires full success. Waiting, recovery and holding actions count; batching does not reduce the action count.

Each checkpoint is Boolean. The entire robot AND box collision geometry must meet each spatial condition.

- **Door:** legally held beyond this case's door rear plane. Historical credit persists after retreat or subsequent failure on the same branch.
- **Corner:** after door credit, legally held entirely beyond the turn connection into the second leg (signed y≥0.60 m). Historical credit persists on the active branch.
- **Arrival:** current entire robot and box inside the goal, box held, door/corner credited and no physical failure. Not historical: leaving the goal loses this credit. No dwell, heading, braking or stability requirement.
- **Efficiency:** only if current arrival succeeds ; `N` is all executed actions in the current episode, including actions before policy restarts. Rewind restores N and checkpoint history; discarded branch achievements never transfer.

Each 20 ms control action comprises up to ten 2 ms physics steps. All five failures listed in TASK are checked every substep and interrupt a batch immediately. Failure wins ties: a checkpoint not legitimately earned before the failing substep cannot be added then. A failure inside an action counts that action as executed; actual integrated time may be less than N×0.02 s. Unexecuted actions are not counted. Physics/numerical/transport infrastructure faults invalidate the run; a numerical fault restores the last complete action. They are not scored as a normal zero or a partly executed action.

Arrival does not automatically end an action or batch. `None`, `max_steps`, external stop and policy crash/timeout are run-stop reasons, not physical failures. Score the last completed state and its valid branch history. A later physical failure keeps only previously earned door/corner credit . The fixed feedback.json configuration controls policy feedback: task_progress enables checkpoint states; task_failure_details enables categorical failure reasons. Efficiency, total score and their changes are never returned. Finishing a run does not submit a development program. A healthy process receives one final non-action notification; delivery errors are explicit.

Final evaluation: one frozen program, independent initial state and fresh process/workspace per case, no cross-case memory or recovery, maximum 10000 actions each. The three development cases (dev_1, dev_2, dev_3) are for self-tests only and are not scored; the three hidden cases count equally; report three rows, their arithmetic mean and success rate. Hidden geometry/configuration and case identity are never given to the final policy. Infrastructure-invalid or missing cases cannot form a complete scored result. Historical v9 scores/videos use a different contract and are not evidence of this version's success. The `family.aggregate` entry of scene.json describes an earlier scoring rule that also counted the public cases; scoring follows this file.

Shared-interface revision: runtime visibility and development permissions follow INTERFACE.md and the fixed feedback.json configuration. Numerical scoring formulas and parameters are maintainer-only. Rewind is optional in development and always forbidden in final evaluation.

Numerical scoring formulas, checkpoint weights, efficiency reference scales and numerical scores are not disclosed. When task_progress is enabled, feedback exposes checkpoint states only, without weighted progress or score changes.
