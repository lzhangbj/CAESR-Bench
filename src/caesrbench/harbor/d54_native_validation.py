"""Original D5.4 output validator in the exact trusted support dependency closure.

Only numerical archive validation runs here. Callers must separately prove the
learner and support writers stopped; this helper cannot authorize a handoff.
"""
from contextlib import contextmanager
import hashlib
import importlib
import importlib.util
from pathlib import Path
import sys
import types
import zipfile

from .d54_native_policy import SOURCE_ROOT,SOURCE_PINS,verify_runtime
from .d54_native_support import _tree
from .schema import ContractError,FileIdentity

NAMESPACE='_caesrbench_d54_original_validation'


def verify_dependencies(directory):
    root=Path(directory)
    verify_runtime(root,'support')
    if sys.implementation.name!='cpython' or sys.version_info[:2]!=(3,12):
        raise ContractError('Original D5.4 support validation requires CPython3.12')
    expected=root/'numpy/__init__.py'
    spec=importlib.util.find_spec('numpy')
    if spec is None or spec.origin is None or Path(spec.origin).resolve()!=expected:
        raise ContractError('D5.4 validator NumPy must resolve from exact original support dependencies')
    for name,module in tuple(sys.modules.items()):
        if name=='numpy' or name.startswith('numpy.'):
            origin=getattr(module,'__file__',None)
            if origin is not None and not Path(origin).resolve().is_relative_to(root/'numpy'):
                raise ContractError('Foreign preloaded NumPy in original D5.4 validator')
    module=importlib.import_module('numpy')
    if module.__version__!='1.26.4' or Path(module.__file__).resolve()!=expected:
        raise ContractError('Original D5.4 NumPy1.26.4 required')
    return module


def verify_learner_dependencies(directory):
    root=Path(directory);verify_runtime(root,'learner')
    if sys.implementation.name!='cpython' or sys.version_info[:2]!=(3,12):
        raise ContractError('Original D54 learner validation requires CPython3.12')
    expected=root/'opt/python/lib/python3.12/site-packages/numpy/__init__.py'
    spec=importlib.util.find_spec('numpy')
    if spec is None or spec.origin is None or Path(spec.origin).resolve()!=expected:
        raise ContractError('D54 outer learner validator requires its exact original NumPy inventory')
    for name,module in tuple(sys.modules.items()):
        if name=='numpy' or name.startswith('numpy.'):
            origin=getattr(module,'__file__',None)
            if origin is not None and not Path(origin).resolve().is_relative_to(expected.parent):
                raise ContractError('Foreign NumPy in D54 outer learner validator')
    module=importlib.import_module('numpy')
    if module.__version__!='1.26.4' or Path(module.__file__).resolve()!=expected:
        raise ContractError('D54 original learner NumPy1.26.4 required')
    return module


@contextmanager
def original_validator(code):
    root=Path(code);files={SOURCE_ROOT.removeprefix('src/')+name:sha for name,sha in SOURCE_PINS}
    _tree(root,files)
    if any(n==NAMESPACE or n.startswith(NAMESPACE+'.') for n in sys.modules):
        raise ContractError('Original D5.4 validator namespace is already occupied')
    package=types.ModuleType(NAMESPACE);package.__path__=[];sys.modules[NAMESPACE]=package
    try:
        for name in ('validation','pilot'):
            path=root/SOURCE_ROOT.removeprefix('src/')/(name+'.py')
            spec=importlib.util.spec_from_file_location(NAMESPACE+'.'+name,path)
            module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module
            spec.loader.exec_module(module)
        yield sys.modules[NAMESPACE+'.pilot'].load_prediction
        _tree(root,files)
    finally:
        for name in tuple(sys.modules):
            if name==NAMESPACE or name.startswith(NAMESPACE+'.'):sys.modules.pop(name)


def validate_prediction(*,dependencies,code,prediction):
    verify_dependencies(dependencies)
    return _validate(code,prediction)


def validate_learner_prediction(*,rootfs,code,prediction):
    verify_learner_dependencies(rootfs)
    return _validate(code,prediction)


def _validate(code,prediction):
    path=Path(prediction)
    with original_validator(code) as load_prediction:
        try:arrays=load_prediction(path)
        except (OSError,ValueError,EOFError,zipfile.BadZipFile) as exc:
            return dict(schema='harbor-d54-original-prediction-validation-v1',status='invalid_submission',
                reason=str(exc),original_sources=dict(SOURCE_PINS),original_prediction_validated=False,
                writer_cleanup_verified=False,scientific_score=None)
        before=path.stat();sha=hashlib.sha256(path.read_bytes()).hexdigest()
        FileIdentity(path.name,sha).verify(path.parent)
        if path.stat()!=before:raise ContractError('Stopped D5.4 prediction changed during original validation')
        return dict(schema='harbor-d54-original-prediction-validation-v1',status='valid',
            prediction_sha256=sha,shapes={k:list(v.shape) for k,v in arrays.items()},
            original_sources=dict(SOURCE_PINS),original_prediction_validated=True,
            writer_cleanup_verified=False,scientific_score=None)
