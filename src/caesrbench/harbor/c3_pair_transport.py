"""Paired C3 allocation of the earlier Kubernetes harness (public release: not available).

The Docker release runs C3 through the agent-in-Pod harness (``caesrbench.agentpod``); the paired
Kubernetes allocation of the earlier harness is not part of it. Several exported modules import names
from this module at load time (``harbor.c3_pair_run``, whose string constants the D8 offline replay
uses, ``c3_native_d81``, ``c3_native_d91``, ``c3_native_policy``), so the names stay importable;
constructing an allocation or calling a function raises :class:`NotAvailable`.
"""
from caesrbench.runtime.kubernetes_backend import NotAvailable

ROLES = ('development', 'development_simulator')


def verify_runtime_request(*args, **kwargs):
    raise NotAvailable('the paired C3 runtime check of the Kubernetes harness')


def pair_audit_directories(*args, **kwargs):
    raise NotAvailable('the paired C3 allocation of the Kubernetes harness')


def recover_pair(*args, **kwargs):
    raise NotAvailable('the paired C3 allocation of the Kubernetes harness')


def _variant_allocation_request(*args, **kwargs):
    raise NotAvailable('the paired C3 allocation of the Kubernetes harness')


class D71PairAllocation:
    """Placeholder; subclasses may be defined, not instantiated."""

    def __init__(self, *args, **kwargs):
        raise NotAvailable('the paired C3 allocation of the Kubernetes harness')


class D81PairAllocation(D71PairAllocation):
    pass


class D81ReplayAllocation(D71PairAllocation):
    pass


class D91PairAllocation(D71PairAllocation):
    pass


class D91PolicyAllocation(D71PairAllocation):
    pass


class VariantOnlineAllocation(D71PairAllocation):
    pass


class VariantDevelopmentAllocation(D71PairAllocation):
    pass


class VariantReplayAllocation(D71PairAllocation):
    pass


class VariantPolicyAllocation(D71PairAllocation):
    pass
