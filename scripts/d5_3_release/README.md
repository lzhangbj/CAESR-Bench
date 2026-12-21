# D5.3 development delivery tooling

Current accepted base: `artifacts/d5_3/delivery_20261023_v2`.
`prepare.py` verifies that base and creates a new candidate with the current
component, scorer and delivery tooling. Cases, media, frozen submissions and the
complete runtime come from the accepted chain bundle, not retired comparison
scripts or another task's mutable runtime.

```bash
python -B scripts/d5_3_release/prepare.py --out artifacts/d5_3/delivery_NEW
python -B scripts/d5_3_release/audit.py \
  --root artifacts/d5_3/delivery_NEW \
  --out artifacts/d5_3/delivery_NEW/boundary_audit.json
python -B artifacts/d5_3/delivery_NEW/bundle/tools/validate.py \
  --bundle artifacts/d5_3/delivery_NEW/bundle \
  --out artifacts/d5_3/delivery_NEW/acceptance
```

`--source` selects an explicit alternative accepted delivery for prepare/audit;
there is no latest-directory discovery. Output directories/receipts must be new.
The audit checks the public file boundary and case/submission provenance;
behavioral changes still require tests and isolated replay. New candidates do
not automatically replace the accepted base or inherit its qualification.

Linux prerequisites: Python 3, Bubblewrap, taskset and user namespaces. The audit
uses NumPy; guest dependencies come from the copied runtime. `validate.py` runs
six reference and twelve frozen agent trajectories, error probes and reset
repeat checks. It invokes no model and does not render. Read-only public inputs
and per-case initial state/control are the only task inputs mounted for a submission.
Scoring executes separately without importing agent code.

Only `bundle/public` is agent-visible. Private evaluator, reference parameters,
submission history and runtime manifests remain maintainer material. Do not
modify existing bundles or completed reports. See the task [delivery guide](../../doc/release/task_spec/D5.3/README.md).

Current maintenance check (no model calls or new rollouts):

```bash
python -B scripts/d5_3_release/verify_current.py
```

Current scenes, metric evidence, pilots and diagnostics are consolidated in the
accepted delivery's `support/`. Historical paths resolve via `relocations.json`.
Superseded candidates, scene attempts, archives, frame caches and standalone
evaluation copies have been removed; immutable identical files share storage.
Always write new candidates and validation results outside the frozen delivery.
