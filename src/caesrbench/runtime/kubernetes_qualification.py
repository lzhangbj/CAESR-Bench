"""Cluster qualification probes (public release: not available).

The Docker release has no Kubernetes API. The names stay importable for the modules that refer to
them; calling any of them raises :class:`NotAvailable`.
"""
from caesrbench.runtime.kubernetes_backend import NotAvailable


class Api:
    def __init__(self, *args, **kwargs):
        raise NotAvailable('the Kubernetes API client')


def manifest(*args, **kwargs):
    raise NotAvailable('cluster qualification manifests')


def nested_manifest(*args, **kwargs):
    raise NotAvailable('cluster qualification manifests')


def admission_errors(*args, **kwargs):
    raise NotAvailable('cluster admission checks')
