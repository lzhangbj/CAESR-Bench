"""Versioned D54 public guest interface for existing generic harnesses."""
from .d5_time_policy import EXECUTION_SECONDS
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
from .schema import ContractError,canonical_bytes,digest
from .tool_errors import RecoverableToolError, record_failure, tool_call
from .development_run import DevelopmentController,TOOLS
from .d54_development_controller import D54DevelopmentController
from .d54_native_tools import validate_call
from .d54_development_remote_inputs import CASES

CONTRACT='harbor-d54-isolated-public-shell-v2'
ACTIONS=('run_demo','run_development','check_submission','public_check','check_output','inspect_task')


def _progress_root(controller):
    root=controller.root
    if root.resolve()!=root or any(p.is_symlink() for p in (root,*root.parents)):
        raise ContractError('D54 progress needs its original unlinked controller root')
    original=getattr(controller,'_progress_root_identity',None)
    try:
        if original is None:root.mkdir(parents=True,exist_ok=True)
        info=root.lstat()
    except OSError as exc:
        raise ContractError('D54 trusted progress root cannot be verified') from exc
    identity=(info.st_dev,info.st_ino)
    if not stat.S_ISDIR(info.st_mode) or (original is not None and original!=identity):
        raise ContractError('D54 trusted progress root was replaced')
    controller._progress_root_identity=identity
    return root


def _tool_progress(controller,name,stage,started):
    """Auxiliary I/O cannot change tool outcomes; root integrity still can."""
    if type(name) is not str or name not in ('exec','read_image','get_time','submit'):name='unknown'
    root=_progress_root(controller)
    if stage=='guard_started':controller._tool_sequence=getattr(controller,'_tool_sequence',0)+1
    target=root/'tool-progress.json';temporary=None
    try:
        if target.exists() or target.is_symlink():
            info=target.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                raise ContractError('D54 progress receipt is linked or special')
        now=controller.clock()
        raw=canonical_bytes(dict(schema='harbor-d54-tool-progress-v1',sequence=controller._tool_sequence,
            tool=name,stage=stage,started_monotonic=started,observed_monotonic=now,elapsed_seconds=max(0.,now-started)))
        if len(raw)>2048:raise ContractError('D54 progress receipt exceeds protection')
        with tempfile.NamedTemporaryFile(dir=root,prefix='.tool-progress-',delete=False) as output:
            temporary=Path(output.name);output.write(raw+b'\n')
        os.replace(temporary,target)
    except OSError:
        pass
    finally:
        if temporary is not None:
            try:temporary.unlink(missing_ok=True)
            except OSError:pass
        _progress_root(controller)


def identity():
    from .d54_shell_guest import WORK_BYTES,SUBMISSION_BYTES,MEMORY_BYTES,OUTPUT_BYTES,CPU_CORES,RESPONSE_BYTES
    return dict(schema=CONTRACT,tools_sha256=digest(TOOLS),virtual_command='d54-public',actions=list(ACTIONS),
        hosted_tools_sha256=digest(hosted_tools()),hosted_image_formats=['image/png'],
        public_cases=list(CASES),submission_bytes=SUBMISSION_BYTES,development_work_bytes=WORK_BYTES,
        guest_cpu_affinity=CPU_CORES,guest_process_as_bytes=MEMORY_BYTES,sampled_guest_tree_rss_bytes=MEMORY_BYTES,
        hard_aggregate_guest_memory=False,outer_support_cpu=15,outer_support_memory_bytes=30*1024**3,
        guest_network='none',guest_host_uds='none',guest_gpu_devices=[],command_output_bytes=OUTPUT_BYTES,command_response_stream_json_bytes=RESPONSE_BYTES,
        command_output_policy='guest_work_logs_with_bounded_excerpt',
        rollout_seconds=EXECUTION_SECONDS,development_seconds=3600,commands_serial=True,shell_wrapping_virtual_command=False,
        guest_source_sha256=hashlib.sha256(Path(__file__).with_name('d54_shell_guest.py').read_bytes()).hexdigest())


