# D2 development animation contract

The in-memory numeric format is `d2-animation-v1`. The builder writes
`d2-animation-binary-v1`: `capture.json` metadata plus little-endian numeric
arrays under `motion/`. Source and capture packages have separate 512 MiB
expanded-byte limits. Each array descriptor contains exactly `path`, `dtype`,
`shape`, `bytes`, and `sha256`. The writer emits `<f8`; the independent loader
accepts `<f4` and `<f8`. Dimensions, channel shape and exact byte products are
checked before decoding. Hashes and finite values are independently checked.
Unknown fields, array aliases, undeclared files, links/hardlinks, traversal,
special files, trailing bytes and aggregate expansion overflow fail closed.

`load_capture(path, contract, assets)` accepts the metadata path or capture
directory. `write_capture_directory(capture, directory)` exports arrays. The
loader also accepts bounded inline JSON for small development fixtures. JSON
rejects duplicate keys and nonfinite constants. Array size is bounded by actual
bytes plus stage RAM/time. Task-specific motion policies impose additional limits:
D2.1 admits at most 4,096 knots per target and requires the public-time interpolant
to be preserved within 1e-6 m / 0.001 degrees. See its
[scoring contract](../tasks/d2_1_single_object_motion/SCORING.md). Maximum-budget
resource qualification remains task- and version-specific. Native scenes, callbacks and model code
are never read by trusted playback.

`assets.json` maps immutable asset IDs to `scene`, optional `rig`, and `sha256`.
The digest is SHA-256 of sorted compact JSON `{"scene":scene,"rig":rig_or_null}`.
The scene is an untextured `mesh-capture-v1-dev` neutral mesh with no cameras.
The judge verifies these bytes against the trusted asset inventory; a submitted
hash alone never authenticates an asset. The contract supplies interval endpoints
and exact target-to-asset identity bindings.

A capture has exactly `version`, `interval`, and `bindings`. Except for the
D2.5-v2 partial-coverage extension below, every target occurs once. Each binding contains `target_id`, `asset_id`, `asset_sha256`, `times`,
`translations`, `quaternions`, and `joints`. Times strictly increase and span the
entire declared interval. All channels share that knot vector. Root translation
is metric world translation; unit quaternions use **w,x,y,z**. Translation/scalar
joints interpolate linearly, rotations use shortest-arc SLERP. Queries outside
the interval fail. Playback is stateless and does not expose hidden query times
to the builder.

For a trusted `D2.5` / `d2.5-traffic-scene-v2` contract only, an omitted actor or
partial curve is a valid incomplete reconstruction. The capture interval still
equals the episode, but knots may span a subinterval. Optional `active_intervals`
on each binding are ordered, disjoint positive-duration intervals inside its first
and last knot. Without this field the full knot span is active. The field survives
binary export/import. Playback excludes inactive actors and never extrapolates;
missing required coverage earns zero affected metric credit. Unknown/duplicate
actors, wrong asset hashes and invalid intervals remain structural failures.
When passed the trusted contract, playback also clips actor presence to required
intervals; both public preview and judging do this. D2.5 accepts rigid assets only, at most 10,000 knots per actor, and absolute
translation coordinates up to 1,000,000 m. The rigid SDK registration accepts
`active_intervals=...` as an optional keyword. Other profiles retain full-interval
validation and reject that additional field. See the installed `SCORING.md`.

`Animation(interval, assets)` constructs bindings with
`register_rigid_motion(target_id, asset_id, times, translations, quaternions)` or
`register_articulated_motion(target_id, asset_id, times, root_translations,
root_quaternions, joint_values)`. The submitted `build_animation(asset_dir)`
returns this object or its numeric capture. `asset_dir` holds `assets.json` and
`scene_contract.json`. Optional offline `setup_build.py` executes with
`__name__ == '__main__'`; the builder's working directory is writable output
storage, while its source directory is on the module search path.

A `linear-blend-skinning-v1` rig declares `joints` and `weights`. Each joint has
`name`, parent index (`-1` for root, otherwise an earlier joint), rigid `rest`
matrix, `kind` (`fixed`, `rotation`, `revolute`, `prismatic`), unit scalar `axis`,
and optional scalar hard `limits`. Rest maps the joint's neutral frame into its
parent frame. Motion postmultiplies rest in that local frame. Scalar revolute
channels use radians; prismatic channels use metres. Rotational channels use
parent-local unit quaternions. Skinning transforms are posed-world times inverse
neutral-world. Weights follow concatenated mesh vertex order and sum to one.

`pose-corrective-lbs-v1` additionally declares `pose_correctives`: a map from
rotational joint names to `[vertices,3,9]` numeric bases. Each basis contracts
with row-major `flatten(R_local - I)` and adds its displacement to neutral
vertices **before** skinning. Fixed shape must already be applied to the public
neutral geometry and joint locations. Native MANO/SMPL conversion requires
explicit unit, root-origin, pose-mean and joint-order conventions plus independent
native-model parity measurements. Naming a converted model does not qualify it.

`evaluate_animation` returns merged renderable geometry and per-target poses,
world vertices, meshes, material lists and FK joint positions. Per-target material
indices are local; merged scene indices reference merged materials. Rigid normals
rotate with the root. Deformed normals are geometric triangle normals. Textures
and native executable rig formats are explicitly unsupported in this version.
Numerically nonrepresentable or degenerate posed triangles fail rather than
silently creating an empty render.

`python -m caesrbench.domains.animation_tool` exposes `inspect`, `template`,
`package`, `validate`, and `preview`; use `--help` for arguments. All commands read
only public evidence. Development builds execute submitted code inside the agent
sandbox. Offline judging must independently validate after the builder and its
children terminate. `preview --renderer fixture` shares the deterministic CPU
triangle backend with local integration scoring. `--renderer blender` runs
inside Blender and uses the existing data-only scene loader. These renderers have
different appearance models; geometry parity does not assert appearance parity.

Optional native parity test:

```bash
PYTHONPATH=src CAESRBENCH_TEST_BLENDER=/path/to/blender-4.5.3/blender \
  python -m unittest discover -s src/tests -p test_animation_core.py -v
```
