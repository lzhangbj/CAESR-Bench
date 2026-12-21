<h1 align="center">CAESR-Bench: Benchmarking Coding Agents for Executable Scene Replication</h1>

<p align="center">
  <a href="https://caesr-bench.github.io"><img src="https://img.shields.io/badge/Project_Page-caesr--bench.github.io-0f4c81" alt="Project Page"></a>
  <a href="https://arxiv.org/abs/2612.19738"><img src="https://img.shields.io/badge/arXiv-2612.19738-b31b1b?logo=arxiv&logoColor=white" alt="arXiv"></a>
  <a href="https://huggingface.co/datasets/Linz99/CAESR-Bench"><img src="https://img.shields.io/badge/%F0%9F%A4%97_Dataset-CAESR--Bench-ffd21e" alt="Dataset"></a>
  <a href="https://huggingface.co/datasets/Linz99/CAESR-Bench-restricted"><img src="https://img.shields.io/badge/%F0%9F%A4%97_Restricted-5_Tasks-orange" alt="Restricted Dataset"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green" alt="License: MIT"></a>
</p>

<p align="center">
  <a href="https://caesr-bench.github.io/#video">
    <img src="assets/teaser.webp" alt="CAESR-Bench Overview" width="100%">
  </a>
  <br>
  <em>Click the image above to watch the overview video on the <a href="https://caesr-bench.github.io/#video">project page</a>.</em>
</p>

## Overview

**CAESR-Bench** measures how well coding agents build working, executable programs for embodied, simulation, and 3D tasks. It consists of **60 tasks** organized into **4 categories** and **12 task families** (5 tasks per family):

| Category | Question | Task Families |
|---|---|---|
| **C1&nbsp;Reconstruction** | What&nbsp;is&nbsp;the&nbsp;scene? | D1 Static Scene Reconstruction<br>D2 Dynamic Scene Reconstruction<br>D3 Specification Implementation |
| **C2&nbsp;Simulation** | How&nbsp;does&nbsp;it&nbsp;respond? | D4 Intrinsic Dynamics Modeling<br>D5 Interaction Modeling<br>D6 State Evolution Modeling |
| **C3&nbsp;Control** | How&nbsp;can&nbsp;we&nbsp;reach&nbsp;a&nbsp;goal? | D7 Online Control<br>D8 Control Development<br>D9 Policy-based Control |
| **C4&nbsp;Diagnosis** | What&nbsp;has&nbsp;changed? | D10 Passive Diagnosis<br>D11 Active Diagnosis<br>D12 Automated Parameter Calibration |

A run has two phases:

1. **Development.** An agent CLI works alone in a container for a fixed time
   (3600 s by default), with network access only to its model API, and hands in
   a submission.
2. **Evaluation.** The submission is run and scored in fresh containers without
   any network.

Everything runs on one Linux host with Docker (or rootless Podman) and NVIDIA GPUs. All 60 tasks are
listed in [docs/TASKS.md](docs/TASKS.md).

## What you need

