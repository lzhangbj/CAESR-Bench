# D6.3 source map

Current assets: `artifacts/d6_3/current/`. [Task](../../doc/release/task_spec/D6.3/TASK.md) and [maintenance workflow](../../doc/implementation/tasks/D6.3.md) describe the current contract.

- `scripts/d6_3`: integrity check and unchanged trajectory metric.
- `scripts/d6_3_physics`: private mass/energy/cavity model and reference stepping. Never expose this directory to agents.
- `scripts/d6_3_media`: current scene and render implementation, without chained historical renderer templates.
- `scripts/d6_3_pilot`: explicit fresh-run packaging, runtime checks, isolated development and scoring.

Run `PYTHONDONTWRITEBYTECODE=1 python scripts/d6_3/check.py --numerics` for model-free maintenance validation. Current data directories are protected from pilot writes; set `D63_RUN_DIR` for new campaigns. Shared runtime and pinned Blender installations are referenced explicitly in the implementation document.