def virtual_call(argv):
    """Only literal argv is privileged. Shell strings are never parsed here."""
    if not argv or argv[0]!='d54-public':return None
    if len(argv)!=3 or argv[1] not in ACTIONS or type(argv[2]) is not str or len(argv[2].encode())>32768:
        raise RecoverableToolError('invalid_arguments')
    try:
        def pairs(rows):
            value={}
            for k,v in rows:
                if k in value:raise ValueError('duplicate key')
                value[k]=v
            return value
        arguments=json.loads(argv[2],object_pairs_hook=pairs)
        if canonical_bytes(arguments).decode()!=argv[2]:raise ValueError('noncanonical')
        validate_call(argv[1],arguments)
    except (ValueError,TypeError) as exc:raise RecoverableToolError('invalid_arguments') from exc
    case=arguments.get('demo_id',arguments.get('case'))
    if argv[1] in ('run_demo','run_development') and case not in CASES:
        raise RecoverableToolError('invalid_arguments')
    if argv[1]=='check_output':
        import re
        if re.fullmatch(r'run_[0-9]{3}/work/prediction\.npz',arguments['path']) is None:
            raise RecoverableToolError('invalid_arguments')
    return argv[1],arguments


@dataclass(frozen=True)
class D54ShellInstruction:
    text:str
    _bytes:bytes
    @property
    def identity(self):return json.loads(self._bytes)
    @property
    def sha256(self):return hashlib.sha256(self._bytes).hexdigest()
    def verify(self,public):
        current=build_instruction(public,**self.identity.get('diagnostic',{}))
        if self.text!=current.text or self._bytes!=current._bytes:raise ContractError('D54 shell instruction changed')



def _diagnostic_seed(value):
    """Small pinned public text, included only in the approved diagnostic prompt."""
    from .artifact_backend import _plain
    from .schema import FileIdentity
    if (type(value) is not dict or set(value)!={'path','sha256'}
            or type(value['path']) is not str or not Path(value['path']).is_absolute()):
        raise ContractError('Exact D54 diagnostic seed path/hash required')
    path=_plain(value['path']);info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or not 0<info.st_size<=65536:
        raise ContractError('D54 diagnostic seed must be a regular UTF-8 file of at most64KiB')
    FileIdentity(path.name,value['sha256']).verify(path.parent)
    raw=path.read_bytes()
    if len(raw)>65536 or hashlib.sha256(raw).hexdigest()!=value['sha256']:
        raise ContractError('D54 diagnostic seed changed while reading')
    try:return raw.decode('utf-8')
    except UnicodeError as exc:raise ContractError('D54 diagnostic seed must be UTF-8') from exc


