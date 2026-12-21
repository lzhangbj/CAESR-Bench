"""Kubernetes sandbox of the earlier harness (public release: not available).

The Docker release runs the agent-in-Pod harness (``caesrbench.agentpod`` with
``CAESRBENCH_BACKEND=docker``) and has no Kubernetes backend. This module keeps the names other
modules import at load time: the exception classes and the pure helper :func:`quantity` work as
before; everything that would create, inspect or talk to a Pod raises :class:`NotAvailable`.
"""
import re
from decimal import Decimal

from caesrbench import site_config
from caesrbench.runtime.scheduling import POD_QUEUE_SECONDS  # noqa: F401 - imported from here

IMAGE = site_config.POD_IMAGE


class BackendError(RuntimeError):
    pass


class BackendTransportError(BackendError):
    """A short control RPC failed; command execution may still be alive."""


class QueueTimeout(BackendError):
    """Only a pre-provisioning queue timeout may select the next queue."""


class NotAvailable(BackendError):
    def __init__(self, what='this operation'):
        super().__init__(f'{what}: not available in the Docker release of the benchmark (no Kubernetes '
                         f'backend); run the task through the agent-in-Pod harness with CAESRBENCH_BACKEND=docker')


class InvalidArtifact(ValueError):
    """Stopped agent output failed structural collection; sandbox remains clean."""


def quantity(value):
    """Compare equivalent Kubernetes resource units without float rounding."""
    match = re.fullmatch(r'(\d+(?:\.\d+)?)([KMGTPE]i|[numkKMGTPE])?', str(value))
    if not match:
        raise ValueError('unsupported resource quantity')
    suffix = match[2] or ''
    if suffix.endswith('i'):
        factor = Decimal(1024) ** ('KMGTPE'.index(suffix[0]) + 1)
    else:
        factor = Decimal(10) ** {'': 0, 'n': -9, 'u': -6, 'm': -3, 'k': 3, 'K': 3, 'M': 6, 'G': 9, 'T': 12,
                                 'P': 15, 'E': 18}[suffix]
    return Decimal(match[1]) * factor


def verify_spec(pod, expected):
    raise NotAvailable('Kubernetes admission checks')


class PodSchedulingGroup:
    def __init__(self, *args, **kwargs):
        raise NotAvailable('Kubernetes scheduling groups')


def share_scheduling_group(*units, sequential=False, before_allocate=None):
    raise NotAvailable('Kubernetes scheduling groups')


class KubernetesSandbox:
    """Placeholder of the Kubernetes sandbox; subclasses may be defined, not instantiated."""

    def __init__(self, *args, **kwargs):
        raise NotAvailable('the Kubernetes sandbox')

    async def execute(self, *args, **kwargs):
        raise NotAvailable('the Kubernetes sandbox')

    async def _exec(self, *args, **kwargs):
        raise NotAvailable('the Kubernetes sandbox')

    def _exec_argv(self, *args, **kwargs):
        raise NotAvailable('the Kubernetes sandbox')
