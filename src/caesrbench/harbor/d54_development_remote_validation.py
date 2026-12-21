"""Original check_output inside the persistent, budgeted support process.

Only the exact original byte-pinned load_prediction runs. No candidate program,
controller-side numerical fallback, new deadline, or alternate validator exists.
"""
from contextlib import contextmanager
import hashlib
from pathlib import Path
import sys
import types

from .d54_development_facade import FacadeRequest
from .d54_development_remote import D54RemoteFacadeSession
from .d54_development_remote_projection import verify_static
from .d54_native_policy import SOURCE_ROOT,SOURCE_PINS
from .d54_native_validation import verify_dependencies
from .schema import ContractError,FileIdentity

NAMESPACE='_caesrbench_d54_remote_original_output_check'


@contextmanager
def _validator(session,inputs):
    verify_dependencies('/runtime/dependencies')
    root=session.root/'development/private/package'
    for name,sha in SOURCE_PINS:FileIdentity(SOURCE_ROOT+name,sha).verify(root)
    if any(n==NAMESPACE or n.startswith(NAMESPACE+'.') for n in sys.modules):
        raise ContractError('D54 original output-check namespace already occupied')
    package=types.ModuleType(NAMESPACE);package.__path__=[];sys.modules[NAMESPACE]=package
    try:
        # Compile exact original sources; no executable cache or package path
        # can substitute another validator. The original relative import binds
        # the first fixed module in this empty private namespace.
        for name in ('validation','pilot'):
            relative=SOURCE_ROOT+name+'.py';sha=dict(SOURCE_PINS)[name+'.py']
            path=root/relative;FileIdentity(relative,sha).verify(root);raw=path.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=sha:raise ContractError('D54 original output validator changed during read')
            module=types.ModuleType(NAMESPACE+'.'+name);module.__file__=str(path);module.__package__=NAMESPACE
            sys.modules[module.__name__]=module;exec(compile(raw,str(path),'exec'),module.__dict__)
        yield sys.modules[NAMESPACE+'.pilot'].load_prediction
        for name,sha in SOURCE_PINS:FileIdentity(SOURCE_ROOT+name,sha).verify(root)
    finally:
        for name in tuple(sys.modules):
            if name==NAMESPACE or name.startswith(NAMESPACE+'.'):sys.modules.pop(name)


def check_output(session,inputs):
    if type(session) is not D54RemoteFacadeSession:raise ContractError('Exact current D54 support facade required')
    verify_static(session,inputs);request=session.pending
    if (type(request) is not FacadeRequest or request is not session.facade._pending or request.kind!='check_output'
            or session.paused or session._case_projection is not None):
        raise ContractError('D54 check_output requires its same original suspended call')
    # The original PilotSession already resolved this path and applied its own
    # run-history rule. Repeat that boundary without restricting to prediction.
    path=Path(request.path);out=session.facade._session.out
    if (path.resolve()!=path or not path.is_relative_to(out)
            or not any(p.name.startswith('run_') for p in path.parents if p!=out)):
        raise ContractError('D54 original output check escaped its own run history')
    try:
        with _validator(session,inputs) as load_prediction:
            session.verify();load_prediction(path);session.verify()
    except ContractError:raise
    except ValueError as exc:
        # Match the existing original repairable tool-error path; do not rerun
        # dispatch or increment its tool/run counters after this suspension.
        session.verify();session.facade._pending=None;session.pending=None
        return dict(kind='tool_error',error_type='ValueError',error=str(exc),repairable=True)
    verify_static(session,inputs)
    value=session.facade.complete(request,{'valid':True});session.pending=None
    return dict(kind='tool_result',value=value)
