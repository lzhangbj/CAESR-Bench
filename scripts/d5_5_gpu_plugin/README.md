# D5.5 maintained GPU implementation

Status: local pilot ready. [Task](../../doc/release/task_spec/D5.5/README.md) · [Handoff](../../doc/release/task_spec/D5.5/PILOT_HANDOFF.md).

## Entrypoints

```bash
PYTHONPATH=src python -m caesrbench.tasks.d5_5_coupling verify
python scripts/d5_5_gpu_plugin/pilot_time_only.py --out NEW_DIRECTORY
python scripts/d5_5_gpu_plugin/score_pilot.py --pilot PILOT_DIRECTORY --out NEW_EVALUATION_DIRECTORY
```

The pilot command is a model-free preflight unless explicitly given `--allow-live`. Live runs use claude-local / claude-opus-5-5 and 1200 seconds overall, without request/token/demo-count budgets. Scoring runs two full private cases in an isolated GPU sandbox; it does not modify the submission or expose private reference states to it.

## Source map

- `support.py`, `core_neighbors.py`, `native.cpp`, `native_adapter.py`, `component_run.py`, `rotation.py`, `interface.h`: current fluid/PBD support and plugin ABI.
- `fixture.py`, `contact_fixture.cpp`: public empty-response examples. `private/author.py`: maintainer witness, never published as agent input.
- `pilot_time_only.py`, `development_time_only.py`, `pilot_tools.py`, `pilot_model.py`, `preview_state.py`: current 20-minute controlled-tool pilot.
- `score_pilot.py`, `geometry.py`: private evaluation, physical geometry and inertia; frozen `scoring.py` and state conversion live in `src/caesrbench/tasks/d5_5_coupling/`.
- `surface.py`, `render.py`, `produce_media.py`, `check_media.py`: reconstruct/render the fixed reference; Blender 4.5.3 LTS via `scripts/blender.py`.
- `update_site.py`, `site_layout.py`, `gpu-video.js`: public review site. Only documentation, aggregate results and demo media are published.
- `build_native.py`, `native_support/`: current native wrapper and contact dispatch; builds require explicit qualified upstream source/build/archive directories and a fresh `--out`. Rebuilt binaries require new qualification.
- `package_candidate.py --out NEW_DIRECTORY`: stage a verified copy of the current public package for new work.
- `audit_candidate.py --out NEW_REPORT.json`: read-only current SDK, native linkage and initial-input audit.
- `check_operators.py`, `cluster_witness_v2.py --out NEW_DIRECTORY`: private operator and sandbox comparisons.
- `check_development.py --out NEW_DIRECTORY`, `check_tool_bridge.py --out NEW_DIRECTORY`: current public-package checks; the former runs a GPU sandbox, the latter is model-free without simulation.

## Retained compatibility and evidence

The frozen manifest binds `pilot.py`, `development.py`, `pilot_model.py`, `pilot_tools.py`, `preview_state.py`, and `check_scoring.py` by hash. Keep their qualified contents unchanged. `pilot.py` and `development.py` retain historical limits and are not the current launch entry. The time-only runner uses separate configuration. `scripts/d5_5_package/export_case.py` is only an import adapter for frozen `check_scoring.py`; the CPU exporter and runner were removed.

`scripts/d5_5_gpu/solver.py` and `neighbors.py` remain the private complete GPU comparator for operator tests. They are not exposed to the agent. `protocol.Clock.public_state` remains pinned as the state-to-scoring converter; the old JSONL CLI/client is retired.

Frozen public inputs: `artifacts/d5_5/gpu_release_20261023/`. Accepted numeric evidence: `artifacts/d5_5/gpu_plugin_20261023/`. First actual pilot and private test results: `artifacts/d5_5/pilot_20min_20261024/`. Cleanup does not delete or relabel those immutable artifacts.

## Fresh output and storage

`produce_media.py --out NEW_DIRECTORY --surface-pythonpath QUALIFIED_DEPENDENCIES --gpu INDEX` regenerates surfaces and videos from the retained fixed references. `update_site.py --out NEW_DIRECTORY` builds a local publishable site; it does not deploy it. `check_media.py --out NEW_REPORT.json` verifies the retained current frames and videos. Old render surface caches are regenerable and were removed.

The original frozen controller files listed above remain solely because the release manifest binds their hashes. Current commands use `pilot_time_only.py` and the frozen public package. Completed reports are never overwritten by maintenance checks. Current cleanup evidence and storage accounting: `artifacts/d5_5/cleanup_20261026/verification.json`.
