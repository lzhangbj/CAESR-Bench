# D1.4 body and person interface (engineering v1)

Reconstruct visible clothed geometry and separately fit a SMPL-X body for each
reconstructed person. The scene may use any common frame and uniform scale.

Bind every person to mesh object names in the `people` field of scene.json.
During development, `scene_sdk.register_person(person_id, mesh_objects)` followed
by `scene_sdk.save_submission(directory)` writes these bindings for you.
Multiple meshes can belong to one person; one mesh cannot belong to two people.
Use scene.json `context` or `scene_sdk.register_context(mesh_objects)` for non-person context; forgotten
labels fail body/group validation. IDs are your own labels,
not source identities. Register cameras as described in CAMERAS.md.

Submit `bodies.json` beside `scene.blend` and `scene.json`. See BLEND_SUBMISSION.md. The public module
`caesrbench.domains.human_schema` defines the exact schema, pinned release,
implementation identity, model SHA-256 values, and `default_record(person_id)`.
Top-level fields: `schema_version`, `model_release`, `implementation`, `bodies`.
Each record contains `person_id`, `model_id`, `model_sha256`, `betas` (10),
`expression` (10), `body_pose` (21×3), `left_hand_pose` and `right_hand_pose`
(each 15×3), `jaw_pose`, `leye_pose`, `reye_pose`, `global_orient` (each 3),
`scene_scale` (positive) and `translation` (3). Rotations are axis-angle radians,
full hand poses use flat means, and model translation is zero before applying
`scene_scale * vertices + translation`. Generated joints use the same transform.
Use the exact identity fields from the module. IDs must match person mesh groups.
This file shares the total submission allowance; there is no independent file or record-count quota.

Generic, licensed SMPL-X v1.1 neutral/female/male NPZ files are provisioned in
`/stage/models` independently from target evidence. Never include model files in
submissions. The generic NumPy evaluator in `caesrbench.domains.smplx_numpy`
is available for forward reconstruction without network access. No target fit,
body shape, calibration, scale or person labels are supplied. All target evidence
is in the RGB observations. Model fitting consumes development resources.

Scene preparation copies the accepted body JSON into the data-only capture. The judge
checks its hash against the frozen submission and independently regenerates it.
Missing or malformed body records make the required submission incomplete.
Public validation exposes structural errors only. Every person record must have
matching scene geometry and the pinned generic model identity.
