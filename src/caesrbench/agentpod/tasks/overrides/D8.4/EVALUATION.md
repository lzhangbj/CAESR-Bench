# D8.4 v4

Completing checkpoints earns partial credit. Aim to complete the entire task within the available time using as few control actions as possible. Additional efficiency reward requires full success. Waiting, recovery and holding actions count; batching does not reduce the action count.

Four checkpoints; full success requires all four. Complete 40 ms actions, including holds, count. Final maximum is 20000 actions; replay service limit is 2000 s. The `final_evaluation_seconds` entry of contract.json states an earlier limit; the replay limit follows this file. Worst-case cost verification is deferred.

Each checkpoint requires 51 consecutive 25 Hz control-boundary samples, spanning 50 intervals =2 s. Fewer than 51 earn no credit. These are boundary samples, not every 0.2 ms physics substep. Current windows can lose credit; no historical maximum or automatic final hold.

A/B: bearing points beam-local (−1.55,0,−0.14)/(1.55,0,−0.14) m lie within X/Y/Z errors ≤0.30/0.50/0.01 m of targets (−1.55,1.7,1.05)/(1.55,1.7,1.05). Beam local +X versus world +X angle <0.10 rad and local +Z versus world +Z <0.03 rad; translation speed <0.02 m/s and rotation speed <0.03 rad/s. Each designated support contributes upward load >30% beam weight. Each end is a checkpoint.

The explicit legal geometries are final_left_pad, final_right_pad, final_left_leg and final_right_leg, only on their common 1.05 m upward top plane (normal world Z >0.99 and contact height error <0.01 m). The leg tops are embedded in and coplanar with the pad; their load is legitimate. Side faces and all contacts outside this surface set count as other load. Independent support requires both ends, combined upward load >95% weight and sum of magnitudes of other contact forces <5 N.

Hook clearance requires independent support and hook frame origin world y≤0.95 m, z≥2.1 m. Mechanical detachment additionally requires the pin world-axis-aligned bounding box to be strictly disjoint from the bounding box containing all hook/keeper collision geometry (including the movable keeper). Bounds are derived from the published physical geometry; touching is not clear. This conservative condition cannot mistake an unloaded pin still enclosed by the hook for detachment.

Ordinary collisions, drops and misalignment are recoverable if simulation remains valid. No task-specific irreversible damage rule is added. Success does not stop batches. Numerical/infrastructure failures invalidate a run; incomplete actions are rolled back and not counted. Rendering/transport failures after completion retain completed actions; retry does not repeat them. Final evaluation scores the final complete state, never adds actions. Missing submission/invalid/timeout are separate no-score statuses. Rewind permissions and feedback are specified in INTERFACE.md.

Numerical scoring formulas, checkpoint weights, efficiency reference scales and numerical scores are not disclosed. When task_progress is enabled, feedback exposes checkpoint states only, without weighted progress or score changes.
