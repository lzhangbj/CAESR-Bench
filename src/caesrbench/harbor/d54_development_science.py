"""Original run_and_score stack with one task-owned split execution call point.

Runs only in the bound trusted support runtime. This importer is not an
allocation or feedback authority; the exact development worker owns its bridge,
nonce/PID and absolute session deadline. No ambient source/science fallback.
"""
import builtins
from contextlib import contextmanager
import hashlib
import importlib
import importlib.util
from pathlib import Path
import sys
import types
from .d54_native_policy import SOURCE_ROOT,SOURCE_PINS
from .d54_native_support import _tree
from .d54_native_validation import verify_dependencies
from .schema import ContractError,FileIdentity

NAMESPACE='_caesrbench_d54_original_development_science'
METRIC='caesrbench/tasks/c2_common/metric.py'
TAIL_METRIC='caesrbench/tasks/d4_common/tail_metrics.py'


def verify_scientific_dependencies(directory):
    numpy=verify_dependencies(directory);root=Path(directory);expected=root/'mujoco/__init__.py'
    spec=importlib.util.find_spec('mujoco')
    if spec is None or spec.origin is None or Path(spec.origin).resolve()!=expected:
        raise ContractError('D54 development scorer requires original support MuJoCo origin')
    for name,module in tuple(sys.modules.items()):
        if name=='mujoco' or name.startswith('mujoco.'):
            origin=getattr(module,'__file__',None)
            if origin is not None and not Path(origin).resolve().is_relative_to(root/'mujoco'):
                raise ContractError('Foreign preloaded D54 scorer MuJoCo')
    mujoco=importlib.import_module('mujoco')
    if mujoco.__version__!='3.3.7' or Path(mujoco.__file__).resolve()!=expected:
        raise ContractError('Original D54 MuJoCo3.3.7 required')
    return numpy


@contextmanager
def original_science(code,metric_sha256,tail_metric_sha256):
    root=Path(code);files={SOURCE_ROOT.removeprefix('src/')+name:sha for name,sha in SOURCE_PINS}
    files[METRIC]=metric_sha256;files[TAIL_METRIC]=tail_metric_sha256;_tree(root,files)
    if any(n==NAMESPACE or n.startswith(NAMESPACE+'.') for n in sys.modules):
        raise ContractError('D54 original scientific namespace is already occupied')
    modules={};package=types.ModuleType(NAMESPACE);package.__path__=[];sys.modules[NAMESPACE]=package
    original_import=builtins.__import__
    def imported(name,globals=None,locals=None,fromlist=(),level=0):
        if name=='caesrbench.tasks.c2_common.metric' and level==0 and fromlist:
            if tuple(fromlist)!=('summarize',):raise ContractError('Original D54 metric import changed')
            return modules['metric']
        if name=='caesrbench.tasks.d4_common.tail_metrics' and level==0 and tuple(fromlist)==('summarize',):
            return modules['tail_metric']
        if name=='caesrbench' or name.startswith('caesrbench.'):
            raise ContractError('Undeclared D54 original scientific dependency')
        return original_import(name,globals,locals,fromlist,level)
    try:
        for name in ('tail_metric','metric','validation','pilot','scoring'):
            relative=METRIC if name=='metric' else TAIL_METRIC if name=='tail_metric' else SOURCE_ROOT.removeprefix('src/')+name+'.py'
            FileIdentity(relative,files[relative]).verify(root);raw=(root/relative).read_bytes()
            if hashlib.sha256(raw).hexdigest()!=files[relative]:raise ContractError('D54 scientific source changed while reading')
            module=types.ModuleType(NAMESPACE+'.'+name);module.__package__=NAMESPACE;module.__file__=str(root/relative)
            module.__dict__['__builtins__']={**vars(builtins),'__import__':imported}
            sys.modules[module.__name__]=module;exec(compile(raw,str(root/relative),'exec'),module.__dict__)
            modules[name]=module
        yield modules
        _tree(root,files)
    finally:
        for name in tuple(sys.modules):
            if name==NAMESPACE or name.startswith(NAMESPACE+'.'):sys.modules.pop(name)


def invoke_original_scoring(pilot,*,root,model,solution,case,out,truth,atlas,config,bridge):
    """The original function suspends at run without unwinding/replaying it.

    The worker's bridge blocks on its authenticated split result and closes on
    cancellation/deadline. SurfaceScorer and reference validation remain live
    on this same original stack; no run counter, file write or tool dispatch is
    replayed. Callers must reject any feedback observed past the session end.
    """
    if type(pilot) is not types.ModuleType or pilot.__name__!=NAMESPACE+'.pilot':
        raise ContractError('Exact private original D54 pilot module required')
    original=pilot.run;used=False
    expected=(root,model,solution,case,out,None)
    def run(*args,**kwargs):
        nonlocal used
        if used or kwargs or args!=expected:raise ContractError('D54 original split run call point changed or repeated')
        used=True
        return bridge()
    pilot.run=run
    try:
        result=pilot.run_and_score(root,model,solution,case,out,truth,atlas,config)
        if not used:raise ContractError('D54 original scorer omitted its split run')
        return result
    finally:pilot.run=original
