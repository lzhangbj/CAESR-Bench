# D4.3 current batch workflow

This is the only current D4.3 task runner. The contract is in
[task spec](../../doc/release/task_spec/D4.3/README.md). It uses four RGB demos,
12 ordinary and 12 challenging cases, 289 material points and the phase/tail metric.


## Read-only checks

From the repository root, with the existing Python numerical dependencies:

```bash
PYTHONPATH=src python scripts/d4_3_pilot/check_delivery.py
PYTHONPATH=src pytest -q tests/test_d43_vigorous_pilot.py tests/test_d43_geometry.py tests/test_d43_support.py tests/test_d43_maintenance.py
```

The default delivery is `artifacts/d4_3/current/case`. Rebuild assets and the shared
runtime are in `artifacts/d4_3/current/source` and `runtime`. `check_delivery.py`
validates the current package, reference bindings, public support code and data.
It never allocates resources or calls a model. It does not claim hosted qualification.

## Fresh candidate and model-free qualification

Every writing command requires an explicit run directory under `artifacts/d4_3`.
Current data, source assets and runtime are protected. Choose a new destination; the first command refuses an existing one.

```bash
export D43_RUN_DIR="$PWD/artifacts/d4_3/candidate_NEW_ID"
python scripts/d4_3_pilot/prepare_cases.py
python scripts/d4_3_pilot/prepare_public.py
python scripts/d4_3_pilot/run_reference.py
python scripts/d4_3_pilot/continue_pipeline.py
```

Preparation is local only. Reference and qualification commands allocate cluster
resources and must be within an authorized experiment. There are 35 reference jobs:
24 tests, four demo alignments, seven cap-900 confirmations. All normal jobs use
cap 600, linear tolerance 1e-7, line-search limit 40 and dt 0.01. The accepted
challenge_05 amplitude revision is generated directly. No patch/retry campaign
is needed to obtain the current controls.

Provisioning is serialized; up to three reference batches simulate concurrently.
Each allocation has 8 CPUs, 32 GiB RAM, one GPU, 12 GiB storage and 3300 seconds.
Receipts preserve failures and cleanup; failures never silently trigger retries.
`monitor.py` reads owned batch status. `continue_pipeline.py` builds inputs/truth,
runs geometry and the real cluster witness, and validates reference gates. It
makes no model calls by default.

## Model pilot, after explicit authorization and fresh checks

```bash
python scripts/d4_3_pilot/pilot.py
python scripts/d4_3_pilot/report.py
```

Alternatively, an explicitly authorized complete pipeline may use
`continue_pipeline.py --pilot`. `pilot.py` requires a matching current qualification
identity and passing references; it checks the explicit `claude-local /
claude-opus-5-5`, high route. It does not refresh credentials or fall back to another
model. Development has 6000 seconds (100 minutes); every frozen-program case has 180 seconds.
Inspect `pilot/report.json`: a recorded attempt is not necessarily a completed run.

Do not rerun into an existing qualification or pilot folder. Keep failed attempts
as evidence; diagnose and create a new run. Do not rewrite receipt hashes after
source changes. Cleanup/code maintenance does not authorize fresh model calls.

## Source map

- `prepare_cases.py`, `prepare_public.py`: deterministic corpus and public package.
- `reference_worker.py`, `run_reference.py`: bounded private native simulation.
- `make_inputs.py`, `geometry_parallel.py`, `validate_reference.py`: private mapping
  and numerical/geometry admission.
- `pipeline.py`, `score_worker.py`, `qualify.py`: frozen execution and independent
  scoring; exact/invalid/timeout witnesses.
- `pilot.py`, `report.py`: one authorized model attempt and honest result reporting.
- `common.py`, `check_delivery.py`, `monitor.py`: protected destinations, inventories
  and read-only status.

Protocol/metric, coordinate, contact and geometry implementations live once under
`src/caesrbench/tasks/d4_3_cloth/`. The public TASK is read directly from the spec.
Frozen assets/runtime are explicit inputs; preparation never discovers arbitrary
host binaries or generates ZIPs. New Blender work uses `scripts/blender.py` (4.5.3 LTS).

The 2026-10-31 maintained candidate is `artifacts/d4_3/diagnostic_20261031`.
Its fresh qualification and actual Opus 5.5 diagnostic are indexed in
[launch status](../../doc/implementation/tasks/D4_LAUNCH_STATUS.json).
For an authorized fresh pilot, `pilot.py --diagnostic-seconds 600` applies the
short deadline consistently to model calls, tools and submission; omitting it
retains the formal 6000-second budget. A short pilot is not a full-budget benchmark.

For the completed candidate, run maintained check/evaluate with the [fixed controller](../d4_maintenance/README.md); native pilot preparation still uses this dedicated live entry and its own exact qualification identity. This avoids treating unrelated live-source edits as a new D4.3 qualification.
