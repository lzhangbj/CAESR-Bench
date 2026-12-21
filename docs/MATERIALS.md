# Materials

The materials are everything a task needs besides the code: task packages,
reference data used for scoring, simulator assets, and the runtimes used inside
the containers (Python, Blender, CUDA libraries). They are published as two
Hugging Face datasets.

| Dataset | Tasks | Access | Download | Rebuilt tree |
|---|---|---|---|---|
| [Linz99/CAESR-Bench](https://huggingface.co/datasets/Linz99/CAESR-Bench) | 55 | public, no account needed | 23.1 GiB | 63.5 GiB |
| [Linz99/CAESR-Bench-restricted](https://huggingface.co/datasets/Linz99/CAESR-Bench-restricted) | D1.3, D1.4, D2.3, D2.4, D2.5 | on request | 1.5 GiB | 2.0 GiB |

> The reference data is included only because evaluation runs offline. Do not
> train, tune or select agents on it.

## Download

`scripts/caesr_materials.py` downloads the packs into `$DL` and rebuilds the
material tree in `$MAT`. It needs Python 3.12; `fetch` uses the Python package
`huggingface_hub` (installed with the code) when present, or prints `hf download`
commands with `--print-only`.

```sh
python3 scripts/caesr_materials.py fetch       --to "$DL" --tasks D1.1 D5.4
python3 scripts/caesr_materials.py materialize --from "$DL" --to "$MAT" --tasks D1.1 D5.4
python3 scripts/caesr_materials.py verify      --root "$MAT" --from "$DL" --tasks D1.1 D5.4
```

| Command | Effect |
|---|---|
| `fetch` | downloads what the named tasks need; `--print-only` prints the download commands instead |
| `materialize` | rebuilds the tree; it can be repeated, and files that are already correct are kept |
| `verify` | compares every path of the tree with the dataset (type, mode, size, SHA-256, hard links) |
| `list --from "$DL"` | prints every task with its download size |

Without `--tasks`, every task of the dataset is handled. Files shared by several
tasks are downloaded and stored once. After a successful `verify`, `$DL` may be
deleted.

## Restricted tasks

Five tasks are built from third-party datasets and body or hand models with
their own terms of use. Request access on the
[dataset page](https://huggingface.co/datasets/Linz99/CAESR-Bench-restricted)
and confirm there that you hold the permissions below. Use the materials for
evaluation only and do not pass them on.

| Task | Source data | Licensed models |
|---|---|---|
| D1.3 | ScanNet++ v2 | none |
| D1.4 | Hi4D | SMPL-X |
| D2.3 | ARCTIC | MANO 1.2 |
| D2.4 | Harmony4D | SMPL |
| D2.5 | Waymo Open Dataset | none |

Once access is granted, download with a token of that account, into a separate
download directory `$DL_R`. The tree `$MAT` may be the same as for the other
tasks.

```sh
export HF_TOKEN=<token of the account that was granted access>
python3 scripts/caesr_materials.py fetch       --repo Linz99/CAESR-Bench-restricted --to "$DL_R" --tasks D1.3
python3 scripts/caesr_materials.py materialize --from "$DL_R" --to "$MAT" --tasks D1.3
python3 scripts/caesr_materials.py verify      --root "$MAT" --from "$DL_R" --tasks D1.3
```

The tasks then run like every other task.

## Size

| | Download | Rebuilt tree |
|---|---|---|
| All 55 public tasks | 23.1 GiB | 63.5 GiB |
| The five restricted tasks | 1.5 GiB | 2.0 GiB |
| One C1 task (D1–D3) | 0.5–1.2 GiB | 0.5–1.0 GiB |
| One C2 task (D4–D6) | 0.5–11.2 GiB | 1.4–14.5 GiB |
| One C3 task (D7–D9) | 3.7 GiB | 7.6–8.0 GiB |
| One C4 task (D10–D12) | 0.7–2.3 GiB | 1.0–2.7 GiB |

During a run the materials are copied into Docker volumes for each container, so
leave room for one more copy of the task's materials per running container.

## Layout

```
$MAT/
  tasks/<task>/              one folder per task, e.g. tasks/D1.1/
    repack-record.json       every file with size and SHA-256, and the
                             environment variables the task reads (harness_env)
    tree/                    C1: task packages
    tree-rec/                C3 and some C1/C2 tasks: packages and runtimes
    build-records/, tree-loop/, tree-ws/, tree-orig/
                             C2: build records, task packages, workspace records
    tree-c4/, tree-ws/       C4: task release and workspace records
  shared/
    runtime-assets/          Python wheels and libraries used by task runtimes
    cuda-seed/               precompiled Blender GPU kernels (optional)
    c2-objects/, c3-objects/, c4-objects/
                             files shared by the tasks of a category
```

Files that several tasks use are stored once under `shared/` and appear in the
task folders as hard links. Which environment variable points at which folder is
listed in [QUICKSTART.md](QUICKSTART.md#per-category).

On Hugging Face each dataset holds `index.json` (tasks and packs),
`manifests/` (every path of the tree with its SHA-256) and `packs/` (every
distinct file once). `materialize` rebuilds the tree from these and checks each
step by size and SHA-256.
