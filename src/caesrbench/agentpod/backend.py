"""Backend selection for the agent-in-Pod harness.

``get_backend()`` returns the object callers use where they construct ``Kube()`` today: a
:class:`caesrbench.agentpod.kube.Kube` (``CAESRBENCH_BACKEND=kube``) or a
:class:`caesrbench.agentpod.docker_backend.DockerBackend` (``CAESRBENCH_BACKEND=docker`` or
``CAESRBENCH_BACKEND=podman``). All have the same method surface. Unset: ``kube`` when the
Kubernetes backend module is installed, otherwise ``docker`` (the public release ships without it
and refuses ``kube``). Unknown values raise.

The Kubernetes-only parts of the Pod manifests (queue label, priority class, node-pool affinity,
image pull secrets) are added by :func:`apply_placement` / checked by :func:`placement_errors`
only when a cluster scheduler is behind the backend.
"""
from __future__ import annotations

import importlib.util
import os

BACKENDS = ('docker', 'podman', 'kube')
CONTAINER_BACKENDS = ('docker', 'podman')
ENV = 'CAESRBENCH_BACKEND'
KUBE_MODULE = 'caesrbench.agentpod.kube'


def kube_available() -> bool:
    """True when the Kubernetes backend (and its queue/pool modules) is part of this installation."""
    try:
        return importlib.util.find_spec(KUBE_MODULE) is not None
    except (ImportError, ValueError):
        return False


def backend_name(value: str | None = None) -> str:
    """``value`` if given, else ``$CAESRBENCH_BACKEND`` (read now, so tests may set it), else
    ``site_config.BACKEND``, else ``kube`` when installed and ``docker`` otherwise. ``kube``
    without the Kubernetes backend raises. Never a silent fallback."""
    if value is None:
        value = os.environ.get(ENV)
    if not value:
        from caesrbench import site_config
        value = site_config.BACKEND
    if not value:
        value = 'kube' if kube_available() else 'docker'
    name = str(value).strip().lower()
    if name not in BACKENDS:
        raise ValueError(f'{ENV} must be one of {BACKENDS}, got {value!r}')
    if name == 'kube' and not kube_available():
        raise ValueError(f'{ENV}=kube: the Kubernetes backend is not available in this release; '
                         f'use {ENV}=docker (plain Docker) or {ENV}=podman (rootless Podman)')
    return name


def is_container_backend(value: str | None = None) -> bool:
    """True when the selected backend runs single-host containers (``docker`` or ``podman``)."""
    return backend_name(value) in CONTAINER_BACKENDS


def get_backend(name: str | None = None, **kwargs):
    """A new backend object; ``kwargs`` go to its constructor."""
    selected = backend_name(name)
    if selected in CONTAINER_BACKENDS:
        from caesrbench.agentpod.docker_backend import DockerBackend
        kwargs.setdefault('runtime', selected)
        return DockerBackend(**kwargs)
    from caesrbench.agentpod.kube import Kube
    return Kube(**kwargs)


def scheduler_present(kube=None) -> bool:
    """True when Pods go through a cluster scheduler. A backend object answers with its
    ``has_scheduler`` attribute (``Kube``: True, ``DockerBackend``: False); an object without it (a
    test fake) and ``kube=None`` follow the selected backend."""
    flag = getattr(kube, 'has_scheduler', None) if kube is not None else None
    if flag is not None:
        return bool(flag)
    return backend_name() == 'kube'


def apply_placement(pod: dict, queue: str) -> dict:
    """With a cluster scheduler: the queue label, priority class and node-pool rule of ``queue``
    (``pool.apply_queue``, in place). Without one (Docker): ``pod`` unchanged. Returns ``pod``."""
    if not scheduler_present():
        return pod
    from caesrbench.agentpod.pool import apply_queue
    return apply_queue(pod, queue)


def placement_errors(pod: dict, *, scheduling: bool = True) -> list[str]:
    """Spec check of the Kubernetes-only placement fields (prefixed ``scheduling:`` /
    ``affinity:``); empty without a cluster scheduler, where the Docker plan check applies."""
    if not scheduler_present():
        return []
    from caesrbench.agentpod.pool import affinity_errors
    errs = []
    if scheduling:
        from caesrbench.runtime.scheduling import scheduling_errors
        errs += [f'scheduling: {e}' for e in scheduling_errors(pod)]
    return errs + [f'affinity: {e}' for e in affinity_errors(pod)]


