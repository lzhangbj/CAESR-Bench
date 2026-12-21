"""Original D54 PilotSession with explicit asynchronous scientific call points.

This source-bound primitive is not an allocation or model authorization gate.
Original file/package/memory semantics execute unchanged. Scientific functions
are never imported here: the exact native controller must authenticate and
fulfil each one-use request through its owned split runtime and original scorer.
No sys.path or process-global module/import replacement is used.
"""
from .d5_time_policy import EXECUTION_SECONDS
import builtins
from dataclasses import dataclass,asdict
import hashlib
import json
from pathlib import Path
import types
import uuid
import time

from .budgets import Deadline
from .d54_native_tools import FACADE_SOURCES,ORIGINAL_NAMES,validate_call
from .lifecycle import inventory
from .schema import ContractError,FileIdentity,canonical_bytes,digest


def _plain(path):
    # Keep the original path rule without importing unrelated controller/backend
    # implementations into the source-bound support-role facade payload.
    path=Path(path).absolute()
    if any(p.is_symlink() for p in (path,*path.parents)):
        raise ContractError('Symlink in trusted D54 facade path')
    return path


@dataclass(frozen=True)
class FacadeRequest:
    kind: str
    nonce: str
    context_sha256: str
    tool_sequence: int
    run_sequence: int
    case_id: str | None
    path: str
    development_deadline: float
    rollout_limit_seconds: int


class _Suspend(BaseException):
    def __init__(self,request):self.request=request


@dataclass(frozen=True)
class D54DevelopmentSnapshot:
    _json: str

    @property
    def data(self):return json.loads(self._json)
    @property
    def directory(self):return Path(self.data['directory'])
    @property
    def sha256(self):return digest(self.data)
    def verify(self,request):
        data=self.data
        if (type(request) is not FacadeRequest or data['request_nonce']!=request.nonce
                or data['request_sha256']!=digest(asdict(request))
                or data['context_sha256']!=request.context_sha256 or data['run_sequence']!=request.run_sequence
                or data['directory']!=str(Path(request.path)/'submission') or data['is_accepted_artifact'] is not False):
            raise ContractError('D54 development snapshot belongs to another original run')
        root=_plain(self.directory)
        if inventory(root,max_bytes=5*1024**3,max_entries=None)!=data['files']:
            raise ContractError('Frozen original development submission changed')
        for name,mode in data['modes'].items():
            info=(root/name).stat()
            if info.st_mode&0o777!=mode or info.st_mode&0o222 or info.st_nlink!=1:
                raise ContractError('D54 development snapshot mode/link changed')
        return data


def _original_modules(source_root,rollout,validation):
    root=_plain(source_root);modules={};original_import=builtins.__import__
    sources=dict(FACADE_SOURCES)
    names={
        'caesrbench.tasks.c2_common.submission':'src/caesrbench/tasks/c2_common/submission.py',
        'caesrbench.tasks.d5_common.package_io':'src/caesrbench/tasks/d5_common/package_io.py',
        'caesrbench.tasks.d5_4_towing.pilot_session':'src/caesrbench/tasks/d5_4_towing/pilot_session.py'}
    bridge=types.ModuleType('d54_owned_scientific_call_points')
    bridge.run_and_score=rollout;bridge.load_prediction=validation
    def imported(name,globals=None,locals=None,fromlist=(),level=0):
        if level==1 and name=='pilot' and globals and globals.get('__name__')=='caesrbench.tasks.d5_4_towing.pilot_session':
            if tuple(fromlist) not in (('run_and_score',),('load_prediction',)):
                raise ContractError('Original D54 scientific import call point changed')
            return bridge
        if name in names and level==0 and fromlist:return load(name)
        if level or name=='caesrbench' or name.startswith('caesrbench.'):
            raise ContractError('Undeclared original D54 facade dependency')
        return original_import(name,globals,locals,fromlist,level)
    def load(name):
        if name in modules:return modules[name]
        path=names[name];identity=FileIdentity(path,sources[path]);identity.verify(root)
        raw=(root/path).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=identity.sha256:raise ContractError('Original D54 facade changed while reading')
        module=types.ModuleType(name);module.__file__=str(root/path);module.__package__=name.rpartition('.')[0]
        module.__dict__['__builtins__']={**vars(builtins),'__import__':imported}
        exec(compile(raw,str(root/path),'exec'),module.__dict__);identity.verify(root)
        modules[name]=module;return module
    for name in names:load(name)
    return modules['caesrbench.tasks.d5_4_towing.pilot_session'],modules['caesrbench.tasks.d5_common.package_io'].freeze_component


