# D5.4 component library: build recipe and gate (no private data in this directory)

This builds a contact-free MuJoCo 3.3.7 library exposing the four D5.4 operations (`d54_geometry`, `d54_point_jacobian`, `d54_smooth_dynamics`, `d54_step`) plus `d54_info`. The task model is embedded with its meshes and names zeroed. The outputs are byte-identical to the current component service (`caesrbench/tasks/d5_4_towing/kernel.py`).

## Contents
| path | what |
|---|---|
| `build.sh` | `build.sh <mujoco-3.3.7 src> <model_stripped.mjb> <out dir>`: compiles 22 engine files, applies 4 patches, links one stripped `.so` with only the `d54_*` exports. The host only compiles. |
| `patches/*.diff` | Unified diffs against MuJoCo 3.3.7 `src/engine`: contact instantiation and counting removed, `mj_contactPassive` and `mj_contactForce` removed, `mj_geomDistance` and nativeccd removed. |
| `src/` | `d54support.c` (the four operations, mirroring kernel.py), `stubs.c` (`mj_collision` stub and unreachable stubs), `exports.map`, `model_blob.S.in` (`.incbin`), `make_patches.py` (regenerates the diffs). |
| `d54support.py` | Pure-Python ctypes wrapper with the same interface as `sdk.SupportClient`. It runs a start-up self-test (`selftest.json` next to it; about 40 calls on public demo states, about 7 ms) and raises `RuntimeError("D5.4 component self-test failed: ...")` on drift. As a command: `python3 d54support.py --selftest [--library PATH]` prints one JSON line and exits 0 or 1. |
| `gate.py` | **The mandatory gate**, one command. It replays all 20,864 reference calls in one offline CPU Pod and writes `gate-result.json`. The exit code is non-zero on any difference. |
| `pod/` | Pod-side scripts: `p2_compare.py` and `d54cases.py` (the gate replay); `p1_reference.py` (makes the reference dataset; trusted Pod with stock MuJoCo); `p1_strip.py` (makes `model_stripped.mjb`; trusted Pod); `p3_attack.py` and `attack.c` (extraction attempts). |
| `run_pod.py`, `make_selftest.py`, `recoverability.py` | Host drivers used in c2-d54f (paths there are specific to the order directory). |

## Private inputs needed at build/gate time (NOT in this directory)
| input | where (2026-11-11) | used by |
|---|---|---|
| `model_stripped.mjb` (54,299,569 B, sha256 `b65490904a3a489057fe3f92762a5acabb68d52e7b8fa821ed42f519de080eb2`) | `.cache/harbor/agentpod/c2-d54f/runs/run-6-strip/outputs/strip/` | `build.sh` |
| Original private model (`scene.xml` + `assets/`; it regenerates the stripped mjb through `pod/p1_strip.py` in a trusted Pod) | `…/d54-pkg-v7/publication/package/assets/scoring/D5.4-model/` (copy in `c2-d54f/inputs/model/`) | `p1_strip.py`, `p1_reference.py` |
| Reference dataset `log.npz` (sha `951ef78c…`) and `invalid.json` (sha `5a9bd113…`) | `.cache/harbor/agentpod/c2-d54f/stage-p2/data/` | `gate.py --dataset` |
| D5.4 learner runtime rootfs (no stock MuJoCo) | `…/d54-pkg-v7/publication/runtime/learner/rootfs` | `gate.py --runtime` |

The hitch site ids (dog 1, cart 2) are passed at build time (`-DD54_SITE_DOG=1 -DD54_SITE_CART=2`) because names are zeroed in the embedded model. Rebuild them with `p1_strip.py` if the model changes.

## Rebuild and gate (both mandatory after any change of model, sources, compiler, flags or image)
```
export TMPDIR=<budgeted dir>; export PYTHONDONTWRITEBYTECODE=1
git clone --depth 1 --branch 3.3.7 https://github.com/google-deepmind/mujoco <src>   # commit f1d45bd5...
bash recipe/build.sh <src> <model_stripped.mjb> <out>        # deterministic: same sha256 on rebuild
cp <out>/out/libd54support.so recipe/d54support.py <final dir>/ ; cp <selftest.json> <final dir>/
PYTHONPATH=src python3 -B recipe/gate.py --library <final dir> --dataset <dataset dir> \
    --run-dir <new evidence dir> --order-id <id> --build-info <out>/out     # exit 0 = PASS
```
The build flags must stay exactly as in `build.sh`. In particular `-fno-builtin-sin -fno-builtin-cos` is required: without it gcc fuses sin+cos into `sincos`, which changes the last bits in 1.3 % of calls.

Bit-identity was verified only on Intel Xeon Platinum 8480+ with glibc 2.35 (Ubuntu 22.04, libm sha `00830df3…`).

## Gate pass condition (exact; also written into every `gate-result.json` as `pass_condition`)
The gate passes only if all of the following hold:
1. Every reference call (20,864) is replayed.
2. For every call where the current service returned outputs (20,824), the library's outputs are byte-identical, field by field (float64).
3. For every call, the status (outputs or error) is identical.
4. For every call the current service path refuses, the exception a `SupportClient` caller observes is identical in **type and message text**. That covers the client-side JSON refusals, e.g. `ValueError('Out of range float values are not JSON compliant: nan')`, and the service-side `ValueError('invalid support request')`. **Accepted differences: none.**
5. Conditions 1–4 also hold for a second replay in the same process and for a replay under the Pod's system loader.
6. The start-up self-test and `d54support.py --selftest` both pass.
7. The runtime contains no stock MuJoCo.
8. All Pods and PVCs are confirmed deleted.

Known behavioural differences that the dataset does not exercise, and that are therefore outside the gate:
- The library has no 500k call quota, so the client's "call budget exhausted" never occurs.
- A request over 1 MiB raises `RuntimeError('support disconnected')` as the client does, but later calls keep working, whereas the real client's socket would be closed.

## r2 (2026-11-11) changes
- **Wrapper errors now match the client exactly.**
  - Each call first serializes its request exactly as `SupportClient` does. Requests the client refuses locally (NaN/inf, unserializable objects) raise the same exception with the same text.
  - Requests the service refuses raise exactly `ValueError('invalid support request')` (no longer a subclass), with the kernel's reason in `.detail`.
  - Cost: about 7k calls/s instead of 11–13k.
- **The gate checks the observable error** (type and text) and states its pass condition.
- **More model data zeroed** by `pod/p1_strip_r2.py`, on top of the r1 strip. Proved unused by the four operations: the compiled engine reads these fields only in collision, rendering or sensors (not compiled or never reached), tendon wrapping (no tendons), or fluid forces (density = viscosity = 0).
  - `geom_rgba` and `geom_matid` (set to -1) for all geoms;
  - `geom_size`, `geom_rbound` and `geom_aabb` for the 36 visual-only geoms;
  - `bvh_aabb` for all nodes;
  - `site_size`, `site_rgba` and `site_matid`;
  - the light colours.
- **Private build input:** `model_stripped_r2.mjb` (sha `c22caab9…`), in `c2-d54f/runs/run-9-strip2/outputs/strip2/`.
