# D6.5 — Permanent deformation with material memory

Implement a reusable material response and persistent history module from six demonstration histories of a red marked membrane. The public environment solves equilibrium on the fixed initial 17×17 mesh (512 triangles); your implementation must produce subsequent geometry through material response, not authored vertex trajectories.

Read `SDK.md`. Submit `material.py`, defining `Material`, and `summary.md` explaining your model and limitations. Start from `starter.py` if useful; it is a memoryless elastic example, not a reference solution. The same submitted module runs every case from the flat initial state. Learn parameters from demos and bake them into your module; no per-case oracle state is supplied. Preserve material state across loading and unloading, reset only between histories.

Six demos D1–D6 expose full calibrated dual-view RGB histories and all known controls. N1–N6 expose RGB through the end of preprocessing; C1–C6 do likewise and form three paired history challenges. All cases include the initial mesh and the full public control program. Predict the final loading round, unloading, and fully unloaded tail. Observations and known commands can be inspected offline; the constitutive callback sees only trial deformation gradients and your committed state. There is no privileged RGB-to-state initialization or teacher forcing.

Controls include boundary displacement, force release and finite-area springs. Each case file prescribes the designer's program: the gripped nodes; for each displacement round its affine map, warp or shear parameters and number of steps; the number of release steps; for each spring probe its map and bump height; the spring stiffness; and the timing. The runner computes the rest at run time from the current state of the plugged-in material law: a displacement round starts from the current shape; release applies the law's own grip-band reaction, ramped linearly to zero; a spring probe starts from the current shape and pulls it toward that shape mapped and raised by the bump. With a different law the applied forces and re-grip positions are therefore different, and realized spring forces depend on your predicted geometry. The control programs contain no quantity computed from the true material's response; the material law has to be identified from the demonstration videos. The programs of the evaluation cases are public as well. Quasistatic increment count determines integration; video fps is presentation only. Units and exact state/frame correspondence are in each `cases/ID/inputs.json`. Load histories vary in discretization (40, 80 or 120 steps per segment), as frozen in those files.

Run your own reconstruction, for example:

```
python -m caesrbench.tasks.d6_5_permanent.runner --inputs /public/cases/D1/inputs.json --material /work/submission/material.py --out /work/outputs/D1
```

The output directory must be new. For quick checks use `--stop 40`; resume your own state with `--resume /work/outputs/D1/checkpoint.json` and a new output directory. Partial runs cannot be scored as full predictions. Use ffmpeg to decode the public videos if needed; `storyboard.png` provides directly inspectable examples. No reference trajectory or numerical correctness feedback is available during development.

The current corpus uses **previously exposed public review instances**. Their answers have previously been published for human review; this package is deliberately isolated from that material, but these are not statistically unseen holdouts. Fixed review camera calibration was derived using complete review trajectories and is explicitly allowed auxiliary information for this task. The task tests history-dependent material response, not RGB-only reconstruction. Future sealed qualification requires new controls and independently preset cameras. Do not retrieve public review answers or hard-code case trajectories.

The reference is synthetic, not a calibrated real rubber. It excludes fracture, contact, gravity, inertia, rate dependence and permanent bending. Large irreversible in-plane deformation is the core challenge. Native provider tools/network are disabled; development sees only `/public`, `/work` and an isolated numerical runtime.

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

Run `python /public/self_check.py --task D6.5` for public interface checks. Failed checks may be repaired within the remaining budget.

Checkpoint schema 2 records array dtype and shape. Schema 1 loads its recorded array dimensions; lost legacy empty-axis dimensions cannot be reconstructed. Failed control frames roll back geometry, boundary, targets, forces and committed material state to the last complete frame.

If the runner cannot find equilibrium with your material law at a control frame, it stops with an error and the run of that case is incomplete; at evaluation an incomplete case is invalid and scores zero. You can run every public case, including the evaluation cases' programs, with the public runner to check this.

## Scoring and corpus

Read METRIC.md for the exact observable metric, temporal operators, scales and
tail rule. The public corpus.json lists the six complete demos and group counts;
private evaluation uses six ordinary and six challenging cases, equally weighted.
At each fraction 10%, 25%, 50% and 100%, report Ordinary, Challenging and their
equal-weight Avg. The current primary score is scores.tail_25.avg.

Harbor publication: active development is 3600 seconds. The deadline is fixed; one reminder line appears about 10 minutes before it. Retries do not reset it. budget.json and contract.json/harbor_stages are authoritative for outer resources and stage deadlines; older resource tables describe source allocations. Original physical clocks, submission ABI and inner learner/support limits remain in force. This public identity alone does not qualify a runtime or authorize execution.
