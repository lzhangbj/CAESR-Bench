"""Explicit genuine D54 controller child imports from exact installed bytes."""
from pathlib import Path
import importlib.machinery
import sys
from .artifact_backend import controller_code_identity,_plain
from .schema import ContractError,digest


def worker_environment(factory, *, _verified=None):
    from .d54_development_backend import D54DevelopmentFactory
    if type(factory) is not D54DevelopmentFactory:raise ContractError('Exact D54 genuine factory required for child imports')
    if _verified is None:factory.verify()
    else:
        from .d54_development_verification import VerifiedJob
        if type(_verified) is not VerifiedJob:raise ContractError('Exact synchronous D54 verification required')
        _verified.check(factory=factory)
    identity=controller_code_identity();root=_plain(Path(__file__).parent.parent)
    if identity.get('root')!=str(root) or digest(identity)!=factory.code_sha:
        raise ContractError('D54 genuine child differs from the bound installed controller')
    return dict(PYTHONPATH=str(root.parent),PYTHONDONTWRITEBYTECODE='1')


def verify_loaded_modules(root):
    """Accept regular modules or exact single-root installed namespaces only."""
    root=_plain(root)
    for name,module in tuple(sys.modules.items()):
        if name!='caesrbench' and not name.startswith('caesrbench.'):
            continue
        origin=getattr(module,'__file__',None)
        if origin is not None:
            if not _plain(origin).is_relative_to(root):
                raise ContractError('D54 worker imported a foreign controller module')
            continue
        spec=getattr(module,'__spec__',None)
        expected=root.joinpath(*name.split('.')[1:])
        locations=list(getattr(module,'__path__',()))
        if (spec is None or spec.name!=name or spec.origin is not None
                or not isinstance(spec.loader,importlib.machinery.NamespaceLoader)
                or locations!=[str(expected)] or list(spec.submodule_search_locations or ())!=locations
                or not _plain(expected).is_dir() or (expected/'__init__.py').exists()):
            raise ContractError('D54 worker namespace differs from its exact installed directory')
