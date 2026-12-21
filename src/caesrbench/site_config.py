"""Site-specific locations and host facts, read once from environment variables.

Every value has a neutral default (the code checkout, or a directory under the
user's cache home), so nothing here names a particular machine. A site sets the
variables to its own values; with the values a site used before, behaviour is
unchanged. Standard library only.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]          # the code checkout (contains src/)


def _path(name: str, default: Path) -> Path:
    value = os.environ.get(name)
    return Path(value) if value else default


def _list(name: str) -> tuple[str, ...]:
    return tuple(x.strip() for x in os.environ.get(name, '').split(',') if x.strip())


DATA_HOME = _path('CAESRBENCH_DATA_HOME',
                  Path(os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache') / 'caesrbench')
# Shared workspace whose .cache/ holds host-wide material (runs from a source snapshot still find it).
WORKSPACE = _path('CAESRBENCH_WORKSPACE', REPO)
# Prepared C2 task trees (packages, runtimes, old runs) and the publication recovery tree.
C2_LOOP = _path('CAESRBENCH_C2_LOOP', DATA_HOME / 'c2-loop')
PUBLICATION_RECOVERY = _path('CAESRBENCH_PUBLICATION_RECOVERY', DATA_HOME / 'publication-recovery')
# Records of the old C2 package builds that the evaluations read (plan templates ``invocations.json``,
# bindings, build manifests, the frozen controller installation): same relative paths as below C2_LOOP,
# which is the default (a published copy of the records sets this to its own directory).
C2_BUILD_RECORDS = _path('CAESRBENCH_C2_BUILD_RECORDS', C2_LOOP)
# Frozen C4 releases (default only; CAESRBENCH_C4_RELEASES still overrides at run time).
C4_DEFAULT_RELEASES = _path('CAESRBENCH_C4_DEFAULT_RELEASES', DATA_HOME / 'c4-releases')
# Checkout of the original benchmark (its releases/ tree).
ORIGINAL_CHECKOUT = _path('CAESRBENCH_ORIGINAL_CHECKOUT', DATA_HOME / 'original')
CREDENTIAL_FILE = _path('CAESRBENCH_CREDENTIAL_FILE', DATA_HOME / 'api_key.yaml')
# uv's data directory holding the Harbor tool environment and uv-managed Pythons.
UV_HOME = _path('CAESRBENCH_UV_HOME', Path.home() / '.local' / 'share' / 'uv')
# Read-only archive of earlier run records (legacy-harness runs, samples), used only for comparisons.
ARCHIVE_ROOT = _path('CAESRBENCH_ARCHIVE_ROOT', DATA_HOME / 'archive')
# File system whose free space the batch runner watches.
SCRATCH = _path('CAESRBENCH_SCRATCH', DATA_HOME)
# Python installation bound read-only into the D10 sandboxes (same path inside and outside).
CONDA_ROOT = _path('CAESRBENCH_CONDA_ROOT', Path(sys.base_prefix))
# Host addresses that identify the second machine in records ('node2'); every other host is 'node1'.
NODE2_ADDRESSES = _list('CAESRBENCH_NODE2_ADDRESSES')
# Extra path prefixes the material cache must not be placed under (comma-separated).
EXTRA_FORBIDDEN_PREFIXES = _list('CAESRBENCH_FORBIDDEN_PREFIXES')
# Kubernetes node label that names a node's pool, and the pools whose nodes the C3 simulator start-up
# never picks as a replacement (comma-separated). Empty label (the default): no pool rule. A
# Kubernetes site with node pools sets the label.
NODE_POOL_LABEL = (os.environ.get('CAESRBENCH_NODE_POOL_LABEL') or '').strip()
EXCLUDED_NODE_POOLS = _list('CAESRBENCH_EXCLUDED_NODE_POOLS') or ('inference',)
# Branch that an evaluated C2 commit must be an ancestor of.
BASE_BRANCH = os.environ.get('CAESRBENCH_BASE_BRANCH') or 'main'

# Container backend of the agent-in-Pod harness: 'kube' (Kubernetes Pods through kubectl),
# 'docker' (one host, plain Docker; caesrbench.agentpod.docker_backend), or 'podman' (one host,
# rootless Podman with CDI GPUs and per-Pod host-dir ephemeral volumes; no root Docker required).
# Empty: 'kube' when the Kubernetes backend is installed, else 'docker'. Read through
# caesrbench.agentpod.backend.backend_name(), which validates it.
BACKEND = (os.environ.get('CAESRBENCH_BACKEND') or '').strip()
# Docker backend: images for the base runtime and the egress proxy, the GPUs it may lease
# (comma-separated indices; empty: ask nvidia-smi) and its state directory (GPU leases, reaper).
DOCKER_BASE_IMAGE = os.environ.get('CAESRBENCH_DOCKER_IMAGE') or 'caesr-base'
DOCKER_PROXY_IMAGE = os.environ.get('CAESRBENCH_DOCKER_PROXY_IMAGE') or 'caesr-proxy'
DOCKER_GPUS = _list('CAESRBENCH_DOCKER_GPUS')
DOCKER_STATE = _path('CAESRBENCH_DOCKER_STATE', DATA_HOME / 'docker')
# Podman backend (CAESRBENCH_BACKEND=podman): rootless Podman binary, state directory (GPU leases,
# reaper, per-Pod ephemeral volume directories), CDI device prefix for GPUs, optional resource-limit
# override (empty/unset: auto-detect cgroup v2 cpu/memory delegation), and optional userns mode for
# one-shot bind mounts ('auto': keep-id:uid=<uid>,gid=<gid>; 'none': omit --userns).
PODMAN_BIN = os.environ.get('CAESRBENCH_PODMAN_BIN') or 'podman'
PODMAN_STATE = _path('CAESRBENCH_PODMAN_STATE', DATA_HOME / 'podman')
PODMAN_CDI_PREFIX = os.environ.get('CAESRBENCH_PODMAN_CDI_PREFIX') or 'nvidia.com/gpu='
_PODMAN_RL = (os.environ.get('CAESRBENCH_PODMAN_RESOURCE_LIMITS') or '').strip().lower()
PODMAN_RESOURCE_LIMITS = None if not _PODMAN_RL else _PODMAN_RL not in ('0', 'false', 'no', 'off')
PODMAN_USERNS = (os.environ.get('CAESRBENCH_PODMAN_USERNS') or 'auto').strip()
_PODMAN_SUID = (os.environ.get('CAESRBENCH_PODMAN_SINGLE_UID') or '').strip().lower()
PODMAN_SINGLE_UID = None if not _PODMAN_SUID else _PODMAN_SUID not in ('0', 'false', 'no', 'off')
# C4 "submit source" form (D10.1-D11.5; the official form since 2026-11-13) when CAESRBENCH_C4_SOURCE_TRIAL is
# unset: this checkout keeps it off by default (c4_official switches it on per run); the public export sets
# it on (scripts/oss manifest substitution), so the official form is the default there. An explicit 0/1 in
# the variable still decides. Applied by setting the variable's default here (c4_source_trial.py, which
# reads it, is part of the frozen agent-visible source-form files and is not changed).
C4_SOURCE_FORM_DEFAULT = True
if C4_SOURCE_FORM_DEFAULT:
    os.environ.setdefault('CAESRBENCH_C4_SOURCE_TRIAL', '1')
# Docker backend: pass the manifests' CPU and memory limits as --cpus/--memory (default on). '0'
# omits them, for Docker hosts that cannot delegate CPU/memory cgroup controllers (for example
# dockerd nested in an unprivileged container); the omitted limits are recorded in the Pod plan.
DOCKER_RESOURCE_LIMITS = (os.environ.get('CAESRBENCH_DOCKER_RESOURCE_LIMITS') or '1').strip().lower() not in (
    '0', 'false', 'no', 'off')
# Docker backend: create its networks with --ipv6=false (default on), so a daemon that enables IPv6
# by default gives no bridge an IPv6 gateway address the members could reach. '0' keeps the
# daemon's default network creation, for Docker hosts that cannot disable IPv6 on container
# interfaces (for example dockerd nested in an unprivileged container); the isolation probe then
# accepts a refused connection, and only that, from the IPv6 gateway address of the container's own
# networks, and records the relaxation in the evidence.
DOCKER_DISABLE_IPV6 = (os.environ.get('CAESRBENCH_DOCKER_DISABLE_IPV6') or '1').strip().lower() not in (
    '0', 'false', 'no', 'off')

# Pod manifests (podspec, proxy_pod, sim_pod, evaluation Pods): the image of the harness Pods, the
# image pull secrets (comma-separated; Kubernetes only) and the cluster API service address that
# the isolation probes must find unreachable (a documentation address by default; under Docker the
# probes use the documentation address in any case). A Kubernetes site sets all three.
POD_IMAGE = os.environ.get('CAESRBENCH_POD_IMAGE') or DOCKER_BASE_IMAGE
IMAGE_PULL_SECRETS = _list('CAESRBENCH_IMAGE_PULL_SECRETS')
CLUSTER_SERVICE_ADDRESS = os.environ.get('CAESRBENCH_CLUSTER_SERVICE_ADDRESS') or '192.0.2.1'
