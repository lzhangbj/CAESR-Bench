# Quick start

How to set up a host, run an agent on a task and evaluate a submission.

| Placeholder | Meaning |
|---|---|
| `$REPO` | the code checkout |
| `$DL` | download directory for the dataset packs |
| `$MAT` | the material tree (contains `tasks/` and `shared/`) |
| `$WORK` | a directory with free space for state, temporary files and run records |

## 1. Host preparation

> **No root Docker?** You can also run CAESR-Bench with **rootless Podman**
> (`CAESRBENCH_BACKEND=podman`, including on Slurm/HPC nodes). See
> [docs/PODMAN.md](PODMAN.md) for setup and replace `docker` with `podman` in
> step 3.

1. Install Docker Engine (26 or later) and the NVIDIA Container Toolkit from
   their vendors' package repositories.
2. Generate the CDI specification and check that Docker sees the GPUs:

   ```sh
   sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml
   docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi -L
   ```

   The last command must list your GPUs.
3. The user that runs the controller must be able to run `docker` (root, or a
   member of the `docker` group). This is root-equivalent access: use a
   machine you control.

## 2. Installation

```sh
git clone https://github.com/lzhangbj/CAESR-Bench.git "$REPO"
cd "$REPO"
python3.12 -m venv .venv && . .venv/bin/activate
pip install -c requirements/constraints-py312.txt -e .
```

To run the unit tests (no Docker, GPU or materials needed), install with
`-e '.[test]'` and run `python -m pytest src/tests tests -q`.

## 3. Images

```sh
docker build --target caesr-base  -t caesr-base  docker/caesr-base
docker build --target caesr-proxy -t caesr-proxy docker/caesr-base
```

`CAESRBENCH_DOCKER_IMAGE` and `CAESRBENCH_DOCKER_PROXY_IMAGE` select other image
names.

## 4. Materials

```sh
python3 scripts/caesr_materials.py fetch       --to "$DL" --tasks D1.1
python3 scripts/caesr_materials.py materialize --from "$DL" --to "$MAT" --tasks D1.1
python3 scripts/caesr_materials.py verify      --root "$MAT" --from "$DL" --tasks D1.1
```

Leave out `--tasks` for all 55 public tasks. Sizes and the five restricted
tasks (D1.3, D1.4, D2.3, D2.4, D2.5) are covered in [MATERIALS.md](MATERIALS.md).

## 5. Run an agent

To verify the whole container, materials and evaluation pipeline without a model
or API key, run the built-in model-free stub agent first:

```sh
export CAESRBENCH_BACKEND=docker    # or: podman (docs/PODMAN.md)
python -m caesrbench.agentpod.run --task D1.1 --agent stub --model stub-example \
    --materials "$MAT" --run-dir "$WORK/runs/d1.1-stub"
```

Then run a real agent CLI:

```sh
export CAESRBENCH_BACKEND=docker
python -m caesrbench.agentpod.cli_bundles build --agent claude     # once per agent CLI
python -m caesrbench.agentpod.run --task D1.1 --agent claude \
    --materials "$MAT" --api-key-env ANTHROPIC_API_KEY --run-dir "$WORK/runs/d1.1-claude"
```

The run starts the egress proxy and the agent container, lets the agent work
until the deadline or until it finishes, removes the containers, and evaluates
the last accepted submission.

| `--agent` | CLI | API key | Default model |
|---|---|---|---|
| `claude` | Claude Code 2.1.322 | `ANTHROPIC_API_KEY` | `claude-opus-5-5` |
| `codex` | Codex CLI 0.167.1 | `OPENAI_API_KEY` | `gpt-6.1-sol` |
| `gemini` | Gemini CLI 0.68.0 | `GEMINI_API_KEY` | `gemini-3.8-flash` |
| `opencode` | OpenCode 1.19.5 | by provider | none (`--model provider/model`) |
| `kimi` | Kimi Code CLI 2.6.2 | `KIMI_API_KEY` | `kimi-k3` |

Models, reasoning effort, API key options and other vendors' endpoints are in
[AGENTS.md](AGENTS.md).

