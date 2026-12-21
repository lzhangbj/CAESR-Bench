# D1.4 operation guide

Read /public/TASK.md. Only the people and the input cameras are scored; other
geometry is optional context. Input paths, IDs and dimensions are in /public/observations.json.
Use BLEND_SUBMISSION.md for scene.json and saving, CAMERAS.md for projection,
and SCENE.md for supported scene features.
HUMANS.md defines the required bodies.json and how to bind meshes to people or
context with the SDK (never by editing scene.json).
Use Blender 4.5.3 LTS. Save all dependencies inside the package or pack them.
The generic minimal_scene.py example reads the actual input inventory and saves
a format-valid starting scene: one placeholder person (a cube bound to
`example_person`), a default body record, an empty context list, a light and
placeholder cameras. Replace them with your reconstructed people, their fitted
bodies, the lighting that reproduces their appearance and your estimated cameras.
Run it during development with Blender --background --python-exit-code 2
--python /public/interface/minimal_scene.py -- --public /public
--output /work/submission.

```sh
PYTHONPATH=/public/interface python3 -m caesrbench.domains.d1_tool package --public /public --submission /work/submission
PYTHONPATH=/public/interface python3 -m caesrbench.domains.d1_tool inspect --public /public --submission /work/submission
PYTHONPATH=/public/interface python3 -m caesrbench.domains.d1_tool validate --public /public --submission /work/submission
PYTHONPATH=/public/interface python3 -m caesrbench.domains.d1_tool preview --public /public --submission /work/submission --camera INPUT_ID --output /work/preview.png
PYTHONPATH=/public/interface python3 -m caesrbench.domains.d1_tool preview --public /public --submission /work/submission --camera-json /work/my-camera.json --output /work/preview.png
```

Replace INPUT_ID with an ID from the observations manifest. A custom camera is
only a preview of your scene; it does not add an input camera. Its image dimensions
default to the first input image; D1.2–D1.5 also accept --width and --height together.
Repackage after every change to scene, metadata or assets. Validation checks
structure and supported features, including that every mesh is bound to a person
or to context; use previews to compare with the input images.
`caesrbench-submit` does not open scene.blend, so run `validate` before submitting.
For D1.2–D1.5 preview quality use --render-samples and --device CPU|CUDA.

The total submission allowance is 512 MiB.
All submitted files, including the manifest, share this allowance. No smaller
per-file quota applies. Stage CPU/RAM/GPU, workspace and time limits are in
/public/budget.json. The deadline is fixed when the session starts; nothing
extends it. `caesrbench-time` shows it and the time remaining. Save summary.md
and all required files, package and validate, then run `caesrbench-submit`,
which submits /work/submission.
An accepted submission is kept exactly as submitted and does not end the session:
you may keep working and submit again, and the last accepted submission is the
one evaluated. A rejected submission may be repaired before the deadline.
Saving, packaging, validation and checkpoints alone do not submit.

The container has no network access: it reaches only the proxy that the agent CLI uses for its model service. Downloads, package indexes, web search and web fetch are unavailable; use the provided generic tools, documentation and resources. Build and judging run later in fresh containers without any network. Only the supplied RGB observations are target evidence; retrieving target assets, hidden data, body fits, calibration, mirrors or leaked solutions remains prohibited.
