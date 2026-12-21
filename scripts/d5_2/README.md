# D5.2 current implementation

[Task and maintenance guide](../../doc/release/task_spec/D5.2/IMPLEMENTATION.md).
Current delivery is selected by `CURRENT_PUBLIC_PACKAGE.json`; this tree has one
pilot entry, `campaign.py`, with two independent 1200-second attempts and no token
or cost stopping threshold. It requires a fresh output directory.

Model-free checks:

```bash
python scripts/d5_2/verify.py
PYTHONPATH=src python -m pytest -q tests/d5_2
python scripts/d5_2/report.py
```

`package.py --output <new-directory>` copies the verified public delivery.
`sdk/` mirrors current delivered code; `metric.py` preserves scoring exactly.
`native/` holds the adopted build recipes and requires the pinned artifact build
inputs; it is not a standalone clean-room build. `baseline.cu` is maintainer-only.

`campaign.py --output <new-directory>` makes model calls and allocates GPUs;
run only when requested. `render_demos.py --output <new-directory> --gpu <id>`
uses the Blender 4.5.3 launcher and pinned references. No automatic requalification,
rerendering, ZIP generation or publication occurs during maintenance.