| Option | Meaning |
|---|---|
| `--task` | task id, e.g. `D1.1` |
| `--agent` | agent CLI (table above) |
| `--model` | model id; default: the agent's default model |
| `--effort` | reasoning effort; default `high` |
| `--api-key-env`, `--api-key-file`, `--credential-file` | where the API key is read from |
| `--materials` | the material tree `$MAT` |
| `--budget SECONDS` | development time; default 3600. Another value is recorded as an override |
| `--no-evaluate` | skip the evaluation after the session |
| `--run-dir` | a new directory for all records of this run |

The run directory holds:

| Path | Content |
|---|---|
| `score.json` | the score, token usage and cost |
| `trajectory.json` | the agent's session in a unified format |
| `submissions/` | every submission with its verdict |
| `eval/` | the evaluation records |

Inside the container the agent has four commands:

| Command | Effect |
|---|---|
| `caesrbench-submit` | hands in `/work/submission`; the answer is ACCEPTED or REJECTED and the session continues |
| `caesrbench-finish` | ends the session early |
| `caesrbench-time` | prints the deadline and the time remaining |
| `caesrbench-check` | checks that the submission's Python files compile, without submitting |

The agent is reminded once, 10 minutes before the deadline. If no submission was
accepted when the session ends, the content of `/work/submission` is submitted.

For C3 tasks on a two-GPU host, set `CAESRBENCH_C3_POLICY_CONCURRENCY=1` before
the run.

## 6. Evaluate a submission

`run` already evaluates the final submission. To evaluate a submission
separately:

```sh
python -m caesrbench.agentpod.evaluate --task D1.1 \
    --submission "$WORK/runs/d1.1-claude/submissions/<name>" --run-dir <new empty dir>
```

