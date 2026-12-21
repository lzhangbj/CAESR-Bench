# D4.5 maintenance and agent launcher

Current specification: [task spec](../../doc/release/task_spec/D4.5/README.md).
Historical frozen release: `artifacts/d4_5/releases/gyro-r1`. The active maintained candidate is selected by `doc/implementation/tasks/C2_CURRENT.json`; new diagnostic qualification receipts are recorded separately.

## Supported operations

```sh
PYTHONPATH=artifacts/maintenance/d4_launch_20261031/controller/src python -m caesrbench.tasks.d4_common.current inspect D4.5
PYTHONPATH=artifacts/maintenance/d4_launch_20261031/controller/src python -m caesrbench.tasks.d4_common.current evaluate D4.5 --submission /absolute/submission --output /absolute/new-output
```

`inspect` describes the active maintained candidate. `check` verifies its maintenance identity and is explicitly a local integrity check, not a launch-readiness certificate. `evaluate` scores an existing submission using the maintained controller; none of these commands calls a model.
The Python path is a local convenience, not a portable runtime specification.

`stage/` contains the maintained capture, public self-test and scorer. `score.py`
re-exports its pose metric; `sdk.py` contains public kinematics and torque helpers.
Frozen execution continues to use the release's own stage and controller copies.

## Authoring and delivery tools

- `build_release.py`: private instance and reference trajectories.
- `render_release.py`, `check_release_scene.py`, `check_release_physics.py`: rendering and correctness checks.
- `package_release.py`, `qualify_release.py`: allowlisted package and model-free reference rehearsal.
- `freeze_release.py`, `finish_release.py`: original r1 delivery orchestration.
- `update_release_site.py`, `check_release_site.py`: public review page preparation and checks.

These scripts describe release authoring. They must not overwrite gyro-r1.
For a new release, choose a new output version and qualify it separately.
Packaging uses gyro-r1's generic library, controller, configuration and known-inertia
fixture plus the maintained `stage/` adapters; no retired dataset is required.
Rendering requires an explicit output root and the pinned Blender 4.5.3 LTS launcher.

`update_release_site.py` prepares local current-only review content; it does not deploy.
`check_release_site.py --output /absolute/new-output` checks that content without
changing frozen evidence. `pilot.py` is the gyro-specific C2 launcher. It requires fresh source/package/runtime-bound readiness, uses the common lifecycle and the explicit `claude-local` / `claude-opus-5-5` route, and never overwrites historical releases.

```sh
controller="$PWD/artifacts/maintenance/d4_launch_20261031/controller"
PYTHONPATH="$controller/src" python "$controller/scripts/d4_5_gyro_task/pilot.py" \
  --candidate "$PWD/artifacts/maintenance/d4_launch_20261031/d45/candidate" \
  --readiness "$PWD/artifacts/maintenance/d4_launch_20261031/d45/partitioned-resume/readiness.json" \
  --output "$controller/runs/gyro_NEW" --diagnostic-seconds 600 --allow-live
```

Omit `--diagnostic-seconds` for the normal 6,000-second development budget. A diagnostic override is limited to 1–600 seconds and applies to the same deadline used by tools, model calls and submission freeze. The startup message explicitly takes precedence over the public default duration. Short diagnostics are recorded as such and do not establish full-budget agent performance. Qualification and post-submission judging retain their own declared budgets.

Fresh plant/gyro full-corpus qualification is available through `scripts/d4_maintenance/qualify_current.py D4.5 --output /absolute/new-qualification`. It copies the maintainer-only known-inertia fixture into a new private directory, checks current numerical references and exercises the real cluster lifecycle. Its score is not an agent result.

For the 2026-10-31 admitted candidate, use the [frozen-controller entry](../d4_maintenance/README.md) and the matching receipt in the [launch-status index](../../doc/implementation/tasks/D4_LAUNCH_STATUS.json). The broad live source inventory changed in an unrelated D1 instruction during validation; the preserved original-hash controller is the qualified execution source.
