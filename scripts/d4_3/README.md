# Retained shared runtime/media helpers

Current D4.3 entrypoint: [../d4_3_pilot/README.md](../d4_3_pilot/README.md).

Only `prepare_runtime.py` (verified runtime copy) and `render_blender.py` (shared
trusted media adapter) remain here. Neither is a second task implementation.
New Blender invocations use `python scripts/blender.py -- ...`, exactly 4.5.3 LTS.
