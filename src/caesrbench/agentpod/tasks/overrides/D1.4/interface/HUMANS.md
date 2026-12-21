# D1.4 body and person interface (engineering v1)

Reconstruct the clothed surface of each person in the photos and separately fit
a SMPL-X body to each reconstructed person. Only the people (and the input
cameras) are scored; other geometry is optional context and is not scored.
The scene may use any common frame and uniform scale.

Bind meshes with the SDK on the mesh objects in Blender:
`scene_sdk.register_person(person_id, mesh_objects)` for each person and
`scene_sdk.register_context(mesh_objects)` for any other mesh (optional context
such as a floor), then save with `scene_sdk.save_submission(directory)`. This
stores each binding on its mesh object in scene.blend and writes the `people`
and `context` lists of scene.json from those objects. The two must agree, so do
not edit the bindings in scene.json by hand: a binding present in only one of
them fails `validate` with `Invalid mesh person ID` or with `D1.4 requires an
explicit person or context binding for every mesh`.
Multiple meshes can belong to one person; one mesh cannot belong to two people
or be both a person's and context. Every mesh in the selected scene, hidden ones
included, must belong to exactly one person or to context; `context` may be an
empty list. An unbound mesh also fails scene preparation. IDs are your own labels,
not source identities. Register cameras as described in CAMERAS.md.
`save_submission` writes `cameras` only from cameras registered in the current
Blender session: after re-opening a saved scene.blend, register every input
camera again (with its calibration, if you use one) before saving.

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

The generic model manifest and licenses are available read-only in /stage/model-licenses, including the implementation license in reference/smplx-0.1.28-LICENSE.
