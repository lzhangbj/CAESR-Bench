# Multi-gyro scene primitives

`model.py` supplies geometry, inertia construction, torque laws and simulation
helpers used by `../d4_5_gyro_task/build_release.py`. `render.py` supplies the
approved Blender 4.5.3 LTS scene used by `render_release.py`.

The preview constants in `model.py` are authoring templates, not the private
inertias or hidden cases of gyro-r1. Use the release tools and frozen artifacts
listed in [maintenance](../d4_5_gyro_task/README.md); do not launch the old preview
as a current task. Obsolete preview publishing and experiment launchers were removed.