| What | Where it comes from |
|---|---|
| Code, task definitions, scoring | this repository |
| Materials of 55 tasks | Hugging Face dataset [Linz99/CAESR-Bench](https://huggingface.co/datasets/Linz99/CAESR-Bench), public |
| Materials of D1.3, D1.4, D2.3, D2.4, D2.5 | Hugging Face dataset [Linz99/CAESR-Bench-restricted](https://huggingface.co/datasets/Linz99/CAESR-Bench-restricted), access on request |
| Container images | built on your host from `docker/caesr-base/Dockerfile` |
| Agent CLIs | downloaded from their official releases by `cli_bundles build` |
| Model access | your own API key |

Materials are the task packages, the reference data used for scoring, simulator
assets, and the runtimes used inside the containers (Python, Blender, CUDA
libraries).

| Host requirement | |
|---|---|
| System | Linux on x86-64 |
| Container runtime | Docker Engine 26 or later with the NVIDIA Container Toolkit, **or** rootless Podman with NVIDIA CDI ([docs/PODMAN.md](docs/PODMAN.md)) |
| GPU | NVIDIA; two GPUs run every task. The reference model is the H100 80GB; results on other models may differ |
| CPU and memory | 16 CPUs and 32 GiB of memory (D1.3 and D1.5: 128 GiB) |
| Python | 3.12 |
| Disk | all tasks: 25 GiB download and 66 GiB of materials; one task: 0.5 to 11 GiB download |

The controller drives Docker, which is equivalent to root on the host. Run it
only on a machine you control. Agent and evaluation containers run without
privileges and without host mounts; the agent container reaches only its model
API, and evaluation containers have no network.

## Quick start

Every step is described in full in [docs/QUICKSTART.md](docs/QUICKSTART.md).

**1. Install the code**

```sh
git clone https://github.com/lzhangbj/CAESR-Bench.git
cd CAESR-Bench
python3.12 -m venv .venv && . .venv/bin/activate
pip install -c requirements/constraints-py312.txt -e .
```

**2. Build the images**

```sh
docker build --target caesr-base  -t caesr-base  docker/caesr-base
docker build --target caesr-proxy -t caesr-proxy docker/caesr-base
```

**3. Download the materials** into `$MAT` (`$DL` holds the downloaded packs and
may be deleted afterwards)

```sh
python3 scripts/caesr_materials.py fetch       --to "$DL" --tasks D1.1
python3 scripts/caesr_materials.py materialize --from "$DL" --to "$MAT" --tasks D1.1
python3 scripts/caesr_materials.py verify      --root "$MAT" --from "$DL" --tasks D1.1
```

Leave out `--tasks` to get all 55 public tasks. For the five restricted tasks
see [docs/MATERIALS.md](docs/MATERIALS.md#restricted-tasks).

**4. Run an agent** (development, then evaluation)

```sh
export CAESRBENCH_BACKEND=docker          # or: export CAESRBENCH_BACKEND=podman (docs/PODMAN.md)
# Optional zero-cost smoke check (no model or API key):
python -m caesrbench.agentpod.run --task D1.1 --agent stub --model stub-example \
    --materials "$MAT" --run-dir "$RUN-stub"

# Real agent run:
python -m caesrbench.agentpod.cli_bundles build --agent claude
python -m caesrbench.agentpod.run --task D1.1 --agent claude \
    --materials "$MAT" --api-key-env ANTHROPIC_API_KEY --run-dir "$RUN"
```

The score is written to `$RUN/score.json`.

| `--agent` | CLI | API key | Default model |
|---|---|---|---|
| `claude` | Claude Code 2.1.322 | `ANTHROPIC_API_KEY` | `claude-opus-5-5` |
| `codex` | Codex CLI 0.167.1 | `OPENAI_API_KEY` | `gpt-6.1-sol` |
| `gemini` | Gemini CLI 0.68.0 | `GEMINI_API_KEY` | `gemini-3.8-flash` |
| `opencode` | OpenCode 1.19.5 | by provider | none (`--model provider/model`) |
| `kimi` | Kimi Code CLI 2.6.2 | `KIMI_API_KEY` | `kimi-k3` |

Other models, other vendors' endpoints and how to add your own agent CLI are in
[docs/AGENTS.md](docs/AGENTS.md).

**5. Evaluate a submission again** (optional)

```sh
python -m caesrbench.agentpod.evaluate --task D1.1 \
    --submission "$RUN/submissions/<name>" --run-dir <new empty dir>
```

## Documentation

| | |
|---|---|
| [docs/QUICKSTART.md](docs/QUICKSTART.md) | setup, commands, environment variables, troubleshooting |
| [docs/PODMAN.md](docs/PODMAN.md) | running without root Docker (rootless Podman & Slurm nodes) |
| [docs/AGENTS.md](docs/AGENTS.md) | agent CLIs, models, API keys, adding an agent CLI |
| [docs/TASKS.md](docs/TASKS.md) | the 60 tasks and their GPU needs |
| [docs/MATERIALS.md](docs/MATERIALS.md) | datasets, download, sizes, restricted tasks |
| [NOTICE.md](NOTICE.md) | third-party data, models and software |

## Citation

If you find CAESR-Bench useful in your research, please cite:

```bibtex
@article{zhang2026caesrbench,
  title   = {{CAESR-Bench}: Benchmarking Coding Agents for Executable Scene Replication},
  author  = {Zhang, Lin and Liu, Zhuoming and Yu, Zhuoran and Fan, Yue and Wang, Xinyi and Li, Bangzheng and Cai, Zefan and Ren, Yixuan and Tang, Zhenggang and Li, Yin},
  journal = {arXiv preprint arXiv:2612.19738},
  year    = {2026},
  url     = {https://arxiv.org/abs/2612.19738}
}
```

## License

This repository is released under the [MIT License](LICENSE). Third-party components keep their own licences ([NOTICE.md](NOTICE.md)).