class OriginalFacade:
    """One local trusted facade; candidate files are data and never imported.

    The owning controller serializes calls and applies the original absolute
    development deadline. A pending request closes every other tool until its
    exact result or failure is resolved. This class cannot establish a worker,
    stop/release, timing or scientific-result proof by itself.
    """
    def __init__(self,*,source_root,public_root,output,model,atlas,config,references,max_runs=None,clock=time.monotonic):
        source_root=_plain(source_root);public_root=_plain(public_root);output=_plain(output)
        if (not (public_root/'public').is_dir() or output.exists()
                or any(output.is_relative_to(p) or p.is_relative_to(output) for p in (source_root,public_root))):
            raise ContractError('Fresh facade output and independent original public/source roots required')
        if (type(references) is not dict or not references or any(type(k) is not str or not k.isidentifier() for k in references)
                or max_runs is not None and (type(max_runs) is not int or max_runs<1)):
            raise ContractError('Exact original development case mapping required')
        # Store the controller's path/JSON descriptors, never load host scientific
        # arrays or pass their object identities into candidate-visible tools.
        state=dict(model=model,atlas=atlas,config=config,references=references)
        self._state_json=canonical_bytes(state);state=json.loads(self._state_json)
        self._pending=None;self._snapshot=None;self._closed=False;self._nonce=uuid.uuid4().hex;self._deadline=None;self._clock=clock
        module,self._freeze_component=_original_modules(source_root,self._request_rollout,self._request_validation)
        self._session=module.PilotSession(public_root,output,state['model'],state['atlas'],state['config'],state['references'],max_runs)
        self._roots=(source_root,public_root,output)

    def bind_deadline(self,deadline):
        if type(deadline) is not Deadline or self._deadline is not None or not 0<deadline.remaining(now=self._clock())<=3600:
            raise ContractError('D54 facade binds one original development clock')
        self._deadline=deadline

    def _active(self):
        if self._deadline is None or self._closed:raise ContractError('D54 facade has no active owned session')
        if self._deadline.remaining(now=self._clock())<=0:raise TimeoutError('Original D54 development deadline expired')

    def _context(self):
        session=self._session
        state=dict(model=session.model,atlas=session.atlas,config=session.config,references=session.references)
        if canonical_bytes(state)!=self._state_json:raise ContractError('D54 original facade context changed')
        source,public,output=self._roots
        if session.root!=public or session.public!=public/'public' or session.out!=output or session.submission!=output/'submission':
            raise ContractError('D54 original facade namespace changed')
        for root in self._roots:_plain(root)
        return digest(dict(state=state,source=str(source),public=str(public),output=str(output),nonce=self._nonce,
            deadline=None if self._deadline is None else self._deadline.end))

    def _issue(self,kind,case,path):
        if self._pending is not None or self._closed:raise ContractError('D54 facade already suspended or closed')
        self._active()
        self._pending=FacadeRequest(kind,uuid.uuid4().hex,self._context(),self._session.tool_calls,self._session.runs,case,str(path),
            self._deadline.end,EXECUTION_SECONDS)
        # Original reference/scorer/runtime/public verification and submission
        # freeze precede the1200s run clock. They still consume this same3600s
        # session. Only the owned backend may issue min(remaining,1200) after its
        # static preparation; a facade suspension is never an activity start.
        raise _Suspend(self._pending)

    def _request_rollout(self,root,model,submission,case,destination,truth,atlas,config):
        s=self._session
        if (root!=s.root or model!=s.model or submission!=s.submission or atlas!=s.atlas or config!=s.config
                or case not in s.references or truth!=s.references[case] or destination!=s.out/f'run_{s.runs:03d}'):
            raise ContractError('Original D54 run_and_score call point differs')
        self._issue('run_development',case,destination)

    def _request_validation(self,path):self._issue('check_output',None,path)

    def dispatch(self,name,arguments):
        validate_call(name,arguments)
        if name not in ORIGINAL_NAMES:raise ContractError('Lifecycle/time controls belong to the exact D54 controller')
        if self._pending is not None or self._closed:raise ContractError('D54 facade suspended or closed')
        self._active();self._context()
        try:return self._session.dispatch(name,**arguments)
        except _Suspend as event:
            if event.request is not self._pending:raise ContractError('Foreign D54 facade suspension')
            return event.request

    def complete(self,request,result):
        self._active()
        if (type(request) is not FacadeRequest or request is not self._pending or self._closed
                or request.context_sha256!=self._context() or request.tool_sequence!=self._session.tool_calls
                or request.run_sequence!=self._session.runs):
            raise ContractError('D54 facade completion is stale, substituted or replayed')
        if type(result) is not dict:raise ContractError('Original D54 result Mapping required')
        if request.kind=='run_development':
            # Exact original PilotSession return expression; the owning backend
            # authenticates the original scientific report and stopped log first.
            log=(Path(request.path)/'learner.log').read_text(errors='replace')[-16384:]
            value=dict(status=result['execution']['status'],wall_s=result['execution']['wall_s'],score=result['score'],log=log)
        elif request.kind=='check_output':
            if result!={'valid':True}:raise ContractError('Original D54 output validation not confirmed')
            value=dict(valid=True,accepted=False,checked=['output schema','clock','finite values'],not_checked=['accuracy'])
        else:raise ContractError('Unknown original D54 call point')
        canonical_bytes(value);self._pending=None;self._snapshot=None;return value

    def snapshot(self,request):
        """Original freeze before activity; no acceptance/release is fabricated."""
        self._active()
        if (request is not self._pending or type(request) is not FacadeRequest or request.kind!='run_development'
                or request.context_sha256!=self._context() or self._snapshot is not None):
            raise ContractError('One snapshot of the current suspended original rollout required')
        root=_plain(request.path);root.mkdir(parents=True,exist_ok=False)
        # Preserve original pre-validation no-process evidence. The native role
        # owners must replace it with actual process proof before any success.
        (root/'execution.json').write_text(json.dumps(dict(status='preparing',cleanup=True,pid=None,
            cleanup_basis='no_owned_processes_before_validation')))
        (root/'service_cleanup.json').write_text(json.dumps(dict(pid=None,exited=True,reason='no_owned_processes_before_validation')))
        destination=root/'submission'
        try:receipt=self._freeze_component(self.submission,destination)
        except ValueError:
            # The original package check is repairable before any role starts.
            # Preserve the consumed run count and original no-process evidence;
            # never replay the failed dispatch to obtain a new snapshot.
            self._pending=None
            raise
        self._active()
        modes={}
        for name in receipt['files']:
            path=destination/name;path.chmod(0o444|(path.stat().st_mode&0o111));modes[name]=path.stat().st_mode&0o777
        value=dict(schema='harbor-d54-development-snapshot-v1',directory=str(destination),request_nonce=request.nonce,
            request_sha256=digest(asdict(request)),
            context_sha256=request.context_sha256,run_sequence=request.run_sequence,files=receipt['files'],modes=modes,
            bytes=receipt['bytes'],is_accepted_artifact=False,resource_release_confirmed=False)
        snapshot=D54DevelopmentSnapshot(canonical_bytes(value).decode());snapshot.verify(request);self._active()
        self._snapshot=snapshot;return snapshot

    def fail(self,request):
        if request is not self._pending or self._closed:raise ContractError('Unknown D54 facade failure')
        self._closed=True

    def cancel(self):
        """Cancellation closes the facade before owned workers are stopped."""
        self._closed=True

    def freeze(self):
        if self._pending is not None:raise ContractError('Cannot freeze before original rollout stops')
        self._session.frozen=True

    @property
    def submission(self):return self._session.submission
