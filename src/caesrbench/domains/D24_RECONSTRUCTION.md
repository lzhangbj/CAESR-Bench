# D2.4 optional-template reconstruction interface

The v2 contract makes SMPL an optional reference. Reconstruct both identifiable
people's body/clothing shape, appearance and continuous motion over [0,3] seconds.
You may retain, modify or replace either mesh and rig; change mesh connectivity,
skinning weights and skeleton; and include clothing or hair as additional meshes
inside the corresponding person's asset. Keep target IDs t0/t1 and asset IDs a0/a1.
Use the disclosed world/camera calibration. Background reconstruction is out of scope.
The scene is editable triangle geometry and materials, animated by numeric root
and joint channels. Rendering is offline through the trusted Blender 4.5.3 loader.

## Scene construction and motion

Construct `Reconstruction(interval, assets, context=None, landmark_bindings=anchors)`.
`to_capture()` returns `d2-reconstruction-v2` when anchors are provided. Its fields
are version, assets, animation, context and landmark_bindings. Call export with the
public contract and templates to validate and write reconstruction.json; then package
with reconstruction_tool. Textures are embedded in this JSON, so no texture sidecar
files or post-acceptance build program are required. The manifest hashes the entire
capture, including texture bytes and landmark bindings. summary.md must describe
methods, refinements, known limitations and any decision to submit early.

An asset contains scene, rig (optional) and sha256. Reconstruction computes digests.
Mesh fields: vertices, triangles, per-triangle material indices, per-corner unit
normals; image-capable meshes additionally contain per-triangle-corner UVs.
Use multiple meshes per asset for clothing/hair. A custom rig uses
linear-blend-skinning-v1, ordered joints (name, parent, rigid rest transform, kind,
axis, limits), and one nonnegative normalized weight row per concatenated vertex.
Joint kinds: fixed, rotation (wxyz quaternion), revolute, prismatic. The existing
pose-corrective-lbs-v1 format is also accepted within allocation bounds. A rig is
not required when root motion suffices. Anatomy is inferred from public images;
extra joints are permitted, but wrist bindings must represent the actual wrists.

The animation SDK's register_articulated_motion takes target ID, asset ID, times,
translations, wxyz root quaternions and joint-channel arrays. Knots span [0,3].
Translation and scalar channels interpolate linearly; rotations use shortest-path
SLERP. Supply channels for all movable joints. No agent code runs during playback.

## Image textures

```python
from caesrbench.domains.embedded_textures import promote, add_texture
scene = promote(asset['scene'])
index = add_texture(scene, '/work/shirt.png')
scene['materials'][0]['texture'] = index
scene['meshes'][0]['uvs'] = triangle_corner_uvs  # [triangle][3 corners][u,v]
asset['scene'] = scene
```

Prepare PNG files in RGB8 mode (e.g. Pillow image.convert('RGB').save(...)).
The self-contained mesh-capture-v6-image-dev schema adds textures to the scene,
texture (integer index or null) to each material, and uvs (array or null) to each
mesh. Each texture record has sha256, width, height, bytes and png_base64. The
helper validates and embeds the image. Derive textures from the public photographs
or author them during development; fetching the source episode or hidden imagery
is forbidden. UV origin is bottom-left, repeat wrapping, linear filtering. PNG
color is interpreted as sRGB and converted by Blender; a texture replaces the
material base color. Untextured material colors are linear RGB. Roughness and
metallic remain scalar parameters. Alpha/transparency, arbitrary shaders, image
sequences and neural renderers are outside this numeric scene format. Convert
JPEG/palette/RGBA images to RGB PNG before embedding. UVs remain attached to the
surface through skinning. Both people may use different textures/materials.

## Anatomical landmark bindings

Read `scene_contract.json.reconstruction.landmark_policy` before binding.
The `d24-surface-wrist-v1` successor requires a fixed convex combination of
3 or 4 vertices on one supported connected mesh surface for each wrist:

```python
from caesrbench.domains.reconstruction_surface_anchors import bind_center
# Choose the anatomical wrist center in your own mesh's rest coordinates.
left = bind_center(asset, mesh_index=0, center=my_left_wrist_center)
# Returned form: {"mesh": 0, "vertices": [i, j, k, l], "weights": [w0, w1, w2, w3]}
anchors = {'t0': {'left_wrist': left, 'right_wrist': right},
           't1': {'left_wrist': other_left, 'right_wrist': other_right}}
```

The weighted center may lie inside the wrist: an arbitrary skin-surface point is
not necessarily the anatomical wrist center. Weights must be strictly positive
and sum to one; indices must be distinct, in range, and span a nondegenerate patch.
All support comes from vertices actually rendered and deformed by the same rig.
Bare joint origins, per-frame binding changes and animated offsets are rejected.
The template command derives defaults from generic SMPL rest geometry alone.
Custom geometry must be rebound; a custom rig need not use SMPL joint names.
`bind_center` fails if the requested center lacks supported local geometry; it does
not guess anatomical position from images or consult private labels.

Let L be the rest asset's bounding-box diagonal. The policy requires patch
vertices within 0.06 L of their weighted center, connected-component surface area
at least 0.005 L², and nondegenerate triangles wholly within 0.08 L of the center
with total area at least 0.0005 L² in that component. Separate clothing/hair meshes
are allowed. Tiny detached markers and a thin bridge borrowing distant surface
do not satisfy these checks. Connectivity is by mesh vertex indices; weld duplicate
seam vertices if they would separate the wrist's support. These are representation
validity checks, not proof of anatomical correctness. Keep actual left/right wrists
consistent with the public photographs. Animated patch degeneracy is invalid.

The fixed binding is evaluated through the same numeric deformation and world
transform as the person's rendered geometry. Geometry unchanged implies wrist
position unchanged. The judge compares the resulting point with existing reviewed
wrist observations and temporal pairs; it does not score full-body pose accuracy.
Shape, RGB and occlusion scores continue to use the person's assigned meshes.

Legacy v2 contracts without landmark_policy retain their original joint or
triangle/barycentric binding syntax. The successor does not silently reinterpret
those packages: rebind and export against the successor contract. Old frozen
contracts and results retain their original meaning.

## Resource limits

Each person: 100,000 vertices, 200,000 triangles, 128 joints, 1,024 materials,
2,000,000 skin-weight entries and 8,000,000 pose-corrective scalar entries.
Total: 200,000 vertices and 400,000 triangles; 4,096 motion knots per person.
Neutral asset extent on each axis must be between 0.01 and 4 metres.
Textures across both people: at most 32 images, each side at most 4,096 pixels,
32 Mi pixels total and 96 MiB total PNG bytes. The entire submission, including
base64 overhead, JSON, summary and manifest, remains limited to 512 MiB.
Development: 6,000 active seconds, 8 CPUs, 64 GiB RAM, one H100, 64 GiB workspace.
Judge: 1,800 active seconds, 4 CPUs, 64 GiB RAM, one H100. Setup is separately timed.
All development renders and fitting computations consume the development budget.