def build_instruction(public,*,diagnostic_development_seconds=None,diagnostic_seed=None):
    from .d54_development_instruction import build
    from .d54_development_budget import development_seconds
    seconds=development_seconds(diagnostic_development_seconds)
    diagnostic={} if diagnostic_development_seconds is None else dict(diagnostic_development_seconds=seconds)
    seed_text=None
    if diagnostic_seed is not None:
        if diagnostic_development_seconds is None:
            raise ContractError('D54 public seed requires an explicit short diagnostic')
        seed_text=_diagnostic_seed(diagnostic_seed)
        diagnostic['diagnostic_seed']=dict(diagnostic_seed)
    original=build(public,diagnostic_development_seconds=diagnostic_development_seconds)
    text=('D5.4 isolated public development interface v2\n\n'
        'Use the generic exec, read_image, get_time and submit tools. exec runs argv inside a network-disabled '
        'public-only runsc guest, never the trusted host. Read /public/TASK.md; edit /work/submission/solution.py and '
        'the required summary/package there. /public and Python runtime are read-only. /work is your separate 8GiB '
        'scratch area, including command logs, except /work/submission, a separate mount of the original 5GiB submission. /submission is an alias of the same bytes. No private physics engine, model, '
        'reference, scorer, credentials, support socket or trusted control path is mounted in this guest.\n\n'
        'Development shell resources are 8 CPU affinity cores, 16GiB per-process address space and sampled process-tree RSS, '
        'with no GPU or network. This is sampled memory protection inside the original 15CPU/30GiB support container, '
        'not a new aggregate memory cgroup. These development limits do not change the scientific learner limits '
        'of 1CPU/2GiB/no GPU used by public demos and final scoring. Ordinary command responses contain a bounded '
        '32KiB combined JSON stream excerpt plus metadata and output_logs paths under /work/command-log-*/; complete logs count toward your 8GiB work bound. '
        'Read or remove your logs with ordinary commands. Output beyond the excerpt alone does not kill a command; '
        'storage violations or unknown cleanup still end the session.\n\n'
        'To use the ORIGINAL public demo/check interface, pass this exact argv to exec: '
        '["d54-public","run_demo","{\\"demo_id\\":\\"B0_matched\\"}"]. '
        'd54-public is a controller virtual command, NOT a guest executable. Do not embed it in bash/sh strings '
        'or pipelines. read_image and hosted inspect_image provide derived RGB8 PNG viewing previews (512px, 1 MiB), reporting source dimensions and leaving originals unchanged. The minimal guest has no Pillow: JPEG, other formats, high-bit-depth PNG, animation and implicit frame selection are unsupported. Source PNG is bounded to 32 MiB and 16 megapixels; use exec for explicit detail crops. Its third argument must be canonical JSON (sorted keys, no extra whitespace). '
        'Allowed actions: '+', '.join(ACTIONS)+'. Public cases: '+', '.join(CASES)+'. '
        'The original demo feedback and16,384-character learner log are returned unchanged as JSON stdout. '
        'Commands finish and all guest descendants stop before a demo or submit can start. A demo uses the '
        'original frozen candidate snapshot, controlled contact-disabled support RPC,1200s limit and scoring. '
        'check_output only accepts run_NNN/work/prediction.npz from your original public run history.\n\n'
        'The fixed development activity deadline is3600s; get_time and controller notices do not renew it. '
        'Only explicit submit freezes and validates the5GiB package, then independently releases development '
        'before the unchanged twelve-case post plan. Checks are not submission. This v2 tool interface replaces '
        'only older facade-only agent-access guidance; original scientific inputs, resources and metrics below remain.\n\n')
    if diagnostic_development_seconds is not None:
        text=text.replace('deadline is3600s','deadline is'+str(seconds)+'s')
        text+='This explicitly authorized short diagnostic overrides the formal public development duration only. It is not a full-budget capability evaluation.\n\n'
    text+=original.text[original.text.index('--- BEGIN ORIGINAL CANONICAL TASK.md ---'):]
    if seed_text is not None:
        text+='\n--- BEGIN PUBLIC DIAGNOSTIC SEED ---\n'
        text+='The following public-only appendix is authorized engineering smoke scaffolding, not an accepted submission or capability evaluation. Follow its setup steps yourself using exec, make the requested real modification, and explicitly submit within the unchanged diagnostic deadline. These files are not preinstalled.\n'
        text+='Seed SHA-256: '+diagnostic_seed['sha256']+'\n'+seed_text+'\n--- END PUBLIC DIAGNOSTIC SEED ---\n'
    value=dict(schema='harbor-d54-shell-instruction-v2',original=original.identity,interface=identity(),
        text_sha256=hashlib.sha256(text.encode()).hexdigest(),execution_authorized=False)
    if diagnostic:value['diagnostic']=diagnostic
    return D54ShellInstruction(text,canonical_bytes(value))


