# Rootless Podman (no root Docker required)

CAESR-Bench can run on Linux x86-64 hosts without root access or a native Docker
Engine daemon using **rootless Podman** (`CAESRBENCH_BACKEND=podman`), including
shared workstations and Slurm/HPC compute nodes.

## How it differs from the Docker backend

The 60 tasks, materials (`$MAT`), scoring logic and container images are
identical. Under `CAESRBENCH_BACKEND=podman`, the harness adapts only the
container plumbing:

| Area | Docker backend | Rootless Podman backend |
|---|---|---|
| Per-Pod volumes & `subPath` | Docker volumes + `volume-subpath=` (Docker ≥ 26) + `seed` container | Private per-Pod host directories under `$CAESRBENCH_PODMAN_STATE/volumes/` (works on Podman 4.9+ and 5.x; no `seed` container) |
| Read-only root filesystem | `--read-only` | `--read-only --read-only-tmpfs=false` (prevents Podman from shadowing `/tmp`) |
| GPUs | `--gpus "device=0,1"` | CDI `--device nvidia.com/gpu=0` (user-level `nvidia-ctk cdi generate`) |
| Isolated Pod networks | `--internal -o com.docker.network.bridge.inhibit_ipv4=true` | `--internal --disable-dns` (peers connect by Pod IP; avoids `aardvark-dns` / `systemd-run`) |
| Resource limits (`--cpus`/`--memory`) | Enforced by default | Auto-detected from cgroup v2 `cpu`/`memory` delegation; omitted and recorded as `soft_limits` when undelegated |

## 1. Host setup

### Option A: System Podman (4.9 or newer)

On workstations with Podman installed:

```sh
bash scripts/setup_rootless_podman.sh --scratch "$WORK/podman-env"
```

### Option B: Slurm / HPC node without root or system Podman (`podman-static`)

Unpack a static build from `github.com/mgoltzsche/podman-static` (5.8.x on
cgroup v1 nodes; latest on cgroup v2) into `$P` on **node-local scratch** (not
NFS/GPFS — Podman's overlay storage requires a local filesystem), then run:

```sh
export XDG_RUNTIME_DIR="$WORK/xdg-runtime"
mkdir -p "$XDG_RUNTIME_DIR"
bash scripts/setup_rootless_podman.sh --static-dir "$P" --scratch "$WORK/podman-env"
```

Pass `--no-firewall` on compute nodes without `iptables`/`nftables` access. If
the host has no `/etc/subuid` entry for your account, the script automatically
adds `ignore_chown_errors = "true"` to `storage.conf`.

### GPU setup (user-level CDI, no `sudo` needed)

Generate a CDI specification in your user config directory (the setup script
does this automatically when `nvidia-ctk` is on `PATH`):

```sh
mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/cdi"
nvidia-ctk cdi generate --output="${XDG_CONFIG_HOME:-$HOME/.config}/cdi/nvidia.yaml"
```

Verify that Podman sees the GPU inside a rootless container:

```sh
podman run --rm --device nvidia.com/gpu=0 ubuntu:22.04 nvidia-smi -L
```

## 2. Build the base images

```sh
podman build --target caesr-base  -t caesr-base  docker/caesr-base
podman build --target caesr-proxy -t caesr-proxy docker/caesr-base
```

## 3. Run and evaluate

```sh
export CAESRBENCH_BACKEND=podman
export CAESRBENCH_PODMAN_STATE="$WORK/podman-state"
export CAESRBENCH_DATA_HOME="$WORK/dh"
export TMPDIR="$WORK/tmp"
mkdir -p "$CAESRBENCH_PODMAN_STATE" "$CAESRBENCH_DATA_HOME" "$TMPDIR"

# Zero-cost smoke check (no API key):
python -m caesrbench.agentpod.run --task D1.1 --agent stub --model stub-example \
    --materials "$MAT" --run-dir "$WORK/runs/d1.1-stub"

# Real agent run:
python -m caesrbench.agentpod.cli_bundles build --agent claude
python -m caesrbench.agentpod.run --task D1.1 --agent claude \
    --materials "$MAT" --api-key-env ANTHROPIC_API_KEY --run-dir "$WORK/runs/d1.1-claude"
```

For manual cleanup or GPU lease inspection:

```sh
python -m caesrbench.agentpod.docker_backend --runtime podman reap
python -m caesrbench.agentpod.docker_backend --runtime podman leases
```

## 4. Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `CAESRBENCH_BACKEND` | `docker` | Set to `podman` to select rootless Podman |
| `CAESRBENCH_PODMAN_BIN` | `podman` | Path to the `podman` executable (e.g. `podman-static`) |
| `CAESRBENCH_PODMAN_STATE` | `$CAESRBENCH_DATA_HOME/podman` | GPU leases, reaper lock and per-Pod volume directories (`volumes/`) |
| `CAESRBENCH_PODMAN_CDI_PREFIX` | `nvidia.com/gpu=` | CDI device prefix for `--device <prefix><gpu_index>` |
| `CAESRBENCH_PODMAN_RESOURCE_LIMITS` | auto | `1` to enforce `--cpus`/`--memory`, `0` to omit; unset auto-detects cgroup v2 delegation |
| `CAESRBENCH_PODMAN_USERNS` | `auto` | User namespace mode for C4 one-shot containers (`auto` -> `keep-id:uid=U,gid=G`; `none` to omit on single-UID hosts) |
| `CAESRBENCH_PODMAN_SINGLE_UID` | auto | `1` maps container users to `0:0` inside the single-UID unprivileged user namespace (auto-enabled when `newuidmap` or `/etc/subuid` is unavailable) |

> **Single-UID wrapper lifecycle:** When `newuidmap` is absent, `setup_rootless_podman.sh` generates `<scratch>/podman-wrapper`, which maintains a single persistent user/mount namespace holder process (`$XDG_RUNTIME_DIR/single-uid-userns.pid`) so separate `podman` invocations share one rootless namespace. When tearing down a temporary test node, stop it with `kill $(cat "$XDG_RUNTIME_DIR/single-uid-userns.pid")` after all containers are removed.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `cannot create container ... cgroup` / `controller 'cpu' is not available` | Set `CAESRBENCH_PODMAN_RESOURCE_LIMITS=0` |
| `Error: setting up CDI devices: unresolvable CDI devices nvidia.com/gpu=0` | Run `nvidia-ctk cdi generate --output=$HOME/.config/cdi/nvidia.yaml` and ensure `cdi_spec_dirs` in `containers.conf` includes that directory |
| `overlayfs` errors on NFS / GPFS / Lustre | Put `graphroot`, `runroot`, `XDG_RUNTIME_DIR`, `TMPDIR` and `CAESRBENCH_PODMAN_STATE` on node-local disk |
| `Error: potentially insufficient UIDs or GIDs available in user namespace` | Ensure `[storage.options.overlay] ignore_chown_errors = "true"` is in `storage.conf` and set `CAESRBENCH_PODMAN_USERNS=none` |
| `failed to start rootless-netns slirp4netns: executable file not found` | Install `slirp4netns` (or `passt`/`pasta`) on the host, or use a `podman-static` bundle which ships its own networking helpers |
| Nested inside an unprivileged Kubernetes Pod (`open /proc/.../ns/mnt: permission denied`) | Run on a bare-metal host, VM, or Slurm compute node rather than inside an unprivileged container |
