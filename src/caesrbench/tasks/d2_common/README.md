# D2 observation-source utilities

These modules support the current joint reconstruction tasks. They decode licensed numeric body models, convert coordinates, validate private source manifests, project geometry into calibrated images and prepare reviewed observation support. They do not expose the earlier known-geometry task or a submitted-program judging route.

The task implementation is [d2_reconstruction](../d2_reconstruction/). Agents submit `reconstruction.json`, `summary.md` and a hashed `submission.json` through the [current submission contract](../../runtime/d2_reconstruction_submission.py). Development includes authoring and export; the independent judge consumes data without executing submitted builders.

`real_case.py` validates source records and paths. `body_model.py`, `conversion.py`, `numeric_pickle.py` and `legacy_model.py` provide numeric model decoding and conversion; the word “legacy” in the model decoder refers to the external serialized model format. `evaluation.py` supplies projection and visible masks. Harmony access, preparation, image annotation and review modules retain the licensed-source and human-review boundaries needed by the current cases.

See the [current task specifications](../../../../doc/implementation/tasks/README.md) and [current evidence](../../../../doc/implementation/checkpoints/D2_EVIDENCE.md).