def placement_spec_fields(image_pull_secrets=None) -> dict:
    """Kubernetes-only spec fields at their place in the manifests: an empty required node-affinity
    term (``apply_placement`` puts the node-pool rule into it, node exclusions are appended) and the
    image pull secrets (default ``site_config.IMAGE_PULL_SECRETS``). Empty without a scheduler."""
    if not scheduler_present():
        return {}
    if image_pull_secrets is None:
        from caesrbench import site_config
        image_pull_secrets = site_config.IMAGE_PULL_SECRETS
    return {'affinity': {'nodeAffinity': {'requiredDuringSchedulingIgnoredDuringExecution': {
                'nodeSelectorTerms': [{'matchExpressions': []}]}}},
            'imagePullSecrets': [{'name': s} for s in image_pull_secrets]}


def cluster_service_address() -> str:
    """Address of the cluster API service that isolation probes must find unreachable
    (``site_config.CLUSTER_SERVICE_ADDRESS``)."""
    from caesrbench import site_config
    return site_config.CLUSTER_SERVICE_ADDRESS


SAME_HOST = 'same host (no scheduler)'


def retry_placement(node, kube=None) -> dict:
    """How a retry after a failed start is placed, for its record: with a cluster scheduler the
    failed attempt's node is excluded (``{'excluded_node': node}``); on one host (Docker) nothing
    can be excluded and the retry runs on the same host (``excluded_node`` None, ``retry_on``)."""
    if scheduler_present(kube):
        return {'excluded_node': node}
    return {'excluded_node': None, 'retry_on': SAME_HOST}


def client_binary() -> str:
    """The command-line client the selected backend drives (preflight checks): ``kubectl``,
    the Docker CLI (``$CAESRBENCH_DOCKER_BIN``, default ``docker``), or the Podman CLI
    (``$CAESRBENCH_PODMAN_BIN``, default ``podman``)."""
    selected = backend_name()
    if selected == 'docker':
        return os.environ.get('CAESRBENCH_DOCKER_BIN') or 'docker'
    if selected == 'podman':
        return os.environ.get('CAESRBENCH_PODMAN_BIN') or 'podman'
    return 'kubectl'


def probe_script(text: str, kube=None) -> str:
    """A network-probe script (or JSON configuration) for the backend: unchanged with a cluster
    scheduler; under Docker the cluster service address (the address the script labels
    ``kubernetes``) and its label are replaced by the documentation address
    (``docker_backend.NEUTRAL_PROBE_ADDRESS``), so the probe records the same fields with a
    target that exists on any host. The host-gateway checks are added by the caller
    (``DockerBackend.neutral_probe_targets`` / ``probe_isolation``)."""
    if scheduler_present(kube):
        return text
    import re
    from caesrbench.agentpod.docker_backend import NEUTRAL_PROBE_ADDRESS as n, NEUTRAL_PROBE_LABEL as lab
    for ip in sorted(set(re.findall(r'kubernetes[ _](\d{1,3}(?:\.\d{1,3}){3})', text))):
        text = (text.replace(f'kubernetes {ip}', f'{lab} {n}').replace(f'kubernetes_{ip}_', f'{lab}_{n}_')
                .replace(f"'{ip}'", f"'{n}'").replace(f'"{ip}"', f'"{n}"'))
    return text


def backend_evidence(kube=None) -> dict:
    """Run evidence of the backend: its name, whether a scheduler is behind it and, under Docker or
    Podman, the start-up GPU model check (replaces the GPU node selector; warns, never fails)."""
    if kube is None or getattr(kube, 'has_scheduler', None) is None:
        bname = backend_name()
    elif kube.has_scheduler:
        bname = 'kube'
    else:
        bname = getattr(kube, 'runtime', None) or 'docker'
    rec = {'backend': bname, 'scheduler': scheduler_present(kube)}
    check = getattr(kube, 'gpu_model_check', None)
    if check is not None:
        try:
            rec['gpu_check'] = check()
        except Exception as e:  # noqa: BLE001 - evidence only
            rec['gpu_check'] = {'ok': False, 'warning': f'gpu check failed: {e}'[:300]}
    return rec


def expected_agent_uid(kube=None) -> int:
    """In-container UID expected for unprivileged agent/target containers: ``0`` under single-UID
    rootless Podman (where container UID 0 maps 1:1 to the unprivileged host user with all
    capabilities dropped), otherwise :data:`podspec.AGENT_UID` (1000)."""
    from caesrbench.agentpod import podspec
    if kube is not None and getattr(kube, 'runtime', None) == 'podman' and getattr(kube, 'single_uid', False):
        return 0
    return podspec.AGENT_UID