`evaluate` has no `--materials` option: set the task's variables from
[section 7](#7-environment-variables) first. For D7 tasks, `--submission` is the
run directory of the development run.

| Option | Meaning |
|---|---|
| `--cases a,b` | evaluate only the named cases |
| `--first N` | evaluate the first N cases (C2 only) |

The result is printed and written to `<run-dir>/evaluation_result.json`. The
exit code is 0 when the evaluation succeeded and every container, volume and
network it created was removed.

| Field | Meaning |
|---|---|
| `score` | the official task score |
| `evaluation_score` | the evaluation's raw score, before official rescaling (C2, C3, D1.2, D1.4, D2.5 only) |
| `official_scoring` | how the official score was computed from it |
| `official_score_error` | present when the official score could not be computed; `score` is then `null` |

For C2, an official total exists only when every case was evaluated.

## 7. Environment variables

### Common

All have defaults; set them to keep state and temporary files under `$WORK`.

| Variable | Example | Purpose |
|---|---|---|
| `CAESRBENCH_BACKEND` | `docker` | selects the container backend (`docker` or `podman`; see [PODMAN.md](PODMAN.md)) |
| `CAESRBENCH_DOCKER_GPUS` | `0,1` | GPUs the backend may use, in order of preference; default: all |
| `CAESRBENCH_DATA_HOME` | `$WORK/dh` | caches and the credential file; default `~/.cache/caesrbench` |
| `CAESRBENCH_DOCKER_STATE` | `$WORK/state` | GPU lease files |
| `TMPDIR` | `$WORK/tmp` | temporary files |

Optional switches:

| Variable | Default | Meaning |
|---|---|---|
| `CAESRBENCH_DOCKER_BIN` | `docker` | path of the Docker CLI |
| `CAESRBENCH_DOCKER_RESOURCE_LIMITS` | `1` | `0` omits `--cpus` and `--memory` |
| `CAESRBENCH_DOCKER_DISABLE_IPV6` | `1` | `0` keeps IPv6 on container networks |
| `CAESRBENCH_DOCKER_HARD_STORAGE` | unset | `1` limits the container root file system (overlay2 on XFS with `pquota`) |
| `CAESRBENCH_DOCKER_EGRESS_NETWORK` | `caesr-egress` | name of the proxy's outbound network |

### Per category

`run --materials "$MAT"` sets these for you. For `evaluate`, set them by hand.
`<T>` stands for `$MAT/tasks/<task>`; set a variable only when its directory
exists.

| Category | Variable | Value |
|---|---|---|
| C1 (D1–D3) | `CAESRBENCH_AGENTPOD_C1_CACHE` | `<T>/tree` |
| | `CAESRBENCH_PUBLICATION_RECOVERY` | `<T>/tree-rec` |
| | `CAESRBENCH_AGENTPOD_CUDA_SEED` | `$MAT/shared/cuda-seed/blender-4.5.3` |
| | `CAESRBENCH_WORKSPACE` | an empty directory, e.g. `$WORK/dh/workspace-unused` |
| C2 (D4–D6) | `CAESRBENCH_C2_BUILD_RECORDS` | `<T>/build-records` |
| | `CAESRBENCH_C2_LOOP` | `<T>/tree-loop` |
| | `CAESRBENCH_WORKSPACE` | `<T>/tree-ws` |
| | `CAESRBENCH_PUBLICATION_RECOVERY` | `<T>/tree-rec` |
| | `CAESRBENCH_ORIGINAL_CHECKOUT` | `<T>/tree-orig` |
| C3 (D7–D9) | `CAESRBENCH_PUBLICATION_RECOVERY` | `<T>/tree-rec` |
| C4 (D10–D12) | `CAESRBENCH_WORKSPACE` | `<T>/tree-ws` |
| | `CAESRBENCH_C4_RELEASES` | `<T>/tree-c4` (D11, D12) |
| | `CAESRBENCH_C4_ASSETS` | `$MAT/shared/runtime-assets` |

The same list is in each task's `<T>/repack-record.json` under `harness_env`.

Concurrency:

| Variable | Default | Meaning |
|---|---|---|
| `CAESRBENCH_C2_PARALLEL_CASES` | 4 (D6.5: 3) | C2 cases evaluated at once |
| `CAESRBENCH_C3_POLICY_CONCURRENCY` | 3 | D9 cases evaluated at once. Each case uses two GPUs: set `1` on a two-GPU host |

Example for evaluating a D1.1 submission:

```sh
export CAESRBENCH_BACKEND=docker
export CAESRBENCH_DOCKER_GPUS=0,1
export CAESRBENCH_DATA_HOME=$WORK/dh
export CAESRBENCH_DOCKER_STATE=$WORK/state
export TMPDIR=$WORK/tmp
export CAESRBENCH_AGENTPOD_C1_CACHE=$MAT/tasks/D1.1/tree
export CAESRBENCH_AGENTPOD_CUDA_SEED=$MAT/shared/cuda-seed/blender-4.5.3
export CAESRBENCH_WORKSPACE=$WORK/dh/workspace-unused
mkdir -p "$WORK/dh/workspace-unused" "$WORK/state" "$WORK/tmp"
```

## 8. Clean-up

After a run every container and volume is removed. One Docker network remains
for reuse, `caesr-egress`; remove it with `docker network rm caesr-egress` when
no run is active.

If the controller is killed, a background reaper stops its containers at their
deadline and removes them an hour later. It can also be run by hand:

```sh
python -m caesrbench.agentpod.docker_backend reap      # one pass
python -m caesrbench.agentpod.docker_backend leases    # show GPU leases
```

## Evaluation time

Approximate time to evaluate one submission on two H100 80GB GPUs. Development
adds up to one hour per run.

| Family | Time | Family | Time |
|---|---|---|---|
| D1 | 3–17 min | D7 | seconds |
| D2 | 1–6 min | D8 | 0.5–6 min |
| D3 | 4–18 min | D9 | 7–14 min |
| D4 | 14–55 min | D10 | about 1 min |
| D5 | 6–35 min | D11 | 1–2 min |
| D6 | 13–60 min | D12 | 40–55 min |

Run one GPU evaluation at a time on a two-GPU host; evaluations running side by
side wait for each other's GPUs.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `the Docker backend needs the docker command, which was not found` | install Docker Engine (section 1) or set `CAESRBENCH_DOCKER_BIN` |
| Containers fail to start with cgroup errors for `--cpus` or `--memory` | `CAESRBENCH_DOCKER_RESOURCE_LIMITS=0` (limits are then not enforced) |
| Networks cannot be created with `--ipv6=false`, or the isolation probe fails on an IPv6 gateway address | `CAESRBENCH_DOCKER_DISABLE_IPV6=0` |
| `open /proc/<pid>/ns/mnt: permission denied` when a container starts | the Docker daemon runs inside an unprivileged container; run Docker directly on the host |
| `GPU <index> failed the simulator pre-flight render` (C3) | leave that GPU out with `CAESRBENCH_DOCKER_GPUS` |
| `Warning: GPU(s) ... are not the qualified model` | the GPU is not an H100 80GB; the run continues and results may differ |
| `ModuleNotFoundError: No module named 'numpy'` | install the package (section 2) |
