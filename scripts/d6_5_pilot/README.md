# D6.5 pre-pilot engineering

No script invokes a model unless `pilot.py --allow-live` is explicitly selected. The source route is `claude-local` with `claude-opus-5-5`, without fallback. Do not use the live flag during pre-pilot preparation.

Current artifact root: `artifacts/d6_5_pilot_v1`. `release-r2/public` contains only initial meshes, controls, permitted RGB, public solver and material SDK. `release-r2/private` contains scoring trajectories. The reference plugin in this directory is maintainer-only and excluded from public packaging. `reference_runs` are isolated, model-free full replays, not agent results.

Rebuild into a **new** directory:

```
python scripts/d6_5_pilot/build_runtime.py /tmp/NEW/runtime
PYTHONPATH=src python scripts/d6_5_pilot/package.py --source artifacts/d6_5_delivery_v6 --out /tmp/NEW/release-r2
PYTHONPATH=src OPENBLAS_NUM_THREADS=1 python -m unittest discover -s tests/d6_5 -v
PYTHONPATH=src python scripts/d6_5_pilot/check_preflight.py /tmp/NEW
PYTHONPATH=src python scripts/d6_5_pilot/check_driver.py /tmp/NEW
PYTHONPATH=src python scripts/d6_5_pilot/check_route.py /tmp/NEW
PYTHONPATH=src python scripts/d6_5_pilot/check_evaluation.py /tmp/NEW
PYTHONPATH=src python scripts/d6_5_pilot/validate.py /tmp/NEW
PYTHONPATH=src python scripts/d6_5_pilot/freeze.py /tmp/NEW
python scripts/d6_5_pilot/report.py /tmp/NEW
```

The copied numerical runtime uses Python 3.12.7, NumPy 1.26.4 and the SciPy 1.13.1 manylinux wheel. Host SciPy uses MKL and cannot initialize inside this restricted mount setup; the wheel uses OpenBLAS. Every fixed case is revalidated in the actual isolated runtime rather than relabelling host checks. Runtime manifests include file hashes. No new Blender work is required.

`pilot.py` without flags reports the configured route without constructing a provider. A later authorized pilot uses `--allow-live --base BASE --out NEW_DIRECTORY`. `evaluate.py --base BASE --submission SUBMISSION --out NEW_DIRECTORY` evaluates the frozen submission after development, without exposing truth to it. Private scoring never imports agent code; that code executes only inside the guest.

This release is a development pilot on public review instances. Neither public camera framing nor previously published answers permit an unseen-holdout claim. Future sealed qualification is separate.

Read-only verification after relocation or cleanup:

```bash
PYTHONPATH=src OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 \
  python scripts/d6_5_pilot/verify_current.py --output /tmp/NEW-d65-check.json
```

The archived source and admission are unchanged. Current maintenance scripts use
repository artifact paths instead of temporary directories; the verifier reports
those source differences explicitly. Solver, scorer, TASK/SDK and packaged public
files must still match the frozen hashes. This is not a new model qualification.
