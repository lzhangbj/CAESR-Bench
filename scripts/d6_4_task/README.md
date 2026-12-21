# D6.4 task tooling

Current delivery: `artifacts/d6_4_pilot_ready/v1/`.
[Task spec](../../doc/release/task_spec/D6.4/README.md) defines the contract;
[pilot operations](../../results/history/c2/docs/D6.4/PILOT_READY.md) defines launch
and readiness. Physics/media generation lives in `../d6_4_preview_v2/`.

## Normal pilot workflow

From the repository root:

```bash
python scripts/d6_4_task/ready.py check
# Run only when a model-backed pilot is requested:
python scripts/d6_4_task/ready.py run --run-dir artifacts/d6_4_pilot_runs/pilot_001
```

The launcher verifies and runs the frozen controller/runtime. It explicitly uses
`claude-local / claude-opus-5-5`; build/check never make model calls. Do not invoke
`pilot.py` directly against the original evidence directory. Check/launch needs
Python with NumPy, bubblewrap, taskset and the local Claude route available. Live
authentication is not tested by `check`.

| Source | Maintained purpose |
| --- | --- |
| `ready.py` | Package, check, launch and resume evaluation; new output directories only |
| `common.py`, `sandbox.py` | Source/package paths and isolated execution |
| `pilot.py`, `evaluate_pilot.py` | Development controller, frozen execution and private evaluation |
| `public_docs/`, `support.py`, `track_video.py` | Current agent instructions/budget, known mechanics and optional RGB tracking |
| `score.py`, `metric_checks.py` | Geometry metric and numerical/invalid-output checks |
| `prepare.py`, `extract.py` | Authoring controls/public inputs and extracting known mechanics |
| `native_witness.cpp`, `witness.py`, `extra_checks.py`, `preflight.py` | Maintainer-only original-material reconnection and reference checks |
| `materials.py`, `baseline_job.py`, `baselines.py`, `refine_baselines.py`, `memoryless_check.py` | Fitted shortcut screen, including the broader public-only fit |
| `track_all.py`, `observation_audit.py` | RGB observation extraction and private uncertainty audit |
| `sensitivity.py`, `sensitivity_job.py` | Shared-strength sensitivity screen |
| `report.py` | Reproduce the recorded bounded challenge report from its evidence |

## Source maintenance and packaging

Source is maintained here; frozen copies are execution evidence, not additional
editable source trees. Never patch an existing delivery or rewrite a completed
pilot to match current source. Build an explicitly named new package when changing
execution behavior:

```bash
python scripts/d6_4_task/ready.py build --package artifacts/d6_4_pilot_ready/v2 --version d6.4-local-pilot-v2
python scripts/d6_4_task/ready.py check --package artifacts/d6_4_pilot_ready/v2
```

Building snapshots current source/templates and shared provider code, retained
public/reference data, and the independent D6.4 runtime. It does not bootstrap
runtime libraries from another task or silently change the default v1 delivery.
A new readiness receipt is required before launch. Public templates are copied
verbatim; task wording is no longer patched by the builder.

`D64_PACKAGE_ROOT` and `D64_RUN_ROOT` configure packaged controllers. Without them,
numerical evidence scripts retain the established `artifacts/d6_4_task/` paths.
Authoring/reference scripts are explicit maintenance operations, not launch-time
steps: some write those evidence paths. Use a fresh authoring workspace and never
rerun them over completed evidence. The original OpenSees environment is required
only for reference regeneration/reconnection, never for a normal pilot:
`openseespy 3.7.1.2`, `openseespylinux 3.8.0.0` (engine 3.8.0), with the retained
native bridge/header hashes in `extra_reconnection.json`. Existing authoring
scripts use `artifacts/d6_4_reference_env/dependencies` and the retained
`artifacts/d6_4_reference_env/opensees-source` checkout. Compatibility links under
`/tmp` support recorded commands, but current source uses these stable paths.

Retain `artifacts/d6_4_task/extra`: D6.2 also uses those generic dependencies.
Raw results, manifests, submitted code and provider logs substantiate the current
challenge result and are not obsolete just because the initial screen completed.