class D54ShellDevelopmentController(DevelopmentController):
    """Same submission/session lifecycle, with only isolated generic tools."""
    def __init__(self,job,backend,root,**kwargs):
        if type(self) is not D54ShellDevelopmentController:raise ContractError('Exact D54 shell controller required')
        self.job,self.backend=job,backend;self._exact_backend()
        super().__init__(job,backend,root,**kwargs)
        _progress_root(self)
    def _exact_backend(self):
        from .d54_development_backend import D54DevelopmentBackend
        if type(self.backend) is not D54DevelopmentBackend or self.backend.factory.interface!=CONTRACT:
            raise ContractError('D54 shell requires its exact versioned isolated backend')
        D54DevelopmentController._sync_none(self.backend.verify_controller(self.job))
    _sync_none=staticmethod(D54DevelopmentController._sync_none)
    _submit=D54DevelopmentController._submit
    _active_after_acceptance=D54DevelopmentController._active_after_acceptance
    prepare_harness=D54DevelopmentController.prepare_harness
    def activate(self,allocation):
        self._exact_backend();initial=super().activate(allocation,_clock_anchor=getattr(self,'_run_entry_clock',None))
        self._sync_none(self.backend.bind_development_clock(self.session));return initial
    @tool_call
    async def call(self,name,arguments):
        from contextlib import nullcontext
        from .d54_development_verification import synchronous_factory_calls
        started=self.clock()
        try:
            _tool_progress(self,name,'guard_started',started)
            with synchronous_factory_calls(self.job) if name in ('exec','read_image') else nullcontext():
                self._exact_backend();_tool_progress(self,name,'guard_completed',started)
                result=await super().call(name,arguments)
            _tool_progress(self,name,'returned',started)
            return result
        except BaseException as exc:
            if not isinstance(exc,RecoverableToolError):record_failure(self,exc)
            # Ordinary write failures are ignored inside _tool_progress. An
            # integrity failure still closes admission, retaining the first cause.
            _tool_progress(self,name,'failed',started)
            raise


from caesrbench.agents.controlled import ControlledAgent

def hosted_tools():
    from copy import deepcopy
    from caesrbench.agents.common_tools import TOOLS as COMMON_TOOLS
    tools=deepcopy([row for row in COMMON_TOOLS if row['name']!='public_check'])
    image=next(row for row in tools if row['name']=='inspect_image')
    image['description']='Preview a still RGB8 PNG inside the isolated guest (512px, 1 MiB); source dimensions reported, original unchanged. No other formats or automatic frame selection.'
    image['parameters']['properties']={k:v for k,v in image['parameters']['properties'].items() if k in ('path','mode')}
    return tools


def compile_action(name,arguments):
    from caesrbench.agents.common_tools import compile_action as common
    if name=='inspect_image':
        if (type(arguments) is not dict or set(arguments)!={'path','mode'} or type(arguments['path']) is not str
                or arguments['mode'] not in ('native','shared')):
            raise ContractError('D54 image reads require a PNG path/mode without conversion options')
        return dict(type='d54_shell_image',path=arguments['path'])
    return common(name,arguments)


class D54ShellControlledAgent(ControlledAgent):
    """Keep original facade feedback whole; other tools retain generic behavior."""
    def __init__(self,*args,**kwargs):
        kwargs['action_compiler']=compile_action
        super().__init__(*args,**kwargs)
    async def _feedback(self,feedback):
        call=self.inflight
        if (type(feedback) is dict and feedback.get('repairable') is True):
            return await super()._feedback(feedback)
        if (call is None or call['name']!='terminal'
                or virtual_call(call['arguments'].get('argv',[])) is None):
            return await super()._feedback(feedback)
        if (type(feedback) is not dict or feedback.get('original_feedback_complete') is not True
                or feedback.get('d54_public_action')!=call['arguments']['argv'][1]):
            raise ContractError('D54 public tool lacks complete original feedback')
        raw=canonical_bytes(feedback)
        if len(raw)>64*1024**2:raise ContractError('D54 public feedback exceeds64MiB; no excerpt')
        text=raw.decode()
        self.completed[call['id']]=dict(fingerprint=call['fingerprint'],content=text)
        self.messages.append(dict(role='tool',tool_call_id=call['id'],name=call['name'],content=text))
        self.inflight=None
